"""The sports lane reading the account service's canonical snapshot.

OFF by default (`L5_ACCOUNT_SNAPSHOT` unset): the lane's verdict and its
submissions are exactly what they were. ON: every account-wide figure
comes from the snapshot, and the headroom this lane reports is the one the
BTC5m lane reports from the same snapshot
(tests/test_l5_account_snapshot_btc5m_lane.py on
dev/l5-ledger-snapshot-btc5m asserts the same strings from the same two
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
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_account_reservation import (  # noqa: F401
    S1, S2, _doc, a, fill, kinds, sent)

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"
#: the reader is one file, byte-identical on the publisher and every lane
READER_SHA256 = "82b813292a84f8bfabbc13dca73c8a664aff2d902d180e05df42ca69cb1be3b6"
OPEN_HEADROOM = "46.90"
DRY_RUN_LIFETIME_HEADROOM = "-5.5407"


def now():
    return dt.datetime.now(dt.timezone.utc)


def fixture(name, at=None, **over):
    snap = json.loads((FIX / name).read_text())
    return SNAP.seal(dict(snap, as_of_utc=(at or now()).isoformat(), **over))


def doc(snap, used="1.00", **risk):
    d = _doc(used, mx="25")
    d["account_risk"].update(risk)
    if snap is not None:
        d["account_risk"][SNAP.BLOCK_KEY] = snap
    return d


def fresh(e):
    e._acct_risk = None
    return e.account_risk()


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for k in (SNAP.CONSUME_ENV, CAN.LIFETIME_ENV, CAN.AGGREGATE_ENV,
              CAN.PEER_URLS_ENV):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(SNAP.CONSUME_ENV, "1")


def test_the_reader_is_the_shared_file():
    got = hashlib.sha256((ROOT / "src/l5_account_snapshot.py").read_bytes())
    assert got.hexdigest() == READER_SHA256


def test_off_the_lane_reads_exactly_what_it_read_before(a):
    e, v, box = a
    box["doc"] = doc(None)
    without = dict(fresh(e))
    box["doc"] = doc(fixture("l5_account_snapshot_open.json"))
    with_ = dict(fresh(e))
    without.pop("age_s"), with_.pop("age_s")
    assert with_ == without and with_["ok"]
    assert with_["lifetime_realized_usd"] == "-40"          # the lane's sum
    assert "account_snapshot" not in with_
    assert "account_headroom_usd" not in with_
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.55")]


@pytest.mark.parametrize("raw", ["", "0", "true", "yes", "on", "1 1"])
def test_only_the_exact_token_turns_it_on(a, monkeypatch, raw):
    e, v, box = a
    monkeypatch.setenv(SNAP.CONSUME_ENV, raw)
    box["doc"] = doc(fixture("l5_account_snapshot_open.json"))
    assert "account_snapshot" not in fresh(e)


def test_on_the_headroom_is_the_snapshots_and_no_lane_figure_is_added(
        a, on, monkeypatch):
    e, v, box = a
    snap = fixture("l5_account_snapshot_open.json")
    #: the record's own lifetime figure is past its own ceiling and the
    #: lane holds an unbooked loss: neither is used, the snapshot is
    box["doc"] = doc(snap, lifetime_realized_usd="-80")
    monkeypatch.setattr(M.Engine, "own_unaccounted_losses",
                        lambda self, retired=(): D("-3"))
    r = fresh(e)
    assert r["ok"] is True
    assert r["account_headroom_usd"] == OPEN_HEADROOM
    assert r["loss_room_usd"] == OPEN_HEADROOM
    assert r["lifetime_realized_usd"] == snap["conservative"]["lifetime_usd"]
    assert r["cumulative_loss_ceiling_usd"] == "85"
    assert r["account_snapshot"]["content_sha256"] == snap[SNAP.HASH_KEY]
    assert "canonical_lifetime" not in r
    assert "own_losses_not_yet_in_account_ledger_usd" not in r
    direct = SNAP.evaluate(box["doc"], now=now())
    assert direct["headroom_usd"] == r["account_headroom_usd"]
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.55")]


def test_on_the_dry_run_snapshot_refuses_and_reports_the_same_figure(
        a, on, capsys):
    e, v, box = a
    box["doc"] = doc(fixture("l5_account_snapshot_dryrun_20261207.json"))
    r = fresh(e)
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_SNAPSHOT:RECONCILIATION_UNRECONCILED"
    assert r["account_headroom_usd"] is None
    assert r["account_snapshot"]["reported"]["lifetime_headroom_usd"] \
        == DRY_RUN_LIFETIME_HEADROOM
    assert r["account_snapshot"]["reported"]["conservative_lifetime_usd"] \
        == "-90.5407"
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []
    assert kinds(capsys, "place_refused_account_risk")[0]["reason"] == \
        "ACCOUNT_SNAPSHOT:RECONCILIATION_UNRECONCILED"


def test_on_the_canonical_lifetime_path_is_not_consulted(a, on, monkeypatch):
    e, v, box = a
    monkeypatch.setenv(CAN.LIFETIME_ENV, "1")
    called = []
    monkeypatch.setattr(M.Engine, "_canonical_lifetime",
                        lambda self, d, v_: called.append(1) or v_)
    box["doc"] = doc(fixture("l5_account_snapshot_open.json"))
    assert fresh(e)["account_headroom_usd"] == OPEN_HEADROOM
    assert called == []


@pytest.mark.parametrize("make, why", [
    (lambda: None, "NOT_PUBLISHED"),
    (lambda: fixture("l5_account_snapshot_open.json",
                     now() - dt.timedelta(seconds=31)), "STALE"),
    (lambda: dict(fixture("l5_account_snapshot_open.json"),
                  sequence=99), "HASH_MISMATCH"),
    (lambda: fixture("l5_account_snapshot_open.json",
                     schema="l5-account-risk-snapshot/2"), "SCHEMA_UNKNOWN"),
    (lambda: {"schema": SNAP.SCHEMA, "unavailable": "NOT_BUILT_YET"},
     "HASH_MISMATCH"),
])
def test_on_anything_but_a_fresh_sealed_snapshot_refuses(a, on, make, why):
    e, v, box = a
    box["doc"] = doc(make())
    r = fresh(e)
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_SNAPSHOT:%s" % why
    assert r["loss_room_usd"] is None
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []


def test_on_a_publisher_that_goes_back_in_sequence_is_refused(a, on):
    e, v, box = a
    box["doc"] = doc(fixture("l5_account_snapshot_open.json", sequence=50))
    assert fresh(e)["ok"]
    box["doc"] = doc(fixture("l5_account_snapshot_open.json", sequence=49))
    assert fresh(e)["reason"] == "ACCOUNT_SNAPSHOT:SEQUENCE_WENT_BACKWARDS"


def test_on_the_record_must_still_be_readable_and_for_today(a, on):
    e, v, box = a
    snap = fixture("l5_account_snapshot_open.json")
    box["doc"] = doc(snap, readable=False, reason="X")
    assert fresh(e)["reason"] == "ACCOUNT_RISK_SAYS_UNREADABLE"
    box["doc"] = doc(snap, utc_day="2026-01-01")
    assert fresh(e)["reason"] == "ACCOUNT_RISK_FOR_ANOTHER_DAY"


def test_on_an_order_larger_than_the_headroom_is_refused(a, on, monkeypatch):
    e, v, box = a
    snap = json.loads((FIX / "l5_account_snapshot_open.json").read_text())
    assert SNAP.permits(SNAP.NEW_EXPOSURE,
                        {"ok": True, "headroom_usd": OPEN_HEADROOM},
                        worst_case_loss_usd="46.90")
    assert not SNAP.permits(SNAP.NEW_EXPOSURE,
                            {"ok": True, "headroom_usd": OPEN_HEADROOM},
                            worst_case_loss_usd="46.91")
    box["doc"] = doc(SNAP.seal(dict(snap, as_of_utc=now().isoformat())))
    monkeypatch.setattr(SNAP, "permits", lambda *a_, **k: False)
    assert e.account_risk_blocks(D("0.55"), D("1"), S1, "YES") == \
        "ACCOUNT_SNAPSHOT:ORDER_EXCEEDS_HEADROOM"


def test_on_while_the_account_limits_are_not_enforced_refuses(
        a, on, monkeypatch):
    e, v, box = a
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", False)
    assert e.account_risk_blocks(D("0.55"), D("1"), S1, "YES") == \
        "ACCOUNT_SNAPSHOT:ACCOUNT_RISK_NOT_ENFORCING"


def test_on_the_lanes_own_resting_dollars_still_count(a, on):
    """Lane-local, not account arithmetic: the published drawdown figure
    plus this bot's own resting bids may not pass the published maximum."""
    e, v, box = a
    d = doc(fixture("l5_account_snapshot_open.json"), used="2.60")
    d["account_risk"]["portfolio_drawdown"]["max_drawdown_usd"] = "3.00"
    box["doc"] = d
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    assert sent(v) == []


def test_on_a_stale_snapshot_stops_new_bids_and_cancels_and_completions_go(
        a, on):
    e, v, box = a
    box["doc"] = doc(fixture("l5_account_snapshot_open.json"))
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    e.place(S2, "YES", D("0.30"), D("1"), "rn1_open")
    assert len(sent(v)) == 2
    fill(e, S1, "YES", "0.55")
    #: the publisher's tick stops: the record is served, the snapshot ages
    box["doc"] = doc(fixture("l5_account_snapshot_open.json",
                             now() - dt.timedelta(seconds=SNAP.MAX_AGE_S + 1)))
    assert fresh(e)["reason"] == "ACCOUNT_SNAPSHOT:STALE"
    e.place(S2, "NO", D("0.10"), D("1"), "rn1_open")
    assert (S2, "NO", "0.10") not in sent(v)
    e.place(S1, "NO", D("0.40"), D("1"), "two_sided_complete")
    assert sent(v)[-1] == (S1, "NO", "0.40")
    e.cancel_all_own("test")
    assert not any(o["open"] for mk in e.b.d["markets"].values()
                   for o in mk["orders"].values())


def test_the_cancel_path_never_reads_the_snapshot():
    for fn in (M.Engine.cancel_all_own, M.Engine._cancel_all_own,
               M.Engine.on_sigterm):
        src = inspect.getsource(fn)
        assert "SNAP." not in src and "account_risk" not in src
    whole = inspect.getsource(M)
    assert whole.count("SNAP.evaluate(") == 1
    assert whole.count("SNAP.permits(") == 2     # account, lane budget


# ------------------------------------------------ disjoint lane budgets

BTC5M = "BTC5M"


def budgets(mine="0.5", other="0.4", room=OPEN_HEADROOM):
    q = D("0.0001")
    return {"basis": "headroom.new_exposure_usd", "basis_usd": room,
            "shares": {BTC5M: other, M.LANE: mine},
            "budgets_usd": {
                BTC5M: str((D(room) * D(other)).quantize(q)),
                M.LANE: str((D(room) * D(mine)).quantize(q))}}


def test_the_lane_budget_is_off_by_default(a, on):
    e, v, box = a
    box["doc"] = doc(fixture("l5_account_snapshot_open.json",
                             **{SNAP.BUDGETS_KEY: budgets()}))
    r = fresh(e)
    assert r["ok"] and r["loss_room_usd"] == OPEN_HEADROOM
    assert "lane_budget_usd" not in r


def test_on_the_lane_is_held_to_its_share_and_the_shares_are_disjoint(
        a, on, monkeypatch):
    e, v, box = a
    monkeypatch.setenv(SNAP.LANE_BUDGET_ENV, "1")
    box["doc"] = doc(fixture("l5_account_snapshot_open.json",
                             **{SNAP.BUDGETS_KEY: budgets()}))
    r = fresh(e)
    assert r["ok"] is True
    assert r["account_headroom_usd"] == OPEN_HEADROOM
    assert r["loss_room_usd"] == r["lane_budget_usd"] == "23.4500"
    other = SNAP.evaluate(box["doc"], now=now(), lane=BTC5M)
    assert other["lane_budget_usd"] == "18.7600"
    assert D(r["lane_budget_usd"]) + D(other["lane_budget_usd"]) \
        <= D(OPEN_HEADROOM)


def test_on_the_budget_bounds_everything_the_lane_has_resting(
        a, on, monkeypatch, capsys):
    e, v, box = a
    monkeypatch.setenv(SNAP.LANE_BUDGET_ENV, "1")
    #: 1% of 46.90 = 0.4690 for this lane
    box["doc"] = doc(fixture("l5_account_snapshot_open.json", **{
        SNAP.BUDGETS_KEY: budgets(mine="0.01")}))
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")      # over on its own
    assert sent(v) == []
    assert kinds(capsys, "place_refused_account_risk")[0]["reason"] == \
        "ACCOUNT_SNAPSHOT:LANE_BUDGET_EXCEEDED"
    e.place(S1, "YES", D("0.30"), D("1"), "rn1_open")      # fits
    assert sent(v) == [(S1, "YES", "0.30")]
    e.place(S2, "YES", D("0.30"), D("1"), "rn1_open")      # 0.60 in all
    assert sent(v) == [(S1, "YES", "0.30")]


@pytest.mark.parametrize("blk, why", [
    (None, "LANE_BUDGET_NOT_PUBLISHED"),
    ({"error": "LANE_SHARES_SUM_OVER_ONE"}, "LANE_BUDGET_UNREADABLE"),
    ({"shares": {BTC5M: "0.5"}, "budgets_usd": {BTC5M: "23.45"}},
     "LANE_BUDGET_NOT_FOR_THIS_LANE"),
])
def test_on_a_lane_without_a_usable_budget_is_refused(
        a, on, monkeypatch, blk, why):
    e, v, box = a
    monkeypatch.setenv(SNAP.LANE_BUDGET_ENV, "1")
    over = {} if blk is None else {SNAP.BUDGETS_KEY: blk}
    box["doc"] = doc(fixture("l5_account_snapshot_open.json", **over))
    assert fresh(e)["reason"] == "ACCOUNT_SNAPSHOT:%s" % why
    e.place(S1, "YES", D("0.10"), D("1"), "rn1_open")
    assert sent(v) == []


def test_a_completion_is_not_exempted_from_the_lanes_own_checks(a, on):
    """The snapshot adds no refusal to a completion and removes none: with
    a stale snapshot the completion still goes through `place`, and the
    stale-completion and final gates still see it."""
    e, v, box = a
    seen = []
    orig = M.Engine.stale_completion_block

    def spy(self, slug, side, qty):
        seen.append((slug, side))
        return orig(self, slug, side, qty)
    box["doc"] = doc(fixture("l5_account_snapshot_open.json"))
    e.place(S1, "YES", D("0.55"), D("1"), "rn1_open")
    fill(e, S1, "YES", "0.55")
    box["doc"] = doc(fixture("l5_account_snapshot_open.json",
                             now() - dt.timedelta(seconds=120)))
    src = inspect.getsource(M.Engine.place)
    assert "SNAP." not in src                 # no bypass was added to place
    e.place(S1, "NO", D("0.40"), D("1"), "two_sided_complete")
    assert sent(v)[-1] == (S1, "NO", "0.40")
