"""Default-OFF residual-aware extend gate on DACC directional adds
(L5_BTC5M_DACC_RESIDUAL_EXTEND_MAX_QTY). Unset = byte-identical; invalid
values fail closed; completions are never blocked."""
from __future__ import annotations

import json

import pytest

from src import l5_btc5m_dynamic_accum as DA
from tests.test_l5_btc5m_dynamic_accum import (  # noqa: F401
    _env, run, places, tr, UPV, NEG)

STATES = [
    dict(), dict(p="0.80"), dict(p="0.30"), dict(val=NEG),
    dict(inv={"DOWN": {"qty": "1", "cost": "0.38"}}, p="0.80"),
    dict(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.90"),
    dict(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.63"),
]


@pytest.fixture(autouse=True)
def _env_clean(monkeypatch):
    for e in (DA.RESID_GATE_ENV, DA.EDGE_ENV, DA.EDGE_SHADOW_ENV,
              DA.SHRINK_ENV, DA.ADVERSE_TICKS_ENV, DA.ADVERSE_WINDOW_ENV):
        monkeypatch.delenv(e, raising=False)
    DA.TRACKER.reset()
    yield


def _dump(r):
    return json.dumps(r, sort_keys=True, default=str)


@pytest.mark.parametrize("st", STATES)
@pytest.mark.parametrize("off", [None, "", "   "])
def test_off_parity(monkeypatch, st, off):
    base = _dump(run(**st))
    if off is not None:
        monkeypatch.setenv(DA.RESID_GATE_ENV, off)
    assert _dump(run(**st)) == base


@pytest.mark.parametrize("bad", ["x", "-1", "0", "NaN", "inf"])
def test_invalid_fails_closed(monkeypatch, bad):
    monkeypatch.setenv(DA.RESID_GATE_ENV, bad)
    r = run(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.63")
    assert not places(r)
    assert tr(r)["why"] == "DACC_RESIDUAL_GATE_CONFIG_INVALID"


def _side(r, s):
    return [c for c in tr(r)["candidates"] if c["side"] == s][0]


def test_blocks_extend_at_threshold(monkeypatch):
    st = dict(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.63")
    assert places(run(**st))                     # baseline adds UP
    monkeypatch.setenv(DA.RESID_GATE_ENV, "1")
    r = run(**st)
    assert not [o for o in places(r) if o["side"] == "UP"]
    assert _side(r, "UP")["why"] == "DACC_RESIDUAL_EXTEND_GATE"
    assert tr(r)["residual_extend_max_qty"] == "1"


def test_below_threshold_unchanged_orders(monkeypatch):
    st = dict(inv={"UP": {"qty": "1", "cost": "0.60"}}, p="0.63")
    base = places(run(**st))
    monkeypatch.setenv(DA.RESID_GATE_ENV, "1.01")
    assert places(run(**st)) == base


def test_open_on_flat_not_blocked(monkeypatch):
    base = places(run(p="0.80"))
    monkeypatch.setenv(DA.RESID_GATE_ENV, "0.01")
    assert places(run(p="0.80")) == base


def test_never_blocks_completion(monkeypatch):
    st = dict(inv={"DOWN": {"qty": "1", "cost": "0.38"}}, p="0.80")
    base = places(run(**st))
    monkeypatch.setenv(DA.RESID_GATE_ENV, "0.01")
    r = run(**st)
    assert [o for o in places(r) if o["side"] == "UP"] == \
        [o for o in base if o["side"] == "UP"]
    assert _side(r, "UP")["why"] != "DACC_RESIDUAL_EXTEND_GATE"


def test_env_parser():
    from decimal import Decimal
    assert DA.resid_gate_from_env({DA.RESID_GATE_ENV: "0.5"}) == Decimal("0.5")
    assert DA.resid_gate_from_env({}) is None
    with pytest.raises(ValueError):
        DA.resid_gate_from_env({DA.RESID_GATE_ENV: "-0.1"})
