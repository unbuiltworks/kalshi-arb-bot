"""Every loss limit of the BTC5m lane reads its figures NET OF FEES.

A fee is a cost of the window. Before this file the settled figure the
loss limits read was  redemption - cost  with no fee in it (unless dynamic
payoff sizing put the fee in the cost), and a working order was assumed to
fill without one. What is pinned here:

  * the settled figure the daily room, the campaign loss room and the
    consecutive-loss stop read is the recorded one less the market's fees,
    each fee once, with payoff sizing off and on;
  * the recorded settlement is not rewritten;
  * an estimated fee is replaced by the venue's own commission as soon as
    the order row carries it, lower or higher, before or after settlement;
  * a working crossing order is assumed to pay its worst fee wherever a
    worst case is compared with a loss room; a post-only order pays none;
  * nothing is counted twice: not with the opening's recovery-fee reserve,
    not in the session report, not against the account service's booking;
  * with no fee anywhere every figure is exactly what it was;
  * for any ledger no figure is better, and no room larger, than before.

Simulated ledgers and a scripted venue. Nothing here is a settled result.
"""
from __future__ import annotations

import datetime as dt
import itertools
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_behaviour_probe as PROBE
from tests.test_l5_btc5m_hold_release import (          # noqa: F401
    CAP, MARKET, T0, armed, clean_env, live, rig, wander)

UTC = dt.timezone.utc
#: windows of the same UTC day as T0
EARLY = "cpc-btc-updown-5m-2026-11-11-1100z"      # before the campaign began
W1, W2, W3 = ("cpc-btc-updown-5m-2026-11-11-1150z",
              "cpc-btc-updown-5m-2026-11-11-1155z",
              "cpc-btc-updown-5m-2026-11-11-1157z")
_N = itertools.count()


def est(qty, px, coef="0.11"):
    """The formula fee of a crossing order, rounded UP to the cent."""
    q, p = D(str(qty)), D(str(px))
    return (D(coef) * q * p * (1 - p)).quantize(D("0.01"),
                                                 rounding="ROUND_CEILING")


def fill(ex, market, side, qty, px, *, taker=False, fee=None, filled=None,
         state=None):
    """One order row of ours, booked into the ledger as the executor books
    it. `filled` below `qty` leaves the remainder working."""
    q, p = D(str(qty)), D(str(px))
    f = q if filled is None else D(str(filled))
    coid = "%sfee%04d" % (X.COID_PREFIX, next(_N))
    row = {"client_order_id": coid, "market": market, "side": side,
           "price": str(p), "qty": str(q), "venue_order_id": "v-" + coid,
           "state": state or (X.FILLED if f == q else X.LIVE),
           "filled_qty": str(f), "filled_cost": str(f * p),
           "created_at": T0.isoformat(), "reason": "test", "slot": 0,
           "klass": None, "claim_sid": None, "strategy": None,
           "post_only": not taker, "mode": None}
    if fee is not None:
        row["venue_fees"] = str(fee)
    ex._ledger["orders"][coid] = row
    inv = ex._ledger["inventory"].setdefault(
        market, {s: {"qty": "0", "cost": "0"} for s in C.SIDES})
    inv[side] = {"qty": str(D(inv[side]["qty"]) + f),
                 "cost": str(D(inv[side]["cost"]) + f * p)}
    return row


def settled(ex, market, pnl, *, at=None, **more):
    """A settlement record, written as the existing tests write one."""
    at = at or T0 - dt.timedelta(minutes=1)
    ex._ledger["settled"][market] = dict(
        {"settled_at": at.isoformat(), "settlement_pnl": str(pnl)}, **more)


def reasons(steps):
    return {r for s in steps for r in s["refused"]}


def halt(monkeypatch, **over):
    d = X.campaign_loss_halt_doc()
    d.update(over)
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps(d))
    return d


def verdict(ex, now=T0):
    return X.campaign_loss_verdict(X.campaign_loss_halt_doc(),
                                   ex.settled_history(), now)


# ===================================================== exactly once

@pytest.mark.parametrize("sizing", [None, "ON"])
def test_a_settled_window_counts_its_fee_once_in_both_modes(
        rig, monkeypatch, sizing):
    """The executor's OWN settlement, with payoff sizing off and on. The
    recorded figure differs between the two; what the limits read does
    not."""
    if sizing:
        monkeypatch.setenv(X.STRADDLE_PAYOFF_SIZING_ENV, sizing)
    else:
        monkeypatch.delenv(X.STRADDLE_PAYOFF_SIZING_ENV, raising=False)
    ex = rig.ex
    fill(ex, W1, C.UP, "0.5", "0.47")                         # rested
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")  # crossed
    ex.settle(W1, True)
    rec = ex._ledger["settled"][W1]
    #: 0.5 redeemed - 0.50 paid = 0.00 before the 0.02 fee
    assert rec["fees_in_cost"] is bool(sizing)
    assert D(rec["settlement_pnl"]) == (D("-0.02") if sizing else D("0"))
    now = X._parse_utc(rec["settled_at"])
    assert ex.day_settled_pnl(now) == D("-0.02")
    assert ex.day_settled_by_market(now) == {W1: D("-0.02")}
    h = ex.settled_history()[W1]
    assert h["pnl"] == D(rec["settlement_pnl"])       # recorded, untouched
    assert h["net_pnl"] == D("-0.02")
    #: and the session report's own net is the same number, not 0.04 down
    fees = {"complete": True, "total_usd": "0.02"}
    assert D(RUN._settled_net(D(rec["settlement_pnl"]), fees, rec)) \
        == D("-0.02")


def test_the_recorded_settlement_is_not_rewritten(rig):
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.265")
    before = json.dumps(ex._ledger["settled"], sort_keys=True)
    ex.day_settled_pnl(T0), ex.day_settled_by_market(T0)
    ex.settled_history(), verdict(ex)
    assert json.dumps(ex._ledger["settled"], sort_keys=True) == before
    assert ex.settled_history()[W1]["pnl"] == D("-0.265")
    assert ex.settled_history()[W1]["net_pnl"] == D("-0.285")


def test_a_record_written_before_the_field_existed_has_its_fee_subtracted(
        rig):
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.265")                        # no fees_in_cost at all
    assert ex.day_settled_pnl(T0) == D("-0.285")
    settled(ex, W1, "-0.265", fees_in_cost=False)
    assert ex.day_settled_pnl(T0) == D("-0.285")


def test_a_record_that_carries_its_fees_is_read_as_recorded(rig):
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    #: cost_total 0.265 + 0.02: the fee is IN the recorded figure
    settled(ex, W1, "-0.285", fees_in_cost=True, cost_total="0.285")
    assert ex.day_settled_pnl(T0) == D("-0.285")
    assert ex.settled_history()[W1]["net_pnl"] == D("-0.285")


def test_a_maker_only_window_reads_exactly_as_before(rig):
    ex = rig.ex
    fill(ex, W1, C.UP, "0.5", "0.47", fee="0")
    fill(ex, W1, C.DOWN, "0.5", "0.55")
    settled(ex, W1, "-0.01")
    assert ex.day_settled_pnl(T0) == D("-0.01")
    assert ex.day_settled_by_market(T0) == {W1: D("-0.01")}
    h = ex.settled_history()[W1]
    assert h["net_pnl"] == h["pnl"] == D("-0.01")
    assert ex.fees_outside_cost(W1) == 0
    assert ex._working_fees() == {}


# ================================================ estimate -> actual

@pytest.mark.parametrize("stated, net", [
    (None, "-0.285"),          # not stated yet: the formula fee, 0.02
    ("0.01", "-0.275"),        # the venue charged less
    ("0.03", "-0.295"),        # the venue charged more: follow it
])
def test_an_estimated_fee_is_replaced_by_the_venues_own(rig, stated, net):
    ex = rig.ex
    row = fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True)
    assert est("0.5", "0.53") == D("0.02")
    settled(ex, W1, "-0.265", fees_in_cost=False)
    assert ex.day_settled_pnl(T0) == D("-0.285")          # the estimate
    if stated is not None:
        row["venue_fees"] = stated          # ARRIVES AFTER THE SETTLEMENT
    assert ex.day_settled_pnl(T0) == D(net)
    assert ex.settled_history()[W1]["net_pnl"] == D(net)
    assert D(verdict(ex)["lost_usd"]) == -D(net)


def test_a_fee_stated_higher_after_settlement_reaches_a_record_that_carries_fees(
        rig):
    ex = rig.ex
    row = fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True)
    #: recorded under payoff sizing with the 0.02 ESTIMATE in its cost
    settled(ex, W1, "-0.285", fees_in_cost=True, cost_total="0.285")
    assert ex.day_settled_pnl(T0) == D("-0.285")
    row["venue_fees"] = "0.03"
    assert ex.day_settled_pnl(T0) == D("-0.295")     # the 0.01 above it
    row["venue_fees"] = "0.01"
    #: stated lower: such a record is never read better than recorded
    assert ex.day_settled_pnl(T0) == D("-0.285")


def test_the_booking_floor_keeps_a_lower_stated_fee_at_the_formula(
        rig, monkeypatch):
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.01")
    settled(ex, W1, "-0.265", fees_in_cost=False)
    assert ex.day_settled_pnl(T0) == D("-0.285")


def test_a_stop_tripped_on_an_estimate_stays_tripped_in_its_process(
        rig, monkeypatch):
    """What the code does when the venue then states LESS than the
    estimate. In the process that tripped, the terminal latch never
    clears. A NEW process recomputes from the durable ledger, where the
    fee is now the venue's own figure; with the booking floor on it cannot
    fall below the formula, so the stop holds there too."""
    halt(monkeypatch, max_loss_usd="0.30")
    ex = rig.ex
    row = fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True)
    settled(ex, W1, "-0.285", fees_in_cost=False)      # 0.305 with the fee
    assert ex._save_or_halt()
    assert verdict(ex)["reason"] == "CAMPAIGN_LOSS_EXHAUSTED"
    steps = wander(rig, 2)
    assert rig.venue.sent == []
    assert X.CAMPAIGN_TERMINAL_REFUSAL in reasons(steps)
    assert ex._campaign_terminal["reason"] == X.CAMPAIGN_TERMINAL_REFUSAL
    row["venue_fees"] = "0.01"                   # the venue's own, lower
    assert ex._save_or_halt()
    assert verdict(ex)["ok"] and D(verdict(ex)["room_usd"]) == D("0.005")
    wander(rig, 3, start=2)
    assert rig.venue.sent == []                      # the latch holds
    assert ex._campaign_terminal["reason"] == X.CAMPAIGN_TERMINAL_REFUSAL
    again = rig.restart()
    assert D(verdict(again)["room_usd"]) == D("0.005")   # from the ledger
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    assert verdict(again)["reason"] == "CAMPAIGN_LOSS_EXHAUSTED"


# ================================================ the campaign loss room

def test_the_campaign_room_counts_the_fee(rig):
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.10")
    v = verdict(ex)
    assert v["ok"] and D(v["lost_usd"]) == D("0.12")
    assert D(v["room_usd"]) == CAP - D("0.12")
    assert v["markets"][W1] == "-0.12"


def test_a_campaign_spent_by_its_fees_submits_nothing(rig, monkeypatch):
    halt(monkeypatch, max_loss_usd="0.30")
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.29")            # 0.01 of room before the fee
    assert ex._save_or_halt()
    steps = wander(rig, 3)
    assert rig.venue.sent == [] and sum(s["placed"] for s in steps) == 0
    assert X.CAMPAIGN_TERMINAL_REFUSAL in reasons(steps)


def test_a_window_without_a_fee_leaves_the_room_it_always_did(rig, monkeypatch):
    halt(monkeypatch, max_loss_usd="0.30")
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", fee="0")          # rested: no fee
    settled(ex, W1, "-0.20")
    assert D(verdict(ex)["room_usd"]) == D("0.10")
    assert ex._save_or_halt()
    steps = wander(rig, 4)
    assert sum(s["placed"] for s in steps) > 0, reasons(steps)


def test_a_gain_before_fees_that_is_a_loss_after_takes_room(rig):
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "0.005")
    v = verdict(ex)
    assert D(v["lost_usd"]) == D("0.015")
    assert D(v["room_usd"]) == CAP - D("0.015")


HIST_AT = T0 - dt.timedelta(minutes=2)


def _doc(venue=None, **over):
    d = {"campaign_id": "fee-net", "started_utc":
         (T0 - dt.timedelta(hours=1)).isoformat(),
         "issued_utc": (T0 - dt.timedelta(minutes=30)).isoformat(),
         "expires_utc": (T0 + dt.timedelta(hours=1)).isoformat(),
         "max_loss_usd": "0.50", "venue_results": dict(venue or {})}
    d.update(over)
    return d


def _row(pnl, net=None, at=HIST_AT):
    r = {"at": at, "pnl": D(pnl)}
    if net is not None:
        r["net_pnl"] = D(net)
    return r


def test_the_verdict_reads_the_net_figure_and_never_a_better_one():
    v = X.campaign_loss_verdict(_doc(), {W1: _row("-0.10", "-0.12")}, T0)
    assert D(v["room_usd"]) == D("0.38")
    #: a history built by hand, without the net figure: exactly as before
    v = X.campaign_loss_verdict(_doc(), {W1: _row("-0.10")}, T0)
    assert D(v["room_usd"]) == D("0.40")
    #: a net figure ABOVE the recorded one is never believed
    v = X.campaign_loss_verdict(_doc(), {W1: _row("-0.10", "0.30")}, T0)
    assert D(v["room_usd"]) == D("0.40")
    #: and an unreadable one refuses
    bad = dict(_row("-0.10"), net_pnl="n/a")
    assert X.campaign_loss_verdict(_doc(), {W1: bad}, T0)["reason"] \
        == "CAMPAIGN_HISTORY_UNREADABLE"


def test_the_venue_comparison_stays_like_for_like():
    """The owner's figure is the venue's position row; it is compared with
    what the ledger RECORDED. A fee does not make a healthy campaign
    disagree, and a real disagreement still refuses."""
    early = T0 - dt.timedelta(minutes=40)         # before the document
    h = {W1: _row("-0.10", "-0.12", at=early)}
    v = X.campaign_loss_verdict(_doc({W1: "-0.10"}), h, T0)
    assert v["ok"], v
    #: what is COUNTED is the worse of the venue's figure and the net one
    assert v["markets"][W1] == "-0.12" and D(v["room_usd"]) == D("0.38")
    v = X.campaign_loss_verdict(_doc({W1: "-0.12"}), h, T0)
    assert v["reason"] == "CAMPAIGN_RESULT_DISAGREES"      # not weakened
    v = X.campaign_loss_verdict(_doc({W1: "-0.104"}), h, T0)
    assert v["ok"] and v["markets"][W1] == "-0.12"
    #: the venue's figure worse than both: it is the one counted
    h = {W1: _row("-0.10", "-0.101", at=early)}
    v = X.campaign_loss_verdict(_doc({W1: "-0.105"}), h, T0)
    assert v["ok"] and v["markets"][W1] == "-0.105"


# ============================================ the consecutive-loss stop

def test_two_windows_that_lose_only_after_fees_trip_the_stop():
    d = _doc(stop_consecutive_losses=2, stop_loss_per_window_usd="0.01")
    a, b = HIST_AT, HIST_AT + dt.timedelta(minutes=1)
    gross = {W1: _row("0.005", at=a), W2: _row("0.005", at=b)}
    assert X.campaign_loss_verdict(d, gross, T0)["ok"]       # as before
    net = {W1: _row("0.005", "-0.015", at=a),
           W2: _row("0.005", "-0.015", at=b)}
    v = X.campaign_loss_verdict(d, net, T0)
    assert v["reason"] == X.CONSEC_STOP_REASON
    #: a fee too small to reach the threshold does not count as a loss
    thin = {W1: _row("0.005", "-0.005", at=a),
            W2: _row("0.005", "-0.005", at=b)}
    assert X.campaign_loss_verdict(d, thin, T0)["ok"]


def test_the_stop_trips_through_the_executor_and_cancels(rig, monkeypatch):
    halt(monkeypatch, stop_consecutive_losses=2,
         stop_loss_per_window_usd="0.01")
    ex = rig.ex
    for i, m in enumerate((W1, W2)):
        fill(ex, m, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
        settled(ex, m, "0.005", at=T0 - dt.timedelta(minutes=3 - i))
    assert ex._save_or_halt()
    assert verdict(ex)["reason"] == X.CONSEC_STOP_REASON
    steps = wander(rig, 2)
    assert rig.venue.sent == [] and sum(s["placed"] for s in steps) == 0
    assert ex._campaign_terminal["reason"] \
        == X.CAMPAIGN_CONSEC_TERMINAL_REFUSAL
    #: recomputed from the durable ledger after a restart
    assert verdict(rig.restart())["reason"] == X.CONSEC_STOP_REASON


def test_an_unsettled_window_counts_toward_the_stop_with_its_fees(
        rig, monkeypatch):
    """`Session._pending_consec_refusal`: could the unsettled windows, all
    losing, complete the stop? Their worst case carries the fees paid."""
    halt(monkeypatch, stop_consecutive_losses=2,
         stop_loss_per_window_usd="0.28")
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.265", at=T0 - dt.timedelta(minutes=3))   # -0.285
    fill(ex, W2, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")  # unsettled

    class S:
        pass
    s = S()
    s.ex, s._now = ex, lambda: T0
    out = RUN.Session._pending_consec_refusal(s, [W2])
    #: 0.265 at risk + 0.02 paid = 0.285 >= 0.28: it could be loss two
    assert out and out["reason"] \
        == "CAMPAIGN_PENDING_COULD_COMPLETE_LOSS_STOP", out
    assert out["settled_run"] == 1 and out["pending_could_lose"] == 1


# ===================================================== the daily loss

def test_the_daily_room_counts_the_fee(rig):
    ex = rig.ex
    fill(ex, EARLY, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, EARLY, "-0.30", at=T0 - dt.timedelta(hours=1))
    assert ex.day_settled_pnl(T0) == D("-0.32")
    exp = {}
    cap, why = ex._reservation_cap(MARKET, T0, exp)
    assert why is None and cap == CAP - D("0.32")
    #: before the campaign began: the campaign room does not see it
    assert D(exp["campaign_loss_halt"]["room_usd"]) == CAP


def test_a_day_lost_by_its_fees_submits_nothing(rig):
    ex = rig.ex
    fill(ex, EARLY, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, EARLY, "-0.59", at=T0 - dt.timedelta(hours=1))   # -0.61
    assert ex._save_or_halt()
    exp = {}
    assert ex._reservation_cap(MARKET, T0, exp)[1][0] \
        == "WORST_CASE_DAILY_LOSS_EXHAUSTED"
    steps = wander(rig, 3)
    assert rig.venue.sent == [] and sum(s["placed"] for s in steps) == 0
    assert any("DAILY_LOSS" in r for r in reasons(steps)), reasons(steps)


def test_every_reader_of_the_day_figure_gets_the_same_net_number(rig):
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    fill(ex, W2, C.UP, "0.5", "0.47")
    settled(ex, W1, "-0.265")
    settled(ex, W2, "0.265")
    by = ex.day_settled_by_market(T0)
    assert by == {W1: D("-0.285"), W2: D("0.265")}
    assert sum(by.values(), D(0)) == ex.day_settled_pnl(T0) == D("-0.02")
    hist = ex.settled_history()
    assert {m: r["net_pnl"] for m, r in hist.items()} == by


# ============================== the account service's figures (like for like)

def _own(ex):
    return RUN.OwnSettled.of(ex.day_settled_by_market(T0),
                             ex.settled_history(), pending=[])


def _risk(results):
    day = T0.strftime("%Y-%m-%d")
    return {"utc_day": day, "retired_results_utc_day": {
        "utc_day": day, "results": dict(results)}}


def test_the_fee_the_account_service_did_not_book_is_added_once(rig):
    """That service books  redemption - cost  and no fee. The gap between
    its booking and this lane's net result is the fee; a booking that
    already equals the net result adds nothing."""
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.265")
    own = _own(ex)
    add, full, gaps = RUN._own_not_in_account_ledger(
        own, _risk({W1: "-0.265"}))
    assert (add, full) == (D("-0.02"), []) and D(gaps[W1]) == D("-0.02")
    add, _f, _g = RUN._own_not_in_account_ledger(own, _risk({W1: "-0.285"}))
    assert add == 0
    #: nothing published: the whole net loss
    assert RUN._own_not_in_account_ledger(own, {"utc_day": "x"})[0] \
        == D("-0.285")


def test_the_account_reconciliation_compares_the_recorded_figures(
        rig, monkeypatch):
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.265", at=T0 - dt.timedelta(hours=2))
    own = _own(ex)
    assert own.by_market[W1] == D("-0.285")
    ok = RUN.campaign_reconciliation(own, _risk({W1: "-0.265"}), T0)
    assert ok["ok"] and ok["checked"] == [W1], ok
    #: a booking that really differs from the record still refuses
    bad = RUN.campaign_reconciliation(own, _risk({W1: "-0.20"}), T0)
    assert not bad["ok"] and bad["failed"][W1].startswith("DIFFERS:own=-0.265")


def test_the_lifetime_addition_counts_the_fee(rig):
    ex = rig.ex
    fill(ex, W1, C.DOWN, "0.5", "0.53", taker=True, fee="0.02")
    settled(ex, W1, "-0.265")
    out = RUN._own_not_in_lifetime(_own(ex), {}, D("0"))
    assert out["add"] == D("-0.285") and out["by_market"] == {W1: "-0.285"}


# =============================================== the window worst case

def test_the_worst_case_a_loss_limit_reads_carries_the_fees_paid(rig):
    ex = rig.ex
    fill(ex, MARKET, C.UP, "0.5", "0.47")
    fill(ex, MARKET, C.DOWN, "0.3", "0.53", taker=True, fee="0.02")
    #: 0.235 + 0.159 paid; DOWN wins: 0.394 - 0.3 = 0.094
    assert ex.market_worst_loss(MARKET, T0) == D("0.094")
    assert ex.market_worst_loss(MARKET, T0, fees=True) == D("0.114")
    assert X.risk_worst_loss(ex, MARKET, T0) == D("0.114")
    after, before = X._loss_comparison(ex, MARKET, T0,
                                       [(C.UP, D("0.2"), D("0.50"))])
    assert before == D("0.114")
    #: DOWN wins: 0.394 + 0.10 - 0.3, + the 0.02 paid. The leg itself
    #: carries no fee here: its caller adds that once
    assert after == D("0.214")


def test_fees_already_in_the_cost_are_not_added_again(rig, monkeypatch):
    monkeypatch.setenv(X.STRADDLE_PAYOFF_SIZING_ENV, "ON")
    ex = rig.ex
    fill(ex, MARKET, C.UP, "0.5", "0.47")
    fill(ex, MARKET, C.DOWN, "0.3", "0.53", taker=True, fee="0.02")
    assert ex.fees_outside_cost(MARKET) == 0
    assert ex.market_worst_loss(MARKET, T0) \
        == ex.market_worst_loss(MARKET, T0, fees=True) == D("0.114")


def test_a_working_crossing_order_is_assumed_to_pay_its_worst_fee(rig):
    ex = rig.ex
    fill(ex, MARKET, C.UP, "5", "0.49")
    fill(ex, MARKET, C.DOWN, "5", "0.51", taker=True, filled="0")
    assert est(5, "0.51") == D("0.14")
    assert ex._working_fees(MARKET) == {MARKET: {C.DOWN: D("0.14")}}
    #: DOWN wins: the DOWN order is not assumed filled -> 2.45, no fee.
    #: UP wins: it is -> 2.45 + 2.55 - 5 = 0.00, plus its 0.14.
    assert ex.market_worst_loss(MARKET, T0, fees=True) == D("2.45")
    #: where the outcome that fills it is the worst one, the fee shows
    fill(ex, W3, C.UP, "5", "0.40")
    fill(ex, W3, C.DOWN, "5", "0.51", taker=True, filled="0")
    fill(ex, W3, C.DOWN, "5", "0.40")
    #: UP wins: 2.00 + 2.00 + 2.55 - 5 = 1.55 (+0.14); DOWN wins: 4.00 - 5
    assert ex.market_worst_loss(W3, T0) == D("1.55")
    assert ex.market_worst_loss(W3, T0, fees=True) == D("1.69")


def test_a_working_post_only_order_pays_no_fee(rig):
    """The maker fee is zero wherever this lane books one:
    `booked_order_fee` and `_resv_fee`."""
    ex = rig.ex
    fill(ex, MARKET, C.UP, "5", "0.49")
    fill(ex, MARKET, C.DOWN, "5", "0.51", filled="0")       # resting
    assert ex._working_fees() == {}
    assert X.Btc5mExecutor._resv_fee("5", "0.51", True) == 0
    assert X.booked_order_fee({"post_only": True, "price": "0.51"},
                              D("5"), D("0.11")) == 0
    assert ex.market_worst_loss(MARKET, T0, fees=True) \
        == ex.market_worst_loss(MARKET, T0)


def test_a_partly_filled_crossing_order_pays_on_both_parts_once(rig):
    ex = rig.ex
    fill(ex, MARKET, C.UP, "5", "0.49")
    fill(ex, MARKET, C.DOWN, "5", "0.51", taker=True, filled="2",
         fee="0.06")
    #: 2 filled: 0.06 as the venue stated; 3 working: 0.11*3*.2499 -> 0.09
    assert ex.fees_outside_cost(MARKET) == D("0.06")
    assert ex._working_fees(MARKET) == {MARKET: {C.DOWN: D("0.09")}}
    #: UP wins: 2.45 + 1.02 + 1.53 - 5 = 0.00, + 0.06 + 0.09
    #: DOWN wins: 2.45 + 1.02 - 2 = 1.47, + 0.06
    assert ex.market_worst_loss(MARKET, T0) == D("1.47")
    assert ex.market_worst_loss(MARKET, T0, fees=True) == D("1.53")


def test_the_fee_moves_from_estimate_to_paid_without_being_counted_twice(
        rig):
    ex = rig.ex
    fill(ex, W3, C.UP, "5", "0.40")
    fill(ex, W3, C.DOWN, "5", "0.40")
    row = fill(ex, W3, C.DOWN, "5", "0.51", taker=True, filled="0")
    working = ex.market_worst_loss(W3, T0, fees=True)
    assert working == D("1.69")                          # 1.55 + 0.14
    #: it fills, and the venue states its commission
    row.update(state=X.FILLED, filled_qty="5", filled_cost="2.55",
               venue_fees="0.14")
    inv = ex._ledger["inventory"][W3][C.DOWN]
    inv.update(qty="10", cost="4.55")
    assert ex._working_fees(W3) == {}
    #: UP wins: 6.55 - 5 = 1.55, + 0.14 paid. The same 1.69, not 1.83.
    assert ex.market_worst_loss(W3, T0, fees=True) == working


def test_a_test_double_is_called_exactly_as_before(rig):
    class Double:
        def market_worst_loss(self, market, now, legs=()):
            return D("1") if legs else D("0.5")
    d = Double()
    assert X._loss_comparison(d, MARKET, T0, [("UP", 1, 1)]) \
        == (D("1"), D("0.5"))
    assert X.risk_worst_loss(d, MARKET, T0) == D("0.5")
    #: and a real executor whose method was replaced on the instance
    rig.ex.market_worst_loss = lambda m, now, legs=(): D("7")
    assert X.risk_worst_loss(rig.ex, MARKET, T0) == D("7")
    assert X._loss_comparison(rig.ex, MARKET, T0, []) == (D("7"), D("7"))


# ====================================== unsettled windows and the room

def test_an_unsettled_window_takes_its_fees_out_of_the_campaign_room(rig):
    ex = rig.ex
    fill(ex, W2, C.UP, "0.5", "0.47")
    fill(ex, W2, C.DOWN, "0.3", "0.53", taker=True, fee="0.02")
    #: 0.394 paid - 0.3 matched = 0.094, + 0.02
    assert ex.pending_worst_case_usd(exclude=MARKET) == D("0.114")
    assert ex.pending_worst_case_usd(exclude=W2) == 0
    #: and a crossing order still working in it: 0.2 @ 0.50 + 0.01
    fill(ex, W2, C.DOWN, "0.2", "0.50", taker=True, filled="0")
    assert ex.pending_worst_case_usd(exclude=MARKET) \
        == D("0.114") + D("0.10") + D("0.01")
    exp = {}
    cap, why = ex._reservation_cap(MARKET, T0, exp)
    assert why is None
    assert D(exp["pending_worst_case_usd"]) == D("0.224")


# ======================================= the opening's recovery reserve

def _judge(ex, legs, budget, **kw):
    ex._step_loss_room = D("50")
    exp = {"scaled_campaign_loss_budget_usd": str(budget),
           "daily_loss_room_usd": "50"}
    return ex._scaled_loss_fault(MARKET, legs, T0, exp, **kw), exp


def test_the_opening_reserve_is_one_fee_not_two(rig):
    """Five contracts a side at 0.49, resting. Worst case 2.45; the reserve
    for ONE crossing recovery of five at 0.50 is 0.14. Nothing is working
    and nothing has filled, so no other fee exists to add: the opening
    needs 2.59 of room exactly as it did."""
    ex = rig.ex
    pair = [(C.UP, D("5"), D("0.49")), (C.DOWN, D("5"), D("0.49"))]
    assert X.Btc5mExecutor._resv_fee(D("5"), D("0.50"), False) == D("0.14")
    out, exp = _judge(ex, pair, "2.58", recovery_qty=D("5"))
    assert out[0] == "OPEN_RECOVERY_RESERVATION_ROOM"
    assert out[1]["worst_case_loss_usd"] == "2.45"
    assert out[1]["fee_buffer_usd"] == "0.14"
    out, exp = _judge(ex, pair, "2.59", recovery_qty=D("5"))
    assert out is None and exp["worst_case_settlement_loss_usd"] == "2.45"


def test_a_crossing_candidate_carries_its_own_fee_once(rig):
    """`_place` with the gross/loss split off hands the order's own worst
    fee to the loss check; with the split on `_resv_split_terms` adds it."""
    ex = rig.ex
    fill(ex, MARKET, C.UP, "5", "0.49")
    leg = [(C.DOWN, D("5"), D("0.51"))]
    #: DOWN wins without the order filling: 2.45 lost. The order's own
    #: worst fee, 0.14, on top.
    out, exp = _judge(ex, leg, "2.58", leg_fee=D("0.14"))
    assert out[0] == "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"
    assert out[1]["worst_case_loss_usd"] == "2.59"
    out, exp = _judge(ex, leg, "2.59", leg_fee=D("0.14"))
    assert out is None and exp["worst_case_settlement_loss_usd"] == "2.59"
    #: no fee handed in (a post-only order): the figure it always was
    out, exp = _judge(ex, leg, "2.45")
    assert out is None and exp["worst_case_settlement_loss_usd"] == "2.45"


def test_the_split_adds_the_candidates_fee_once(rig, monkeypatch):
    ex = rig.ex
    ex._step_loss_room = D("50")
    fill(ex, MARKET, C.UP, "5", "0.49")
    exp = {"scaled_campaign_loss_budget_usd": "50",
           "daily_loss_room_usd": "50"}
    why, terms = ex._resv_split_terms(MARKET, C.DOWN, D("5"), D("0.51"),
                                      False, T0, exp)
    assert why is None
    assert terms["usd"] == D("2.55") + D("0.14")          # held with its fee
    #: 2.45 worst (DOWN wins, unfilled) + this order's 0.14
    assert terms["kw"]["loss_usd"] == D("2.59")
    why, terms = ex._resv_split_terms(MARKET, C.UP, D("5"), D("0.49"),
                                      False, T0, exp)
    #: 2.45 + 2.45 worst, + this order's 0.14 -- and nothing else
    assert terms["kw"]["loss_usd"] == D("5.04")


# ================================== nothing is looser, for any ledger

class Small:
    """The executor's own readers over a small ledger."""
    for _n in ("inventory", "fees_paid", "day_settled_pnl",
               "day_settled_by_market", "settled_history",
               "market_worst_loss", "pending_worst_case_usd",
               "pending_settlement", "_resting", "fees_outside_cost",
               "_working_fees"):
        locals()[_n] = getattr(X.Btc5mExecutor, _n, None)
    _ledger_ok = True

    def __init__(self):
        self._ledger = {"orders": {}, "inventory": {}, "settled": {}}
        self._settlement_parses = {}

    def _now(self):
        return T0


def _random_ledger(rng, *, fees):
    ex = Small()
    markets = ["cpc-btc-updown-5m-2026-11-11-%02d%02dz" % (11, 5 * i)
               for i in range(rng.randint(1, 5))]
    for m in markets:
        for _ in range(rng.randint(1, 5)):
            qty = D(rng.randint(1, 60)) / 10
            px = D(rng.randint(5, 95)) / 100
            taker = fees and rng.random() < 0.5
            part = rng.choice(["all", "all", "some", "none"])
            filled = {"all": qty, "none": D(0),
                      "some": (qty / 2).quantize(D("0.1"))}[part]
            fee = None
            if fees and filled > 0 and rng.random() < 0.7:
                fee = D(rng.randint(0, 9)) / 100 if taker else D(0)
            fill(ex, m, rng.choice(C.SIDES), qty, px, taker=taker,
                 filled=filled, fee=fee,
                 state=None if part == "all" else rng.choice(
                     [X.LIVE, X.UNCERTAIN, X.CANCELLED]))
        if rng.random() < 0.6:
            mode = rng.choice([None, False, True])
            more = {} if mode is None else {"fees_in_cost": mode}
            if mode is True:
                inv = ex._ledger["inventory"][m]
                more["cost_total"] = str(
                    sum(D(inv[s]["cost"]) for s in C.SIDES)
                    + sum(X.Btc5mExecutor.fees_paid(ex, m).values()))
            settled(ex, m, D(rng.randint(-300, 300)) / 1000,
                    at=T0 - dt.timedelta(minutes=rng.randint(1, 50)), **more)
            for r in ex._ledger["orders"].values():
                if r["market"] == m and r["state"] != X.FILLED:
                    r["state"] = X.CANCELLED
            if fees and rng.random() < 0.5:
                #: a commission stated or restated after the settlement
                for r in ex._ledger["orders"].values():
                    if r["market"] == m and D(r["filled_qty"]) > 0 \
                            and r["post_only"] is False:
                        r["venue_fees"] = str(D(rng.randint(0, 9)) / 100)
    return ex, markets


def _old_pending_worst(ex, exclude):
    """`pending_worst_case_usd` as it was: no fee anywhere."""
    total = D(0)
    open_by = {}
    for r in ex._ledger["orders"].values():
        left = D(r["qty"]) - D(r["filled_qty"])
        if r["state"] in X.OPEN and left > 0:
            open_by[r["market"]] = open_by.get(r["market"], D(0)) \
                + left * D(r["price"])
    for m in set(ex.pending_settlement()) | set(open_by):
        if m == exclude:
            continue
        legs = {s: ex._ledger["inventory"].get(m, {}).get(
            s, {"qty": "0", "cost": "0"}) for s in C.SIDES}
        cost = sum(D(legs[s]["cost"]) for s in C.SIDES)
        sure = min(D(legs[s]["qty"]) for s in C.SIDES)
        total += max(D(0), cost - sure) + open_by.get(m, D(0))
    return total


@pytest.mark.parametrize("seed", range(40))
def test_for_any_ledger_no_figure_is_better_and_no_room_larger(
        seed, monkeypatch):
    rng = random.Random(1000 + seed)
    if seed % 4 == 3:
        monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    ex, markets = _random_ledger(rng, fees=True)
    hist = ex.settled_history()
    recorded = {m: r["pnl"] for m, r in hist.items()}
    #: the settled figures
    by = ex.day_settled_by_market(T0)
    assert set(by) == set(recorded)
    for m in by:
        assert by[m] <= recorded[m] and hist[m]["net_pnl"] == by[m]
        fee = sum(ex.fees_paid(m).values())
        if ex._ledger["settled"][m].get("fees_in_cost") is True:
            assert recorded[m] - fee <= by[m]     # never the fee twice
        else:
            assert by[m] == recorded[m] - fee     # exactly once
    assert ex.day_settled_pnl(T0) == sum(by.values(), D(0)) \
        <= sum(recorded.values(), D(0))
    #: the campaign room and the stop
    d = _doc(max_loss_usd="5.00", stop_consecutive_losses=2,
             stop_loss_per_window_usd="0.05")
    old = X.campaign_loss_verdict(
        d, {m: {k: v for k, v in r.items() if k != "net_pnl"}
            for m, r in hist.items()}, T0)
    new = X.campaign_loss_verdict(d, hist, T0)
    if new.get("ok"):
        assert old.get("ok")
        assert D(new["room_usd"]) <= D(old["room_usd"])
        assert D(new["lost_usd"]) >= D(old["lost_usd"])
        assert new["consecutive_losses_now"] >= 0
    if not old.get("ok"):
        assert not new.get("ok")                  # a stop is never lifted
    #: the worst cases
    for m in markets:
        was = ex.market_worst_loss(m, T0)
        now = ex.market_worst_loss(m, T0, fees=True)
        assert was is not None and now is not None and now >= was
        assert now - was <= sum(ex.fees_paid(m).values()) + sum(
            (ex._working_fees(m).get(m) or {}).values())
        assert ex.pending_worst_case_usd(exclude=m) \
            >= _old_pending_worst(ex, m)


@pytest.mark.parametrize("seed", range(20))
def test_with_no_fee_anywhere_every_figure_is_what_it_was(seed):
    rng = random.Random(5000 + seed)
    ex, markets = _random_ledger(rng, fees=False)
    hist = ex.settled_history()
    assert all(r["net_pnl"] == r["pnl"] for r in hist.values())
    assert ex.day_settled_by_market(T0) == {m: r["pnl"]
                                            for m, r in hist.items()}
    assert ex.day_settled_pnl(T0) == sum(
        (r["pnl"] for r in hist.values()), D(0))
    d = _doc(max_loss_usd="5.00", stop_consecutive_losses=2,
             stop_loss_per_window_usd="0.05")
    bare = {m: {k: v for k, v in r.items() if k != "net_pnl"}
            for m, r in hist.items()}
    assert X.campaign_loss_verdict(d, hist, T0) \
        == X.campaign_loss_verdict(d, bare, T0)
    assert ex._working_fees() == {}
    for m in markets:
        assert ex.market_worst_loss(m, T0, fees=True) \
            == ex.market_worst_loss(m, T0)
        assert ex.pending_worst_case_usd(exclude=m) \
            == _old_pending_worst(ex, m)


def test_a_working_order_of_unstated_kind_carries_the_taker_fee_on_its_remainder():
    """The conservative reading: only a row that SAYS it is post-only is counted without a fee. A row
    that states no kind, like one that says it crosses, carries the worst taker fee on what is still
    open (1 at 0.05: 0.11 x 0.05 x 0.95 rounded up to the cent = 0.01)."""
    from tests.test_l5_btc5m_cancel_race_reservation import _o, _sess
    worst = lambda **kw: X.Btc5mExecutor.pending_worst_case_usd(_sess({"a": _o("w1", X.LIVE, **kw)}))  # noqa: E731
    assert worst() == D("0.05")                         # stated post-only: no fee
    assert worst(post_only=None) == D("0.06")           # unstated: taker fee
    assert worst(post_only=False) == D("0.06")          # stated crossing: taker fee
