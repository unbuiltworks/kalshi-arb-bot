"""NO AVERAGING DOWN INTO A FALLING SIDE (DEFAULT OFF).

Evidence (131 live BTC5m windows, subset replay with equal-volume random
controls; reports/l5_btc5m_residual_paths_20261205.md on the research
branch): buys that EXTEND a side at a price below our last fill on that side
are worth -3.5 c/contract and are negative in every chronological split.
Blocking only those beats 100% of equal-volume random-drop controls on the
current build (+$0.245 over 97 windows), while completions and buys at or
above the anchor are untouched.

These tests pin: OFF (the default) is byte-identical; only EXTENDING
quantity below anchor - tol is removed (completion up to the deficit is
kept, trimmed on the grid); at/above-anchor orders are never touched;
resting below-anchor legs beyond the budget are cancelled oldest-first
kept; pending cancels count against the budget; a side with no anchor is
unaffected; the env fails toward the strictest reading, never "off".
"""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_one_sided_control import (     # noqa: F401
    _controller_on, inv, legs, live_params)

STEP, MINQ = D("0.01"), D("0.01")


def _inv(uq="0", uc="0", dq="0", dc="0"):
    return {C.UP: (D(uq), D(uc)), C.DOWN: (D(dq), D(dc))}


def _buy(side, price, qty):
    return C._place(side, D(price), D(qty), "STRADDLE_LEG")


def _rest(oid, side, price, qty, age=5.0):
    return {"id": oid, "side": side, "price": D(price), "qty": D(qty),
            "age_s": age}


def run(i, want, last, tol="0", rest=(), pend=()):
    want = list(want)
    out = C._no_avg_down(i, list(rest), list(pend), want, last, D(tol),
                         STEP, MINQ)
    for o in out["_drop"]:
        want.remove(o)
    for o, q in out["_trim"]:
        o["qty"] = q
    return out, want


# ------------------------------------------------------------- pure rule

def test_default_is_off():
    assert C.Params().straddle_no_avg_down_tol is None


def test_no_anchor_on_a_side_we_do_not_hold_means_nothing_changes():
    w = [_buy(C.DOWN, "0.30", "0.05")]
    out, after = run(_inv("0.10", "0.05"), w, {})
    assert after == w and not out["withheld"] and not out["cancelled"]
    #: no anchor map at all (guard not wired): off
    w = [_buy(C.UP, "0.30", "0.05")]
    out, after = run(_inv("0.10", "0.05"), w, None)
    assert after == w and out["on"] is False


def test_extending_buy_below_the_last_fill_is_withheld():
    #: UP heavy (0.10 vs 0), last UP fill 0.50, new UP bid at 0.30
    out, after = run(_inv("0.10", "0.05"), [_buy(C.UP, "0.30", "0.05")],
                     {C.UP: D("0.50")})
    assert after == [] and out["withheld"] == ["UP@0.30"]


def test_buy_at_or_above_the_anchor_is_untouched():
    for px in ("0.50", "0.55"):
        w = [_buy(C.UP, px, "0.05")]
        out, after = run(_inv("0.10", "0.05"), w, {C.UP: D("0.50")})
        assert after == w and not out["withheld"]


def test_tolerance_allows_small_drops_only():
    w1 = [_buy(C.UP, "0.48", "0.05")]
    _, after = run(_inv("0.10", "0.05"), w1, {C.UP: D("0.50")}, tol="0.02")
    assert after == w1                                   # 2c drop allowed
    w2 = [_buy(C.UP, "0.47", "0.05")]
    _, after = run(_inv("0.10", "0.05"), w2, {C.UP: D("0.50")}, tol="0.02")
    assert after == []                                   # 3c drop is not


def test_completion_quantity_is_kept_and_extension_is_trimmed():
    #: DOWN light by 0.03 (UP 0.10, DOWN 0.07); DOWN fell below its last fill
    i = _inv("0.10", "0.05", "0.07", "0.035")
    w = [_buy(C.DOWN, "0.40", "0.05")]
    out, after = run(i, w, {C.DOWN: D("0.50")})
    assert [o["qty"] for o in after] == [D("0.03")]
    assert out["trimmed"] == ["DOWN@0.40:0.05->0.03"]
    #: a completion that fits entirely is untouched
    w = [_buy(C.DOWN, "0.40", "0.02")]
    _, after = run(i, w, {C.DOWN: D("0.50")})
    assert after == w


def test_orders_that_can_already_fill_consume_the_budget():
    i = _inv("0.10", "0.05", "0.07", "0.035")               # deficit 0.03
    w = [_buy(C.DOWN, "0.40", "0.03")]
    #: a pending cancel on DOWN for 0.02 can still fill: only 0.01 left
    out, after = run(i, w, {C.DOWN: D("0.50")},
                     pend=[_rest("p1", C.DOWN, "0.45", "0.02")])
    assert [o["qty"] for o in after] == [D("0.01")]
    #: an at/above-anchor DOWN buy of 0.03 uses all of it: withheld
    w = [_buy(C.DOWN, "0.55", "0.03"), _buy(C.DOWN, "0.40", "0.03")]
    out, after = run(i, w, {C.DOWN: D("0.50")})
    assert [str(o["price"]) for o in after] == ["0.55"]


def test_resting_below_anchor_legs_beyond_the_budget_are_cancelled():
    i = _inv("0.10", "0.05", "0.07", "0.035")               # deficit 0.03
    rest = [_rest("old", C.DOWN, "0.40", "0.03", age=30.0),
            _rest("new", C.DOWN, "0.41", "0.03", age=5.0),
            _rest("fine", C.DOWN, "0.52", "0.01", age=1.0)]
    #: 'fine' (at/above) takes 0.01 -> budget 0.02: 'old' (0.03) does not
    #: fit, nor does 'new': both cancelled
    out, _ = run(i, [], {C.DOWN: D("0.50")}, rest=rest)
    assert sorted(out["cancelled"]) == ["new", "old"]
    #: without the at/above leg, the oldest that fits is kept
    out, _ = run(i, [], {C.DOWN: D("0.50")}, rest=rest[:2])
    assert out["cancelled"] == ["new"]


def test_resting_already_being_cancelled_is_not_cancelled_twice():
    i = _inv("0.10", "0.05")
    w = [{"op": "CANCEL", "id": "r1"}]
    out, _ = run(i, w, {C.UP: D("0.50")},
                 rest=[_rest("r1", C.UP, "0.30", "0.05")])
    assert out["cancelled"] == []


def test_the_other_side_is_never_touched():
    w = [_buy(C.DOWN, "0.20", "0.05")]
    _, after = run(_inv("0.10", "0.05"), w, {C.UP: D("0.50")})
    assert after == w


def test_property_only_ever_removes_or_shrinks_and_never_below_deficit():
    rng = random.Random(11)
    for _ in range(400):
        uq, dq = (D(rng.randint(0, 30)) / 100 for _ in range(2))
        i = _inv(uq, uq * D("0.5"), dq, dq * D("0.5"))
        last = {s: D(rng.randint(5, 95)) / 100 for s in C.SIDES
                if rng.random() < 0.8}
        w = [_buy(rng.choice(C.SIDES), D(rng.randint(1, 99)) / 100,
                  D(rng.randint(1, 10)) / 100) for _ in range(rng.randint(0, 4))]
        before = [(o["side"], o["price"], o["qty"]) for o in w]
        out, after = run(i, w, last, tol=rng.choice(["0", "0.01", "0.02"]))
        for o in after:
            src = [b for b in before if b[0] == o["side"] and b[1] == o["price"]]
            assert src and o["qty"] <= max(b[2] for b in src)
            assert o["qty"] >= MINQ
        #: whatever is placed below an anchor fits inside that side's deficit
        for s in C.SIDES:
            if s not in last:
                continue
            thr = last[s] - D(out["tol"])
            o_ = C.DOWN if s == C.UP else C.UP
            deficit = max(D(0), i[o_][0] - i[s][0])
            below = sum((o["qty"] for o in after
                         if o["side"] == s and o["price"] < thr), D(0))
            at = sum((o["qty"] for o in after
                      if o["side"] == s and o["price"] >= thr), D(0))
            assert below <= max(D(0), deficit - at)


# ------------------------------------------------------ through decide()

HELD = inv("0.10", "0.050")          # UP 0.10 at avg 0.50, DOWN 0


def _dec(bid, ask, last=None, **kw):
    return C.decide(book={"bid": bid, "ask": ask, "age_s": 0.1},
                    t_in_window_s=40.0, inventory=HELD, resting=[],
                    params=live_params(**kw), p_up=None,
                    p_source="VENUE_INDEX", p_age_s=1.0, last_fill_px=last)


def _places(r):
    return sorted((o["side"], str(o["price"]), str(o["qty"]))
                  for o in r["orders"] if o.get("op", "PLACE") == "PLACE")


@pytest.mark.parametrize("bid,ask", [("0.30", "0.31"), ("0.50", "0.51"),
                                     ("0.70", "0.71"), ("0.10", "0.13")])
def test_decide_off_is_identical_with_or_without_anchors(bid, ask, monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    a = C.decide(book={"bid": bid, "ask": ask, "age_s": 0.1},
                 t_in_window_s=40.0, inventory=HELD, resting=[],
                 params=live_params(), p_up=None, p_source="VENUE_INDEX",
                 p_age_s=1.0)
    b = _dec(bid, ask, last={C.UP: D("0.60")})
    assert a == b
    assert "no_avg_down" not in (a.get("evaluation") or {})


@pytest.mark.parametrize("bid,ask", [("0.30", "0.31"), ("0.50", "0.51"),
                                     ("0.70", "0.71"), ("0.10", "0.13")])
def test_decide_on_only_removes_extending_up_buys_below_anchor(bid, ask, monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    off = _dec(bid, ask)
    on = _dec(bid, ask, last={C.UP: D("0.60")},
              straddle_no_avg_down_tol=D("0"))
    assert set(_places(on)) <= set(_places(off))
    #: UP is heavy (deficit 0): no UP buy below 0.60 survives
    assert all(D(p) >= D("0.60") for s, p, _ in _places(on) if s == C.UP)
    #: DOWN (no anchor) is exactly as before
    assert [x for x in _places(on) if x[0] == C.DOWN] == \
        [x for x in _places(off) if x[0] == C.DOWN]
    assert on["evaluation"]["no_avg_down"]["anchor"] == {C.UP: "0.60"}


# ---------------------------------------------------------------- env

def test_env_unset_is_off_and_bad_values_are_strictest(monkeypatch):
    monkeypatch.delenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, raising=False)
    assert X.straddle_no_avg_down_tol() is None
    for v, want in (("", None), ("  ", None), ("0", D("0")),
                    ("0.02", D("0.02")), ("0.10", D("0.10")),
                    ("0.11", D("0")), ("-0.01", D("0")), ("x", D("0")),
                    ("nan", D("0")), ("inf", D("0"))):
        monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, v)
        assert X.straddle_no_avg_down_tol() == want, v


# ----------------------------------------------- executor: the anchor

from tests.test_l5_btc5m_execution import (          # noqa: E402,F401
    FIRST, MARKET, Rig, armed, clean_env, opened)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_ledger_records_no_anchor_while_the_guard_is_unset(rig, armed):
    opened(rig)
    rig.venue.fill("v1", "0.05")
    rig.tick().step()
    leg = rig.disk()["inventory"][MARKET]["UP"]
    assert set(leg) == {"qty", "cost"}              # byte-identical shape
    #: nothing is recorded; if the guard is configured later, the anchor
    #: is reconstructed from our filled orders (stricter, never looser)
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}


def test_ledger_records_our_last_fill_price_and_it_survives_restart(
        rig, armed, monkeypatch):
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0.02")
    opened(rig)
    rig.venue.fill("v1", "0.05")
    rig.tick().step()
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}
    assert rig.disk()["inventory"][MARKET]["UP"]["last_px"] == str(FIRST[1])
    rig.restart()
    assert rig.ex.last_fill_px(MARKET) == {"UP": FIRST[1]}
