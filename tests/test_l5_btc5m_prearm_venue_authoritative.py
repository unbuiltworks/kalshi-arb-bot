"""Pre-arm venue-authoritative check (2026-12-17): the account check every
in-window step applies must refuse ARMING too, so a published ceiling above
AUTHORIZED_CEILING_USD (the 22:15Z failure) cannot pass preflight."""
import datetime as dt
from decimal import Decimal as D

from src import l5_btc5m_runner as R
from src import l5_venue_authoritative as VA
from tests.l5_venue_auth_fixture import ALONE, block
from tests.test_l5_btc5m_prearm_headroom import NOW, snap


def doc(ceiling, *, va=True, **over):
    d = snap(ceiling=str(ceiling), realized="-10", reserve="0")
    if va:
        d["account_risk"][VA.BLOCK_KEY] = block(
            now=NOW, ceiling=str(ceiling), lane_shares=ALONE["btc5m"], **over)
        d["account_risk"]["cumulative_loss_ceiling_usd"] = str(ceiling)
    return d


def gate(d, mode):
    env = {} if mode is None else {VA.LANE_MODE_ENV: mode}
    return R.prearm_headroom_gate(url="http://x", now=NOW,
                                  fetch=lambda u: d, env=env)


def test_ceiling_104_arms_under_enforce(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    out = gate(doc("104"), "ENFORCE")
    assert out["verdict"] == "ARM_OK", out
    assert out["venue_authoritative"]["ceiling_usd"] == "104"


def test_lane_older_constant_refuses_newer_publisher_ceiling(monkeypatch):
    # mismatched lane (102) and publisher (104) ceilings fail closed
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    d = doc("104")
    monkeypatch.setattr(VA, "AUTHORIZED_CEILING_USD", D("102"))
    out = gate(d, "ENFORCE")
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == \
        "PREARM_VENUE_AUTHORITATIVE:CEILING_ABOVE_AUTHORIZED"
    assert out["latch_written"] is False


def test_ceiling_102_arms_under_enforce(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    out = gate(doc("102"), "ENFORCE")
    assert out["verdict"] == "ARM_OK", out
    assert out["venue_authoritative"]["ok"] is True
    assert out["venue_authoritative"]["ceiling_usd"] == "102"


def test_ceiling_above_104_refuses_arming(monkeypatch):
    for bad in ("104.01", "105"):
        monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
        out = gate(doc(bad), "ENFORCE")
        assert out["verdict"] == "REFUSE"
        assert out["reason"] == \
            "PREARM_VENUE_AUTHORITATIVE:CEILING_ABOVE_AUTHORIZED"
        assert out["latch_written"] is False


def test_shadow_mode_also_checked(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "SHADOW")
    assert gate(doc("105"), "SHADOW")["verdict"] == "REFUSE"


def test_missing_block_refuses_when_enforced(monkeypatch):
    monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
    out = gate(doc("102", va=False), "ENFORCE")
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == "PREARM_VENUE_AUTHORITATIVE:NOT_PUBLISHED"


def test_mode_off_is_unchanged(monkeypatch):
    monkeypatch.delenv(VA.LANE_MODE_ENV, raising=False)
    out = gate(doc("103", va=False), None)
    assert out["verdict"] == "ARM_OK"
    assert "venue_authoritative" not in out


def test_runtime_and_prearm_agree(monkeypatch):
    # the step check (from_risk) and the pre-arm check decide the same way
    for c in ("100", "102", "104", "104.01"):
        d = doc(c)
        step = VA.from_risk(d["account_risk"], now=NOW, lane="BTC5M")
        monkeypatch.setenv(VA.LANE_MODE_ENV, "ENFORCE")
        pre = gate(d, "ENFORCE")
        assert step["ok"] == (pre["verdict"] == "ARM_OK"), (c, step, pre)
