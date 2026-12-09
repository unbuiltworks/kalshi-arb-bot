import datetime as dt
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import l5_btc5m_arming_package as PKG  # noqa: E402

UTC = dt.timezone.utc
T0 = dt.datetime(2030, 1, 2, 19, 0, tzinfo=UTC)
ISS = T0 - dt.timedelta(hours=1)
DEP = "btc5m-test-dep"
URL = "http://recorder.railway.internal:8080/freshness"


def _pkg(**kw):
    return PKG.build(T0, "c", DEP, ISS, n=PKG.N_WINDOWS,
                     loss_usd="0.2566", **kw)


def test_maker_only_baseline_envelope_never_grants_taker():
    p = _pkg(maker_only=True)
    assert json.loads(p["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert p["L5_BTC5M_TAKER_COMPLETION"] == "NO"
    assert p["L5_BTC5M_DYNAMIC_SIZING"] == "ON"
    assert PKG.validate(p, t0=T0, deployment=DEP, issued=ISS,
                        loss_usd="0.2566", maker_only=True) == []


def test_legacy_baseline_still_grants_taker_without_flag():
    p = _pkg()
    assert json.loads(p["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is True


def test_maker_only_validation_refuses_a_taker_envelope():
    p = _pkg()                       # built with the legacy taker grant
    bad = PKG.validate(p, t0=T0, deployment=DEP, issued=ISS,
                       loss_usd="0.2566", maker_only=True)
    assert any(b[0] in ("maker_only", "envelope_taker") for b in bad)


def test_maker_only_and_selective_taker_are_exclusive():
    with pytest.raises(SystemExit):
        _pkg(maker_only=True, selective_taker=True)


def test_recorder_gate_vars_emitted_and_validated():
    p = _pkg(maker_only=True, recorder_url=URL)
    assert p["L5_BTC5M_RECORDER_GATE"] == "ON"
    assert p["L5_BTC5M_RECORDER_FRESHNESS_URL"] == URL
    assert PKG.validate(p, t0=T0, deployment=DEP, issued=ISS,
                        loss_usd="0.2566", maker_only=True,
                        recorder_url=URL) == []
    p["L5_BTC5M_RECORDER_GATE"] = "OFF"
    bad = PKG.validate(p, t0=T0, deployment=DEP, issued=ISS,
                       loss_usd="0.2566", maker_only=True, recorder_url=URL)
    assert ("recorder_gate", None, "VARS_DIFFER") in bad


def test_no_recorder_url_emits_no_gate_vars():
    p = _pkg(maker_only=True)
    assert "L5_BTC5M_RECORDER_GATE" not in p
