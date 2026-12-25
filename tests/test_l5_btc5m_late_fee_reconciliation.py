"""A commission the venue states AFTER a BTC5m settlement was recorded.

A settlement is recorded once and never rewritten, and the orders of a
settled market are terminal, so nothing read their rows again. With dynamic
payoff sizing on the record carries its fee inside its cost: a commission
recorded at 0.02 (stated, or the formula estimate) and corrected to 0.01
afterwards left the record a cent from what the account booked, beyond the
0.005 tolerance, and the lane-versus-account comparison then refused every
later window of the campaign (CAMPAIGN_LEDGER_NOT_RECONCILED).

`Btc5mExecutor.reconcile_settled_fees` reads OUR orders back by exact venue
id and, where the venue's own row states a different commission, appends a
durable adjustment entry (`X.FEE_ADJUSTMENTS`) and writes the commission on
the order row as an order read does. What is proved here:

  1. three consecutive Sessions on one simulated venue, ledger, campaign and
     reservation path, with the first commission 0.01, 0.02 or not stated:
     with the recheck taken out 3, 1 and 1 windows trade; with it all three
     trade in every case at the same -0.0200 a window, with nothing left
     resting or reserved;
  2. the adjustment: one entry per restatement, keyed by market and venue
     order id, the settlement record byte-identical, a repeat a no-op, a
     later restatement superseding (never summed twice), the same figures
     after a restart, both payoff-sizing modes reading the same net;
  3. what is NOT taken as evidence, each named: a row for another order or
     another market, one that does not say which order or market it is, a
     commission absent, null or unreadable, a read that fails, a fill that
     is not the one booked, an order not terminal, two reads that differ, a
     record whose fee basis no longer adds up. The recorded figure stands;
  4. the comparisons are unchanged: tolerance 0.005, and a difference that
     is not a fee still refuses after a correction.

EVERY FIGURE HERE IS SCRIPTED. Fills at the limit price, the liquidity at a
simulated arrival, the commissions, the immediate settlement and what the
account service publishes are ASSUMPTIONS of the scenario, not evidence of
execution. Nothing here is a settled result.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.test_l5_btc5m_fee_net_stops import (          # noqa: F401
    CAP, MARKET, T0, W1, W2, _own, _risk, armed, clean_env, fill, halt,
    live, rig, verdict)
from tests.test_l5_btc5m_fee_net_stops_payoff_sizing import (
    LATER, MODES, OFF, ON, settle_pair, settled_figures, switch, wipe)
from tests.test_l5_btc5m_r10_admission import A, LANE

ADJ = X.FEE_ADJUSTMENTS
MIN = dt.timedelta(minutes=1)


# ------------------------------------------------------------ the venue

def as_served(row, fee, **over):
    """The venue's own row for one of OUR orders, in the shape the venue
    serves it (tests/fixtures/l5_1300z_incoherent_order_row.json): its id,
    its market, the YES-denominated limit and the cumulative commission.
    `over`: fields to replace; a value of `...` removes the field."""
    px = D(row["price"])
    got = {"id": row["venue_order_id"], "marketSlug": row["market"],
           "state": "ORDER_STATE_FILLED", "quantity": row["qty"],
           "price": {"value": str(px if row["side"] == C.UP else 1 - px),
                     "currency": "USD"},
           "cumQuantity": row["filled_qty"], "leavesQuantity": "0",
           X.FEE_FIELD: {"value": fee, "currency": "USD"}}
    got.update(over)
    return {k: v for k, v in got.items() if v is not ...}


class Served:
    """What `transport.order(id)` answers: one scripted answer per id, or a
    list of them in turn (the last one repeats). An exception is raised.
    Every read is counted."""

    def __init__(self, ex):
        self.rows, self.reads = {}, []
        ex.transport.order = self

    def __call__(self, vid):
        self.reads.append(vid)
        got = self.rows[vid]
        if isinstance(got, list):
            got = got.pop(0) if len(got) > 1 else got[0]
        if isinstance(got, BaseException):
            raise got
        return dict(got) if isinstance(got, dict) else got


def crossing(ex, market):
    """The crossing order of `settle_pair`'s position."""
    (row,) = [r for r in ex._ledger["orders"].values()
              if r["market"] == market and r["post_only"] is False]
    return row


def text(ex):
    return json.dumps(ex._ledger, sort_keys=True)


def figures(ex):
    """Everything a loss limit reads of W1, and the recorded figures."""
    h = ex.settled_history()[W1]
    return dict(settled_figures(ex, None), pnl=h["pnl"],
                actual=h.get("pnl_at_actual_fees"))


def corrected(stated, later, mode, rig, monkeypatch):
    """The matched pair settled under `mode` with the commission `stated`,
    then the venue's row states `later` and the ledger reconciles."""
    switch(monkeypatch, mode)
    ex = rig.ex
    wipe(ex), ex._ledger.pop(ADJ, None)
    rec = settle_pair(stated)(ex)
    venue = Served(ex)
    row = crossing(ex, W1)
    venue.rows[row["venue_order_id"]] = as_served(row, later)
    return ex, rec, row, venue


# ============================================== 2. the adjustment itself

@pytest.mark.parametrize("stated", ["0.02", None], ids=["stated", "estimate"])
def test_a_lower_commission_is_reconciled_and_both_modes_read_the_same(
        rig, monkeypatch, stated):
    """Recorded at 0.02 (stated, or the formula estimate of an order with
    no commission yet); the venue's row then states 0.01. Both modes read
    -0.01, and the settlement record is not touched."""
    halt(monkeypatch, stop_consecutive_losses=2,
         stop_loss_per_window_usd="0.01")
    got = {}
    for mode in MODES:
        ex, rec, row, venue = corrected(stated, "0.01", mode, rig,
                                        monkeypatch)
        before = figures(ex)
        assert before["net"] == D("-0.02") and before["actual"] is None
        assert before["pnl"] == (D("-0.02") if mode else D("0"))
        out = ex.reconcile_settled_fees([W1])
        assert out["ok"] and out["changed"] == [W1], out
        assert out["orders"][row["client_order_id"]] == X.FEE_ADJUSTED_DOWN
        #: a lower commission is read twice; the maker order once
        assert out["reads"] == 3
        assert ex._ledger["settled"][W1] == rec            # as recorded
        got[mode] = figures(ex)
        assert got[mode]["pnl"] == before["pnl"]
        (entry,) = ex.fee_adjustments(W1)
        assert entry == {
            "market": W1, "venue_order_id": row["venue_order_id"],
            "client_order_id": row["client_order_id"], "seq": 1,
            "recorded_fee": "0.02", "recorded_was_estimate": stated is None,
            "from_fee": stated, "corrected_fee": "0.01",
            "direction": X.FEE_ADJUSTED_DOWN, "row_fee": stated,
            "source": X.FEE_EVIDENCE_SOURCE, "reads": 2,
            "venue_state": "ORDER_STATE_FILLED", "cum_qty": "0.5",
            "settled_at": rec["settled_at"], "at": T0.isoformat()}
        #: A LOWER COMMISSION IS NOT WRITTEN ON THE ORDER ROW: a reader
        #: that does not know the adjustments stays on the recorded figure
        assert row.get("venue_fees") == stated
        assert "venue_fees_corrections" not in row
        assert "venue_fees_terminal" not in row
        #: and the row's fee and the entry are ONE fee, not two: with the
        #: switch off the record is 0.00 and the net is -0.01, not -0.03
    for mode in MODES:
        assert got[mode]["net"] == got[mode]["day"] == D("-0.01")
        assert got[mode]["by_market"] == {W1: D("-0.01")}
        assert got[mode]["lost"] == D("0.01")
        assert got[mode]["room"] == CAP - D("0.01")
        assert got[mode]["losses_in_a_row"] == 1
    #: the record at the venue's commission, only where the record carries
    #: a fee; the fee-less record of the other mode has nothing to restate
    assert got[ON]["actual"] == D("-0.01") and got[OFF]["actual"] is None
    strip = ("pnl", "actual")
    assert {k: v for k, v in got[OFF].items() if k not in strip} \
        == {k: v for k, v in got[ON].items() if k not in strip}


def test_without_an_adjustment_the_ledger_has_no_such_section(rig):
    ex = rig.ex
    settle_pair()(ex)
    assert ex._save_or_halt()
    assert ADJ not in ex._ledger and ADJ not in rig.disk()
    assert sorted(rig.disk()) == ["halt_kind", "halted_reason", "inventory",
                                  "orders", "settled", "version"]
    assert ex.fee_adjustments() == []
    assert "pnl_at_actual_fees" not in ex.settled_history()[W1]


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
def test_the_same_evidence_again_writes_nothing(rig, monkeypatch, mode):
    """Applied N times == applied once: one entry, the same ledger text,
    the same figures."""
    ex, _rec, row, venue = corrected("0.02", "0.01", mode, rig, monkeypatch)
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    once, read = text(ex), figures(ex)
    disk = json.dumps(rig.disk(), sort_keys=True)
    for _ in range(4):
        out = ex.reconcile_settled_fees([W1])
        assert out["ok"] and out["changed"] == [], out
        assert out["orders"][row["client_order_id"]] == X.FEE_UNCHANGED
        assert out["reads"] == 2                   # one read an order
    assert text(ex) == once and figures(ex) == read
    assert json.dumps(rig.disk(), sort_keys=True) == disk
    assert len(ex.fee_adjustments()) == 1


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
def test_a_higher_commission_is_applied_on_one_read(rig, monkeypatch, mode):
    ex, rec, row, venue = corrected("0.02", "0.03", mode, rig, monkeypatch)
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] == X.FEE_ADJUSTED_UP
    assert out["reads"] == 2 and out["changed"] == [W1]
    got = figures(ex)
    assert got["net"] == got["day"] == D("-0.03")
    assert got["room"] == CAP - D("0.03")
    assert got["actual"] == (D("-0.03") if mode else None)
    assert ex._ledger["settled"][W1] == rec
    (entry,) = ex.fee_adjustments()
    assert (entry["recorded_fee"], entry["corrected_fee"], entry["reads"],
            entry["direction"]) == ("0.02", "0.03", 1, X.FEE_ADJUSTED_UP)


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
def test_down_then_up_supersedes_and_is_never_summed(rig, monkeypatch, mode):
    """0.02 recorded, 0.01, then 0.03: the last statement stands for the
    order. Two entries, both carrying the fee recorded at settlement."""
    ex, rec, row, venue = corrected("0.02", "0.01", mode, rig, monkeypatch)
    vid = row["venue_order_id"]
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    assert figures(ex)["net"] == D("-0.01")
    venue.rows[vid] = as_served(row, "0.03")
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    got = figures(ex)
    assert got["net"] == got["day"] == D("-0.03")
    assert got["actual"] == (D("-0.03") if mode else None)
    one, two = ex.fee_adjustments(W1)
    assert (one["seq"], one["recorded_fee"], one["from_fee"],
            one["corrected_fee"]) == (1, "0.02", "0.02", "0.01")
    assert (two["seq"], two["recorded_fee"], two["from_fee"],
            two["corrected_fee"]) == (2, "0.02", "0.01", "0.03")
    #: the row is only ever raised: 0.02 stood through the 0.01
    assert (one["row_fee"], two["row_fee"]) == ("0.02", "0.03")
    assert row["venue_fees"] == row["venue_fees_terminal"] == "0.03"
    assert row["venue_fees_corrections"] == [
        {"from": "0.02", "to": "0.03", "venue_state": "ORDER_STATE_FILLED"}]
    #: and back down again to what was recorded: no credit, no debit
    venue.rows[vid] = as_served(row, "0.02")
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    got = figures(ex)
    assert got["net"] == D("-0.02") and len(ex.fee_adjustments()) == 3
    assert got["actual"] == (D("-0.02") if mode else None)
    assert ex._ledger["settled"][W1] == rec
    assert row["venue_fees"] == "0.03"            # never lowered


def test_an_estimate_confirmed_at_the_same_amount_moves_no_figure(
        rig, monkeypatch):
    ex, _rec, row, venue = corrected(None, "0.02", ON, rig, monkeypatch)
    before = figures(ex)
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] == X.FEE_CONFIRMED
    assert out["ok"] and out["changed"] == []
    (entry,) = ex.fee_adjustments()
    assert entry["recorded_was_estimate"] and entry["from_fee"] is None
    assert dict(figures(ex), actual=None) == before
    assert figures(ex)["actual"] == D("-0.02")


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
@pytest.mark.parametrize("when", ["before_correction", "after_correction",
                                  "both"])
def test_a_restart_reads_the_same_figures(rig, monkeypatch, mode, when):
    """Restarted between the settlement and the correction, between the
    correction and the next gate, or both: the adjustment is in the ledger
    file and the figures are the same."""
    ex, rec, row, venue = corrected("0.02", "0.01", mode, rig, monkeypatch)
    vid, coid = row["venue_order_id"], row["client_order_id"]
    assert ex._save_or_halt()
    if when != "after_correction":
        ex = rig.restart()
        ex.transport.order = venue
        assert figures(ex)["net"] == D("-0.02")
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    want, entries = figures(ex), ex.fee_adjustments()
    assert want["net"] == D("-0.01")
    assert rig.disk()[ADJ][W1][0]["venue_order_id"] == vid
    if when != "before_correction":
        ex = rig.restart()
        ex.transport.order = venue
    assert ex._ledger_ok and figures(ex) == want
    assert ex.fee_adjustments() == entries
    assert ex._ledger["settled"][W1] == rec
    #: and the evidence read again after the restart is still a no-op
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][coid] == X.FEE_UNCHANGED and out["changed"] == []
    assert figures(ex) == want and len(ex.fee_adjustments()) == 1


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
@pytest.mark.parametrize("bad", [
    "GONE", "x", [], {W1: "x"}, {W1: ["x"]}, {W1: [{"corrected_fee": "0"}]},
    {W1: 7}], ids=["gone", "text", "list", "market_text", "entry_text",
                   "entry_unkeyed", "market_number"])
def test_a_section_lost_or_unreadable_after_a_lower_commission(
        rig, monkeypatch, mode, bad):
    """A verified LOWER commission, then the section disappears (as when a
    release that does not know it rewrites the ledger) or cannot be read.
    Nothing crashes and nothing is read favourably: every figure is back
    at the recorded 0.02, the account comparison refuses as it did before
    the correction, and nothing is appended to a section that cannot be
    read. The ledger itself stays readable."""
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    ex, rec, row, venue = corrected("0.02", "0.01", mode, rig, monkeypatch)
    recorded = figures(ex)
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    assert figures(ex)["net"] == D("-0.01")
    doc = rig.disk()
    if bad == "GONE":
        del doc[ADJ]
    else:
        doc[ADJ] = bad
    with open(rig.path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    again = rig.restart()
    again.transport.order = venue
    assert again._ledger_ok and again.halted_reason is None
    assert figures(again) == recorded and recorded["net"] == D("-0.02")
    assert again.fee_adjustments() == []
    assert again._ledger["settled"][W1] == rec
    if mode:
        bad_ = RUN.campaign_reconciliation(_own(again), _risk({W1: "-0.01"}),
                                           LATER)
        assert bad_["why"] == "CAMPAIGN_LEDGER_NOT_RECONCILED"
        assert bad_["failed"] == {W1: "DIFFERS:own=-0.020,account=-0.01"}
    out = again.reconcile_settled_fees([W1])
    if bad == "GONE":
        #: the evidence is still at the venue: read again, recorded again
        assert out["changed"] == [W1]
        assert figures(again)["net"] == D("-0.01")
    else:
        assert out["markets"] == {W1: "FEE_ADJUSTMENTS_UNREADABLE"}
        assert out["changed"] == [] and out["reads"] == 0
        assert figures(again) == recorded
        assert again._ledger[ADJ] == bad                   # kept as found


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
def test_a_reader_without_the_section_never_understates_a_higher_fee(
        rig, monkeypatch, mode):
    """A HIGHER commission is also written on the order row's own fee
    field, which the readers before this change already count. So the same
    ledger WITHOUT the section -- what a release that does not know it
    keeps after its first write -- still reads the higher fee, once; and
    with the section it is counted once, not twice. A LOWER commission
    after it never lowers the row again."""
    ex, rec, row, venue = corrected("0.02", "0.03", mode, rig, monkeypatch)
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    with_section = figures(ex)
    assert with_section["net"] == with_section["day"] == D("-0.03")
    assert with_section["lost"] == D("0.03")
    assert row["venue_fees"] == "0.03"
    for _ in range(3):                                     # duplicates
        assert ex.reconcile_settled_fees([W1])["changed"] == []
    assert figures(ex) == with_section
    assert len(ex.fee_adjustments()) == 1
    again = rig.restart()
    again.transport.order = venue
    assert figures(again) == with_section                  # one charge
    assert again.reconcile_settled_fees([W1])["changed"] == []
    #: the section dropped: the row alone carries the 0.03
    kept = again._ledger.pop(ADJ)
    without = figures(again)
    assert without["net"] == without["day"] == D("-0.03")
    assert without["lost"] == D("0.03") and without["actual"] is None
    again._ledger[ADJ] = kept
    #: then a verified 0.01: the entry says 0.01, the row keeps 0.03
    venue.rows[row["venue_order_id"]] = as_served(
        again._ledger["orders"][row["client_order_id"]], "0.01")
    assert again.reconcile_settled_fees([W1])["changed"] == [W1]
    assert figures(again)["net"] == D("-0.01")
    assert again._ledger["orders"][row["client_order_id"]][
        "venue_fees"] == "0.03"
    again._ledger.pop(ADJ)
    assert figures(again)["net"] == D("-0.03")             # stricter


def test_a_correction_that_is_not_on_disk_is_not_read(rig, monkeypatch):
    """The ledger write fails: the adjustment is taken out of memory again,
    the call says so, and every figure is the recorded one. Nothing is
    judged on a correction a restart would not find."""
    ex, rec, row, venue = corrected("0.02", "0.01", ON, rig, monkeypatch)
    assert ex._save_or_halt()
    before, read, disk = text(ex), figures(ex), rig.disk()

    def fail():
        raise OSError("disk")
    monkeypatch.setattr(ex, "_save", fail)
    out = ex.reconcile_settled_fees([W1])
    assert (out["ok"], out["reason"], out["changed"]) \
        == (False, "LEDGER_NOT_WRITTEN", [])
    assert ex.fee_adjustments() == [] and ADJ not in ex._ledger
    assert ex._ledger["orders"][row["client_order_id"]] == json.loads(
        before)["orders"][row["client_order_id"]]
    assert figures(ex)["net"] == read["net"] == D("-0.02")
    assert rig.disk() == disk
    assert figures(rig.restart())["net"] == D("-0.02")


# ======================================= 3. what is NOT taken as evidence

OTHER = "cpc-btc-updown-5m-2026-11-11-1140z"
REFUSED = [
    ("another_order", dict(id="v-somebody-else"), "ORDER_ID_MISMATCH"),
    ("order_not_named", dict(id=...), "ORDER_ID_NOT_STATED"),
    ("another_market", dict(marketSlug=OTHER), "ORDER_MARKET_MISMATCH"),
    ("market_not_named", dict(marketSlug=...), "ORDER_MARKET_NOT_STATED"),
    ("another_quantity", dict(quantity="0.7"), "ORDER_QUANTITY_MISMATCH"),
    ("another_limit", dict(price={"value": "0.40"}), "ORDER_LIMIT_MISMATCH"),
    ("another_side", dict(outcomeSide="OUTCOME_SIDE_YES"),
     "ORDER_SIDE_MISMATCH"),
    ("commission_absent", {X.FEE_FIELD: ...}, "COMMISSION_NOT_STATED"),
    ("commission_null", {X.FEE_FIELD: None}, "COMMISSION_NOT_STATED"),
    ("commission_null_value", {X.FEE_FIELD: {"value": None}},
     "COMMISSION_UNREADABLE"),
    ("commission_not_a_number", {X.FEE_FIELD: "n/a"},
     "COMMISSION_UNREADABLE"),
    ("commission_negative", {X.FEE_FIELD: "-0.01"}, "COMMISSION_UNREADABLE"),
    ("fill_not_stated", dict(cumQuantity=...), "FILL_NOT_STATED"),
    ("fill_below_recorded", dict(cumQuantity="0.3"), "FILL_BELOW_RECORDED"),
    ("fill_above_recorded", dict(quantity="0.5", cumQuantity="0.5"), None),
    ("not_terminal", dict(state="ORDER_STATE_PARTIALLY_FILLED"),
     "ORDER_NOT_TERMINAL"),
    ("cancel_pending", dict(state="ORDER_STATE_PENDING_CANCEL"),
     "ORDER_NOT_TERMINAL"),
    ("leaves_remain", dict(leavesQuantity="0.1"), "ORDER_NOT_TERMINAL"),
]


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
@pytest.mark.parametrize("over, why", [r[1:] for r in REFUSED],
                         ids=[r[0] for r in REFUSED])
def test_a_lower_commission_without_full_evidence_is_not_applied(
        rig, monkeypatch, mode, over, why):
    """The venue's row would state 0.01 against the 0.02 recorded, but
    something about it is missing or conflicts with the ledger. Nothing is
    written and every figure stays where it was."""
    ex, rec, row, venue = corrected("0.02", "0.01", mode, rig, monkeypatch)
    if why is None:
        #: a fill LARGER than the one booked: the order row itself is made
        #: larger than its booked fill, and the venue says all of it filled
        row["qty"], why = "0.7", "FILL_ABOVE_RECORDED"
        row["state"] = X.CANCELLED
        over = dict(quantity="0.7", cumQuantity="0.7")
    venue.rows[row["venue_order_id"]] = as_served(row, "0.01", **over)
    assert ex._save_or_halt()
    before, read, disk = text(ex), figures(ex), rig.disk()
    out = ex.reconcile_settled_fees([W1])
    assert out["ok"] and out["changed"] == [], out
    assert out["orders"][row["client_order_id"]] == why
    assert text(ex) == before and rig.disk() == disk
    assert figures(ex) == read and read["net"] == D("-0.02")
    assert ADJ not in ex._ledger and ex.fee_adjustments() == []


@pytest.mark.parametrize("answer, why", [
    (ConnectionError("down"), "ORDER_READ_FAILED:ConnectionError"),
    (None, "ORDER_ROW_UNREADABLE"),
    ("FILLED", "ORDER_ROW_UNREADABLE"),
    ({}, "ORDER_ID_NOT_STATED"),
], ids=["read_fails", "nothing", "not_a_row", "empty_row"])
def test_a_read_that_gives_no_row_changes_nothing(rig, monkeypatch, answer,
                                                  why):
    ex, _rec, row, venue = corrected("0.02", "0.01", ON, rig, monkeypatch)
    venue.rows[row["venue_order_id"]] = answer
    before, read = text(ex), figures(ex)
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] == why and out["ok"]
    assert text(ex) == before and figures(ex) == read


@pytest.mark.parametrize("second", [
    "0.00", "0.02", ConnectionError("down"), "other_order", "no_fee"])
def test_two_reads_that_disagree_are_not_evidence(rig, monkeypatch, second):
    """The first read states 0.01; the second states something else, fails,
    or is not about this order. No lower commission is taken."""
    ex, _rec, row, venue = corrected("0.02", "0.01", ON, rig, monkeypatch)
    again = (second if isinstance(second, BaseException) else
             as_served(row, "0.01", id="v-somebody-else")
             if second == "other_order" else
             as_served(row, "0.01", **{X.FEE_FIELD: ...})
             if second == "no_fee" else as_served(row, second))
    vid = row["venue_order_id"]
    venue.rows[vid] = [as_served(row, "0.01"), again]
    before, read = text(ex), figures(ex)
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] == "EVIDENCE_READS_DISAGREE"
    assert venue.reads.count(vid) == 2 and out["changed"] == []
    assert text(ex) == before and figures(ex) == read


def test_a_record_whose_fee_basis_no_longer_adds_up_takes_no_credit(
        rig, monkeypatch):
    """The record was written with the taker-fee booking floor OFF (0.01
    stated and booked). With the floor turned on afterwards the rows book
    the 0.02 formula fee, which is not the fee inside the record: the rows
    and the record disagree, so a lower commission is not taken. A higher
    one still is."""
    ex, rec, row, venue = corrected("0.01", "0.00", ON, rig, monkeypatch)
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    before = text(ex)
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] \
        == "SETTLED_FEE_BASIS_DISAGREES"
    assert text(ex) == before
    venue.rows[row["venue_order_id"]] = as_served(row, "0.04")
    out = ex.reconcile_settled_fees([W1])
    #: no entry (the fee the order was recorded with cannot be
    #: established); the row is raised, where every reader counts it
    assert out["orders"][row["client_order_id"]] == X.FEE_RAISED_ON_ROW
    assert out["changed"] == [W1] and ex.fee_adjustments() == []
    assert row["venue_fees"] == "0.04"
    assert ex.settled_history()[W1]["net_pnl"] == D("-0.04")
    assert ex._ledger["settled"][W1] == rec


def test_with_the_booking_floor_a_lower_commission_is_recorded_not_booked(
        rig, monkeypatch):
    """TAKER_FEE_BOOKING_FLOOR on, as that switch has always meant: a
    crossing order is never booked below the formula fee. The venue's 0.01
    is recorded and kept; the figures stay at the 0.02."""
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    for mode in MODES:
        ex, _rec, row, venue = corrected("0.02", "0.01", mode, rig,
                                         monkeypatch)
        out = ex.reconcile_settled_fees([W1])
        assert out["orders"][row["client_order_id"]] == X.FEE_ADJUSTED_DOWN
        got = figures(ex)
        assert got["net"] == got["day"] == D("-0.02")
        assert got["room"] == CAP - D("0.02")
        assert got["actual"] == (D("-0.02") if mode else None)
    #: A KNOWN LIMIT, pinned: under that switch the lane still books 0.02
    #: where the account booked the 0.01, so the comparison refuses
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    bad = RUN.campaign_reconciliation(_own(ex), _risk({W1: "-0.01"}), LATER)
    assert bad["why"] == "CAMPAIGN_LEDGER_NOT_RECONCILED"
    assert bad["failed"] == {W1: "DIFFERS:own=-0.020,account=-0.01"}


HIGHER_REFUSED = [
    ("another_order", dict(id="v-somebody-else"), "ORDER_ID_MISMATCH"),
    ("order_not_named", dict(id=...), "ORDER_ID_NOT_STATED"),
    ("another_market", dict(marketSlug=OTHER), "ORDER_MARKET_MISMATCH"),
    ("market_not_named", dict(marketSlug=...), "ORDER_MARKET_NOT_STATED"),
    ("another_quantity", dict(quantity="0.7"), "ORDER_QUANTITY_MISMATCH"),
    ("commission_absent", {X.FEE_FIELD: ...}, "COMMISSION_NOT_STATED"),
    ("commission_null", {X.FEE_FIELD: None}, "COMMISSION_NOT_STATED"),
    ("fill_not_stated", dict(cumQuantity=...), "FILL_NOT_STATED"),
    ("fill_below_recorded", dict(cumQuantity="0.3"), "FILL_BELOW_RECORDED"),
    ("fill_above_the_order", dict(cumQuantity="0.6"),
     "FILL_ABOVE_ORDER_QUANTITY"),
]


@pytest.mark.parametrize("mode", MODES, ids=["off", "on"])
@pytest.mark.parametrize("over, why", [r[1:] for r in HIGHER_REFUSED],
                         ids=[r[0] for r in HIGHER_REFUSED])
def test_a_higher_commission_is_taken_only_for_this_exact_order(
        rig, monkeypatch, mode, over, why):
    """A HIGHER commission needs fewer proofs than a lower one, not none:
    the row must name this order and this market, state the commission,
    and state a fill that is not below the booked one and not above the
    order's quantity. Otherwise nothing is written."""
    ex, _rec, row, venue = corrected("0.02", "0.03", mode, rig, monkeypatch)
    venue.rows[row["venue_order_id"]] = as_served(row, "0.03", **over)
    before, read = text(ex), figures(ex)
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] == why
    assert out["changed"] == [] and text(ex) == before
    assert figures(ex) == read and read["net"] == D("-0.02")


def test_a_higher_commission_on_a_larger_fill_within_the_order_is_taken(
        rig, monkeypatch):
    """The order was for 0.7 and 0.5 is booked; the venue's row says 0.6
    filled at a commission of 0.03. Not below the booked fill and not above
    the order: the higher commission is applied (it only adds loss). The
    same row stating a LOWER commission is not: the fill is not the one
    booked."""
    ex, _rec, row, venue = corrected("0.02", "0.03", ON, rig, monkeypatch)
    row["qty"], row["state"] = "0.7", X.CANCELLED
    vid = row["venue_order_id"]
    venue.rows[vid] = as_served(row, "0.01", cumQuantity="0.6",
                                state="ORDER_STATE_CANCELED")
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] == "FILL_ABOVE_RECORDED"
    venue.rows[vid] = as_served(row, "0.03", cumQuantity="0.6",
                                state="ORDER_STATE_CANCELED")
    out = ex.reconcile_settled_fees([W1])
    assert out["orders"][row["client_order_id"]] == X.FEE_ADJUSTED_UP
    assert figures(ex)["net"] == D("-0.03")


def test_a_bare_change_of_the_row_is_not_an_adjustment(rig, monkeypatch):
    """A lower figure on the order row with NO adjustment entry (no
    production path writes one after a settlement) does not improve a
    record that carries its fee, exactly as before. And an entry whose
    order row no longer states what it stated when the entry was written,
    or that names another market or order, is not read."""
    ex, _rec, row, venue = corrected("0.02", "0.01", ON, rig, monkeypatch)
    row["venue_fees"] = "0.01"
    got = figures(ex)
    assert got["net"] == D("-0.02") and got["actual"] is None
    row["venue_fees"] = "0.02"
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    assert figures(ex)["net"] == D("-0.01")
    for tampered in ("0.00", "0.01", None):
        row["venue_fees"] = tampered
        got = figures(ex)
        assert got["net"] == D("-0.02") and got["actual"] is None
    row["venue_fees"] = "0.02"
    entry = ex._ledger[ADJ][W1][0]
    for key, wrong in (("market", W2), ("venue_order_id", "v-other"),
                       ("client_order_id", "b5m-nobody"),
                       ("recorded_fee", "x"), ("corrected_fee", "x"),
                       ("row_fee", "0.03")):
        kept, entry[key] = entry[key], wrong
        got = figures(ex)
        assert got["net"] == D("-0.02") and got["actual"] is None, key
        entry[key] = kept
    assert figures(ex)["net"] == D("-0.01")


def test_an_adjustment_is_scoped_to_its_market_and_order(rig, monkeypatch):
    """Two settled markets with the same position. Only the orders of the
    market asked about are read, and only that market's figure moves. A
    market that is not settled is not read at all."""
    switch(monkeypatch, ON)
    ex = rig.ex
    settle_pair("0.02", market=W1)(ex)
    settle_pair("0.02", market=W2)(ex)
    fill(ex, MARKET, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    venue = Served(ex)
    for m in (W1, W2, MARKET):
        r = crossing(ex, m)
        venue.rows[r["venue_order_id"]] = as_served(r, "0.01")
    out = ex.reconcile_settled_fees([W2, MARKET])
    assert out["changed"] == [W2]
    assert out["markets"] == {MARKET: "MARKET_NOT_SETTLED"}
    assert set(venue.reads) == {r["venue_order_id"]
                                for r in ex._ledger["orders"].values()
                                if r["market"] == W2}
    assert ex.day_settled_by_market(LATER) == {W1: D("-0.02"),
                                               W2: D("-0.01")}
    assert ex.fee_adjustments(W1) == []
    assert [e["market"] for e in ex.fee_adjustments()] == [W2]
    #: the unsettled market's order keeps what its row said
    assert crossing(ex, MARKET)["venue_fees"] == "0.02"


def test_an_unsettled_window_keeps_its_conservative_estimate(
        rig, monkeypatch):
    """The pending side is not touched: a working crossing order is still
    reserved at the formula fee, before and after an adjustment in an
    earlier market."""
    ex, _rec, row, venue = corrected("0.02", "0.01", ON, rig, monkeypatch)
    fill(ex, MARKET, C.UP, "1", "0.47", taker=True, filled="0.5")
    before = (ex.pending_worst_case_usd(None), ex._working_fees(MARKET),
              ex.fees_paid(MARKET), ex.market_worst_loss(
                  MARKET, LATER, [], _before=ex.inventory(MARKET),
                  fees=True))
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    assert before == (ex.pending_worst_case_usd(None),
                      ex._working_fees(MARKET), ex.fees_paid(MARKET),
                      ex.market_worst_loss(
                          MARKET, LATER, [], _before=ex.inventory(MARKET),
                          fees=True))
    assert before[1] == {MARKET: {C.UP: D("0.02")}}


def test_order_reads_are_bounded_and_crossing_orders_come_first(
        rig, monkeypatch):
    switch(monkeypatch, ON)
    ex = rig.ex
    for _ in range(X.SETTLED_FEE_READS_MAX + 3):
        fill(ex, W1, C.UP, "0.1", "0.47")
    taker = fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    ex.settle(W1, True)
    venue = Served(ex)
    for r in ex._ledger["orders"].values():
        venue.rows[r["venue_order_id"]] = as_served(
            r, "0.01" if r is taker else "0")
    out = ex.reconcile_settled_fees([W1])
    assert out["reads"] == X.SETTLED_FEE_READS_MAX == len(venue.reads)
    assert venue.reads[:2] == [taker["venue_order_id"]] * 2
    assert out["orders"][taker["client_order_id"]] == X.FEE_ADJUSTED_DOWN
    left = [v for v in out["orders"].values() if v == "NOT_READ:READ_BUDGET"]
    assert len(left) == 5 and out["changed"] == [W1]


# ====================== 4. the comparisons: unchanged, on the same reader

def test_the_tolerances_and_the_refusals_are_what_they_were():
    assert RUN.CAMPAIGN_RECON_TOLERANCE_USD == D("0.005")
    assert X.CAMPAIGN_RESULT_TOLERANCE_USD == D("0.005")
    assert X.CAMPAIGN_LOSS_MAX_USD == D("5.00")


@pytest.mark.parametrize("stated", ["0.02", None], ids=["stated", "estimate"])
def test_the_account_comparison_reads_the_record_at_the_actual_commission(
        rig, monkeypatch, stated):
    """Payoff sizing on. Recorded -0.02; the account booked -0.01 (the
    0.01 commission). Before the correction that DIFFERS; after it the
    comparison agrees. A booking that is off by more than the fee still
    refuses, at the same tolerance."""
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    ex, _rec, row, venue = corrected(stated, "0.01", ON, rig, monkeypatch)
    own = _own(ex)
    bad = RUN.campaign_reconciliation(own, _risk({W1: "-0.01"}), LATER)
    assert bad["failed"] == {W1: "DIFFERS:own=-0.020,account=-0.01"}
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    own = _own(ex)
    assert own.by_market[W1] == D("-0.01")
    assert RUN._recorded(own.history[W1], own.by_market[W1]) == D("-0.01")
    ok = RUN.campaign_reconciliation(own, _risk({W1: "-0.01"}), LATER)
    assert ok["ok"] and ok["checked"] == [W1] and not ok["failed"], ok
    assert ok["tolerance_usd"] == "0.005"
    #: nothing is added to the account figures twice
    assert RUN._own_not_in_account_ledger(own, _risk({W1: "-0.01"}))[0] == 0
    for account in ("-0.02", "-0.016", "-0.004", "0", "-0.06"):
        bad = RUN.campaign_reconciliation(own, _risk({W1: account}), LATER)
        assert not bad["ok"] and bad["why"] == "CAMPAIGN_LEDGER_NOT_RECONCILED"
        assert bad["failed"] == {
            W1: "DIFFERS:own=-0.010,account=%s" % account}
    for account in ("-0.014", "-0.006"):                  # inside 0.005
        assert RUN.campaign_reconciliation(
            own, _risk({W1: account}), LATER)["ok"]
    assert RUN.campaign_reconciliation(own, _risk({}), LATER)["failed"] \
        == {W1: "NOT_IN_THE_ACCOUNT_LEDGER"}


def test_the_owners_venue_results_read_the_same_figure(rig, monkeypatch):
    ex, _rec, row, venue = corrected("0.02", "0.01", ON, rig, monkeypatch)
    halt(monkeypatch, venue_results={W1: "-0.01"})
    v = verdict(ex, LATER)
    assert (v["reason"], v["own"]) == ("CAMPAIGN_RESULT_DISAGREES", "-0.020")
    assert ex.reconcile_settled_fees([W1])["changed"] == [W1]
    v = verdict(ex, LATER)
    assert v["ok"] and D(v["lost_usd"]) == D("0.01"), v
    assert D(v["room_usd"]) == CAP - D("0.01")
    halt(monkeypatch, venue_results={W1: "-0.05"})
    v = verdict(ex, LATER)
    assert (v["reason"], v["own"]) == ("CAMPAIGN_RESULT_DISAGREES", "-0.010")
    #: a venue figure worse than ours inside the tolerance counts as worse
    halt(monkeypatch, venue_results={W1: "-0.014"})
    assert D(verdict(ex, LATER)["lost_usd"]) == D("0.014")


# ================== 1. three windows, one venue, one ledger, one campaign
#
# The owner's reproduction (issue #251), with the expectation corrected for
# this revision. On 4d4112f31 the same three runs trade 3, 1 and 1 windows
# (the file as posted passes there). The scenario: the official small stage
# (0.50 a side, three windows), starts T0 / T0+15m / T0+30m, expiry T0+35m,
# payoff sizing ON, booking floor unset, overlap and the simple-rules
# selector absent, the mild stranded path, a scripted full 0.50 recovery.

FT0, ISSUED, CID = F.T0, F.ISSUED, F.CID
STARTS = [FT0 + dt.timedelta(minutes=15 * i) for i in range(3)]
VARIANTS = pytest.mark.parametrize(
    "initial_fee", ["0.01", "0.02", None],
    ids=["known", "revised", "estimated"])
LATE = pytest.mark.parametrize("initial_fee", ["0.02", None],
                               ids=["revised", "estimated"])
SAT_OUT = "CAMPAIGN_LEDGER_NOT_RECONCILED"
EVENT = "L5_BTC5M_LATE_FEE_RECONCILIATION"


@pytest.fixture
def lane(monkeypatch):
    """The owner's fixture, as posted."""
    stage = dict(stage="0.5x3", contracts="0.50", windows="3",
                 scaling="OPEN_QTY", exposure_usd="1.00", side_usd="1.00",
                 campaign_loss_usd="0.50", daily_loss_usd="4",
                 window_loss_usd="0.50", unmatched_usd="0.40",
                 taker_allowance_usd="0.04",
                 taker_allowance_per_contract_usd="0.08")
    monkeypatch.setattr(P, "STAGE_TABLE", None)
    P.set_stage(P.SMALL_STAGE, 3)
    assert P.STAGE_TABLE == stage
    kw = dict(t0=FT0, issued=ISSUED, deployment=CID, n=3,
              window_starts=list(STARTS), accumulation=True,
              loss_usd="0.50", maker_only=False, window_loss_usd="0.50",
              exposure_usd="1.00", daily_loss_usd="4", stop_k="3",
              stop_usd="0.15")
    pkg = P.build(campaign_id=CID, accumulation_all=True, dynamic_accum=True,
                  open_qty="0.50", window_loss_usd_all="0.50",
                  unmatched_usd="0.40", release_sha="0" * 40,
                  hard_expiry=FT0 + dt.timedelta(minutes=35),
                  ww_open_taker_pair_cap="1.15",
                  ww_open_taker_max_loss_usd=".04", ww_open_taker_wait_s=30,
                  ww_open_taker_move_ticks=20, **kw)
    assert not P.validate(pkg, **kw)
    arm = P.arm_set(pkg, dict(
        P.winwin_phased_vars(True, mode=2, two_sided_open=True),
        L5_BTC5M_CAMPAIGN="ON", L5_BTC5M_ACCUMULATION="ALL"))
    #: the dated fixture for strategy settings only; its authority and its
    #: older limits are never copied
    exclude = set(arm) | set(A.DOC_KEYS) | {
        "L5_BTC5M_STAGE_LIMITS", "L5_BTC5M_SIZE_AB_QTYS",
        "L5_BTC5M_SIZE_S1_LIMITS"}
    extras = {k: v for k, v in A.proposed(LANE, ".5", scaled=True).items()
              if k not in exclude and k.startswith("L5_BTC5M_")
              and not k.startswith("L5_BTC5M_HARD_EXPIRY")}
    merged = dict(arm, **extras)
    merged.pop(X.TAKER_FEE_BOOKING_FLOOR_ENV, None)
    merged[X.STRADDLE_PAYOFF_SIZING_ENV] = "ON"
    assert all(merged.get(k) in (None, "", "OFF") for k in X.OPEN_EXPERIMENTS)
    assert not P.validate(merged, **kw)
    assert not P.stage_failures(merged)
    envelope = json.loads(merged["L5_PERSISTENT_ENVELOPE"])
    assert envelope["taker_allowed"] is True
    assert A.campaign_cap(merged) == D(".50")
    assert P.CAMPAIGN_OVERLAP_ENV not in merged
    assert X.SIMPLE_RULES_ENV not in merged
    yield merged
    P.set_stage(None)


class Campaign:
    """Three production Sessions on one simulated venue, clock, ledger,
    campaign, claim and reservation path (the owner's harness).

    WHAT IS SCRIPTED, all of it an assumption: the crossing recovery order
    fills in full at its limit; the venue states `initial_fee` on it (None:
    no commission at all) until `venue_from[market]`, and 0.01 from then
    on; the window settles DOWN the moment it closes; the account service
    publishes each traded window at -0.02 from `account_from[market]` and
    at this lane's own figure before that. Both default to the moment the
    window's session returns.

    `venue_delay` / `account_delay`: seconds after that, or a function of
    the window index giving the time itself.

    `how`: "VENUE_ROW" (the venue's own order row states the corrected
    commission -- how production would see it) or "LEDGER_WRITE" (the
    reproduction's injection: the figure is written straight onto the
    ledger's order row and the venue's row never changes).
    `serve(row, market)`: what the venue answers for a crossing order of a
    settled market instead of `row` (it may raise).
    `echo_market`: whether the venue's order rows name their market, as the
    recorded real row does (the scripted venue's do not by themselves)."""

    def __init__(self, tmp_path, monkeypatch, lane, initial_fee, *,
                 how="VENUE_ROW", serve=None, echo_market=True,
                 account_net="-0.02", venue_delay=None, account_delay=None,
                 restart_before=(), recheck=True):
        self.mp, self.tmp = monkeypatch, tmp_path
        self.initial_fee = initial_fee
        self.how, self.serve, self.echo = how, serve, echo_market
        self.account_net = account_net
        self.venue_delay, self.account_delay = venue_delay, account_delay
        self.restart_before = set(restart_before)
        for k in list(os.environ):
            if k.startswith(("L5_", "PMUS_")):
                monkeypatch.delenv(k)
        extra = dict(A.SERVICE_ENV)
        extra["RAILWAY_DEPLOYMENT_ID"] = CID
        extra[READY.RUNNING_SHA_ENV] = "0" * 40
        extra["L5_SHARED_RESERVATION"] = str(tmp_path / "reserve.json")
        monkeypatch.setattr(F, "package", lambda: ({}, lane))
        if not recheck:
            #: the gate as it was: no order is read back
            monkeypatch.setattr(RUN.Session, "_late_fee_recheck",
                                lambda _self, _refusal: None)
        mild = A._lin(A.SCENARIOS["stranded_mild"])

        def path(t):
            index = max(0, min(2, int((t + 40) // 900)))
            return mild(t - index * 900)

        self.path = path
        self.sim = sim = F.Sim(tmp_path, monkeypatch, path, settle_px="0",
                               extra_env=extra)
        sim.ex._ev_waiver_fn = PROBE.evaluate
        #: {market: (lane's own figure at settlement, what the account
        #: publishes once it has the final fee)}
        self.retired, self.crosses = {}, []
        self.venue_from, self.account_from = {}, {}
        #: order reads of a market AFTER its session returned
        self.late_reads = []
        self._submit, self._order = sim.venue.submit, sim.venue.order
        positions = sim.venue.positions
        sim.venue.positions = lambda: [
            p for p in positions() if p["marketSlug"] not in self.retired]
        sim.venue.order, sim.venue.submit = self._with_fee, self._arrival
        self.windows, self.sessions = [], []

    # -- the scripted venue and account

    def _arrival(self, intent):
        response = self._submit(intent)
        if not intent["post_only"]:
            book = self.path(self.sim.clock() - FT0.timestamp())
            offer = (D(book["ask"]) if intent["side"] == "UP"
                     else 1 - D(book["bid"]))
            assert offer <= D(intent["price"])
            assert D(intent["qty"]) == D(".50")
            self.crosses.append((intent["market"], intent["reason"],
                                 intent["side"]))
            self.sim.venue.fill(response["order_id"], D(".50"))
        return response

    def _with_fee(self, oid):
        sim = self.sim
        intent = sim.venue.by_oid[oid]
        market = intent["market"]
        done = market in self.retired
        if done:
            self.late_reads.append((market, oid))
        row = self._order(oid)
        if self.echo:
            row["marketSlug"] = market
        if not intent["post_only"]:
            fee = self.initial_fee
            if self.how == "VENUE_ROW" and done \
                    and sim.clock() >= self.venue_from[market]:
                fee = "0.01"
            if fee is None:
                row.pop(X.FEE_FIELD, None)
            else:
                row[X.FEE_FIELD] = {"value": fee}
            if done and self.serve is not None:
                return self.serve(row, market)
        return row

    def published(self):
        now = self.sim.clock()
        return {m: (final if now >= self.account_from[m] else own)
                for m, (own, final) in self.retired.items()}

    def risk(self, now, own):
        results = self.published()
        total = sum(map(D, results.values()), D(0))
        doc = A._account_doc(now, D(".7604") + total, D("20.70"))
        r = doc["account_risk"]
        r["lifetime_realized_usd"] = str(D("-81.30") + total)
        r["retired_results_utc_day"] = dict(utc_day=r["utc_day"],
                                            results=results)
        r["utc_day_realized_usd"] = str(total)
        self.last_doc = r
        return RUN.account_risk(
            url="http://account.invalid/registry", now=now,
            own_unaccounted=own, fetch=lambda _: doc,
            own_pending=lambda: RUN.own_pending_reserve_context(
                self.sim.ex, now))

    def crossing_row(self, market):
        (row,) = [r for r in self.sim.ex._ledger["orders"].values()
                  if r["market"] == market and not r["post_only"]
                  and D(r["filled_qty"]) > 0]
        return row

    def restart(self):
        """A new executor from the durable ledger file, as after a process
        restart between two windows."""
        sim = self.sim
        assert sim.ex._save_or_halt()
        sim.ex = X.Btc5mExecutor(
            sim.venue, sim.ledger,
            now_fn=lambda: dt.datetime.fromtimestamp(sim.clock(), F.UTC))
        sim.ex._ev_waiver_fn = PROBE.evaluate
        assert sim.ex._ledger_ok

    # -- one window

    def window(self, i):
        sim, mp = self.sim, self.mp
        start = STARTS[i]
        sim.clock.sleep(max(0, start.timestamp() - 40 - sim.clock()))
        if i in self.restart_before:
            self.restart()
        assert X.straddle_payoff_sizing()
        assert not os.environ.get(X.SIMPLE_RULES_ENV)
        assert not os.environ.get(P.CAMPAIGN_OVERLAP_ENV)
        assert not os.environ.get(X.TAKER_FEE_BOOKING_FLOOR_ENV)
        market = P.slug(start)
        mp.setenv(X.MARKET_ENV, market)
        sim.venue.settle_after_s = i * 900 + 300
        assert set(sim.ex.day_settled_by_market()) == set(self.retired)
        v = X.campaign_loss_verdict(X.campaign_loss_halt_doc(),
                                    sim.ex.settled_history(), start)
        assert v["ok"] and set(v["markets"]) == set(self.retired)
        session = RUN.Session(
            market=market, executor=sim.ex, transport=sim.venue,
            root=str(self.tmp / "root"), book_fn=sim._book,
            p_fn=lambda *_: {"ok": True, "p_up": "0.63"}, risk_fn=self.risk,
            halt_fn=F.TR.ok_halt, clock=sim.clock, sleep=sim.clock.sleep,
            max_windows=3, bounds_fn=lambda _, s=start: {
                "start": s.isoformat(),
                "end": (s + dt.timedelta(seconds=300)).isoformat(),
                "source": "VENUE"})
        self.sessions.append(session)
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
            report = session.run()
        #: NOTHING LEFT BEHIND, whether the window traded or sat out
        assert not sim.ex.live_orders() and not sim.venue.open_orders()
        assert not sim.ex.pending_settlement()
        assert sim.ex.sync_reservation()["ok"]
        assert D(X.RESV.aggregate()["usd"]) == 0
        own = sim.ex.day_settled_by_market()[market]
        traded = bool(report.get("submitted"))
        out = {"market": market, "traded": traded, "report": report,
               "room_before": D(v["room_usd"]), "own_at_settlement": own,
               "sat_out": getattr(session, "_campaign_sat_out", None),
               "rechecks": [e for e in session.events if e["kind"] == EVENT],
               "blocked": sorted({e["reason"] for e in session.events
                                  if e["kind"] == "L5_BTC5M_BLOCKED"})}
        now = sim.clock()
        if traded:
            assert report["transport_armed"] and report["reconcile"]["agrees"]
            assert report["submit_uncertain"] == 0
            assert report["settlement"]["fees_in_cost"]
            assert self.crosses[-1] == (market, "TAKER_OPEN_COMPLETE", "DOWN")
            rec = A._reconcile(sim.ex, market)
            assert rec["qty_match"]
            assert all(D(rec["ledger_qty"][leg]) == D(".5")
                       for leg in ("UP", "DOWN"))
            out["payoffs"] = (D(rec["payoff_if_up_usd"]),
                              D(rec["payoff_if_down_usd"]))
            if self.how == "LEDGER_WRITE" and self.initial_fee != "0.01":
                #: the reproduction's injection, verbatim
                self.crossing_row(market)["venue_fees"] = "0.01"
            self.retired[market] = (str(own), self.account_net)
        else:
            assert own == 0
            self.retired[market] = ("0", "0")
        self.venue_from[market], self.account_from[market] = (
            d(i) if callable(d) else now + (d or 0)
            for d in (self.venue_delay, self.account_delay))
        self.windows.append(out)
        return out

    def run(self):
        for i in range(3):
            self.window(i)
        return self.windows

    def final_gate(self):
        """One more gate on the last session, as the next window's first
        step would run it."""
        return self.sessions[-1].gates()

    def account_check(self):
        """The lane-versus-account comparison, now."""
        sim = self.sim
        now = dt.datetime.fromtimestamp(sim.clock(), F.UTC)
        own = RUN.OwnSettled.of(sim.ex.day_settled_by_market(now),
                                sim.ex.settled_history(), pending=[])
        day = now.strftime("%Y-%m-%d")
        return RUN.campaign_reconciliation(own, {
            "utc_day": day, "retired_results_utc_day": {
                "utc_day": day, "results": self.published()}}, now)


def traded(windows):
    return [w["traded"] for w in windows]


@VARIANTS
def test_three_windows_all_trade_at_the_actual_commission(
        tmp_path, monkeypatch, lane, initial_fee):
    """THE CORRECTED EXPECTATION. Whatever the first commission was -- the
    final 0.01, 0.02 revised afterwards, or none stated (0.02 formula
    estimate) -- all three windows trade and each counts -0.0200, with
    nothing resting or reserved after any of them.

    Until the venue's own row has been read back the ledger keeps the
    CONSERVATIVE figure: a window recorded with 0.02 reads -0.03 from its
    settlement to the next window's first gate."""
    c = Campaign(tmp_path, monkeypatch, lane, initial_fee)
    early = initial_fee == "0.01"
    booked = D("-.02") if early else D("-.03")
    for i in range(3):
        w = c.window(i)
        assert w["traded"] and w["sat_out"] is None and not w["blocked"]
        assert len(c.crosses) == i + 1
        #: at settlement: the fee the venue had stated, or the estimate
        assert w["own_at_settlement"] == booked
        assert w["payoffs"] == (booked, booked)
        if initial_fee is None:
            assert w["report"]["settled_net_usd"] is None
            assert not w["report"]["venue_fees"]["complete"]
        else:
            assert w["report"]["venue_fees"]["complete"]
            assert D(w["report"]["settled_net_usd"]) == booked
        #: the campaign room BEFORE this window's first gate: every earlier
        #: window at -0.02 except the last, still at its conservative figure
        used = (D(".02") * i if early or not i
                else D(".02") * (i - 1) + D(".03"))
        assert w["room_before"] == D(".50") - used
        #: and after it, every EARLIER window reads the actual -0.0200
        by = c.sim.ex.day_settled_by_market()
        assert all(by[x["market"]] == D("-0.0200") for x in c.windows[:i])
        if early or not i:
            assert w["rechecks"] == []
        else:
            (e,) = w["rechecks"]
            prev = c.windows[i - 1]["market"]
            assert e["ok"] and e["asked"] == [prev] == e["changed"]
            #: the crossing order twice (a lower commission), the resting
            #: order once: three order reads, and no other
            assert e["reads"] == 3
            assert [m for m, _ in c.late_reads].count(prev) == 3
    #: the last window is still conservative until something reads it back
    last = c.windows[-1]["market"]
    by = c.sim.ex.day_settled_by_market()
    assert by[last] == booked
    if not early:
        assert c.account_check()["failed"] == {
            last: "DIFFERS:own=-0.0300,account=-0.02"}
    g = c.final_gate()
    assert g.get("reason") != "ACCOUNT_RISK:%s" % SAT_OUT
    by = c.sim.ex.day_settled_by_market()
    assert by == {w["market"]: D("-0.0200") for w in c.windows}
    assert sum(by.values()) == D("-0.06")
    ok = c.account_check()
    assert ok["ok"] and ok["checked"] == sorted(by) and not ok["failed"]
    v = X.campaign_loss_verdict(X.campaign_loss_halt_doc(),
                                c.sim.ex.settled_history(),
                                STARTS[2] + 4 * MIN)
    assert v["ok"] and D(v["lost_usd"]) == D("0.06")
    assert D(v["room_usd"]) == D("0.44")
    adj = c.sim.ex.fee_adjustments()
    if early:
        #: nothing to correct: no order read back, no ledger section
        assert adj == [] and ADJ not in c.sim.ex._ledger
        assert c.late_reads == []
    else:
        assert [(a["market"], a["recorded_fee"], a["corrected_fee"],
                 a["recorded_was_estimate"], a["direction"], a["reads"])
                for a in adj] == [
            (w["market"], "0.02", "0.01", initial_fee is None,
             X.FEE_ADJUSTED_DOWN, 2) for w in c.windows]
        #: the settlement records are as they were written
        hist = c.sim.ex.settled_history()
        assert all(hist[w["market"]]["pnl"] == D("-0.03")
                   and hist[w["market"]]["pnl_at_actual_fees"] == D("-0.02")
                   for w in c.windows)
        assert len(c.late_reads) == 9
    assert not c.sim.ex.live_orders() and not c.sim.venue.open_orders()
    assert D(X.RESV.aggregate()["usd"]) == 0


@VARIANTS
def test_with_the_recheck_taken_out_the_late_cases_trade_one_window(
        tmp_path, monkeypatch, lane, initial_fee):
    """THE BEHAVIOUR BEFORE, kept as a control: the same runs with the
    gate's read-back disabled trade 3, 1 and 1 windows, and the two that
    sit out say why."""
    c = Campaign(tmp_path, monkeypatch, lane, initial_fee, recheck=False)
    ws = c.run()
    if initial_fee == "0.01":
        assert traded(ws) == [True, True, True]
        return
    assert traded(ws) == [True, False, False]
    assert [w["sat_out"] for w in ws] == [None, SAT_OUT, SAT_OUT]
    assert c.sim.ex.day_settled_by_market()[ws[0]["market"]] == D("-0.03")
    assert c.late_reads == [] and c.sim.ex.fee_adjustments() == []


@LATE
def test_a_figure_written_on_the_ledger_row_is_not_evidence(
        tmp_path, monkeypatch, lane, initial_fee):
    """THE REPRODUCTION'S OWN INJECTION, `rows[0]["venue_fees"] = "0.01"`,
    with the venue's row still stating the old commission (or none). NO
    PRODUCTION PATH PERFORMS THAT WRITE AFTER A SETTLEMENT: the only writer
    of a row's commission is the order read, and a settled market's orders
    are terminal and were never read again. It is not a favourable
    correction here either: the read-back finds the venue's row unchanged,
    the recorded -0.03 stands, and the later windows sit out as before."""
    c = Campaign(tmp_path, monkeypatch, lane, initial_fee,
                 how="LEDGER_WRITE")
    ws = c.run()
    assert traded(ws) == [True, False, False]
    assert [w["sat_out"] for w in ws] == [None, SAT_OUT, SAT_OUT]
    first = ws[0]["market"]
    assert c.sim.ex.day_settled_by_market()[first] == D("-0.03")
    assert c.sim.ex.fee_adjustments() == []
    (e,) = ws[1]["rechecks"]
    assert e["asked"] == [first] and e["reads"] == 2
    #: the venue was asked, by exact id. The resting order's commission is
    #: what the ledger holds. The crossing order's row still states what it
    #: stated: nothing where there was nothing, and where it states 0.02
    #: that is HIGHER than the overwritten row, so the row is put back.
    assert sorted(e["orders"].values()) == sorted([
        X.FEE_UNCHANGED,
        "COMMISSION_NOT_STATED" if initial_fee is None
        else X.FEE_RAISED_ON_ROW])
    assert c.crossing_row(first).get("venue_fees") == (
        "0.01" if initial_fee is None else "0.02")
    assert c.account_check()["failed"] == {
        first: "DIFFERS:own=-0.0300,account=-0.02"}


# ---- the gate's read-back: what it logs, how often, and when it fails

def _other_market(row, market):
    return dict(row, marketSlug=OTHER)


def _other_order(row, market):
    return dict(row, id="somebody-elses-order")


def _no_commission(row, market):
    return {k: v for k, v in row.items() if k != X.FEE_FIELD}


def _null_commission(row, market):
    return dict(row, **{X.FEE_FIELD: None})


def _raises(exc):
    def serve(row, market):
        raise exc
    return serve


class Throttled(RuntimeError):
    """Stands for the transport's 429 (`VenueThrottled`, a RuntimeError)."""


NO_EVIDENCE = [
    ("another_market", dict(serve=_other_market), "ORDER_MARKET_MISMATCH"),
    ("another_order", dict(serve=_other_order), "ORDER_ID_MISMATCH"),
    ("market_not_named", dict(echo_market=False), "ORDER_MARKET_NOT_STATED"),
    ("commission_absent", dict(serve=_no_commission),
     "COMMISSION_NOT_STATED"),
    ("commission_null", dict(serve=_null_commission),
     "COMMISSION_NOT_STATED"),
    ("read_error", dict(serve=_raises(ConnectionError("down"))),
     "ORDER_READ_FAILED:ConnectionError"),
    ("timeout", dict(serve=_raises(TimeoutError("slow"))),
     "ORDER_READ_FAILED:TimeoutError"),
    ("rate_refusal", dict(serve=_raises(Throttled("429"))),
     "ORDER_READ_FAILED:Throttled"),
]


@pytest.mark.parametrize("kw, why", [r[1:] for r in NO_EVIDENCE],
                         ids=[r[0] for r in NO_EVIDENCE])
def test_without_evidence_the_later_windows_sit_out_exactly_as_before(
        tmp_path, monkeypatch, lane, kw, why):
    """The venue's row is for another market or order, does not say which
    market it is, states no commission, or cannot be read at all (error,
    timeout, rate refusal). No correction: the recorded -0.03 stands, the
    account still differs, and the window sits out as it did before --
    with nothing resting or reserved. Each session asks ONCE."""
    c = Campaign(tmp_path, monkeypatch, lane, "0.02", **kw)
    ws = c.run()
    assert traded(ws) == [True, False, False]
    assert [w["sat_out"] for w in ws] == [None, SAT_OUT, SAT_OUT]
    first = ws[0]["market"]
    assert c.sim.ex.day_settled_by_market()[first] == D("-0.03")
    assert c.sim.ex.fee_adjustments() == [] and ADJ not in c.sim.ex._ledger
    assert c.crossing_row(first)["venue_fees"] == "0.02"
    for w in ws[1:]:
        (e,) = w["rechecks"]                # once a session, not a step
        assert e["ok"] and e["changed"] == [] and e["asked"] == [first]
        assert why in e["orders"].values()
        assert w["blocked"] == ["ACCOUNT_RISK:%s" % SAT_OUT,
                                "CAMPAIGN_WINDOW_SAT_OUT"]
    assert c.account_check()["failed"] == {
        first: "DIFFERS:own=-0.0300,account=-0.02"}


@LATE
def test_a_difference_that_is_not_a_fee_still_refuses_after_a_correction(
        tmp_path, monkeypatch, lane, initial_fee):
    """A VALID adjustment (the venue's row states 0.01, read twice) AND a
    genuine difference no fee explains: the account booked a further 0.02.
    The fee is corrected, the lane reads -0.02, the account says -0.04,
    and the comparison refuses at the same tolerance. The window sits
    out."""
    c = Campaign(tmp_path, monkeypatch, lane, initial_fee,
                 account_net="-0.04")
    ws = c.run()
    assert traded(ws) == [True, False, False]
    assert [w["sat_out"] for w in ws] == [None, SAT_OUT, SAT_OUT]
    first = ws[0]["market"]
    (e,) = ws[1]["rechecks"]
    assert e["changed"] == [first] and e["reads"] == 3
    assert X.FEE_ADJUSTED_DOWN in e["orders"].values()
    assert c.sim.ex.day_settled_by_market()[first] == D("-0.0200")
    assert len(c.sim.ex.fee_adjustments(first)) == 1
    assert c.account_check()["failed"] == {
        first: "DIFFERS:own=-0.0200,account=-0.04"}
    #: the next session reads the evidence again and changes nothing
    (e,) = ws[2]["rechecks"]
    assert e["changed"] == [] and len(c.sim.ex.fee_adjustments()) == 1


def test_the_log_line_of_a_read_back(tmp_path, monkeypatch, lane):
    """One L5_BTC5M_LATE_FEE_RECONCILIATION event a session that asks:
    which markets were asked about, the outcome per client order id (the
    lane's own ids, which its step lines already carry), which markets'
    figures moved and how many order reads it cost. No venue order id, no
    price, no account figure. Nothing is logged, and nothing read, when
    the account agrees."""
    c = Campaign(tmp_path, monkeypatch, lane, "0.02")
    ws = [c.window(0), c.window(1)]
    assert ws[0]["rechecks"] == []
    (e,) = ws[1]["rechecks"]
    assert set(e) == {"kind", "market", "utc", "ok", "asked", "changed",
                      "orders", "markets", "reads"}
    assert e["market"] == ws[1]["market"] and e["markets"] == {}
    assert set(e["orders"]) == {
        c for c, r in c.sim.ex.orders().items()
        if r["market"] == ws[0]["market"] and D(r["filled_qty"]) > 0}
    assert sorted(e["orders"].values()) == [X.FEE_ADJUSTED_DOWN,
                                            X.FEE_UNCHANGED]
    assert e["reads"] == 3 <= X.SETTLED_FEE_READS_MAX
    vids = {r["venue_order_id"] for r in c.sim.ex.orders().values()}
    assert not vids & set(json.dumps(e, default=str).replace('"', " ").split())


@LATE
def test_a_correction_arriving_while_the_next_window_is_open(
        tmp_path, monkeypatch, lane, initial_fee):
    """The account first publishes the lane's own conservative figure, so
    the next window opens. Twenty seconds into it the venue's row states
    0.01 and the account publishes -0.02. The next gate reads the order
    back and the window GOES ON: it is not blocked, nothing of its own is
    cancelled, and it completes like the others."""
    at = (lambda i: STARTS[min(i + 1, 2)].timestamp() + 20 if i < 2
          else STARTS[2].timestamp() + 320)
    c = Campaign(tmp_path, monkeypatch, lane, initial_fee,
                 venue_delay=at, account_delay=at)
    for i in range(3):
        w = c.window(i)
        assert w["traded"] and w["sat_out"] is None and not w["blocked"]
        assert w["own_at_settlement"] == D("-.03")
        if i:
            (e,) = w["rechecks"]
            prev = c.windows[i - 1]["market"]
            assert e["changed"] == [prev]
            #: inside the window, after its first steps
            seen = dt.datetime.fromisoformat(e["utc"])
            assert STARTS[i] + dt.timedelta(seconds=20) <= seen \
                < STARTS[i] + dt.timedelta(seconds=30)
            assert c.sim.ex.day_settled_by_market()[prev] == D("-0.0200")
    assert len(c.crosses) == 3
    assert [a["market"] for a in c.sim.ex.fee_adjustments()] \
        == [w["market"] for w in c.windows[:2]]


@LATE
def test_once_a_session_and_again_after_a_restart(
        tmp_path, monkeypatch, lane, initial_fee):
    """The account has the final figure at once; the venue's row is only
    corrected after the second window has ended. The second window's
    session asks ONCE (not on every step of the five minutes it then sits
    out) and finds nothing. The process restarts; the third window's
    session, a new executor on the same ledger file, asks once, finds the
    0.01 and trades. A third asking, after another restart, changes
    nothing: one entry, one charge."""
    c = Campaign(tmp_path, monkeypatch, lane, initial_fee,
                 venue_delay=lambda i: STARTS[min(i + 1, 2)].timestamp() + 320,
                 restart_before=(2,))
    ws = c.run()
    assert traded(ws) == [True, False, True]
    first = ws[0]["market"]
    (e,) = ws[1]["rechecks"]
    assert e["changed"] == [] and e["asked"] == [first] and e["reads"] == 2
    steps = [x for x in c.sessions[1].events
             if x["kind"] == "L5_BTC5M_BLOCKED"]
    assert len(steps) > 10                 # blocked step after step ...
    (e,) = ws[2]["rechecks"]               # ... and one asking a session
    assert e["changed"] == [first] and e["reads"] == 3
    assert [m for m, _ in c.late_reads].count(first) == 5
    want = c.sim.ex.day_settled_by_market()
    assert want[first] == D("-0.0200")
    entries = c.sim.ex.fee_adjustments()
    assert len(entries) == 1
    #: THE VERDICT COMES FROM THE LEDGER FILE: a new executor on the same
    #: disk reads the same figures and the same comparison passes
    c.restart()
    assert c.sim.ex.day_settled_by_market() == want
    assert c.sim.ex.fee_adjustments() == entries
    assert first not in c.account_check()["failed"]
    out = c.sim.ex.reconcile_settled_fees([first])
    assert out["changed"] == [] and out["reads"] == 2
    assert c.sim.ex.fee_adjustments() == entries
    assert c.sim.ex.day_settled_by_market() == want


def test_a_correction_that_did_not_reach_the_disk_lets_nothing_through(
        tmp_path, monkeypatch, lane):
    """The venue's row states 0.01 and the read-back accepts it, but the
    ledger write fails. The gate does not ask the account again on a
    figure that is only in memory: the window sits out, and a new executor
    on the same file reads the recorded -0.03."""
    c = Campaign(tmp_path, monkeypatch, lane, "0.02")
    c.window(0)
    real = X.Btc5mExecutor.reconcile_settled_fees

    def failing(self, markets):
        def fail():
            raise OSError("disk full")
        self.__dict__["_save"] = fail
        try:
            return real(self, markets)
        finally:
            del self.__dict__["_save"]
    monkeypatch.setattr(X.Btc5mExecutor, "reconcile_settled_fees", failing)
    w = c.window(1)
    first = c.windows[0]["market"]
    assert not w["traded"] and w["sat_out"] == SAT_OUT
    (e,) = w["rechecks"]
    assert (e["ok"], e["reason"], e["changed"]) \
        == (False, "LEDGER_NOT_WRITTEN", [])
    assert c.sim.ex.fee_adjustments() == []
    assert c.sim.ex.day_settled_by_market()[first] == D("-0.03")
    fresh = X.Btc5mExecutor(c.sim.venue, c.sim.ledger, now_fn=lambda: FT0)
    assert fresh._ledger_ok and fresh.fee_adjustments() == []
    assert fresh.day_settled_by_market(STARTS[1])[first] == D("-0.03")
