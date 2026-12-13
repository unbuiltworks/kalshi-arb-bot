"""L5_BTC5M_STEP_PERIOD_S (default OFF): deadline-aligned reconcile wait.
Offline; a fake session clock. Nothing here is venue evidence."""
from __future__ import annotations

import types

import pytest

from src import l5_btc5m_runner as R


def _sess(clock, t0=None):
    calls = []
    s = types.SimpleNamespace(clock=lambda: clock[0],
                              sleep=lambda x: calls.append(x))
    if t0 is not None:
        s._iter_t0 = t0
    return s, calls


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(R.STEP_PERIOD_ENV, raising=False)


def test_off_is_the_original_fixed_sleep():
    clock = [100.0]
    s, calls = _sess(clock, t0=99.0)       # one second of work done
    assert R.wake_wait(s, stop_at=1000.0) is None
    assert calls == [R.STEP_S]


@pytest.mark.parametrize("raw", ["", "  ", "abc", "nan"])
def test_unreadable_values_are_off(monkeypatch, raw):
    monkeypatch.setenv(R.STEP_PERIOD_ENV, raw)
    assert R.step_period_s() is None


@pytest.mark.parametrize("raw,want", [("2", 2.0), ("0.1", R.STEP_PERIOD_MIN_S),
                                      ("-3", R.STEP_PERIOD_MIN_S),
                                      ("30", R.STEP_S), ("5", R.STEP_S)])
def test_clamped(monkeypatch, raw, want):
    monkeypatch.setenv(R.STEP_PERIOD_ENV, raw)
    assert R.step_period_s() == want


def test_on_subtracts_the_work_already_done(monkeypatch):
    monkeypatch.setenv(R.STEP_PERIOD_ENV, "5")
    clock = [100.3]
    s, calls = _sess(clock, t0=100.0)
    R.wake_wait(s, stop_at=1000.0)
    assert calls == [pytest.approx(4.7)]


def test_on_never_negative_and_never_past_stop(monkeypatch):
    monkeypatch.setenv(R.STEP_PERIOD_ENV, "2")
    clock = [110.0]
    s, calls = _sess(clock, t0=100.0)
    R.wake_wait(s, stop_at=1000.0)
    assert calls == [0.0]
    s, calls = _sess([100.0], t0=100.0)
    R.wake_wait(s, stop_at=100.5)
    assert calls == [pytest.approx(0.5)]


def test_on_without_an_iteration_start_waits_the_period(monkeypatch):
    monkeypatch.setenv(R.STEP_PERIOD_ENV, "2.5")
    s, calls = _sess([100.0])
    R.wake_wait(s, stop_at=1000.0)
    assert calls == [2.5]
