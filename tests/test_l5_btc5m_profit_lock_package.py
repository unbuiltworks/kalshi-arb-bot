"""Arming package: profit-lock variables are absent unless --profit-lock-retain is given."""
import datetime as dt
import importlib.util
import json
from decimal import Decimal as D
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "arming_pkg_pl", ROOT / "scripts" / "l5_btc5m_arming_package.py")
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)

from src import l5_btc5m_profit_lock as PL  # noqa: E402


def _run(capsys, *extra):
    t0 = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
          ).replace(minute=0, second=0, microsecond=0)
    A.main(["--t0", t0.strftime("%Y-%m-%dT%H:%M:%SZ"), "--campaign-id", "t",
            "--campaign-loss-usd", "0.087", "--day-realized-usd", "0",
            "--maker-only", *extra])
    return json.loads(capsys.readouterr().out)


def test_default_emits_nothing(capsys):
    out = _run(capsys)
    blob = json.dumps(out)
    assert "L5_BTC5M_PROFIT_LOCK" not in blob


@pytest.mark.parametrize("r", ["0.5", "0.75", "0.9", "1.0"])
def test_retain_emits_on_and_params_that_the_module_parses(capsys, r):
    out = _run(capsys, "--profit-lock-retain", r)
    also = out["also"]
    assert also["L5_BTC5M_PROFIT_LOCK"] == "ON"
    env = {PL.ENV: also["L5_BTC5M_PROFIT_LOCK"],
           PL.PARAMS_ENV: also["L5_BTC5M_PROFIT_LOCK_PARAMS"]}
    assert PL.on(env) and PL.config(env)["retain_frac"] == PL.D(r)
    assert "L5_BTC5M_PROFIT_LOCK" not in json.dumps(out["variables"])


@pytest.mark.parametrize("bad", ["0.6", "2", "x", ""])
def test_untested_retain_refuses(bad):
    with pytest.raises(SystemExit):
        A.profit_lock_vars(bad)
    assert A.profit_lock_vars(None) == {}


def test_accum_default_absent_and_needs_the_veto(capsys):
    assert "L5_BTC5M_PROFIT_ACCUM" not in json.dumps(_run(capsys))
    assert "L5_BTC5M_PROFIT_ACCUM" not in json.dumps(_run(capsys, "--profit-lock-retain", "1.0"))
    with pytest.raises(SystemExit):
        A.profit_accum_vars(True, None)


@pytest.mark.parametrize("us", ["0", "1"])
def test_accum_emission_parses_in_the_module(capsys, us):
    from src import l5_btc5m_profit_accum as PA
    out = _run(capsys, "--profit-lock-retain", "1.0", "--profit-accum", "--profit-accum-upside-spend", us)
    also = out["also"]
    env = {PA.ENV: also[PA.ENV], PA.PARAMS_ENV: also[PA.PARAMS_ENV]}
    assert PA.on(env) and PA.config(env)["upside_spend"] == int(us)
    assert also["L5_BTC5M_PROFIT_LOCK"] == "ON"


# ------------------------------------------------------- --profit-abc (live A/B/C rotation)
def test_abc_default_absent(capsys):
    assert "L5_BTC5M_PROFIT_ABC" not in json.dumps(_run(capsys))
    assert A.profit_abc_vars(False) == {}


def test_abc_emission_parses_in_the_modules(capsys):
    from src import l5_btc5m_profit_accum as PA
    out = _run(capsys, "--profit-abc")
    also = out["also"]
    assert out["validation"]["ok"], out["validation"]
    env = {k: also[k] for k in (PL.ABC_ENV, PL.ENV, PL.PARAMS_ENV, PA.ENV, PA.PARAMS_ENV)}
    assert env[PL.ABC_ENV] == "ROTATE" and PL.abc_mode(env) == "ROTATE"
    assert PL.config(env)["retain_frac"] == PL.D("1.0")
    assert PA.on(env) and PA.config(env)["upside_spend"] == 0
    assert [PL.abc_arm(i, env)["arm"] for i in range(3)] == ["A", "B", "C"]
    assert "L5_BTC5M_PROFIT" not in json.dumps(out["variables"])


@pytest.mark.parametrize("extra", [("--profit-lock-retain", "1.0"),
                                   ("--profit-lock-retain", "1.0", "--profit-accum"),
                                   ("--profit-accum-upside-spend", "0")])
def test_abc_is_exclusive_with_single_arm_flags(capsys, extra):
    with pytest.raises(SystemExit):
        _run(capsys, "--profit-abc", *extra)


# ------------------------------------------------------- --winwin-phased (phased Win-Win mode)
def test_winwin_phased_default_absent(capsys):
    assert "L5_BTC5M_WINWIN" not in json.dumps(_run(capsys))
    assert A.winwin_phased_vars(False) == {}


def test_winwin_phased_emission_parses_in_the_module(capsys):
    from src import l5_btc5m_winwin_seed as WW
    base = _run(capsys)
    out = _run(capsys, "--winwin-phased")
    assert out["validation"]["ok"], out["validation"]
    env = {k: out["also"][k] for k in (WW.ENV, WW.PARAMS_ENV)}
    assert WW.on(env) and WW.phased(WW.config(env))
    cfg = WW.config(env)
    assert {k: v for k, v in cfg.items() if k != "phased"} == {
        k: v for k, v in WW.DEFAULTS.items() if k != "phased"}
    # every limit variable is unchanged by the flag
    assert set(out["variables"]) == set(base["variables"])
    for k in ("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD", "L5_BTC5M_TAKER_COMPLETION",
              "L5_LIVE_AUTH_MAX_WINDOWS"):
        assert out["variables"][k] == base["variables"][k]
    assert out["variables"]["L5_BTC5M_TAKER_COMPLETION"] == "NO"


@pytest.mark.parametrize("mode", ["1", "2"])
def test_winwin_phased_mode_emission(capsys, mode):
    from src import l5_btc5m_winwin_seed as WW
    base = _run(capsys)
    out = _run(capsys, "--winwin-phased", mode)
    assert out["validation"]["ok"], out["validation"]
    env = {k: out["also"][k] for k in (WW.ENV, WW.PARAMS_ENV)}
    cfg = WW.config(env)
    assert cfg != WW.INVALID and cfg["phased"] == D(mode) and WW.pair_mode(cfg) == (mode == "2")
    assert {k: v for k, v in cfg.items() if k != "phased"} == {
        k: v for k, v in WW.DEFAULTS.items() if k != "phased"}
    assert set(out["variables"]) == set(base["variables"])
    for k in ("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD", "L5_BTC5M_TAKER_COMPLETION", "L5_LIVE_AUTH_MAX_WINDOWS"):
        assert out["variables"][k] == base["variables"][k]
    assert A.winwin_phased_vars(True) == A.winwin_phased_vars(True, mode=1)
    with pytest.raises(SystemExit):
        A.winwin_phased_vars(True, mode=3)
    with pytest.raises(SystemExit):
        _run(capsys, "--winwin-phased", "2", "--selective-taker")


@pytest.mark.parametrize("extra", [("--profit-abc",), ("--profit-lock-retain", "1.0", "--profit-accum"),
                                   ("--selective-taker",), ("--hybrid", "A")])
def test_winwin_phased_is_exclusive(capsys, extra):
    with pytest.raises(SystemExit):
        _run(capsys, "--winwin-phased", *extra)
