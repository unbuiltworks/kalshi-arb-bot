"""Arming package: the larger BTC5m development campaign (2026-12-10).

Ceilings raised to 2.00 / 2.00 / 0.50 as HARD upper bounds; the daily
ceiling is a separate flag held to >= campaign loss + exposure (envelope
worst case) and <= the code ceiling; every existing validation still runs.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_execution as X

_P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(
    __file__))), "scripts", "l5_btc5m_arming_package.py")
_spec = importlib.util.spec_from_file_location("l5_arming_pkg_larger", _P)
PKG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(PKG)

UTC = dt.timezone.utc
T0 = dt.datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
ISSUED = T0 - dt.timedelta(minutes=20)
LARGE = dict(loss_usd="2.00", window_loss_usd="0.50", exposure_usd="2.00",
             daily_loss_usd="5.00", stop_k="3", stop_usd="0.15")
BUILD = dict(LARGE, unmatched_usd="0.40", orders_per_window="40",
             max_submissions="960", max_replace="960")
ARGV = ["--t0", "2026-12-11T00:00Z", "--issued", "2026-12-10T23:40Z",
        "--campaign-id", "btc5m-larger-test", "--deployment", "dep-x",
        "--accumulation-all", "--dynamic-accum", "--maker-only",
        "--campaign-loss-usd", "2.00", "--window-loss-usd", "0.50",
        "--exposure-usd", "2.00", "--daily-loss-usd", "5.00",
        "--unmatched-usd", "0.40", "--orders-per-window", "40",
        "--max-submissions", "960", "--max-replace", "960",
        "--stop-consecutive-losses", "3",
        "--stop-loss-per-window-usd", "0.15", "--live-max-windows", "24"]


def build(**over):
    kw = dict(BUILD, **over)
    return PKG.build(T0, "btc5m-larger-test", "dep-x", ISSUED, n=24,
                     accumulation=True, accumulation_all=True,
                     dynamic_accum=True, maker_only=True, **kw)


def validate(pkg, **over):
    kw = dict(LARGE, **over)
    return PKG.validate(pkg, t0=T0, deployment="dep-x", issued=ISSUED,
                        n=24, accumulation=True, maker_only=True, **kw)


def test_hard_ceilings():
    assert PKG.CAMPAIGN_LOSS_CEILING_USD == "2.00"
    assert PKG.CAMPAIGN_EXPOSURE_CEILING_USD == "2.00"
    assert PKG.MAX_WINDOW_LOSS_CEILING_USD == "0.50"
    assert D(PKG.DAILY_LOSS_CEILING_USD) == D("5.00")
    assert PROBE.MAX_CAMPAIGN_LOSS_USD == D("2.00")
    assert PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD == D("0.50")
    assert PROBE.MAX_WINDOW_LOSS_USD == D("0.45")      # single-window: same


def test_the_larger_package_builds_and_validates():
    pkg = build()
    assert validate(pkg) == []
    env = json.loads(pkg["L5_PERSISTENT_ENVELOPE"])
    appr = json.loads(pkg["L5_CAMPAIGN_APPROVAL_BTC5M"])
    probe = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    halt = json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    assert env["max_aggregate_usd"] == env["max_per_market_usd"] == "2.00"
    assert env["max_daily_loss_usd"] == appr["max_daily_loss_usd"] == "5.00"
    assert appr["max_total_exposure_usd"] == "2.00"
    assert env["taker_allowed"] is False
    assert probe["max_campaign_loss_usd"] == halt["max_loss_usd"] == "2.00"
    assert probe["max_window_loss_usd"] == "0.50"
    assert pkg["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] == "0.50"
    assert halt["stop_consecutive_losses"] == 3
    assert halt["stop_loss_per_window_usd"] == "0.15"
    assert pkg["L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD"] == "0.40"
    assert pkg["L5_BTC5M_MAX_ORDERS_PER_WINDOW"] == "40"
    assert pkg["L5_LIVE_AUTH_MAX_SUBMISSIONS"] == "960"
    assert pkg["L5_LIVE_AUTH_MAX_REPLACE"] == "960"
    assert pkg["L5_LIVE_AUTH_MAX_WINDOWS"] == "24"
    assert pkg["L5_BTC5M_TAKER_COMPLETION"] == "NO"


@pytest.mark.parametrize("over", [
    {"loss_usd": "2.01"}, {"exposure_usd": "2.01"},
    {"window_loss_usd": "0.51"}, {"daily_loss_usd": "5.01"},
    {"daily_loss_usd": "3.99"},          # < loss 2.00 + exposure 2.00
    {"unmatched_usd": "0.41"},
    {"unmatched_usd": "0.30", "window_loss_usd": "0.20"},   # > window
    {"stop_k": "3", "stop_usd": None}, {"stop_k": "1"},
    {"stop_usd": "0.51"}, {"orders_per_window": "0"},
    {"max_submissions": "x"}])
def test_out_of_bounds_refuses(over):
    with pytest.raises(SystemExit):
        build(**over)


def test_daily_exactly_loss_plus_exposure_passes():
    pkg = build(daily_loss_usd="4.00")
    assert validate(pkg, daily_loss_usd="4.00") == []


def test_legacy_defaults_unchanged():
    pkg = PKG.build(T0, "legacy", "dep-x", ISSUED, loss_usd="0.60")
    env = json.loads(pkg["L5_PERSISTENT_ENVELOPE"])
    assert env["max_aggregate_usd"] == "0.60"
    assert env["max_daily_loss_usd"] == "0.60"
    assert pkg["L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"] == "0.20"
    halt = json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    assert "stop_consecutive_losses" not in halt
    assert "L5_BTC5M_MAX_ORDERS_PER_WINDOW" not in pkg


def test_tampered_documents_still_fail_validation():
    pkg = build()
    for key, field, val in (
            ("L5_PERSISTENT_ENVELOPE", "max_daily_loss_usd", "4.50"),
            ("L5_PERSISTENT_ENVELOPE", "max_aggregate_usd", "1.50"),
            ("L5_CAMPAIGN_APPROVAL_BTC5M", "max_total_exposure_usd", "1.00"),
            ("L5_CAMPAIGN_APPROVAL_BTC5M", "max_windows", 23),
            ("L5_BTC5M_CAMPAIGN_LOSS_HALT", "stop_consecutive_losses", 4)):
        bad = dict(pkg)
        d = json.loads(bad[key])
        d[field] = val
        bad[key] = json.dumps(d)
        assert validate(bad), (key, field)
    bad = dict(pkg, L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD="0.45")
    assert validate(bad)


def test_window_alignment_still_required():
    with pytest.raises(SystemExit):
        PKG.build(T0 + dt.timedelta(minutes=2), "x", "dep-x", ISSUED,
                  n=24, accumulation=True, accumulation_all=True,
                  dynamic_accum=True, maker_only=True, **BUILD)


# ------------------------------------------------ daily headroom (task 4)

def test_headroom_today_and_fresh_day():
    pkg = build()
    #: today: 5.00 - 0.2527 = 4.7473 >= 2.00 + 2.00
    assert PKG.daily_headroom_failures(pkg, "-0.2527", worst_case=True) == []
    #: fresh UTC day: 5.00 - 0 = 5.00 >= 4.00
    assert PKG.daily_headroom_failures(pkg, "0", worst_case=True) == []
    #: 1.0001 already lost: 3.9999 < 4.00 on the envelope
    bad = PKG.daily_headroom_failures(pkg, "-1.0001", worst_case=True)
    assert [b[1] for b in bad] == ["L5_PERSISTENT_ENVELOPE"]
    assert PKG.daily_headroom_failures(pkg, None, worst_case=True)


def test_cli_end_to_end(capsys):
    rc = PKG.main(ARGV + ["--day-realized-usd", "-0.2527"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["validation"]["ok"], out["validation"]
    rc = PKG.main(ARGV + ["--day-realized-usd", "-1.50"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 2
    assert any(f[0] == "daily_headroom" for f in out["validation"]["failures"])
    with pytest.raises(SystemExit):
        PKG.main(ARGV + ["--day-realized-usd", "0",
                         "--daily-loss-usd", "3.50"])


def test_stop_is_read_by_the_lane_verdict():
    halt = json.loads(build()["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    v = X.campaign_loss_verdict(halt, {}, T0 + dt.timedelta(seconds=1))
    assert v["ok"] and v["stop_consecutive_losses"] == 3
    assert D(v["room_usd"]) == D("2.00")
