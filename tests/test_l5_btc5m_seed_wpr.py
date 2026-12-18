"""WHOLE-POSITION REBALANCE on the Win-Win SEED path (L5_BTC5M_WHOLE_POSITION_REBALANCE=ON; default off).

With L5_BTC5M_WINWIN_SEED=ON the seed owns placement (the executor refuses core PLACEs with
WINWIN_MODE_OWNS_PLACEMENT), so the controller / adaptive-completion correction never reaches the venue. The
seed's lot-priced complement caps the underweight side at ceiling - fee - unit cost of the unmatched lots; at
14:10Z that pulled a worst-case-improving UP buy under the touch. Pure-rule tests."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_cheap_ladder as L

UP, DOWN = "UP", "DOWN"
#: the 14:10Z inventory: UP 1.3 for 1.10, DOWN 2.2 for 0.386; 0.9 DOWN unmatched at 0.175/ct
QTY = {UP: D("1.3"), DOWN: D("2.2")}
COST = {UP: D("1.1"), DOWN: D("0.386")}
LOTS = {UP: [], DOWN: [(D("0.9"), D("0.175"))]}


def comp(price="0.70", qty="0.9"):
    return {"side": UP, "price": D(price), "qty": D(qty), "post_only": True, "kind": "COMPLEMENT"}


def book(up_bid):
    b = D(up_bid)
    return {"bid": b, "ask": b + D("0.01"), "age_s": 0.1}


def rule(*, want=None, wpr=True, qty=QTY, cost=COST, pending=(), fits=None, slots_free=4, up_bid="0.88",
         fee="0"):
    kw = dict(cost=cost, pending=list(pending), wpr=True, slots_free=slots_free) if wpr else {}
    return WW.lot_complement(want=[comp()] if want is None else list(want), qty=qty, own=[], book=book(up_bid),
                             cfg=L.cfg(), fee=D(fee), open_lots=LOTS, fits=fits or (lambda o: True),
                             ceiling=D("0.98"), **kw)


def worst(qty, cost, filled=(), pending=()):
    """worst outcome with `filled` [(side, q, px, fee_usd)] added as filled, `pending` reserved"""
    qty, cost = dict(qty), dict(cost)
    for s, q, px, fe in filled:
        qty[s] += q
        cost[s] += q * px + fe
    return WW.wpr_worst(qty, cost, list(pending))


def test_switch_exact_on_only():
    assert WW.whole_position_rebalance_on({WW.WPR_ENV: "ON"})
    assert not any(WW.whole_position_rebalance_on({WW.WPR_ENV: v}) for v in ("", "on", "1", "YES"))
    assert not WW.whole_position_rebalance_on({})


def test_off_byte_identical_lot_cap_pulls_under_the_touch():
    out, tr = rule(wpr=False)
    assert tr["why"] == "OK" and out[0]["price"] == D("0.80") and "whole_position_rebalance" not in tr


def test_1410_on_buys_up_at_the_touch_sized_to_maximise_the_worst_case():
    out, tr = rule()
    assert tr["why"] == "OK_WHOLE_POSITION_REBALANCE"
    o = out[0]
    assert (o["side"], o["price"], o["qty"], o["post_only"]) == (UP, D("0.88"), D("0.90"), True)
    assert worst(QTY, COST) == D("-0.186")
    assert worst(QTY, COST, [(UP, D("0.90"), D("0.88"), ZERO)]) == D("-0.078")
    #: not independently profitable: pair cost 0.88 + 0.175 > 1, admitted on the whole position
    assert D("0.88") + D("0.175") > 1


ZERO = D("0")


def test_outstanding_and_cancel_pending_orders_count_at_their_worst():
    #: an outstanding DOWN bid 0.5 @ 0.10 (cancel-pending or not) lowers the UP-outcome worst by 0.05
    pend = [(DOWN, D("0.5"), D("0.10"), ZERO)]
    out, tr = rule(pending=pend)
    w = tr["whole_position_rebalance"]
    assert w["worst_before"] == "-0.2360"
    q = out[0]["qty"]
    #: the optimum over 0.01 lots, verified exhaustively
    best = max((worst(QTY, COST, [(UP, D(k) / 100, D("0.88"), ZERO)], pend), D(k) / 100) for k in range(1, 91))
    assert q == best[1] and D(w["worst_after"]) == best[0].quantize(D("0.0001"))


def test_fee_counts_in_the_worst_case():
    out, tr = rule(fee="0.02")
    assert out[0]["price"] == D("0.88")
    assert worst(QTY, COST, [(UP, out[0]["qty"], D("0.88"), out[0]["qty"] * D("0.02"))]) \
        == D(tr["whole_position_rebalance"]["worst_after"])


def test_floor_locked_keeps_existing_behaviour():
    cost = {UP: D("0.9"), DOWN: D("0.30")}          # worst = 1.3 - 1.2 = +0.1: Win-Win
    out, tr = rule(cost=cost)
    assert tr["why"] == "OK" and out[0]["price"] == D("0.80")


def test_whole_set_check_still_decides():
    #: a smaller improving quantity that fits is used (exposure cap binding at 0.5)
    out, tr = rule(fits=lambda o: all(x["qty"] <= D("0.5") for x in o if x.get("wpr")))
    assert out[0]["price"] == D("0.88") and out[0]["qty"] == D("0.50")
    assert tr["whole_position_rebalance"]["fit_reduced_qty"] == "0.50"
    out, tr = rule(fits=lambda o: not any(x.get("wpr") for x in o))
    assert out[0]["price"] == D("0.80") and tr["why"] == "OK"
    out, tr = rule(fits=lambda o: False)
    assert out == [comp()] and tr["why"] == "DOES_NOT_FIT"


def test_no_complement_proposed_adds_one_only_with_a_free_slot():
    out, tr = rule(want=[])
    assert len(out) == 1 and out[0]["kind"] == "COMPLEMENT" and out[0]["price"] == D("0.88")
    out, tr = rule(want=[], slots_free=0)
    assert out == [] and tr["whole_position_rebalance"]["why"] == "NO_SLOT"


def test_cap_not_binding_or_not_improving_falls_back():
    #: bid under the per-lot cap: the earlier rule prices it (joins the bid)
    out, tr = rule(up_bid="0.78")
    assert tr["why"] == "OK" and out[0]["price"] == D("0.78")
    #: UP at 0.99 cannot improve (-0.186 + 0.01q vs 0.714 - 0.99q): improves slightly; at a bid where UP
    #: buying cannot help (UP already heavy) the rule does not apply (no DOWN-side override here)
    q2 = {UP: D("2.2"), DOWN: D("1.3")}
    c2 = {UP: D("0.386"), DOWN: D("1.1")}
    out, tr = WW.lot_complement(want=[comp()], qty=q2, own=[], book=book("0.88"), cfg=L.cfg(), fee=ZERO,
                                open_lots=LOTS, fits=lambda o: True, ceiling=D("0.98"), cost=c2, pending=[],
                                wpr=True, slots_free=4)
    assert tr.get("why") != "OK_WHOLE_POSITION_REBALANCE"


def test_never_more_than_the_unmatched_quantity_and_maker_at_bid():
    out, tr = rule(up_bid="0.84")       # optimum at/above the unmatched 0.9: capped there (no overshoot)
    assert out[0]["qty"] <= D("0.9") and out[0]["price"] == D("0.84") and out[0]["post_only"] is True
