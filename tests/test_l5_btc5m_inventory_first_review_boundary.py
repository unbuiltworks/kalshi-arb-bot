"""INDEPENDENT REVIEW of 273d77d44: the research-only boundary (Q2).

Deliberately WITHOUT tests/l5_btc5m_research_session: these run the
production start-up exactly as a lane would. Offline; scripted venue.
"""
import datetime as dt
import importlib.util
import json
import os

import pytest

from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from src import l5_btc5m_execution as X
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import l5_btc5m_admission_check as A

from tests import l5_btc5m_inventory_first_lane as LANE

HERE = os.path.dirname(os.path.abspath(__file__))
#: the patch tests' environment: no pre-send re-read, and (on the lane
#: fixture below) a two-sided opening and a taker: NOT a lane the mode runs on
ENV = {IF.ENV: "ON", WW.PARAMS_ENV: json.dumps({"phased": 2, "swing": .05}),
       "L5_BTC5M_STRADDLE_MAX_SIDE_USD": ".5"}
BAD = "INVENTORY_FIRST_INVALID"
BLOCK = "inventory_first:" + BAD + ":"


def test_q2_the_selector_is_promoted_and_refuses_by_its_own_name():
    """Was: listed in OPEN_EXPERIMENTS, refusal BTC5M_RESEARCH_ONLY. Now a
    first-class exact-value selector with its own named refusals."""
    assert IF.ENV not in X.OPEN_EXPERIMENTS
    assert X.OPEN_EXPERIMENTS[-1] == X.SIMPLE_RULES_ENV
    assert X.INVENTORY_FIRST_ENV == IF.ENV and X.INVENTORY_FIRST_INVALID == BAD


@pytest.mark.parametrize("val, why", [
    ("ON", "NO_PRESEND_REREAD"), ("on", "VALUE_NOT_EXACTLY_ON"),
    ("1", "VALUE_NOT_EXACTLY_ON"), ("OFF", "VALUE_NOT_EXACTLY_ON")])
def test_q2_readiness_and_the_runner_refuse_and_nothing_is_sent(
        tmp_path, monkeypatch, val, why):
    """Readiness names the blocker; the production Session start fails its
    preflight on it; the transport is never armed; every order the mode
    then proposes is refused TRANSPORT_NOT_ARMED by `_place` (exactly ON)
    or the mode is simply off (any other value)."""
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating,
                extra_env=dict(ENV, **{IF.ENV: val}))
    r = READY.evaluate(market=F.M0, now=F.T0 + dt.timedelta(seconds=1))
    assert BLOCK + why in r["blockers"] and not r["ready"]
    rep = sim.session.run()
    start = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_START"][0]
    assert start["preflight"] == "FAILED"
    assert "readiness:" + BLOCK + why in start["preflight_failed"]
    assert start["transport_armed"] is False
    assert sim.venue.sent == [] and rep["submitted"] == 0


def test_q2_a_lane_the_mode_runs_on_passes_readiness_and_arms(
        tmp_path, monkeypatch):
    """The promoted behaviour: the maker-only lane with the re-read has no
    blocker, the production start arms, and orders are sent."""
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=LANE.env())
    r = READY.evaluate(market=F.M0, now=F.T0 + dt.timedelta(seconds=1))
    assert not [b for b in r["blockers"] if "inventory_first" in b]
    sim.session.run()
    start = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_START"][0]
    assert start["preflight"] == "PASSED" and start["transport_armed"] is True
    assert sim.venue.sent and all(o["post_only"] is True
                                  for o in sim.venue.sent)


def test_q2_arm_through_boundary_refuses_by_name(tmp_path, monkeypatch):
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=ENV)
    with pytest.raises(RUN.AUTH.ArmingRefusal) as exc:
        RUN.arm_through_boundary(sim.session)
    assert exc.value.args[0] == BAD
    assert BAD + ":NO_PRESEND_REREAD" in str(vars(exc.value))


def test_q2_runtime_arm_names_the_refusal():
    src = open(os.path.join(HERE, "..", "src", "l5_btc5m_runtime_arm.py")).read()
    assert 'X.inventory_first_fault(env, arming=True)' in src
    assert 'return no("INVENTORY_FIRST", _iff)' in src


def _pkg_mod():
    spec = importlib.util.spec_from_file_location(
        "arming_pkg_review", os.path.join(HERE, "..", "scripts",
                                          "l5_btc5m_arming_package.py"))
    pkg_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pkg_mod)
    return pkg_mod


def test_q2_package_tool_refuses_a_conflicting_arm_set_by_name():
    """Was: any arm set carrying the switch was refused as research-only.
    Now the control package plus the bare selector is refused BY NAME (it
    holds settings the mode cannot run under), from either input."""
    pkg_mod = _pkg_mod()
    pkg, _arm = F.package()
    for where in ("pkg", "also"):
        with pytest.raises(ValueError, match=BAD + ":"):
            if where == "pkg":
                pkg_mod.arm_set(dict(pkg, **{IF.ENV: "ON"}), {})
            else:
                pkg_mod.arm_set(pkg, {IF.ENV: "ON"})
    bad = pkg_mod.stage_failures(dict(pkg, **{IF.ENV: "ON"}))
    assert [b for b in bad if b[0] == "inventory_first" and b[1] == IF.ENV
            and b[2].startswith(BAD + ":")]
    assert not [b for b in pkg_mod.stage_failures(pkg)
                if b[0] == "inventory_first"]


def test_q2_admission_harness_fails_a_lane_the_mode_refuses(tmp_path):
    """The control lane fixture plus the bare selector: every scenario run
    fails its preflight on the named blocker, with zero orders."""
    lane = A.load_lane(os.path.join(
        HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json"))
    name = sorted(A.SCENARIOS)[0]
    rep = A.simulate_admission(dict(lane, **{IF.ENV: "ON"}),
                               {name: A.SCENARIOS[name]}, workdir=str(tmp_path))
    run = rep["runs"][name]
    assert rep["ok"] is False and run["sent"] == 0
    assert run["preflight"] == "FAILED"
    assert [b for b in run["preflight_failed"]
            if b.startswith("readiness:" + BLOCK)]


def test_q2_effective_config_reports_the_selector_and_what_it_resolves():
    assert RUN.execution_resolution_doc({}) == {}
    on = RUN.execution_resolution_doc(dict(LANE.env(), **{
        "L5_BTC5M_WINWIN_SEED": "ON"}))["execution_resolved"]
    assert on[IF.ENV] is True
    doc = on["inventory_first"]
    assert doc["on"] is True and doc["fault"] is None
    assert (doc["complement_ceiling"], doc["seed_max_pair"],
            doc["completion_cap_max"], doc["lot_complement_ceiling"]) == (
        "0.98", "0.98", "0.98", None)
    assert (doc["retain_frac"], doc["late_from_s"], doc["complete_until_s"],
            doc["presend_reread"]) == ("0.5", "210", "295", True)
    for v in ("OFF", "on", "1"):          # set, not exactly ON: reported False
        got = RUN.execution_resolution_doc({IF.ENV: v})["execution_resolved"]
        assert got[IF.ENV] is False
        assert got["inventory_first"]["fault"] == BAD + ":VALUE_NOT_EXACTLY_ON"


def test_q6_frozen_lane_fixture_conflicts_with_the_mode():
    """The last lane fixture in the tree (base70, 2026-12-18) has the
    two-sided opening and the Win-Win opening taker ON: on that lane the
    selector is refused by name and the proposer proposes nothing."""
    lane = A.load_lane(os.path.join(
        HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json"))
    cfg = WW.config(lane)
    assert WW.two_sided(cfg) and lane[X.WW_OPEN_TAKER_ENV] == "ON"
    assert X.inventory_first_fault(dict(lane, **{IF.ENV: "ON"})) == \
        BAD + ":TWO_SIDED_OPEN"
    assert not IF.propose(
        qty={s: 0 for s in WW.SIDES}, cost={s: 0 for s in WW.SIDES},
        pending=[], fills=[], book={"bid": ".49", "ask": ".51"},
        t_in_window_s=10, cfg=cfg, cap_usd=None, limits={})[0]
