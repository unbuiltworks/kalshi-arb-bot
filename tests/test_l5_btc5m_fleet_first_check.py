"""Verify both first-check grants survive fleet translation into admission."""
import json
import os

import pytest

from src import l5_5m_fleet as fleet
from src import l5_btc5m_execution as X
from src import l5_btc5m_runtime_arm as runtime
from tests import l5_btc5m_admission_check as admission
from tests.test_l5_btc5m_first_check import first_check_env

DIRECT = "L5_CAMPAIGN_APPROVAL"
LANE = DIRECT + "_BTC5M"


def child(monkeypatch, env, asset="BTC5M"):
    with monkeypatch.context() as mp:
        for k in list(os.environ):
            if k.startswith(("L5_", "PMUS_")):
                mp.delenv(k)
        for k, value in env.items():
            mp.setenv(k, value)
        before = dict(os.environ)
        result = fleet.child_env(asset, "/offline", ["BTC5M", "ETH5M"])
        assert dict(os.environ) == before
        return result


def corrupt(env, key, fault):
    if fault == "missing":
        del env[key]
    elif fault == "blank":
        env[key] = ""
    elif fault == "malformed":
        env[key] = "{"
    elif fault == "format":
        env[key] += " "
    else:
        doc = json.loads(env[key])
        doc[fault] = "a" * 40 if fault == "release_sha" else "other"
        env[key] = json.dumps(doc)


@pytest.mark.parametrize("key", [DIRECT, LANE])
@pytest.mark.parametrize("fault", ["missing", "blank", "nonce", "release_sha", "malformed", "format"])
def test_fleet_cannot_hide_bad_grant(monkeypatch, key, fault):
    env = first_check_env()
    runtime.disarm_overlay(env)
    corrupt(env, key, fault)
    effective = child(monkeypatch, env)
    assert runtime.env_disarmed(effective)
    for arming in (True, False):
        assert X.position_cycle_fault(env, arming=arming).endswith("FIRST_CHECK_APPROVAL_MISMATCH")
        assert X.position_cycle_fault(effective, arming=arming) == X.position_cycle_fault(env, arming=arming)
    assert effective.get(DIRECT) == env.get(DIRECT)


@pytest.mark.parametrize("field", [X.FIRST_CHECK_FIELD, X.CYCLE_BOUNDS_FIELD])
@pytest.mark.parametrize("style", ["literal", "escaped", "truncated"])
def test_fleet_never_erases_detached_pin(monkeypatch, field, style):
    doc = json.dumps({field: True})
    if style == "escaped":
        doc = doc.replace("btc5m", r"\u0062tc5m")
    elif style == "truncated":
        doc = doc[:-1]
    env = {DIRECT: doc, LANE: '{"nonce":"legacy"}'}
    effective = child(monkeypatch, env)
    assert X.position_cycle_requested(effective)
    assert X.position_cycle_fault(effective, arming=True).endswith("FIRST_CHECK_DOCUMENT")


@pytest.mark.parametrize("key", [DIRECT, LANE])
def test_missing_alias_blocks_session_before_opening(monkeypatch, key, tmp_path):
    env = first_check_env()
    del env[key]
    effective = child(monkeypatch, env)
    run = admission.run_scenario(effective, "stranded_mild", admission.SCENARIOS["stranded_mild"],
                                 conservative=1, venue=10, workdir=str(tmp_path))
    assert run["preflight"] == "FAILED" and run["sent"] == 0
    assert run["preflight_failed"] == ["FIRST_CHECK_APPROVAL_MISMATCH"]


def test_matching_grants_and_other_lane(monkeypatch):
    env = first_check_env()
    env[DIRECT + "_ETH5M"] = "separate"
    result = child(monkeypatch, env)
    assert result[DIRECT] == env[LANE] == result[LANE]
    assert X.position_cycle_fault(result, arming=True) is None
    assert child(monkeypatch, env, "ETH5M")[DIRECT] == "separate"


@pytest.mark.parametrize("old", [None, "old", "not json", '{"note":"btc5m_position_cycle"}'])
def test_unpinned_fleet_still_maps_legacy_grant(monkeypatch, old):
    env = {LANE: "legacy"}
    if old is not None:
        env[DIRECT] = old
    assert child(monkeypatch, env)[DIRECT] == "legacy"


def test_cycle_documents_are_the_same_in_fleet_and_executor():
    from src import l5_btc5m_stage_limits as stage
    assert X.FIRST_CHECK_DOCS == stage.FIRST_CHECK_DOCS
    assert X.FIRST_CHECK_FIELD == stage.FIRST_CHECK_FIELD
    assert X.CYCLE_BOUNDS_FIELD == stage.CYCLE_BOUNDS_FIELD
