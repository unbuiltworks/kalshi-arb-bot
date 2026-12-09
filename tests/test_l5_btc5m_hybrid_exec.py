"""Hybrid execution layer (L5_BTC5M_HYBRID_EXEC, default OFF): rung order
construction, never-taker maker prices, taker completion bounds, partial
fills, maker-fill/taker-cross races, authorization fail-closed, ladder (C)
rungs and transitions, and flag-OFF parity with 156157b8."""
from __future__ import annotations

import copy
import importlib.util
import random
import subprocess
import sys
import types
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_sizing as DS
from src import l5_btc5m_hybrid_exec as HX
from tests.test_l5_btc5m_controller import _random_case

ROOT = Path(__file__).resolve().parents[1]
FLAT = {"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "0", "cost": "0"}}
WIDE = {"bid": "0.40", "ask": "0.44", "age_s": 0.1,
        "bid_shares": "500", "ask_shares": "500"}
TIGHT = {"bid": "0.40", "ask": "0.41", "age_s": 0.1,
         "bid_shares": "500", "ask_shares": "500"}
GRANT = types.SimpleNamespace(taker_completion_only=True)
NOGRANT = types.SimpleNamespace(taker_completion_only=False)
TCFG = {"fee_coef": D("0.095"), "min_margin": D("0.01"), "max_usd": D("1.00"),
        "slippage": D("0.01"), "haircut": D("0.25")}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    for k in (HX.FLAG_ENV, HX.POLICY_ENV, DS.FLAG_ENV):
        monkeypatch.delenv(k, raising=False)
    yield


def res(*orders):
    return {"action": "X", "why": "X", "orders": list(orders), "evaluation": {}}


def pl(side, px, qty="0.10", reason="STRADDLE"):
    return C._place(side, D(px), D(qty), reason)


def run(r, mode, *, book=WIDE, inv=FLAT, rest=(), p="0.50", room="0.2421",
        params=NOGRANT, policy=None):
    env = {HX.FLAG_ENV: mode}
    if policy:
        env[HX.POLICY_ENV] = policy
    return HX.apply(copy.deepcopy(r), book=book, inventory=inv,
                    resting=list(rest), p_up=p, loss_room_usd=room,
                    params=params, env=env, taker_cfg=TCFG)


def places(out):
    return [o for o in out["orders"] if o["op"] == "PLACE"]


# ------------------------------------------------------------ rung prices
def test_rung_prices_buy_and_sell_mirror():
    b, a = D("0.40"), D("0.44")
    assert HX.rung_price("PASSIVE", b, a) == D("0.39")
    assert HX.rung_price("JOIN", b, a) == D("0.40")
    assert HX.rung_price("IMPROVE", b, a) == D("0.41")
    assert HX.rung_price("PASSIVE", b, a, "SELL") == D("0.45")
    assert HX.rung_price("JOIN", b, a, "SELL") == D("0.44")
    assert HX.rung_price("IMPROVE", b, a, "SELL") == D("0.43")
    # one-tick spread: improving would touch the ask -> no IMPROVE rung
    assert HX.rung_price("IMPROVE", D("0.40"), D("0.41")) is None
    assert HX.rung_price("IMPROVE", D("0.40"), D("0.41"), "SELL") is None


def test_buy_at_ask_is_taker_never_maker():
    assert HX.is_taker("BUY", D("0.44"), D("0.40"), D("0.44"))
    assert not HX.is_taker("BUY", D("0.43"), D("0.40"), D("0.44"))
    assert HX.is_taker("SELL", D("0.40"), D("0.40"), D("0.44"))


def test_down_side_book_is_complement():
    assert HX.side_book("DOWN", D("0.40"), D("0.44")) == (D("0.56"), D("0.60"))


@pytest.mark.parametrize("q,want", [("0.50", "IMPROVE"), ("0.43", "PASSIVE")])
def test_choose_rung_by_marginal_economics(q, want):
    ch = HX.choose_rung("UP", bid=D("0.40"), ask=D("0.44"), q=D(q), cap_px=D("0.41"))
    assert ch["rung"] == want


def test_mode_a_order_construction_each_rung():
    # rich edge, wide spread -> improve by one tick, post-only, same qty
    out = run(res(pl("UP", "0.40")), "A", p="0.55")
    (o,) = places(out)
    assert o["price"] == D("0.41") and o["post_only"] is True and o["qty"] == D("0.10")
    # tight spread: improve does not exist -> join at most
    out = run(res(pl("UP", "0.40")), "A", book=TIGHT, p="0.55")
    assert places(out)[0]["price"] == D("0.40")
    # thin edge -> passive
    out = run(res(pl("UP", "0.40")), "A", p="0.42")
    assert places(out)[0]["price"] == D("0.39")


def test_maker_never_crosses_random():
    rng = random.Random(5)
    for _ in range(500):
        bid = D(rng.randint(2, 96)) / 100
        ask = bid + D(rng.randint(1, 4)) / 100
        if ask > D("0.99"):
            continue
        bk = {"bid": str(bid), "ask": str(ask), "age_s": 0.1}
        side = rng.choice(["UP", "DOWN"])
        sb, sa = HX.side_book(side, bid, ask)
        o = pl(side, str(sb))
        for m in ("A", "B", "C"):
            out = run(res(o), m, book=bk, p=str(D(rng.randint(5, 95)) / 100))
            for x in places(out):
                if x["post_only"]:
                    assert x["price"] < sa
                    assert x["price"] <= sb + D("0.01")


def test_completion_price_never_raised():
    out = run(res(pl("DOWN", "0.56", reason="STRADDLE_COMPLETION")), "A", p="0.30")
    assert places(out)[0]["price"] <= D("0.56")


def test_raise_respects_loss_room():
    out = run(res(pl("UP", "0.40", qty="1.00")), "A", p="0.60", room="0.40")
    assert places(out)[0]["price"] <= D("0.40")


def test_cancels_and_qty_untouched():
    r = res({"op": "CANCEL", "id": "x1"}, pl("UP", "0.40"), pl("DOWN", "0.56"))
    out = run(r, "A")
    assert [o for o in out["orders"] if o["op"] == "CANCEL"] == [{"op": "CANCEL", "id": "x1"}]
    assert [o["qty"] for o in places(out)] == [D("0.10"), D("0.10")]


# --------------------------------------------------------- taker (B, C)
HELD_UP = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0", "cost": "0"}}
# held UP 0.20 @0.40; DOWN offer = 1 - 0.55 = 0.45 -> all-in ~0.47, lock ~0.13


def cross_book(**kw):
    return dict({"bid": "0.55", "ask": "0.57", "age_s": 0.1,
                 "bid_shares": "500", "ask_shares": "500"}, **kw)


def test_b_taker_completion_order_construction():
    out = run(res(), "B", book=cross_book(), inv=HELD_UP, p="0.50", params=GRANT)
    tk = [o for o in places(out) if not o["post_only"]]
    assert len(tk) == 1
    o = tk[0]
    assert o["side"] == "DOWN" and o["reason"] == "STRADDLE_COMPLETION"
    assert o["intent"] == "BUY" and o["qty"] == D("0.20")
    assert o["price"] == D("0.46")       # ask + 1 slippage tick


def test_b_fail_closed_without_grant():
    out = run(res(), "B", book=cross_book(), inv=HELD_UP, params=NOGRANT)
    assert not places(out)
    out = run(res(), "B", book=cross_book(), inv=HELD_UP, params=None)
    assert not places(out)


def test_a_never_takes_even_with_grant():
    out = run(res(), "A", book=cross_book(), inv=HELD_UP, params=GRANT)
    assert not places(out)


def test_b_partial_depth_caps_quantity():
    # 0.25 haircut of 0.40 displayed -> 0.10 of the 0.20 unmatched
    out = run(res(), "B", book=cross_book(bid_shares="0.40"), inv=HELD_UP, params=GRANT)
    (o,) = places(out)
    assert o["qty"] == D("0.10")


def test_b_partial_fill_completes_only_remainder():
    inv = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0.15", "cost": "0.0675"}}
    out = run(res(), "B", book=cross_book(), inv=inv, params=GRANT)
    (o,) = places(out)
    assert o["qty"] == D("0.05")


def test_b_race_working_maker_subtracted_no_over_completion():
    rest = [{"id": "m1", "side": "DOWN", "price": "0.44", "qty": "0.15", "age_s": 2}]
    out = run(res(), "B", book=cross_book(), inv=HELD_UP, rest=rest, params=GRANT)
    tk = [o for o in places(out) if not o["post_only"]]
    total = sum((o["qty"] for o in tk), D(0)) + D("0.15")
    assert total <= D("0.20")


def test_b_no_cross_when_margin_negative_lock():
    out = run(res(), "B", book=cross_book(bid="0.30", ask="0.32"), inv=HELD_UP,
              params=GRANT)
    assert not places(out)


def test_b_stale_book_refuses():
    out = run(res(), "B", book=cross_book(age_s=10), inv=HELD_UP, params=GRANT)
    assert not places(out)


def test_ev_policy_respects_hold():
    # deep favourite held: EV of holding beats a thin lock
    out = run(res(), "B", book=cross_book(), inv=HELD_UP, p="0.95",
              params=GRANT, policy="EV")
    assert not places(out)


def test_invalid_flag_fails_closed():
    out = run(res(pl("UP", "0.40")), "X")
    assert not places(out) and out["hybrid_exec"]["why"] == "FLAG_INVALID"


def test_unreadable_state_fails_closed():
    out = run(res(pl("UP", "0.40")), "A", p=None)
    assert not places(out)


# ------------------------------------------------------- ladder (C)
def test_c_rung1_passive_when_edge_thin():
    out = run(res(pl("UP", "0.40")), "C", p="0.42")
    assert places(out)[0]["price"] == D("0.39")


def test_c_rung2_competitive_when_edge_rich():
    out = run(res(pl("UP", "0.40")), "C", p="0.55")
    assert places(out)[0]["price"] == D("0.41")


def test_c_keeps_queue_when_gain_below_reset_cost():
    rest = [{"id": "r1", "side": "UP", "price": "0.40", "qty": "0.10", "age_s": 5}]
    out = run(res(pl("UP", "0.40")), "C", p="0.445", rest=rest)
    t = [x for x in out["hybrid_exec"]["orders"] if x.get("side") == "UP"][0]
    assert t.get("queue_kept") is True
    assert places(out)[0]["price"] == D("0.40")


def test_c_reprices_when_gain_exceeds_reset_cost():
    rest = [{"id": "r1", "side": "UP", "price": "0.39", "qty": "0.10", "age_s": 5}]
    out = run(res(pl("UP", "0.40")), "C", p="0.60", rest=rest)
    assert places(out)[0]["price"] == D("0.41")


def test_c_rung3_taker_replaces_maker_on_side():
    r = res(pl("DOWN", "0.44", reason="STRADDLE_COMPLETION"))
    # UP held is likely to lose (p_up 0.30): holding is poor, a passive
    # maker fills too rarely -> rung 3 crosses
    out = run(r, "C", book=cross_book(ask="0.56"), inv=HELD_UP, params=GRANT, p="0.30")
    ps = places(out)
    assert len(ps) == 1 and ps[0]["post_only"] is False and ps[0]["qty"] == D("0.20")


def test_c_transition_cancel_then_cross_when_maker_working():
    rest = [{"id": "m1", "side": "DOWN", "price": "0.44", "qty": "0.20", "age_s": 2}]
    out = run(res(pl("DOWN", "0.44", reason="STRADDLE_COMPLETION")), "C",
              book=cross_book(ask="0.56"), inv=HELD_UP, rest=rest, params=GRANT, p="0.30")
    assert not places(out)
    assert {"op": "CANCEL", "id": "m1"} in out["orders"]
    # next step, cancel reconciled, but the maker FILLED 0.05 first (race)
    inv = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0.05", "cost": "0.022"}}
    out = run(res(), "C", book=cross_book(), inv=inv, params=GRANT, p="0.30")
    (o,) = places(out)
    assert o["qty"] == D("0.15")


def test_c_maker_rung_dominates_when_hold_is_good():
    r = res(pl("DOWN", "0.44", reason="STRADDLE_COMPLETION"))
    out = run(r, "C", book=cross_book(), inv=HELD_UP, params=GRANT, p="0.50")
    assert all(o["post_only"] for o in places(out))


def test_c_without_grant_stays_maker():
    r = res(pl("DOWN", "0.44", reason="STRADDLE_COMPLETION"))
    out = run(r, "C", book=cross_book(), inv=HELD_UP, params=NOGRANT)
    assert all(o["post_only"] for o in places(out)) and len(places(out)) == 1


def test_c_allows_accumulation_no_forced_cross():
    # balanced inventory: no taker, both sides keep quoting (accumulate)
    inv = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0.20", "cost": "0.10"}}
    out = run(res(pl("UP", "0.40"), pl("DOWN", "0.56")), "C", inv=inv, params=GRANT)
    assert len(places(out)) == 2 and all(o["post_only"] for o in places(out))


# ---------------------------------------------------------- integration
def test_decide_flag_off_identical_to_sized():
    rng = random.Random(20261209)
    for _ in range(300):
        case = _random_case(rng)
        assert C.decide(**copy.deepcopy(case)) == C._decide_sized(**copy.deepcopy(case))


def test_decide_flag_invalid_fails_closed(monkeypatch):
    monkeypatch.setenv(HX.FLAG_ENV, "maybe")
    rng = random.Random(3)
    for _ in range(100):
        d = C.decide(**_random_case(rng))
        assert not [o for o in d["orders"] if o["op"] == "PLACE"]


def test_decide_flag_a_never_emits_crossing(monkeypatch):
    monkeypatch.setenv(HX.FLAG_ENV, "A")
    rng = random.Random(4)
    for _ in range(300):
        d = C.decide(**_random_case(rng))
        assert all(o["post_only"] for o in d["orders"] if o["op"] == "PLACE")


def _old_controller():
    try:
        src = subprocess.run(["git", "show", "156157b8:src/l5_btc5m_controller.py"],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except Exception:                                           # noqa: BLE001
        pytest.skip("git history unavailable")
    spec = importlib.util.spec_from_loader("_ctrl_156157b8", loader=None)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_ctrl_156157b8"] = mod
    exec(compile(src, "ctrl_156157b8", "exec"), mod.__dict__)    # noqa: S102
    return mod


def test_flag_off_byte_identical_to_156157b8():
    old = _old_controller()
    rng = random.Random(156157)
    for _ in range(300):
        case = _random_case(rng)
        case_old = copy.deepcopy(case)
        if "params" in case_old:
            case_old["params"] = old.Params(**case_old["params"].__dict__)
        a = C.decide(**copy.deepcopy(case))
        b = old.decide(**case_old)
        assert repr(a) == repr(b)
