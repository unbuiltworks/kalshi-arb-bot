"""L5_BTC5M_WINWIN_PROTECT=ON: once both sides are held and the ledger's worst-case settlement payoff is
>= 0 under BOTH outcomes, no further inventory is added this window. A stranded leg, a losing opening or a
negative outcome keeps every R10b recovery / accumulation path. Default off: R10b unchanged.
Offline harness, mechanism only (never venue or economic evidence)."""
from __future__ import annotations

import os
import tempfile
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import l5_btc5m_admission_check as A

HERE = os.path.dirname(os.path.abspath(__file__))
LANE = A.proposed(A.load_lane(os.path.join(HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json")),
                  "0.5", scaled=True)
M = "cpc-btc-updown-5m-2030-01-02-1900z"


def _stub(up, down, worst):
    o = types.SimpleNamespace(_ledger={"inventory": {M: {"UP": {"qty": str(up)}, "DOWN": {"qty": str(down)}}}})
    o.market_worst_loss = lambda m, now: worst() if callable(worst) else worst
    return o


def _fault(stub):
    return X.Btc5mExecutor._winwin_protect_fault(stub, M, None)


def test_switch_default_off(monkeypatch):
    monkeypatch.delenv(X.WINWIN_PROTECT_ENV, raising=False)
    assert X.winwin_protect_on() is False
    for v in ("on", "YES", "1", ""):
        monkeypatch.setenv(X.WINWIN_PROTECT_ENV, v)
        assert X.winwin_protect_on() is False
    monkeypatch.setenv(X.WINWIN_PROTECT_ENV, "ON")
    assert X.winwin_protect_on() is True


def test_gate_states():
    assert _fault(_stub("0.5", "0.5", D("-0.02"))) == "WINWIN_PROTECTED"      # Win-Win opening
    assert _fault(_stub("0.5", "0.5", D("0"))) == "WINWIN_PROTECTED"          # worst case exactly 0
    assert _fault(_stub("0.5", "0.5", D("0.01"))) is None                     # losing opening: recovery
    assert _fault(_stub("0.5", "0", D("-1"))) is None                         # stranded leg: recovery
    assert _fault(_stub("0", "0", D("0"))) is None                            # flat: opening
    assert _fault(_stub("0.5", "0.5", None)) == "WINWIN_PROTECT_PAYOFF_UNREADABLE"


def test_recovery_reaching_winwin_engages_protection():
    w = {"v": D("0.03")}
    s = _stub("0.5", "0.5", lambda: w["v"])
    assert _fault(s) is None
    w["v"] = D("-0.01")                 # a complement filled: both outcomes now >= 0
    assert _fault(s) == "WINWIN_PROTECTED"


def _run(sw, pos=None, scen="oscillating_fast"):
    return A.run_scenario(dict(LANE, L5_BTC5M_WINWIN_PROTECT=sw), scen, A.SCENARIOS[scen],
                          conservative=D("0.7604"), venue=D("20.7"), workdir=tempfile.mkdtemp(prefix="wp-"),
                          prepare=A.inject_position(*pos) if pos else None)


def test_harness_off_is_r10b_and_limits_unchanged():
    assert A.limits_not_raised(LANE, dict(LANE, L5_BTC5M_WINWIN_PROTECT="ON")) == []
    assert A.simulate_admission(LANE)["ok"]


def test_harness_winwin_position_adds_nothing():
    off, on = _run("", ((0.5, 0.22), (0.5, 0.22))), _run("ON", ((0.5, 0.22), (0.5, 0.22)))
    assert off["sent"] > 0 and on["sent"] == 0
    assert set(on["refusals"]) == {"WINWIN_PROTECTED"}


def test_harness_losing_opening_keeps_recovery_and_accumulation():
    pos = ((0.5, 0.275), (0.5, 0.26))          # pair cost 1.07 / contract: both outcomes negative
    off, on = _run("", pos), _run("ON", pos)
    assert on["sent"] == off["sent"] > 0
    assert on["capabilities"] == off["capabilities"]
    assert on["capabilities"]["c_falling_accumulation"] > 0


@pytest.mark.parametrize("scen", ["stranded_mild", "stranded", "falling"])
def test_harness_stranded_leg_recovery_unchanged(scen):
    off, on = _run("", scen=scen), _run("ON", scen=scen)
    assert on["capabilities"]["b_stranded_recovery"] == off["capabilities"]["b_stranded_recovery"]
    assert on["capabilities"]["b0_maker_reprice_of_stranded_leg"] \
        == off["capabilities"]["b0_maker_reprice_of_stranded_leg"]
    assert on["recovery_outcomes"] == off["recovery_outcomes"]
