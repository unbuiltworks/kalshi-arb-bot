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


@pytest.fixture(autouse=True)
def _one_era(monkeypatch):
    """These tests predate controller eras: every stored observation is
    taken as the current strategy's and nothing decays with time. Era and
    recency weighting are tested in tests/test_l5_brain_allocation.py."""
    monkeypatch.setattr(M.Engine, "_l5_era",
                        staticmethod(lambda mk, o, t: "ladder"))
    monkeypatch.setattr(M, "L5_BRAIN_HALF_LIFE_S", 0.0)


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
    for w in ("bb_negative_edge", "net_not_positive", "open_ev_gate",
              "safety:max_markets", "bb_price_band", "economic:level_excess"):
        assert AS.gate_class(w) == "TACTICAL_ECONOMIC", w
    for w in ("safety:intl_guard:stale", "safety:submission_lock",
              "bb_caps", "bb_would_cross", "safety:bb_no_fair",
              "bb_pair_cap", "bb_pause:vol_pause", "safety:jump_pause",
              "open_pace",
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
         "executable": False, "refused_by": ["max_markets"],
         "trading": "0.20", "reward_payable": 0.5, "fits_caps": True},
        {"id": "h", "kind": "refused_level", "plan": (("NO", "0.44", 2),),
         "executable": False, "refused_by": ["safety:intl_guard:x"],
         "trading": "9", "reward_payable": 9.0, "fits_caps": True},
        {"id": "c", "kind": "refused_level", "plan": (("NO", "0.43", 2),),
         "executable": False, "refused_by": ["net_not_positive"],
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
    # both figures are reported rounded to 8 decimals; the projection
    # covers the rest of the reward day, so late in the day it is small and
    # that rounding exceeds a relative 1e-6. Exact to the output quantum:
    assert v2["payable_usd"] == pytest.approx(
        v2["theoretical_usd"] * v2["calibration_applied"], rel=1e-6,
        abs=1e-8)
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
    assert dec and all(d["act_on"] is False and
                       (d["act"] is None or d["act"]["executed"] is False)
                       and d["wider_set_executed"] is False for d in dec)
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


def _markouts(e, values, slug="aec-x-old-game", t0=1_000_000.0, gap=1000.0,
              h="120"):
    """Fills of the same sport as SLUG, `gap` s apart (one cluster each)."""
    mk = e.b.m(slug)
    mk["done"] = True
    base = len(mk.setdefault("markouts", []))
    for i, v_ in enumerate(values):
        mk["markouts"].append({
            "qty": "2", "side": "YES", "phase": None, "px": "0.40",
            "order_id": "old%d" % (base + i), "t": t0 + (base + i) * gap,
            "h": {h: {"markout": v_}}})
    return mk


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
    assert acts and all(
        a["why"] == "admitted_set" and a["reward_in_choice"] is False and
        a["executed"] is True and all(
            x["basis"] == "configured_allowance" and x["weight"] == 0.0
            for x in a["learned_estimates_used"]["adverse_selection"])
        for a in acts)
    assert e._brain_act["invalid"] == 0 and e._brain_act["errors"] == 0


def test_act_drops_levels_whose_learned_adverse_selection_eats_the_edge(
        act, capsys):
    e, v, box = act
    # 40 separate fills of this sport lost 12c within the horizon: the
    # learned cost (shrunk, stepped, bounded) rises to about 7.3c. The
    # touch (edge 6c) and the next level (7c) no longer pay; deeper do.
    _markouts(e, [-0.12] * 40)
    e._l5_brain_learn(time.time())
    asd = e.l5_brain_as_usd(SLUG, 0)
    assert asd["basis"].startswith("learned_markout") and asd["n_eff"] == 40
    assert 0.07 < asd["usd"] < 0.076 and asd["weight"] == pytest.approx(
        40 / 70, abs=1e-3)
    # PR #254's policy gets the fact "negative_markouts" -> "reduce":
    # levels 1-3, one contract; the chooser then drops what still loses
    assert e.l5_brain_facts(SLUG) == {"negative_markouts": True}
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.45", "1"), ("YES", "0.46", "1")]
    d = _lines(capsys, "L5_BRAIN_DECISION")[-1]
    assert d["act"]["why"] == "sub_plan" and d["decision_id"]
    used = d["act"]["learned_estimates_used"]["adverse_selection"]
    assert used and all(x["n_eff"] == 40 and x["weight"] > 0.5 and
                        x["bucket"].startswith("x") for x in used)
    lv = {x["px"]: x for x in d["act"]["per_level"]}
    assert "0.48" not in lv                       # the policy removed it
    assert lv["0.47"]["sent_qty"] == "0" and lv["0.46"]["sent_qty"] == "1"
    assert len(d["admitted"]) == 4 and len(d["chosen"]) == 2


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


def test_act_never_widens_the_engine_level_set(act, monkeypatch):
    """The acting brain chooses among the levels the ENGINE quotes
    (PMUS_BEST_BID_LEVELS); PMUS_L5_BRAIN_ACT_LEVELS can only narrow."""
    e, v, box = act
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0,))
    assert M.L5_BRAIN_ACT_LEVELS is None
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]        # one level stays one
    _reset(e, v)
    monkeypatch.setattr(M, "L5_BRAIN_ACT_LEVELS", (0, 1, 2, 3))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "2")]        # asked wider: ignored
    assert any("PMUS_L5_BRAIN_ACT_LEVELS" in w
               for w in M.l5_brain_config()["warnings"])
    _reset(e, v)
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    monkeypatch.setattr(M, "L5_BRAIN_ACT_LEVELS", (1, 2))
    e.step_market(SLUG)                                # narrowed
    assert [p for _s, p, _q in resting(v)] == ["0.46", "0.47"]
    _reset(e, v)
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0,))
    monkeypatch.setattr(M, "L5_BRAIN_ACT_LEVELS", None)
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


# ================================== learning: observe -> ... -> adapt
AS_CFG = dict(k=30, min_n=8, step=0.002, lo=0.005, hi=0.10, down_min_n=40)


def test_three_bad_fills_do_not_move_the_estimate():
    """Production today: 3 fills, 5-minute markouts -8.5c / -2.5c / -1.5c.
    Below the minimum sample the estimate IS the prior: it moves by 0."""
    b = None
    for x in (0.085, 0.025, 0.015):
        b = AS.learn_update(b, x, 0.01, **AS_CFG)
    assert b["n"] == 3 and b["w"] == 0.0 and b["est"] == 0.01
    assert abs(b["est"] - 0.01) < 0.0005          # the stated bound
    # and once the sample exists it moves slowly: shrunk and stepped
    for _ in range(5):
        b = AS.learn_update(b, 0.085, 0.01, **AS_CFG)
    assert b["n"] == 8 and 0.01 < b["est"] <= 0.01 + 0.002
    assert b["w"] == pytest.approx(8 / 38)


def test_cost_rises_with_the_sample_but_falls_below_prior_only_with_more():
    up = down = None
    for _ in range(12):
        up = AS.learn_update(up, 0.05, 0.01, **AS_CFG)
        down = AS.learn_update(down, 0.0, 0.01, **AS_CFG)
    assert up["est"] > 0.01                       # worse: may rise at n >= 8
    assert down["est"] == 0.01 and down["w"] == 0.0   # better: not yet
    for _ in range(28):
        down = AS.learn_update(down, 0.0, 0.01, **AS_CFG)
    assert down["n"] == 40 and 0.005 <= down["est"] < 0.01
    # hard bounds, whatever the data says
    hi = None
    for _ in range(500):
        hi = AS.learn_update(hi, 5.0, 0.01, **AS_CFG)
    assert hi["est"] == 0.10


def test_adversarial_stored_values_are_clamped_on_read():
    for bad in ({"n": 1e12, "mean": -9, "est": -5},
                {"n": "x", "mean": None, "est": float("nan")},
                {"n": -3, "est": float("inf")}, "junk", None, [1, 2]):
        c = AS.learn_clean(bad, 0.01, 0.005, 0.10, 40)
        assert 0.005 <= c["est"] <= 0.10 and c["n"] >= 0
    # below the prior without the sample: the prior
    assert AS.learn_clean({"n": 3, "est": 0.005}, 0.01, 0.005, 0.10, 40)[
        "est"] == 0.01
    assert AS.learn_clean({"n": 50, "est": 0.006}, 0.01, 0.005, 0.10, 40)[
        "est"] == 0.006


def test_rate_estimate_never_rises_without_events():
    kw = dict(prior_exposure=20, min_exposure=5, lo=0.005, hi=2.0)
    assert AS.rate_estimate(0, 2, 0.1, **kw)["est"] == 0.1      # too little
    prev = 0.1
    for hours in (5, 50, 500, 5000):
        r = AS.rate_estimate(0, hours, 0.1, **kw)
        assert r["est"] <= prev and r["est"] >= 0.005
        prev = r["est"]
    assert AS.rate_estimate(30, 100, 0.1, **kw)["est"] == pytest.approx(
        (2 + 30) / 120)


def test_cancel_classes():
    for w in ("safety:intl_guard:not_cheap", "safety:bb_no_fair",
              "safety:vol_pause", "safety:submission_lock",
              "best_bid:safety:pilot_loss_stop", "anything_unknown"):
        assert AS.cancel_class(w) == "mandatory_safety", w
    assert AS.cancel_class("economic:admission_fails") == \
        "mandatory_admission"
    for w in ("level_excess", "economic:progressive_step",
              "brain:edge_below_learned_adverse_selection"):
        assert AS.cancel_class(w) == "discretionary", w


def test_tactic_switch_needs_evidence_and_dwell_and_does_not_thrash():
    kw = dict(min_orders=8, dwell_s=600, rest_min_s=20, mandatory_share=0.7,
              hold_s=300)
    bad = {"mode": "normal", "since": 0.0, "n": 10, "rest_s": 100.0,
           "mand": 9, "disc": 1, "fills": 0}
    assert AS.tactic_verdict(bad, 599.0, **kw)["to"] == "normal"    # dwell
    assert AS.tactic_verdict(dict(bad, n=7), 900.0, **kw)["to"] == "normal"
    assert AS.tactic_verdict(bad, 900.0, **kw)["to"] == "hold"
    assert AS.tactic_verdict(dict(bad, fills=1), 900.0, **kw)["to"] == \
        "normal"                                   # it filled: productive
    assert AS.tactic_verdict(dict(bad, rest_s=900.0), 900.0, **kw)["to"] \
        == "normal"                                # it rested: productive
    hold = {"mode": "hold", "since": 1000.0}
    assert AS.tactic_verdict(hold, 1299.0, **kw)["to"] == "hold"
    assert AS.tactic_verdict(hold, 1300.0, **kw)["to"] == "normal"


@pytest.fixture
def learn(act, monkeypatch):
    e, v, box = act
    monkeypatch.setattr(M, "L5_BRAIN_OUTCOME_S", 0.0)
    return e, v, box


def test_correlated_fills_are_one_observation_and_never_learned_twice(
        learn):
    e, v, box = learn
    # two fills of one market 12 s apart (aec-atp-willei-dieflo 17:00:22),
    # one elsewhere: 2 effective observations, not 3
    mk = _markouts(e, [-0.085], slug="aec-x-a-b", t0=6000.0)
    mk["markouts"].append(dict(mk["markouts"][0], order_id="twin",
                               t=6012.0,
                               h={"120": {"markout": -0.025}}))
    _markouts(e, [-0.015], slug="aec-x-c-d", t0=9000.0)
    e._l5_brain_learn(1e6)
    b = e.b.d["l5_brain"]["as"]["x"]
    assert b["n"] == 2 and e._brain_learn["correlated_skipped"] == 1
    assert b["est"] == 0.01                        # n = 2: the prior
    # the same outcomes again (a replay, a restart): nothing is added
    for _ in range(3):
        e._l5_brain_learn(1e6 + 1)
    assert e.b.d["l5_brain"]["as"]["x"]["n"] == 2
    assert e._brain_learn["observations"] == 2


def test_learned_state_survives_restart_is_bounded_and_dedups(learn,
                                                              tmp_path):
    e, v, box = learn
    _markouts(e, [-0.12] * 40)
    e._l5_brain_learn(time.time())
    est = e.l5_brain_as_usd(SLUG, 0)["usd"]
    assert est > 0.07
    e.b.save()
    e2 = M.Engine(v, M.Book(e.b.path))
    assert e2.l5_brain_as_usd(SLUG, 0)["usd"] == est
    e2._l5_brain_learn(time.time())                # replay after restart
    assert e2.b.d["l5_brain"]["as"]["x"]["n"] == 40
    # bounded
    st = e2.l5_brain_store()
    for i in range(5000):
        AS.ring_add(st["seen"], "k%d" % i, M.L5_BRAIN_MAX_SEEN)
        st["as"]["b%d" % i] = {"n": 1, "mean": 0.0, "est": 0.01, "t": i}
    e2._l5_brain_learn(time.time())
    assert len(st["seen"]) <= M.L5_BRAIN_MAX_SEEN
    assert len(st["as"]) <= M.L5_BRAIN_MAX_BUCKETS
    mk = e2.b.m(SLUG)
    for i in range(300):
        mk["orders"]["zz%d" % i] = {"side": "YES", "px": "0.40",
                                    "qty": "2", "open": True}
        e2.l5_brain_track(SLUG, mk, "d%07d" % i, set(mk["orders"]) -
                          {"zz%d" % i}, {"YES": D("0.48"), "NO": D("0.50")},
                          D("0.01"), 1.0, None)
    assert len(st["dec"]) <= M.L5_BRAIN_MAX_DECISIONS


def test_outcome_of_decision_n_changes_the_inputs_of_a_later_decision(
        learn, monkeypatch, capsys):
    e, v, box = learn
    monkeypatch.setattr(M, "L5_BRAIN_MIN_N", 1.0)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)       # logs only here
    e.step_market(SLUG)
    d1 = _lines(capsys, "L5_BRAIN_DECISION")[-1]
    did = d1["decision_id"]
    assert did and all(x["basis"] == "configured_allowance" for x in
                       d1["act"]["learned_estimates_used"][
                           "adverse_selection"])
    mk = e.b.m(SLUG)
    oid = next(k for k, o in mk["orders"].items() if o["px"] == "0.48"
               or str(o["px"]) == "0.48")
    assert mk["orders"][oid]["brain"] == did
    assert mk["orders"][oid]["brain_ticks"] == 0
    # the touch order fills and is marked 6c against us 2 minutes later
    now = time.time()
    v.orders[oid].update(filled=v.orders[oid]["qty"], open=False)
    mk["orders"][oid].update(open=False, filled="2")
    mk.setdefault("markouts", []).append({
        "qty": "2", "side": "YES", "px": "0.48", "order_id": oid,
        "t": now, "phase": None,
        "h": {"30": {"markout": -0.03}, "120": {"markout": -0.06},
              "300": {"missed": True}}})
    for o_id, o in mk["orders"].items():                # the rest: pulled
        if o.get("open"):
            v.orders[o_id]["open"] = False
            o["open"] = False
    e.l5_brain_outcomes(now + 500)
    out, = _lines(capsys, "L5_BRAIN_OUTCOME")
    assert out["decision_id"] == did and D(out["filled_contracts"]) == 2
    rows = {r["order_id"]: r for r in out["orders"]}
    assert rows[oid]["markout"] == {"30": -0.03, "120": -0.06}
    assert rows[oid]["cancel_class"] is None and rows[oid]["rested_s"] >= 0
    assert all(r["cancel_class"] == "mandatory_safety:outside_ladder"
               for k, r in rows.items() if k != oid)
    assert "reward_qualifying_contract_s" in out and out["forecast"]
    # scored once, whatever happens next
    e.l5_brain_outcomes(now + 600)
    assert _lines(capsys, "L5_BRAIN_OUTCOME") == []
    # ... and decision N+1 uses the estimate that outcome produced
    e.step_market(SLUG)
    d2 = _lines(capsys, "L5_BRAIN_DECISION")[-1]
    used = d2["act"]["learned_estimates_used"]["adverse_selection"]
    l0 = [x for x in used if x["bucket"].endswith("L0")]
    assert l0 and l0[0]["basis"] == "learned_markout_120s" and \
        l0[0]["n_eff"] == 1 and 0.01 < l0[0]["usd"] <= 0.012
    assert d2["decision_id"] != did


def test_no_fills_for_a_long_time_loosens_nothing(learn, monkeypatch):
    e, v, box = learn
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    e.b.d["reward_ledger"] = {"mk": {SLUG: {"rest_cs": 3600.0 * 2000,
                                            "fills_c": 0.0}},
                              "periods": {}, "rows": {}}
    fr = e.l5_brain_fill_rate(SLUG)
    assert fr["est"] < M.L5_BRAIN_FILL_PRIOR_PER_H      # lower, not higher
    assert fr["est"] >= M.L5_BRAIN_FILL_PRIOR_PER_H / 20
    e.l5_brain_outcomes(time.time())
    a = e.l5_brain_as_usd(SLUG, 0)
    assert a["usd"] == float(M.BEST_BID_AS_USD) and a["weight"] == 0.0
    assert e.l5_brain_tactic(SLUG) == "normal"
    # and what is sent is still exactly the admitted set
    e.step_market(SLUG)
    assert len(resting(v)) == 4


def test_scorecards_are_separate(learn, monkeypatch):
    e, v, box = learn
    _markouts(e, [-0.12] * 40)                          # execution only
    e._l5_brain_learn(time.time())
    assert e.l5_brain_econ() == {}
    assert e.b.d["l5_brain"]["as"]["x"]["n"] == 40
    # settled results and PAID rewards: economics only
    for i in range(6):
        mk = e.b.m("aec-x-s%d-t-2026-11-2%d" % (i, i))
        mk.update(done=True, settle_px="1", pos={"YES": "2", "NO": "0"},
                  cost={"YES": "0.80", "NO": "0"})
    e.b.d.setdefault("reward_ledger", {"periods": {}, "mk": {}})["rows"] = {
        "k": {"bucket": "paid", "usd": "0.60", "slug": "aec-x-s0-t"},
        "p": {"bucket": "pending", "usd": "9", "slug": "aec-x-s0-t"}}
    e._l5_brain_learn(time.time())
    e._l5_brain_learn(time.time())                      # once per market
    ec = e.l5_brain_econ()["x"]
    assert ec["settled_markets"] == 6
    assert ec["settled_trading_usd"] == pytest.approx(6 * 1.2)
    assert D(ec["paid_rewards_usd"]) == D("0.60")       # PENDING is not in
    assert ec["per_market_usd_shrunk"] == pytest.approx(
        (6 / 16) * (7.2 + 0.6) / 6, abs=1e-3)
    assert e.b.d["l5_brain"]["as"]["x"]["n"] == 40      # untouched


def test_with_act_off_learning_changes_the_log_not_the_orders(
        learn, monkeypatch, capsys):
    e, v, box = learn
    monkeypatch.delenv("PMUS_L5_BRAIN")
    off = _scenario(e, v, box)
    _reset(e, v)
    box["sent"].clear()
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)
    _markouts(e, [-0.12] * 40)
    e._l5_brain_learn(time.time())
    capsys.readouterr()
    assert _scenario(e, v, box) == off
    dec = _lines(capsys, "L5_BRAIN_DECISION")
    acts = [d["act"] for d in dec if d["act"]]
    assert acts and all(a["executed"] is False for a in acts)
    assert any(a["why"] == "sub_plan" for a in acts)    # it WOULD differ
    assert all(len(d["chosen"]) == len(d["admitted"]) for d in dec)


def test_every_gate_holds_with_an_adversarial_learned_state(
        learn, monkeypatch, capsys):
    """The state file edited to extremes: values are clamped, the brain
    still only sends sub-plans of the admitted set (the `act` fixture
    asserts admission, size and price band on every order placed)."""
    e, v, box = learn
    monkeypatch.delenv("PMUS_L5_BRAIN")
    off = _scenario(e, v, box)
    _reset(e, v)
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    for bad in ({"n": 1e12, "mean": -99, "est": -99},       # "free money"
                {"n": "NaN", "mean": "x", "est": None},
                {"n": 5, "mean": 0.0, "est": 0.0}):
        _reset(e, v)
        box["sent"].clear()
        e.b.d["l5_brain"] = {
            "as": {"x": dict(bad), "x|None": dict(bad),
                   "x|None|L0": dict(bad)},
            "tactic": {SLUG: {"mode": "everything", "since": "soon",
                              "n": -5}},
            "seq": "abc", "seen": {"not": "a list"}, "dec": [],
            "econ": {"x": {"markets": 1e9, "settled_pnl_usd": 1e12}}}
        a = e.l5_brain_as_usd(SLUG, 0)
        assert float(M.BEST_BID_AS_USD) / 2 <= a["usd"] <= \
            M.L5_BRAIN_AS_MAX_USD
        # a learned cost of ~0 admits NOTHING the gates did not admit
        assert _scenario(e, v, box) == off
        assert all(sd == "YES" and D(p) <= D("0.48") for sd, p, q in
                   box["sent"])
    # the other extreme: a huge learned cost can only remove orders
    _reset(e, v)
    box["sent"].clear()
    e.b.d["l5_brain"] = {"as": {"x": {"n": 1e9, "mean": 9, "est": 9}}}
    e.step_market(SLUG)
    assert resting(v) == [] and box["sent"] == []


def test_mandatory_cancels_fire_identically_with_act_and_learning(
        learn, monkeypatch, capsys):
    e, v, box = learn

    def run():
        box["prob"] = dict(PROB)
        e.step_market(SLUG)
        box["prob"] = dict(PROB, lo=D("0.495"))     # 0.48 fails admission
        e.step_market(SLUG)
        mid = resting(v)
        box["prob"] = None                          # no fair: everything
        e.step_market(SLUG)
        return mid, resting(v)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)
    base = run()
    c0 = _lines(capsys, "BEST_BID_CANCEL")
    _reset(e, v)
    e.__dict__.pop("_brain_cancels", None)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)
    # learned state that would love to keep everything
    e.b.d["l5_brain"] = {"as": {"x": {"n": 1e6, "mean": -1, "est": 0.0}}}
    assert run() == base and base[1] == []
    c1 = _lines(capsys, "BEST_BID_CANCEL")
    strip = lambda rows: [(r["side"], r["px"], r["reason"],   # noqa: E731
                           r["cancel_class"]) for r in rows]
    assert strip(c1) == strip(c0)
    assert [c for _s, _p, _r, c in strip(c1)] == \
        ["mandatory_admission"] + ["mandatory_safety"] * 3
    e.report()
    hb = _lines(capsys, "heartbeat")[-1]["l5_brain"]
    assert hb["cancels"] == {"mandatory_safety": 3,
                             "mandatory_admission": 1, "discretionary": 0}
    assert hb["on"] and hb["act"] and hb["learn"]


def test_act_manages_resting_orders_with_a_discretionary_cancel(
        learn, capsys):
    e, v, box = learn
    e.step_market(SLUG)
    assert len(resting(v)) == 4
    capsys.readouterr()
    # the sport's fills then turn out badly: the learned cost passes the
    # touch order's edge (6c) by more than the hysteresis
    _markouts(e, [-0.14] * 60)
    e._l5_brain_learn(time.time())
    assert e.l5_brain_as_usd(SLUG, 0)["usd"] > 0.07
    e.step_market(SLUG)
    c = _lines(capsys, "BEST_BID_CANCEL")
    assert c and all(r["cancel_class"] == "discretionary" and
                     r["reason"].startswith("brain:") for r in c)
    assert {r["px"] for r in c} >= {"0.48"}
    assert all(D(p) < D("0.48") for _s, p, _q in resting(v))
    assert e._brain_cancels["discretionary"] == len(c)
    assert e._brain_cancels["mandatory_safety"] == 0


def test_unproductive_tactic_switches_with_act_and_only_logs_without(
        learn, monkeypatch, capsys):
    e, v, box = learn
    now = time.time()
    rec = {"mode": "normal", "since": now - 700, "n": 10, "rest_s": 80.0,
           "mand": 9, "disc": 1, "fills": 0}
    e.b.m(SLUG)
    # ACT off: the would-be switch is logged, nothing changes
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)
    e.l5_brain_store()["tactic"][SLUG] = dict(rec)
    e.l5_brain_outcomes(now)
    assert e._brain_out.get("last_error") is None, e._brain_out
    t, = _lines(capsys, "L5_BRAIN_TACTIC")
    assert t["executed"] is False and t["to"] == "hold"
    assert e.l5_brain_tactic(SLUG) == "normal"
    e.step_market(SLUG)
    assert len(resting(v)) == 4
    # ACT on: the market is put on hold -- PR #254's policy gets the
    # "churn" fact and adds nothing; what rests is kept, not replaced
    for o in list(v.orders.values())[:1]:
        o["open"] = False
    for o in list(e.b.m(SLUG)["orders"].values())[:1]:
        o["open"] = False
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)
    e.l5_brain_store()["tactic"][SLUG] = dict(rec)
    e.l5_brain_outcomes(now + 1)
    t, = _lines(capsys, "L5_BRAIN_TACTIC")
    assert t["executed"] is True and t["from"] == "normal"
    assert e.l5_brain_tactic(SLUG) == "hold"
    assert e.l5_brain_facts(SLUG) == {"churn": True}
    box["sent"].clear()
    e.step_market(SLUG)
    assert box["sent"] == [] and len(resting(v)) == 3     # kept, not refilled
    # no thrash: an immediate second review changes nothing
    e.l5_brain_outcomes(now + 2)
    assert _lines(capsys, "L5_BRAIN_TACTIC") == []
    assert e.l5_brain_tactic(SLUG) == "hold"
    # the hold ends by itself after L5_BRAIN_TACTIC_HOLD_S
    e.l5_brain_outcomes(now + 2 + M.L5_BRAIN_TACTIC_HOLD_S)
    assert e.l5_brain_tactic(SLUG) == "normal"
    e.step_market(SLUG)
    assert len(resting(v)) == 4


# ================== the real Engine.run() loop, D ladder stress harness
@pytest.mark.parametrize("limits", ["current", "expanded"])
def test_real_loop_d_ladder_stress_holds_with_brain_act_and_learning(
        limits, tmp_path):
    """Config D ladder on the real main loop (all-fill world, lost answers,
    crash and restart, caps and the loss stop) with the ledger, the brain,
    ACT and learning ON. The harness's own invariants must pass, no order
    exceeds 2 contracts, the brain never returned a plan outside the
    admitted set, and decisions, outcomes and cancel classes are logged."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(M.__file__).resolve().parents[1]
    out = tmp_path / "log.txt"
    env = {k: v for k, v in os.environ.items() if not k.startswith("PMUS_")}
    env.update(AB_STRESS_LADDER="1", AB_LIMITS=limits, AB_PACE="30",
               AB_STEPS="300", AB_BOOK_OWN="1", AB_OUT=str(out),
               AB_ENV_JSON=json.dumps({
                   "PMUS_REWARD_LEDGER": "1", "PMUS_L5_BRAIN": "1",
                   "PMUS_L5_BRAIN_ACT": "1"}))
    r = subprocess.run(
        [sys.executable, str(root / "analysis/l5/sports/throughput/"
                             "flags_on_runtime.py")],
        cwd=root, env=env, capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    assert "PASS" in r.stdout
    rows = []
    for ln in out.read_text().splitlines():
        i = ln.find("{")
        if i >= 0:
            try:
                rows.append(json.loads(ln[i:]))
            except ValueError:
                pass
    orders = [x for x in rows if x.get("kind") == "ORDER"]
    assert orders and all(D(str(x["qty"])) <= 2 for x in orders)
    dec = [x for x in rows if x.get("kind") == "L5_BRAIN_DECISION"]
    assert dec and all(x["act_on"] is True for x in dec)
    assert all(len(x["chosen"]) <= len(x["admitted"]) for x in dec)
    adm = [{(a[0], a[1]) for a in x["admitted"]} for x in dec]
    assert all({(c[0], c[1]) for c in x["chosen"]} <= a_
               for x, a_ in zip(dec, adm))
    hb = [x["l5_brain"] for x in rows if x.get("kind") == "heartbeat"
          and x.get("l5_brain")][-1]
    assert hb["act_stats"]["invalid"] == 0 and hb["act_stats"]["errors"] == 0
    assert hb["outcomes"].get("errors", 0) == 0
    assert any(x.get("kind") == "L5_BRAIN_OUTCOME" for x in rows)
    canc = [x for x in rows if x.get("kind") == "BEST_BID_CANCEL"]
    assert canc and all(x["cancel_class"] in (
        "mandatory_safety", "mandatory_admission", "discretionary")
        for x in canc)
