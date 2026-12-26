"""DYNAMIC ACTION EVALUATION (`src/l5_action_value.py`, `Params.action_eval`).

Evaluation only. What these pin:

1. OFF IS IDENTICAL: action_eval False is byte-identical to today, no key.
2. ON NEVER CHANGES AN ORDER: the plan (orders, refusals, everything but the
   evaluation's own key) is identical with it on; a failure inside it is
   reported, never raised.
3. WHOLE-POSITION WORST CASE over every fill state of the working orders.
4. HARD LIMITS make a candidate infeasible; STATIC rules are only labelled.
5. With the default (zero-edge) model no maker buy has positive EV, so the
   best action is HOLD unless a taker is under fair; a calibrated reward makes
   a maker buy positive and the rule that blocks it is named.
6. ENV: only the exact spelling SHADOW turns it on.
"""
from __future__ import annotations

import random
from decimal import Decimal as D

from src import l5_action_value as AV
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_late_extend_cutoff import LOCK, _state
from tests.test_l5_btc5m_one_sided_control import inv, live_params  # noqa

I0 = {AV.UP: (D(0), D(0)), AV.DOWN: (D(0), D(0))}
BOOK = {"bid": "0.48", "ask": "0.50", "bid_shares": "50", "ask_shares": "50"}
LIM = {"side_cap_usd": D("0.30"), "unmatched_cap_usd": D("0.10"),
       "window_loss_usd": D("0.20")}


def _strip(r):
    r = dict(r)
    ev = dict(r.get("evaluation") or {})
    ev.pop("action_eval", None)
    r["evaluation"] = ev
    return r


# ------------------------------------------------------- 1 + 2. controller

def test_off_is_identical_and_on_never_changes_the_plan(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(3)
    seen = 0
    for n in range(300):
        kw = _state(rng)
        t = float(rng.randint(1, 268))
        base = dict(LOCK)
        if rng.random() < 0.5:
            base["straddle_no_avg_down_tol"] = D("0")
        if rng.random() < 0.3:
            base["straddle_extend_cutoff_s"] = 180.0
        a = C.decide(params=live_params(**base), t_in_window_s=t, **kw)
        b = C.decide(params=live_params(action_eval=False, **base),
                     t_in_window_s=t, **kw)
        on = C.decide(params=live_params(action_eval=True, **base),
                      t_in_window_s=t, **kw)
        assert a == b, n
        assert "action_eval" not in (a.get("evaluation") or {})
        assert _strip(on) == _strip(a), n
        if a.get("evaluation"):
            ae = on["evaluation"]["action_eval"]
            assert "error" not in ae, (n, ae)
            seen += 1
    assert seen > 50


def test_a_failure_inside_is_reported_not_raised(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")

    def boom(**_):
        raise RuntimeError("x")
    monkeypatch.setattr(C.AV, "evaluate", boom)
    rng = random.Random(9)
    for _ in range(30):
        kw = _state(rng)
        a = C.decide(params=live_params(**LOCK), t_in_window_s=30.0, **kw)
        on = C.decide(params=live_params(action_eval=True, **LOCK),
                      t_in_window_s=30.0, **kw)
        assert _strip(on) == _strip(a)
        if a.get("evaluation"):
            assert on["evaluation"]["action_eval"] == {"error":
                                                       "RuntimeError"}


# --------------------------------------------------------- 3. worst case

def test_worst_over_fills_is_the_minimum_over_every_fill_state():
    inv0 = {AV.UP: (D("0.10"), D("0.05")), AV.DOWN: (D(0), D(0))}
    wk = [(AV.DOWN, D("0.40"), D("0.05")), (AV.UP, D("0.50"), D("0.05"))]
    w = AV.worst_over_fills(inv0, wk, [])
    # UP leg fills, DOWN does not, DOWN wins: -(0.05 + 0.025)
    assert w == D("-0.075")
    # brute force agrees
    best = min(min(AV.payoffs(inv0, s)) for s in
               ([], wk[:1], wk[1:], wk))
    assert w == best


# ------------------------------------------------ 4. hard vs static labels

def test_hard_limits_exclude_and_static_rules_only_label():
    held = {AV.UP: (D("0.20"), D("0.10")), AV.DOWN: (D(0), D(0))}
    r = AV.evaluate(inv=held, book=BOOK, working=[], t=200.0, limits=LIM,
                    static={"pair_cap": D("0.96"), "anchors": {AV.UP: "0.55"},
                            "cutoff_s": 180.0, "clip": D("0.05")},
                    model={"reward_per_share": {AV.UP: "0.05",
                                                AV.DOWN: "0.05"}})
    tops = r["top"]
    assert tops and all(not c["hard_blocks"] for c in tops)
    up_ext = [c for c in tops if c["side"] == AV.UP]
    for c in up_ext:
        assert "EXTEND_CUTOFF" in c["static_blocks"]
        assert "LAST_FILL_GUARD" in c["static_blocks"]
    assert r["blocked_positive"]


def test_side_cap_is_hard():
    held = {AV.UP: (D("0.60"), D("0.29")), AV.DOWN: (D("0.60"), D("0.29"))}
    r = AV.evaluate(inv=held, book=BOOK, working=[], t=10.0, limits=LIM,
                    model={"reward_per_share": {AV.UP: "0.05",
                                                AV.DOWN: "0.05"}})
    for c in r["top"]:
        assert D(c["price"]) * D(c["qty"]) <= D("0.01")


# ------------------------------------------------------------ 5. EV model

def test_default_model_holds_and_a_reward_makes_maker_positive():
    r = AV.evaluate(inv=I0, book=BOOK, working=[], t=10.0, limits=LIM)
    assert r["best"]["kind"] == "HOLD"
    assert r["n_positive"] == 0
    r2 = AV.evaluate(inv=I0, book=BOOK, working=[], t=10.0, limits=LIM,
                     model={"reward_per_share": {AV.UP: "0.02",
                                                 AV.DOWN: "0"}})
    assert r2["best"]["kind"] == "MAKER" and r2["best"]["side"] == AV.UP
    assert r2["blocked_positive"].get("NONE", 0) > 0


def test_taker_under_fair_is_positive_only_net_of_fee():
    # fair 0.70 by model; ask 0.50 + 1 tick slippage, fee 0.11*.51*.49
    r = AV.evaluate(inv=I0, book=BOOK, working=[], t=10.0, limits=LIM,
                    p_model=D("0.70"),
                    model={"fair": "MODEL", "model_weight": "1"})
    b = r["best"]
    assert b["kind"] == "TAKER" and b["side"] == AV.UP
    assert D(b["edge_per_share"]) - D(b["fee_per_share"]) > 0


def test_book_unusable_and_too_many_orders_report_why():
    r = AV.evaluate(inv=I0, book={"bid": None, "ask": "0.5"}, working=[],
                    t=1.0, limits=LIM)
    assert r["why"] == "BOOK_UNUSABLE" and r["best"] is None
    wk = [{"side": AV.UP, "price": "0.1", "qty": "0.01"}] * 9
    r = AV.evaluate(inv=I0, book=BOOK, working=wk, t=1.0, limits=LIM)
    assert r["why"] == "WORKING_COUNT_UNSUPPORTED"


def test_reduce_is_reported_but_never_feasible_by_default():
    held = {AV.UP: (D("0.20"), D("0.10")), AV.DOWN: (D(0), D(0))}
    r = AV.evaluate(inv=held, book=BOOK, working=[], t=10.0, limits=LIM,
                    top=100)
    assert all(c["kind"] != "REDUCE" for c in r["top"])


# ------------------------------------------------------------------ 6. env

def test_env_only_exact_shadow(monkeypatch):
    for v, on in ((None, False), ("", False), ("ON", False),
                  ("shadow", False), ("SHADOW", True), (" SHADOW ", True)):
        if v is None:
            monkeypatch.delenv(X.ACTION_EVAL_ENV, raising=False)
        else:
            monkeypatch.setenv(X.ACTION_EVAL_ENV, v)
        assert X.action_eval_on() is on, v


# ------------------------------------------- 7. value components (v2)

def _f(c, k):
    return D(c["value"][k])


def test_ev_total_is_exactly_the_sum_of_its_sources_and_excludes_risk():
    held = {AV.UP: (D("0.20"), D("0.09")), AV.DOWN: (D("0.05"), D("0.025"))}
    m = {"reward_per_share": {AV.UP: "0.004", AV.DOWN: "0.006"},
         "rebate_per_share": {AV.UP: "0.001", AV.DOWN: "0.001"},
         "continuation": {"0:mid": {"p_complete": "0.9", "edge": "-0.01"},
                          "0:cheap": {"p_complete": "0.8", "edge": "0.02"}},
         "completion_edge": "-0.024"}
    r = AV.evaluate(inv=held, book=BOOK, working=[], t=30.0, limits=LIM,
                    model=m, top=500)
    assert r["top"]
    for c in r["top"]:
        v = c["value"]
        tot = sum(D(v[k]) for k in ("ev_trading", "ev_reward", "ev_rebate",
                                    "ev_continuation"))
        assert tot == D(v["ev_total"]) == D(c["ev"])
        # risk keys exist and are not part of the total
        assert set(c["risk_if_filled"]) >= {
            "d_guaranteed", "expected_d_guaranteed", "d_expected_shortfall",
            "d_variance", "capital", "d_unmatched_qty"}


def test_a_completion_raises_the_guarantee_at_zero_ev_under_the_default():
    held = {AV.UP: (D("0.10"), D("0.045")), AV.DOWN: (D(0), D(0))}
    r = AV.evaluate(inv=held, book=BOOK, working=[], t=30.0, limits=LIM)
    assert r["best"]["kind"] == "HOLD"          # no EV anywhere
    bg = r["best_guarantee"]
    assert bg and bg["side"] == AV.DOWN
    assert D(bg["risk_if_filled"]["d_guaranteed"]) > 0
    assert D(bg["value"]["ev_total"]) == 0      # certainty is not profit
    # the naive placement-mid figure is positive: the gap is adverse selection
    assert D(bg["value"]["ev_naive_at_placement_mid"]) > 0
    r2 = AV.evaluate(inv=held, book=BOOK, working=[], t=30.0, limits=LIM,
                     model={"risk_tiebreak": True})
    assert r2["best"]["chosen_for"] == "RISK_AT_NON_NEGATIVE_EV"
    assert r2["best"]["side"] == AV.DOWN


def test_measured_completion_adverse_selection_prices_the_guarantee():
    held = {AV.UP: (D("0.10"), D("0.045")), AV.DOWN: (D(0), D(0))}
    r = AV.evaluate(inv=held, book=BOOK, working=[], t=30.0, limits=LIM,
                    model={"completion_edge": "-0.024", "top": 1}, top=500)
    comp = [c for c in r["top"] if c["side"] == AV.DOWN
            and c["kind"] == "MAKER"]
    assert comp and all(D(c["value"]["ev_trading"]) < 0 for c in comp)
    # no completion within the default tolerance 0 -> no best guarantee
    # unless a taker-free zero-EV buy exists; the UP side has none either
    assert r["best_guarantee"] is None or D(r["best_guarantee"]["ev"]) >= 0


def test_continuation_is_credited_only_from_a_measured_table():
    r0 = AV.evaluate(inv=I0, book=BOOK, working=[], t=30.0, limits=LIM,
                     top=500)
    assert all(D(c["value"]["ev_continuation"]) == 0 for c in r0["top"])
    assert all(c["value"]["continuation"] is None for c in r0["top"])
    m = {"continuation": {"0:mid": {"p_complete": "0.9", "edge": "0.01"}}}
    r1 = AV.evaluate(inv=I0, book=BOOK, working=[], t=30.0, limits=LIM,
                     model=m, top=500)
    mids = [c for c in r1["top"] if c["kind"] == "MAKER"
            and D("0.4") <= D(c["price"]) <= D("0.6")]
    for c in mids:
        want = (D(c["fill_prob"]) * D(c["qty"]) * D("0.9") * D("0.01"))
        assert D(c["value"]["ev_continuation"]) == want
    # a buy that adds no excess (a completion) gets no continuation
    held = {AV.UP: (D("0.10"), D("0.045")), AV.DOWN: (D(0), D(0))}
    r2 = AV.evaluate(inv=held, book=BOOK, working=[], t=30.0, limits=LIM,
                     model=m, top=500)
    for c in r2["top"]:
        if c["side"] == AV.DOWN and D(c["qty"]) <= D("0.10"):
            assert D(c["value"]["ev_continuation"]) == 0


def test_deeper_is_not_assumed_better_for_the_guarantee():
    # conditional on a fill, deeper guarantees more; the ranking uses the
    # fill-weighted expectation, so with fill rates falling with depth the
    # touch can win
    held = {AV.UP: (D("0.10"), D("0.045")), AV.DOWN: (D(0), D(0))}
    m = {"fill_prob": {0: "0.9", 1: "0.2", 2: "0.1", 5: "0.05", 10: "0.02"}}
    r = AV.evaluate(inv=held, book=BOOK, working=[], t=30.0, limits=LIM,
                    model=m)
    assert D(r["best_guarantee"]["price"]) >= D("0.50")
