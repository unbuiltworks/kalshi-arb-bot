"""S1-only campaign-document window-loss ceiling (max_window_loss_usd_s1 <= 0.80). The probe judges an S1
window (flag ON, S1 arm, valid L5_BTC5M_SIZE_S1_LIMITS) against it; S0 windows and flag-off lanes against
max_window_loss_usd (code maximum 0.50) exactly as before. Offline."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import replace
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_controller as C
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_larger_package as LP

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in (WW.SIZE_ENV, WW.SIZE_S1_LIMITS_ENV):
        monkeypatch.delenv(k, raising=False)
    WW.set_size_arm(None)
    yield
    WW.set_size_arm(None)


def _pkg(**over):
    return LP.build(window_loss_usd_s1="0.80", **over)


def _params(wl):
    return replace(C.Params(), entry_mode="STRADDLE", straddle_book_relative=True, straddle_requote_ticks=1,
                   straddle_max_window_loss_usd=D(wl))


def test_constants():
    assert PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD == D("0.50")
    assert PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD_S1 == D("0.80")


def test_package_carries_s1_field_and_validates():
    pkg = _pkg()
    doc = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert doc["max_window_loss_usd"] == "0.50" and doc["max_window_loss_usd_s1"] == "0.80"
    assert pkg["L5_BTC5M_SIZE_ALTERNATE"] == "ON"
    assert json.loads(pkg["L5_BTC5M_SIZE_S1_LIMITS"]) == {"unmatched_usd": "0.80", "window_loss_usd": "0.80"}
    assert pkg["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] == "0.50"
    assert LP.validate(pkg) == []


def test_package_without_s1_unchanged():
    pkg = LP.build()
    assert "max_window_loss_usd_s1" not in json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert not any(k.startswith("L5_BTC5M_SIZE_") for k in pkg)


@pytest.mark.parametrize("bad", ["0.81", "1.00", "0.49", "-1", "x"])
def test_package_rejects_out_of_range_s1(bad):
    with pytest.raises(SystemExit):
        _pkg() if False else LP.build(window_loss_usd_s1=bad)


def test_validate_rejects_tampered_s1():
    pkg = _pkg()
    doc = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    doc["max_window_loss_usd_s1"] = "0.90"
    pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"] = json.dumps(doc)
    assert any(b[0] == "s1_window_loss" for b in LP.validate(pkg))


def test_document_reader_accepts_and_bounds_s1():
    pkg = _pkg()
    at = LP.T0 + dt.timedelta(seconds=30)
    v = PROBE.read_campaign_document(PROBE_slug(LP.T0), at, env=pkg)
    assert v["ok"] and v["max_window_loss_usd_s1"] == D("0.80")
    doc = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    for bad in ("0.81", "0.40", 0.8):
        d2 = dict(doc, max_window_loss_usd_s1=bad)
        v = PROBE.read_campaign_document(PROBE_slug(LP.T0), at,
                                         env=dict(pkg, L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN=json.dumps(d2)))
        assert v["ok"] is False and v["reason"] == "PROBE_S1_LOSS_CEILING_INVALID"


def PROBE_slug(t):
    from tests.test_l5_btc5m_larger_package import PKG
    return PKG.slug(t)


GRANT = {"max_window_loss_usd": D("0.50"), "max_window_loss_usd_s1": D("0.80")}
S1ENV = json.dumps({"unmatched_usd": "0.80", "window_loss_usd": "0.80"})


def test_preconditions_s1_window_admits_080(monkeypatch):
    monkeypatch.setenv(WW.SIZE_ENV, "ON")
    monkeypatch.setenv(WW.SIZE_S1_LIMITS_ENV, S1ENV)
    WW.set_size_arm("S1")
    assert PROBE.preconditions(_params("0.80"), GRANT) != "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"
    assert PROBE.preconditions(_params("0.81"), GRANT) == "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"


def test_preconditions_s0_and_flag_off_unchanged(monkeypatch):
    monkeypatch.setenv(WW.SIZE_ENV, "ON")
    monkeypatch.setenv(WW.SIZE_S1_LIMITS_ENV, S1ENV)
    WW.set_size_arm("S0")
    assert PROBE.preconditions(_params("0.80"), GRANT) == "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"
    a = PROBE.preconditions(_params("0.50"), GRANT)
    b = PROBE.preconditions(_params("0.50"), {"max_window_loss_usd": D("0.50")})
    assert a == b != "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"
    monkeypatch.delenv(WW.SIZE_ENV)
    WW.SIZE_STATE.update(arm="S1", open_qty=D("1.0"))
    assert PROBE.preconditions(_params("0.80"), GRANT) == "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"


def test_preconditions_s1_without_valid_lane_limits_falls_back(monkeypatch):
    monkeypatch.setenv(WW.SIZE_ENV, "ON")
    monkeypatch.setenv(WW.SIZE_S1_LIMITS_ENV, "junk")
    WW.set_size_arm("S1")
    assert PROBE.preconditions(_params("0.80"), GRANT) == "PROBE_LOSS_CEILING_LOOSER_THAN_APPROVED"
