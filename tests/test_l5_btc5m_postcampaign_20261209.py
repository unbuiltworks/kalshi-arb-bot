"""Regression tests reproducing btc5m-accum-20261209-1415z operational defects.

D1: recorder prerequisite (default OFF, fail closed when ON).
D2: approved-window-count exactness (24 approved, a stale env 12 bound).
"""
from __future__ import annotations

import datetime as dt
import inspect
import json
import os
import sys

import pytest

from src import l5_btc5m_recorder_gate as RG
from src import l5_live_authorization as AUTH

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import l5_btc5m_arming_package as PKG  # noqa: E402

M = "cpc-btc-updown-5m-2026-12-09-1515z"
NOW = 1_765_293_300.0


# ------------------------------------------------------------- D1 recorder
def test_gate_off_by_default_changes_nothing():
    assert RG.check(M, env={}) == {"ok": True, "gate": "OFF"}


def test_gate_on_without_url_fails_closed():
    r = RG.check(M, env={RG.GATE_ENV: "ON"})
    assert not r["ok"] and r["why"] == "URL_UNSET"


def test_gate_on_fetch_error_fails_closed():
    def boom(_):
        raise OSError("down")
    r = RG.check(M, env={RG.GATE_ENV: "ON", RG.URL_ENV: "http://x"}, fetch=boom)
    assert not r["ok"] and r["why"].startswith("FETCH_FAILED")


def test_market_absent_from_tape_is_refused():
    doc = {"markets": {"cpc-btc-updown-5m-2026-12-09-1510z": [{"t": NOW}]}}
    assert RG.evaluate(doc, M, NOW)["why"] == "MARKET_NOT_ON_TAPE"


def test_stale_tape_is_refused_and_fresh_passes():
    assert RG.evaluate({"markets": {M: [{"t": NOW - 121}]}}, M, NOW)["why"] == "TAPE_STALE"
    assert RG.evaluate({"markets": {M: [{"t": NOW - 5}]}}, M, NOW)["ok"]


def test_subscribed_only_is_not_fresh_for_btc5m():
    r = RG.evaluate({"markets": {}, "forced_window_subscribe": [M]}, M, NOW)
    assert not r["ok"] and r["why"] == "SUBSCRIBED_NO_LADDER_ROWS"


def test_per_market_summary_is_preferred():
    doc = {"kind": "recorder_freshness", "markets": {M: [{"t": NOW - 500}]},
           "per_market": {M: {"ladder_rows": 40, "last_ladder_age_s": 3.2}}}
    assert RG.evaluate(doc, M, NOW)["ok"]
    doc["per_market"][M] = {"ladder_rows": 0, "last_ladder_age_s": None}
    assert not RG.evaluate(doc, M, NOW)["ok"]
    doc["per_market"][M] = {"ladder_rows": 5, "last_ladder_age_s": 500}
    assert RG.evaluate(doc, M, NOW)["why"] == "TAPE_STALE"
    doc["per_market"][M] = {"ladder_rows": "x", "last_ladder_age_s": 1}
    assert RG.evaluate(doc, M, NOW)["why"] == "DOC_MALFORMED"


def test_falls_back_to_markets_rows_without_per_market():
    doc = {"markets": {M: [{"t": NOW - 2}]}, "per_market": {}}
    assert RG.evaluate(doc, M, NOW)["ok"]


def test_bearer_token_header_and_never_in_result():
    seen = {}

    def fetch(url, token=None):
        seen["token"] = token
        return {"per_market": {M: {"ladder_rows": 3, "last_ladder_age_s": 1}}}
    env = {RG.GATE_ENV: "ON", RG.URL_ENV: "http://r/freshness",
           RG.TOKEN_ENV: "s3cret"}
    r = RG.check(M, env=env, fetch=fetch, now=NOW)
    assert r["ok"] and seen["token"] == "s3cret"
    assert "s3cret" not in json.dumps(r)
    req = RG._request("http://r/freshness", "s3cret")
    assert req.get_header("Authorization") == "Bearer s3cret"
    assert RG._request("http://r/freshness", None).get_header("Authorization") is None


def test_http_503_is_fetch_failed():
    import urllib.error

    def fetch(url, token=None):
        raise urllib.error.HTTPError(url, 503, "stale", {}, None)
    r = RG.check(M, env={RG.GATE_ENV: "ON", RG.URL_ENV: "http://r"}, fetch=fetch)
    assert not r["ok"] and r["why"] == "FETCH_FAILED:HTTPError"


def test_horizon_env_can_only_tighten():
    assert RG._horizon({RG.HORIZON_ENV: "9999"}) == RG.DEFAULT_HORIZON_S
    assert RG._horizon({RG.HORIZON_ENV: "30"}) == 30.0


def test_malformed_doc_refused():
    assert not RG.evaluate("nope", M, NOW)["ok"]


def test_runner_checks_recorder_before_the_claim():
    from src import l5_btc5m_runner as R
    src = inspect.getsource(R.arm_through_boundary)
    assert src.index("RG.check(market") < src.index("AUTH.authorize_arming(")


# ------------------------------------------------------------- D2 windows
def test_stale_env_12_against_24_is_refused_when_exact(monkeypatch):
    monkeypatch.setenv(AUTH.MAX_WINDOWS_ENV, "12")
    monkeypatch.setenv(AUTH.WINDOW_BUDGET_EXACT_ENV, "ON")
    with pytest.raises(AUTH.ArmingRefusal) as e:
        AUTH.effective_window_budget(24)
    assert e.value.reason == "CAMPAIGN_WINDOW_BUDGET_MISMATCH"


def test_legacy_behaviour_unchanged_when_gate_off(monkeypatch):
    monkeypatch.setenv(AUTH.MAX_WINDOWS_ENV, "12")
    monkeypatch.delenv(AUTH.WINDOW_BUDGET_EXACT_ENV, raising=False)
    assert AUTH.effective_window_budget(24) == 12   # what happened 2026-12-09


def test_unset_env_defers_to_campaign(monkeypatch):
    monkeypatch.delenv(AUTH.MAX_WINDOWS_ENV, raising=False)
    monkeypatch.setenv(AUTH.WINDOW_BUDGET_EXACT_ENV, "ON")
    assert AUTH.effective_window_budget(24) == 24


def test_equal_env_passes(monkeypatch):
    monkeypatch.setenv(AUTH.MAX_WINDOWS_ENV, "24")
    monkeypatch.setenv(AUTH.WINDOW_BUDGET_EXACT_ENV, "ON")
    assert AUTH.effective_window_budget(24) == 24


def _pkg(n=24):
    t0 = dt.datetime(2026, 12, 10, 14, 15, tzinfo=dt.timezone.utc)
    return PKG.build(t0, "test-camp", "dep", t0 - dt.timedelta(minutes=10),
                     n=n, accumulation=True, loss_usd="0.2566")


def test_package_prints_exact_env_budget():
    p = _pkg()
    assert p["L5_LIVE_AUTH_MAX_WINDOWS"] == "24"
    assert p["L5_WINDOW_BUDGET_EXACT"] == "ON"
    assert PKG.window_count_failures(p, 24) == []


def test_package_fails_on_reported_stale_env():
    bad = PKG.window_count_failures(_pkg(), 24, live_env_max_windows="12")
    assert bad and bad[0][1] == "live_env"


def test_package_fails_if_any_count_disagrees():
    p = _pkg()
    a = json.loads(p["L5_CAMPAIGN_APPROVAL_BTC5M"])
    a["max_windows"] = 12
    p["L5_CAMPAIGN_APPROVAL_BTC5M"] = json.dumps(a)
    assert ("window_count", "approval.max_windows", "12 != approved 24") in \
        PKG.window_count_failures(p, 24)


def test_authorize_arming_uses_the_helper():
    assert "effective_window_budget(_cmw)" in inspect.getsource(AUTH.authorize_arming)


def test_maker_only_package_dynamic_on_taker_no():
    p = _pkg()
    assert p["L5_BTC5M_DYNAMIC_SIZING"] == "ON"
    assert p["L5_BTC5M_TAKER_COMPLETION"] == "NO"
    assert json.loads(p["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False


def test_selective_taker_package_is_separate_and_validates():
    t0 = dt.datetime(2026, 12, 10, 14, 15, tzinfo=dt.timezone.utc)
    iss = t0 - dt.timedelta(minutes=10)
    p = PKG.build(t0, "c", "dep", iss, n=24, accumulation=True,
                  selective_taker=True, loss_usd="0.2566")
    assert json.loads(p["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is True
    for k, v in PKG.TAKER_COMPLETION_VARS.items():
        assert p[k] == v
    assert PKG.validate(p, t0=t0, deployment="dep", issued=iss, n=24,
                        accumulation=True, selective_taker=True,
                        loss_usd="0.2566") == []
    # a maker-only validation of the taker package fails
    assert PKG.validate(p, t0=t0, deployment="dep", issued=iss, n=24,
                        accumulation=True, loss_usd="0.2566")



def test_loss_cap_is_required_and_sized_to_fresh_room():
    with pytest.raises(SystemExit):
        PKG.loss_limits(None)
    with pytest.raises(SystemExit):
        PKG.loss_limits("2.01")            # never above the approved ceiling
    assert PKG.loss_limits("0.2566") == ("0.2566", "0.20")
    assert PKG.loss_limits("0.15") == ("0.15", "0.15")
    p = _pkg()
    assert json.loads(p["L5_BTC5M_CAMPAIGN_LOSS_HALT"])["max_loss_usd"] == "0.2566"
    assert json.loads(p["L5_CAMPAIGN_APPROVAL_BTC5M"])["max_daily_loss_usd"] == "0.2566"


def test_cli_without_loss_fails(capsys):
    with pytest.raises(SystemExit):
        PKG.main(["--t0", "2030-01-07T15:05Z", "--issued", "2030-01-07T14:35Z",
                  "--campaign-id", "x", "--accumulation"])


def test_cli_emits_max_windows_equal_to_approved_count(capsys):
    rc = PKG.main(["--t0", "2030-01-07T15:05Z", "--issued", "2030-01-07T14:35Z",
                   "--campaign-id", "x", "--accumulation",
                   "--campaign-loss-usd", "0.2566",
                   #: required since b5f75e4ec; a fixture day with no loss
                   "--day-realized-usd", "0"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["validation"]["ok"]
    a = json.loads(out["variables"]["L5_CAMPAIGN_APPROVAL_BTC5M"])
    assert out["variables"]["L5_LIVE_AUTH_MAX_WINDOWS"] == str(a["max_windows"]) \
        == str(len(a["window_starts"])) == "24"
