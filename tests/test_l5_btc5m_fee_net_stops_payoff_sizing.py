"""What the BTC5m loss limits READ with dynamic payoff sizing ON and OFF.

L5_BTC5M_STRADDLE_PAYOFF_SIZING moves a fee from "outside the cost" into
the cost: `inventory()` then carries the fees paid and a settlement record
is written with `fees_in_cost: true` and the fee inside `cost_total`. The
PARTS a limit adds up therefore differ between the two modes. What is
pinned here is the SUM each limit reads: the same scripted position is
built twice, once with the switch off and once with it on, and every
figure a loss limit reads must be identical and carry each fee once.

  1. the window worst case (`risk_worst_loss`, `_loss_comparison`,
     `market_worst_loss(fees=True)`, the unsettled-window check of the
     consecutive-loss stop);
  2. the pending worst case (`pending_worst_case_usd`) and the cap built
     on it, with a working crossing order and a working post-only order;
  3. a settled window: the day figure, the history's net figure, the
     campaign loss room and the consecutive-loss count, also when the
     venue states a HIGHER commission after the settlement;
  4. a record written under one mode and read under the other;
  5. THE ONE PLACE THE MODES ARE EXPECTED TO DIFFER: the RECORDED figure,
     which is what the lane-versus-account reconciliation and the owner's
     `venue_results` comparison read. It is fee-inclusive when the record
     was written with the switch on and fee-exclusive when written with it
     off; both are pinned.

A commission the venue states LOWER after the settlement reads the same in
both modes once the venue's own row has been read back (see the comment
above `test_a_commission_stated_lower_after_settlement_reads_the_same`).

Simulated ledgers and a scripted venue. Nothing here is a settled result.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_behaviour_probe as PROBE
from tests.test_l5_btc5m_fee_net_stops import (          # noqa: F401
    CAP, MARKET, T0, W1, W2, _own, _risk, armed, clean_env, est, fill, halt,
    live, rig, verdict)

OFF, ON = None, "ON"
MODES = (OFF, ON)
ZERO = D("0")
LATER = T0 + dt.timedelta(minutes=1)


def switch(monkeypatch, mode):
    if mode:
        monkeypatch.setenv(X.STRADDLE_PAYOFF_SIZING_ENV, mode)
    else:
        monkeypatch.delenv(X.STRADDLE_PAYOFF_SIZING_ENV, raising=False)
    assert X.straddle_payoff_sizing() is bool(mode)


def wipe(ex):
    """The same executor, an empty ledger: the next mode starts from the
    position the first one started from."""
    for part in ("orders", "inventory", "settled"):
        ex._ledger[part].clear()


def twice(rig, monkeypatch, script, read):
    """{mode: read(ex)} with `script(ex)` run from an empty ledger under
    each mode."""
    out = {}
    for mode in MODES:
        switch(monkeypatch, mode)
        wipe(rig.ex)
        got = script(rig.ex)
        out[mode] = read(rig.ex, got)
    return out


def raw_cost(ex, market):
    """What the fills cost, from the ledger's own legs: no fee in it in
    either mode."""
    legs = ex._ledger["inventory"].get(market) or {}
    return sum((D(legs[s]["cost"]) for s in C.SIDES if s in legs), ZERO)


def where_the_fee_is(ex, market):
    """(inside the cost `inventory()` returns, outside it): the two places
    a paid fee can be. A worst case adds both."""
    inv = ex.inventory(market)
    inside = inv[C.UP]["cost"] + inv[C.DOWN]["cost"] - raw_cost(ex, market)
    return inside, ex.fees_outside_cost(market)


# ================================================ 1. the window worst case

def maker_and_taker(ex, market=MARKET):
    """The regression session's first setup."""
    fill(ex, market, C.UP, "0.5", "0.47")
    fill(ex, market, C.DOWN, "0.3", "0.53", taker=True, fee="0.02")


def partly_filled_taker(ex, market=MARKET):
    """The regression session's second setup: 2 of 5 crossed at a stated
    0.06, 3 still working."""
    fill(ex, market, C.UP, "5", "0.49")
    fill(ex, market, C.DOWN, "5", "0.51", taker=True, filled="2", fee="0.06")


def matched_pair(ex, market=MARKET):
    fill(ex, market, C.UP, "1", "0.40")
    fill(ex, market, C.DOWN, "1", "0.62", taker=True, fee="0.03")


def unstated_fee(ex, market=MARKET):
    """The venue has not stated the commission yet: the formula fee."""
    fill(ex, market, C.UP, "0.5", "0.47")
    fill(ex, market, C.DOWN, "0.5", "0.53", taker=True)


def window_figures(ex, _got=None):
    after, before = X._loss_comparison(ex, MARKET, T0,
                                       [(C.UP, D("0.2"), D("0.50"))])
    return {"risk_worst_loss": X.risk_worst_loss(ex, MARKET, T0),
            "with_fees": ex.market_worst_loss(MARKET, T0, fees=True),
            "comparison_before": before, "comparison_after": after,
            "working": ex._working_fees(MARKET)}


#: (script, paid fee, worst case a limit reads, the same after a 0.2 @ 0.50
#:  UP leg, the figure WITHOUT the fee, working-order fee)
WINDOWS = [
    #: 0.235 + 0.159 - 0.3 (DOWN wins) = 0.094, + 0.02
    (maker_and_taker, "0.02", "0.114", "0.214", "0.094", {}),
    #: DOWN wins: 2.45 + 1.02 - 2 = 1.47, + 0.06 paid. UP wins: 2.45 + 1.02
    #: + 1.53 - 5 = 0.00, + 0.06 + the 0.09 of the 3 still working
    (partly_filled_taker, "0.06", "1.53", "1.630", "1.47",
     {MARKET: {C.DOWN: D("0.09")}}),
    #: 0.40 + 0.62 - 1 = 0.02, + 0.03
    (matched_pair, "0.03", "0.05", "0.150", "0.02", {}),
    #: 0.235 + 0.265 - 0.5 = 0.00, + the formula fee 0.02
    (unstated_fee, "0.02", "0.020", "0.120", "0.000", {}),
]


@pytest.mark.parametrize("script, fee, worst, after, bare, working", WINDOWS,
                         ids=[w[0].__name__ for w in WINDOWS])
def test_the_window_worst_case_a_limit_reads_is_the_same_in_both_modes(
        rig, monkeypatch, script, fee, worst, after, bare, working):
    assert X._worst_loss_kw(rig.ex) == {"fees": True}
    got = twice(rig, monkeypatch, script, window_figures)
    assert got[OFF] == got[ON]
    assert got[ON] == {"risk_worst_loss": D(worst), "with_fees": D(worst),
                       "comparison_before": D(worst),
                       "comparison_after": D(after), "working": working}
    #: EACH FEE ONCE: the figure is the fee-free worst case plus the fee
    assert D(worst) == D(bare) + D(fee)
    #: and the parts differ exactly as the switch says: the fee is outside
    #: the cost with it off, inside the cost with it on, never in both
    parts = twice(rig, monkeypatch, script, lambda ex, _g: (
        where_the_fee_is(ex, MARKET), ex.market_worst_loss(MARKET, T0)))
    assert parts[OFF] == ((ZERO, D(fee)), D(bare))
    assert parts[ON] == ((D(fee), ZERO), D(worst))


def test_the_working_remainder_of_a_crossing_order_pays_once_in_both_modes(
        rig, monkeypatch):
    """The regression session's second setup, on the outcome where the 3
    still working fill (an added UP leg does not change which that is):
    0.06 paid on the 2 filled and 0.09 assumed on the 3 working, each once.
    With the switch on the 0.06 is in the cost and `fees_outside_cost` is
    zero; the 0.09 is never in the cost."""
    assert est(3, "0.51") == D("0.09")

    def read(ex, _got):
        #: more DOWN makes "UP wins" the worst outcome:
        #: UP wins: 2.45 + 1.02 + 4.00 + 1.53 working - 5 = 4.00
        #: DOWN wins: 2.45 + 1.02 + 4.00 - 12 < 0
        fill(ex, MARKET, C.DOWN, "10", "0.40")
        return (X.risk_worst_loss(ex, MARKET, T0),
                ex.market_worst_loss(MARKET, T0),
                ex.fees_outside_cost(MARKET), ex._working_fees(MARKET))
    got = twice(rig, monkeypatch, partly_filled_taker, read)
    work = {MARKET: {C.DOWN: D("0.09")}}
    assert got[OFF] == (D("4.15"), D("4.00"), D("0.06"), work)
    assert got[ON] == (D("4.15"), D("4.06"), ZERO, work)
    assert D("4.15") == D("4.00") + D("0.06") + D("0.09")


@pytest.mark.parametrize("per_window, refused", [("0.28", True),
                                                 ("0.29", False)])
def test_the_unsettled_window_check_of_the_loss_stop_is_the_same(
        rig, monkeypatch, per_window, refused):
    """`Session._pending_consec_refusal`: 0.265 at risk + 0.02 paid = 0.285
    in both modes: it reaches 0.28 and not 0.29."""
    halt(monkeypatch, stop_consecutive_losses=2,
         stop_loss_per_window_usd=per_window)

    def script(ex):
        fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
        ex.settle(W1, True)                  # DOWN loses: -0.265 - 0.02
        fill(ex, W2, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")

    def read(ex, _got):
        class S:
            pass
        s = S()
        s.ex, s._now = ex, lambda: LATER
        out = RUN.Session._pending_consec_refusal(s, [W2])
        return None if out is None else (
            out["reason"], out["settled_run"], out["pending_could_lose"])
    got = twice(rig, monkeypatch, script, read)
    assert got[OFF] == got[ON]
    assert got[ON] == (("CAMPAIGN_PENDING_COULD_COMPLETE_LOSS_STOP", 1, 1)
                       if refused else None)


# ================================================ 2. the pending worst case

def pending_figures(ex, _got=None):
    exp = {}
    cap, why = ex._reservation_cap(MARKET, T0, exp)
    return {"pending": ex.pending_worst_case_usd(exclude=MARKET),
            "own_market_excluded": ex.pending_worst_case_usd(exclude=W2),
            "cap": cap, "why": why and why[0],
            "evidence": D(exp["pending_worst_case_usd"])}


@pytest.mark.parametrize("taker, pending", [
    #: 0.094 + 0.02 paid, + 0.2 @ 0.50 working, + its worst fee 0.01
    (True, "0.224"),
    #: the same order post-only: no fee on the working part
    (False, "0.214"),
])
def test_the_pending_worst_case_is_the_same_in_both_modes(
        rig, monkeypatch, taker, pending):
    assert est("0.2", "0.50") == D("0.01")

    def script(ex):
        maker_and_taker(ex, W2)
        fill(ex, W2, C.DOWN, "0.2", "0.50", taker=taker, filled="0")
    got = twice(rig, monkeypatch, script, pending_figures)
    assert got[OFF] == got[ON]
    assert got[ON] == {"pending": D(pending), "own_market_excluded": ZERO,
                       "cap": CAP - D(pending), "why": None,
                       "evidence": D(pending)}
    assert D(pending) == D("0.094") + D("0.02") + D("0.10") \
        + (D("0.01") if taker else ZERO)


def test_the_pending_worst_case_of_a_partly_filled_crossing_order(
        rig, monkeypatch):
    """The regression session's second setup in ANOTHER, unsettled market:
    1.47 + 0.06 paid + 3 @ 0.51 still working + its 0.09. More than the
    campaign room, so the cap refuses, identically."""
    got = twice(rig, monkeypatch, lambda ex: partly_filled_taker(ex, W2),
                pending_figures)
    assert got[OFF] == got[ON]
    assert got[ON]["pending"] == got[ON]["evidence"] == D("3.15") \
        == D("1.47") + D("0.06") + D("1.53") + D("0.09")
    assert got[ON]["cap"] is None and got[ON]["why"] \
        == "CAMPAIGN_LOSS_HALT:UNSETTLED_WORST_CASE_EXHAUSTS_ROOM"


# ===================================================== 3. a settled window

def settle_pair(stated="0.02", later=None, market=W1):
    """UP 0.5 @ 0.47 rested, DOWN 0.5 @ 0.53 crossed; UP wins: 0.5 redeemed
    for 0.50 paid = 0.00 before the fee. `stated`: the commission on the
    order row when the settlement is written (None: not stated yet, so the
    0.02 formula fee stands in). `later`: the commission the venue states
    after it."""
    def script(ex):
        fill(ex, market, C.UP, "0.5", "0.47")
        row = fill(ex, market, C.DOWN, "0.5", "0.53", taker=True, fee=stated)
        ex.settle(market, True)
        rec = dict(ex._ledger["settled"][market])
        if later is not None:
            row["venue_fees"] = later
        return rec
    return script


def settled_figures(ex, rec):
    v = verdict(ex, LATER)
    exp = {}
    cap, why = ex._reservation_cap(MARKET, LATER, exp)
    return {"day": ex.day_settled_pnl(LATER),
            "by_market": ex.day_settled_by_market(LATER),
            "net": ex.settled_history()[W1]["net_pnl"],
            "lost": D(v["lost_usd"]), "room": D(v["room_usd"]),
            "counted": v["markets"][W1],
            "losses_in_a_row": v.get("consecutive_losses_now"),
            "cap": cap, "why": why}


def as_written(ex, rec):
    return (rec["fees_in_cost"], D(rec["cost_total"]),
            D(rec["settlement_pnl"]))


@pytest.mark.parametrize("stated, later, net", [
    ("0.02", None, "-0.02"),       # stated before the settlement
    (None, None, "-0.02"),         # never stated: the formula fee
    ("0.02", "0.03", "-0.03"),     # stated HIGHER afterwards
    (None, "0.04", "-0.04"),       # an estimate, then a higher commission
])
def test_a_settled_window_reads_the_same_in_both_modes(
        rig, monkeypatch, stated, later, net):
    """The record differs (the fee is inside `cost_total` with the switch
    on); what the limits read does not. A commission stated higher after
    the settlement reaches both: with the switch on only the EXCESS over
    the 0.02 already inside the record is subtracted."""
    halt(monkeypatch, stop_consecutive_losses=2,
         stop_loss_per_window_usd="0.01")
    script = settle_pair(stated, later)
    recs = twice(rig, monkeypatch, script, as_written)
    assert recs[OFF] == (False, D("0.500"), D("0.000"))
    assert recs[ON] == (True, D("0.520"), D("-0.020"))
    got = twice(rig, monkeypatch, script, settled_figures)
    assert got[OFF] == got[ON]
    n = D(net)
    assert got[ON] == {"day": n, "by_market": {W1: n}, "net": n, "lost": -n,
                       "room": CAP - -n,
                       "counted": str(n.quantize(D("0.001"))),
                       "losses_in_a_row": 1, "cap": CAP - -n, "why": None}
    #: EACH FEE ONCE: 0.50 redeemed - 0.50 paid - the fee as now stated
    assert n == D("0.5") - D("0.500") - D(later or stated or "0.02")


def test_two_windows_lost_only_by_their_fees_trip_the_stop_in_both_modes(
        rig, monkeypatch):
    halt(monkeypatch, stop_consecutive_losses=2,
         stop_loss_per_window_usd="0.01")

    def script(ex):
        settle_pair(market=W1)(ex)
        rig.tick(60)
        settle_pair(market=W2)(ex)

    def read(ex, _got):
        v = verdict(ex, rig.now + dt.timedelta(minutes=1))
        return (v["reason"], v["consecutive_losses_now"], v["stop_markets"],
                D(v["lost_usd"]), D(v["room_usd"]))
    got = twice(rig, monkeypatch, script, read)
    assert got[OFF] == got[ON] == (X.CONSEC_STOP_REASON, 2, [W1, W2],
                                   D("0.04"), CAP - D("0.04"))


# The venue states a commission LOWER than the one the settlement was
# written with (0.01 against 0.02; the same when the 0.02 was the formula
# estimate). It reaches the ledger the only way it can after a settlement:
# the venue's own row for our order, echoing its id and market, read back
# by `reconcile_settled_fees` (tests/test_l5_btc5m_late_fee_reconciliation
# .py). Both modes then read -0.010 and room CAP - 0.010. A figure merely
# written on the order row is NOT that evidence: the record with its fee
# inside is still never read better than recorded (the fee file's
# test_a_fee_stated_higher_after_settlement_reaches_a_record_that_carries_
# fees, unchanged).
def settle_pair_then_venue_states(stated, later):
    """`settle_pair(stated)`, then the venue's row for the crossing order
    states `later` and the ledger reads it back."""
    def script(ex):
        ex._ledger.pop(X.FEE_ADJUSTMENTS, None)
        rec = settle_pair(stated)(ex)
        (row,) = [r for r in ex._ledger["orders"].values()
                  if r["market"] == W1 and r["post_only"] is False]
        served = {"id": row["venue_order_id"], "marketSlug": W1,
                  "state": "ORDER_STATE_FILLED", "quantity": row["qty"],
                  "cumQuantity": row["filled_qty"], "leavesQuantity": "0",
                  X.FEE_FIELD: {"value": later}}
        ex.transport.order = lambda vid: (
            dict(served) if vid == row["venue_order_id"] else {})
        out = ex.reconcile_settled_fees([W1])
        assert out["ok"] and out["changed"] == [W1], out
        assert ex._ledger["settled"][W1] == rec
        return rec
    return script


@pytest.mark.parametrize("stated", ["0.02", None], ids=["stated", "estimate"])
def test_a_commission_stated_lower_after_settlement_reads_the_same(
        rig, monkeypatch, stated):
    halt(monkeypatch, stop_consecutive_losses=2,
         stop_loss_per_window_usd="0.01")
    got = twice(rig, monkeypatch,
                settle_pair_then_venue_states(stated, "0.01"),
                settled_figures)
    assert got[OFF] == got[ON], (
        "OFF net %s room %s; ON net %s room %s" % (
            got[OFF]["net"], got[OFF]["room"], got[ON]["net"],
            got[ON]["room"]))
    assert got[ON]["net"] == got[ON]["day"] == D("-0.01")
    assert got[ON]["room"] == CAP - D("0.01")


@pytest.mark.parametrize("stated", ["0.02", None], ids=["stated", "estimate"])
def test_a_lower_figure_only_written_on_the_row_is_read_as_before(
        rig, monkeypatch, stated):
    """No adjustment, only `row["venue_fees"] = "0.01"` (a write no
    production path makes after a settlement). Exactly as before this
    change: with the switch off the row is what is read (-0.010); with it
    on the record is never read better than recorded (-0.020)."""
    got = twice(rig, monkeypatch, settle_pair(stated, "0.01"),
                settled_figures)
    assert (got[OFF]["net"], got[ON]["net"]) == (D("-0.01"), D("-0.02"))
    assert (got[OFF]["room"], got[ON]["room"]) \
        == (CAP - D("0.01"), CAP - D("0.02"))


def test_with_the_booking_floor_a_lower_stated_commission_reads_the_same(
        rig, monkeypatch):
    """TAKER_FEE_BOOKING_FLOOR on: a crossing order's commission stated
    below the formula fee is booked at the formula fee, so both modes read
    the 0.02."""
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    got = twice(rig, monkeypatch, settle_pair("0.02", "0.01"),
                settled_figures)
    assert got[OFF] == got[ON]
    assert got[ON]["net"] == D("-0.02") and got[ON]["room"] == CAP - D("0.02")


# ======================== 4. written under one mode, read under the other

@pytest.mark.parametrize("wrote", MODES, ids=["written_off", "written_on"])
@pytest.mark.parametrize("later, net", [(None, "-0.02"), ("0.03", "-0.03")])
def test_a_record_read_under_the_other_mode_counts_its_fee_once(
        rig, monkeypatch, wrote, later, net):
    """A restart with the switch changed. WHAT HAPPENS: nothing a limit
    reads moves. A record says in `fees_in_cost` whether it carries its
    fee, and every reader goes by that field, not by the switch: a record
    written with the switch off has the fee subtracted where it is read,
    one written with it on is read as recorded (less only a commission
    stated above the fee inside it). The fee is counted once either way,
    before and after a new process loads the ledger from disk.

    What DOES stay with the record is the mode it was written under: its
    recorded figure (section 5) and how a commission stated LOWER later is
    read (the failing test above)."""
    read = ON if wrote is OFF else OFF
    switch(monkeypatch, wrote)
    ex = rig.ex
    rec = settle_pair("0.02", later)(ex)
    assert rec["fees_in_cost"] is bool(wrote)
    assert ex._save_or_halt()
    same = settled_figures(ex, rec)
    switch(monkeypatch, read)
    assert settled_figures(ex, rec) == same
    again = rig.restart()                       # from the durable ledger
    assert again._ledger["settled"][W1]["fees_in_cost"] is bool(wrote)
    assert settled_figures(again, rec) == same
    n = D(net)
    assert (same["day"], same["net"], same["lost"], same["room"]) \
        == (n, n, -n, CAP - -n)
    #: the session report's net goes by the record's field as well
    fees = {"complete": True, "total_usd": "0.02"}
    assert D(RUN._settled_net(D(rec["settlement_pnl"]), fees, rec)) \
        == D("-0.02")


@pytest.mark.parametrize("wrote", MODES, ids=["filled_off", "filled_on"])
def test_an_unsettled_window_reads_the_same_after_the_switch_changes(
        rig, monkeypatch, wrote):
    """Nothing about the switch is stored with a fill: the order rows and
    the ledger's legs are the same, and `inventory()` adds the fee when it
    is read. So an open window's worst case is the same under the other
    mode and in a new process."""
    switch(monkeypatch, wrote)
    ex = rig.ex
    partly_filled_taker(ex, MARKET)
    maker_and_taker(ex, W2)
    assert ex._save_or_halt()
    before = (window_figures(ex), pending_figures(ex))
    switch(monkeypatch, ON if wrote is OFF else OFF)
    assert (window_figures(ex), pending_figures(ex)) == before
    again = rig.restart()
    assert (window_figures(again), pending_figures(again)) == before
    assert before[0]["risk_worst_loss"] == D("1.53")
    #: W2: 0.094 + 0.02; the market traded is not its own pending window
    assert before[1]["pending"] == D("0.114")


# ============================ 5. the recorded figure: the modes DIFFER here

@pytest.mark.parametrize("mode, recorded, agrees, differs", [
    (OFF, "0.000", "0", "-0.02"),
    (ON, "-0.020", "-0.02", "0"),
])
def test_the_recorded_figure_the_account_reconciliation_compares(
        rig, monkeypatch, mode, recorded, agrees, differs):
    """EXPECTED TO DIFFER BETWEEN THE MODES, AND PINNED AS IT IS. The
    lane-versus-account reconciliation compares the account service's
    booking with what this lane RECORDED (`_recorded`: the history row's
    `pnl`), not with the net figure the limits read.

    Switch off: the record is redemption - cost with NO fee (0.000). It
    agrees with an account service that books no fee and disagrees with
    one that books the 0.02 commission inside the cost.
    Switch on: the record carries the fee (-0.020). It agrees ONLY with an
    account service that books the commission inside the cost, and
    disagrees with one that books none.

    The loss figure is the same -0.02 both ways, and the fee the account
    did not book is added to the account figures once."""
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    switch(monkeypatch, mode)
    ex = rig.ex
    settle_pair()(ex)
    own = _own(ex)
    assert own.by_market[W1] == D("-0.02")              # what limits read
    assert RUN._recorded(own.history[W1], own.by_market[W1]) == D(recorded)
    ok = RUN.campaign_reconciliation(own, _risk({W1: agrees}), LATER)
    assert ok["ok"] and ok["checked"] == [W1], ok
    bad = RUN.campaign_reconciliation(own, _risk({W1: differs}), LATER)
    assert not bad["ok"] and bad["why"] == "CAMPAIGN_LEDGER_NOT_RECONCILED"
    assert bad["failed"] == {
        W1: "DIFFERS:own=%s,account=%s" % (recorded, differs)}
    #: the account figures: a booking without the fee gets the fee added,
    #: once; a booking with it gets nothing added. The same in both modes.
    assert RUN._own_not_in_account_ledger(own, _risk({W1: "0"}))[0] \
        == D("-0.02")
    assert RUN._own_not_in_account_ledger(own, _risk({W1: "-0.02"}))[0] == 0


@pytest.mark.parametrize("mode, agrees, differs, own", [
    (OFF, "0", "-0.02", "0.000"),
    (ON, "-0.02", "0", "-0.020"),
])
def test_the_recorded_figure_the_owners_venue_results_are_compared_with(
        rig, monkeypatch, mode, agrees, differs, own):
    """The same recorded figure is what `campaign_loss_verdict` compares
    with the venue result the owner writes into the halt document
    (tolerance 0.005). Switch on: a venue figure WITHOUT the 0.02 fee
    disagrees with the record and the verdict refuses; switch off: a venue
    figure WITH it does. Where they agree the loss counted is the same
    0.02 in both modes."""
    switch(monkeypatch, mode)
    ex = rig.ex
    settle_pair()(ex)
    halt(monkeypatch, venue_results={W1: agrees})
    v = verdict(ex, LATER)
    assert v["ok"] and D(v["lost_usd"]) == D("0.02"), v
    assert D(v["room_usd"]) == CAP - D("0.02")
    halt(monkeypatch, venue_results={W1: differs})
    v = verdict(ex, LATER)
    assert (v["reason"], v["own"], D(v["venue"])) \
        == ("CAMPAIGN_RESULT_DISAGREES", own, D(differs))
