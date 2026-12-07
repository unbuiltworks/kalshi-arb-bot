"""The sports lane behind the two `l5_account_canonical` switches.

Both are OFF by default: with them off the lane's verdict, its registry
document and its submissions are exactly what they were. The figures in
the canonical test are the SAME inputs the BTC5m lane's test uses
(tests/test_l5_canonical_btc5m_lane.py on dev/l5-canonical-loss-btc5m),
and give the same number.
"""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_account_canonical as CAN
from src import l5_account_risk as AR
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_account_reservation import (  # noqa: F401
    S1, S2, _doc, a, kinds, sent)

BTC = "L5_BTC5M"
PEER_URL = "http://btc5m:8090/l5/live_orders.json"
BTC_LOSS = {"cpc-btc-updown-5m-yesterday": "-0.30",
            "cpc-btc-updown-5m-today": "-0.05"}
OPEN = "aec-open"


@pytest.fixture(autouse=True)
def switches_off(monkeypatch):
    for k in (CAN.LIFETIME_ENV, CAN.AGGREGATE_ENV, CAN.PEER_URLS_ENV,
              CAN.ANCHOR_PIN_ENV):
        monkeypatch.delenv(k, raising=False)


def now():
    return dt.datetime.now(dt.timezone.utc)


def peer(at=None, losses=BTC_LOSS, cap="40", lanes="2", **fig):
    env = {CAN.ACCOUNT_CAP_ENV: cap, CAN.ACCOUNT_LANES_ENV: lanes}
    return {"readable": True, "orders": [], CAN.BLOCK_KEY: CAN.lane_block(
        lane=BTC, now=at or now(), env=env,
        resting_usd=fig.get("resting", "0"),
        uncertain_usd=fig.get("uncertain", "0"),
        inventory_usd=fig.get("inv", "0"),
        unbooked_losses=(None if losses is None else
                         {"basis": CAN.BASIS_SETTLED,
                          "by_market": dict(losses)}))}


def with_report(box, down="-1.00", used="0", life="-40", **more):
    d = _doc(used, mx="25")
    d["account_risk"].update(
        lifetime_realized_usd=life,
        lifetime_basis={"reconciled": True, "results_since_rebase": {},
                        "rebased_at_utc": "2026-11-16T00:20:00+00:00",
                        "cash_read_utc": "2026-11-16T00:11:52+00:00"},
        venue_basis={"state": "REPORT", "summary": dict(
            more, downward_adjustment_usd=down,
            upward_difference_pending_usd="6.5951")})
    box["doc"] = d
    return d


def mark_loss(e, slug=OPEN, loss="-0.25"):
    mk = e.b.m(slug)
    mk["mark0"] = {"date": e._today(), "value": "0"}
    mk["mark"] = loss


def on(monkeypatch, env, docs):
    monkeypatch.setenv(env, "1")
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    monkeypatch.setattr(CAN, "fetch_json", lambda u, timeout=3.0: docs())


# ------------------------------------------------------------ OFF

def test_off_nothing_changes_and_no_other_lane_is_read(a, monkeypatch):
    e, v, box = a
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)

    def boom(u, timeout=3.0):
        raise AssertionError("read with the switches off")
    monkeypatch.setattr(CAN, "fetch_json", boom)
    assert CAN.BLOCK_KEY not in M.registry_doc(e.b)
    assert M._account_lane_registry(e.b) == {}
    r = e.account_risk()
    assert r["ok"] and "canonical_lifetime" not in r
    assert r["lifetime_realized_usd"] == "-40"
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.55")]
    e.start_peer_readers()
    assert getattr(e, "_peer_readers", None) is None


# ------------------------------------------------------------ PART 1

def test_on_the_figure_is_the_one_the_btc5m_lane_computes(a, monkeypatch):
    e, v, box = a
    d = with_report(box)
    mark_loss(e)
    on(monkeypatch, CAN.LIFETIME_ENV, lambda: peer())
    r = e.account_risk()
    assert r["ok"]
    #: -40 booked, -0.35 BTC5m, -0.25 sports, -1.00 venue: as on the
    #: BTC5m branch, to the cent
    assert D(r["lifetime_realized_usd"]) == D("-41.60")
    assert D(r["loss_room_usd"]) == D("75") - D("41.60")
    direct = CAN.canonical_lifetime(d["account_risk"], lanes={
        BTC: {"basis": CAN.BASIS_SETTLED, "by_market": BTC_LOSS},
        M.LANE: {"basis": CAN.BASIS_MARK, "by_market": {OPEN: "-0.25"}}})
    assert direct["lifetime_usd"] == r["lifetime_realized_usd"]
    assert r["canonical_lifetime"]["ceiling_usd"] == "75"
    assert r["canonical_lifetime"][
        "venue_upward_pending_not_counted_usd"] == "6.5951"


def test_on_a_mark_the_ledger_has_booked_is_not_counted_twice(
        a, monkeypatch):
    e, v, box = a
    d = with_report(box, down="0")
    d["account_risk"]["lifetime_basis"]["results_since_rebase"] = {
        OPEN: "-0.25"}
    mark_loss(e)
    on(monkeypatch, CAN.LIFETIME_ENV, lambda: peer(losses={}))
    assert D(e.account_risk()["lifetime_realized_usd"]) == D("-40")


def test_on_the_ceiling_binds_on_the_other_lanes_unbooked_losses(
        a, monkeypatch, capsys):
    e, v, box = a
    with_report(box, down="-0.50", life="-74.20")
    on(monkeypatch, CAN.LIFETIME_ENV, lambda: peer())
    r = e.account_risk()
    #: -74.20 - 0.35 - 0.50 = -75.05 against 75: the old reading saw -74.20
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert r["cumulative_loss_ceiling_usd"] == "75"
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []


@pytest.mark.parametrize("docs, patch, why", [
    (lambda: (_ for _ in ()).throw(OSError()), {},
     "CANONICAL_LIFETIME:OTHER_LANE:PEER_UNREADABLE"),
    (lambda: peer(at=now() - dt.timedelta(seconds=60)), {},
     "CANONICAL_LIFETIME:OTHER_LANE:PEER_STALE"),
    (lambda: peer(losses=None), {},
     "CANONICAL_LIFETIME:OTHER_LANE:PEER_LOSSES_NOT_PUBLISHED"),
    (lambda: peer(), {"venue_basis": {"state": "OFF"}},
     "CANONICAL_LIFETIME:VENUE_BASIS_STATE_OFF"),
    (lambda: peer(), {"venue_basis": None},
     "CANONICAL_LIFETIME:VENUE_BASIS_NOT_PUBLISHED"),
])
def test_on_anything_unreadable_refuses_and_sends_nothing(
        a, monkeypatch, docs, patch, why):
    e, v, box = a
    with_report(box)["account_risk"].update(patch)
    on(monkeypatch, CAN.LIFETIME_ENV, docs)
    r = e.account_risk()
    assert r["ok"] is False and r["reason"] == why
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []


def test_on_a_moved_anchor_refuses_when_pinned(a, monkeypatch):
    e, v, box = a
    with_report(box)
    on(monkeypatch, CAN.LIFETIME_ENV, lambda: peer())
    monkeypatch.setenv(CAN.ANCHOR_PIN_ENV, "2026-11-16T00:20:00Z")
    assert e.account_risk()["ok"]
    box["doc"]["account_risk"]["lifetime_basis"]["rebased_at_utc"] = \
        "2026-12-07T12:00:00+00:00"
    e._acct_risk = None
    assert e.account_risk()["reason"] == \
        "CANONICAL_LIFETIME:ANCHOR_DIFFERS_FROM_PIN"


def test_a_switch_on_while_the_account_limits_are_not_enforced_refuses(
        a, monkeypatch):
    e, v, box = a
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", False)
    monkeypatch.setattr(M, "ACCOUNT_RISK_OBSERVE", True)
    on(monkeypatch, CAN.AGGREGATE_ENV, lambda: peer())
    assert e.account_risk_blocks(D("0.55"), D("1"), S1, "YES") == \
        "ACCOUNT_CANONICAL:ACCOUNT_RISK_NOT_ENFORCING"


# ------------------------------------------------------- the record

def test_the_record_is_what_the_lane_has_at_risk(a, monkeypatch):
    e, v, box = a
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    monkeypatch.setenv(CAN.AGGREGATE_ENV, "1")
    rid = e.reserve_order(S2, "YES", D("0.30"), D("1"), "rn1_open")
    e.reservation_uncertain(rid, TimeoutError())
    mark_loss(e)
    b = M.registry_doc(e.b)[CAN.BLOCK_KEY]
    assert b["readable"] and b["lane"] == M.LANE
    assert (b["resting_usd"], b["uncertain_usd"]) == ("0.55", "0.30")
    assert D(b["held_usd"]) == e.own_exposure_usd() == D("0.85")
    assert b["lane_cap_usd"] == "20.00" == str(AR.lane_cap())
    assert b["unbooked_losses"] == {"basis": CAN.BASIS_MARK,
                                    "by_market": {OPEN: "-0.25"}}
    #: an unreadable book is published as unreadable, never as zero
    e.b.d["markets"][S1]["orders"]["x"] = {"open": True, "qty": "?",
                                           "px": "0.5"}
    assert M.registry_doc(e.b)[CAN.BLOCK_KEY]["readable"] is False


def test_an_uncertain_submission_stays_in_the_record_until_reconciled(
        a, monkeypatch):
    e, v, box = a
    monkeypatch.setenv(CAN.AGGREGATE_ENV, "1")
    rid = e.reserve_order(S1, "YES", D("0.55"), D("2"), "rn1_open")
    e.reservation_uncertain(rid, TimeoutError())
    blk = lambda: M._account_lane_registry(e.b)[CAN.BLOCK_KEY]  # noqa: E731
    assert blk()["uncertain_usd"] == "1.10"
    #: no account read, or one that proves nothing: still held
    assert e.release_reconciled_reservations(None, None) == 0
    assert blk()["uncertain_usd"] == "1.10"
    #: and after a restart from the durable book
    e.b.save()
    e2 = M.Engine(v, M.Book(e.b.path))
    assert M._account_lane_registry(e2.b)[CAN.BLOCK_KEY][
        "uncertain_usd"] == "1.10"
    e.release_reservation(rid)                 # a definite answer
    assert blk()["held_usd"] == "0"


# ------------------------------------------------------------ PART 2

def test_on_with_a_clean_other_lane_the_order_goes(a, monkeypatch, capsys):
    e, v, box = a
    box["doc"] = _doc("0", mx="25")
    on(monkeypatch, CAN.AGGREGATE_ENV, lambda: peer(resting="2", inv="1"))
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.55")]
    g, = kinds(capsys, "ACCOUNT_AGGREGATE")
    assert g["ok"] and g["other_lanes_held_usd"] == {BTC: "3"}
    assert D(g["aggregate_if_admitted_usd"]) == D("3.55")


@pytest.mark.parametrize("docs, why", [
    (lambda: (_ for _ in ()).throw(OSError()), "OTHER_LANE:PEER_UNREADABLE"),
    (lambda: peer(at=now() - dt.timedelta(seconds=60)),
     "OTHER_LANE:PEER_STALE"),
    (lambda: peer(cap="10"), "OTHER_LANE:PEER_CAP_OR_LANES_DIFFER"),
    (lambda: peer(lanes="1"), "OTHER_LANE:PEER_CAP_OR_LANES_DIFFER"),
    (lambda: peer(resting="15", uncertain="5.01"),
     "OTHER_LANE:PEER_OVER_ITS_SHARE"),
    (lambda: {"readable": True, "orders": []},
     "OTHER_LANE:PEER_PUBLISHES_NO_ACCOUNT_LANE"),
    (lambda: peer(resting="0.10", uncertain="0.10"), "DRAWDOWN_CAPACITY"),
])
def test_on_an_other_lane_that_cannot_be_trusted_sends_nothing(
        a, monkeypatch, capsys, docs, why):
    """The last case: the account figure leaves 0.7356 of drawdown room;
    the other lane has 0.20 resting or unanswered that the published
    figure does not contain, and 0.55 no longer fits."""
    e, v, box = a
    on(monkeypatch, CAN.AGGREGATE_ENV, docs)
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []
    ref, = kinds(capsys, "place_refused_account_risk")
    assert ref["reason"] == "ACCOUNT_AGGREGATE:" + why


def test_on_without_a_peer_or_a_split_counting_both_lanes_refuses(
        a, monkeypatch):
    e, v, box = a
    monkeypatch.setenv(CAN.AGGREGATE_ENV, "1")
    assert e.account_risk_blocks(D("0.55"), D("1"), S1, "YES") == \
        "ACCOUNT_AGGREGATE:NO_PEER_CONFIGURED"
    monkeypatch.setenv(AR.ACCOUNT_LANES_ENV, "1")
    on(monkeypatch, CAN.AGGREGATE_ENV, lambda: peer(lanes="1"))
    e._acct_risk = None
    assert e.account_risk_blocks(D("0.55"), D("1"), S1, "YES") == \
        "ACCOUNT_AGGREGATE:ACCOUNT_LANES_BELOW_LANE_COUNT"


def test_on_a_burst_never_takes_the_two_lanes_past_the_account_cap(
        a, monkeypatch):
    """The other lane sits at its whole share. Whatever this lane sends,
    own + other stays inside the account cap of 40."""
    e, v, box = a
    box["doc"] = _doc("0", mx="1000")
    monkeypatch.setattr(M, "TOTAL_CAP", D("1000"))
    on(monkeypatch, CAN.AGGREGATE_ENV, lambda: peer(inv="20"))
    slugs = ["aec-atp-p%d-q-2026-11-25" % i for i in range(60)]
    for s in slugs:
        e.place(s, "YES", D("0.55"), D("1"), "rn1_open")
    own = e.own_exposure_usd()
    assert own <= D("20") and own + D("20") <= D("40")


def test_the_peer_readers_run_off_the_loop_and_unread_refuses(
        a, monkeypatch):
    e, v, box = a
    monkeypatch.setenv(CAN.AGGREGATE_ENV, "1")
    monkeypatch.setenv(CAN.PEER_URLS_ENV, PEER_URL)
    made = []

    class Reader:
        def __init__(self, url, every_s=5.0, **kw):
            self.url, self.doc = url, None
            made.append(self)

        def start(self):
            return self

        def snapshot(self):
            return {"doc": self.doc, "age_s": 1.0, "err": None, "tries": 1}
    monkeypatch.setattr(AR, "RiskReader", Reader)
    e.start_peer_readers()
    assert [r.url() for r in made] == [PEER_URL]
    assert e.account_risk_blocks(D("0.55"), D("1"), S1, "YES") == \
        "ACCOUNT_AGGREGATE:OTHER_LANE:PEER_UNREADABLE"      # not read yet
    made[0].doc = peer()
    assert e.account_risk_blocks(D("0.55"), D("1"), S1, "YES") is None
