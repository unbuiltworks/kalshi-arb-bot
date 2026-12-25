"""L5_BTC5M_INVENTORY_FIRST as a first-class, exact-value selector.

Offline. These are the replacements for the cases the selector had in the
research-only policy tests (tests/test_l5_btc5m_experiment_policy.py is
parametrised over X.OPEN_EXPERIMENTS; the selector left that list, so its
cases there no longer exist):

  test_reject_package_and_extra_settings[selector-*]  ->  test_package_*
  test_readiness_and_preclaim_refuse[selector]        ->  test_readiness_*
  test_runtime_refuses_before_overlay[selector]       ->  test_runtime_*
  test_short_staged_set_reports_experiments_...       ->  test_package_*
  test_effective_mapping_reports_names_only           ->  test_effective_*

Promotion makes the selector ARMABLE IN CODE. It arms nothing: every
arming point still needs the owner's documents, and live use needs the
owner's explicit approval for an exact SHA.
"""
import contextlib
import datetime as dt
import io
import json

import pytest

from scripts import l5_btc5m_admission_preflight as PRE
from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import l5_btc5m_inventory_first_lane as LANE
from tests import test_l5_btc5m_inventory_first_review_mechanism as M
from tests import test_l5_btc5m_package_inventory_first as TP
from tests import test_l5_btc5m_runtime_arm as RT
from tests import test_l5_btc5m_winwin_live_fix2 as F

BAD = X.INVENTORY_FIRST_INVALID
D = M.D


@pytest.fixture(autouse=True)
def _no_stage_left_selected():
    P.set_stage(None)
    yield
    P.set_stage(None)


def _full():
    _pkg, arm = F.package()
    return dict(arm, **LANE.env())


# ------------------------------------------------------------------ exact value

def test_the_selector_is_not_a_research_only_key_and_simple_rules_is_last():
    assert IF.ENV == X.INVENTORY_FIRST_ENV == PRE.INVENTORY_FIRST_SELECTOR == IFA.SELECTOR
    assert IF.ENV not in X.OPEN_EXPERIMENTS
    assert X.OPEN_EXPERIMENTS[-1] == X.SIMPLE_RULES_ENV
    assert X.blocked_open_experiments({IF.ENV: "ON"}) == ()


@pytest.mark.parametrize("v", ["on", " ON", "ON ", "YES", "0", "1", "off", "OFF", " ", "TRUE"])
def test_any_value_but_exactly_on_is_refused_and_never_enables(v):
    env = dict(_full(), **{IF.ENV: v})
    assert X.inventory_first_fault(env) == BAD + ":VALUE_NOT_EXACTLY_ON"
    assert X.inventory_first_on(env) is False
    r = READY.evaluate(market=F.M0, now=F.T0, env=env)
    assert "inventory_first:" + BAD + ":VALUE_NOT_EXACTLY_ON" in r["blockers"]
    with pytest.raises(ValueError, match=BAD + ":VALUE_NOT_EXACTLY_ON"):
        P.arm_set({}, env)


@pytest.mark.parametrize("env", [{}, {IF.ENV: ""}])
def test_absent_or_empty_is_off_and_no_fault(env):
    assert X.inventory_first_fault(env) is None and not X.inventory_first_on(env)
    r = READY.evaluate(market=F.M0, now=F.T0, env=env)
    assert not any("inventory_first" in b for b in r["blockers"])
    assert not [g for g in r["gates"] if g["gate"] == "inventory_first"]


# ------------------------------------------------------------------ every arming point, by name

@pytest.mark.parametrize("extra, name", M.CONFLICTS, ids=[c[1].split(":")[-1] for c in M.CONFLICTS])
def test_readiness_names_every_conflict(extra, name):
    env = dict(_full(), **extra)
    r = READY.evaluate(market=F.M0, now=F.T0, env=env)
    assert "inventory_first:" + BAD + ":" + name in r["blockers"] and not r["ready"]
    row = [g for g in r["gates"] if g["gate"] == "inventory_first"]
    assert len(row) == 1 and row[0]["env"] == IF.ENV and row[0]["ok"] is False


def test_readiness_and_preclaim_refuse_a_conflict(tmp_path, monkeypatch):
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=LANE.env())
    now = F.T0 + dt.timedelta(seconds=1)
    assert READY.evaluate(market=F.M0, now=now)["ready"]
    monkeypatch.setenv(X.WW_OPEN_TAKER_ENV, "ON")
    blocker = "inventory_first:" + BAD + ":WW_OPEN_TAKER"
    result = sim.session.start()
    assert result["preflight"] == "FAILED" and not result["transport_armed"]
    assert blocker in result["readiness_blockers"]
    monkeypatch.setattr(RUN.AUTH, "authorize_arming", lambda **kw: pytest.fail("claimed"))
    with pytest.raises(RUN.AUTH.ArmingRefusal) as exc:
        RUN.arm_through_boundary(sim.session)
    assert exc.value.reason == BAD
    assert exc.value.detail == {"fault": BAD + ":WW_OPEN_TAKER"}
    assert not sim.venue.armed and not sim.venue.sent


def test_the_envelope_taker_grant_is_refused_at_every_arming_point(tmp_path, monkeypatch):
    _pkg, arm = F.package()
    grant = json.dumps(dict(json.loads(arm[LANE.ENVELOPE]), taker_allowed=True))
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=LANE.env(**{LANE.ENVELOPE: grant}))
    name = BAD + ":TAKER_ALLOWED_IN_ENVELOPE"
    r = READY.evaluate(market=F.M0, now=F.T0 + dt.timedelta(seconds=1))
    assert "inventory_first:" + name in r["blockers"]
    with pytest.raises(RUN.AUTH.ArmingRefusal) as exc:
        RUN.arm_through_boundary(sim.session)
    assert exc.value.detail == {"fault": name}
    assert sim.session.run()["submitted"] == 0 and not sim.venue.sent


def _runtime_env(**over):
    env = RT.base_env(**{k: v for k, v in _full().items()
                         if k in (IF.ENV, "L5_BTC5M_WINWIN_SEED", WW.PARAMS_ENV,
                                  "L5_BTC5M_PRESEND_BOOK_REFRESH", LANE.ENVELOPE,
                                  X.WINDOW_ORDER_CAP_ENV,
                                  "L5_BTC5M_TAKER_COMPLETION")})
    env.update(over)
    return env


def test_runtime_arm_refuses_a_conflict_before_the_overlay_and_arms_a_clean_set():
    assert X.inventory_first_fault(_runtime_env(), arming=True) is None
    assert RT.Harness(_runtime_env()).run()["armed"]
    for extra, name in M.CONFLICTS + [({IF.ENV: "on"}, "VALUE_NOT_EXACTLY_ON")]:
        env = _runtime_env(**extra)
        original = dict(env)
        h = RT.Harness(env)
        res = h.run()
        assert not res["armed"]
        if X.SIMPLE_RULES_ENV in extra:       # still research-only: that refusal comes first
            assert (res["stage"], res["reason"]) == ("OPEN_EXPERIMENT", X.EXPERIMENT_REFUSAL)
        else:
            assert res["stage"] == "INVENTORY_FIRST"
            assert res["reason"] == BAD + ":" + name, name
        assert not h.calls and not h.writes and env == original
        RT.R.disarm_overlay(env)
        assert RT.disarmed(env)
    doc = json.loads(_runtime_env()[LANE.ENVELOPE])
    res = RT.Harness(_runtime_env(**{LANE.ENVELOPE: json.dumps(dict(doc, taker_allowed=True))})).run()
    assert res["reason"] == BAD + ":TAKER_ALLOWED_IN_ENVELOPE"


def _mode(capsys):
    rc = P.main(list(TP.MODE))
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    return out


def test_package_validation_and_arm_set_refuse_a_conflicting_set_by_name(capsys):
    out = _mode(capsys)
    arm = out["arm_set"]
    P.set_stage(P.SMALL_STAGE, 3, taker_allowance=False)
    assert not [b for b in P.stage_failures(arm) if b[0] in ("inventory_first", "open_experiment")]
    for extra, name in M.CONFLICTS:
        bad = dict(arm, **extra)
        assert ("inventory_first", IF.ENV, BAD + ":" + name) in P.stage_failures(bad), name
        for raw, also in [(bad, {}), (arm, extra)]:
            with pytest.raises(ValueError) as exc:
                P.arm_set(raw, also)
            assert str(exc.value) == BAD + ":" + name
    assert ("stage", X.WW_OPEN_TAKER_LOSS_ENV, "NO_TAKER_ALLOWANCE_IN_STAGE") in P.stage_failures(
        dict(arm, **{X.WW_OPEN_TAKER_ENV: "ON"}))
    #: the selector itself is no longer a reason to refuse a set
    assert P.arm_set(arm, {})[IF.ENV] == "ON"


def test_effective_config_reports_the_selector_and_names_only(capsys):
    arm = _mode(capsys)["arm_set"]
    got = RUN.execution_resolution_doc(arm)["execution_resolved"]
    assert got[IF.ENV] is True
    doc = got["inventory_first"]
    assert doc["on"] is True and doc["fault"] is None and doc["arming_fault"] is None
    assert doc["not_honoured"] == []
    bad = dict(arm, L5_BTC5M_WW_CHEAP_LADDER="BAD_TEST_SETTING")
    doc = RUN.execution_resolution_doc(bad)["execution_resolved"]["inventory_first"]
    assert doc["not_honoured"] == ["L5_BTC5M_WW_CHEAP_LADDER"]
    assert doc["fault"] == BAD + ":NOT_HONOURED:L5_BTC5M_WW_CHEAP_LADDER"
    r = READY.evaluate(market=F.M0, now=F.T0, env=bad)
    assert "BAD_TEST_SETTING" not in json.dumps(r, default=str)
    assert RUN.execution_resolution_doc({}) == {}


# ------------------------------------------------------------------ mechanics kept

@pytest.mark.parametrize("t, late", [(209, False), (210, True)])
def test_the_late_phase_starts_at_210(t, late):
    held = [("UP", D("1"), D(".31"))]
    order, tr = M.unit(held, {"bid": ".60", "ask": ".61"}, t=t)
    assert tr["phase"] == ("LATE" if late else "EARLY")
    assert (order is not None) is late
    #: no opening and no same-side add in the late phase
    assert M.unit(t=t)[0] is None if late else M.unit(t=t)[0] is None or t < 90
    add, tr = M.unit([("UP", D(".5"), D(".245"))], {"bid": ".19", "ask": ".20"}, t=t)
    assert (add is None) is late


def test_nothing_is_proposed_from_295_and_no_opening_after_the_seed_window():
    held = [("UP", D("1"), D(".31"))]
    assert M.unit(held, {"bid": ".60", "ask": ".61"}, t=294)[0] is not None
    for t in (295, 296, 300):
        assert M.unit(held, {"bid": ".60", "ask": ".61"}, t=t)[0] is None
    assert M.unit(t=89)[0]["kind"] == "START"
    for t in (90, 120, 209):
        assert M.unit(t=t)[0] is None


def test_the_runner_stops_calling_the_step_before_270(tmp_path, monkeypatch):
    sim = F.Sim(tmp_path, monkeypatch, M.rest_path, extra_env=LANE.env())
    log, _ = M.run(sim)
    assert max(l["t"] for l in log) < 270
    assert not [r for r in sim.ex._ledger["orders"].values() if r.get("state") in X.OPEN]


def test_the_conflict_and_stale_branches_refresh_the_halt_and_save(tmp_path, monkeypatch):
    """N3: the withdrawal of the mode's order in the two fail-closed
    branches does what the normal path does after a cancel."""
    sim = F.Sim(tmp_path, monkeypatch, M.static, extra_env=LANE.env())
    calls = []
    ex = sim.ex
    refresh, save = ex._refresh_halt, ex._save_or_halt
    ex._refresh_halt = lambda *a, **k: (calls.append("halt"), refresh(*a, **k))[1]
    ex._save_or_halt = lambda *a, **k: (calls.append("save"), save(*a, **k))[1]
    box = {}

    def before(t, kw):
        box[t] = len(calls)
        if t == 10.0:
            monkeypatch.setenv(X.WW_OPEN_TAKER_ENV, "ON")
        if t == 20.0:
            monkeypatch.delenv(X.WW_OPEN_TAKER_ENV)

    def mutate(t, kw):
        if 40 <= t < 50:
            kw = dict(kw, book=dict(kw["book"], age_s=60.0))
        return kw
    log, _ = M.run(sim, mutate, before)
    by = {l["t"]: l for l in log}
    assert by[10.0]["ww"] == "INVENTORY_FIRST_CONFIG_CONFLICT" and by[10.0]["vopen"] == 0
    assert by[40.0]["ww"] == "INVENTORY_FIRST_BOOK_STALE" and by[40.0]["vopen"] == 0
    for t in (10.0, 40.0):
        mine = calls[box[t]:box[t + 5.0]]
        assert "halt" in mine and "save" in mine and mine.index("halt") < len(mine) - mine[::-1].index("save") - 1
    #: after the stale book the order goes out on the second consecutive fresh book (fresh AND stable)
    assert by[20.0]["sent"] == 1 and (by[50.0]["sent"], by[50.0]["ww"]) == (0, "QUOTE_NOT_STABLE")
    assert by[55.0]["sent"] == 1


def test_every_intent_is_post_only_also_when_the_venue_rejects_them(tmp_path, monkeypatch):
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=LANE.env())
    submit, n = sim.venue.submit, {"k": 0}

    def rejecting(intent):
        r = submit(intent)
        n["k"] += 1
        if n["k"] <= 2:
            sim.venue.retired.add(str(r["order_id"]))        # scripted: killed unfilled
        return r
    sim.venue.submit = rejecting
    log, _ = M.run(sim)
    assert n["k"] > 2 and all(i["post_only"] is True for i in sim.venue.sent)
    assert max(l["vopen"] for l in log) <= 1
    assert all(l["sent"] <= 1 for l in log)


# ------------------------------------------------------------------ admission

def test_the_admission_criteria_are_the_modules_own_numbers():
    assert IFA.CEILING_MAX == WW.COMPLETION_CAP_MAX
    assert IFA.RETAIN_MIN == WW.DEFAULTS["retain_frac"] == D("0.5")
    assert IFA.LATE_FROM_S == float(WW.DEFAULTS["late_from_s"])
    #: owner, 25 Dec: every standard capability line is replaced by gating scenarios of the mode's set
    assert set(IFA.NOT_GATING) == set(IFA.REPLACES) == set(A.CAPS)


def _lane_file(tmp_path, arm, name="lane.json"):
    p = tmp_path / name
    p.write_text(json.dumps(arm))
    return str(p)


def _preflight(path):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = PRE.main([path, "--conservative-headroom", "0.7604"])
    return rc, buf.getvalue().splitlines()


def test_admission_selects_the_set_only_for_the_selector_and_admits_the_mode_package(
        tmp_path, capsys):
    arm = _mode(capsys)["arm_set"]
    rc, lines = _preflight(_lane_file(tmp_path, arm))
    text = "\n".join(lines)
    assert rc == 0, text
    assert lines[-1] == "ADMISSION_PREFLIGHT=PASS" and "INVENTORY_FIRST_SCENARIOS=PASS" in lines
    mine = [l.split() for l in lines if l.strip().startswith("if_")]
    #: owner, 25 Dec: the set grew by the scenarios that replace the inapplicable standard lines
    #: second review: every category that can open on either side has a DOWN-opened mirror, and more
    names = [m[0] for m in mine]
    assert [n for n in names if n in (
        "if_a_single_maker_start", "if_b_complement_nonnegative", "if_c_cheap_same_side",
        "if_d_late_risk_reduction", "if_e_stale_book", "if_f_cutoff", "if_g_one_way",
        "if_h_retention", "if_i_no_taker_intent", "if_j_restart", "if_k_partial_fill")] == [
        "if_a_single_maker_start", "if_b_complement_nonnegative", "if_c_cheap_same_side",
        "if_d_late_risk_reduction", "if_e_stale_book", "if_f_cutoff", "if_g_one_way",
        "if_h_retention", "if_i_no_taker_intent", "if_j_restart", "if_k_partial_fill"]
    assert mine[-1][0] == "if_l_three_windows" and len(mine) == 43 == len(set(names))
    assert len([n for n in names if n.endswith("_down") and "_from_down" not in n]) == 11
    assert len([l for l in lines if l.startswith("INVENTORY_FIRST_LANE_SHA256=")]) == 1
    assert all(m[1] == "PASS" for m in mine)
    assert all(l.rstrip().endswith("[SCRIPTED SIMULATION]") for l in lines
               if l.strip().startswith("if_"))
    six = {l.split()[0]: l for l in lines if l.split() and l.split()[0] in A.CAPS}
    assert set(six) == set(A.CAPS)
    #: was: five lines printed FAIL "(NOT GATING ...)". Now each is REPLACED by gating scenarios and
    #: carries their verdict
    assert not [l for l in lines if "NOT GATING" in l]
    assert {c for c, l in six.items() if "REPLACED by if_" in l} == set(IFA.REPLACES) == set(IFA.NOT_GATING)
    assert all(l.split()[1] == "PASS" for l in six.values())
    one_way = next(l for l in lines if l.split() and l.split()[0] == "if_g_one_way")
    assert "scripted_loss_usd=0.3995" in one_way          # inside the 0.40 unmatched limit
    three = next(l for l in lines if l.strip().startswith("if_l_three_windows"))
    assert "campaign_stop=0.50" in three and "settled_per_window=['-0.3850', '-0.0500', '-0.0500']" in three


def test_admission_refuses_a_lane_the_mode_refuses(tmp_path, capsys):
    """The mode package with a taker switched on: every run fails its
    preflight on the named blocker with zero orders; nothing is waived."""
    arm = dict(_mode(capsys)["arm_set"], **{X.WW_OPEN_TAKER_ENV: "ON"})
    rc, lines = _preflight(_lane_file(tmp_path, arm))
    assert rc == 1 and lines[-1].startswith("ADMISSION_PREFLIGHT=FAIL")
    assert "INVENTORY_FIRST_INVALID:WW_OPEN_TAKER" in lines[-1]
    assert not [l for l in lines if l.strip().startswith("if_") and l.split()[1] == "PASS"]


def test_admission_without_the_selector_is_what_it_was(tmp_path, capsys, monkeypatch):
    arm = _mode(capsys)["arm_set"]
    monkeypatch.setattr(IFA, "simulate", lambda *a, **k: pytest.fail("the set was run"))
    monkeypatch.setattr(IFA, "lane_env", lambda *a, **k: pytest.fail("the lane was touched"))
    seen = {}
    real = A.simulate_admission

    def spy(env, **kw):
        seen["env"] = dict(env)
        return real(env, {"oscillating": A.SCENARIOS["oscillating"]}, **kw)
    monkeypatch.setattr(A, "simulate_admission", spy)
    for value in (None, "", "OFF", "on", "1"):
        lane = {k: v for k, v in arm.items() if k != IF.ENV}
        if value is not None:
            lane[IF.ENV] = value
        rc, lines = _preflight(_lane_file(tmp_path, lane))
        assert seen["env"] == A.load_lane(_lane_file(tmp_path, lane))
        assert not [l for l in lines if "if_" in l or "INVENTORY_FIRST_SCENARIOS" in l
                    or "NOT GATING" in l]
        assert rc == 1 and lines[-1].startswith("ADMISSION_PREFLIGHT=FAIL")
        #: absent or empty: the mode is not mentioned; any other value: refused by name
        assert ("VALUE_NOT_EXACTLY_ON" in lines[-1]) is (value not in (None, ""))
        assert ("INVENTORY_FIRST" in lines[-1]) is (value not in (None, ""))
