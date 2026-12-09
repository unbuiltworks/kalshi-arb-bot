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


def test_flag_on_never_raises_qty_changes_price_or_adds(monkeypatch):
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
            assert any(s == s2 and p == p2 and qq <= q2 for s2, p2, q2 in fp)
            assert qq == qq.quantize(D("0.01")) and qq >= D("0.01")
        assert [o for o in dyn["orders"] if o["op"] == "CANCEL"] == \
            [o for o in fixed["orders"] if o["op"] == "CANCEL"]
        assert all(o["post_only"] for o in dyn["orders"] if o["op"] == "PLACE")


# ---------------------------------------------------------------- edge/depth/risk
def test_size_scales_with_edge():
    r = res(pl("UP", "0.40", "0.20"))
    big, small, none = run(r, p="0.60"), run(r, p="0.50"), run(r, p="0.40")
    assert q(big) == [("UP", D("0.20"))]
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
    assert q(out) == [("UP", D("0.10"))]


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
    assert q(run(res(pl("UP", "0.40", "0.20")), t=270.0))[0][1] == D("0.10")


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
    assert dyn and dyn[0][:2] == ("UP", D("0.58")) and dyn[0][2] < D("0.17")
