"""Offline arming-package generator and post-campaign report."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UTC = dt.timezone.utc


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(ROOT, "scripts", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PKG = _load("l5_btc5m_arming_package")
REP = _load("l5_btc5m_campaign_report")
T0 = dt.datetime(2026, 12, 8, 7, 15, tzinfo=UTC)
ISSUED = dt.datetime(2026, 12, 8, 6, 45, tzinfo=UTC)


def test_package_validates_through_release_parsers():
    p = PKG.build(T0, "btc5m-campaign-test", "dep-x", ISSUED)
    assert PKG.validate(p, t0=T0, deployment="dep-x", issued=ISSUED) == []
    env = json.loads(p["L5_PERSISTENT_ENVELOPE"])
    assert env["taker_allowed"] is True and env["strategies"] == ["STRADDLE"]
    assert env["series"] == ["cpc-btc-updown-5m-"]
    probe = json.loads(p["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert len(probe["markets"]) == 12
    assert probe["max_window_loss_usd"] == "0.20"
    assert probe["max_campaign_loss_usd"] == "0.60"
    assert json.loads(p["L5_BTC5M_CAMPAIGN_LOSS_HALT"])["max_loss_usd"] \
        == "0.60"
    appr = json.loads(p["L5_CAMPAIGN_APPROVAL_BTC5M"])
    assert appr["max_windows"] == 12
    assert p["L5_BTC5M_NOT_AFTER"] == "2026-12-08T08:15:00Z"


def test_package_needs_no_secret(monkeypatch):
    for k in list(os.environ):
        if k.startswith(("PMUS_", "L5_", "KALSHI", "POLY")):
            monkeypatch.delenv(k, raising=False)
    p = PKG.build(T0, "btc5m-campaign-test", "dep-x", ISSUED)
    assert "PMUS_Q1_ARM" not in p
    assert PKG.validate(p, t0=T0, deployment="dep-x", issued=ISSUED) == []


def test_wrong_deployment_fails_validation():
    p = PKG.build(T0, "btc5m-campaign-test", "dep-x", ISSUED)
    assert PKG.validate(p, t0=T0, deployment="dep-y", issued=ISSUED)


def test_report_splits_matched_and_residual():
    m = "cpc-btc-updown-5m-2026-12-08-0715z"
    sess = {"market": m, "settled_net_usd": "-0.09",
            "settlement": {"settled": True, "up_won": True,
                           "matched_qty": "1", "pair_cost": "0.90",
                           "residual_side": "DOWN", "residual_qty": "1",
                           "settlement_pnl": "-0.08"},
            "venue_fees": {"total_usd": "0.01"},
            "orders": {"orders": [
                {"venue_order_id": "a", "filled_qty": "1",
                 "sent_post_only": False, "venue_fees": "0.01"},
                {"venue_order_id": "b", "filled_qty": "0",
                 "sent_post_only": True}]}}
    econ = {"market": m, "campaign_id": "c1", "floor_peak": 0.1,
            "floor_final": -0.08, "blocked": {}}
    lines = ["2026 x L5_BTC5M_SESSION_REPORT " + json.dumps(sess),
             "L5_BTC5M_WINDOW_ECONOMICS " + json.dumps(econ),
             "L5_BTC5M_STEP " + json.dumps(
                 {"market": m, "refused": ["X"], "would_submit_not_sent": 0})]
    out = REP.build(REP.read_events(lines), "c1")
    w = out["per_window"][0]
    assert w["matched_pnl_usd"] == "0.1000"
    assert w["residual_pnl_usd"] == "-0.1800"
    assert w["taker"]["filled_orders"] == 1
    assert w["missed"]["placed_unfilled"] == 1
    assert "RESIDUAL_LOST" in w["loss_cause"]
    assert out["totals"]["rewards_usd_confirmed"] is None
