"""The BTC5m lane behind the two `l5_account_canonical` switches.

Both are OFF by default: with them off the lane's lifetime figure, its
registry document and its submissions are exactly what they were.
"""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_account_canonical as CAN
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    T0, armed, clean_env, place, reasons, rig, scripted)
from tests.test_l5_btc5m_lifetime_own_losses import (
    PRIOR, TODAY, basis, hist, own)
from tests.test_l5_btc5m_runner import NOW, risk_doc

SPORTS = "pmus-sports-two-sided"
RISK_URL, PEER_URL = "http://15m/registry", "http://sports:8090/reg"
DAY = NOW.strftime("%Y-%m-%d")


@pytest.fixture(autouse=True)
def switches_off(monkeypatch):
    for k in (CAN.LIFETIME_ENV, CAN.AGGREGATE_ENV, CAN.PEER_URLS_ENV,
              CAN.ANCHOR_PIN_ENV):
        monkeypatch.delenv(k, raising=False)
    RUN._PUBLISHED_LOSSES.update(losses=None, at=None)


def peer(now, losses=None, cap="10.00", lanes="2", **fig):
    env = {CAN.ACCOUNT_CAP_ENV: cap, CAN.ACCOUNT_LANES_ENV: lanes}
    return {"readable": True, "orders": [], CAN.BLOCK_KEY: CAN.lane_block(
        lane=SPORTS, now=now, env=env,
        resting_usd=fig.get("resting", "0"),
        uncertain_usd=fig.get("uncertain", "0"),
        inventory_usd=fig.get("inv", "0"),
        unbooked_losses=({"basis": CAN.BASIS_MARK, "by_market": {}}
                         if losses is None else losses))}


def vb(down, up="0", **more):
    # a complete, fresh pass: the legacy venue-basis gate (fail-closed
    # 2026-12-08) stays in force while L5_VENUE_AUTHORITATIVE is not ENFORCE
    return {"state": "REPORT", "passes_completed": 1, "summary": dict(
        more, downward_adjustment_usd=down,
        upward_difference_pending_usd=up, feed_complete=True,
        as_of=(NOW - dt.timedelta(seconds=60)).isoformat())}


def read(o, peer_doc=None, life="-40", **over):
    kw = dict(utc_day=DAY, utc_day_realized_usd="0",
              lifetime_realized_usd=life, daily_halt_usd="50",
              cumulative_loss_ceiling_usd="75")
    kw.update(over)
    doc = risk_doc(**kw)
    seen = []

    def fetch(u):
        seen.append(u)
        if u == RISK_URL:
            return doc
        if peer_doc is None:
            raise OSError("no route")
        return peer_doc
    r = RUN.account_risk(url=RISK_URL, now=NOW, own_unaccounted=o,
                         fetch=fetch)
    return r, seen


LOSS = {PRIOR: "-0.30", TODAY: "-0.05"}


# ------------------------------------------------------------ PART 1

def test_off_the_lane_reads_exactly_what_it_read_before(monkeypatch):
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    r, seen = read(own(hist(**LOSS)), lifetime_basis=basis({}),
                   venue_basis=vb("-1.00"))
    assert r["ok"] and seen == [RISK_URL]            # no other lane read
    assert D(r["lifetime_realized_usd"]) == D("-41.35")
    assert "canonical_lifetime" not in r
    assert "by_market" not in r["btc5m_lifetime_basis"]


def test_on_the_figure_is_the_canonical_one_and_matches_the_shared_module(
        monkeypatch):
    monkeypatch.setenv(CAN.LIFETIME_ENV, "1")
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    sp = {"basis": CAN.BASIS_MARK, "by_market": {"aec-open": "-0.25"}}
    r, seen = read(own(hist(**LOSS)), peer(NOW, sp),
                   lifetime_basis=basis({}), venue_basis=vb("-1.00"))
    assert r["ok"] and seen == [RISK_URL, PEER_URL]
    assert D(r["lifetime_realized_usd"]) == D("-41.60")
    assert D(r["loss_room_usd"]) == D("75") - D("41.60")
    #: the SAME call the sports lane makes, from the same inputs
    direct = CAN.canonical_lifetime(
        risk_doc(lifetime_realized_usd="-40",
                 cumulative_loss_ceiling_usd="75", lifetime_basis=basis({}),
                 venue_basis=vb("-1.00"))["account_risk"],
        lanes={SPORTS: sp, str(X.STRATEGY): {
            "basis": CAN.BASIS_SETTLED, "by_market": LOSS}})
    assert direct["lifetime_usd"] == r["lifetime_realized_usd"]
    assert r["canonical_lifetime"]["ceiling_usd"] == "75"


def test_on_a_market_the_venue_report_also_names_is_counted_once(
        monkeypatch):
    monkeypatch.setenv(CAN.LIFETIME_ENV, "1")
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    o = own(hist(**LOSS))
    kw = dict(lifetime_basis=basis({}),
              venue_basis=vb("-1.30", downward_by_market={
                  PRIOR: "-0.30", "aec-unbooked": "-1.00"}))
    r, _ = read(o, peer(NOW), **kw)
    assert D(r["lifetime_realized_usd"]) == D("-41.35")
    assert D(r["canonical_lifetime"]["duplicates_removed_usd"]) == D("-0.30")
    monkeypatch.delenv(CAN.LIFETIME_ENV)
    old, _ = read(o, None, **kw)
    assert D(old["lifetime_realized_usd"]) == D("-41.65")   # the double count


@pytest.mark.parametrize("peer_doc, kw, why", [
    (None, {}, "CANONICAL_LIFETIME:OTHER_LANE:PEER_UNREADABLE"),
    ("stale", {}, "CANONICAL_LIFETIME:OTHER_LANE:PEER_STALE"),
    ("ok", {"venue_basis": None},
     "VENUE_BASIS_NOT_PUBLISHED"),  # legacy gate refuses first (not ENFORCE)
    ("ok", {"venue_basis": {"state": "REPORT", "summary": None}},
     "VENUE_BASIS_NO_COMPLETED_PASS"),  # legacy gate refuses first
])
def test_on_anything_unreadable_refuses(monkeypatch, peer_doc, kw, why):
    monkeypatch.setenv(CAN.LIFETIME_ENV, "1")
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    p = {None: None, "ok": peer(NOW),
         "stale": peer(NOW - dt.timedelta(seconds=45))}[peer_doc]
    args = dict(lifetime_basis=basis({}), venue_basis=vb("0"))
    args.update(kw)
    r, _ = read(own(hist(**LOSS)), p, **args)
    assert r["ok"] is False and r["reason"] == why


def test_on_without_a_peer_url_or_without_history_refuses(monkeypatch):
    monkeypatch.setenv(CAN.LIFETIME_ENV, "1")
    r, _ = read(own(hist(**LOSS)), peer(NOW), lifetime_basis=basis({}),
                venue_basis=vb("0"))
    assert r["reason"] == "CANONICAL_LIFETIME:OTHER_LANE:NO_PEER_CONFIGURED"
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    r, _ = read(RUN.OwnSettled.of({}), peer(NOW), venue_basis=vb("0"))
    assert r["reason"] == "CANONICAL_LIFETIME:OWN_HISTORY_NOT_SUPPLIED"


def test_on_the_ceiling_still_refuses_and_a_moved_anchor_refuses(
        monkeypatch):
    monkeypatch.setenv(CAN.LIFETIME_ENV, "1")
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    r, _ = read(own(hist(**LOSS)), peer(NOW), life="-74.80",
                lifetime_basis=basis({}, life="-74.80"),
                venue_basis=vb("0"))
    assert r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert r["cumulative_loss_ceiling_usd"] == "75"
    monkeypatch.setenv(CAN.ANCHOR_PIN_ENV, "2026-11-16T00:20:00+00:00")
    r, _ = read(own(hist(**LOSS)), peer(NOW), lifetime_basis=basis({}),
                venue_basis=vb("0"))
    assert r["reason"] == "CANONICAL_LIFETIME:ANCHOR_DIFFERS_FROM_PIN"


# ------------------------------------------------------- the record

def test_the_registry_record_is_absent_off_and_complete_on(
        rig, monkeypatch):
    assert RUN.account_lane_block(rig.ex, T0) == {}
    monkeypatch.setenv(CAN.AGGREGATE_ENV, "1")
    monkeypatch.setenv(X.ACCOUNT_CAP_ENV, "10.00")
    monkeypatch.setenv(X.ACCOUNT_LANES_ENV, "2")
    b = RUN.account_lane_block(rig.ex, T0)[CAN.BLOCK_KEY]
    assert b["readable"] and b["lane"] == str(X.STRATEGY)
    assert b["lane_cap_usd"] == "5.00" == str(X.lane_cap())
    assert b["held_usd"] == "0" and b["unbooked_losses"] is None
    #: an unreadable ledger is published as unreadable, never as zero
    rig.ex._ledger = None
    assert RUN.account_lane_block(rig.ex, T0)[CAN.BLOCK_KEY][
        "readable"] is False


def test_the_record_carries_the_losses_the_lane_last_computed():
    read(own(hist(**LOSS)), lifetime_basis=basis({}))
    assert RUN._PUBLISHED_LOSSES["losses"] == {
        "basis": CAN.BASIS_SETTLED, "by_market": LOSS}


# ------------------------------------------------------------ PART 2

CASH = {"balances": [{"buyingPower": "500.00"}]}


def reported(rig, monkeypatch, cap="10.00", lanes="2"):
    monkeypatch.setenv(X.FOREIGN_EXPOSURE_ENV, "REPORTED")
    monkeypatch.setenv(X.ACCOUNT_CAP_ENV, cap)
    monkeypatch.setenv(X.ACCOUNT_LANES_ENV, lanes)
    rig.venue.account = lambda: CASH
    monkeypatch.setattr(type(rig.venue), "buying_power",
                        staticmethod(lambda _a: D("500")), raising=False)
    scripted(monkeypatch, place())                          # 0.58 * 0.17
    rig.ex.account_aggregate = RUN.account_aggregate       # as main() does


def on(monkeypatch, docs, rig=None):
    monkeypatch.setenv(CAN.AGGREGATE_ENV, "1")
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    monkeypatch.setattr(CAN, "fetch_json", lambda u, timeout=3.0: docs())


def test_off_no_other_lane_is_read_and_the_order_goes(
        rig, armed, monkeypatch):
    reported(rig, monkeypatch)
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)

    def boom(u, timeout=3.0):
        raise AssertionError("read with the switch off")
    monkeypatch.setattr(CAN, "fetch_json", boom)
    rep = rig.step()
    assert len(rep["placed"]) == 1
    assert "account_aggregate" not in rep["exposure"]


def test_on_with_a_clean_other_lane_the_order_goes(rig, armed, monkeypatch):
    reported(rig, monkeypatch)
    on(monkeypatch, lambda: peer(rig.now, resting="2", inv="1"))
    rep = rig.step()
    assert len(rep["placed"]) == 1
    agg = rep["exposure"]["account_aggregate"]
    assert agg["other_lanes_held_usd"] == {SPORTS: "3"}
    assert D(agg["aggregate_if_admitted_usd"]) == D("3.0986")


@pytest.mark.parametrize("docs, why", [
    (lambda now: (_ for _ in ()).throw(OSError()),
     "ACCOUNT_AGGREGATE:OTHER_LANE:PEER_UNREADABLE"),
    (lambda now: peer(now - dt.timedelta(seconds=60)),
     "ACCOUNT_AGGREGATE:OTHER_LANE:PEER_STALE"),
    (lambda now: peer(now, cap="60"),
     "ACCOUNT_AGGREGATE:OTHER_LANE:PEER_CAP_OR_LANES_DIFFER"),
    (lambda now: peer(now, resting="4", uncertain="1.5"),
     "ACCOUNT_AGGREGATE:OTHER_LANE:PEER_OVER_ITS_SHARE"),
    (lambda now: {"readable": True, "orders": []},
     "ACCOUNT_AGGREGATE:OTHER_LANE:PEER_PUBLISHES_NO_ACCOUNT_LANE"),
])
def test_on_another_lane_that_cannot_be_trusted_sends_nothing(
        rig, armed, monkeypatch, docs, why):
    reported(rig, monkeypatch)
    on(monkeypatch, lambda: docs(rig.now))
    rep = rig.step()
    assert reasons(rep) == [why] and rig.venue.sent == []
    assert rig.ex._ledger["orders"] == {}            # no row, no hold


def test_on_without_a_split_that_counts_both_lanes_sends_nothing(
        rig, armed, monkeypatch):
    reported(rig, monkeypatch, lanes="1")
    on(monkeypatch, lambda: peer(rig.now, lanes="1"))
    assert reasons(rig.step()) == [
        "ACCOUNT_AGGREGATE:ACCOUNT_LANES_BELOW_LANE_COUNT"]
    assert rig.venue.sent == []


def test_on_an_order_whose_outcome_is_unknown_keeps_counting(
        rig, armed, monkeypatch):
    """The first order is sent and never answered. Its dollars stay in the
    lane's record as UNCERTAIN, so the other lane goes on seeing them."""
    reported(rig, monkeypatch)
    on(monkeypatch, lambda: peer(rig.now))
    rig.venue.submit_error = TimeoutError("no answer")
    rep = rig.step()
    assert reasons(rep) == ["SUBMIT_UNCERTAIN"]
    b = RUN.account_lane_block(rig.ex, rig.now)[CAN.BLOCK_KEY]
    assert b["uncertain_usd"] == "0.0986" and b["resting_usd"] == "0"
    assert b["held_usd"] == "0.0986"
    #: and still after a restart from the durable ledger
    b = RUN.account_lane_block(rig.restart(), rig.now)[CAN.BLOCK_KEY]
    assert b["uncertain_usd"] == "0.0986"


def test_on_and_not_wired_refuses_rather_than_skipping(
        rig, armed, monkeypatch):
    reported(rig, monkeypatch)
    on(monkeypatch, lambda: peer(rig.now))
    del rig.ex.account_aggregate
    assert reasons(rig.step()) == ["ACCOUNT_AGGREGATE:NOT_WIRED"]
    rig.ex.account_aggregate = lambda own, n, now: 1 / 0
    assert reasons(rig.step()) == [
        "ACCOUNT_AGGREGATE:VERDICT_RAISED:ZeroDivisionError"]
    assert rig.venue.sent == []


def test_the_executor_and_the_shared_module_name_the_same_switch():
    assert X.ACCOUNT_AGGREGATE_ENV == CAN.AGGREGATE_ENV
    assert X.ACCOUNT_CAP_ENV == CAN.ACCOUNT_CAP_ENV
    assert X.ACCOUNT_LANES_ENV == CAN.ACCOUNT_LANES_ENV
