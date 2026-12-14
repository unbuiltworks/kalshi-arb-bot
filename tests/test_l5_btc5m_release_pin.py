"""Release pin (L5_BTC5M_RELEASE_PIN=ON, default OFF): the running build's RAILWAY_GIT_COMMIT_SHA must match the
approval document's release_sha, else readiness has a blocker (preflight FAILED, transport never armed)."""
from __future__ import annotations

import datetime as dt
import json

from src import l5_btc5m_readiness as READY

SHA = "a22fd802a3effb80ba393be96991a60ae513864a"


def _e(pin="ON", running=SHA, want=SHA[:12]):
    e = {"L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps({"approved": True, "release_sha": want} if want else
                                                   {"approved": True})}
    if pin:
        e[READY.RELEASE_PIN_ENV] = pin
    if running:
        e[READY.RUNNING_SHA_ENV] = running
    return e


def test_off_is_not_a_blocker_and_reports_running_sha():
    r = READY.release_pin_row(_e(pin=None, running="deadbeef00"))
    assert r["ok"] is None and r["running_sha"] == "deadbeef00"


def test_match_passes_full_or_prefix():
    assert READY.release_pin_row(_e())["ok"] is True
    assert READY.release_pin_row(_e(want=SHA))["ok"] is True


def test_mismatch_unknown_or_absent_refuses():
    assert READY.release_pin_row(_e(running="0" * 40))["why"] == "RELEASE_SHA_MISMATCH"
    assert READY.release_pin_row(_e(running=None))["why"] == "RUNNING_SHA_UNKNOWN"
    assert READY.release_pin_row(_e(want=None))["why"] == "RELEASE_SHA_ABSENT"
    assert READY.release_pin_row(_e(want="a22f"))["why"] == "RELEASE_SHA_ABSENT"
    assert READY.release_pin_row(_e(running="not-a-sha"))["why"] == "RUNNING_SHA_UNKNOWN"


def test_mismatch_is_a_readiness_blocker(monkeypatch):
    for k, v in _e(running="0" * 40).items():
        monkeypatch.setenv(k, v)
    r = READY.evaluate(market="cpc-btc-updown-5m-2026-12-14-0400z",
                       now=dt.datetime(2026, 12, 14, 4, 0, tzinfo=dt.timezone.utc))
    assert any(b.startswith("release_pin:RELEASE_SHA_MISMATCH") for b in r["blockers"])


def test_arming_package_writes_release_sha():
    import pytest
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    P = F.PKG
    kw = dict(n=24, accumulation=True, accumulation_all=True, loss_usd="2.00", window_loss_usd="0.50",
              exposure_usd="2.00", daily_loss_usd="5.00", unmatched_usd="0.40", stop_k="3", stop_usd="0.15",
              dynamic_accum=True, adaptive_completion="ON", ac_budget_usd="0.05",
              hard_expiry=dt.datetime(2026, 12, 12, 20, 20, tzinfo=dt.timezone.utc))
    pkg = P.build(F.T0, F.CID, F.CID, F.ISSUED, release_sha=SHA, **kw)
    blob = json.dumps(pkg, default=str)
    assert SHA in blob
    assert SHA not in json.dumps(P.build(F.T0, F.CID, F.CID, F.ISSUED, **kw), default=str)
    with pytest.raises(SystemExit):
        P.build(F.T0, F.CID, F.CID, F.ISSUED, release_sha="xyz", **kw)


def test_live_armed_enforces_pin_without_the_pin_flag():
    e = _e(pin=None)
    e[READY.LIVE_ENV_NAME] = "ARMED_BY_OWNER"
    assert READY.release_pin_row(e)["ok"] is True
    for kw, why in (({"running": None}, "RUNNING_SHA_UNKNOWN"), ({"want": None}, "RELEASE_SHA_ABSENT"),
                    ({"running": "1" * 40}, "RELEASE_SHA_MISMATCH")):
        e = _e(pin=None, **kw)
        e[READY.LIVE_ENV_NAME] = "ARMED_BY_OWNER"
        r = READY.release_pin_row(e)
        assert r["ok"] is False and r["why"] == why


def test_armed_session_without_running_sha_never_submits(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_simul_open as SO
    monkeypatch.delenv(READY.RUNNING_SHA_ENV, raising=False)
    sim, calls = SO._sim(tmp_path, monkeypatch, False)
    rep = sim.session.run()
    assert calls == []
    starts = [e for e in sim.session.events if "release_pin" in json.dumps(e, default=str)]
    assert starts                                                  # blocker named in the session log
