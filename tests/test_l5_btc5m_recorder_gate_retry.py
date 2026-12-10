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
    monkeypatch.setattr(RG, "check", lambda market, **kw: next(seq))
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
    monkeypatch.setattr(RG, "check", lambda market, **kw: calls.append(1) or _503())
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
    monkeypatch.setattr(RG, "check", lambda market, **kw: calls.append(1) or _503())
    s = FakeSession(Clock(WS + R.PREFLIGHT_UNTIL_S))
    with pytest.raises(AUTH.ArmingRefusal):
        R.arm_through_boundary(s)
    assert calls == [1] and s.clock.slept == [] and boundary == []


def test_gate_off_single_check_no_sleep(monkeypatch, boundary):
    s = FakeSession(Clock(WS + 1))
    monkeypatch.setattr(RG, "check", lambda market, **kw: {"ok": True, "gate": "OFF"})
    R.arm_through_boundary(s)
    assert s.t.armed and s.clock.slept == [] and len(boundary) == 1


# ---- owner requirement (meas13): no stale admission, no expiry extension

def _doc(last_t):
    import datetime as _dt
    iso = _dt.datetime.fromtimestamp(last_t, _dt.timezone.utc).isoformat()
    return {"markets": {M: [{"t": iso}]}}


def test_each_attempt_reevaluates_freshness_with_normal_horizon(
        monkeypatch, boundary):
    """The tape is fresh at attempt 1's clock only if the horizon were
    stretched; every attempt re-reads `now` from the session clock and uses
    the normal horizon, so a tape that ages during retries is never admitted."""
    seen = []
    t0 = WS + 3.5
    last = t0 - RG.DEFAULT_HORIZON_S - 1          # already stale at t0

    def chk(market, now=None, **kw):
        seen.append(now)
        return RG.evaluate(_doc(last), market, now, RG.DEFAULT_HORIZON_S)
    monkeypatch.setattr(RG, "check", chk)
    s = FakeSession(Clock(t0))
    with pytest.raises(AUTH.ArmingRefusal):
        R.arm_through_boundary(s)
    assert boundary == [] and not s.t.armed
    assert len(seen) > 1 and seen == sorted(seen) and seen[0] == t0
    assert all(n is not None for n in seen)
    gate = [d for k, d in s.logs if k == "L5_BTC5M_RECORDER_GATE"]
    assert all(d["why"] == "TAPE_STALE" for d in gate)


def test_fresh_then_aging_tape_is_not_admitted_late(monkeypatch, boundary):
    """Attempt 1 fails for a transport reason; by attempt 2 the last row is
    older than the horizon at THAT attempt's clock -> refused, not admitted."""
    t0 = WS + 3.5
    last = t0 - RG.DEFAULT_HORIZON_S + 1          # fresh at t0 only
    n = {"i": 0}

    def chk(market, now=None, **kw):
        n["i"] += 1
        if n["i"] == 1:
            return _503()
        return RG.evaluate(_doc(last), market, now, RG.DEFAULT_HORIZON_S)
    monkeypatch.setattr(RG, "check", chk)
    s = FakeSession(Clock(t0))
    with pytest.raises(AUTH.ArmingRefusal):
        R.arm_through_boundary(s)
    assert boundary == []


def test_claim_uses_post_retry_now_and_unchanged_bounds(monkeypatch, boundary):
    """Retries never extend expiry: authorize_arming sees the clock at the
    moment of the claim (not the pre-retry time), the session's own window
    bounds untouched, nominal WINDOW_S and max_windows unchanged."""
    seq = iter([_503(), _503(), {"ok": True, "gate": "ON"}])
    monkeypatch.setattr(RG, "check", lambda market, **kw: next(seq))
    s = FakeSession(Clock(WS + 3.5))
    sentinel = {"open": WS, "close": WS + R.WINDOW_S}
    s.bounds_fn = lambda m: sentinel
    R.arm_through_boundary(s)
    kw = boundary[0]
    assert kw["now"] == s.clock() and kw["now"] > WS + 3.5
    assert kw["window_bounds"] is sentinel and sentinel == {
        "open": WS, "close": WS + R.WINDOW_S}
    assert kw["nominal_window_s"] == R.WINDOW_S and kw["max_windows"] == 1
    assert s.clock() <= WS + R.PREFLIGHT_UNTIL_S
    assert s.clock() <= WS + R.WINDOW_S - R.CANCEL_LEAD_S


def test_retry_deadline_is_inside_window_and_preflight_horizon():
    assert R.PREFLIGHT_UNTIL_S <= 90
    assert R.PREFLIGHT_UNTIL_S < R.WINDOW_S - R.CANCEL_LEAD_S
