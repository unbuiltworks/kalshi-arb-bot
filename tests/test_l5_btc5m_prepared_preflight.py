"""L5_BTC5M_PREPARED_PREFLIGHT (default OFF): the prepared-next-window
preflight of PREOPEN_ARMING, alone. Offline; SIMULATED clock."""
from __future__ import annotations

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_runner as TR
from tests.test_l5_btc5m_preflight_retry import flaky

PASSED = {"preflight": "PASSED", "checks": []}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k in (RUN.PREOPEN_ENV, RUN.PREPARED_PREFLIGHT_ENV, LAT.MEASURE_ENV,
              LAT.DETAIL_ENV):
        monkeypatch.delenv(k, raising=False)
    RUN.PREPARED.clear()
    yield
    RUN.PREPARED.clear()


def test_switch(monkeypatch):
    assert RUN.prepared_preflight_on() is False
    for v in ("on", "1", ""):
        monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, v)
        assert RUN.prepared_preflight_on() is False
    monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, "ON")
    assert RUN.prepared_preflight_on() is True
    assert RUN.preopen_arming_on() is False        # nothing else of PREOPEN
    monkeypatch.delenv(RUN.PREPARED_PREFLIGHT_ENV)
    monkeypatch.setenv(RUN.PREOPEN_ENV, "ON")
    assert RUN.prepared_preflight_on() is True


@pytest.mark.parametrize("flag", [None, "", "on", "OFF"])
def test_unset_ignores_a_prepared_preflight(tmp_path, monkeypatch, flag):
    """Parity: exactly today's behaviour (the live preflight is run)."""
    if flag is not None:
        monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, flag)
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=10_000)
    rig.session.prepared_preflight = dict(PASSED)
    st = rig.session.start()
    assert calls and st["transport_armed"] is False
    assert "preflight_timing" not in st


def test_on_uses_the_prepared_preflight_and_still_runs_readiness_and_arm(
        tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=10_000)
    rig.session.prepared_preflight = dict(PASSED)
    seen = []
    real = rig.session._readiness
    monkeypatch.setattr(rig.session, "_readiness",
                        lambda: seen.append(1) or real())
    st = rig.session.start()
    assert calls == []
    assert st["preflight_attempts"][0]["prepared"] is True
    assert seen == [1]                              # readiness ran, fresh
    assert st["transport_armed"] is True and st["readiness_blockers"] == []


def test_on_a_readiness_blocker_still_keeps_it_disarmed(tmp_path,
                                                        monkeypatch):
    monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    flaky(rig, fail_until_t=10_000)
    rig.session.prepared_preflight = dict(PASSED)
    monkeypatch.setattr(rig.session, "_readiness", lambda: {
        "ready": False, "blockers": ["operator_halt:X"]})
    st = rig.session.start()
    assert st["transport_armed"] is False
    assert st["readiness_blockers"] == ["operator_halt:X"]


def test_on_a_failed_prepared_preflight_is_not_used(tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=0.0)
    rig.session.prepared_preflight = {"preflight": "FAILED", "checks": []}
    st = rig.session.start()
    assert calls == [0.0] and st["transport_armed"] is True


def test_on_keeps_the_ordinary_retry_backoff(tmp_path, monkeypatch):
    """Not the 0.25 s PREOPEN cadence: 3 s, as with everything unset."""
    monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=1.0)
    st = rig.session.start()
    assert st["transport_armed"] is True and calls == [0.0, 3.0]
    assert not rig.kinds("L5_BTC5M_PREOPEN_READINESS")


def test_a_stale_prepared_preflight_is_dropped():
    RUN.PREPARED["x"] = {"transport": object(), "pf": dict(PASSED),
                         "t_pf": 100.0}
    got = RUN.take_prepared(
        "x", clock=lambda: 100.0 + RUN.PREPARED_MAX_AGE_HARD_S + 1)
    assert got["pf"] is None


def test_simulated_arm_time_before_after(tmp_path, monkeypatch):
    """SIMULATED: the main loop reaches the new window 4 s after its open
    (the previous window's tail) and a preflight takes 3 s of serial reads.
    Unset: armed at 7 s. ON with the preflight prepared at the open: 4 s."""
    def run(flag, sub):
        if flag:
            monkeypatch.setenv(RUN.PREPARED_PREFLIGHT_ENV, "ON")
        else:
            monkeypatch.delenv(RUN.PREPARED_PREFLIGHT_ENV, raising=False)
        rig = TR.Rig(tmp_path / sub, monkeypatch)
        ws = RUN.window_start(rig.session.market).timestamp()
        rig.clock.t = ws + 4.0
        real = rig.venue.preflight

        def slow():
            rig.clock.t += 3.0
            return real()
        rig.venue.preflight = slow
        rig.session.prepared_preflight = dict(PASSED)
        st = rig.session.start()
        assert st["transport_armed"] is True
        return rig.clock.t - ws
    off, on = run(False, "off"), run(True, "on")
    print("SIMULATED armed at t = %.1f s unset, %.1f s with the prepared "
          "preflight" % (off, on))
    assert off == pytest.approx(7.0) and on == pytest.approx(4.0)


class Lim:
    def __init__(self):
        self.counts = {"requests": 10, "throttled_waits": 1}
        self.total_wait_s = 0.5


def test_preflight_timing_is_logged_only_with_latency_detail(tmp_path,
                                                             monkeypatch):
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    monkeypatch.setenv(LAT.DETAIL_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    lim = Lim()
    rig.venue.limiter = lim
    real = rig.venue.preflight

    def pf():
        rig.clock.t += 2.5
        lim.counts["requests"] += 6
        lim.counts["throttled_waits"] += 3
        lim.total_wait_s += 2.0
        return real()
    rig.venue.preflight = pf
    st = rig.session.start()
    assert st["transport_armed"] is True
    assert st["preflight_timing"] == {
        "began_t_in_window_s": 0.0, "ended_t_in_window_s": 2.5,
        "duration_s": 2.5,
        "limiter": {"requests": 6, "throttled_waits": 3, "wait_s": 2.0}}
