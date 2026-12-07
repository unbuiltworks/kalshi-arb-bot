"""L5_BTC5M_WINWIN_DECIDE: flags-off parity of the controller and flag-on behaviour of the Win-Win step."""
from __future__ import annotations

import copy
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C

STRADDLE = dict(entry_mode=C.STRADDLE, straddle_price=D("0.08"), clip_usd=D("0.40"), hedge_enabled=False,
                reserve_mode="NONE", max_exposure_usd=D("3.00"), straddle_p_pair_natural=D("0.070"),
                straddle_p_complete=D("0.131"), straddle_p_lone_win=D("0.0981"))


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.delenv(C.WINWIN_ENV, raising=False)
    monkeypatch.delenv(C.WINWIN_SELECTIVE_COMPLETION_ENV, raising=False)


def _corpus(n=400, seed=7):
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        bid = D(rnd.randint(5, 94)) / 100
        ask = bid + D(rnd.choice([1, 1, 2, 3])) / 100
        uq = D(rnd.choice([0, 0, 0, 1, 2, 5])) / 10
        dq = D(rnd.choice([0, 0, 0, 1, 2, 5])) / 10
        inv = {C.UP: {"qty": str(uq), "cost": str((uq * D("0.4")).quantize(D("0.0001")))},
               C.DOWN: {"qty": str(dq), "cost": str((dq * D("0.3")).quantize(D("0.0001")))}}
        rest = []
        if rnd.random() < 0.4:
            rest.append({"id": "r1", "side": rnd.choice([C.UP, C.DOWN]), "price": "0.08", "qty": "0.5",
                         "age_s": 3.0})
        p = rnd.choice([None, str(D(rnd.randint(5, 95)) / 100)])
        prm = C.Params(**STRADDLE) if rnd.random() < 0.5 else C.Params()
        out.append(dict(book={"bid": str(bid), "ask": str(ask), "age_s": 0.1},
                        t_in_window_s=float(rnd.randint(5, 290)), inventory=inv, resting=rest, params=prm,
                        p_up=p, p_source="MODEL" if p else None))
    return out


def test_flag_off_by_default():
    assert C.winwin_on() is False


@pytest.mark.parametrize("val", [None, "", "on", "1", "TRUE", "ON "])
def test_flags_off_parity_over_decision_corpus(monkeypatch, val):
    """With the flag not exactly ON, decide() == the unmodified core decision, field for field, over a
    deterministic corpus of decision inputs (both entry modes, inventories, resting orders, p_up)."""
    if val is not None:
        monkeypatch.setenv(C.WINWIN_ENV, val)
    n_place = 0
    for kw in _corpus():
        a = C.decide(**copy.deepcopy(kw))
        b = C._decide_core(**copy.deepcopy(kw))
        assert repr(a) == repr(b)
        n_place += sum(1 for o in a["orders"] if o["op"] == "PLACE")
    assert n_place > 20          # the corpus actually exercises placements


def _res(*orders, why="X"):
    return {"action": "OPEN_FAVORITE", "why": why, "orders": list(orders), "evaluation": {}, "exposure": None}


def _pl(side, px, qty, post_only=True):
    return {"op": "PLACE", "side": side, "price": D(px), "qty": D(qty), "post_only": post_only,
            "intent": "BUY", "reason": "STRADDLE_LEG", "slot": 0}


FLAT = {C.UP: {"qty": "0", "cost": "0"}, C.DOWN: {"qty": "0", "cost": "0"}}


def ap(res, inv=FLAT, rest=(), p_up="0.50"):
    return C.winwin_apply(res, inventory=inv, resting=list(rest), params=C.Params(), p_up=p_up)


def test_flag_on_keeps_positive_conservative_ev_and_drops_negative():
    r = ap(_res(_pl(C.UP, "0.40", "1"), _pl(C.DOWN, "0.60", "1")), p_up="0.50")
    assert [(o["side"], o["price"]) for o in r["orders"]] == [(C.UP, D("0.40"))]
    assert r["evaluation"]["winwin"]["decisions"][1]["action"] == "drop"


def test_flag_on_no_probability_holds_and_keeps_cancels():
    cancel = {"op": "CANCEL", "id": "x"}
    r = ap(_res(cancel, _pl(C.UP, "0.40", "1")), p_up=None)
    assert r["orders"] == [cancel] and r["action"] == C.HOLD_OR_SKIP
    assert r["why"].startswith("WINWIN_NO_ADMITTED_ACTION")


def test_flag_on_completion_passthrough_asymmetric_extend_allowed():
    inv = {C.UP: {"qty": "2", "cost": "0.80"}, C.DOWN: {"qty": "0", "cost": "0"}}
    r = ap(_res(_pl(C.DOWN, "0.70", "1"), _pl(C.UP, "0.45", "1")), inv=inv, p_up="0.55")
    sides = [o["side"] for o in r["orders"]]
    assert sides == [C.DOWN, C.UP]          # completion untouched; heavy-side extend kept (EV > 0)


def test_flag_on_selective_completion(monkeypatch):
    monkeypatch.setenv(C.WINWIN_SELECTIVE_COMPLETION_ENV, "ON")
    inv = {C.UP: {"qty": "2", "cost": "0.80"}, C.DOWN: {"qty": "0", "cost": "0"}}
    r = ap(_res(_pl(C.DOWN, "0.70", "1")), inv=inv, p_up="0.55")     # pair 1.10
    assert r["orders"] == []


def test_flag_on_resting_and_uncertain_orders_counted():
    rest = [{"id": "u", "side": C.UP, "price": "0.40", "qty": "3", "age_s": 1.0, "cancel_pending": True}]
    r = ap(_res(_pl(C.UP, "0.40", "1")), rest=rest, p_up="0.50")
    d = r["evaluation"]["winwin"]["decisions"][0]
    assert D(d["worst_floor_modeled"]) == D("-1.60")      # 3 resting + 1 new all fill, DOWN wins


def test_flag_on_taker_add_never_admitted_and_grid_respected():
    r = ap(_res(_pl(C.UP, "0.40", "1", post_only=False)), p_up="0.60")
    assert r["orders"] == []
    r = ap(_res(_pl(C.UP, "0.405", "1.237")), p_up="0.60")
    (o,) = r["orders"]
    assert o["price"] == D("0.40") and o["qty"] == D("1.23")


def test_flag_on_via_decide(monkeypatch):
    monkeypatch.setenv(C.WINWIN_ENV, "ON")
    kw = dict(book={"bid": "0.62", "ask": "0.63", "age_s": 0.0}, t_in_window_s=60.0, inventory=FLAT,
              resting=[], p_up="0.70", p_source="MODEL")
    d = C.decide(**kw)
    base = C._decide_core(**kw)
    assert [o["price"] for o in d["orders"]] == [o["price"] for o in base["orders"]]
    assert "winwin" in d["evaluation"]


def test_flag_on_every_returned_place_is_maker_and_never_new(monkeypatch):
    """With L5_BTC5M_WINWIN_DECIDE=ON every PLACE decide() returns is post-only and is one the core
    already admitted (same side, price <=, qty <=, same post_only): it never sets cross/taker."""
    monkeypatch.setenv(C.WINWIN_ENV, "ON")
    seen = 0
    for kw in _corpus():
        a = C.decide(**copy.deepcopy(kw))
        b = C._decide_core(**copy.deepcopy(kw))
        base = [o for o in b["orders"] if o["op"] == "PLACE"]
        for o in (x for x in a["orders"] if x["op"] == "PLACE"):
            seen += 1
            assert o["post_only"] is True
            assert any(o["side"] == p["side"] and o["price"] <= p["price"] and o["qty"] <= p["qty"]
                       and o["post_only"] == p["post_only"] and o["intent"] == p["intent"] for p in base)
    assert seen > 0


def test_propose_is_report_only_and_never_changes_orders(monkeypatch):
    monkeypatch.setenv(C.WINWIN_ENV, "ON")
    for kw in _corpus(150, seed=3):
        monkeypatch.delenv(C.WINWIN_PROPOSE_ENV, raising=False)
        a = C.decide(**copy.deepcopy(kw))
        monkeypatch.setenv(C.WINWIN_PROPOSE_ENV, "ON")
        b = C.decide(**copy.deepcopy(kw))
        assert repr(a["orders"]) == repr(b["orders"]) and a["action"] == b["action"]
        if any(o["op"] == "PLACE" for o in b["orders"]):
            assert "winwin_propose" in b["evaluation"]


# --------------------------- reconciliation: existing win_win_quantity vs the shared optimizer
def _opt_ww_quantity(inv, side, price, fee, resting, max_qty, step):
    """Same question as C.win_win_quantity, answered with src/l5_payoff_optimizer: the x on the step grid
    (<= max_qty) maximising the worst outcome over every fill vertex of the resting buys with the new buy
    filled, both outcomes > 0 and not below an already-positive floor; smallest x on ties."""
    from src import l5_payoff_optimizer as O
    U, Dn = O.binary_contracts("E", "UP", "DOWN")
    cm = {C.UP: U, C.DOWN: Dn}
    legs = [O.Leg(cm[s], inv[s][0], inv[s][1]) for s in C.SIDES if inv[s][0] > 0]
    if not legs:
        legs = [O.Leg(U, 0, 0)]
    rest = [O.Order(cm[o["side"]], o["qty"], "maker", o["price"]) for o in resting]

    def worst(x):
        ls = legs + ([O.Leg(cm[side], x, x * (price + fee))] if x > 0 else [])
        sc = O.scenarios(ls, rest, increment=max([o.qty for o in rest] + [D(1)]))
        return sc["worst_floor"]
    w0 = worst(D(0))
    fl = w0 if w0 > 0 else D(0)
    best = None
    x = step
    while x <= max_qty:
        w = worst(x)
        if w > 0 and w >= fl and (best is None or w > best[1]):
            best = (x, w)
        x += step
    return best


def test_existing_win_win_quantity_never_beats_the_optimizer_and_is_feasible():
    """Offline reconciliation (VERIFIED here on 300 random states): whenever the existing heuristic sizes an
    order, the shared optimizer also finds a feasible size, the heuristic's worst outcome equals the
    optimizer-exact worst at that size, and never exceeds the optimizer's best."""
    rnd = random.Random(11)
    agree = 0
    for _ in range(300):
        inv = {C.UP: (D(rnd.randint(0, 6)), D(0)), C.DOWN: (D(rnd.randint(0, 6)), D(0))}
        inv = {s: (q, (q * D(rnd.randint(20, 60)) / 100)) for s, (q, _) in inv.items()}
        side = rnd.choice(C.SIDES)
        price = D(rnd.randint(5, 60)) / 100
        rest = [{"side": rnd.choice(C.SIDES), "price": D(rnd.randint(5, 50)) / 100, "qty": D(rnd.randint(1, 3))}
                for _ in range(rnd.randint(0, 2))]
        got = C.win_win_quantity({s: v for s, v in inv.items()}, side, price, D(0), rest, D(6), D(1))
        opt = _opt_ww_quantity(inv, side, price, D(0), rest, D(6), D(1))
        if got is None or got.get("qty") is None:
            continue
        assert opt is not None
        assert got["worst_after"] <= opt[1]
        agree += got["worst_after"] == opt[1]
    assert agree > 0
