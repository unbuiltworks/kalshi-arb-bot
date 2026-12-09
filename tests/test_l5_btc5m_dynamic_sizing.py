"""Dynamic sizing (default OFF): parity, shrink-only, caps, staleness, slots,
loss room, and an offline end-to-end executor comparison against fixed sizing."""
from __future__ import annotations

import copy
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_sizing as DS
from tests.test_l5_btc5m_controller import _random_case
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, Rig, armed, clean_env)

FLAT = {"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "0", "cost": "0"}}
BOOK = {"bid": "0.40", "ask": "0.42", "age_s": 0.1,
        "bid_shares": "500", "ask_shares": "500"}


@pytest.fixture(autouse=True)
def _ctrl_on(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.delenv(DS.FLAG_ENV, raising=False)
    yield


def res(*orders):
    return {"action": "X", "why": "X", "orders": list(orders), "evaluation": {}}


def pl(side, px, qty, reason="R"):
    return C._place(side, D(px), D(qty), reason)


def run(r, *, p="0.60", age=1.0, t=60.0, inv=FLAT, rest=(), room="0.2566",
        book=BOOK, sp=DS.SizingParams()):
    return DS.apply(copy.deepcopy(r), book=book, t_in_window_s=t,
                    inventory=inv, resting=list(rest), p_up=p, p_age_s=age,
                    loss_room_usd=room, sp=sp)


def q(out):
    return [(o["side"], o["qty"]) for o in out["orders"] if o["op"] == "PLACE"]


# ---------------------------------------------------------------- parity
def test_flag_off_is_exactly_the_fixed_decision():
    rng = random.Random(20261209)
    for _ in range(400):
        case = _random_case(rng)
        assert C.decide(**copy.deepcopy(case)) == \
            C._decide_fixed(**copy.deepcopy(case))


def test_flag_on_bounded_never_changes_price_or_adds(monkeypatch):
    rng = random.Random(7)
    monkeypatch.setenv(DS.FLAG_ENV, "ON")
    for _ in range(400):
        case = _random_case(rng)
        case.update(p_age_s=1.0, loss_room_usd="0.2566")
        fixed = C._decide_fixed(**copy.deepcopy(case))
        dyn = C.decide(**copy.deepcopy(case))
        fp = [(o["side"], o["price"], o["qty"]) for o in fixed["orders"] if o["op"] == "PLACE"]
        dp = [(o["side"], o["price"], o["qty"]) for o in dyn["orders"] if o["op"] == "PLACE"]
        assert len(dp) <= len(fp)
        for s, p, qq in dp:
            assert any(s == s2 and p == p2 and qq <= 2 * q2 for s2, p2, q2 in fp)
            assert qq == qq.quantize(D("0.01")) and qq >= D("0.01")
        assert [o for o in dyn["orders"] if o["op"] == "CANCEL"] == \
            [o for o in fixed["orders"] if o["op"] == "CANCEL"]
        assert all(o["post_only"] for o in dyn["orders"] if o["op"] == "PLACE")


# ---------------------------------------------------------------- edge/depth/risk
def test_size_scales_with_edge():
    r = res(pl("UP", "0.40", "0.20"))
    big, small, none = run(r, p="0.60"), run(r, p="0.50"), run(r, p="0.40")
    assert q(big) == [("UP", D("0.40"))]      # robust edge: 2x the clip
    assert D("0") < q(small)[0][1] < D("0.20")
    assert q(none) == [] and none["why"].startswith("DYNAMIC_SIZING_ZERO")


def test_depth_caps_quantity():
    thin = dict(BOOK, bid_shares="0.5")
    assert q(run(res(pl("UP", "0.40", "0.20")), book=thin)) == [("UP", D("0.05"))]


def test_completion_is_sized_by_its_hedge_value_even_at_low_edge():
    held = {"UP": {"qty": "0.20", "cost": "0.10"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = run(res(pl("DOWN", "0.45", "0.20", "COMPLETE")), p="0.60", inv=held)
    assert q(out) and q(out)[0][1] > 0      # edge alone is negative (0.40-0.45)
    out2 = run(res(pl("DOWN", "0.45", "0.20", "COMPLETE")), p="0.60")
    assert q(out2) == []                    # same order, flat book: no hedge value


def test_asymmetric_inventory_allowed_no_forced_pairing():
    held = {"UP": {"qty": "0.30", "cost": "0.09"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = run(res(pl("UP", "0.30", "0.10", C.ACCUM_REASON)), p="0.60", inv=held,
              room="0.50")
    assert q(out) and q(out)[0][1] > 0        # allowed unpaired, inventory-scaled


# ---------------------------------------------------------------- loss room
def test_low_remaining_loss_room_shrinks_to_fit():
    out = run(res(pl("UP", "0.40", "0.80")), p="0.70", room="0.2566")
    (s, qq), = q(out)
    assert qq * D("0.40") <= D("0.2566") and qq == D("0.64")


def test_zero_room_gives_zero():
    assert q(run(res(pl("UP", "0.40", "0.20")), p="0.70", room="0")) == []


# ---------------------------------------------------------------- staleness
@pytest.mark.parametrize("kw,why", [({"age": 30.0}, "P_STALE"),
                                    ({"age": None}, "P_STALE"),
                                    ({"p": None}, "P_UNREADABLE"),
                                    ({"room": None}, "LOSS_ROOM_UNREADABLE"),
                                    ({"t": 295.0}, "TOO_LATE"),
                                    ({"book": {}}, "BOOK_UNREADABLE")])
def test_stale_or_unreadable_inputs_size_to_zero(kw, why):
    out = run(res(pl("UP", "0.40", "0.20"), {"op": "CANCEL", "id": "x"}), **kw)
    assert q(out) == [] and out["dynamic_sizing"]["why"] == why
    assert {"op": "CANCEL", "id": "x"} in out["orders"]   # cancels untouched


def test_time_remaining_ramps_down():
    assert q(run(res(pl("UP", "0.40", "0.20")), t=270.0))[0][1] == D("0.20")
    assert q(run(res(pl("UP", "0.40", "0.20")), t=285.0))[0][1] == D("0.10")


# ---------------------------------------------------------------- partial fills, rounding
def test_partial_fill_state_and_rounding_to_venue_step():
    held = {"UP": {"qty": "0.07", "cost": "0.028"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = run(res(pl("UP", "0.40", "0.13")), p="0.48", inv=held, room="0.2566")
    (_, qq), = q(out)
    assert qq == qq.quantize(D("0.01")) and qq < D("0.13")


def test_sub_minimum_quantity_is_zero():
    out = run(res(pl("UP", "0.40", "0.01")), p="0.46")
    assert q(out) == []


# ---------------------------------------------------------------- slots
def test_slot_competition_keeps_best_and_never_overcommits():
    rest = [{"id": "a", "side": "UP", "price": "0.30", "qty": "0.05", "age_s": 1}]
    out = run(res(pl("UP", "0.40", "0.20"), pl("DOWN", "0.20", "0.20")),
              p="0.70", rest=rest, room="1")
    assert len(q(out)) == 1                # 2 live max, 1 resting
    full = rest + [dict(rest[0], id="b")]
    assert q(run(res(pl("UP", "0.40", "0.20")), p="0.70", rest=full, room="1")) == []


def test_a_cancel_in_the_same_decision_frees_its_slot():
    rest = [{"id": "a", "side": "UP", "price": "0.30", "qty": "0.05", "age_s": 1},
            {"id": "b", "side": "UP", "price": "0.31", "qty": "0.05", "age_s": 1}]
    out = run(res({"op": "CANCEL", "id": "a"}, pl("UP", "0.40", "0.20")),
              p="0.70", rest=rest, room="1")
    assert len(q(out)) == 1


def test_non_maker_order_is_dropped():
    o = dict(pl("UP", "0.42", "0.20"), post_only=False)
    assert q(run(res(o), p="0.70")) == []


def test_taker_is_evaluation_only():
    out = run(res(pl("UP", "0.40", "0.20")), p="0.70")
    te = out["dynamic_sizing"]["orders"][0]["taker_eval"]
    assert te["label"] == "EVALUATION_ONLY_NOT_SENT"


# ---------------------------------------------------------------- campaign evidence replay
#: aggregate states from the 2026-12-09 campaign (1430z accumulation EXTEND
#: on the underdog, p_up 0.684, DOWN maker 0.23 x 0.21; fixed sizing used
#: 0.21 at model q 0.316). The layer shrinks it: edge after the adverse and
#: uncertainty allowances is ~0.03 < ref 0.05.
def test_campaign_1430z_underdog_extend_is_shrunk():
    held = {"UP": {"qty": "0.06", "cost": "0.0414"}, "DOWN": {"qty": "0.06", "cost": "0.0162"}}
    out = run(res(pl("DOWN", "0.23", "0.21", C.ACCUM_REASON)), p="0.684",
              inv=held, book={"bid": "0.76", "ask": "0.77", "age_s": 0.1},
              room="0.2566")
    assert q(out) and q(out)[0][1] < D("0.21")


# ---------------------------------------------------------------- end to end
def _sent_qty(tmp_path, monkeypatch, on):
    if on:
        monkeypatch.setenv(DS.FLAG_ENV, "ON")
    else:
        monkeypatch.delenv(DS.FLAG_ENV, raising=False)
    r = Rig(tmp_path)
    rep = r.ex.step(market=MARKET, book={"bid": "0.60", "ask": "0.62", "age_s": 0.1},
              t_in_window_s=T_LATE, p_up="0.75", p_source="TEST", p_age_s=1.0,
              loss_room_usd="0.2566")
    print(rep["action"], rep["why"], rep["refused"])
    return r.sent()


T_LATE = 255.0     # 45 s left: inside the dynamic layer's time ramp


@pytest.fixture
def fixed_sent(tmp_path, armed, monkeypatch):
    return _sent_qty(tmp_path, monkeypatch, False)


def test_executor_fixed_sizing_reference(fixed_sent):
    assert fixed_sent == [("UP", D("0.58"), D("0.17"))]


def test_executor_flag_on_quantity_differs_from_fixed(tmp_path, armed,
                                                      monkeypatch):
    dyn = _sent_qty(tmp_path, monkeypatch, True)
    print("DYN", dyn)
    # 45 s left halves the 2x robust-edge growth: 0.17 * 2 * 0.75 -> 0.25
    assert dyn == [("UP", D("0.58"), D("0.25"))]


# ---------------------------------------------------------------- selective taker completion
HELD_UP = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0", "cost": "0"}}
TBOOK = {"bid": "0.50", "ask": "0.52", "age_s": 0.5,
         "bid_shares": "400", "ask_shares": "400"}   # DOWN ask = 1 - 0.50
TK = {"fee_coef": "0.095", "min_margin": "0.01", "max_usd": "1.00",
      "slippage": "0.01", "haircut": "0.25"}


def cross(side="DOWN", px="0.51", qty="0.20"):
    return dict(C._place(side, D(px), D(qty), "STRADDLE_COMPLETION",
                         post_only=False))


def trun(o, *, granted=True, tk=TK, inv=HELD_UP, p="0.40", room="0.2566",
         book=TBOOK, rest=()):
    return DS.apply(res(o), book=book, t_in_window_s=60.0, inventory=inv,
                    resting=list(rest), p_up=p, p_age_s=1.0,
                    loss_room_usd=room, taker_completion=granted, taker=tk)


def test_disabled_taker_path_can_never_cross():
    rng = random.Random(3)
    for _ in range(200):
        o = cross(px=str(D(rng.randint(30, 70)) / 100))
        assert q(trun(o, granted=False)) == []
    # a crossing ENTRY is never admitted even when granted
    o = dict(cross(), reason="OPEN_FAVORITE")
    assert q(trun(o)) == []


def test_disabled_flag_off_controller_never_emits_a_cross(monkeypatch):
    monkeypatch.delenv(DS.FLAG_ENV, raising=False)
    rng = random.Random(11)
    for _ in range(300):
        d = C.decide(**_random_case(rng))
        assert all(o["post_only"] for o in d["orders"] if o["op"] == "PLACE")


def test_enabled_completes_unmatched_at_appropriate_qty():
    out = trun(cross())
    (side, qq), = q(out)
    # held UP 0.20 @0.40; DOWN ask 0.50 + 1 tick + fee -> margin ~0.066
    assert side == "DOWN" and qq == D("0.20")
    assert out["orders"][0]["post_only"] is False


def test_partial_unmatched_is_not_overcompleted():
    inv = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0.13", "cost": "0.06"}}
    assert q(trun(cross(), inv=inv)) == [("DOWN", D("0.07"))]


def test_rejects_unfavorable_margin():
    bad = dict(TBOOK, bid="0.40", ask="0.42")          # DOWN ask 0.60
    out = trun(cross(px="0.61"), book=bad)
    assert q(out) == []
    assert out["dynamic_sizing"]["orders"][0]["why"] == "MARGIN_BELOW_MIN"


def test_rejects_when_holding_dominates():
    # model says UP (held) wins 0.95: completing gives up more than it locks
    out = trun(cross(), p="0.95")
    assert q(out) == [] and \
        out["dynamic_sizing"]["orders"][0]["why"] == "HOLDING_DOMINATES"


def test_no_forced_pairing_when_nothing_unmatched():
    flat = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0.20", "cost": "0.10"}}
    assert q(trun(cross(), inv=flat)) == []


@pytest.mark.parametrize("kw,cap", [
    ({"tk": dict(TK, max_usd="0.05")}, D("0.09")),        # notional cap: 0.09*(0.51+fee) <= 0.05
    ({"book": dict(TBOOK, bid_shares="0.4")}, D("0.10")),  # 25% of depth
    ({"tk": dict(TK, max_usd="0")}, None),                 # zero cap refuses
    ({"book": dict(TBOOK, age_s=9.0)}, None),              # stale book
])
def test_taker_respects_caps(kw, cap):
    got = q(trun(cross(), **kw))
    assert got == ([] if cap is None else [("DOWN", cap)])


def test_taker_respects_live_order_slots():
    rest = [{"id": "a", "side": "UP", "price": "0.30", "qty": "0.05", "age_s": 1},
            {"id": "b", "side": "UP", "price": "0.31", "qty": "0.05", "age_s": 1}]
    assert q(trun(cross(), rest=rest)) == []


def test_invalid_flag_fails_closed(monkeypatch):
    monkeypatch.setenv(DS.FLAG_ENV, "maybe")
    rng = random.Random(5)
    for _ in range(100):
        d = C.decide(**_random_case(rng))
        assert not [o for o in d["orders"] if o["op"] == "PLACE"]


def test_sizing_error_fails_closed_not_fixed(monkeypatch):
    monkeypatch.setenv(DS.FLAG_ENV, "ON")

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(DS, "apply", boom)
    rng = random.Random(9)
    for _ in range(100):
        d = C.decide(**_random_case(rng))
        assert not [o for o in d["orders"] if o["op"] == "PLACE"]


# ---------------------------------------------------------------- bidirectional
def test_larger_on_robust_edge_smaller_on_thin_zero_without():
    r = res(pl("UP", "0.40", "0.20"))
    assert q(run(r, p="0.62", room="1"))[0][1] == D("0.40")     # larger
    thin = q(run(r, p="0.50", room="1"))[0][1]
    assert D("0") < thin < D("0.20")                             # smaller
    assert q(run(r, p="0.45", room="1")) == []                   # zero


def test_thin_raw_edge_never_grows_even_if_positive():
    # raw edge 0.08 but after 0.02 adverse + ~0.049 uncertainty: thin
    r = res(pl("UP", "0.40", "0.20"))
    assert q(run(r, p="0.48", room="1"))[0][1] < D("0.20")


def test_growth_respects_low_room_with_resting_and_partial_fill():
    held = {"UP": {"qty": "0.07", "cost": "0.028"}, "DOWN": {"qty": "0", "cost": "0"}}
    rest = [{"id": "a", "side": "UP", "price": "0.40", "qty": "0.20", "age_s": 1}]
    out = run(res(pl("UP", "0.40", "0.30")), p="0.80", inv=held, rest=rest,
              room="0.2566")
    (_, qq), = q(out)
    # worst case: held 0.028 + resting 0.08 + new <= 0.2566 -> new <= 0.37
    assert qq == D("0.37") and qq < D("0.60")
    inv_all = D("0.028") + D("0.08") + qq * D("0.40")
    assert inv_all <= D("0.2566")


def test_completion_floor_credit_never_grows_a_negative_edge_order():
    held = {"UP": {"qty": "0.40", "cost": "0.16"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = run(res(pl("DOWN", "0.45", "0.20", "COMPLETE")), p="0.60", inv=held, room="1")
    assert q(out)[0][1] <= D("0.20")


def test_slot_cap_still_binds_when_growing():
    rest = [{"id": "a", "side": "UP", "price": "0.30", "qty": "0.05", "age_s": 1},
            {"id": "b", "side": "UP", "price": "0.31", "qty": "0.05", "age_s": 1}]
    assert q(run(res(pl("UP", "0.40", "0.20")), p="0.90", rest=rest, room="5")) == []


def _sent_at(tmp_path, monkeypatch, on, p_up, t=30.0, room="0.2566"):
    if on:
        monkeypatch.setenv(DS.FLAG_ENV, "ON")
    else:
        monkeypatch.delenv(DS.FLAG_ENV, raising=False)
    r = Rig(tmp_path)
    r.ex.step(market=MARKET, book={"bid": "0.60", "ask": "0.62", "age_s": 0.1},
              t_in_window_s=t, p_up=p_up, p_source="TEST", p_age_s=1.0,
              loss_room_usd=room)
    return r.sent()


@pytest.mark.parametrize("p_up,on,want", [
    ("0.75", False, D("0.17")), ("0.75", True, D("0.34")),   # robust: larger
    ("0.68", False, D("0.17")), ("0.68", True, None),        # thin: smaller
])
def test_executor_order_construction_both_directions(tmp_path, armed,
                                                     monkeypatch, p_up, on, want):
    sent = _sent_at(tmp_path, monkeypatch, on, p_up)
    print(p_up, on, sent)
    if want is None:
        assert sent == [("UP", D("0.58"), D("0.11"))]   # thin: smaller
    else:
        assert sent == [("UP", D("0.58"), want)]



# ---------------------------------------------------------------- owner acceptance (16:5xZ)
R0 = res(pl("UP", "0.40", "0.20"))


def test_decrease_when_uncertainty_rises():
    lo = q(run(R0, p="0.55", room="1", sp=DS.SizingParams(uncertainty=D("0.05"))))[0][1]
    hi = q(run(R0, p="0.55", room="1", sp=DS.SizingParams(uncertainty=D("0.20"))))[0][1]
    assert hi < lo


def test_decrease_when_adverse_selection_allowance_rises():
    lo = q(run(R0, p="0.55", room="1", sp=DS.SizingParams(adverse_allowance=D("0.01"))))[0][1]
    hi = q(run(R0, p="0.55", room="1", sp=DS.SizingParams(adverse_allowance=D("0.06"))))[0][1]
    assert hi < lo


def test_decrease_as_same_side_inventory_rises():
    sizes = []
    for held in ("0", "0.10", "0.20", "0.40"):
        inv = {"UP": {"qty": held, "cost": str(D(held) * D("0.40"))},
               "DOWN": {"qty": "0", "cost": "0"}}
        sizes.append(q(run(R0, p="0.70", inv=inv, room="5"))[0][1])
    assert sizes == sorted(sizes, reverse=True) and sizes[0] > sizes[-1]
    # the OTHER side is not penalised by this inventory
    inv = {"UP": {"qty": "0.40", "cost": "0.16"}, "DOWN": {"qty": "0", "cost": "0"}}
    down = q(run(res(pl("DOWN", "0.20", "0.20")), p="0.70", inv=inv, room="5"))
    assert down and down[0][1] >= D("0.20")


def test_replenish_after_partial_and_full_fill():
    # step 1: resting 0.20 UP; step 2: 0.12 of it filled, remainder resting
    rest = [{"id": "a", "side": "UP", "price": "0.40", "qty": "0.08", "age_s": 3}]
    inv = {"UP": {"qty": "0.12", "cost": "0.048"}, "DOWN": {"qty": "0", "cost": "0"}}
    part = q(run(R0, p="0.70", inv=inv, rest=rest, room="5"))
    assert part and D("0") < part[0][1]          # a fresh clip is quoted
    # full fill: nothing resting, inventory 0.20 -> fresh, inventory-scaled
    inv = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0", "cost": "0"}}
    full = q(run(R0, p="0.70", inv=inv, room="5"))
    flat = q(run(R0, p="0.70", room="5"))
    assert full and full[0][1] < flat[0][1]


def test_requote_size_tracks_market_change():
    a = q(run(R0, p="0.70", room="5"))[0][1]
    b = q(run(R0, p="0.52", room="5"))[0][1]
    c = q(run(R0, p="0.44", room="5"))
    assert a > b and c == []


def test_low_room_never_overcommitted_on_replenish():
    rest = [{"id": "a", "side": "UP", "price": "0.40", "qty": "0.30", "age_s": 1}]
    inv = {"UP": {"qty": "0.20", "cost": "0.08"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = q(run(R0, p="0.90", inv=inv, rest=rest, room="0.2566"))
    used = D("0.08") + D("0.12") + (out[0][1] * D("0.40") if out else 0)
    assert used <= D("0.2566")
