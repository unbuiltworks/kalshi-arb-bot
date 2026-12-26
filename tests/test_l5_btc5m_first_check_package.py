"""Offline first-check document propagation and retirement. Only synthetic inputs."""
import json
import os

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_5m_fleet as fleet
from src import l5_btc5m_execution as X
from src import l5_btc5m_runtime_arm as runtime
from src import l5_btc5m_stage_limits as stage
from src import l5_campaign_approval as approval
from tests import l5_btc5m_admission_check as admission
from tests.test_l5_btc5m_cycle_admission import ARGS, _package
from tests.test_l5_btc5m_first_check import FIRST
from tests.test_l5_btc5m_position_cycle_package import CYCLE

DIRECT = approval.APPROVAL_ENV
LANE = "L5_CAMPAIGN_APPROVAL_BTC5M"


def test_first_check_one_approval_for_direct_runner_and_fleet(monkeypatch):
    package = _package(FIRST)
    assert package["validation"] == {"ok": True, "failures": []}
    env = dict(package["arm_set"])
    raw = env[LANE]
    assert package["variables"][DIRECT] == package["variables"][LANE] == raw == env[DIRECT]
    grant = json.loads(raw)
    assert grant[X.FIRST_CHECK_FIELD] == X.FIRST_CHECK_POLICY
    assert grant["release_sha"] == "0" * 40
    assert len(grant["window_starts"]) == grant["max_windows"] == 3

    # Use only a disarmed synthetic staging environment. Fleet maps the
    # same document and must preserve every first-check setting.
    runtime.disarm_overlay(env)
    for key in list(os.environ):
        if key.startswith(("PMUS_", "L5_")):
            monkeypatch.delenv(key)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    child = fleet.child_env("BTC5M", "/offline", ["BTC5M"])
    assert all(child.get(k) == v for k, v in env.items())
    for effective in (env, child):
        assert runtime.env_disarmed(effective)
        assert runtime.approval_fields(effective) == {
            "nonce": grant["nonce"], "release_sha": grant["release_sha"]}
        assert X.position_cycle_fault(effective, arming=True) is None
        assert not X.blocked_open_experiments(effective)


@pytest.mark.parametrize("key", [DIRECT, LANE])
@pytest.mark.parametrize("missing", [True, False])
def test_bad_approval_rejected_before_fixture_replacement(key, missing):
    env = _package(FIRST)["arm_set"]
    if missing:
        del env[key]
    else:
        doc = json.loads(env[key])
        doc["nonce"] = "synthetic-mismatch"
        env[key] = json.dumps(doc)
    for arming in (False, True):
        assert X.position_cycle_fault(env, arming=arming)
    result = admission.simulate_admission(env, scenarios={"stranded_mild": admission.SCENARIOS["stranded_mild"]})
    run = result["runs"]["stranded_mild"]
    assert not result["ok"] and run["preflight"] == "FAILED" and run["sent"] == 0
    assert run["preflight_failed"] == ["FIRST_CHECK_APPROVAL_MISMATCH"]


def _disarmed(package):
    return dict(package["arm_set"], **package["closeout_set"],
                RAILWAY_SERVICE_NAME="l5-btc5m-live", L5_DEPLOYMENT_ID="offline",
                RAILWAY_GIT_COMMIT_SHA="0" * 40, L5_5M_FLEET="BTC5M")


def test_first_check_closeout_leaves_no_grant_or_pin():
    package = _package(FIRST)
    assert package["closeout_set"] == P.closeout_set()
    env = _disarmed(package)
    assert runtime.env_disarmed(env)
    assert env["L5_SHADOW_ONLY"] == "1" and env["L5_SUBMIT_PAUSE"] and not env["PMUS_Q1_ARM"]
    assert X.first_check_pinned(env)
    env.update(P.first_check_retirement(package, env, reconciled=True))
    assert not X.first_check_pinned(env)
    assert runtime.approval_fields(env) == {"nonce": None, "release_sha": None}
    assert X.position_cycle_fault(env, arming=True) is None
    for key in (*stage.AUTHORIZING_DOCS, DIRECT, X.POSITION_CYCLE_ENV,
                X.RESV_GROSS_LOSS_SPLIT_ENV, X.WW_OPEN_TAKER_ENV,
                "L5_BTC5M_CAMPAIGN", "L5_BTC5M_ACCUMULATION", "L5_BTC5M_ACCUMULATION_DOC_SHA256"):
        assert env[key] == ""


@pytest.mark.parametrize("key", [*stage.AUTHORIZING_DOCS, DIRECT, "L5_BTC5M_ACCUMULATION_DOC_SHA256"])
def test_first_check_refuses_shared_document_replacement_and_retirement(key):
    package = _package(FIRST)
    foreign = {key: "different-campaign"}
    for first, second in ((foreign, package["arm_set"]), (package["arm_set"], foreign)):
        with pytest.raises(ValueError, match="GRANT_CONFLICT"):
            P.arm_set(first, second)
    env = {**_disarmed(package), **foreign}
    with pytest.raises(ValueError, match="GRANT_CONFLICT"):
        P.first_check_retirement(package, env, reconciled=True)
    assert env[key] == "different-campaign"


@pytest.mark.parametrize("bad", [
    {"L5_5M_FLEET": "BTC5M,ETH5M"}, {"L5_5M_STRATEGY": "ETH5M"},
    {"L5_CAMPAIGN_APPROVAL_SOL5M": "foreign"}, {"RAILWAY_SERVICE_NAME": "other"},
    {"L5_DEPLOYMENT_ID": "other"}, {"RAILWAY_GIT_COMMIT_SHA": "1" * 40},
    {"L5_BTC5M_LIVE": "ARMED_BY_OWNER"}, {"L5_SHADOW_ONLY": "0"},
    {"PMUS_Q1_ARM": "other"}, {"L5_SUBMIT_PAUSE": ""},
])
def test_retirement_refuses_unknown_shared_target_or_incomplete_disarm(bad):
    package = _package(FIRST)
    env = {**_disarmed(package), **bad}
    with pytest.raises(ValueError):
        P.first_check_retirement(package, env, reconciled=True)


def test_first_check_retirement_requires_explicit_reconciliation():
    package = _package(FIRST)
    for reconciled in (False, "true", 1, None):
        with pytest.raises(ValueError, match="RECONCILE"):
            P.first_check_retirement(package, _disarmed(package), reconciled=reconciled)


@pytest.mark.parametrize("key,value", [
    ("L5_5M_FLEET", "BTC5M,ETH5M"), ("L5_5M_STRATEGY", "SOL5M"),
    ("L5_CAMPAIGN_APPROVAL_XRP5M", "other"),
])
def test_first_check_merge_cannot_hide_foreign_scope(key, value):
    env = _package(FIRST)["arm_set"]
    with pytest.raises(ValueError, match="SHARED_SERVICE"):
        P.arm_set(dict(env, **{key: value}), {key: ""})


def test_first_check_grants_pin_cycle_terms():
    """REWRITTEN (owner: existing timing 210/295 and exactly four orders; the
    260/270 timing and the 8-order alternative are removed)."""
    env = _package(FIRST)["arm_set"]
    for key in X.FIRST_CHECK_DOCS:
        assert json.loads(env[key])["btc5m_position_cycle"] == {
            "last_add_s": 210, "late_from_s": 210, "complete_until_s": 295,
            "orders_per_window": 4}
    for arming in (True, False):
        assert X.position_cycle_fault(env, arming=arming) is None
        assert X.position_cycle_fault(dict(env, **{X.WINDOW_ORDER_CAP_ENV: "8"}),
                                      arming=arming) == X.POSITION_CYCLE_INVALID + ":BOUND"
    flags = list(FIRST)
    flags[flags.index("--orders-per-window") + 1] = "8"
    with pytest.raises(SystemExit, match="NEEDS:--orders-per-window 4"):
        _package(flags)


@pytest.mark.parametrize("key", X.FIRST_CHECK_DOCS)
@pytest.mark.parametrize("bad", [
    None, {"last_add_s": 211}, {"last_add_s": 260}, {"late_from_s": 260}, {"late_from_s": 270},
    {"complete_until_s": 270}, {"complete_until_s": 296},
    {"orders_per_window": 8}, {"orders_per_window": 4.0}, {"orders_per_window": "4"},
    {"additional": 1},
])
def test_first_check_unsafe_grant_terms_rejected_at_arm_and_step(key, bad):
    env = _package(FIRST)["arm_set"]
    doc = json.loads(env[key])
    if bad is None:
        doc.pop("btc5m_position_cycle")
    else:
        doc["btc5m_position_cycle"].update(bad)
    env[key] = json.dumps(doc)
    env[DIRECT] = env[LANE]
    for arming in (True, False):
        assert X.position_cycle_fault(env, arming=arming) == X.POSITION_CYCLE_INVALID + ":FIRST_CHECK_BOUNDS"


@pytest.mark.parametrize("args", [ARGS, CYCLE])
def test_other_profiles_keep_existing_fleet_contract(args):
    package = _package(args)
    assert DIRECT not in package["variables"] and DIRECT not in package["arm_set"]
    assert LANE in package["arm_set"]
    assert all("btc5m_position_cycle" not in json.loads(package["arm_set"][k]) for k in X.FIRST_CHECK_DOCS)
    assert not X.first_check_pinned(package["arm_set"])
    assert not set(package["closeout_set"]).intersection((*stage.AUTHORIZING_DOCS, DIRECT))
