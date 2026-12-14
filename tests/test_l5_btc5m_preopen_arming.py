"""L5_BTC5M_PREOPEN_ARMING (default OFF): fast preflight retry at the open and non-gating post-close reads off
the critical path. Offline against the runner's scripted venue; mechanism only (no venue latency evidence)."""
from __future__ import annotations

from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_runner as TR
from tests.test_l5_btc5m_preflight_retry import flaky


def test_flag_default_off():
    assert RUN.preopen_arming_on({}) is False and RUN.preopen_arming_on({RUN.PREOPEN_ENV: "on"}) is False
    assert RUN.preopen_arming_on({RUN.PREOPEN_ENV: "ON"}) is True


def test_off_keeps_the_3s_backoff(tmp_path, monkeypatch):
    monkeypatch.delenv(RUN.PREOPEN_ENV, raising=False)
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=1.0)
    st = rig.session.start()
    assert st["transport_armed"] is True and calls == [0.0, 3.0]


def test_on_catches_the_open_flip_within_a_quarter_second_and_still_needs_passed(tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREOPEN_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=1.0)
    st = rig.session.start()
    assert st["preflight"] == "PASSED" and st["transport_armed"] is True
    assert calls[0] == 0.0 and 1.0 <= calls[-1] <= 1.25 + 1e-9
    assert all(a["preflight"] == "FAILED" for a in st["preflight_attempts"][:-1])


def test_on_never_arms_without_a_passed_preflight(tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREOPEN_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=10_000)
    st = rig.session.start()
    assert st["transport_armed"] is False and rig.venue.armed is False
    assert calls[-1] <= RUN.PREFLIGHT_UNTIL_S
    fast = [c for c in calls if c < RUN.PREOPEN_FAST_S]
    assert len(fast) >= 70                          # 0.25 s cadence inside the fast phase
    assert [c for c in calls if c >= RUN.PREOPEN_FAST_S + 1][:1] != []   # then the normal backoff


def test_full_session_on_trades_closes_clean_and_moves_only_nongating_reads(tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREOPEN_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    flaky(rig, fail_until_t=0.5, raise_=False)
    rep = rig.session.run()
    assert rep["transport_armed"] is True and rep["submitted"] > 0 and rep["close"]["clean"] is True
    assert rep["reconcile"] is not None                         # reconcile-before-settlement unchanged
    assert rep["settle_recon"] == {"deferred": "BACKGROUND_THREAD"}
    assert rep["reconcile_after_settlement"] == {"skipped": "PREOPEN_ARMING"}


def test_full_session_off_report_unchanged_fields(tmp_path, monkeypatch):
    monkeypatch.delenv(RUN.PREOPEN_ENV, raising=False)
    rig = TR.Rig(tmp_path, monkeypatch)
    flaky(rig, fail_until_t=0.5, raise_=False)
    rep = rig.session.run()
    assert rep["reconcile_after_settlement"] != {"skipped": "PREOPEN_ARMING"}
    assert rep["settle_recon"] != {"deferred": "BACKGROUND_THREAD"}


def test_preopen_readiness_is_logged_before_the_open_and_grants_nothing(tmp_path, monkeypatch):
    from tests.test_l5_btc5m_runner import WS
    monkeypatch.setenv(RUN.PREOPEN_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=10_000)
    st = rig.session.start()
    assert st["transport_armed"] is False                  # pre-open readiness never arms by itself
    assert calls and calls[0] >= 0.0                       # preflight still only at/after the open
    pr = rig.session.preopen_readiness
    assert pr["t_before_open_s"] > 0 and "blockers" in pr


def test_off_no_preopen_readiness(tmp_path, monkeypatch):
    monkeypatch.delenv(RUN.PREOPEN_ENV, raising=False)
    rig = TR.Rig(tmp_path, monkeypatch)
    flaky(rig, fail_until_t=-1)
    rig.session.start()
    assert not hasattr(rig.session, "preopen_readiness")


# ------------------------------------------------------------ prepared next window
def test_prepare_window_waits_for_the_open_then_preflights(monkeypatch):
    from tests.test_l5_btc5m_runner import WS
    now = [WS.timestamp() - 3.0]
    slept = []

    class T:
        n = 0

        def preflight(self):
            T.n += 1
            return {"preflight": "PASSED" if now[0] >= WS.timestamp() + 0.5 else "FAILED"}

    def sleep(s):
        slept.append(s)
        now[0] += s
    m = "cpc-btc-updown-5m-" + WS.strftime("%Y-%m-%d-%H%Mz").lower()
    rec = RUN.prepare_window(m, lambda _m: T(), clock=lambda: now[0], sleep=sleep)
    assert rec["pf"]["preflight"] == "PASSED" and rec["t_pf"] >= WS.timestamp() + 0.5
    assert T.n >= 2 and all(s <= 0.25 + 1e-9 for s in slept)
    got = RUN.take_prepared(m, clock=lambda: now[0] + 1)
    assert got["pf"]["preflight"] == "PASSED" and m not in RUN.PREPARED


def test_stale_prepared_preflight_is_not_used():
    RUN.PREPARED["x"] = {"transport": object(), "pf": {"preflight": "PASSED"}, "t_pf": 100.0}
    got = RUN.take_prepared("x", clock=lambda: 100.0 + RUN.PREPARED_MAX_AGE_S + 1)
    assert got["pf"] is None and got["transport"] is not None


def test_session_uses_fresh_prepared_preflight_and_still_runs_readiness_and_arm(tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREOPEN_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=10_000)                 # the live preflight would FAIL ...
    rig.session.prepared_preflight = {"preflight": "PASSED", "checks": []}
    st = rig.session.start()
    assert calls == []                                      # ... it was not needed: prepared PASSED used
    assert st["preflight_attempts"][0]["prepared"] is True
    assert st["transport_armed"] is True and st["readiness_blockers"] == []


def test_prepared_preflight_ignored_when_flag_off(tmp_path, monkeypatch):
    monkeypatch.delenv(RUN.PREOPEN_ENV, raising=False)
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=10_000)
    rig.session.prepared_preflight = {"preflight": "PASSED", "checks": []}
    st = rig.session.start()
    assert calls and st["transport_armed"] is False


def test_prepared_does_not_bypass_readiness_blockers(tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREOPEN_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    flaky(rig, fail_until_t=10_000)
    rig.session.prepared_preflight = {"preflight": "PASSED", "checks": []}
    monkeypatch.setattr(rig.session, "_readiness", lambda: {"ready": False, "blockers": ["operator_halt:X"]})
    st = rig.session.start()
    assert st["transport_armed"] is False and st["readiness_blockers"] == ["operator_halt:X"]
