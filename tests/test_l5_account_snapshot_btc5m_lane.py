"""The BTC5m lane reading the account service's canonical snapshot.

OFF by default (`L5_ACCOUNT_SNAPSHOT` unset): the lane's verdict is exactly
what it was. ON: every account-wide figure comes from the snapshot, and the
headroom this lane reports is the one the sports lane reports from the same
snapshot (tests/test_l5_account_snapshot_sports_lane.py on
dev/l5-ledger-snapshot-sports asserts the same strings from the same two
fixture files).
"""
import datetime as dt
import hashlib
import inspect
import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_account_canonical as CAN
from src import l5_account_snapshot as SNAP
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_lifetime_own_losses import (
    PRIOR, TODAY, basis, hist, own)
from tests.test_l5_btc5m_runner import NOW, UTC, WS, Rig, risk_doc

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
#: the reader is one file, byte-identical on the publisher and every lane
READER_SHA256 = "82b813292a84f8bfabbc13dca73c8a664aff2d902d180e05df42ca69cb1be3b6"
OPEN_HEADROOM = "46.90"
DRY_RUN_LIFETIME_HEADROOM = "-5.5407"
URL = "http://15m/registry"
LOSS = {PRIOR: "-0.30", TODAY: "-0.05"}


def fixture(name, at, **over):
    snap = json.loads((FIX / name).read_text())
    return SNAP.seal(dict(snap, as_of_utc=at.isoformat(), **over))


def doc(snap, at=NOW, **over):
    kw = dict(utc_day=at.strftime("%Y-%m-%d"), utc_day_realized_usd="0",
              lifetime_realized_usd="-40", daily_halt_usd="50",
              cumulative_loss_ceiling_usd="75")
    kw.update(over)
    d = risk_doc(**kw)
    d["as_of_utc"] = (at - dt.timedelta(seconds=3)).isoformat()
    if snap is not None:
        d["account_risk"][SNAP.BLOCK_KEY] = snap
    return d


def read(d, o=None, at=NOW):
    seen = []

    def fetch(u):
        seen.append(u)
        return d
    r = RUN.account_risk(url=URL, now=at, fetch=fetch,
                         own_unaccounted=o if o is not None else D(0))
    return r, seen


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for k in (SNAP.CONSUME_ENV, CAN.LIFETIME_ENV, CAN.AGGREGATE_ENV,
              CAN.PEER_URLS_ENV):
        monkeypatch.delenv(k, raising=False)
    RUN._SNAPSHOT_SEEN["sequence"] = None


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(SNAP.CONSUME_ENV, "1")


def test_the_reader_is_the_shared_file():
    got = hashlib.sha256((ROOT / "src/l5_account_snapshot.py").read_bytes())
    assert got.hexdigest() == READER_SHA256


def test_off_the_lane_reads_exactly_what_it_read_before():
    snap = fixture("l5_account_snapshot_open.json", NOW)
    with_, _ = read(doc(snap, lifetime_basis=basis({}),
                        venue_basis={"state": "REPORT", "summary": {
                            "downward_adjustment_usd": "-1.00"}}),
                    own(hist(**LOSS)))
    without, _ = read(doc(None, lifetime_basis=basis({}),
                          venue_basis={"state": "REPORT", "summary": {
                              "downward_adjustment_usd": "-1.00"}}),
                      own(hist(**LOSS)))
    assert with_ == without and with_["ok"]
    assert D(with_["lifetime_realized_usd"]) == D("-41.35")   # lane-side sum
    assert "account_snapshot" not in with_
    assert "account_headroom_usd" not in with_


@pytest.mark.parametrize("raw", ["", "0", "true", "yes", "on", "1 1"])
def test_only_the_exact_token_turns_it_on(monkeypatch, raw):
    monkeypatch.setenv(SNAP.CONSUME_ENV, raw)
    r, _ = read(doc(fixture("l5_account_snapshot_open.json", NOW)))
    assert "account_snapshot" not in r


def test_on_the_headroom_is_the_snapshots_and_no_lane_figure_is_added(on):
    snap = fixture("l5_account_snapshot_open.json", NOW)
    #: the lane's own unbooked losses and a venue-basis addition are in the
    #: record and are NOT used: the account service already holds them
    r, seen = read(doc(snap, lifetime_basis=basis({}),
                       venue_basis={"state": "REPORT", "summary": {
                           "downward_adjustment_usd": "-1.00"}}),
                   own(hist(**LOSS)))
    assert r["ok"] is True and seen == [URL]
    assert r["account_headroom_usd"] == OPEN_HEADROOM
    assert r["loss_room_usd"] == OPEN_HEADROOM
    assert r["lifetime_realized_usd"] == snap["conservative"]["lifetime_usd"]
    assert r["cumulative_loss_ceiling_usd"] == "85"
    assert r["account_snapshot"]["content_sha256"] == snap[SNAP.HASH_KEY]
    for k in ("btc5m_lifetime_losses_added_usd",
              "venue_basis_losses_added_usd", "canonical_lifetime",
              "ceiling_allowance"):
        assert k not in r
    direct = SNAP.evaluate(doc(snap), now=NOW, max_age_s=RUN.RISK_MAX_AGE_S)
    assert direct["headroom_usd"] == r["account_headroom_usd"]


def test_on_the_dry_run_snapshot_refuses_and_reports_the_same_figure(on):
    snap = fixture("l5_account_snapshot_dryrun_20261207.json", NOW)
    r, _ = read(doc(snap))
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_SNAPSHOT:RECONCILIATION_UNRECONCILED"
    assert r["account_headroom_usd"] is None
    assert r["account_snapshot"]["reported"]["lifetime_headroom_usd"] \
        == DRY_RUN_LIFETIME_HEADROOM
    assert r["account_snapshot"]["reported"]["conservative_lifetime_usd"] \
        == "-90.5407"


def test_on_the_campaign_allowance_cannot_admit_past_the_snapshot(
        on, monkeypatch):
    """The lane-side ceiling allowance is not consulted: one ceiling, one
    figure, the same for every lane."""
    called = []
    monkeypatch.setattr(RUN, "ceiling_allowance",
                        lambda *a, **k: called.append(1) or {"ok": True,
                                                             "room_usd": "9"})
    snap = fixture("l5_account_snapshot_dryrun_20261207.json", NOW)
    assert read(doc(snap))[0]["ok"] is False and called == []


@pytest.mark.parametrize("make, why", [
    (lambda: None, "NOT_PUBLISHED"),
    (lambda: fixture("l5_account_snapshot_open.json",
                     NOW - dt.timedelta(seconds=31)), "STALE"),
    (lambda: dict(fixture("l5_account_snapshot_open.json", NOW),
                  sequence=99), "HASH_MISMATCH"),
    (lambda: fixture("l5_account_snapshot_open.json", NOW,
                     schema="l5-account-risk-snapshot/2"), "SCHEMA_UNKNOWN"),
    (lambda: {"schema": SNAP.SCHEMA, "unavailable": "NOT_BUILT_YET"},
     "HASH_MISMATCH"),
])
def test_on_anything_but_a_fresh_sealed_snapshot_refuses(on, make, why):
    r, _ = read(doc(make()))
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_SNAPSHOT:%s" % why
    assert r["loss_room_usd"] is None


def test_on_a_publisher_that_goes_back_in_sequence_is_refused(on):
    assert read(doc(fixture("l5_account_snapshot_open.json", NOW,
                            sequence=50)))[0]["ok"]
    r, _ = read(doc(fixture("l5_account_snapshot_open.json", NOW,
                            sequence=49)))
    assert r["reason"] == "ACCOUNT_SNAPSHOT:SEQUENCE_WENT_BACKWARDS"


def test_on_the_record_must_still_be_readable_and_for_today(on):
    snap = fixture("l5_account_snapshot_open.json", NOW)
    assert read(doc(snap, readable=False, reason="X"))[0]["reason"] \
        == "ACCOUNT_RISK_SAYS_UNREADABLE"
    assert read(doc(snap, utc_day="2026-01-01"))[0]["reason"] \
        == "ACCOUNT_RISK_FOR_ANOTHER_DAY"


def test_on_a_stale_snapshot_stops_new_orders_and_cancels_still_go(
        tmp_path, monkeypatch, on):
    """Fresh until 20 s into the window, then the publisher's tick stops:
    the record is still served, the snapshot inside it stops advancing."""
    froze = {}

    def risk_fn(now, own_):
        t = rig.clock() - WS.timestamp()
        at = now if t < 20 else froze.setdefault(
            "at", now - dt.timedelta(seconds=SNAP.MAX_AGE_S + 1))
        return RUN.account_risk(
            url=URL, now=now, own_unaccounted=own_,
            fetch=lambda u: doc(fixture("l5_account_snapshot_open.json", at),
                                at=now))
    rig = Rig(tmp_path, monkeypatch, risk=risk_fn)
    rig.session.run()
    assert rig.venue.sent, "an order was placed while the snapshot was fresh"
    blocked = rig.kinds("L5_BTC5M_BLOCKED")
    assert blocked and all(
        b["reason"] == "ACCOUNT_RISK:ACCOUNT_SNAPSHOT:STALE" for b in blocked)
    first = min(b["utc"] for b in blocked)
    #: nothing new after the refusal, and everything resting was cancelled
    assert all(e["utc"] < first for e in rig.kinds("L5_BTC5M_STEP"))
    assert rig.ex.live_orders() == {}
    assert rig.venue.cancelled


def test_the_cancel_path_never_reads_the_snapshot():
    src = inspect.getsource(X)
    assert "l5_account_snapshot" not in src and "SNAP." not in src
    run = inspect.getsource(RUN)
    assert run.count("SNAP.evaluate(") == 1          # the new-order gate only
    assert run.count("_account_snapshot_verdict(") == 2      # def + one call


# ------------------------------------------------ disjoint lane budgets

SPORTS = "pmus-sports-two-sided"
#: the same block the sports lane's test reads: 0.4 and 0.5 of 46.90
BUDGETS = {"basis": "headroom.new_exposure_usd", "basis_usd": "46.90",
           "shares": {str(X.STRATEGY): "0.4", SPORTS: "0.5"},
           "budgets_usd": {str(X.STRATEGY): "18.7600", SPORTS: "23.4500"}}


def test_the_lane_budget_is_off_by_default(on):
    snap = fixture("l5_account_snapshot_open.json", NOW,
                   **{SNAP.BUDGETS_KEY: BUDGETS})
    r, _ = read(doc(snap))
    assert r["ok"] and r["loss_room_usd"] == OPEN_HEADROOM
    assert "lane_budget_usd" not in r


def test_on_the_lane_is_held_to_its_share_and_the_shares_are_disjoint(
        on, monkeypatch):
    monkeypatch.setenv(SNAP.LANE_BUDGET_ENV, "1")
    snap = fixture("l5_account_snapshot_open.json", NOW,
                   **{SNAP.BUDGETS_KEY: BUDGETS})
    r, _ = read(doc(snap))
    assert r["ok"] is True
    #: the account figure is unchanged and is what the other lane reports
    assert r["account_headroom_usd"] == OPEN_HEADROOM
    #: what bounds this lane's whole window exposure is its own share
    assert r["loss_room_usd"] == r["lane_budget_usd"] == "18.7600"
    other = SNAP.evaluate(doc(snap), now=NOW, lane=SPORTS)
    assert D(r["lane_budget_usd"]) + D(other["lane_budget_usd"]) \
        <= D(OPEN_HEADROOM)


@pytest.mark.parametrize("blk, why", [
    (None, "LANE_BUDGET_NOT_PUBLISHED"),
    ({"error": "LANE_SHARES_SUM_OVER_ONE"}, "LANE_BUDGET_UNREADABLE"),
    (dict(BUDGETS, shares={SPORTS: "0.5"}, budgets_usd={SPORTS: "23.45"}),
     "LANE_BUDGET_NOT_FOR_THIS_LANE"),
    (dict(BUDGETS, budgets_usd={str(X.STRATEGY): "40", SPORTS: "23.45"}),
     "LANE_BUDGET_INCONSISTENT:OVER_ITS_SHARE"),
])
def test_on_a_lane_without_a_usable_budget_is_refused(
        on, monkeypatch, blk, why):
    monkeypatch.setenv(SNAP.LANE_BUDGET_ENV, "1")
    over = {} if blk is None else {SNAP.BUDGETS_KEY: blk}
    r, _ = read(doc(fixture("l5_account_snapshot_open.json", NOW, **over)))
    assert r["ok"] is False and r["reason"] == "ACCOUNT_SNAPSHOT:%s" % why
    assert r["loss_room_usd"] is None


def test_the_drawdown_headroom_gates_this_lane(on):
    """BTC5m had no drawdown gate of its own. The snapshot's new-exposure
    headroom is the least of lifetime, daily, drawdown and equity, so a
    spent drawdown limit refuses this lane too."""
    base = json.loads((FIX / "l5_account_snapshot_open.json").read_text())
    head = dict(base["headroom"], drawdown_usd="0", new_exposure_usd="0")
    r, _ = read(doc(fixture("l5_account_snapshot_open.json", NOW,
                            headroom=head)))
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_SNAPSHOT:NO_HEADROOM:DRAWDOWN"
    head = dict(base["headroom"], drawdown_usd="1.25", new_exposure_usd="1.25")
    r, _ = read(doc(fixture("l5_account_snapshot_open.json", NOW,
                            headroom=head)))
    assert r["ok"] and r["loss_room_usd"] == "1.25"
    assert r["account_snapshot"]["binding"] == "drawdown_usd"
