"""ECON2: fill-conditioned EV, marginal portfolio sizing and selective
execution evaluation (owner #251, 2026-12-10). All default off. Fixtures
prove mechanics only, never economics."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_accum as DA
from src import l5_btc5m_fill_ev as FE
from tests.test_l5_btc5m_dynamic_accum import ARM, BOOK, ROOMY, UPV, places, tr

NEW_ENVS = (DA.MARGINAL_ENV, DA.MARGINAL_P_ENV, DA.SELECTIVE_ENV)
OK_SETTLE = {"ok": True, "p_up": 0.75, "age_s": 1.0}
WIDE = {"bid": "0.50", "ask": "0.60", "age_s": 0.1}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in (DA.ENV, DA.VALUATION_ENV, DA.GROSS_ENV, DA.CLIP_ENV,
              C.WINWIN_ENV, DA.EDGE_ENV, DA.SHRINK_ENV, DA.ADVERSE_TICKS_ENV,
              DA.SETTLE_ENV, DA.PAYOFF_ENV, DA.ACTION_EVAL_ENV,
              DA.POLICY_ENV) + NEW_ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    yield


def run(inv=None, book=BOOK, settle=None, integ=None, p="0.60", t=60.0):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
           "evaluation": {}}
    a = dict(ARM, settle=settle) if settle is not None else ARM
    kw = {} if integ is None else {"integ": integ}
    return DA.accumulate(res, book=book, t_in_window_s=t,
                         inventory=dict(inv or {}), resting=[], params=ROOMY,
                         p_up=p, p_age_s=1.0, loss_room_usd="5.00",
                         accumulation=a, valuation=UPV, **kw)


# ---------------------------------------------------------------- pure maths

def test_fill_value_applies_class_shift_and_clips():
    assert FE.fill_value(p_side=0.6, cls="COMPETITIVE") == pytest.approx(
        0.6 - FE.DELTA["COMPETITIVE"])
    assert FE.fill_value(p_side=0.0, cls="COMPETITIVE") == 0.0
    assert FE.fill_value(p_side=None, cls="PASSIVE") is None
    assert FE.fill_value(p_side=1.5, cls="PASSIVE") is None
    assert FE.fill_value(p_side="nan", cls="PASSIVE") is None


def test_order_ev_is_pfill_times_conditional_value():
    e = FE.order_ev(p_side=0.6, price=0.5, p_fill=0.5, cls="PASSIVE")
    cond = 0.6 - FE.DELTA["PASSIVE"] - 0.5
    assert e["ev_if_filled_per_ct"] == pytest.approx(cond)
    assert e["ev_usd_per_ct"] == pytest.approx(0.5 * cond)
    assert FE.order_ev(p_side=0.6, price=0.5, p_fill=1.2, cls="PASSIVE") is None


def test_taker_fee_formula():
    assert FE.taker_fee(0.5) == pytest.approx(0.095 * 0.25)
    assert FE.taker_fee(0.5, FE.TAKER_THETA_EXEC_FLOOR) == pytest.approx(0.0275)


def test_selective_alternatives_three_actions_and_choice():
    s = FE.selective_alternatives(p_side=0.9, own_bid=0.60, own_ask=0.62,
                                  time_left_s=200)
    acts = [a["action"] for a in s["alternatives"]]
    assert acts == ["MAKER_PASSIVE", "MAKER_COMPETITIVE", "TAKER"]
    tk = s["alternatives"][2]
    assert tk["executable"] is False
    assert tk["ev_per_ct"] == pytest.approx(0.9 - 0.62 - FE.taker_fee(0.62, 0.11),
                                            abs=1e-5)
    assert s["chosen"] in acts
    none = FE.selective_alternatives(p_side=0.1, own_bid=0.60, own_ask=0.62)
    assert none["chosen"] == "NONE" and none["ev_chosen"] == 0.0
    assert FE.selective_alternatives(p_side=0.5, own_bid=0.6, own_ask=0.6) is None


def _ms(**kw):
    base = dict(held={"UP": 0, "DOWN": 0}, spend=0, side="UP", price="0.50",
                q_base="2", p_side=0.7, p_fill=0.9, cls="PASSIVE", fee=0,
                loss_cap="5", min_qty="0.01")
    base.update(kw)
    return FE.marginal_size(**base)


def test_marginal_size_bang_bang_and_never_above_base():
    r = _ms()
    assert r["why"] is None and r["q"] == D("2")
    assert r["ev_marginal_usd"] > 0
    assert _ms(p_side=0.4)["q"] == 0
    assert _ms(p_side=0.4)["why"] == "DACC_MARGINAL_EV_NOT_POSITIVE"


def test_marginal_size_respects_worst_case_floor():
    r = _ms(loss_cap="0.30")             # 0.5 * q <= 0.30 -> q <= 0.60
    assert r["q"] == D("0.60")
    assert min(r["payoff_if_fill"].values()) >= D("-0.30")
    r = _ms(loss_cap="0.001")
    assert r["q"] == 0 and r["why"] == "DACC_MARGINAL_FLOOR"


def test_marginal_size_counts_existing_inventory_and_commitments():
    # held DOWN 1 @ spend 0.5 + resting commitments 0.3: UP add of 1 @ 0.5
    r = _ms(held={"UP": 0, "DOWN": 1}, spend="0.8", q_base="1")
    pv = r["payoff_if_fill"]
    assert pv["UP"] == D("1") - D("0.8") - D("0.5")
    assert pv["DOWN"] == D("1") - D("0.8") - D("0.5")


def test_marginal_size_bad_input_refuses():
    assert _ms(price="x")["q"] == 0
    assert _ms(p_side=None)["why"] == "DACC_MARGINAL_P_UNAVAILABLE"
    assert _ms(p_fill=None)["why"] == "DACC_MARGINAL_P_UNAVAILABLE"


# ------------------------------------------------------------ flags / wiring

def test_flags_default_off_and_parse():
    assert DA.integ_from_env({}) == DA.IntegConfig()
    assert DA.integ_from_env({DA.MARGINAL_ENV: ""}).off
    c = DA.integ_from_env({DA.MARGINAL_ENV: "ON", DA.SELECTIVE_ENV: "ON",
                           DA.MARGINAL_P_ENV: "MID"})
    assert c.marginal and c.selective and c.marginal_p == "MID"
    for env in ({DA.MARGINAL_ENV: "on"}, {DA.SELECTIVE_ENV: "1"},
                {DA.MARGINAL_P_ENV: "BOTH"}):
        with pytest.raises(ValueError):
            DA.integ_from_env(env)


@pytest.mark.parametrize("env", [DA.MARGINAL_ENV, DA.SELECTIVE_ENV,
                                 DA.MARGINAL_P_ENV])
def test_invalid_new_flag_fails_closed(env, monkeypatch):
    monkeypatch.setenv(env, "garbage")
    r = run()
    assert not places(r) and tr(r)["why"] == "DACC_INTEG_CONFIG_INVALID"


def test_unset_is_byte_identical_to_empty(monkeypatch):
    a = json.dumps(run(settle=OK_SETTLE), sort_keys=True, default=str)
    for k in NEW_ENVS:
        monkeypatch.setenv(k, "")
    assert a == json.dumps(run(settle=OK_SETTLE), sort_keys=True, default=str)


def test_selective_eval_is_logging_only():
    off = run(settle=OK_SETTLE)
    on = run(settle=OK_SETTLE, integ=DA.IntegConfig(selective=True))
    assert places(off) == places(on)
    sel = tr(on)["selective_exec"]
    assert [s["side"] for s in sel["sides"]] == ["UP", "DOWN"]
    assert {a["action"] for a in sel["sides"][0]["settle"]["alternatives"]} \
        == {"MAKER_PASSIVE", "MAKER_COMPETITIVE", "TAKER"}
    assert sel["sides"][0]["mid"] is not None


def test_marginal_only_shrinks_or_refuses():
    base = places(run(settle=OK_SETTLE))
    assert base
    r = run(settle=OK_SETTLE, integ=DA.IntegConfig(marginal=True))
    got = places(r)
    assert got and got[0]["qty"] <= base[0]["qty"]
    assert got[0]["side"] == base[0]["side"]
    assert got[0]["price"] == base[0]["price"]
    m = tr(r)["marginal_sizing"]
    assert m["p_source"] == "SETTLE" and m["class"] == "COMPETITIVE"


def test_marginal_settle_missing_refuses_open():
    r = run(integ=DA.IntegConfig(marginal=True))
    assert not places(r)
    assert tr(r)["why"] == "DACC_MARGINAL_P_UNAVAILABLE"


def test_marginal_mid_refuses_tight_join_allows_wide():
    # tight book: half-spread 0.01 < DELTA[COMPETITIVE] -> EV <= 0 -> refuse
    r = run(settle=OK_SETTLE, integ=DA.IntegConfig(marginal=True,
                                                   marginal_p="MID"))
    assert not places(r)
    assert tr(r)["why"] == "DACC_MARGINAL_EV_NOT_POSITIVE"
    # wide book: own bid 0.50 vs mid 0.55 -> 0.05 - DELTA > 0 -> may place
    wide = run(book=WIDE, settle=OK_SETTLE, p="0.60",
               integ=DA.IntegConfig(marginal=True, marginal_p="MID"))
    base = places(run(book=WIDE, settle=OK_SETTLE, p="0.60"))
    if base:
        assert places(wide) and places(wide)[0]["qty"] <= base[0]["qty"]


def test_marginal_never_refuses_completion():
    inv = {"DOWN": {"qty": "1", "cost": "0.38"}}   # UP is the short side
    base = places(run(inv=inv, settle=OK_SETTLE))
    on = places(run(inv=inv, settle=OK_SETTLE,
                    integ=DA.IntegConfig(marginal=True, marginal_p="MID")))
    assert on == base
