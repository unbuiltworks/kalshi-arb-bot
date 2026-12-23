"""Live package and arm boundaries. No research-session fixture here."""
import datetime as dt
import json

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_runtime_arm as RT
from tests import test_l5_btc5m_winwin_live_fix2 as F


def package(maker):
    t = dt.datetime(2030, 1, 2, 19, tzinfo=dt.timezone.utc)
    kw = dict(t0=t, issued=t-dt.timedelta(hours=1), deployment="offline",
              loss_usd="0.2566", maker_only=maker)
    pkg = P.build(campaign_id="offline", **kw)
    assert P.validate(pkg, **kw) == []
    return pkg, kw


def test_coverage():
    assert set(X.OPEN_EXPERIMENTS) >= {
        "L5_BTC5M_OPEN_REBOUND", "L5_BTC5M_OPEN_CANCEL_RECONCILE",
        "L5_BTC5M_OPEN_FEE_ROOM", "L5_BTC5M_WW_RUNG_EDGE", "L5_BTC5M_OPEN_FEE_FIT",
        WW.INCREMENTAL_REPAIR_ENV, WW.POSITION_BUILD_ENV}


@pytest.mark.parametrize("key", X.OPEN_EXPERIMENTS)
@pytest.mark.parametrize("maker", [True, False])
def test_reject_package_and_extra_settings(key, maker):
    pkg, kw = package(maker)
    bad = dict(pkg, **{key: "ON"})
    assert ("open_experiment", key, X.EXPERIMENT_REFUSAL) in P.validate(bad, **kw)
    for raw, extra in [(bad, {}), (bad, {key: "OFF"}), (pkg, {key: "ON"})]:
        with pytest.raises(ValueError, match=key):
            P.arm_set(raw, extra)
    assert bad[key] == "ON" and key not in pkg


@pytest.mark.parametrize("v", ["on", " ON", "ON ", "YES", "0", "1", "off", " ", None, 1, False])
def test_malformed_is_not_a_disable(v):
    for key in (X.OPEN_FEE_FIT_ENV, WW.POSITION_BUILD_ENV, WW.INCREMENTAL_REPAIR_ENV):
        assert X.blocked_open_experiments({key: v}) == (key,)
        with pytest.raises(ValueError, match=key):
            P.arm_set({}, {key: v})


@pytest.mark.parametrize("v", ["", "OFF"])
def test_disabled_is_harmless(v):
    pkg, kw = package(True)
    off = dict.fromkeys(X.OPEN_EXPERIMENTS, v)
    assert P.validate({**pkg, **off}, **kw) == []
    assert P.arm_set(pkg, off) == {**P.arm_set(pkg, {}), **off}
    assert RT.Harness(RT.base_env(**off)).run()["armed"]


@pytest.mark.parametrize("key", X.OPEN_EXPERIMENTS)
def test_readiness_and_preclaim_refuse(tmp_path, monkeypatch, key):
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating)
    now = F.T0 + dt.timedelta(seconds=1)
    assert READY.evaluate(market=F.M0, now=now)["ready"]
    monkeypatch.setenv(key, "ON")
    blocker = "open_experiment:" + X.EXPERIMENT_REFUSAL + ":" + key
    result = sim.session.start()
    assert result["preflight"] == "FAILED" and not result["transport_armed"]
    assert blocker in result["readiness_blockers"]
    monkeypatch.setattr(RUN.AUTH, "authorize_arming", lambda **kw: pytest.fail("claimed"))
    with pytest.raises(RUN.AUTH.ArmingRefusal) as exc:
        RUN.arm_through_boundary(sim.session)
    assert exc.value.reason == X.EXPERIMENT_REFUSAL and key in exc.value.detail["keys"]
    assert not sim.venue.armed and not sim.venue.sent


@pytest.mark.parametrize("key", X.OPEN_EXPERIMENTS)
def test_runtime_refuses_before_overlay(key):
    env = RT.base_env(**{key: "ON"})
    original = dict(env)
    h = RT.Harness(env)
    res = h.run()
    assert not res["armed"] and res["reason"] == X.EXPERIMENT_REFUSAL
    assert res["keys"] == [key] and not h.calls and not h.writes
    assert env == original
    RT.R.disarm_overlay(env)
    assert RT.disarmed(env)


def test_effective_mapping_reports_names_only(monkeypatch):
    monkeypatch.setenv(X.OPEN_FEE_FIT_ENV, "ON")
    env = {k: "BAD_TEST_SETTING" for k in X.OPEN_EXPERIMENTS}
    r = READY.evaluate(market=F.M0, now=F.T0, env=env)
    assert not r["ready"] and "BAD_TEST_SETTING" not in json.dumps(r, default=str)
    assert [g["env"] for g in r["gates"] if g["gate"] == "open_experiment"] == list(X.OPEN_EXPERIMENTS)
    clean = READY.evaluate(market=F.M0, now=F.T0, env={})
    assert not any("open_experiment" in b for b in clean["blockers"])
    assert not clean["ready"]  # independent authorization gates still block


def test_short_staged_set_reports_experiments_and_limit_errors(monkeypatch):
    stage = dict(stage="0.5x3", contracts="0.50", windows="3", scaling="OPEN_QTY",
                 exposure_usd="1.00", side_usd="1.00", campaign_loss_usd="0.50",
                 daily_loss_usd="4", window_loss_usd="0.50", unmatched_usd="0.40",
                 taker_allowance_usd="0.04", taker_allowance_per_contract_usd="0.08")
    monkeypatch.setattr(P, "STAGE_TABLE", stage)
    t = dt.datetime(2030, 1, 1, 12, tzinfo=dt.timezone.utc)
    kw = dict(t0=t, issued=t-dt.timedelta(minutes=10), deployment="offline", n=3,
              accumulation=True, loss_usd="0.50", maker_only=True,
              window_loss_usd="0.50", exposure_usd="1.00", daily_loss_usd="4",
              stop_k="3", stop_usd="0.15")
    pkg = P.build(campaign_id="offline", accumulation_all=True, dynamic_accum=True,
                  open_qty="0.50", window_loss_usd_all="0.50", unmatched_usd="0.40",
                  release_sha="0"*40, hard_expiry=t+dt.timedelta(minutes=15), **kw)
    assert not P.validate(pkg, **kw)
    for key in X.OPEN_EXPERIMENTS:
        merged = {**P.arm_set(pkg, {}), key: "ON"}
        row = ("open_experiment", key, X.EXPERIMENT_REFUSAL)
        assert row in P.validate(merged, **kw)
        assert row in P.stage_failures(merged)
    pkg.update(dict.fromkeys(X.OPEN_EXPERIMENTS, "ON"))
    pkg[X.STRADDLE_MAX_SIDE_USD_ENV] = "1.20"
    bad = P.validate(pkg, **kw)
    assert any(k == X.STRADDLE_MAX_SIDE_USD_ENV for _, k, _ in bad)
    assert [k for gate, k, _ in bad if gate == "open_experiment"] == list(X.OPEN_EXPERIMENTS)
