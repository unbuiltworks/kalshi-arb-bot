"""L5_BTC5M_EFFECTIVE_CONFIG reports the parsed Win-Win / taker values,
and nothing else from the environment."""
from __future__ import annotations

import inspect
import json

import pytest

from src import l5_btc5m_runner as RUN

KEYS = {"winwin_decide", "taker_slippage_ticks", "taker_completion_max_usd",
        "taker_min_margin", "recovery_taker_enabled", "taker_fee_coef_floor"}
ENVS = ["L5_BTC5M_WINWIN_DECIDE", "L5_BTC5M_TAKER_SLIPPAGE_TICKS",
        "L5_BTC5M_TAKER_COMPLETION_MAX_USD", "L5_BTC5M_TAKER_MIN_MARGIN",
        "L5_BTC5M_RECOVERY_TAKER", "L5_BTC5M_TAKER_FEE_COEF_FLOOR"]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


def test_spread_into_the_effective_config_line_before_arming():
    s = inspect.getsource(RUN)
    i = s.index('emit("L5_BTC5M_EFFECTIVE_CONFIG"')
    j = s.index('emit("L5_BTC5M_ARM"', i)
    assert "**winwin_taker_effective_config()" in s[i:j]


def test_parsed_values(monkeypatch):
    monkeypatch.setenv("L5_BTC5M_WINWIN_DECIDE", "ON")
    monkeypatch.setenv("L5_BTC5M_TAKER_SLIPPAGE_TICKS", "9")
    monkeypatch.setenv("L5_BTC5M_TAKER_COMPLETION_MAX_USD", "0.25")
    monkeypatch.setenv("L5_BTC5M_TAKER_MIN_MARGIN", "0.02")
    monkeypatch.setenv("L5_BTC5M_RECOVERY_TAKER", "YES")
    monkeypatch.setenv("L5_BTC5M_TAKER_FEE_COEF_FLOOR", "0.11")
    d = RUN.winwin_taker_effective_config()
    assert set(d) == KEYS
    assert d == {"winwin_decide": True, "taker_slippage_ticks": 5,
                 "taker_completion_max_usd": "0.25",
                 "taker_min_margin": "0.02",
                 "recovery_taker_enabled": True,
                 "taker_fee_coef_floor": "0.11"}


@pytest.mark.parametrize("raw", [" ON", "on", "ON "])
def test_winwin_is_exact_on_only(monkeypatch, raw):
    monkeypatch.setenv("L5_BTC5M_WINWIN_DECIDE", raw)
    assert RUN.winwin_taker_effective_config()["winwin_decide"] is False


@pytest.mark.parametrize("raw", ["yes", "TRUE", "1"])
def test_recovery_taker_exact_yes_only(monkeypatch, raw):
    monkeypatch.setenv("L5_BTC5M_RECOVERY_TAKER", raw)
    assert RUN.winwin_taker_effective_config()[
        "recovery_taker_enabled"] is False


def test_defaults_and_no_env_value_leaks(monkeypatch):
    secret = "SEKRET-should-never-appear-7f3a"
    for k in ("PMUS_Q1_SESSION_ID", "PMUS_Q1_ARM",
              "L5_BTC5M_TAKER_FEE_COEF_FLOOR",
              "L5_BTC5M_TAKER_COMPLETION_MAX_USD",
              "L5_BTC5M_TAKER_MIN_MARGIN"):
        monkeypatch.setenv(k, secret)
    d = RUN.winwin_taker_effective_config()
    assert secret not in json.dumps(d)
    assert set(d) == KEYS
    assert d["taker_fee_coef_floor"] is None
    assert d["taker_completion_max_usd"] == "0"
    assert d["winwin_decide"] is False
    assert d["taker_slippage_ticks"] == 1
    assert d["recovery_taker_enabled"] is False
