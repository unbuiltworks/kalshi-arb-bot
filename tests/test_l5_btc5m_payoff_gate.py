"""PAYOFF ADMISSION GATE and VENUE-FEE FLOOR (execution-validation
candidate, 2026-12-03).

The gate may only REFUSE a straddle leg the existing machinery would
place; it never adds, prices or sizes one. The fee floor may only RAISE
the taker fee the completion economics are checked at.
"""
import json
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_one_sided_control import (     # noqa: F401
    _controller_on, decide, inv, legs, tup)
from tests.test_l5_taker_pair_completion import fault, order  # noqa: F401
from tests.test_l5_taker_pair_completion import _notional_cap  # noqa: F401

GATE = dict(straddle_payoff_gate=True)
BOOKS = [("0.30", "0.31"), ("0.50", "0.51"), ("0.70", "0.71"),
         ("0.48", "0.53"), ("0.10", "0.13")]
HELD = [inv("0", "0"), inv("0.08", "0.048"), inv("0.09", "0.0405")]


def _places(r):
    return sorted((o["side"], str(o["price"]), str(o["qty"]))
                  for o in r["orders"] if o.get("op") == "PLACE")


def test_off_by_default_changes_nothing():
    assert C.Params().straddle_payoff_gate is False
    for b, a in BOOKS:
        for h in HELD:
            assert _places(decide(h, b, a, t=40.0)) == _places(
                decide(h, b, a, t=40.0, straddle_payoff_gate=False))


def test_gate_only_ever_removes_orders():
    for b, a in BOOKS:
        for h in HELD:
            off = set(_places(decide(h, b, a, t=40.0)))
            on = set(_places(decide(h, b, a, t=40.0, **GATE)))
            assert on <= off, (b, a, h)


def test_a_join_at_the_bid_on_a_one_tick_book_is_refused_at_5c_as():
    #: edge = mid - bid - 0.05 = 0.005 - 0.05 < 0 on a flat position:
    #: never a hedge, so no value
    r = decide(inv("0", "0"), "0.50", "0.51", t=40.0, **GATE)
    assert _places(r) == []


def test_admission_function_values():
    p = C.Params(straddle_payoff_as=D("0"))
    ok = C.payoff_admission(C.UP, D("0.40"), D("0.1"),
                            {C.UP: (D(0), D(0)), C.DOWN: (D(0), D(0))},
                            D("0.50"), D("0.52"), p)
    assert ok["ok"] and D(ok["edge"]) == D("0.11")
    bad = C.payoff_admission(C.UP, D("0.40"), D("0.1"),
                             {C.UP: (D(0), D(0)), C.DOWN: (D(0), D(0))},
                             D("0.40"), D("0.41"), C.Params())
    assert not bad["ok"]
    junk = C.payoff_admission(C.UP, "x", D("0.1"),
                              {C.UP: (D(0), D(0)), C.DOWN: (D(0), D(0))},
                              D("0.40"), D("0.41"), C.Params())
    assert not junk["ok"] and junk["why"] == "UNREADABLE"


def test_payoff_as_can_only_be_raised(monkeypatch):
    for v, want in (("0.01", "0.05"), ("0", "0.05"), ("x", "0.05"),
                    ("0.08", "0.08"), ("0.9", "0.05")):
        monkeypatch.setenv(X.STRADDLE_PAYOFF_AS_ENV, v)
        assert X.straddle_payoff_as() == D(want)


def test_gate_env_is_explicit(monkeypatch):
    for v, want in (("", False), ("yes", False), ("1", True), ("ON", True)):
        monkeypatch.setenv(X.STRADDLE_PAYOFF_GATE_ENV, v)
        assert X.straddle_payoff_gate() is want


def test_fee_floor_only_raises(monkeypatch):
    for v, want in (("0.05", None), ("0.0695", None), ("0.11", D("0.11")),
                    ("0.3", None), ("x", None)):
        monkeypatch.setenv(X.TAKER_FEE_COEF_FLOOR_ENV, v)
        assert X.taker_fee_coef_floor() == want


def test_fee_floor_refuses_a_pair_profitable_only_at_the_schedule(
        monkeypatch):
    monkeypatch.setenv(X.TAKER_COMPLETION_ENV, "1")
    #: basis 0.42 + 0.55 = 0.97; schedule fee (0.095) ~0.0235 -> locks
    #: ~0.0065 < 1c already refuses; choose a cheaper basis that passes at
    #: 0.095 but not at 0.25
    base = fault(basis=D("0.40"))
    monkeypatch.setenv(X.TAKER_FEE_COEF_FLOOR_ENV, "0.25")
    raised = fault(basis=D("0.40"))
    #: 0.40 + 0.55 + 0.095*0.55*0.45 (0.0235) = 0.9735 <= 0.99: passes;
    #: at 0.25 the fee is 0.0619 -> 1.0119: refused
    assert base is None
    assert raised == "TAKER_PAIR_NOT_PROFITABLE_AT_VENUE_FEE"
    #: at the live 0.11 (0.0272 -> 0.9772) it still passes
    monkeypatch.setenv(X.TAKER_FEE_COEF_FLOOR_ENV, "0.11")
    assert fault(basis=D("0.40")) is None
    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV)
    assert fault(basis=D("0.40")) == base


def _rest(side, price, qty="0.1", oid="r1"):
    return [{"id": oid, "side": side, "price": D(price), "qty": D(qty),
             "age_s": 5.0, "reason": "STRADDLE_LEG"}]


def test_a_resting_leg_without_payoff_value_is_cancelled():
    from tests.test_l5_btc5m_one_sided_control import decide as dec
    import inspect
    if "resting" not in inspect.signature(dec).parameters:
        import pytest
        pytest.skip("fixture has no resting argument")
    r = dec(inv("0", "0"), "0.50", "0.51", t=40.0, resting=_rest(C.UP, "0.50"),
            **GATE)
    assert {"op": "CANCEL", "id": "r1"} in [
        {"op": o["op"], "id": o.get("id")} for o in r["orders"]]


def test_below_ticks_rests_under_the_bid_and_defaults_to_join():
    def up(r):
        g = legs(r, C.UP)
        return None if not g else D(str(g[0]["price"]))
    j = up(decide(inv("0", "0"), "0.40", "0.45", t=40.0))
    b2 = up(decide(inv("0", "0"), "0.40", "0.45", t=40.0,
                   straddle_below_ticks=2))
    assert j is None or j == D("0.40")
    assert b2 is None or b2 == D("0.38")
    assert C._book_rung(C.UP, D("0.40"), D("0.45"),
                        C.Params(straddle_below_ticks=2), D("0.01")) == D("0.38")
    assert C._book_rung(C.UP, D("0.40"), D("0.45"),
                        C.Params(straddle_below_ticks=1, straddle_join_ticks=1),
                        D("0.01")) is None


def test_below_ticks_env_bounds(monkeypatch):
    for v, want in (("", 0), ("2", 2), ("4", 0), ("-1", 0), ("x", 0)):
        monkeypatch.setenv(X.STRADDLE_BELOW_TICKS_ENV, v)
        assert X.straddle_below_ticks() == want


# ------------------------------------------- stop adding below cost (B)
BC = dict(straddle_stop_adding_below_cost=True)


def test_below_cost_off_by_default_changes_nothing():
    assert C.Params().straddle_stop_adding_below_cost is False
    for b, a in BOOKS:
        for h in HELD:
            assert _places(decide(h, b, a, t=40.0)) == _places(
                decide(h, b, a, t=40.0, straddle_stop_adding_below_cost=False))


def test_heavy_side_below_its_cost_gets_no_new_leg_light_side_still_quoted():
    #: UP 0.08 held at avg 0.60; UP bid now 0.50 -> below cost
    held = inv("0.08", "0.048")
    on = decide(held, "0.50", "0.51", t=40.0, **BC)
    assert legs(on, C.UP) == []
    assert "HEAVY_SIDE_BELOW_COST" in json.dumps(on, default=str)
    off = decide(held, "0.50", "0.51", t=40.0)
    assert legs(on, C.DOWN) == legs(off, C.DOWN)


def test_heavy_side_above_its_cost_is_unaffected():
    #: UP avg 0.45, bid 0.50 -> above cost
    held = inv("0.09", "0.0405")
    assert _places(decide(held, "0.50", "0.51", t=40.0, **BC)) == _places(
        decide(held, "0.50", "0.51", t=40.0))


def test_below_cost_only_ever_removes_orders():
    for b, a in BOOKS:
        for h in HELD:
            off = set(_places(decide(h, b, a, t=40.0)))
            on = set(_places(decide(h, b, a, t=40.0, **BC)))
            assert on <= off, (b, a, h)


def test_below_cost_env(monkeypatch):
    for v, want in (("", False), ("x", False), ("1", True), ("on", True)):
        monkeypatch.setenv(X.STRADDLE_STOP_ADD_BELOW_COST_ENV, v)
        assert X.straddle_stop_adding_below_cost() is want


# ------------------------------------------- dynamic win-win sizing
SZ = dict(straddle_payoff_sizing=True)


def test_win_win_range_math():
    #: 0.10 UP held for 0.045 (avg 0.45); DOWN at 0.40: x in
    #: [(0.045-0)/(0.60), (0.10-0.045)/0.40] = [0.075, 0.1375]; xstar 0.10
    i = {C.UP: (D("0.10"), D("0.045")), C.DOWN: (D("0"), D("0"))}
    r = C.win_win_range(i, C.DOWN, D("0.40"))
    assert r["xmin"] == D("0.075") and r["xmax"] == D("0.1375")
    assert r["xstar"] == D("0.10")
    #: at 0.56 the pair costs 1.01: no win-win quantity
    assert C.win_win_range(i, C.DOWN, D("0.56")) is None
    #: a taker fee narrows the range
    rf = C.win_win_range(i, C.DOWN, D("0.40"), D("0.0264"))
    assert rf["xmax"] < r["xmax"] and rf["xmin"] > r["xmin"]


def test_sizing_is_dynamic_after_a_fill_and_both_outcomes_end_positive():
    held = inv("0.10", "0.045")              # UP 0.10 @ 0.45
    r = decide(held, "0.58", "0.59", t=40.0, **SZ)   # DOWN bid 0.41
    dn = legs(r, C.DOWN)
    assert dn, r["why"]
    q, px = D(str(dn[0]["qty"])), D(str(dn[0]["price"]))
    assert q == D("0.10")                    # max-min: equalise
    assert D("0.10") - D("0.045") - q * px > 0       # UP wins
    assert q - D("0.045") - q * px > 0               # DOWN wins


def test_flat_market_keeps_the_fixed_opening_clip():
    flat = inv()
    assert _places(decide(flat, "0.50", "0.51", t=40.0, **SZ)) == _places(
        decide(flat, "0.50", "0.51", t=40.0))


def test_sizing_never_exceeds_existing_caps():
    for b, a in BOOKS:
        for h in HELD:
            r = decide(h, b, a, t=40.0, **SZ)
            for o in legs(r):
                assert D(str(o["qty"])) * D(str(o["price"])) <= D("0.30")


def test_no_profitable_quantity_means_hold_not_forced():
    #: UP 0.10 @ 0.60 avg; DOWN bid 0.45 -> pair 1.05: no win-win, and the
    #: payoff module at 5c AS does not add: nothing on DOWN
    held = inv("0.10", "0.060")
    r = decide(held, "0.54", "0.55", t=40.0, **SZ)
    assert legs(r, C.DOWN) == []
    assert "PAYOFF_NO_QUANTITY" in json.dumps(r, default=str)


def test_sizing_env(monkeypatch):
    for v, want in (("", False), ("x", False), ("1", True), ("on", True)):
        monkeypatch.setenv(X.STRADDLE_PAYOFF_SIZING_ENV, v)
        assert X.straddle_payoff_sizing() is want


# ------------------- pre-deployment demonstrations (owner, 2026-12-03)
def _outcomes(up_q, up_c, dn_q, dn_c):
    c = D(up_c) + D(dn_c)
    return D(up_q) - c, D(dn_q) - c


def test_demo_quantity_rises_above_the_opening_clip_when_optimal():
    #: UP 0.30 held for 0.12 (avg 0.40); DOWN bid 0.45. Opening clip at
    #: 0.45 is 0.05/0.45 -> 0.11 contracts; the max-min win-win quantity is
    #: 0.30 (equalise), which fits the $0.30 side cap ($0.135).
    held = inv("0.30", "0.12")
    r = decide(held, "0.54", "0.55", t=40.0, **SZ)
    dn = legs(r, C.DOWN)
    assert dn, r["why"]
    q, px = D(str(dn[0]["qty"])), D(str(dn[0]["price"]))
    clip = (D("0.05") / px).quantize(D("0.01"), rounding="ROUND_FLOOR")
    assert q == D("0.30") and q > clip
    up, down = _outcomes("0.30", D("0.12"), q, q * px)
    assert up > 0 and down > 0 and min(up, down) == D("0.0450")


def test_demo_quantity_shrinks_to_the_cap_room_never_above():
    #: same position but DOWN already holds $0.25 of cost: only $0.05 of
    #: side room is left -> quantity cut to fit, cap not raised
    held = inv("0.60", "0.24", "0.10", "0.025")
    r = decide(held, "0.54", "0.55", t=40.0, **SZ)
    for o in legs(r, C.DOWN):
        assert D("0.025") + D(str(o["qty"])) * D(str(o["price"])) <= D("0.30")


def test_demo_recalculates_after_a_partial_fill():
    #: after 0.12 of the 0.30 DOWN order filled, the next decision wants
    #: only the remaining 0.18 -- not another 0.30
    held = inv("0.30", "0.12", "0.12", "0.054")
    r = decide(held, "0.54", "0.55", t=45.0, **SZ)
    dn = legs(r, C.DOWN)
    assert dn and D(str(dn[0]["qty"])) == D("0.18")


def test_demo_accounts_for_outstanding_orders():
    #: a DOWN completion of 0.30 is already resting at 0.44: a further
    #: DOWN order must not over-complete. Every fill state of the resting
    #: order is checked, so the new quantity keeps both outcomes > 0 even
    #: if the resting one fills too.
    held = inv("0.30", "0.12")
    resting = [{"id": "r1", "side": C.DOWN, "price": D("0.44"),
                "qty": D("0.30"), "age_s": 5.0, "reason": "STRADDLE_LEG"}]
    i = {C.UP: (D("0.30"), D("0.12")), C.DOWN: (D("0"), D("0"))}
    res = C.win_win_quantity(i, C.DOWN, D("0.45"), D("0"),
                             [{"side": C.DOWN, "price": D("0.44"),
                               "qty": D("0.30")}], D("1"), D("0.01"))
    if res is not None:
        q = res["qty"]
        up, dn = _outcomes("0.30", D("0.12"), D("0.30") + q,
                           D("0.132") + q * D("0.45"))
        assert up > 0 and dn > 0
    r = decide(held, "0.54", "0.55", t=40.0, resting=resting, **SZ)
    for o in legs(r, C.DOWN):
        assert D(str(o["qty"])) <= D("0.30")


def test_demo_includes_fees():
    #: a taker fee per contract narrows the win-win set and lowers the
    #: guaranteed outcome relative to the same maker price
    i = {C.UP: (D("0.30"), D("0.12")), C.DOWN: (D("0"), D("0"))}
    mk = C.win_win_quantity(i, C.DOWN, D("0.50"), D("0"), [], D("1"), D("0.01"))
    fee = D("0.11") * D("0.50") * D("0.50")
    tk = C.win_win_quantity(i, C.DOWN, D("0.50"), fee, [], D("1"), D("0.01"))
    assert mk is not None and tk is not None
    assert tk["worst_after"] < mk["worst_after"]
    #: at 0.58 + fee the pair no longer locks
    assert C.win_win_quantity(i, C.DOWN, D("0.58"),
                              D("0.11") * D("0.58") * D("0.42"),
                              [], D("1"), D("0.01")) is None


def test_demo_preserves_locked_profit():
    #: locked: UP 0.30 / DOWN 0.30 for 0.252 -> both outcomes +0.048. A
    #: further UP leg may not reduce the guaranteed +0.048.
    i = {C.UP: (D("0.30"), D("0.12")), C.DOWN: (D("0.30"), D("0.132"))}
    r = C.win_win_quantity(i, C.UP, D("0.40"), D("0"), [], D("1"), D("0.01"))
    assert r is None or r["worst_after"] >= r["worst_before"]
    held = inv("0.30", "0.12", "0.30", "0.132")
    out = decide(held, "0.40", "0.41", t=60.0, **SZ)
    for o in legs(out):
        s, q, px = o["side"], D(str(o["qty"])), D(str(o["price"]))
        uq = D("0.30") + (q if s == C.UP else 0)
        dq = D("0.30") + (q if s == C.DOWN else 0)
        up, dn = _outcomes(uq, D("0.12"), dq, D("0.132") + q * px)
        assert min(up, dn) >= D("0.048")


def test_demo_executor_folds_fees_into_cost_only_when_sizing_is_on(monkeypatch):
    class Fake:
        _ledger = {"inventory": {"m": {"UP": {"qty": "0.30", "cost": "0.12"}}},
                   "orders": {"a": {"market": "m", "side": "UP",
                                    "filled_qty": "0.30", "price": "0.40",
                                    "post_only": False, "venue_fees": None},
                              "b": {"market": "m", "side": "UP",
                                    "filled_qty": "0.10", "price": "0.40",
                                    "post_only": True}}}
    Fake.inventory = X.Btc5mExecutor.inventory
    Fake.fees_paid = X.Btc5mExecutor.fees_paid
    f = Fake()
    monkeypatch.delenv(X.STRADDLE_PAYOFF_SIZING_ENV, raising=False)
    assert f.inventory("m")["UP"]["cost"] == D("0.12")
    monkeypatch.setenv(X.STRADDLE_PAYOFF_SIZING_ENV, "1")
    #: 0.11 * 0.30 * 0.40 * 0.60 = 0.00792 -> ceiling to the cent = 0.01
    assert f.inventory("m")["UP"]["cost"] == D("0.13")
    f._ledger["orders"]["a"]["venue_fees"] = "0.02"   # venue's own figure wins
    assert f.inventory("m")["UP"]["cost"] == D("0.14")


def test_resting_check_fails_closed_past_its_supported_count():
    i = {C.UP: (D("0.30"), D("0.12")), C.DOWN: (D("0"), D("0"))}
    many = [{"side": C.DOWN, "price": D("0.30"), "qty": D("0.01")}
            for _ in range(C.WW_MAX_RESTING + 1)]
    r = C.payoff_quantity(C.DOWN, D("0.45"), i, D("0.54"), D("0.55"),
                          C.Params(straddle_payoff_sizing=True), D("1"),
                          resting=many)
    assert r["qty"] is None and r["why"] == "RESTING_COUNT_UNSUPPORTED"
    ok = C.payoff_quantity(C.DOWN, D("0.45"), i, D("0.54"), D("0.55"),
                           C.Params(straddle_payoff_sizing=True), D("1"),
                           resting=many[:C.WW_MAX_RESTING])
    assert ok["why"] != "RESTING_COUNT_UNSUPPORTED"
    #: and through decide(): nine resting legs -> no new sized leg
    held = inv("0.30", "0.12")
    rs = [{"id": "r%d" % k, "side": C.DOWN, "price": D("0.30"),
           "qty": D("0.01"), "age_s": 5.0, "reason": "STRADDLE_LEG"}
          for k in range(C.WW_MAX_RESTING + 1)]
    out = decide(held, "0.54", "0.55", t=40.0, resting=rs, **SZ)
    assert all(o.get("op") == "CANCEL" for o in out["orders"]
               if o.get("side") == C.DOWN) or not legs(out, C.DOWN)


# ------------------- unified inventory-aware sizing (owner, 2026-12-03)
UNI = dict(straddle_payoff_sizing=True, straddle_unified_sizing=True,
           straddle_stop_adding_below_cost=True,
           straddle_max_completed_pair_cost=D("0.96"),
           straddle_completion_pair_cost=D("0.96"))


def _buys(r, side=None):
    return [o for o in r["orders"] if o.get("op", "PLACE") == "PLACE"
            and (side is None or o["side"] == side)]


def test_unified_off_by_default():
    assert C.Params().straddle_unified_sizing is False


def test_unified_needs_payoff_sizing_to_do_anything():
    held = inv("0", "0", "0.09", "0.0495")          # DOWN 0.09 @ 0.55
    a = decide(held, "0.50", "0.51", t=20.0,
               **dict(UNI, straddle_payoff_sizing=False))
    b = decide(held, "0.50", "0.51", t=20.0,
               **dict(UNI, straddle_payoff_sizing=False,
                      straddle_unified_sizing=False))
    assert _places(a) == _places(b)


def test_one_order_per_side_and_maker_completion_rests_at_the_best_bid():
    #: the traced defect: DOWN 0.09 @ 0.55 held, UP bid 0.40. Before: a
    #: STRADDLE_LEG and a STRADDLE_COMPLETION on UP together. Now one
    #: UP order, at the bid, no maker completion.
    held = inv("0", "0", "0.09", "0.0495")
    r = decide(held, "0.40", "0.41", t=20.0, **UNI)
    up = _buys(r, C.UP)
    assert len(up) == 1, r["orders"]
    assert up[0]["reason"] == "STRADDLE_LEG"
    assert D(str(up[0]["price"])) == D("0.40")         # best bid, not 0.41-cap
    q = D(str(up[0]["qty"]))
    assert q - D("0.0495") - q * D("0.40") > 0         # UP wins
    assert D("0.09") - D("0.0495") - q * D("0.40") > 0  # DOWN wins


def test_best_bid_used_even_when_above_the_096_maker_cap():
    #: DOWN held @0.55; UP bid 0.43 -> pair 0.98 (> 0.96) is still win-win
    held = inv("0", "0", "0.10", "0.055")
    r = decide(held, "0.43", "0.44", t=20.0, **UNI)
    up = _buys(r, C.UP)
    assert len(up) == 1 and D(str(up[0]["price"])) == D("0.43")
    old = decide(held, "0.43", "0.44", t=20.0,
                 **dict(UNI, straddle_unified_sizing=False))
    assert all(D(str(o["price"])) <= D("0.41") for o in _buys(old, C.UP))


def test_locked_position_cancels_an_order_that_could_break_the_lock():
    held = inv("0.10", "0.045", "0.10", "0.054")    # both outcomes +0.001
    bad = _rest(C.UP, "0.45", "0.10", "r9")[0]
    r = decide(held, "0.45", "0.46", t=60.0, resting=[bad], **UNI)
    assert {"op": "CANCEL", "id": "r9"} in r["orders"]
    lock = r["evaluation"]["unified_lock"]
    assert lock["locked"] and "r9" in lock["cancelled"]


def test_a_pending_cancel_still_counts_as_a_possible_fill():
    #: locked; an UP order is being cancelled. A new DOWN order is judged
    #: together with it, and anything that could lower the floor with
    #: that fill is withheld; nothing re-cancels the pending order.
    held = inv("0.10", "0.045", "0.10", "0.054")
    pend = dict(_rest(C.UP, "0.45", "0.10", "p1")[0], cancel_pending=True)
    r = decide(held, "0.45", "0.46", t=60.0, resting=[pend], **UNI)
    assert {"op": "CANCEL", "id": "p1"} not in r["orders"]
    lock = r["evaluation"]["unified_lock"]
    assert lock["pending_risk"] is True
    up, dn = C._ww_outcomes(tup(held), [(C.UP, D("0.45"), D("0.10"))] + [
        (o["side"], D(str(o["price"])), D(str(o["qty"])))
        for o in _buys(r)])
    #: whatever was placed cannot make the pending fill's state worse
    assert min(up, dn) >= min(C._ww_outcomes(
        tup(held), [(C.UP, D("0.45"), D("0.10"))]))


def test_unified_env(monkeypatch):
    for v, want in (("", False), ("x", False), ("1", True), ("on", True)):
        monkeypatch.setenv("L5_BTC5M_STRADDLE_UNIFIED_SIZING", v)
        assert X.straddle_unified_sizing() is want
