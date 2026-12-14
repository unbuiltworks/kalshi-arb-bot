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
