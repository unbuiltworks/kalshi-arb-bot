"""POSITIONS_LAGGING classified as transient (opt-in, default OFF)."""
import datetime as dt

import pytest

from src import l5_arm_reserve_allowlist as RA

import test_l5_arm_reserve_allowlist as T

OWN = "cpc-btc-updown-5m-2026-12-12-1155z"
OTHER = "cpc-btc-updown-5m-2026-12-12-1150z"
NOW = T.NOW


@pytest.fixture(autouse=True)
def _reset():
    RA._LAG_FIRST_SEEN.clear()
    yield
    RA._LAG_FIRST_SEEN.clear()


def snap(alerts=("POSITIONS_LAGGING:1",), mism=None, count=None,
         evaluated=True):
    mism = [{"market": OWN, "venue_net": "5", "journal_net": "0"}] \
        if mism is None else mism
    s = T.snapshot(alerts=alerts)
    blk = s["account_risk"][T.SNAP.BLOCK_KEY]
    blk = dict(blk)
    blk["reconciliation"] = dict(
        blk["reconciliation"],
        positions={"evaluated": evaluated, "mismatches": mism,
                   "mismatch_count": len(mism) if count is None else count})
    return blk


def env(on=True, **kw):
    e = T.env()
    if on:
        e[RA.POSITIONS_LAGGING_ENV] = "1"
    e.update(kw)
    return e


OWN_P = {OWN: {"worst_case_usd": "1.20"}}


def chk(s, e, now=NOW, own=OWN_P):
    return RA.check(s, now=now, campaign_id=T.CID, env=e, own_pending=own)


def test_transient_own_fill_lag_passes_within_grace():
    out = chk(snap(), env())
    assert out["ok"] is True, out
    assert out["positions_lagging"]["markets"] == {OWN: 0.0}
    later = NOW + dt.timedelta(seconds=170)
    assert chk(snap(), env(), now=later)["ok"] is True


def test_lag_past_grace_refuses_and_keeps_refusing():
    assert chk(snap(), env())["ok"] is True
    later = NOW + dt.timedelta(seconds=181)
    out = chk(snap(), env(), now=later)
    assert out["ok"] is False and out["reason"].endswith("ALERTS_PRESENT")
    assert out["positions_lagging"]["why"] == "PAST_GRACE"


def test_clearing_resets_first_seen():
    chk(snap(), env())
    chk(snap(alerts=(), mism=[]), env(), now=NOW + dt.timedelta(seconds=100))
    out = chk(snap(), env(), now=NOW + dt.timedelta(seconds=250))
    assert out["ok"] is True


def test_grace_env_is_capped():
    e = env(**{RA.POSITIONS_LAGGING_GRACE_ENV: "99999"})
    chk(snap(), e)
    assert chk(snap(), e, now=NOW + dt.timedelta(seconds=599))["ok"]
    assert not chk(snap(), e, now=NOW + dt.timedelta(seconds=601))["ok"]
    assert not chk(snap(), env(**{RA.POSITIONS_LAGGING_GRACE_ENV: "x"}))["ok"]


def test_unexplained_market_refuses():
    m = [{"market": OTHER, "venue_net": "3", "journal_net": "0"}]
    out = chk(snap(mism=m), env())
    assert out["ok"] is False
    assert out["positions_lagging"]["why"] == "NOT_OWN_RECENT_MARKET"
    m2 = m + [{"market": OWN, "venue_net": "5", "journal_net": "0"}]
    assert not chk(snap(alerts=("POSITIONS_LAGGING:2",), mism=m2),
                   env())["ok"]
    assert not chk(snap(), env(), own=None)["ok"]
    assert not chk(snap(), env(), own={OWN: {"worst_case_usd": None}})["ok"]


@pytest.mark.parametrize("kw", [
    {"count": 2}, {"evaluated": False},
    {"mism": [{"market": OWN, "venue_net": "5", "journal_net": None}]},
    {"alerts": ("POSITIONS_LAGGING:2",)},
])
def test_incomplete_or_unreadable_refuses(kw):
    assert not chk(snap(**kw), env())["ok"]


@pytest.mark.parametrize("alerts", [
    ("CASH_SURPLUS_NOT_CREDITED:0.10",),
    ("POSITIONS_LAGGING:1", "CASH_SHORTFALL_RESERVED:0.10"),
    ("POSITIONS_LAGGING:0",), ("POSITIONS_LAGGING:x",),
])
def test_any_other_alert_still_refuses(alerts):
    out = chk(snap(alerts=alerts), env())
    assert out["ok"] is False and out["reason"].endswith("ALERTS_PRESENT")
    assert "positions_lagging" not in out


def test_flag_off_identical_to_strict():
    for v in (None, "0", "true"):
        e = env(on=False)
        if v is not None:
            e[RA.POSITIONS_LAGGING_ENV] = v
        out = chk(snap(), e)
        RA._LAG_FIRST_SEEN.clear()
        strict = RA.check(snap(), now=NOW, campaign_id=T.CID, env=T.env(),
                          own_pending=OWN_P)
        assert out == strict and out["ok"] is False
        assert "positions_lagging" not in out
    assert RA._LAG_FIRST_SEEN == {}


def test_runner_gate_passes_with_flag(monkeypatch):
    doc = {"account_risk": {T.SNAP.BLOCK_KEY: T.SNAP.seal(snap())}}
    assert T.gate(doc, T.env())["verdict"] != "ARM_OK"
