"""PROFIT A/B/C trace on the STEP line (logging only).

(a) the STEP line carries `profit_trace` (arm, floor / high-water, gate verdict, proposed and placed C order,
veto reasons) for arms A, B and C, with no ids; (b) orders sent are identical with and without the trace;
(c) an exception while building the trace does not alter orders and is counted.
"""
from __future__ import annotations

import json

import pytest

from src import l5_btc5m_profit_accum as PA
from src import l5_btc5m_profit_lock as PL
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_ac_steplog import controller_on  # noqa: F401  (autouse fixture)
from tests.test_l5_btc5m_ac_steplog import printed, run_session
from tests import test_l5_btc5m_ac_steplog as SL
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    armed, clean_env, place, rig, scripted)
from tests.test_l5_btc5m_profit_abc import BOOK_KW, WIDE, _lock, _rot


def _sent(r):
    return [{k: v for k, v in s.items() if k != "client_order_id"} for s in r.venue.sent]


def _no_ids(doc):
    txt = json.dumps(doc)
    assert "venue_order_id" not in txt and "client_order_id" not in txt and '"v1"' not in txt


# ------------------------------------------------------------- (a) every arm, through the real STEP line
@pytest.mark.parametrize("hhmm,arm", [("1200", "A"), ("1205", "B"), ("1210", "C")])
def test_trace_on_every_step_line(tmp_path, monkeypatch, capsys, hhmm, arm):
    capsys.readouterr(); SL._SEEN.clear()
    monkeypatch.setenv(PL.ABC_ENV, "ROTATE")
    run_session(tmp_path, monkeypatch, hhmm=hhmm)
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        t = s["profit_trace"]
        assert t["arm"] == arm and t["mode"] == "ROTATE" and t["v"] == RUN.PROFIT_TRACE_SCHEMA
        for k in ("floor", "high_water", "gate", "vetoes", "lock", "accum"):
            assert k in t
        _no_ids(t)
        if arm == "A":
            assert t["lock"] == [] and t["accum"] is None and t["gate"] == "NONE"
    if arm == "C":
        assert any(s["profit_trace"]["accum"] for s in steps)
    if arm in "BC":
        assert any(s["profit_trace"]["lock"] for s in steps)


def test_unset_adds_no_key(tmp_path, monkeypatch, capsys):
    capsys.readouterr(); SL._SEEN.clear()
    run_session(tmp_path, monkeypatch, hhmm="1210")
    for s in printed(capsys, "L5_BTC5M_STEP"):
        assert "profit_trace" not in s


def test_b_veto_fields(rig, armed, monkeypatch):
    _rot(monkeypatch, 145)
    _lock(rig, monkeypatch)
    scripted(monkeypatch, place("UP", "0.55", "0.05"))
    t = RUN.profit_trace_step_fields(rig.step(**BOOK_KW))["profit_trace"]
    assert t["arm"] == "B" and t["gate"] == "VETO" and t["vetoes"] == [PL.R_FLOOR]
    (v,) = t["lock"]
    assert v["side"] == "UP" and v["price"] == "0.55" and v["qty"] == "0.05"
    assert t["high_water"] == v["hw"] and t["floor"] == v["floor_before"] and v["required_floor"]
    _no_ids(t)


def test_c_proposed_and_placed_order(rig, armed, monkeypatch):
    _rot(monkeypatch, 146)
    scripted(monkeypatch, place("UP", "0.30", "0.17"))
    rig.step(**BOOK_KW); rig.venue.fill("v1"); rig.tick(1)
    scripted(monkeypatch, place("DOWN", "0.30", "0.10"))
    rig.step(**BOOK_KW); rig.venue.fill("v2"); rig.tick(1); rig.ex.poll()
    scripted(monkeypatch)
    rep = rig.step(bid="0.70", ask="0.72")
    t = RUN.profit_trace_step_fields(rep)["profit_trace"]
    a = t["accum"]
    assert t["arm"] == "C" and a["placed"] and a["placed_class"] == PA.FLOOR_RAISING
    assert a["proposed"]["side"] == "DOWN" and a["proposed"]["class"] == PA.FLOOR_RAISING
    (po,) = a["placed_order"]
    assert po["side"] == "DOWN" and po["reason"] == PA.REASON
    assert po["price"] == a["proposed"]["price"] and po["qty"] == a["proposed"]["qty"]
    assert t["gate"] == "PASS"
    _no_ids(t)
    json.dumps(t)


# ------------------------------------------------------------- (b) parity, (c) fail-safe
def _run(tmp_path, monkeypatch, capsys, name, hhmm):
    capsys.readouterr(); SL._SEEN.clear()
    monkeypatch.setenv(PL.ABC_ENV, "ROTATE")
    r = run_session(tmp_path / name, monkeypatch, hhmm=hhmm)
    steps = [{k: v for k, v in s.items() if k != "profit_trace"} for s in printed(capsys, "L5_BTC5M_STEP")]
    return _sent(r), [(s.get("action"), [tuple(p[:3]) for p in s.get("placed") or ()], s.get("refused"))
                      for s in steps]


@pytest.mark.parametrize("hhmm", ["1200", "1205", "1210"])
def test_orders_identical_with_and_without_trace(tmp_path, monkeypatch, capsys, hhmm):
    (tmp_path / "on").mkdir(); (tmp_path / "off").mkdir(); (tmp_path / "boom").mkdir()
    on = _run(tmp_path, monkeypatch, capsys, "on", hhmm)
    with monkeypatch.context() as m:
        m.setattr(RUN, "profit_trace_step_fields", lambda rep: {})
        off = _run(tmp_path, monkeypatch, capsys, "off", hhmm)
    assert on == off and on[0] is not None

    def boom(rep):
        raise RuntimeError("x")
    n0 = RUN.PROFIT_TRACE_STATS["errors"]
    with monkeypatch.context() as m:
        m.setattr(RUN, "_profit_trace", boom)
        capsys.readouterr(); SL._SEEN.clear()
        monkeypatch.setenv(PL.ABC_ENV, "ROTATE")
        r = run_session(tmp_path / "boom", monkeypatch, hhmm=hhmm)
        steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps and all(s["profit_trace"] == {"error": "RuntimeError"} for s in steps)
    assert RUN.PROFIT_TRACE_STATS["errors"] - n0 == len(steps)
    assert _sent(r) == on[0]
