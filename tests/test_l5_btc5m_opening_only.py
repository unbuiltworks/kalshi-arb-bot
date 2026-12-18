"""L5_BTC5M_OPENING_ONLY=ON: after the opening pair completes no inventory-adding order is sent;
recovery of an incomplete opening (maker re-place, partial top-up, taker recovery) is untouched.
Default off: R10b behaviour unchanged (offline harness, mechanism only)."""
from __future__ import annotations

import os
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import l5_btc5m_admission_check as A

HERE = os.path.dirname(os.path.abspath(__file__))
LANE = A.load_lane(os.path.join(HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json"))
M = "cpc-btc-updown-5m-2030-01-02-1900z"


def _stub(up, down, resting=()):
    o = types.SimpleNamespace(_ledger={"inventory": {M: {"UP": {"qty": str(up)}, "DOWN": {"qty": str(down)}}}})
    o._resting = lambda m, now: [dict(r) for r in resting]
    return o


def _fault(stub, side, qty):
    return X.Btc5mExecutor._opening_only_fault(stub, M, {"side": side, "qty": D(qty)}, None)


@pytest.fixture
def q05(monkeypatch):
    monkeypatch.setenv("L5_BTC5M_OPEN_QTY", "0.5")
    monkeypatch.delenv("L5_BTC5M_SIZE_AB", raising=False)


def test_switch_default_off(monkeypatch):
    monkeypatch.delenv(X.OPENING_ONLY_ENV, raising=False)
    assert X.opening_only_on() is False
    for v in ("on", "YES", "1", ""):
        monkeypatch.setenv(X.OPENING_ONLY_ENV, v)
        assert X.opening_only_on() is False
    monkeypatch.setenv(X.OPENING_ONLY_ENV, "ON")
    assert X.opening_only_on() is True


def test_completed_opening_refuses_every_add(q05):
    s = _stub("0.5", "0.5")
    for side in ("UP", "DOWN"):
        assert _fault(s, side, "0.01") == "OPENING_ONLY_OPENING_COMPLETE"


def test_incomplete_opening_recovery_passes(q05):
    assert _fault(_stub("0", "0"), "UP", "0.5") is None              # opening leg
    assert _fault(_stub("0.5", "0"), "DOWN", "0.5") is None          # stranded leg recovery
    assert _fault(_stub("0.5", "0.2"), "DOWN", "0.3") is None        # partial-fill top-up
    assert _fault(_stub("0.3", "0.5"), "UP", "0.2") is None


def test_incomplete_opening_refuses_same_side_extend_and_overfill(q05):
    assert _fault(_stub("0.5", "0"), "UP", "0.5") == "OPENING_ONLY_SIDE_AT_OPEN_QTY"
    assert _fault(_stub("0.5", "0.2"), "DOWN", "0.31") == "OPENING_ONLY_SIDE_AT_OPEN_QTY"
    #: a resting (or cancel-pending) order counts: no second recovery order on top of the first
    s = _stub("0.5", "0", [{"side": "DOWN", "qty": D("0.5")}])
    assert _fault(s, "DOWN", "0.5") == "OPENING_ONLY_SIDE_AT_OPEN_QTY"


def test_no_open_qty_fails_closed(monkeypatch):
    monkeypatch.delenv("L5_BTC5M_OPEN_QTY", raising=False)
    assert _fault(_stub("0", "0"), "UP", "0.5") == "OPENING_ONLY_NO_OPEN_QTY"


def test_harness_off_unchanged_on_opening_only():
    base = A.proposed(LANE, "0.5", scaled=True)
    on = dict(base, L5_BTC5M_OPENING_ONLY="ON")
    assert A.limits_not_raised(base, on) == []
    r_off, r_on = A.simulate_admission(base), A.simulate_admission(on)
    assert r_off["capabilities"]["a_open"] == r_on["capabilities"]["a_open"] == "PASS"
    assert r_on["capabilities"]["b_stranded_recovery"] == r_off["capabilities"]["b_stranded_recovery"]
    for name, run in r_on["runs"].items():
        off = r_off["runs"][name]
        c = run["capabilities"]
        assert c["c_falling_accumulation"] == c["d_complement"] == 0
        assert c["e_pivot_rebalance"] == c["f_reaccumulate_after_rebalance"] == 0
        for k in ("a_open", "b_stranded_recovery", "b0_maker_reprice_of_stranded_leg"):
            assert c[k] == off["capabilities"][k], (name, k)
        assert run["recovery_outcomes"] == off["recovery_outcomes"], name
        assert not [k for k in run["refusals"] if "RESERVATION" in k]
