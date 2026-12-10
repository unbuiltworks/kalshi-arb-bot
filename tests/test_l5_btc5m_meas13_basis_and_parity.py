"""meas13 release: unmatched-only completion basis (opt-in accounting fix),
kept separate from the rigid whole-inventory cap (L5_BTC5M_PAIR_CAP_BASIS),
and off-parity with 8b953f75 when every new flag is unset."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_controller as C
from tests.test_l5_btc5m_one_sided_control import (     # noqa: F401
    _controller_on, inv, live_params)

BASE_SHA = "8b953f75438710150faf7d4f68f91715b503fd6c"
ROOT = Path(__file__).resolve().parents[1]
CAP = dict(straddle_max_completed_pair_cost=D("0.96"))
NEW_ENVS = (C.PAIR_CAP_BASIS_ENV, C.UNMATCHED_BASIS_ENV)


def _clear(mp):
    for e in NEW_ENVS:
        mp.delenv(e, raising=False)


def with_lots(i, side, lots):
    i = json.loads(json.dumps(i))
    i[side]["lots"] = lots
    return i


def _dec(mod, inventory, bid, ask, t, **kw):
    return mod.decide(book={"bid": bid, "ask": ask, "age_s": 0.1},
                      t_in_window_s=t, inventory=inventory, resting=[],
                      params=live_params(**kw), p_up=None,
                      p_source="VENUE_INDEX", p_age_s=1.0)


def _plan(r):
    return r["evaluation"]["pair_completion"]


# meas12 2345z: matched UP 0.10 @0.49 + DOWN 0.10 @0.47, add UP 0.02 @0.74
M2345 = inv("0.12", "0.0638", "0.10", "0.047")
L2345 = [["0.10", "0.049"], ["0.02", "0.0148"]]
# meas12 0015z: matched 0.10 UP @.49/DN @.47, add DOWN 0.03 @0.52
M0015 = inv("0.10", "0.049", "0.13", "0.0626")
L0015 = [["0.10", "0.047"], ["0.03", "0.0156"]]
# cheap add on a dear matched pair: unmatched basis RAISES the cap price
DEAR = inv("0.12", "0.0610", "0.10", "0.050")
LDEAR = [["0.10", "0.055"], ["0.02", "0.006"]]


# ------------------------------------------------- unmatched-only basis

def test_helper_fifo_basis():
    r = C.unmatched_held_basis(with_lots(M2345, C.UP, L2345),
                               C._read_inventory(M2345), C.UP)
    assert r == {"basis": D("0.74"), "why": "FIFO_LOTS"}


def test_helper_unbooked_fees_charged_to_unmatched():
    i = inv("0.12", "0.0648", "0.10", "0.047")         # +0.001 fee
    r = C.unmatched_held_basis(with_lots(i, C.UP, L2345),
                               C._read_inventory(i), C.UP)
    assert r["basis"] == D("0.79")


@pytest.mark.parametrize("lots,why", [
    (None, "LOTS_UNREADABLE"), ([], "LOTS_UNREADABLE"),
    ([["0.10", "0.049"]], "LOTS_QTY_MISMATCH"),
    ([["0.10", "0.049"], ["0.02", "0.02"]], "LOTS_COST_MISMATCH"),
    ([["x", "1"]], "LOTS_UNREADABLE")])
def test_helper_fails_closed(lots, why):
    r = C.unmatched_held_basis(with_lots(M2345, C.UP, lots),
                               C._read_inventory(M2345), C.UP)
    assert r == {"basis": None, "why": why}


def test_flags_are_separate(monkeypatch):
    _clear(monkeypatch)
    assert not C.unmatched_basis_on() and C.pair_cap_basis() == "HELD_AVG"
    monkeypatch.setenv(C.UNMATCHED_BASIS_ENV, "ON")
    assert C.unmatched_basis_on() and C.pair_cap_basis() == "HELD_AVG"
    _clear(monkeypatch)
    monkeypatch.setenv(C.PAIR_CAP_BASIS_ENV, "INVENTORY")
    assert not C.unmatched_basis_on()


@pytest.mark.parametrize("held,lots,side,bid,ask,t,off,unm,rigid,both", [
    (M2345, L2345, C.UP, "0.70", "0.71", 185.0, "0.42", "0.22", "0.22",
     "0.22"),
    (M0015, L0015, C.DOWN, "0.50", "0.51", 120.0, "0.47", "0.44", "0.44",
     "0.44"),
    (DEAR, LDEAR, C.UP, "0.50", "0.51", 120.0, "0.45", "0.66", "0.21",
     "0.21")])
def test_cap_price_per_mode(monkeypatch, held, lots, side, bid, ask, t, off,
                            unm, rigid, both):
    h = with_lots(held, side, lots)
    _clear(monkeypatch)
    assert D(_plan(_dec(C, h, bid, ask, t, **CAP))["cap_price"]) == D(off)
    monkeypatch.setenv(C.UNMATCHED_BASIS_ENV, "ON")
    p = _plan(_dec(C, h, bid, ask, t, **CAP))
    assert D(p["cap_price"]) == D(unm) and p["unmatched_basis_why"] == \
        "FIFO_LOTS"
    _clear(monkeypatch)
    monkeypatch.setenv(C.PAIR_CAP_BASIS_ENV, "INVENTORY")
    assert D(_plan(_dec(C, h, bid, ask, t, **CAP))["cap_price"]) == D(rigid)
    monkeypatch.setenv(C.UNMATCHED_BASIS_ENV, "ON")
    assert D(_plan(_dec(C, h, bid, ask, t, **CAP))["cap_price"]) == D(both)


def test_unmatched_without_lots_fails_to_tighter(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv(C.UNMATCHED_BASIS_ENV, "ON")
    p = _plan(_dec(C, DEAR, "0.50", "0.51", 120.0, **CAP))
    assert D(p["cap_price"]) == D("0.21")              # min(0.45, 0.21)
    assert p["unmatched_basis"] is None


# ------------------------------------------------------- off-parity

def _baseline_module():
    try:
        src = subprocess.run(
            ["git", "-C", str(ROOT), "show",
             BASE_SHA + ":src/l5_btc5m_controller.py"],
            check=True, capture_output=True, text=True).stdout
    except Exception:                                      # noqa: BLE001
        pytest.skip("baseline commit not available")
    spec = importlib.util.spec_from_loader("_l5_ctrl_base_8b953f75",
                                           loader=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__file__ = str(ROOT / "src" / "l5_btc5m_controller.py")
    sys.modules[spec.name] = mod
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)  # noqa: S102
    return mod


FIXTURES = [
    (inv(), "0.49", "0.51", 10.0, {}),
    (inv(), "0.30", "0.32", 60.0, CAP),
    (inv("0.08", "0.0400"), "0.55", "0.56", 40.0, CAP),
    (M2345, "0.70", "0.71", 185.0, CAP),
    (with_lots(M2345, C.UP, L2345), "0.70", "0.71", 185.0, CAP),
    (M0015, "0.50", "0.51", 120.0, CAP),
    (DEAR, "0.50", "0.51", 120.0, CAP),
    (inv("0.17", "0.0709", "0.24", "0.1424"), "0.94", "0.95", 85.0, CAP),
    (inv("0.41", "0.2677", "0.43", "0.1154"), "0.82", "0.83", 130.0, {}),
    (inv("0.10", "0.049", "0.10", "0.047"), "0.60", "0.61", 200.0, CAP),
    (inv("0.12", "0.0638", "0.10", "0.047"), "0.10", "0.11", 280.0, CAP),
]


def _canon(r):
    return json.dumps(r, sort_keys=True, default=str)


@pytest.mark.parametrize("i,bid,ask,t,kw", FIXTURES)
def test_flags_unset_byte_identical_to_8b953f75(monkeypatch, i, bid, ask, t,
                                                kw):
    _clear(monkeypatch)
    base = _baseline_module()
    for p_up in (None,):
        a = _dec(base, i, bid, ask, t, **kw)
        b = _dec(C, i, bid, ask, t, **kw)
        assert _canon(a) == _canon(b)
