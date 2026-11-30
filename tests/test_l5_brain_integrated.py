"""dev/l5-brain-integrated (30 Nov, issue #251): PR #254's brain on top of
the reward ledger. The brain's reward input is the ledger (marginal value
of a plan, minimum scope and calibration respected); the brain SEES refused
alternatives, inventory, capital and markouts and logs L5_BRAIN_DECISION;
it still EXECUTES only a subset of the additions every existing gate
admitted, exactly as PR #254. No network, no orders, no money."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_reward_allocation_advisory as RA
from src import pmus_rn1_adaptive_size as AS
from src import pmus_sports_rewards as SR
from src import pmus_sports_two_sided as M
from tests.test_pmus_reward_ledger import (  # noqa: F401
    PROB, SLUG, _book, _reset, _run, bb, eng, resting)

PER = {"programId": "P1", "period": "daily", "df": 0.5, "targetSize": 100.0,
       "maxSpread": None, "pool_rate_usd_s": 1.0}


# ------------------------------------------------ marginal reward (pure)
def test_hypothetical_orders_are_added_to_the_book_not_carved_from_it():
    s = SR.own_side_detail([(0.48, 300)], [], 0.01, 0.5, 100.0, True,
                           add=[(0.48, 2)])
    assert s["share"] == pytest.approx(2 / 302)
    assert s["competing_size_in_range"] == pytest.approx(300)
    # an order already IN the book is carved out of it instead
    s = SR.own_side_detail([(0.48, 300)], [(0.48, 2)], 0.01, 0.5, 100.0,
                           True)
    assert s["share"] == pytest.approx(2 / 300)


def _rate(add_yes):
    return SR.resting_qualification(
        _book([(0.48, 99), (0.47, 150)], [(0.50, 300)]), PER, [], [], 0.01,
        add_yes=add_yes)["rate_usd_s"]


def test_a_plan_is_scored_as_one_set_never_level_by_level():
    """Touch 99 < Target 100. A touch order alone closes the walk at the
    touch; a second-level order alone scores at the second level. Together
    the second level falls OUTSIDE the walk: the plan is worth less than
    the sum of its orders, so orders are never credited one by one."""
    a, b = _rate([(0.48, 2)]), _rate([(0.47, 2)])
    both = _rate([(0.48, 2), (0.47, 2)])
    assert a > 0 and b > 0
    assert both == pytest.approx(a) and both < a + b - 1e-9


def test_minimum_is_applied_to_the_group_total_once():
    g = {"P|live|d": "0.30"}
    # stays below the minimum: nothing payable, however large the share
    r = RA.marginal_payable(g, [("P|live|d", 0.50)], 1, 1.0)
    assert r["payable_usd"] == 0.0 and r["theoretical_usd"] == 0.5
    assert r["groups"]["P|live|d"]["below_minimum_with"]
    # crosses: the whole group total becomes payable, credited ONCE
    r = RA.marginal_payable(g, [("P|live|d", 0.80)], 1, 1.0)
    assert r["payable_usd"] == pytest.approx(1.10)
    assert r["groups"]["P|live|d"]["crosses_minimum"]
    # already payable: only the increment, never the market's whole reward
    r = RA.marginal_payable({"P|live|d": "3.00"}, [("P|live|d", 0.20)],
                            1, 1.0)
    assert r["payable_usd"] == pytest.approx(0.20)


def test_two_markets_of_one_programme_period_are_not_counted_twice():
    g = {"P|live|d": "0"}
    one = RA.marginal_payable(g, [("P|live|d", 0.60)], 1, 1.0)
    assert one["payable_usd"] == 0.0             # each alone: below $1
    both = RA.marginal_payable(
        g, [("P|live|d", 0.60), ("P|live|d", 0.60)], 1, 1.0)
    assert both["payable_usd"] == pytest.approx(1.20)   # once, not 2 x
    # another programme never helps, and is never pooled
    mix = RA.marginal_payable(
        {"P|live|d": "0", "Q|live|d": "0"},
        [("P|live|d", 0.60), ("Q|live|d", 0.60)], 1, 1.0)
    assert mix["payable_usd"] == 0.0


def test_marginal_payable_is_zero_until_calibrated_and_capped():
    g = {"P|live|d": "3.00"}
    assert RA.marginal_payable(g, [("P|live|d", 0.5)], 1, 0.0)[
        "payable_usd"] == 0.0
    assert RA.marginal_payable(g, [("P|live|d", 0.5)], 1, None)[
        "payable_usd"] == 0.0
    assert RA.marginal_payable(g, [("P|live|d", 0.5)], 1, 0.4)[
        "payable_usd"] == pytest.approx(0.2)
    assert RA.marginal_payable(g, [("P|live|d", 0.5)], 1, 7)[
        "payable_usd"] == pytest.approx(0.5)


# ------------------------------------------------------ decision (pure)
def test_unknown_gate_reasons_are_hard_safety():
    for w in ("bb_negative_edge", "bb_pair_cap", "bb_pause:vol_pause",
              "safety:max_markets", "bb_price_band", "economic:level_excess"):
        assert AS.gate_class(w) == "TACTICAL_ECONOMIC", w
    for w in ("safety:intl_guard:stale", "safety:submission_lock",
              "bb_caps", "bb_would_cross", "safety:bb_no_fair",
              "safety:pilot_loss_stop", "something_new", None, ""):
        assert AS.gate_class(w) == "HARD_SAFETY", w


def test_decide_explains_and_never_lets_reward_rescue_a_bad_trade():
    A = (("YES", "0.48", 2),)
    opts = [
        {"id": "a", "kind": "admitted_subset", "plan": A,
         "executable": True, "trading": "0.10", "reward_payable": 0.0,
         "fits_caps": True},
        {"id": "r", "kind": "refused_level", "plan": (("NO", "0.50", 2),),
         "executable": False, "refused_by": ["bb_negative_edge"],
         "trading": "-0.02", "reward_payable": 5.0, "fits_caps": True},
        {"id": "t", "kind": "refused_level", "plan": (("NO", "0.45", 2),),
         "executable": False, "refused_by": ["bb_pair_cap"],
         "trading": "0.20", "reward_payable": 0.5, "fits_caps": True},
        {"id": "h", "kind": "refused_level", "plan": (("NO", "0.44", 2),),
         "executable": False, "refused_by": ["safety:intl_guard:x"],
         "trading": "9", "reward_payable": 9.0, "fits_caps": True},
        {"id": "c", "kind": "refused_level", "plan": (("NO", "0.43", 2),),
         "executable": False, "refused_by": ["bb_pause:vol_pause"],
         "trading": "9", "reward_payable": 0.0, "fits_caps": False}]
    d = AS.decide(opts, A)
    assert d["chosen"]["id"] == "a" and d["chosen"]["verdict"] == "chosen"
    by = {r["id"]: r for r in d["rejected"]}
    assert D(by["r"]["score_usd"]) == D("-0.02")     # reward not added
    assert by["r"]["verdict"] == "tactical_gate_brain_act_off"
    assert by["h"]["verdict"] == "hard_safety_gate"
    assert by["c"]["verdict"] == "exceeds_caps"
    # the best a wider mandate would see: tactical, fits, positive
    assert d["best_seen"]["id"] == "t" and d["best_seen_differs"]
    assert not d["best_seen"]["executable"]


# ----------------------------------------------------------- engine
def _lines(capsys, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in
            capsys.readouterr().out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def _measure(e, v, box, t0, n=2, step=60):
    mk = e.b.m(SLUG)
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    for i in range(n):
        box["feed"]()
        e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + i * step)
    return mk


def test_plan_reward_is_marginal_through_the_ledger(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 1e9)
    e.step_market(SLUG)                      # YES ladder 0.48..0.45 x 2
    t0 = time.time() + 30
    mk = _measure(e, v, box, t0)
    now = t0 + 60
    gets = list(box["gets"])
    line = e.reward_ledger_report(now, emit=False)["periods"][0]
    market_rate = line["rate_conservative_usd_h"]
    assert market_rate > 0
    # a level outside the Target Size walk adds nothing: it is NOT given
    # the market's reward
    deep = e.reward_ledger_plan_value(SLUG, mk, [("YES", D("0.44"), D(2))],
                                      D("0.01"), now)
    assert deep["theoretical_usd"] == 0.0 and deep["payable_usd"] == 0.0
    # more size at the touch adds its own increment only
    touch = e.reward_ledger_plan_value(SLUG, mk, [("YES", D("0.48"), D(2))],
                                       D("0.01"), now)
    assert 0 < touch["theoretical_usd_per_hour"] < market_rate * 1.01
    # the empty plan is worth exactly nothing
    assert e.reward_ledger_plan_value(SLUG, mk, [], D("0.01"), now)[
        "theoretical_usd"] == 0.0
    # uncalibrated and below the minimum: nothing payable
    assert touch["payable_usd"] == 0.0 and touch["calibration_applied"] == 0
    assert touch["min_scope"] == "program_period_day"
    assert box["gets"] == gets               # no request
    # ledger off: no reward at all
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    assert e.reward_ledger_plan_value(SLUG, mk, [("YES", D("0.48"), D(2))],
                                      D("0.01"), now)["why"] == "ledger_off"


def test_plan_reward_respects_calibration_and_the_minimum(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 1e9)
    monkeypatch.setattr(M, "REWARD_LEDGER_CAL_MIN_ROWS", 1)
    monkeypatch.setattr(M, "REWARD_LEDGER_SNAP_S", 0.0)
    e.step_market(SLUG)
    t0 = time.time() + 30
    mk = _measure(e, v, box, t0)
    now = t0 + 60
    plan = [("YES", D("0.48"), D(2))]
    day = e._rl_day(now)[0]
    acc = e.reward_ledger_report(now, emit=False)["periods"][0][
        "accrued_conservative_usd"]
    # a resolved PAID row worth half the projection -> calibration 0.5
    e.reward_ledger_rows([{"marketSlug": SLUG, "date": day,
                           "status": "PAID", "reward": acc * 0.5,
                           "programType": "liquidityProgram"}], now)
    v1 = e.reward_ledger_plan_value(SLUG, mk, plan, D("0.01"), now)
    assert v1["calibration_applied"] == pytest.approx(0.5, rel=0.05)
    assert v1["payable_usd"] == 0.0          # still below the $1 minimum
    monkeypatch.setattr(M, "RN1_REWARD_MIN_DAY_USD", 1e-7)
    v2 = e.reward_ledger_plan_value(SLUG, mk, plan, D("0.01"), now)
    assert v2["payable_usd"] == pytest.approx(
        v2["theoretical_usd"] * v2["calibration_applied"], rel=1e-6)
    assert 0 < v2["payable_usd"] < v2["theoretical_usd"]


def _scenario(e, v, box):
    box["prob"] = dict(PROB)
    a = _run(e, v, 3)
    box["prob"] = dict(PROB, lo=D("0.465"))  # 0.48 / 0.47 lose admission
    b = _run(e, v, 2)
    box["prob"] = dict(PROB)                 # and are re-admitted
    c = _run(e, v, 2)
    return a, b, c


def test_brain_flag_off_never_reaches_the_brain(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.delenv("PMUS_L5_BRAIN", raising=False)

    def boom(*a, **k):
        raise AssertionError("brain reached with the flag off")
    monkeypatch.setattr(e, "l5_brain_shadow", boom)
    monkeypatch.setattr(e, "l5_brain_state", boom)
    assert _scenario(e, v, box)[0][0][0]
    assert "_brain" not in e.__dict__


def test_brain_on_executes_exactly_what_brain_off_does(bb, monkeypatch,
                                                       capsys):
    """PR #254 behaviour kept: every admitted addition has a positive
    all-fill edge and fits, so the chooser keeps them all. With the ledger
    on as well, the orders are still the same; the log is richer."""
    e, v, box = bb
    monkeypatch.delenv("PMUS_L5_BRAIN", raising=False)
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    off = _scenario(e, v, box)
    _reset(e, v)
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    assert _scenario(e, v, box) == off       # (c) brain as PR #254
    _reset(e, v)
    e.__dict__.pop("_brain", None)
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_FETCH", False)
    capsys.readouterr()
    box["feed"]()
    assert _scenario(e, v, box) == off       # (d) brain + ledger
    dec = _lines(capsys, "L5_BRAIN_DECISION")
    assert dec and all(d["executed"] == "chosen_only" and
                       d["wider_set_executed"] is False and
                       d["act_on"] is False for d in dec)
    d0 = dec[0]
    assert d0["chosen"] == d0["admitted"] and len(d0["chosen"]) == 4
    assert d0["score"]["reward_in_acting_choice"] is False
    assert D(d0["score"]["trading_usd"]) > 0
    for part in ("inventory", "pending", "capital", "adverse_selection",
                 "reward", "competitiveness", "alternatives"):
        assert part in d0["state"], part
    cap = d0["state"]["capital"]
    assert D(cap["per_market_room_usd"]) > 0
    assert "campaign_spend_room_usd" in cap and \
        "total_unpaired_room_usd" in cap and "one_sided_room_usd" in cap
    assert d0["state"]["reward"]["on"] is True
    # the NO side was refused by the admission inequality: SEEN, classed
    # tactical, evaluated (negative edge), NOT executed
    no = [r for r in d0["rejected"] if r["kind"] == "refused_level"
          and r["plan"][0][0] == "NO"]
    assert no and all(r["gate_class"] == ["TACTICAL_ECONOMIC"] and
                      r["refused_by"] == ["bb_negative_edge"] and
                      D(r["trading_usd"]) < 0 and
                      r["verdict"] == "tactical_gate_brain_act_off"
                      for r in no)
    assert all(o["side"] == "YES" for o in v.orders.values())


def test_reward_terms_and_alternatives_change_the_log_not_the_orders(
        bb, monkeypatch, capsys):
    e, v, box = bb
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    base = _scenario(e, v, box)
    _reset(e, v)
    e.__dict__.pop("_brain", None)
    # everything that could tempt it, with ACT off: ledger on and
    # CALIBRATED, a minimum of nothing, other candidate markets
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_FETCH", False)
    monkeypatch.setattr(M, "REWARD_LEDGER_CAL_MIN_ROWS", 0)
    monkeypatch.setattr(M, "REWARD_LEDGER_SNAP_S", 0.0)
    monkeypatch.setattr(M, "RN1_REWARD_MIN_DAY_USD", 1e-9)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)
    monkeypatch.setattr(M, "L5_BRAIN_LOG_S", 0.0)
    e._rank_watch = ["aec-nba-alt-one-2026-11-30", SLUG]
    e._rank_cache = {"aec-nba-alt-one-2026-11-30":
                     (0.0, {"net": D("0.05"), "why": None})}
    e.step_market(SLUG)
    t0 = time.time() + 30
    _measure(e, v, box, t0)
    day = e._rl_day(t0)[0]
    e.reward_ledger_rows([{"marketSlug": SLUG, "date": day,
                           "status": "PAID", "reward": 0.01,
                           "programType": "liquidityProgram"}], t0 + 60)
    _reset_keep = dict(e.b.d["reward_ledger"])
    _reset(e, v)
    e.b.d["reward_ledger"] = _reset_keep
    e.__dict__.pop("_brain", None)
    capsys.readouterr()

    real = e.reward_ledger_plan_value

    def later(slug, mk, plan, tick, now):       # ledger book stays fresh
        box["feed"]()
        e._rl_book(slug, now)
        return real(slug, mk, plan, tick, now)
    monkeypatch.setattr(e, "reward_ledger_plan_value", later)
    box["feed"]()
    assert _scenario(e, v, box) == base
    dec = _lines(capsys, "L5_BRAIN_DECISION")
    assert dec and all(d["act_on"] is False and d["act"] is None and
                       d["wider_set_executed"] is False for d in dec)
    alts = [r for d in dec for r in d["rejected"]
            if r["kind"] == "other_market"]
    assert alts and alts[0]["market"] == "aec-nba-alt-one-2026-11-30"
    assert alts[0]["verdict"] == "tactical_gate_brain_act_off"
    assert any(d["state"]["reward"]["calibration"]["applied"] > 0
               for d in dec)
    assert all(d["score"]["reward_in_acting_choice"] is False for d in dec)


def test_a_failing_or_slow_brain_log_never_changes_orders(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.delenv("PMUS_L5_BRAIN", raising=False)
    off = _scenario(e, v, box)
    _reset(e, v)
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    monkeypatch.setattr(e, "_l5_brain_shadow", lambda *a, **k: 1 / 0)
    assert _scenario(e, v, box) == off
    assert e._brain["stats"]["errors"] >= 1
    _reset(e, v)
    e.__dict__.pop("_brain", None)
    monkeypatch.setattr(M, "L5_BRAIN_BUDGET_MS", 5.0)
    monkeypatch.setattr(M, "L5_BRAIN_BACKOFF_S", 3600.0)
    calls = []

    def slow(*a, **k):
        calls.append(1)
        time.sleep(0.03)
    monkeypatch.setattr(e, "_l5_brain_shadow", slow)
    t = time.perf_counter()
    assert _scenario(e, v, box) == off
    assert len(calls) == 1 and time.perf_counter() - t < 1.0
    assert e._brain["stats"]["budget_overruns"] == 1
    assert e._brain["stats"]["budget_skips"] >= 1


def test_brain_makes_no_request_and_is_within_its_time_budget(
        bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_FETCH", False)
    monkeypatch.setattr(M, "L5_BRAIN_LOG_S", 0.0)
    box["feed"]()
    _scenario(e, v, box)
    assert box["gets"] == []
    st = e._brain["stats"]
    assert st["logged"] >= 3 and st["errors"] == 0
    assert st["ms_max"] < M.L5_BRAIN_BUDGET_MS
    assert e._rl["stats"]["public_requests_by_ledger"
                          if False else "book_fetches"] == 0


# ============================================================ ACT mode
@pytest.fixture
def act(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)
    monkeypatch.setattr(M, "L5_BRAIN_LOG_S", 0.0)
    sent = []
    real = e.place

    def place(slug, side, px, qty, stage, *a, **k):
        # EVERY order the brain lets through is admissible on its own
        adm = M.Engine.best_bid_admit(box["prob"], side, px, 0)
        assert adm["ok"], adm
        assert D(str(qty)) <= M.BEST_BID_MAX_QTY and \
            D(str(qty)) == D(str(qty)).to_integral_value() and \
            D(str(qty)) >= 1
        assert M.RN1.PX_MIN <= D(str(px)) <= M.RN1.PX_MAX
        sent.append((side, str(px), str(qty)))
        return real(slug, side, px, qty, stage, *a, **k)
    monkeypatch.setattr(e, "place", place)
    box["sent"] = sent
    return e, v, box


def _markouts(e, n, value, slug="aec-x-old-game"):
    mk = e.b.m(slug)
    mk["done"] = True
    mk["markouts"] = [{"qty": "2", "side": "YES", "phase": None,
                       "h": {"30": {"markout": value}}} for _ in range(n)]


def test_act_plans_are_only_sub_plans_of_the_admitted_set():
    adm = [("YES", "0.48", 2), ("NO", "0.45", 2)]
    plans = AS.act_plans(adm)
    assert len(plans) == 8 and plans[0] == (("YES", D("0.48"), D(2)),
                                            ("NO", D("0.45"), D(2)))
    assert all(AS.act_valid(pl, adm, 1, 2) for pl in plans)
    assert {q for pl in plans for _s, _p, q in pl} == {D(1), D(2)}
    # eight levels: bounded, all-or-nothing per level
    big = [("YES", "0.%d" % (40 + i), 2) for i in range(8)]
    assert len(AS.act_plans(big)) == 255
    # the venue minimum is respected
    assert all(q == 2 for pl in AS.act_plans(adm, min_qty=2)
               for _s, _p, q in pl)
    for bad in ([("YES", "0.49", 2)], [("YES", "0.48", 3)],
                [("YES", "0.48", "1.5")], [("YES", "0.48", 0)],
                [("YES", "0.48", 1), ("YES", "0.48", 1)]):
        assert not AS.act_valid(bad, adm, 1, 2), bad
    assert not AS.act_valid([("YES", "0.48", 2)], adm, 1, 1)


def test_act_evaluate_can_prefer_a_smaller_size_or_a_single_side():
    adm = [("YES", "0.48", 2), ("NO", "0.45", 2)]
    k1, k2 = ("YES", D("0.48")), ("NO", D("0.45"))
    ctx = {"edge": {k1: "0.06", k2: "0.03"}, "as": {k1: "0.01", k2: "0.05"},
           "fill": {k1: 0.5, k2: 0.5}, "reward": None,
           # convex risk: the second contract of a level costs more
           "risk": lambda pl: sum((D("0.01") * q * q for _s, _p, q in pl),
                                  D(0)),
           "req_cost_per_order": "0"}
    d = AS.choose_plan(AS.act_plans(adm), lambda pl: AS.act_evaluate(pl, ctx),
                       lambda pl: True)
    # NO has a negative edge after measured adverse selection: left out;
    # YES: 1 contract (0.025 - 0.01) beats 2 (0.05 - 0.04)
    assert d["plan"] == (("YES", D("0.48"), D(1)),)
    # a reward can never rescue the negative-edge side
    ctx["reward"] = lambda pl: D(5) if any(s == "NO" for s, _p, _q in pl) \
        else D(0)
    d = AS.choose_plan([(("NO", D("0.45"), D(2)),)],
                       lambda pl: AS.act_evaluate(pl, ctx), lambda pl: True)
    assert d["plan"] == ()


def test_act_with_nothing_measured_sends_exactly_the_admitted_set(
        act, monkeypatch, capsys):
    e, v, box = act
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)
    base = _scenario(e, v, box)
    sent_base = list(box["sent"])
    _reset(e, v)
    box["sent"].clear()
    e.__dict__.pop("_brain", None)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)
    capsys.readouterr()
    assert _scenario(e, v, box) == base and box["sent"] == sent_base
    dec = _lines(capsys, "L5_BRAIN_DECISION")
    acts = [d["act"] for d in dec if d["act"]]
    assert acts and all(a["why"] == "admitted_set" and
                        a["reward_in_choice"] is False and
                        a["adverse_selection"]["basis"] ==
                        "configured_allowance" for a in acts)
    assert e._brain_act["invalid"] == 0 and e._brain_act["errors"] == 0


def test_act_drops_levels_whose_measured_adverse_selection_eats_the_edge(
        act, capsys):
    e, v, box = act
    # 25 fills of this sport lost 6.5c in 30 s: the touch (edge 6c) no
    # longer pays; one tick back (7c) and deeper still do
    _markouts(e, 25, -0.065)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.45", "2"), ("YES", "0.46", "2"),
                          ("YES", "0.47", "2")]
    d = _lines(capsys, "L5_BRAIN_DECISION")[-1]
    assert d["act"]["why"] == "sub_plan"
    assert d["act"]["adverse_selection"]["basis"] == "measured_markout_30s"
    assert d["act"]["adverse_selection"]["n"] == 25
    lv = {x["px"]: x for x in d["act"]["per_level"]}
    assert lv["0.48"]["sent_qty"] == "0" and lv["0.47"]["sent_qty"] == "2"
    assert len(d["admitted"]) == 4 and len(d["chosen"]) == 3
    # too few fills: the configured allowance stands, nothing is dropped
    _reset(e, v)
    e.b.m("aec-x-old-game")["markouts"] = \
        e.b.m("aec-x-old-game")["markouts"][:19]
    e.step_market(SLUG)
    assert len(resting(v)) == 4


def test_act_holds_when_the_priced_risk_exceeds_the_edge(act, monkeypatch,
                                                         capsys):
    e, v, box = act
    monkeypatch.setattr(M, "L5_BRAIN_RISK_COST_PER_USD", D("1"))
    e.step_market(SLUG)
    assert resting(v) == [] and box["sent"] == []
    d = _lines(capsys, "L5_BRAIN_DECISION")[-1]
    assert d["act"]["why"] == "hold" and d["chosen"] == []
    # the request cost of churn is an input as well
    _reset(e, v)
    monkeypatch.setattr(M, "L5_BRAIN_RISK_COST_PER_USD", D("0"))
    monkeypatch.setattr(M, "L5_BRAIN_REQ_COST_USD", D("1"))
    e.step_market(SLUG)
    assert resting(v) == []
    d = _lines(capsys, "L5_BRAIN_DECISION")[-1]
    assert D(d["act"]["req_cost_per_order_usd"]) >= 1
    assert "expected_cancels_per_order" in d["state"]["request_cost"]


def test_reward_is_inert_in_act_until_the_ledger_is_calibrated(
        act, monkeypatch):
    e, v, box = act
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_FETCH", False)
    monkeypatch.setattr(M, "REWARD_LEDGER_SNAP_S", 0.0)
    monkeypatch.setattr(M, "RN1_REWARD_MIN_DAY_USD", 1e-9)
    calls = []
    real = e.reward_ledger_plan_value

    def spy(slug, mk, plan, tick, now):
        calls.append(len(plan))
        return real(slug, mk, plan, tick, now)
    monkeypatch.setattr(e, "reward_ledger_plan_value", spy)
    monkeypatch.setattr(e, "l5_brain_shadow", lambda *a, **k: None)
    box["feed"]()
    e.step_market(SLUG)
    assert len(resting(v)) == 4 and calls == []       # uncalibrated: 0
    assert e._brain_act["n"] == 1
    # calibrated: the reward term is read (and still only among admitted)
    _reset(e, v)
    monkeypatch.setattr(M, "REWARD_LEDGER_CAL_MIN_ROWS", 0)
    monkeypatch.setattr(
        e, "_rl_cached", lambda now: {"reconcile": {"calibration":
                                                    {"applied": 0.5}}})
    e.step_market(SLUG)
    assert calls and len(resting(v)) == 4


def test_act_can_never_send_what_the_gates_did_not_admit(act, monkeypatch):
    e, v, box = act
    for bad in ((("YES", D("0.49"), D(2)),),          # a price not admitted
                (("YES", D("0.48"), D(3)),),          # above the size cap
                (("NO", D("0.50"), D(2)),)):          # the refused side
        _reset(e, v)
        box["sent"].clear()
        monkeypatch.setattr(AS, "choose_plan",
                            lambda plans, ev, fits, bad=bad, **k:
                            {"plan": bad, "net_lower": D(1)})
        e.__dict__.pop("_brain_act", None)
        # (the PR's own chooser call is replaced too: it returns `bad`
        # first; ACT then refuses it and keeps what was admitted)
        e.step_market(SLUG)
        assert sorted(box["sent"]) == [("YES", "0.45", "2"),
                                       ("YES", "0.46", "2"),
                                       ("YES", "0.47", "2"),
                                       ("YES", "0.48", "2")]
        assert e._brain_act["invalid"] == 1


def test_act_error_keeps_the_admitted_set(act, monkeypatch):
    e, v, box = act
    monkeypatch.setattr(e, "l5_brain_as_usd", lambda slug: 1 / 0)
    e.step_market(SLUG)
    assert len(resting(v)) == 4 and e._brain_act["errors"] == 1


def test_act_widens_the_level_set_to_0_3_and_only_with_both_flags(
        act, monkeypatch):
    e, v, box = act
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0,))
    e.step_market(SLUG)
    assert [p for _s, p, _q in resting(v)] == ["0.45", "0.46", "0.47",
                                               "0.48"]
    _reset(e, v)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)     # brain only: as D
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    _reset(e, v)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)      # ACT without brain
    e.__dict__.pop("_brain_act", None)
    monkeypatch.delenv("PMUS_L5_BRAIN")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]
    assert "_brain_act" not in e.__dict__


def test_act_releases_a_flat_empty_slot_sooner_for_a_better_candidate(
        act, monkeypatch, capsys):
    e, v, box = act
    box["prob"] = dict(PROB, lo=D("0.30"), hi=D("0.70"))   # nothing admits
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    assert resting(v) == [] and not mk["done"]
    mk["idle_since"] = time.time() - 60                    # < 120 s
    e.step_market(SLUG)
    assert not mk["done"]                                  # no alternative
    e._rank_watch = ["aec-nba-alt-one-2026-11-30"]
    e._rank_cache = {"aec-nba-alt-one-2026-11-30":
                     (0.0, {"net": D("0.03"), "why": None})}
    capsys.readouterr()
    e.step_market(SLUG)
    assert mk["done"] and mk.get("released_flat")
    rel = _lines(capsys, "L5_BRAIN_RELEASE")
    assert rel and rel[0]["alternative"]["slug"].startswith("aec-nba-alt")
    # never with inventory or an order resting: that path is untouched
    _reset(e, v)
    box["prob"] = dict(PROB)
    e.step_market(SLUG)
    e.b.m(SLUG)["idle_since"] = time.time() - 60
    e.step_market(SLUG)
    assert not e.b.m(SLUG)["done"] and len(resting(v)) == 4
