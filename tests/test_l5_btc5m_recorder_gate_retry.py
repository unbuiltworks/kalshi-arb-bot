"""Recorder gate is retried inside the window (transient 503) and stays
fail-closed; a refusal never reaches the claim and never touches budgets."""
from __future__ import annotations

import urllib.error

import pytest

from src import l5_btc5m_runner as R
from src import l5_btc5m_recorder_gate as RG
from src import l5_campaign_approval as CA
from src import l5_live_authorization as AUTH
from src import pmus_auth as Q1

M = "cpc-btc-updown-5m-2026-12-09-1515z"
WS = R.window_start(M).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class T:
    armed = False

    def arm(self):
        self.armed = True


class FakeSession:
    def __init__(self, clock):
        self.clock, self.sleep = clock, clock.sleep
        self.market = M
        self.t = T()
        self.ex = object()
        self.last_preflight = {"preflight": "PASSED"}
        self.max_windows = 1
        self.logs = []

    def _now(self):
        return self.clock()

    def halt_fn(self):
        return {"ok": True}

    def approved_scope(self):
        return {}

    def exposure_ceiling(self):
        return None

    def reconcile(self):
        return {"read": True, "agrees": True}

    def bounds_fn(self, m):
        return None

    def _log(self, kind, doc):
        self.logs.append((kind, dict(doc)))


def _503():
    return {"ok": False, "gate": "ON",
            "why": "FETCH_FAILED:%s" % urllib.error.HTTPError.__name__}


@pytest.fixture
def boundary(monkeypatch):
    claims = []
    monkeypatch.setattr(AUTH, "authorize_arming",
                        lambda **kw: claims.append(kw) or {"claim": 1})
    monkeypatch.setattr(CA, "campaign_decision", lambda *a, **k: {})
    monkeypatch.setattr(Q1, "armed", lambda: True)
    monkeypatch.setattr(R, "ArmingView", lambda ex: None)
    return claims


def test_transient_503_then_fresh_arms_in_same_window(monkeypatch, boundary):
    seq = iter([_503(), _503(), {"ok": True, "gate": "ON"}])
    monkeypatch.setattr(RG, "check", lambda market: next(seq))
    budget_before = R.submission_budget()
    s = FakeSession(Clock(WS + 3.5))
    R.arm_through_boundary(s)
    assert s.t.armed
    assert len(boundary) == 1
    assert s.clock() < WS + R.PREFLIGHT_UNTIL_S
    gate = [d for k, d in s.logs if k == "L5_BTC5M_RECORDER_GATE"]
    assert [d["attempt"] for d in gate] == [1, 2, 3]
    assert gate[0]["why"] == "FETCH_FAILED:HTTPError" and gate[-1]["ok"]
    assert R.submission_budget() == budget_before


def test_persistent_failure_never_arms_and_never_claims(monkeypatch, boundary):
    calls = []
    monkeypatch.setattr(RG, "check", lambda market: calls.append(1) or _503())
    budget_before = R.submission_budget()
    s = FakeSession(Clock(WS + 3.5))
    with pytest.raises(AUTH.ArmingRefusal) as e:
        R.arm_through_boundary(s)
    assert e.value.reason == RG.REFUSAL
    assert not s.t.armed and boundary == []
    assert len(calls) > 1
    assert s.clock() <= WS + R.PREFLIGHT_UNTIL_S
    assert R.submission_budget() == budget_before


def test_no_retry_past_arming_horizon(monkeypatch, boundary):
    calls = []
    monkeypatch.setattr(RG, "check", lambda market: calls.append(1) or _503())
    s = FakeSession(Clock(WS + R.PREFLIGHT_UNTIL_S))
    with pytest.raises(AUTH.ArmingRefusal):
        R.arm_through_boundary(s)
    assert calls == [1] and s.clock.slept == [] and boundary == []


def test_gate_off_single_check_no_sleep(monkeypatch, boundary):
    s = FakeSession(Clock(WS + 1))
    monkeypatch.setattr(RG, "check", lambda market: {"ok": True, "gate": "OFF"})
    R.arm_through_boundary(s)
    assert s.t.armed and s.clock.slept == [] and len(boundary) == 1
