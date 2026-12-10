"""Integrated controller layer on the dynamic accumulation step (owner #251
14:11Z/14:23Z). Every flag is default off with byte-identical off-parity.

Positive fixtures use FIXED synthetic valuations: they prove mechanics only,
never economics.
"""
from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
import types
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_accum as DA
from src import l5_btc5m_settle_filter as SF
from tests.test_l5_btc5m_dynamic_accum import (ARM, BOOK, NEG, ROOMY, UPV,
                                               fill, places, tr)

ROOT = Path(__file__).resolve().parents[1]
BASE_SHA = "fab551ea4265966505b941f26f9cfb3ce07d97d0"
INTEG_ENVS = (DA.SETTLE_ENV, DA.PAYOFF_ENV, DA.ACTION_EVAL_ENV,
              DA.POLICY_ENV)
OK_SETTLE = {"ok": True, "p_up": 0.75, "age_s": 1.0}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in (DA.ENV, DA.VALUATION_ENV, DA.GROSS_ENV, DA.CLIP_ENV,
              C.WINWIN_ENV, DA.EDGE_ENV, DA.SHRINK_ENV,
              DA.ADVERSE_TICKS_ENV) + INTEG_ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    yield


def run(inv=None, rest=(), book=BOOK, val=UPV, p="0.60", age=1.0, t=60.0,
        room="5.00", arm=ARM, orders=(), integ=None, settle=None, mod=DA):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": list(orders),
           "evaluation": {}}
    a = dict(arm, settle=settle) if settle is not None else arm
    kw = {} if integ is None else {"integ": integ}
    return mod.accumulate(res, book=book, t_in_window_s=t,
                          inventory=dict(inv or {}), resting=list(rest),
                          params=ROOMY, p_up=p, p_age_s=age,
                          loss_room_usd=room, accumulation=a, valuation=val,
                          **kw)


def I(**kw):
    return DA.IntegConfig(**kw)


# ------------------------------------------------------------ off-parity

def _base_module():
    src = subprocess.run(
        ["git", "show", "%s:src/l5_btc5m_dynamic_accum.py" % BASE_SHA],
        cwd=ROOT, capture_output=True, text=True)
    if src.returncode != 0:
        pytest.skip("base commit not available")
    mod = types.ModuleType("_dacc_base")
    sys.modules["_dacc_base"] = mod
    exec(compile(src.stdout, "_dacc_base", "exec"), mod.__dict__)
    return mod


SCEN = [dict(), dict(val=NEG), dict(p="0.20"), dict(age=99.0),
        dict(t=280.0), dict(room="0"), dict(book={"bid": "0.30",
                                                  "ask": "0.33",
                                                  "age_s": 0.1}),
        dict(inv={"UP": {"qty": "1", "cost": "0.60"}}),
        dict(inv={"DOWN": {"qty": "2", "cost": "0.70"}}),
        dict(settle=OK_SETTLE),
        dict(rest=[{"id": "a1", "side": "UP", "price": "0.60",
                    "qty": "0.5", "age_s": 1, "reason": C.ACCUM_REASON}])]


@pytest.mark.parametrize("i", range(len(SCEN)))
def test_off_parity_against_base_commit(i):
    base = _base_module()
    kw = SCEN[i]
    kw_b = {k: v for k, v in kw.items() if k != "settle"}
    a = json.dumps(run(**kw), sort_keys=True, default=str)
    b = json.dumps(run(mod=base, **kw_b), sort_keys=True, default=str)
    assert a == b


@pytest.mark.parametrize("env", INTEG_ENVS)
def test_each_flag_off_when_unset_or_empty(env, monkeypatch):
    assert DA.integ_from_env() == DA.IntegConfig()
    monkeypatch.setenv(env, "")
    assert DA.integ_from_env().off
    a = json.dumps(run(), sort_keys=True, default=str)
    monkeypatch.delenv(env)
    assert a == json.dumps(run(), sort_keys=True, default=str)


@pytest.mark.parametrize("env", INTEG_ENVS)
def test_invalid_flag_fails_closed(env, monkeypatch):
    monkeypatch.setenv(env, "on")
    r = run()
    assert not places(r) and tr(r)["why"] == "DACC_INTEG_CONFIG_INVALID"


def test_reference_estimate_unchanged_when_flag_unset(monkeypatch):
    from src import l5_btc_reference as R
    ref = R.Reference(fetch=lambda u: {}, clock=lambda: 0.0)
    out = ref.estimate("x", 0.0, now=0.0)
    assert "settle_filter" not in out


# ------------------------------------------------- settlement filter maths

def test_rounding_and_tie_rule():
    assert SF.settles_up(100.00, 100.00)                    # tie -> UP
    assert SF.settles_up(99.995, 100.00)                    # rounds to K
    assert not SF.settles_up(99.9949, 100.00)
    # P at exactly the rounding boundary is one half
    assert SF.p_up_from(99.995, 1e-6, 100.0) == pytest.approx(0.5)
    assert SF.p_up_from(100.0, 1e-6, 100.0) > 0.99
    assert SF.p_up_from(99.99, 1e-6, 100.0) < 0.01
    assert SF.p_up_from(100.0, 0.0, 100.0) is None
    assert SF.p_up_from(float("nan"), 1.0, 100.0) is None


def test_rwvar_closed_form():
    assert SF.rwvar(1, 1) == 1
    assert SF.rwvar(1, 2) == 1 + 1 + 1 + 2
    assert SF.rwvar(3, 2) == 0


def _series(n=400, t0=1000, a0=50000.0, drift=0.05):
    return [(t0 + i, round(a0 + drift * i, 2)) for i in range(n)]


def test_filter_matches_static_and_fails_closed_on_missing_or_stale():
    ser = _series()
    last = ser[-1][0]
    f = SF.SettleFilter()
    e = SF.estimate(f, series=ser, strike=50010.0, window_end=last + 61,
                    now=last + 1.5, sigma_used=1.0)
    assert e["ok"] and 0 < e["p_up"] < 1 and e["seconds_left"] == 60
    # stale
    f2 = SF.SettleFilter()
    assert SF.estimate(f2, series=ser, strike=50010.0, window_end=last + 61,
                       now=last + 30, sigma_used=1.0)["ok"] is False
    # warm-up not reached
    assert SF.estimate(SF.SettleFilter(), series=ser[-100:],
                       strike=50010.0, window_end=last + 61,
                       now=last + 1.5, sigma_used=1.0)["reason"] == \
        "FILTER_WARMUP"
    # a gap resets the filter
    gap = ser[:-1] + [(last + 5, ser[-1][1])]
    g = SF.estimate(SF.SettleFilter(), series=gap, strike=50010.0,
                    window_end=last + 66, now=last + 6.5, sigma_used=1.0)
    assert g["ok"] is False
    for bad in (dict(sigma_used=None), dict(strike=None), dict(series=[])):
        kw = dict(series=ser, strike=50010.0, window_end=last + 61,
                  now=last + 1.5, sigma_used=1.0)
        kw.update(bad)
        assert SF.estimate(SF.SettleFilter(), **kw)["p_up"] is None
    # incremental == one-shot
    f3 = SF.SettleFilter()
    f3.feed(ser[:250], 1.0)
    e3 = SF.estimate(f3, series=ser, strike=50010.0, window_end=last + 61,
                     now=last + 1.5, sigma_used=1.0)
    assert e3["p_up"] == pytest.approx(e["p_up"], abs=1e-9)


def test_late_window_uses_known_part_of_average():
    ser = _series(drift=0.0)
    last = ser[-1][0]
    k = ser[-1][1]
    early = SF.estimate(SF.SettleFilter(), series=ser, strike=k - 1.0,
                        window_end=last + 200, now=last + 1.5,
                        sigma_used=1.0)
    late = SF.estimate(SF.SettleFilter(), series=ser, strike=k - 1.0,
                       window_end=last + 6, now=last + 1.5, sigma_used=1.0)
    assert late["sd"] < early["sd"] and late["p_up"] > early["p_up"]


# ------------------------------------------- settle valuation in the step

def test_settle_on_missing_or_stale_refuses_open_extend():
    for st in (None, {"ok": False, "reason": "X"},
               {"ok": True, "p_up": 0.9, "age_s": 99},
               {"ok": True, "p_up": "nan?", "age_s": 1}):
        r = run(integ=I(settle=True), settle=st)
        assert not places(r)
        assert any(c["why"] == "DACC_SETTLE_UNAVAILABLE"
                   for c in tr(r)["candidates"])


def test_settle_missing_never_blocks_completion():
    inv = {"UP": {"qty": "2", "cost": "0.80"}}
    val = DA.FixedValuation({"UP": "0.10", "DOWN": "0.60"})
    r = run(inv=inv, val=val, integ=I(settle=True), settle=None)
    (o,) = places(r)
    assert o["side"] == C.DOWN and tr(r)["role"] in ("COMPLETE", "SWITCH")


def test_settle_value_feeds_valuation():
    val = DA.ModelValuation()
    lo = run(val=val, p="0.95", integ=I(settle=True),
             settle={"ok": True, "p_up": 0.40, "age_s": 1})
    assert not [o for o in places(lo) if o["side"] == C.UP]
    hi = run(val=val, p="0.40", integ=I(settle=True),
             settle={"ok": True, "p_up": 0.95, "age_s": 1})
    assert places(hi) and places(hi)[0]["side"] == C.UP


def test_resting_open_cancelled_when_settle_goes_missing():
    rest = [{"id": "a1", "side": "UP", "price": "0.60", "qty": "0.5",
             "age_s": 1, "reason": C.ACCUM_REASON}]
    r = run(rest=rest, integ=I(settle=True), settle=None)
    assert {"op": "CANCEL", "id": "a1", "reason": "ACCUM_REQUOTE"} in \
        r["orders"]


# --------------------------------------------------------- payoff sizing

@pytest.mark.parametrize("p", ["0.62", "0.65", "0.70", "0.90"])
@pytest.mark.parametrize("room", ["0.30", "1.00", "5.00"])
def test_payoff_sizing_never_exceeds_baseline(p, room):
    val = DA.FixedValuation({"UP": p, "DOWN": "0.10"})
    base = places(run(val=val, room=room))
    new = places(run(val=val, room=room, integ=I(payoff=True)))
    if not base:
        assert not new
    for o in new:
        assert o["qty"] <= base[0]["qty"]


def test_payoff_sizing_logs_vector_and_refuses_when_room_tiny():
    r = run(integ=I(payoff=True))
    ps = tr(r)["payoff_sizing"]
    assert D(ps["ev_marginal_usd"]) > 0 and D(ps["q_payoff"]) <= \
        D(ps["q_base"])
    r2 = run(integ=I(payoff=True), room="0.001")
    assert not places(r2)


# -------------------------------------------------------- action eval

def test_action_eval_logs_taker_counterfactual_never_executes():
    r = run(integ=I(action_eval=True))
    (o,) = places(r)
    assert o["post_only"] is True
    ae = tr(r)["action_eval"]
    up = [s for s in ae["sides"] if s["side"] == C.UP][0]
    names = {a["action"] for a in up["alternatives"]}
    assert {"HOLD", "MAKER_JOIN", "MAKER_IMPROVE",
            "TAKER_COUNTERFACTUAL"} <= names
    tk = [a for a in up["alternatives"]
          if a["action"] == "TAKER_COUNTERFACTUAL"][0]
    assert tk["executable"] is False and "fee_per_ct_exec_floor_0_11" in tk
    assert up["chosen"] in ("MAKER_JOIN", "MAKER_IMPROVE")
    assert all(x.get("post_only") is True for x in places(r))


def test_action_eval_join_preferred_with_flat_valuation():
    r = run(integ=I(action_eval=True))
    assert places(r)[0]["price"] == D("0.60")


def test_taker_never_executed_under_any_preset():
    for pol in DA.POLICIES:
        for t in (10.0, 160.0, 250.0):
            r = run(t=t, integ=DA.integ_from_env({DA.POLICY_ENV: pol}),
                    settle=OK_SETTLE,
                    val=DA.FixedValuation({"UP": "0.95", "DOWN": "0.05"}))
            for o in places(r):
                assert o["post_only"] is True
                assert o["price"] < D(BOOK["ask"])


# ------------------------------------------------------- policy presets

def P(pol):
    return DA.integ_from_env({DA.POLICY_ENV: pol})


def test_preset_implies_components():
    assert P("SETTLE_HYBRID") == DA.IntegConfig(True, True, True,
                                                "SETTLE_HYBRID")
    assert P("CLIPPED_REPEAT").payoff is True
    with pytest.raises(ValueError):
        DA.integ_from_env({DA.POLICY_ENV: "NOPE"})


def test_repeated_adds_while_ev_positive_stop_and_resume():
    inv, sides = {}, []
    for _ in range(3):
        (o,) = places(run(inv=inv, integ=P("CLIPPED_REPEAT")))
        sides.append(o["side"])
        inv = fill(inv, o)
    assert sides == [C.UP] * 3
    assert tr(run(inv=inv, integ=P("CLIPPED_REPEAT")))["role"] == "EXTEND"
    # EV deteriorates -> stop
    bad = DA.FixedValuation({"UP": "0.60", "DOWN": "0.30"})
    assert not places(run(inv=inv, val=bad, integ=P("CLIPPED_REPEAT")))
    # EV improves -> resume
    assert places(run(inv=inv, integ=P("CLIPPED_REPEAT")))[0]["side"] == C.UP


def test_clipped_repeat_is_smaller_than_baseline():
    b = places(run())[0]["qty"]
    c = places(run(integ=P("CLIPPED_REPEAT")))[0]["qty"]
    assert c < b


def test_no_favourite_chasing():
    book = {"bid": "0.85", "ask": "0.87", "age_s": 0.1}
    val = DA.FixedValuation({"UP": "0.95", "DOWN": "0.05"})
    for pol in ("CLIPPED_REPEAT", "ECONOMIC_PAIRING", "SETTLE_HYBRID",
                "EARLY_PROBE_LATE_RESIDUAL"):
        r = run(book=book, val=val, p="0.95", integ=P(pol),
                settle={"ok": True, "p_up": 0.95, "age_s": 1})
        assert not places(r), pol
    # LATE_HIGH_PROB: early -> refused; late with positive EV -> allowed
    early = run(book=book, val=val, p="0.95", t=60.0,
                integ=P("LATE_HIGH_PROB"))
    assert not places(early)
    late = run(book=book, val=val, p="0.95", t=200.0,
               integ=P("LATE_HIGH_PROB"))
    assert places(late) and places(late)[0]["side"] == C.UP
    # late but EV not positive after fees -> refused
    late_neg = run(book=book, val=DA.FixedValuation({"UP": "0.85",
                                                     "DOWN": "0.05"}),
                   p="0.85", t=200.0, integ=P("LATE_HIGH_PROB"))
    assert not places(late_neg)


def test_late_high_prob_tail_check_bounds_size():
    book = {"bid": "0.85", "ask": "0.87", "age_s": 0.1}
    val = DA.FixedValuation({"UP": "0.99", "DOWN": "0.01"})
    r = run(book=book, val=val, p="0.99", t=200.0, room="0.20",
            integ=P("LATE_HIGH_PROB"))
    for o in places(r):
        assert o["price"] * o["qty"] <= D("0.10") + D("0.01")


def test_direction_from_proxy_not_inventory():
    # cheap insurance on the side the proxy says loses is refused
    val = DA.FixedValuation({"UP": "0.10", "DOWN": "0.45"})
    r = run(val=val, p="0.60", integ=P("SETTLE_HYBRID"),
            settle={"ok": True, "p_up": 0.60, "age_s": 1})
    assert not places(r)
    assert any(c["why"] == "DACC_POLICY_AGAINST_PROXY"
               for c in tr(r)["candidates"])


def test_no_unconditional_both_side_entry():
    core = {"op": "PLACE", "side": C.DOWN, "price": D("0.38"),
            "qty": D("1"), "reason": "CORE", "post_only": True}
    r = run(orders=[core], integ=P("SETTLE_HYBRID"), settle=OK_SETTLE)
    assert not [o for o in places(r) if o["side"] == C.UP]
    assert any(c["why"] == "DACC_POLICY_BOTH_SIDE"
               for c in tr(r)["candidates"])


def test_early_probe_late_residual():
    early = places(run(t=60.0, integ=P("EARLY_PROBE_LATE_RESIDUAL")))
    assert early and early[0]["qty"] < places(run(t=60.0))[0]["qty"]
    late_flat = run(t=150.0, integ=P("EARLY_PROBE_LATE_RESIDUAL"))
    assert not places(late_flat)
    inv = {"UP": {"qty": "0.5", "cost": "0.30"}}
    late_ext = places(run(inv=inv, t=150.0,
                          integ=P("EARLY_PROBE_LATE_RESIDUAL")))
    assert late_ext and late_ext[0]["side"] == C.UP


def test_economic_pairing_prefers_completion():
    inv = {"UP": {"qty": "1", "cost": "0.40"}}
    val = DA.FixedValuation({"UP": "0.75", "DOWN": "0.42"})
    r = run(inv=inv, val=val, integ=P("ECONOMIC_PAIRING"))
    (o,) = places(r)
    assert o["side"] == C.DOWN


def test_no_adds_on_stale_or_missing_data_any_preset():
    for pol in DA.POLICIES:
        assert not places(run(age=99.0, integ=P(pol), settle=OK_SETTLE))
        assert not places(run(book={"bid": None, "ask": "0.6",
                                    "age_s": 0.1}, integ=P(pol),
                              settle=OK_SETTLE))
    assert not places(run(integ=P("SETTLE_HYBRID"), settle=None))


@pytest.mark.parametrize("pol", DA.POLICIES)
def test_completion_never_blocked_by_preset(pol):
    inv = {"UP": {"qty": "2", "cost": "0.80"}}
    val = DA.FixedValuation({"UP": "0.10", "DOWN": "0.60"})
    for t in (30.0, 200.0):
        r = run(inv=inv, val=val, t=t, integ=P(pol), settle=None)
        (o,) = places(r)
        assert o["side"] == C.DOWN


# ------------------------------------------------- offline evaluator

def test_decide_logged_state_runs_every_preset_and_fails_closed():
    state = dict(book=BOOK, t_in_window_s=60.0, inventory={}, resting=[],
                 params=ROOMY, p_up="0.60", p_age_s=1.0,
                 loss_room_usd="5.00",
                 accumulation=dict(ARM, settle=OK_SETTLE), valuation=UPV)
    for pol in DA.POLICIES:
        r = DA.decide_logged_state(state, env={DA.POLICY_ENV: pol})
        assert tr(r)["integrated"]["policy"] == pol
    off = DA.decide_logged_state(state, env={})
    assert "integrated" not in tr(off)
    bad = DA.decide_logged_state(state, env={DA.PAYOFF_ENV: "yes"})
    assert not places(bad)
    assert tr(bad)["why"] == "DACC_INTEG_CONFIG_INVALID"
