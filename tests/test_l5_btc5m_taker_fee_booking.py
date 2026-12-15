"""Taker (non-post-only) recovery fill booking, window 1910z, 2026-12-15.

The opening's DOWN post-only leg was rejected; the opening-recovery path
crossed DOWN 0.5 at limit 0.41 and the venue executed it at wire 0.61 (own
0.39). The lane settled the window at -0.215, the account ledger booked it
at -0.205 and the venue's activity feed put it at -0.215: a one-cent taker
fee. These tests pin, with those numbers:

  * the fill is booked at the venue's executed price, never the limit;
  * a stated commission is charged once, in the plan, the settlement
    ledger and (the defect fixed here) the session report's by_strategy
    payoffs, whose fee lookup used the wrong order id and always read 0;
  * `settled_net_usd` does not subtract a fee the settlement already holds;
  * the opt-in booking floor (default OFF: parity) never lets a stated zero
    on a crossing fill book better than the venue's cash;
  * C102's 0.27 x 0.06 crossing fill: its formula fee is 0.0013, below a
    cent, so nothing differed there;
  * the reserve allowlist still REFUSES a BOOKED_TOO_OPTIMISTIC row
    (fail closed, unchanged), and the lane adds the uncovered cent.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_arm_reserve_allowlist as RA
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN

M = "cpc-btc-updown-5m-2026-12-15-1910z"
UTC = dt.timezone.utc
T = dt.datetime(2026, 12, 15, 19, 12, 30, tzinfo=UTC)
P = X.COID_PREFIX
TAKER = P + "t"


class Venue:
    def __init__(self):
        self.rows = {}

    def order(self, vid):
        return dict(self.rows[vid])

    def __getattr__(self, n):
        raise AssertionError("unexpected transport.%s" % n)


def order(side, price, qty, vid, filled="0", cost="0", state="LIVE", **kw):
    r = {"market": M, "side": side, "price": price, "qty": qty,
         "filled_qty": filled, "filled_cost": cost, "state": state,
         "venue_order_id": vid, "created_at": T.isoformat(),
         "strategy": "MH"}
    r.update(kw)
    return r


def build(tmp_path, commission, qty="0.5", limit="0.41", avg="0.6100",
          others=True):
    """The 1910z book just before the taker leg is read: UP 1.5 @ 0.52 and
    DOWN 0.5 @ 0.46 (maker), and the crossing DOWN leg sent, unread."""
    orders = {TAKER: order("DOWN", limit, qty, "VT", post_only=False)}
    if others:
        orders[P + "u"] = order("UP", "0.52", "1.5", "VU", filled="1.5",
                                cost="0.78", state="FILLED", post_only=True,
                                venue_fees="0", fill_price_source=X.FILL_PX_LIMIT)
        orders[P + "d"] = order("DOWN", "0.46", "0.5", "VD", filled="0.5",
                                cost="0.23", state="FILLED", post_only=True,
                                venue_fees="0", fill_price_source=X.FILL_PX_LIMIT)
    inv = {}
    for r in orders.values():
        leg = inv.setdefault(M, {}).setdefault(
            r["side"], {"qty": "0", "cost": "0"})
        leg["qty"] = str(D(leg["qty"]) + D(r["filled_qty"]))
        leg["cost"] = str(D(leg["cost"]) + D(r["filled_cost"]))
    p = tmp_path / "ledger.json"
    p.write_text(json.dumps({"version": X.LEDGER_VERSION, "orders": orders,
                             "inventory": inv, "settled": {},
                             "halted_reason": None, "halt_kind": None}))
    v = Venue()
    row = {"marketSlug": M, "cumQuantity": qty, "quantity": qty,
           "leavesQuantity": "0", "state": "ORDER_STATE_FILLED",
           "avgPx": avg}
    if commission is not None:
        row["commissionNotionalTotalCollected"] = commission
    v.rows["VT"] = row
    ex = X.Btc5mExecutor(v, str(p), now_fn=lambda: T)
    assert ex._ledger_ok
    got = ex._read(TAKER, [])
    assert got["ok"] is True and got["terminal"] is True
    return ex


@pytest.fixture
def sizing(monkeypatch):
    monkeypatch.setenv(X.STRADDLE_PAYOFF_SIZING_ENV, "1")
    monkeypatch.delenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, raising=False)
    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)


def test_the_fill_is_booked_at_the_venue_price_not_the_limit(tmp_path,
                                                            sizing):
    ex = build(tmp_path, "0.0100")
    r = ex._ledger["orders"][TAKER]
    assert D(r["filled_cost"]) == D("0.195")           # 0.5 x 0.39, not 0.205
    assert r["fill_price_source"] == X.FILL_PX_VENUE
    assert D(RUN._executed_price(r)) == D("0.39")


def test_1910z_a_stated_cent_gives_the_settled_minus_0215(tmp_path, sizing):
    ex = build(tmp_path, "0.0100")
    inv = ex.inventory(M)
    assert inv["UP"]["cost"] == D("0.78")
    assert inv["DOWN"]["cost"] == D("0.435")           # 0.195 + 0.23 + 0.01
    assert ex.fees_paid(M) == {"UP": D(0), "DOWN": D("0.01")}
    st = ex._profit_lock_state(M)
    assert st["ok"] is True                            # the plan's vector
    assert st["cost"]["DOWN"] == D("0.435")
    lots = {l_["id"]: l_ for l_ in ex._mh_lots(M)}
    assert lots[TAKER]["cost"] == D("0.205")           # 0.195 + fee 0.01
    out = ex.settle(M, False)                          # DOWN won
    assert D(str(out["settlement_pnl"])) == D("-0.215")
    assert out["fees_in_cost"] is True


def test_a_stated_zero_books_minus_0205_with_the_floor_off(tmp_path, sizing):
    """PARITY: flag unset, a stated zero is booked as stated."""
    ex = build(tmp_path, "0.0000")
    assert ex.fees_paid(M)["DOWN"] == D(0)
    assert D(str(ex.settlement_arithmetic(M, False)["settlement_pnl"])) \
        == D("-0.205")


def test_the_floor_never_books_better_than_the_venue_cash(tmp_path, sizing,
                                                         monkeypatch):
    """ON: 0.11 x 0.5 x 0.41 x 0.59 = 0.0133 -> 0.02 (rounded UP), so the
    window books -0.225 <= the activity feed's -0.215."""
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    ex = build(tmp_path, "0.0000")
    assert ex.fees_paid(M)["DOWN"] == D("0.02")
    pnl = D(str(ex.settlement_arithmetic(M, False)["settlement_pnl"]))
    assert pnl == D("-0.225") and pnl <= D("-0.215")
    lots = {l_["id"]: l_ for l_ in ex._mh_lots(M)}
    assert lots[TAKER]["cost"] == D("0.215")


@pytest.mark.parametrize("flag", ["", "ON"])
def test_the_floor_never_lowers_a_stated_fee_or_charges_a_maker(
        tmp_path, sizing, monkeypatch, flag):
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, flag)
    ex = build(tmp_path, "0.0300")                     # above the formula
    assert ex.fees_paid(M) == {"UP": D(0), "DOWN": D("0.03")}


@pytest.mark.parametrize("raw", ["on", "1", "TRUE", " ON", "YES"])
def test_the_floor_is_on_only_for_exact_ON(tmp_path, sizing, monkeypatch,
                                           raw):
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, raw)
    assert X.taker_fee_booking_floor_on() is False
    assert build(tmp_path, "0.0000").fees_paid(M)["DOWN"] == D(0)


def test_an_unstated_commission_is_estimated_as_before(tmp_path, sizing):
    ex = build(tmp_path, None)
    assert ex.fees_paid(M)["DOWN"] == D("0.02")


def test_c102_1640z_small_crossing_fill_formula_fee_is_below_a_cent(
        tmp_path, sizing, monkeypatch):
    """DOWN 0.27 x 0.06: 0.11 x 0.06 x 0.27 x 0.73 = 0.0013. A venue that
    charges whole cents charges nothing, so its order row and its cash
    agreed at zero and no ledger differed."""
    raw = D("0.11") * D("0.06") * D("0.27") * D("0.73")
    assert raw < D("0.005")
    ex = build(tmp_path, "0.0000", qty="0.06", limit="0.27", avg="0.7300",
               others=False)
    assert ex.fees_paid(M)["DOWN"] == D(0)
    monkeypatch.setenv(X.TAKER_FEE_BOOKING_FLOOR_ENV, "ON")
    assert ex.fees_paid(M)["DOWN"] == D("0.01")        # ON: a cent, rounded up


# ------------------------------------------------------ the session report

class _S:
    """Just enough of a Session for `Session.fees`."""
    def __init__(self, ex):
        self.ex, self.market, self.t = ex, M, ex.transport


def test_by_strategy_charges_the_fee_keyed_by_venue_order_id(tmp_path,
                                                             sizing):
    ex = build(tmp_path, "0.0100")
    fees = RUN.Session.fees(_S(ex))
    assert fees["per_order"]["VT"] == "0.0100"         # keyed by VENUE id
    assert TAKER not in fees["per_order"]
    blk = RUN._attribution_block(ex, M, {"up_won": False}, fees)["MH"]
    assert D(blk["cost_total_usd"]) == D("1.205")      # fills, no fees
    assert D(blk["venue_fees_usd"]) == D("0.01")       # was 0 before the fix
    assert D(blk["payoff_if_down_usd"]) == D("-0.215")  # was -0.205
    assert D(blk["payoff_if_up_usd"]) == D("0.285")


def test_by_strategy_still_reads_a_fee_keyed_by_client_id(tmp_path, sizing):
    ex = build(tmp_path, "0.0100")
    fees = {"complete": True, "per_order": {TAKER: "0.0100"}}
    blk = RUN._attribution_block(ex, M, {"up_won": False}, fees)["MH"]
    assert D(blk["venue_fees_usd"]) == D("0.01")


def test_settled_net_counts_each_fee_once():
    fees = {"complete": True, "total_usd": "0.01"}
    #: the fee is already in the settlement figure
    assert RUN._settled_net(D("-0.215"), fees, {"fees_in_cost": True}) \
        == "-0.215"
    #: it is not: subtracted, as before
    assert RUN._settled_net(D("-0.205"), fees, {"fees_in_cost": False}) \
        == "-0.215"
    assert RUN._settled_net(D("-0.205"), fees, {}) == "-0.215"
    assert RUN._settled_net(None, fees, {}) is None
    assert RUN._settled_net(D("1"), {"complete": False, "total_usd": "0"},
                            {}) is None


# ---------------------------------------- the account ledger's side, as is

def test_the_lane_adds_the_cent_the_account_ledger_lacks():
    own = RUN.OwnSettled.of({M: D("-0.215")})
    risk = {"utc_day": "2026-12-15", "retired_results_utc_day": {
        "utc_day": "2026-12-15", "results": {M: "-0.205"}}}
    add, full, gaps = RUN._own_not_in_account_ledger(own, risk)
    assert add == D("-0.01") and full == []
    assert {m: D(v) for m, v in gaps.items()} == {M: D("-0.01")}


def test_the_allowlist_still_refuses_a_booked_too_optimistic_row():
    """FAIL CLOSED, UNCHANGED: the publisher's row for a settled own window
    whose booking is a cent better than the venue's fills is not a pending
    settlement; it stays counted against the allowlist."""
    now = dt.datetime(2026, 12, 15, 19, 20, 0, tzinfo=UTC)
    rows = [{"market": M, "reason": "BOOKED_TOO_OPTIMISTIC", "usd": "-0.01"}]
    own_pending = {M: {"worst_case_usd": "0.215"}}
    own, cls = RA._own_pending_rows(rows, 1, {}, own_pending, now)
    assert own == {}
    assert cls[0]["class"] == "UNEXPLAINED"
    assert cls[0]["why"] == "REASON_NOT_PENDING_SETTLEMENT"
    for flag in (True, False):
        own, _ = RA._own_pending_rows(
            rows, 1, {}, {M: {"worst_case_usd": "0.215", "own_settled": {
                "venue_resolved": True, "provisional": False,
                "settled_at": "2026-12-15T19:16:00+00:00",
                "settlement_pnl": "-0.215"}}}, now, settled_lag=flag)
        assert own == {}
