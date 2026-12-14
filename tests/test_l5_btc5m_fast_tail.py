"""L5_BTC5M_FAST_TAIL (default OFF): the PREOPEN_ARMING fast post-close tail only, for every window,
without pre-open readiness, prepared preflight, fast preflight backoff or SIMUL_OPEN. Offline; mechanism
only (no venue latency evidence)."""
from __future__ import annotations

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_runner as TR
from tests.test_l5_btc5m_preflight_retry import flaky


def _clear(mp):
    for k in (RUN.PREOPEN_ENV, X.SIMUL_OPEN_ENV, X.AB_ENV):
        mp.delenv(k, raising=False)


def test_flag_default_off():
    assert RUN.fast_tail_on({}) is False and RUN.fast_tail_on({RUN.FAST_TAIL_ENV: "on"}) is False
    assert RUN.fast_tail_on({RUN.FAST_TAIL_ENV: "ON"}) is True


def test_fast_tail_does_not_enable_preopen_or_simul(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv(RUN.FAST_TAIL_ENV, "ON")
    assert RUN.preopen_arming_on() is False and X.simul_open_on() is False


def test_fast_tail_keeps_the_3s_preflight_backoff(tmp_path, monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv(RUN.FAST_TAIL_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    calls = flaky(rig, fail_until_t=1.0)
    st = rig.session.start()
    assert st["transport_armed"] is True and calls == [0.0, 3.0]


def test_fast_tail_session_moves_only_nongating_reads(tmp_path, monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv(RUN.FAST_TAIL_ENV, "ON")
    rig = TR.Rig(tmp_path, monkeypatch)
    flaky(rig, fail_until_t=0.5, raise_=False)
    rep = rig.session.run()
    assert rep["transport_armed"] is True and rep["submitted"] > 0 and rep["close"]["clean"] is True
    assert rep["reconcile"] is not None
    assert rep["settle_recon"] == {"deferred": "BACKGROUND_THREAD"}
    assert rep["reconcile_after_settlement"] == {"skipped": "PREOPEN_ARMING"}


def test_off_report_unchanged(tmp_path, monkeypatch):
    _clear(monkeypatch)
    monkeypatch.delenv(RUN.FAST_TAIL_ENV, raising=False)
    rig = TR.Rig(tmp_path, monkeypatch)
    flaky(rig, fail_until_t=0.5, raise_=False)
    rep = rig.session.run()
    assert rep["settle_recon"] != {"deferred": "BACKGROUND_THREAD"}
