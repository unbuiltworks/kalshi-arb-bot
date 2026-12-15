"""WIN-WIN INVENTORY PLANNER: the scripted walk-through (paths A, B and the fully executable C1, C2, each side by side with the existing C103 controller; MODELED, not live) is pinned to the
committed analysis/l5/btc5m/winwin_inventory/WALKTHROUGH.md, and the late-cycle profit guard / cycle-leg-risk
switches are shown not to block or cancel any of its falling-side adds or reversal completions.

  L5_WWI_WALK_WRITE=1 python -m pytest -q tests/test_l5_btc5m_ww_inventory_walkthrough.py     # regenerate"""
from __future__ import annotations

import json
import os
import pathlib
import sys
from decimal import Decimal as D

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis" / "l5" / "btc5m" / "winwin_inventory"))
import walkthrough as W  # noqa: E402
from src import l5_btc5m_cycle_profit_guard as CG  # noqa: E402
from src import l5_btc5m_maker_hybrid as MH  # noqa: E402

DOC = ROOT / "analysis" / "l5" / "btc5m" / "winwin_inventory" / "WALKTHROUGH.md"
UP, DN = "UP", "DOWN"
ILLU = dict(W.LIVE, **W.PLANNER, **W.ILLUSTRATIVE_BAND)


def _runner(tmp_path, monkeypatch):
    def run_fn(key, name, env):
        with monkeypatch.context() as mp:
            return W.run(tmp_path / key, mp, name, env)
    return run_fn


def test_walkthrough_document_is_pinned(tmp_path, monkeypatch):
    doc = W.render(_runner(tmp_path, monkeypatch))
    if os.environ.get("L5_WWI_WALK_WRITE") == "1":
        DOC.write_text(doc)
    assert DOC.read_text() == doc
    assert "MODELED" in doc and "ILLUSTRATIVE" in doc


def test_executable_limits_do_not_open_at_30_70(tmp_path, monkeypatch):
    """With the approved opening band 0.40-0.60 the controller sends NOTHING on these paths before open_by_s; the
    refusal is the band (OUTSIDE_OPEN_BAND), then the opening deadline. Not weakened."""
    for name in ("A", "B"):
        res = _runner(tmp_path, monkeypatch)("x" + name, name, dict(W.LIVE, **W.PLANNER))
        assert not [o for o in res["orders"] if o["sent"]]
        whys = {(W._plan(s).get("opening") or {}).get("why") for s in res["step_lines"]} | {
            W._plan(s).get("why") for s in res["step_lines"]}
        assert "OUTSIDE_OPEN_BAND" in whys and "OPEN_PAST_OPEN_BY" in whys
        assert D(res["payoff"][UP]) == D(res["payoff"][DN]) == 0


def test_illustrative_paths_accumulate_and_stay_non_negative(tmp_path, monkeypatch):
    run_fn = _runner(tmp_path, monkeypatch)
    a, b = run_fn("a", "A", ILLU), run_fn("b", "B", ILLU)
    for res in (a, b):
        sent = [o for o in res["orders"] if o["sent"]]
        assert all(o["post_only"] is True for o in sent) and not [o for o in sent if o["kind"] == MH.KIND_INIT]
        assert [o["kind"] for o in sent][:2] == [MH.KIND_OPEN, MH.KIND_OPEN]
        assert [o for o in sent if o["kind"] == "MH_WW_ADD" and D(o["filled"] or 0) > 0]
        #: the default floor: once the core is balanced no step's worst case (every resting order filled
        #: adversely) is below zero
        seen = False
        for s in res["states"]:
            seen = seen or s["qty"][UP] == s["qty"][DN] > 0
            if seen:
                assert min(W.CP.worst_vector(s["qty"], s["cost"], s["pending"]).values()) >= 0, s["t"]
    #: B (no reversal): the falling-side adds settle worthless, the window still ends >= 0
    assert D(b["payoff"][DN]) >= 0 and D(b["inventory"][UP]["qty"]) > D(b["inventory"][DN]["qty"])
    #: A (reversal): the unmatched falling-side shares are completed by the rungs at the reversal (0.17 + 0.81 =
    #: 0.98); the move on to 70/30 then fills a DOWN add whose UP completion never trades, so the window ends
    #: BELOW the core's 0.025 lock -- but, by the floor, not below zero
    assert any(o["kind"] == MH.KIND_RUNG and D(o["filled"] or 0) > 0 for o in a["orders"])
    assert D("0") <= min(D(a["payoff"][UP]), D(a["payoff"][DN])) < D("0.025")


def test_executable_49_51_paths_new_vs_c103(tmp_path, monkeypatch):
    """C1 / C2 start inside the approved band with NO override. NEW: opening pair, then falling-side MH_WW_ADD
    orders only (no MH_INIT), worst case never below 0 once the core is balanced, both paths settle >= 0. C103 on
    the identical path and limits: a fixed 0.5-share MH_INIT cycle, one leg filled on the fall -> -0.21 with no
    reversal, +0.035 with it."""
    run_fn = _runner(tmp_path, monkeypatch)
    new_env, old_env = dict(W.LIVE, **W.PLANNER), dict(W.LIVE)
    assert not any(k in new_env for k in W.ILLUSTRATIVE_BAND)
    out = {}
    for name in ("C1", "C2"):
        n, o = run_fn("n" + name, name, new_env), run_fn("o" + name, name, old_env)
        out[name] = (n, o)
        ns, os_ = [x for x in n["orders"] if x["sent"]], [x for x in o["orders"] if x["sent"]]
        assert [x["kind"] for x in ns][:2] == [x["kind"] for x in os_][:2] == [MH.KIND_OPEN, MH.KIND_OPEN]
        assert [(x["side"], str(x["price"])) for x in ns[:2]] == [(x["side"], str(x["price"])) for x in os_[:2]]
        assert all(x["post_only"] is True for x in ns) and not [x for x in ns if x["kind"] == MH.KIND_INIT]
        assert [x for x in os_ if x["kind"] == MH.KIND_INIT] and not [x for x in os_ if x["kind"] == "MH_WW_ADD"]
        adds = [x for x in ns if x["kind"] == "MH_WW_ADD"]
        #: falling-side follow: the first add is on UP (the side that fell), below the core's UP price, and smaller
        #: than the fixed 0.5 cycle quantity
        assert adds[0]["side"] == UP and D(str(adds[0]["price"])) < D("0.47") and D(str(adds[0]["qty"])) < D("0.5")
        assert [x for x in adds if D(x["filled"] or 0) > 0]
        seen = False
        for s in n["states"]:
            seen = seen or s["qty"][UP] == s["qty"][DN] > 0
            if seen:
                assert min(W.CP.worst_vector(s["qty"], s["cost"], s["pending"]).values()) >= 0, s["t"]
    (n1, o1), (n2, o2) = out["C1"], out["C2"]
    assert D(n1["payoff"][UP]) == D("0.0316") and D(o1["payoff"][UP]) == D("0.0350")
    assert D(n2["payoff"][DN]) == D("0.0007") and D(o2["payoff"][DN]) == D("-0.2100")
    #: reversal acquisition: on C1 the NEW controller buys DOWN after the reversal (completion rungs fill)
    assert [x for x in n1["orders"] if x["side"] == DN and x["kind"] == MH.KIND_RUNG and D(x["filled"] or 0) > 0]


def test_milestone_path_d_incremental_quantity_vs_core(tmp_path, monkeypatch):
    """Path D (49/51, three reversals), existing limits unchanged. Default floor: every add is paid for out of the
    matched lock, the worst case never goes below 0 and the incremental quantity stays BELOW the core quantity
    (blocked by FLOOR). With a risk budget (a planner setting, inside the unchanged limits) the milestone is
    reached and passed; at the largest setting the existing PER_SIDE / EXPOSURE limits downsize the adds."""
    import json as _j
    run_fn = _runner(tmp_path, monkeypatch)
    got = {}
    for i, (_name, params) in enumerate(W.MILESTONE_SETTINGS):
        res = run_fn("d%d" % i, "D", dict(W.LIVE, **{W.WWI.ENV: "ON", W.WWI.PARAMS_ENV: _j.dumps(params)}))
        sent = [o for o in res["orders"] if o["sent"]]
        assert all(o["post_only"] is True for o in sent) and not [o for o in sent if o["kind"] == MH.KIND_INIT]
        core = sum(D(o["filled"] or 0) for o in sent if o["kind"] == MH.KIND_OPEN)
        inc = sum(D(o["filled"] or 0) for o in sent if o["kind"] != MH.KIND_OPEN)
        adds = [o for o in sent if o["kind"] == "MH_WW_ADD" and D(o["filled"] or 0) > 0]
        assert core == 1 and {o["side"] for o in adds} == {UP, DN}          # falling side, then the reversed side
        assert [o for o in sent if o["kind"] == MH.KIND_RUNG and D(o["filled"] or 0) > 0]   # reversal purchases
        got[i] = (inc, res, json.dumps(res["step_lines"], default=str))
    assert got[0][0] < 1 and '"why": "FLOOR"' in got[0][2]
    seen = False
    for s in got[0][1]["states"]:
        seen = seen or s["qty"][UP] == s["qty"][DN] > 0
        if seen:
            assert min(W.CP.worst_vector(s["qty"], s["cost"], s["pending"]).values()) >= 0
    assert got[1][0] > 1 and got[2][0] > 2
    assert "LIMIT:PER_SIDE" in got[2][2] and "LIMIT:EXPOSURE" in got[2][2]
    for i in got:
        assert min(D(got[i][1]["payoff"][UP]), D(got[i][1]["payoff"][DN])) >= 0


GUARDS = {
    "GUARD_UNSET": {CG.GUARD_ENV: None, CG.MODE_ENV: None, CG.LATE_ENV: None},
    "LATE_150": {},
    "BOTH_R0_150": {CG.MODE_ENV: "BOTH", CG.RETAIN_ENV: "0"},
    "SINGLE_LEG_R0": {CG.MODE_ENV: "SINGLE_LEG", CG.RETAIN_ENV: "0"},
    "SINGLE_LEG_R1_LATE300": {CG.MODE_ENV: "BOTH", CG.RETAIN_ENV: "1", CG.LATE_ENV: "300"},
    "LATE_150+LEG_FILL_LOG": {"L5_BTC5M_MH_LEG_FILL_LOG": "ON"},
}


@pytest.mark.parametrize("name", ["A", "B", "C1", "C2"])
def test_cycle_profit_guard_and_leg_fill_log_never_touch_the_planners_orders(tmp_path, monkeypatch, name):
    """The late-cycle profit guard acts only on MH_INIT legs; with the planner ON no MH_INIT leg exists, so in
    every guard mode (and with the d21f04d7 leg-fill log ON) the orders, cancels, per-step open sets and payoffs
    of the walk-through are identical, and no CYCLE_PROFIT_GUARD refusal is ever recorded."""
    out = {}
    for g, delta in GUARDS.items():
        env = dict(ILLU) if name in ("A", "B") else dict(W.LIVE, **W.PLANNER)
        for k, v in delta.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
        res = _runner(tmp_path, monkeypatch)("%s_%s" % (name, g), name, env)
        out[g] = json.loads(json.dumps({k: res[k] for k in ("orders", "cancels", "steps", "payoff", "inventory")},
                                       default=str, sort_keys=True))
        blob = json.dumps(res["step_lines"], default=str)
        assert "CYCLE_PROFIT_GUARD:" not in blob, g
        assert not [1 for s in res["step_lines"] if "cycle_profit_guard" in json.dumps(W._plan(s), default=str)], g
    for g in GUARDS:
        assert out[g] == out["LATE_150"], g
    assert [o for o in out["LATE_150"]["orders"] if o["kind"] == "MH_WW_ADD"]


def test_the_time_rule_that_does_stop_adds_is_the_planners_own_min_remaining_s(tmp_path, monkeypatch):
    """What does stop new falling-side adds late in the window is the planner's own gate (min_remaining_s, default
    150 = the live LATE 150 value), reported as CUTOFF_OR_REMAINING_TIME; completions keep working after it."""
    res = _runner(tmp_path, monkeypatch)("t", "A", ILLU)
    late = [c.get("why") for s in res["step_lines"] if float(s.get("t_in_window_s") or 0) > 150
            for c in ((W._plan(s).get("cycle") or {}).get("ww_inventory") or {}).get("candidates") or ()
            if c.get("action") == "FALLING_SIDE_ADD"]
    assert late and set(late) == {"CUTOFF_OR_REMAINING_TIME"}
    assert not [o for o in res["orders"] if o["kind"] == "MH_WW_ADD" and o["t"] and D(str(o["t"])) > 150]
