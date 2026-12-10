"""DETERIORATION candidate (L5_BTC5M_DACC_DETERIORATION). Default off.
Synthetic FIXED valuations prove mechanics only, not economics."""
from __future__ import annotations

from collections import deque
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_deterioration as DET
from src import l5_btc5m_dynamic_accum as DA
from tests import fixtures_btc5m_accum_golden_gen as G

REC = {"ok": True, "gate": "ON", "age_s": 2.0}
ARM = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True, "recorder": REC}
ROOMY = C.Params(**dict(G.STRADDLE, clip_usd=D("0.50"),
                        straddle_max_side_usd=D("3.00"),
                        straddle_max_unmatched_usd=D("2.00"),
                        straddle_max_window_loss_usd=D("2.00"),
                        max_exposure_usd=D("5.00")))
TIGHT = C.Params(**dict(G.STRADDLE, max_exposure_usd=D("0.60")))
CYC2 = DA.IntegConfig(passive_ticks=2, cycle=True)
UPV = DA.FixedValuation({"UP": "0.70", "DOWN": "0.30"})
NOEDGE = DA.FixedValuation({"UP": "0.50", "DOWN": "0.30"})
ON = DET.DetConfig()
UP_ACC = {"id": "a1", "side": "UP", "price": "0.57", "qty": "0.5",
          "reason": C.ACCUM_REASON, "age_s": 1}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in (DA.VALUATION_ENV, DA.GROSS_ENV, DA.CLIP_ENV, DA.PASSIVE_TICKS_ENV,
              DA.CYCLE_ENV, DA.PAYOFF_ENV, DA.SETTLE_ENV, DA.ACTION_EVAL_ENV,
              DA.POLICY_ENV, DA.MARGINAL_ENV, DA.SELECTIVE_ENV,
              DA.MARGINAL_P_ENV, DA.EDGE_ENV, DA.EDGE_SHADOW_ENV,
              DA.SHRINK_ENV, DA.ADVERSE_TICKS_ENV, DA.ADVERSE_WINDOW_ENV,
              DET.ENV, DA.DOM_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    yield


def run(*, bid, ask, p, t, det=ON, trk=None, inv=None, rest=(), val=UPV,
        params=ROOMY, integ=CYC2, orders=()):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": list(orders),
           "evaluation": {}}
    kw = {} if det == "ENV" else {"deterioration": det}
    return DA.accumulate(res, book={"bid": bid, "ask": ask, "age_s": 0.1},
                         t_in_window_s=t, inventory=dict(inv or {}),
                         resting=list(rest), params=params, p_up=p,
                         p_age_s=1.0, loss_room_usd="5.00", accumulation=ARM,
                         valuation=val, integ=integ, guard=DA.GuardConfig(),
                         det_tracker=trk, **kw)


def places(r):
    return [o for o in r["orders"] if o["op"] == "PLACE"]


def cancels(r):
    return [o for o in r["orders"] if o["op"] == "CANCEL"]


def tr(r):
    return r["evaluation"]["accumulation"]


def cand(r, side):
    return next(c for c in tr(r)["candidates"] if c["side"] == side)


def falling(trk, p_end, det=ON, **kw):
    """UP mid 0.62 -> 0.59 (3 ticks) over 10 s; returns the second step."""
    run(bid="0.61", ask="0.63", p="0.62", t=10.0, det=det, trk=trk, **kw)
    return run(bid="0.58", ask="0.60", p=p_end, t=20.0, det=det, trk=trk, **kw)


# ---------------------------------------------------------------- config

def test_env_parsing_and_fail_closed(monkeypatch):
    assert DET.from_env({}) is None and DET.from_env({DET.ENV: " "}) is None
    assert DET.from_env({DET.ENV: "ON"}) == DET.DetConfig()
    for bad in ("on", "1", "TRUE", "OFF"):
        with pytest.raises(ValueError):
            DET.from_env({DET.ENV: bad})
    monkeypatch.setenv(DET.ENV, "yes")
    r = run(bid="0.60", ask="0.62", p="0.6", t=30.0, det="ENV",
            rest=[UP_ACC])
    assert tr(r)["why"] == "DACC_DETERIORATION_CONFIG_INVALID"
    assert [o["id"] for o in cancels(r)] == ["a1"] and not places(r)


def test_off_is_byte_identical_to_unset_env():
    a = run(bid="0.58", ask="0.60", p="0.4", t=20.0, det="ENV")
    b = run(bid="0.58", ask="0.60", p="0.4", t=20.0, det=None)
    assert a == b and "deterioration" not in tr(a)
    assert all("deterioration" not in c for c in tr(a)["candidates"])


def test_stable_book_same_orders_as_off():
    trk = DET.Tracker()
    on = run(bid="0.60", ask="0.62", p="0.6", t=30.0, trk=trk)
    off = run(bid="0.60", ask="0.62", p="0.6", t=30.0, det=None)
    assert on["orders"] == off["orders"] and places(on)
    assert cand(on, "UP")["deterioration"] == DET.STABLE


# ---------------------------------------------------------- the decision

def test_deterioration_refuses_add_on_falling_side():
    r = falling(DET.Tracker(), p_end="0.58")
    assert cand(r, "UP")["why"] == "DACC_DETERIORATION"
    assert tr(r)["deterioration"]["UP"]["state"] == DET.DETERIORATION
    assert not [o for o in places(r) if o["side"] == "UP"]


def test_deterioration_cancels_resting_extend_by_exact_id():
    inv = {"UP": {"qty": "0.5", "cost": "0.30"}}
    r = falling(DET.Tracker(), p_end="0.58", inv=inv, rest=[UP_ACC])
    assert [(o["id"], o["reason"]) for o in cancels(r)] == \
        [("a1", "ACCUM_DETERIORATION")]
    assert not places(r)
    assert tr(r)["action"] == "CANCEL"


def test_temporary_weakness_adds_exactly_as_off():
    trk = DET.Tracker()
    r = falling(trk, p_end="0.62")                # mid fell, p held
    off = run(bid="0.58", ask="0.60", p="0.62", t=20.0, det=None)
    assert cand(r, "UP")["deterioration"] == DET.TEMPORARY
    assert r["orders"] == off["orders"]
    assert [o["side"] for o in places(r)] == ["UP"]


def test_completion_on_short_side_is_never_refused():
    # long UP (avg 0.30), UP deteriorates: the DOWN completion still goes
    inv = {"UP": {"qty": "0.5", "cost": "0.15"}}
    r = falling(DET.Tracker(), p_end="0.40", inv=inv)
    assert cand(r, "UP")["why"] == "DACC_DETERIORATION"
    assert [o["side"] for o in places(r)] == ["DOWN"]
    assert tr(r)["role"] == "COMPLETE"


def test_opposite_side_considered_when_it_has_edge():
    val = DA.FixedValuation({"UP": "0.70", "DOWN": "0.60"})
    r = falling(DET.Tracker(), p_end="0.55", val=val)
    assert [o["side"] for o in places(r)] == ["DOWN"]


def test_reversal_and_repeated_adds_resume_after_lookback():
    trk = DET.Tracker()
    r = falling(trk, p_end="0.58")
    assert not places(r)
    # 35 s later the drop is out of the 30 s lookback; mid recovered
    r2 = run(bid="0.60", ask="0.62", p="0.61", t=55.0, trk=trk)
    assert cand(r2, "UP")["deterioration"] == DET.STABLE
    assert [o["side"] for o in places(r2)] == ["UP"]
    # repeated EXTEND after a fill: still allowed while stable
    inv = {"UP": {"qty": "0.5", "cost": "0.32"}}   # pair cost > 0.99
    r3 = run(bid="0.60", ask="0.62", p="0.61", t=60.0, trk=trk, inv=inv)
    assert [o["side"] for o in places(r3)] == ["UP"]
    assert tr(r3)["role"] == "EXTEND"


def test_no_edge_places_nothing_either_way():
    trk = DET.Tracker()
    for det in (ON, None):
        r = falling(trk if det else None, p_end="0.62", det=det, val=NOEDGE)
        assert not places(r)


def test_mid_only_arm_blocks_temporary_weakness():
    mo = DET.DetConfig(use_p=False)
    r = falling(DET.Tracker(), p_end="0.62", det=mo)
    assert cand(r, "UP")["why"] == "DACC_DETERIORATION"


def test_probability_unavailable_is_conservative():
    h = deque([(0.0, 0.62, None), (10.0, 0.59, None)])
    assert DET.classify(h, ON)["state"] == DET.DETERIORATION
    h = deque([(0.0, 0.62, None), (10.0, 0.615, None)])
    assert DET.classify(h, ON)["state"] == DET.STABLE


def test_tracker_resets_on_new_window():
    trk = DET.Tracker()
    falling(trk, p_end="0.58")
    r = run(bid="0.58", ask="0.60", p="0.58", t=5.0, trk=trk)
    assert cand(r, "UP")["deterioration"] == DET.STABLE


def test_settle_filter_p_preferred_when_fresh():
    arm = dict(ARM, settle={"ok": True, "p_up": "0.3", "age_s": 1.0})
    assert DET.p_input(arm, D("0.6"), 5.0) == 0.3
    stale = dict(ARM, settle={"ok": True, "p_up": "0.3", "age_s": 9.0})
    assert DET.p_input(stale, D("0.6"), 5.0) == 0.6


# --------------------------------------------------- cap / cancel races

def test_cancel_pending_not_cancelled_twice():
    inv = {"UP": {"qty": "0.5", "cost": "0.30"}}
    pend = dict(UP_ACC, cancel_pending=True)
    r = falling(DET.Tracker(), p_end="0.58", inv=inv, rest=[pend])
    assert not cancels(r) and not places(r)


def test_already_queued_cancel_not_duplicated():
    inv = {"UP": {"qty": "0.5", "cost": "0.30"}}
    q = [{"op": "CANCEL", "id": "a1", "reason": "CORE"}]
    r = falling(DET.Tracker(), p_end="0.58", inv=inv, rest=[UP_ACC],
                orders=q)
    assert [o["id"] for o in cancels(r)] == ["a1"]


def test_caps_still_bind_under_temporary_weakness():
    trk = DET.Tracker()
    r = falling(trk, p_end="0.62", params=TIGHT)
    off = run(bid="0.58", ask="0.60", p="0.62", t=20.0, det=None,
              params=TIGHT)
    assert r["orders"] == off["orders"]
    for o in places(r):
        assert D(str(o["price"])) * D(str(o["qty"])) <= TIGHT.clip_usd


# ------------------------------------------- MARKET_DOMINANCE (default off)

def dom_run(*, bid, ask, t, trk, inv=None, rest=(), params=ROOMY):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
           "evaluation": {}}
    return DA.accumulate(res, book={"bid": bid, "ask": ask, "age_s": 0.1},
                         t_in_window_s=t, inventory=dict(inv or {}),
                         resting=list(rest), params=params, p_up="0.5",
                         p_age_s=1.0, loss_room_usd="5.00", accumulation=ARM,
                         valuation=None, integ=DA.IntegConfig(),
                         guard=DA.GuardConfig(), deterioration=None,
                         dominance=True, dom_tracker=trk)


def test_dominance_env_parsing_and_fail_closed(monkeypatch):
    assert DA.dom_from_env({}) is False
    assert DA.dom_from_env({DA.DOM_ENV: "ON"}) is True
    with pytest.raises(ValueError):
        DA.dom_from_env({DA.DOM_ENV: "on"})
    monkeypatch.setenv(DA.DOM_ENV, "1")
    r = run(bid="0.60", ask="0.62", p="0.6", t=30.0, det=None,
            rest=[UP_ACC])
    assert tr(r)["why"] == "DACC_DOMINANCE_CONFIG_INVALID"
    assert [o["id"] for o in cancels(r)] == ["a1"] and not places(r)


def test_dominance_off_unset_is_identical():
    a = run(bid="0.60", ask="0.62", p="0.6", t=90.0, det=None)
    assert "market_dominance" not in tr(a)


def test_dominance_early_two_sided_small_at_touch():
    r = dom_run(bid="0.60", ask="0.62", t=30.0, trk=DET.Tracker())
    p = places(r)
    assert len(p) == 1 and p[0]["post_only"] is True
    # at the touch (own-side bid), never crossing
    assert D(str(p[0]["price"])) == (D("0.60") if p[0]["side"] == "UP"
                                     else D("0.38"))
    for c in tr(r)["candidates"]:
        assert c["why"] in ("DACC_CANDIDATE", "DACC_CORE_ORDER_ON_SIDE") \
            or c["side"] != p[0]["side"]


def test_dominance_adds_only_market_favoured_side_after_early():
    trk = DET.Tracker()
    r = dom_run(bid="0.65", ask="0.67", t=120.0, trk=trk)
    assert [o["side"] for o in places(r)] == ["UP"]
    assert cand(r, "DOWN")["why"] == "DACC_VALUATION_UNAVAILABLE"


def test_dominance_reduces_into_deteriorating_side():
    trk = DET.Tracker()
    dom_run(bid="0.69", ask="0.71", t=100.0, trk=trk)
    r = dom_run(bid="0.65", ask="0.67", t=110.0, trk=trk)   # fell 4 ticks
    assert tr(r)["market_dominance"]["falling"]["UP"] is True
    assert not places(r)


def test_dominance_completion_and_asymmetric_after_pairing():
    trk = DET.Tracker()
    # long UP avg 0.30, UP favoured: DOWN completion at pair cost < 0.99
    inv = {"UP": {"qty": "0.5", "cost": "0.15"}}
    r = dom_run(bid="0.65", ask="0.67", t=120.0, trk=trk, inv=inv)
    assert [o["side"] for o in places(r)] == ["DOWN"]
    assert tr(r)["role"] == "COMPLETE"
    # paired: continue asymmetric accumulation on the favoured side
    inv = {"UP": {"qty": "0.5", "cost": "0.15"},
           "DOWN": {"qty": "0.5", "cost": "0.17"}}
    r2 = dom_run(bid="0.65", ask="0.67", t=125.0, trk=trk, inv=inv)
    assert [o["side"] for o in places(r2)] == ["UP"]
    assert tr(r2)["role"] == "EXTEND"


def test_dominance_caps_still_bind():
    trk = DET.Tracker()
    r = dom_run(bid="0.65", ask="0.67", t=240.0, trk=trk, params=TIGHT)
    for o in places(r):
        assert D(str(o["price"])) * D(str(o["qty"])) <= TIGHT.clip_usd
    late = dom_run(bid="0.65", ask="0.67", t=270.0, trk=trk)
    assert not places(late) and tr(late)["why"] == "DACC_TOO_LATE"
