"""RACED-FILL RECOVERY (L5_BTC5M_RACED_FILL_RECOVERY, default off).

23:30Z, 17 Dec: our UP opening filled while the step was cancelling it to
reprice. The step booked the fill (`raced`), correctly refused that stale
decision's placements -- and, because the same `not raced` guard covers it,
also skipped the seed controller's opening-recovery fallback. The first
recovery evaluation came at the next step, 11.4 s later, by which time the
missing side had moved out of the cap.

These tests use the executor's own cancel-race rig (the venue fills the
order on the cancel request). `_mh_fallback_step` is replaced by a recorder:
what is under test is WHETHER the raced step reaches it, not its pricing,
which is covered by tests/test_l5_btc5m_ww_open_taker.py.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_execution as T
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    armed, clean_env, rig)

SW = X.RACED_FILL_RECOVERY_ENV


def _seed_path(monkeypatch, rig):
    """The seed-controller recovery path as the 23:30Z package ran it:
    maker hybrid off, seed on, open-taker recovery on."""
    monkeypatch.setenv("L5_BTC5M_WINWIN_SEED", "ON")
    monkeypatch.setenv(X.WW_OPEN_TAKER_ENV, "ON")
    monkeypatch.setenv("L5_BTC5M_MAKER_HYBRID", "")
    calls = []

    def fallback(market, now, t, report, room):
        #: the fill the cancel booked is already in the ledger it reads
        calls.append({"up_qty": rig.ex.inventory(market)["UP"]["qty"],
                      "fills_in_report": len(report["fills"])})
        report.setdefault("maker_hybrid", {})["fallback"] = {
            "outcome": "RECORDED"}
        return {"hold_maker": True}

    monkeypatch.setattr(rig.ex, "_mh_fallback_step", fallback)
    return calls


def _raced_step(rig, monkeypatch, on=False):
    #: the opening is placed by the executor's plain path; the seed path is
    #: then switched on for the step that races (the fallback's own gate)
    T.opened(rig)
    calls = _seed_path(monkeypatch, rig)
    if on:
        monkeypatch.setenv(SW, "ON")
    rig.venue.fill_on_cancel.add("v1")
    return TestCancelFlip().flip(rig), calls


class TestCancelFlip(T.TestCancelAndReplace):
    __test__ = False


def test_switch_parse_exact_on_only():
    assert X.raced_fill_recovery_on({}) is False
    for v in ("on", "YES", "1", " ON", "ON "):
        assert X.raced_fill_recovery_on({SW: v}) is False
    assert X.raced_fill_recovery_on({SW: "ON"}) is True


def test_switch_off_the_raced_step_skips_recovery_as_before(
        rig, armed, monkeypatch):
    rep, calls = _raced_step(rig, monkeypatch)
    #: the fill is booked, the stale placement refused ...
    assert [(f["side"], f["qty"]) for f in rep["fills"]] == [
        ("UP", D("0.17"))]
    assert T.reasons(rep) == ["DECISION_STALE_FILL_DURING_CANCEL"]
    #: ... and recovery is NOT evaluated in this step (the 23:30Z defect)
    assert calls == []
    assert "raced_fill_recovery" not in rep


def test_switch_on_recovery_runs_in_the_raced_step(rig, armed, monkeypatch):
    rep, calls = _raced_step(rig, monkeypatch, on=True)
    #: identical booking and the stale decision's placement still refused
    assert [(f["side"], f["qty"]) for f in rep["fills"]] == [
        ("UP", D("0.17"))]
    assert T.reasons(rep) == ["DECISION_STALE_FILL_DURING_CANCEL"]
    #: recovery evaluated once, in the SAME step, on the booked inventory
    assert calls == [{"up_qty": D("0.17"), "fills_in_report": 1}]
    assert rep["raced_fill_recovery"] is True
    assert rep["maker_hybrid"]["fallback"]["outcome"] == "RECORDED"
    #: nothing beyond the opening went to the venue from the stale decision
    assert rig.sent() == [T.FIRST]


def test_switch_on_without_a_race_is_unchanged(rig, armed, monkeypatch):
    T.opened(rig)
    calls = _seed_path(monkeypatch, rig)
    monkeypatch.setenv(SW, "ON")
    rep = TestCancelFlip().flip(rig)          # prompt cancel, no fill
    assert rep["fills"] == [] and "raced_fill_recovery" not in rep
    #: recovery runs on a normal step exactly as it does with the switch off
    assert len(calls) >= 1


def test_switch_does_not_open_the_other_raced_paths(rig, armed, monkeypatch):
    """Only the seed opening-recovery fallback is released; accumulation,
    last-resort and cycle-taker paths keep their `not raced` guard."""
    import inspect
    src = inspect.getsource(X)
    assert src.count("(not raced or raced_fill_recovery_on())") == 1
    assert src.count("and not raced and decision[\"action\"]") == 4
