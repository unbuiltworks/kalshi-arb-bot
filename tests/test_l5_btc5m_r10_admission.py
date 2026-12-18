"""R10 ADMISSION: the proposed configuration must be able to EXECUTE the strategy, not merely arm.

16:00Z 2026-12-18: base70 (OPEN_QTY 1, campaign cap 0.70) armed and every opening was refused
OPEN_PAIR_OR_SKIP:SET_PRECHECK:SHARED_RESERVATION (gross 0.90 vs cap 0.70). These tests drive the production
Session + executor + Win-Win seed (tests/l5_btc5m_admission_check) with the lane variable set (fixture copy,
nonces neutralized) on a simulated venue and a fake account (conservative headroom 0.7604, venue 20.7)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json")
SCRIPT = os.path.join(HERE, "..", "scripts", "l5_btc5m_admission_preflight.py")
LANE = A.load_lane(FIXTURE)
_CACHE = {}


def report(key):
    if key not in _CACHE:
        env = {"base70": LANE, "r10_05": A.proposed(LANE, "0.5"),
               "r10_05_scaled": A.proposed(LANE, "0.5", scaled=True),
               "r10_1_scaled": A.proposed(LANE, "1", scaled=True)}[key]
        _CACHE[key] = A.simulate_admission(env)
    return _CACHE[key]


def test_proposals_raise_no_limit():
    for kw in ({}, {"scaled": True}):
        for q in ("0.5", "1"):
            e = A.proposed(LANE, q, **kw)
            assert A.limits_not_raised(LANE, e) == []
            assert A.campaign_cap(e) == D("0.70")
            assert e["L5_BTC5M_WHOLE_POSITION_REBALANCE"] == "ON"
            assert e["L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME"] == "ON"
            assert e["L5_BTC5M_TAKER_COMPLETION"] == "NO"


def test_base70_reproduces_the_1600z_refusal():
    r = report("base70")
    assert not r["ok"] and r["capabilities"]["a_open"] == "FAIL"
    for run in r["runs"].values():
        assert run["preflight"] == "PASSED" and run["sent"] == 0
        assert set(run["refusals"]) == {"OPEN_PAIR_OR_SKIP:SET_PRECHECK:SHARED_RESERVATION"}


def test_open_qty_05_alone_opens_but_cannot_recover_a_stranded_leg():
    """Gross reservation vs the 0.70 campaign room: the opening fits, the taker recovery (filled leg + the
    resting leg it replaces + the cross, all gross) does not; accumulation is clipped on reservation."""
    r = report("r10_05")
    assert r["capabilities"]["a_open"] == "PASS"
    assert r["capabilities"]["b_stranded_recovery"] == "FAIL"
    assert "SHARED_RESERVATION_REFUSALS" in r["failures"] and not r["ok"]
    assert any("SHARED_RESERVATION_ROOM" in k for k in r["runs"]["stranded_mild"]["recovery_outcomes"])


@pytest.mark.parametrize("key", ["r10_05_scaled", "r10_1_scaled"])
def test_size_scaled_proposal_executes_every_capability(key):
    r = report(key)
    assert r["ok"], r["failures"]
    assert all(v == "PASS" for v in r["capabilities"].values())
    assert r["reservation_refusals"] == {}
    for run in r["runs"].values():
        assert run["maker_only"]
        assert run["reconcile"]["qty_match"]


def test_campaign_cap_above_conservative_headroom_fails():
    r = A.simulate_admission(A.proposed(LANE, "0.5", scaled=True), {"reversals": A.SCENARIOS["reversals"]},
                             conservative_headroom="0.65")
    assert "CAMPAIGN_CAP_EXCEEDS_CONSERVATIVE_HEADROOM" in r["failures"]


def test_preflight_script_exit_codes(tmp_path):
    run = lambda *a: subprocess.run([sys.executable, SCRIPT, FIXTURE, "--conservative-headroom", "0.7604"]
                                    + list(a), capture_output=True, text=True)
    assert run().returncode == 1
    assert run("--propose-open-qty", "0.5").returncode == 1
    out = tmp_path / "p.json"
    ok = run("--propose-open-qty", "0.5", "--scaled", "--write-proposed", str(out))
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "ADMISSION_PREFLIGHT=PASS" in ok.stdout
    assert json.load(open(out))["L5_BTC5M_OPEN_QTY"] == "0.5"
