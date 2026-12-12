"""An unreadable window slot under L5_BTC5M_PROFIT_ABC=ROTATE falls back to arm A
(the unchanged baseline) and cannot bypass any authorization or risk gate.

The slot parser is forced to return None (an "unreadable" or odd window) while the
profit lock and profit accumulation flags are ON as loosely as possible. Every
arming refusal, the account cap and the window authorization must still refuse
exactly as without the rotation, and arm C (accumulation) is never reached.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_profit_accum as PA
from src import l5_btc5m_profit_lock as PL
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    M15, MARKET, OTHER_5M, T0, armed, clean_env, place, rig, scripted)


@pytest.fixture
def unreadable(monkeypatch):
    monkeypatch.setenv(PL.ABC_ENV, "ROTATE")
    monkeypatch.setenv(PL.ENV, "ON")
    monkeypatch.setenv(PL.PARAMS_ENV, '{"retain_frac": 0.5}')
    monkeypatch.setenv(PA.ENV, "ON")
    monkeypatch.setenv(PA.PARAMS_ENV, '{"upside_spend": 1}')
    monkeypatch.setattr(X, "_slug_window_index", lambda m: None)


def _no_profit_paths(rep):
    assert rep["profit_abc_arm"]["arm"] == "A"
    assert rep["profit_abc_arm"]["why"] == "SLUG_UNPARSEABLE"
    assert "profit_accum" not in rep and "profit_lock" not in rep


@pytest.mark.parametrize("env,market,want", [
    ({X.LIVE_ENV: "1"}, MARKET, "NOT_ARMED"),
    ({X.MARKET_ENV: None}, MARKET, "MARKET_NOT_CONFIGURED"),
    ({X.MARKET_ENV: OTHER_5M}, MARKET, "MARKET_MISMATCH"),
    ({X.MARKET_ENV: M15}, M15, "NOT_A_BTC5M_MARKET"),
    ({X.NOT_AFTER_ENV: "2026-11-11T12:00:29Z"}, MARKET, "NOT_AFTER_PASSED"),
    ({X.NOT_AFTER_ENV: None}, MARKET, "NOT_AFTER_MISSING"),
    ({X.HALT_ENV: "1"}, MARKET, "L5_LIVE_HALT"),
    ({X.SHADOW_ONLY_ENV: "1"}, MARKET, "L5_SHADOW_ONLY"),
])
def test_unreadable_slot_still_refused_by_every_arming_gate(
        rig, armed, unreadable, monkeypatch, env, market, want):
    for k, v in env.items():
        if v is None:
            monkeypatch.delenv(k)
        else:
            monkeypatch.setenv(k, v)
    scripted(monkeypatch, place("UP", "0.58", "0.05"))
    rep = rig.step(market=market)
    assert rep["arming_refusal"] == want
    assert rig.venue.sent == [] and rep["placed"] == []
    assert rig.ex.orders() == {}


def test_unreadable_slot_not_armed_without_owner_approval(rig, unreadable, monkeypatch):
    """No `armed` fixture: no approval document, no nonce, no arm token."""
    scripted(monkeypatch, place("UP", "0.58", "0.05"))
    rep = rig.step()
    assert rep["arming_refusal"] is not None
    assert rig.venue.sent == [] and rep["placed"] == []


def test_unreadable_slot_still_bound_by_the_account_cap(rig, armed, unreadable, monkeypatch):
    monkeypatch.setenv(X.ACCOUNT_CAP_ENV, "1")
    scripted(monkeypatch, place("UP", "0.58", "5.00"))      # $2.90 > $1 cap
    rep = rig.step()
    _no_profit_paths(rep)
    assert rig.venue.sent == [] and rep["placed"] == []
    assert rep["refused"]


def test_unreadable_slot_behaves_exactly_as_rotation_unset(tmp_path, monkeypatch):
    """Same scripted order, with and without ROTATE + unreadable slot: the same
    order reaches the venue (arm A is the baseline)."""
    from tests.test_l5_btc5m_execution import Rig, authorize_5m, ARMED, W_1200, W_1205
    sent = []
    for rot in (False, True):
        d = tmp_path / ("rot" if rot else "base")
        d.mkdir()
        with monkeypatch.context() as mp:
            authorize_5m(mp, d, now_fn=lambda: T0, starts=(W_1200, W_1205))
            for k, v in ARMED.items():
                mp.setenv(k, v)
            mp.setenv("L5_SHARED_RESERVATION", str(d / "res.json"))
            if rot:
                mp.setenv(PL.ABC_ENV, "ROTATE")
                mp.setenv(PL.ENV, "ON")
                mp.setenv(PA.ENV, "ON")
                mp.setattr(X, "_slug_window_index", lambda m: None)
            scripted(mp, place("UP", "0.58", "0.05"))
            r = Rig(d)
            rep = r.step()
            if rot:
                _no_profit_paths(rep)
            sent.append(r.sent())
    assert sent[0] == sent[1] == [("UP", D("0.58"), D("0.05"))]
