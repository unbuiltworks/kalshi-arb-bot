"""L5_BTC5M_STEP_LOG_EVAL: the executor's evaluation blocks on the STEP line.

Report only. With the switch unset (or any spelling but YES) the STEP line is
built exactly as before. With YES every STEP line carries `action_eval`
(compact, schema v1), `no_avg_down_arm` and `lock_grow` -- null when the
executor did not report one -- and the decisions -- what was placed,
cancelled and filled -- are the same. Building the blocks never raises.
"""
from __future__ import annotations

import copy
import inspect
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_runner import Rig

KEYS = ("action_eval", "no_avg_down_arm", "lock_grow")
REP = {"action": "OPEN_FAVORITE", "why": "STRADDLE_RESTING",
       "action_eval": {"best": {"kind": "HOLD", "ev": "0"}, "top": []},
       "no_avg_down_arm": {"mode": "ALTERNATE", "arm": "G", "on": True},
       "lock_grow": {"mode": "YES", "arm": "B", "on": True},
       "sizing_eval": {"payoff_sizing": {}}}


@pytest.mark.parametrize("val", [None, "", "yes", "Yes", "1", "TRUE", "ON",
                                 " NO ", "SHADOW"])
def test_off_for_every_spelling_but_yes(monkeypatch, val):
    if val is None:
        monkeypatch.delenv(RUN.STEP_LOG_EVAL_ENV, raising=False)
    else:
        monkeypatch.setenv(RUN.STEP_LOG_EVAL_ENV, val)
    assert RUN.step_log_eval_on() is False
    assert RUN.step_log_eval_fields(REP) == {}


def test_yes_logs_the_three_blocks(monkeypatch):
    monkeypatch.setenv(RUN.STEP_LOG_EVAL_ENV, " YES ")
    got = RUN.step_log_eval_fields(REP)
    assert set(got) == set(KEYS)
    assert got["no_avg_down_arm"] == REP["no_avg_down_arm"]
    assert got["lock_grow"] == REP["lock_grow"]
    assert got["action_eval"] == {"v": 1, "best": {"kind": "HOLD", "ev": "0"},
                                  "top": []}


def test_absent_or_none_blocks_are_logged_null_never_invented(monkeypatch):
    """With the switch on every line carries every key, so a line says the
    switch was on; a block the executor did not report is null."""
    monkeypatch.setenv(RUN.STEP_LOG_EVAL_ENV, "YES")
    assert RUN.step_log_eval_fields({"action_eval": None, "why": "x"}) == {
        k: None for k in KEYS}
    assert RUN.step_log_eval_fields({"lock_grow": {"mode": "YES"}}) == {
        "action_eval": None, "no_avg_down_arm": None,
        "lock_grow": {"mode": "YES"}}


@pytest.mark.parametrize("bad", [None, 3, "x", [], ()])
def test_a_non_mapping_report_yields_nulls(monkeypatch, bad):
    monkeypatch.setenv(RUN.STEP_LOG_EVAL_ENV, "YES")
    assert RUN.step_log_eval_fields(bad) == {k: None for k in KEYS}


class _Boom(dict):
    def get(self, *a, **k):
        raise RuntimeError("boom")


class _BadItems(dict):
    def items(self):
        raise ValueError("bad")


def test_it_never_raises(monkeypatch):
    monkeypatch.setenv(RUN.STEP_LOG_EVAL_ENV, "YES")
    assert RUN.step_log_eval_fields(_Boom()) == {
        k: {"error": "RuntimeError"} for k in KEYS}
    got = RUN.step_log_eval_fields({"action_eval": _BadItems(a=1),
                                    "lock_grow": _BadItems(b=2)})
    assert got["lock_grow"] == {"error": "ValueError"}
    assert got["no_avg_down_arm"] is None
    json.dumps(got)

    def env_fails():
        raise OSError("env")
    monkeypatch.setattr(RUN, "step_log_eval_on", env_fails)
    assert RUN.step_log_eval_fields(REP) == {"step_log_eval_error": "OSError"}


def test_logged_blocks_are_json_safe_without_default(monkeypatch):
    monkeypatch.setenv(RUN.STEP_LOG_EVAL_ENV, "YES")
    rep = {"action_eval": {"fair": {"UP": D("0.5"), "DOWN": D("0.5")},
                           "worst_before": D("-0.01000"),
                           "blocked_positive": {("A", 1): 2},
                           "best": {"kind": "MAKER", "side": "UP",
                                    "price": D("0.40"), "ev": D("1E-12"),
                                    "hard_blocks": ("X",)},
                           "top": ({"kind": "MAKER", "ev": object()},)},
           "lock_grow": {"mode": "YES", "x": {1, 2}, 3: D("Infinity")}}
    got = RUN.step_log_eval_fields(rep)
    json.dumps(got, sort_keys=True, allow_nan=False)
    assert got["action_eval"]["best"]["ev"] == "0"
    assert got["action_eval"]["best"]["px"] == "0.4"
    assert got["action_eval"]["worst_before"] == "-0.01"


def _evaluations(n=200, seed=7):
    from src import l5_action_value as AV
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        bid = D(rnd.randint(5, 90)) / 100
        ask = bid + D(rnd.randint(1, 4)) / 100
        inv = {s: (D(rnd.randint(0, 40)) / 100, D(0)) for s in ("UP", "DOWN")}
        inv = {s: (q, q * D(rnd.randint(10, 90)) / 100) for s, (q, _) in
               inv.items()}
        model = dict(AV.DEFAULT_MODEL, risk_tiebreak=rnd.random() < .3,
                     continuation=({"%d:%s" % (m, c): {"p_complete": "0.5",
                                                       "edge": "0.02"}
                                    for m in range(5)
                                    for c in ("cheap", "mid", "rich")}
                                   if rnd.random() < .3 else None),
                     adverse_selection=({0: "0", 1: "0.005"}
                                        if rnd.random() < .3 else None))
        a = AV.evaluate(inv=inv, book={"bid": str(bid), "ask": str(ask),
                                       "bid_shares": "5", "ask_shares": "5"},
                        working=[], t=float(rnd.randint(0, 299)),
                        limits={"side_cap_usd": "0.30",
                                "unmatched_cap_usd": "0.10",
                                "window_loss_usd": "0.20"},
                        static={"pair_cap": "0.96", "floor": "-0.02",
                                "clip": "0.05"}, model=model)
        #: the executor's summary, as l5_btc5m_execution builds it
        r = {k: a.get(k) for k in (
            "fair", "worst_before", "best", "best_guarantee",
            "lock_growing", "hard_blocked_guarantee", "n_candidates",
            "n_positive", "blocked_positive", "why", "error") if k in a}
        r["top"] = list(a.get("top") or [])[:3]
        out.append(r)
    return out


def _same(a, b):
    return a is None and b is None or D(str(a)) == D(str(b))


def test_compact_keeps_what_an_analyst_needs_and_mutates_nothing():
    for full in _evaluations():
        before = copy.deepcopy(full)
        c = RUN.compact_action_eval(full)
        assert full == before
        assert c["v"] == 1
        assert len(json.dumps(c, sort_keys=True)) < 2500
        for k in ("n_candidates", "n_positive", "blocked_positive",
                  "hard_blocked_guarantee"):
            assert c[k] == full[k]
        for k in ("best", "best_guarantee", "lock_growing"):
            f, g = full.get(k), c.get(k)
            if f is None:
                assert g is None
                continue
            assert g["kind"] == f["kind"] and _same(g["ev"], f["ev"])
            if f.get("chosen_for"):
                assert g["chosen_for"] == f["chosen_for"]
            if f["kind"] == "HOLD":
                continue
            assert g["side"] == f["side"] and _same(g["px"], f["price"])
            assert _same(g["qty"], f["qty"])
            assert g["hard"] == f["hard_blocks"]
            assert g["static"] == f["static_blocks"]
            if f["kind"] == "REDUCE":
                continue
            for short, long in RUN._SLE_RISK:
                assert abs(D(g["risk"][short]) - D(
                    f["risk_if_filled"][long])) <= D("0.00000001")
            for short, long in RUN._SLE_VALUE:
                assert abs(D(g["src"][short]) - D(
                    f["value"][long])) <= D("0.00000001")
        assert [(x["kind"], x.get("side"), x.get("px")) for x in c["top"]] == [
            (x["kind"], x.get("side"), RUN._sle_num(x.get("price"))
             if x["kind"] != "HOLD" else None) for x in full["top"]]


def test_compact_is_much_smaller_than_the_summary():
    full = _evaluations(50, seed=3)
    a = sum(len(json.dumps(x, sort_keys=True, default=str)) for x in full)
    b = sum(len(json.dumps(RUN.compact_action_eval(x), sort_keys=True))
            for x in full)
    assert b < 0.6 * a


def test_the_helper_reads_nothing_but_its_own_switch():
    """It may not consult the venue, the clock, or any other variable."""
    src = inspect.getsource(RUN.step_log_eval_fields) + inspect.getsource(
        RUN.step_log_eval_on)
    code = "\n".join(l for l in src.splitlines()
                     if not l.strip().startswith(('"""', "#")))
    assert code.count("os.environ") == 1
    for banned in ("self.", "venue", "clock", "time.", "place", "cancel"):
        assert banned not in code.split('"""')[-1]


def _run(tmp_path, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(RUN.STEP_LOG_EVAL_ENV, raising=False)
    else:
        monkeypatch.setenv(RUN.STEP_LOG_EVAL_ENV, flag)
    rig = Rig(tmp_path, monkeypatch, fill_at={12.0: ("v1", "0.05")},
              venue_kw={"fee": "0", "settle_px": "1"})
    rig.session.run()
    return rig


def _strip(e):
    return {k: v for k, v in e.items() if k not in ("utc",) + KEYS}


def test_unset_step_lines_carry_none_of_the_keys(tmp_path, monkeypatch):
    rig = _run(tmp_path, monkeypatch, None)
    steps = rig.kinds("L5_BTC5M_STEP")
    assert steps
    assert all(not (set(KEYS) & set(s)) for s in steps)


def test_yes_without_the_evaluator_logs_null_and_computes_nothing(
        tmp_path, monkeypatch):
    """L5_BTC5M_ACTION_EVAL unset: the switch does not run the evaluator
    (it only copies what the executor reported), so `action_eval` is null
    on every line."""
    from src import l5_action_value as AV
    from src import l5_btc5m_execution as X
    monkeypatch.delenv(X.ACTION_EVAL_ENV, raising=False)
    calls = []
    real = AV.evaluate
    monkeypatch.setattr(AV, "evaluate",
                        lambda **k: calls.append(1) or real(**k))
    rig = _run(tmp_path, monkeypatch, "YES")
    steps = rig.kinds("L5_BTC5M_STEP")
    assert steps and not calls
    assert all(s["action_eval"] is None for s in steps)
    assert all(set(KEYS) <= set(s) for s in steps)


def _straddle_eval(monkeypatch):
    """The campaign switches plus the straddle entry mode, so the executor
    runs the evaluator on every step (the rig's straddle gate then holds
    for want of measured rates, so it places nothing)."""
    from src import l5_btc5m_execution as X
    _configured(monkeypatch)
    monkeypatch.setenv(X.ENTRY_MODE_ENV, "STRADDLE")
    monkeypatch.setenv(X.STRADDLE_PRICE_ENV, "0.08")


def test_a_failing_block_never_reaches_trading(tmp_path, monkeypatch):
    """The compactor blowing up on every step changes no order and no other
    STEP field; the line names the failure instead."""
    _straddle_eval(monkeypatch)
    off = _run(tmp_path / "off", monkeypatch, None)

    def boom(_):
        raise ZeroDivisionError
    monkeypatch.setattr(RUN, "compact_action_eval", boom)
    on = _run(tmp_path / "on", monkeypatch, "YES")
    a, b = off.kinds("L5_BTC5M_STEP"), on.kinds("L5_BTC5M_STEP")
    assert [_strip(x) for x in a] == [_strip(x) for x in b]
    assert [(m.get("side"), str(m.get("price")), str(m.get("qty")))
            for m in off.venue.sent] == [
        (m.get("side"), str(m.get("price")), str(m.get("qty")))
        for m in on.venue.sent]
    assert b and all(x["action_eval"] == {"error": "ZeroDivisionError"}
                     for x in b)


def test_the_evaluator_reaches_every_step_line_compact(tmp_path, monkeypatch):
    """Evaluator running (straddle mode, SHADOW): every STEP line carries
    the compact verdict; every other field is the same as with the switch
    off."""
    _straddle_eval(monkeypatch)
    off = _run(tmp_path / "off", monkeypatch, None)
    on = _run(tmp_path / "on", monkeypatch, "YES")
    a, b = off.kinds("L5_BTC5M_STEP"), on.kinds("L5_BTC5M_STEP")
    assert [_strip(x) for x in a] == [_strip(x) for x in b]
    assert b and all(x["action_eval"]["v"] == 1 for x in b)
    for x in b:
        e = x["action_eval"]
        assert {"best", "best_guarantee", "lock_growing", "top",
                "hard_blocked_guarantee", "fair", "n_candidates"} <= set(e)
        assert x["no_avg_down_arm"]["arm"] in ("G", "C")
        assert x["lock_grow"]["on"] is True
        line = json.dumps(x, sort_keys=True, default=str)
        assert len(json.dumps(e, sort_keys=True)) < 2500
        assert len(line) < 8000


def test_yes_changes_no_decision(tmp_path, monkeypatch):
    """Same scripted window with the switch off and on: the same orders are
    placed, cancelled and filled at the same steps, and every STEP field
    other than the three blocks is identical."""
    off = _run(tmp_path / "off", monkeypatch, None)
    on = _run(tmp_path / "on", monkeypatch, "YES")
    a, b = off.kinds("L5_BTC5M_STEP"), on.kinds("L5_BTC5M_STEP")
    assert len(a) == len(b)
    assert [_strip(x) for x in a] == [_strip(x) for x in b]
    assert [(m.get("side"), str(m.get("price")), str(m.get("qty")))
            for m in off.venue.sent] == [
        (m.get("side"), str(m.get("price")), str(m.get("qty")))
        for m in on.venue.sent]


def _configured(monkeypatch):
    from src import l5_btc5m_execution as X
    monkeypatch.setenv(X.ACTION_EVAL_ENV, "SHADOW")
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0")
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_ARM_ENV, "ALTERNATE")
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV, "YES")


def test_configured_campaign_yes_logs_the_blocks_and_changes_nothing(
        tmp_path, monkeypatch):
    """The 2200z campaign configuration (evaluator SHADOW, guard ALTERNATE,
    lock-and-grow YES): with the switch on, the arm and lock blocks reach
    the STEP line (and the evaluator wherever the executor produced it);
    every other field and every order is the same as with it off."""
    _configured(monkeypatch)
    off = _run(tmp_path / "off", monkeypatch, None)
    on = _run(tmp_path / "on", monkeypatch, "YES")
    a, b = off.kinds("L5_BTC5M_STEP"), on.kinds("L5_BTC5M_STEP")
    assert all(not (set(KEYS) & set(s)) for s in a)
    assert any("no_avg_down_arm" in s for s in b)
    assert any("lock_grow" in s for s in b)
    assert [_strip(x) for x in a] == [_strip(x) for x in b]
    assert [(m.get("side"), str(m.get("price")), str(m.get("qty")))
            for m in off.venue.sent] == [
        (m.get("side"), str(m.get("price")), str(m.get("qty")))
        for m in on.venue.sent]
    assert all(set(KEYS) <= set(s) for s in b)
    #: this rig's default entry mode never reaches the evaluator, so the
    #: blocks are null here (see the straddle tests for populated ones)
    ev = [s["action_eval"] for s in b if s["action_eval"] is not None]
    for e in ev:
        assert e["v"] == 1 and ("best" in e or "error" in e or "why" in e)
        json.dumps(e, allow_nan=False)
