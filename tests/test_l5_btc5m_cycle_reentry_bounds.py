"""WINWIN_SURPLUS_REENTRY_V1: the predicate, its counts and its bounds.

Pure-function tables, then the real Session + executor on the simulated venue
(the unchanged admission harness). Offline; mechanism only."""
import copy
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_cycle_reentry_admission import (gap_of, marked, recording,
                                                        reentry_env)
from tests.test_l5_btc5m_winwin_live_fix2 import M0, T0

UP, DOWN = "UP", "DOWN"

#: a state and an order `reentry_fault` accepts: after one cover, 0.50/0.50
#: held for 0.49 in all, nothing working, a DOWN bid of 0.01 at 0.47
GOOD = dict(n=2, sent=4, cap=4, new_risk_sent=2, reentry_sent=0, reentry_stake=D("0"),
            aborted=0, working=0, qty={UP: D(".50"), DOWN: D(".50")},
            cost_incl_fees={UP: D(".24"), DOWN: D(".25")}, crossing_filled=False,
            fee_state="NONE", t=80, add_stop_s=210,
            # added with the review fixes (tests/test_l5_btc5m_cycle_reentry_review.py)
            replaced=0, replaces={UP: False, DOWN: False}, maker_fee_unstated=0)
ORDER = dict(side=DOWN, x=D(".01"), price=D(".47"), fee=D("0"), retain_frac=D(".5"),
             other_ask=D(".51"), ceiling=D(".98"))


def fault(**change):
    kw = dict(GOOD, **ORDER)
    kw.update(change)
    return WW.reentry_fault(**kw)


def test_the_accepted_case_and_the_state_only_variant():
    assert fault() is None
    assert WW.reentry_fault(**GOOD) is None
    assert fault(n=1) is None and fault(sent=7) is None and fault(new_risk_sent=3) is None
    assert fault(fee_state="VERIFIED") is None and fault(t=0) is None and fault(t=D("209.9")) is None
    # floor 0.01: half of it is the most one re-entry may stake
    assert fault(price=D(".49"), other_ask=D(".49")) is None          # stake .0049
    assert fault(reentry_sent=1, reentry_stake=D(".0153")) is None    # .0153 + .0047 = .02


@pytest.mark.parametrize("change,name", [
    (dict(n=0), "REENTRY_SETTING_INVALID"),
    (dict(n=3), "REENTRY_SETTING_INVALID"),
    (dict(sent=3), "REENTRY_NOT_PAST_FOURTH"),
    (dict(cap=5, sent=5), "REENTRY_NOT_PAST_FOURTH"),
    (dict(cap=3, sent=4), "REENTRY_NOT_PAST_FOURTH"),
    (dict(sent=8), "REENTRY_SEND_RESERVE"),
    (dict(sent=10), "REENTRY_SEND_RESERVE"),
    (dict(sent=11), "REENTRY_SEND_RESERVE"),
    (dict(reentry_sent=2), "REENTRY_LIMIT"),
    (dict(n=1, reentry_sent=1), "REENTRY_LIMIT"),
    (dict(new_risk_sent=4), "REENTRY_NEW_RISK_LIMIT"),
    (dict(new_risk_sent=7), "REENTRY_NEW_RISK_LIMIT"),
    (dict(aborted=6), "REENTRY_ABORT_LIMIT"),
    (dict(working=1), "REENTRY_WORKING_ORDER"),
    (dict(crossing_filled=True), "REENTRY_AFTER_CROSSING"),
    (dict(fee_state="UNVERIFIED"), "REENTRY_FEE_UNVERIFIED"),
    (dict(fee_state="EXCEEDED"), "REENTRY_FEE_UNVERIFIED"),
    (dict(fee_state="?"), "REENTRY_FEE_UNVERIFIED"),
    (dict(qty={UP: D(".51"), DOWN: D(".50")}), "REENTRY_NOT_BALANCED"),
    (dict(qty={UP: D(".50"), DOWN: D(".51")}), "REENTRY_NOT_BALANCED"),
    (dict(qty={UP: D("0"), DOWN: D("0")}), "REENTRY_NOT_BALANCED"),
    (dict(cost_incl_fees={UP: D(".25"), DOWN: D(".25")}), "REENTRY_NOT_WINWIN"),     # floor 0
    (dict(cost_incl_fees={UP: D(".26"), DOWN: D(".25")}), "REENTRY_NOT_WINWIN"),
    (dict(x=D(".02")), "REENTRY_QTY"),
    (dict(x=D(".005")), "REENTRY_QTY"),
    (dict(price=D(".50")), "REENTRY_PRICE"),             # not under its own average less a tick
    (dict(price=D(".475")), "REENTRY_PRICE"),            # off tick
    (dict(price=D("0")), "REENTRY_PRICE"),
    (dict(price=D("1")), "REENTRY_PRICE"),
    (dict(fee=D(".0003")), "REENTRY_PRICE"),             # .47 > .50 - .01 - .03
    (dict(other_ask=D(".52")), "REENTRY_PAIR_CEILING"),
    (dict(ceiling=D(".97")), "REENTRY_PAIR_CEILING"),
    (dict(ceiling=D(".99")), "REENTRY_PAIR_CEILING"),    # never above the maker ceiling
    (dict(other_ask=D("0")), "REENTRY_PAIR_CEILING"),
    (dict(cost_incl_fees={UP: D(".241"), DOWN: D(".25")}), "REENTRY_STAKE"),   # floor .009
    (dict(retain_frac=D(".6")), "REENTRY_STAKE"),        # may keep more, never less than half
    (dict(reentry_sent=1, reentry_stake=D(".0154")), "REENTRY_WINDOW_BUDGET"),
    (dict(reentry_sent=1, reentry_stake=D(".02")), "REENTRY_WINDOW_BUDGET"),
    (dict(t=210), "REENTRY_LATE"),
    (dict(t=269), "REENTRY_LATE"),
    (dict(t=-1), "REENTRY_LATE"),
])
def test_each_row_of_the_predicate_refuses_by_name(change, name):
    assert fault(**change) == name


def test_a_lower_retention_than_half_is_never_honoured():
    # floor .01, stake .0047: allowed at one half, and one half is the least kept
    assert fault(retain_frac=D("0")) is None
    assert fault(retain_frac=D("0"), cost_incl_fees={UP: D(".241"), DOWN: D(".25")}) \
        == "REENTRY_STAKE"


def test_the_rows_are_checked_in_order():
    assert fault(n=3, sent=3) == "REENTRY_SETTING_INVALID"
    assert fault(sent=8, reentry_sent=2) == "REENTRY_SEND_RESERVE"
    assert fault(reentry_sent=2, new_risk_sent=4) == "REENTRY_LIMIT"
    assert fault(working=1, crossing_filled=True) == "REENTRY_WORKING_ORDER"
    assert fault(crossing_filled=True, fee_state="UNVERIFIED") == "REENTRY_AFTER_CROSSING"
    assert fault(x=D(".02"), t=210) == "REENTRY_QTY"
    # the state-only variant reads none of the order rows
    assert WW.reentry_fault(**dict(GOOD, t=210)) == "REENTRY_LATE"
    assert WW.reentry_fault(**dict(GOOD, working=2)) == "REENTRY_WORKING_ORDER"


class _Raises(dict):
    def __getitem__(self, key):
        raise RuntimeError("unreadable")


@pytest.mark.parametrize("change", [
    dict(n=None), dict(sent=None), dict(cap=None), dict(new_risk_sent=None),
    dict(reentry_sent=None), dict(reentry_stake=None), dict(aborted=None), dict(working=None),
    dict(qty=None), dict(cost_incl_fees=None), dict(crossing_filled=None), dict(fee_state=None),
    dict(t=None), dict(add_stop_s=None), dict(x=None), dict(price=None), dict(fee=None),
    dict(retain_frac=None), dict(other_ask=None), dict(ceiling=None),
    dict(n="2"), dict(n=True), dict(sent="4"), dict(sent=4.0), dict(working=-1),
    dict(crossing_filled=0), dict(crossing_filled="False"), dict(side="BOTH"),
    dict(qty={UP: D(".50")}), dict(qty={UP: "x", DOWN: D(".50")}),
    dict(qty=_Raises()), dict(cost_incl_fees=_Raises()),
    dict(cost_incl_fees={UP: D("NaN"), DOWN: D(".25")}),
    dict(cost_incl_fees={UP: D("-1"), DOWN: D(".25")}),
    dict(reentry_stake=D("-0.01")), dict(reentry_stake="x"), dict(fee=D("-0.001")),
    dict(price="x"), dict(x=D("0")), dict(t="soon"),
])
def test_anything_unreadable_is_refused(change):
    assert fault(**change) == "REENTRY_UNREADABLE"


def test_no_reward_or_rebate_is_an_input():
    import inspect
    names = set(inspect.signature(WW.reentry_fault).parameters)
    assert names == set(GOOD) | set(ORDER)
    assert not any("reward" in n or "rebate" in n for n in names)
    src = inspect.getsource(WW.reentry_fault).split('"""')[2]
    assert "reward" not in src and "rebate" not in src


# ---- counts from the durable rows --------------------------------------------

def _row(side, *, state=X.FILLED, filled="0.01", post_only=True, re=False, stake=None,
         abort=False, reason="WINWIN_SEED", market="M", klass=X.CYCLE_RISK):
    r = {"market": market, "side": side, "state": state, "filled_qty": filled,
         "filled_cost": "0", "post_only": post_only, "reason": reason, "qty": "0.01",
         "venue_order_id": None if abort else "v", "created_at": None,
         X.CYCLE_CLASS_KEY: klass}
    if re:
        r[X.CYCLE_REENTRY_KEY] = True
        if stake is not None:
            r[X.CYCLE_REENTRY_STAKE_KEY] = stake
    if abort:
        r.update(presend_abort={"why": "POSITION_CYCLE_SEND_CUTOFF"}, state=X.CANCELLED,
                 filled_qty="0")
    return r


def test_reentry_counts_come_from_the_durable_rows_and_survive_a_reload():
    rows = {
        "open": _row(UP),
        "re-1": _row(DOWN, re=True, stake="0.0047"),
        "re-2": _row(UP, re=True, stake="0.0044", state=X.LIVE, filled="0"),
        "vetoed": _row(UP, re=True, stake="0.0040", abort=True),       # never sent
        "elsewhere": _row(UP, re=True, stake="0.0100", market="other"),
        "crossing": _row(DOWN, re=True, stake="0.0100", post_only=False,
                         reason=X.TAKER_OPEN_COMPLETE_REASON),          # never a re-entry
    }
    for view in (rows, json.loads(json.dumps(rows))):
        assert X.cycle_reentry_counts(view, "M") == {"sent": 2, "stake_usd": D("0.0091")}
        assert X.cycle_reentry_counts(view, "other") == {"sent": 1, "stake_usd": D("0.0100")}
        assert X.cycle_reentry_counts(view, "none") == {"sent": 0, "stake_usd": D("0")}
    # an abort that is not confirmed is a send
    rows["vetoed"]["state"] = X.UNCERTAIN
    assert X.cycle_reentry_counts(rows, "M") == {"sent": 3, "stake_usd": D("0.0131")}
    # a marked row whose stake cannot be read spends the whole window budget
    for bad in (None, "x", "", "-1", "0", "NaN"):
        view = {"a": _row(UP, re=True, stake=bad)}
        assert X.cycle_reentry_counts(view, "M") == {
            "sent": 1, "stake_usd": X.CYCLE_REENTRY_WINDOW_USD}, bad
    # `cycle_window_counts` is what it was: no key of the rule
    assert set(X.cycle_window_counts(rows, "M")) == {
        X.CYCLE_RISK, X.CYCLE_REDUCE, X.CYCLE_TAKER, "replaced", "aborted",
        "aborted_reducing", "sent"}


# ---- the real executor on the simulated venue ----------------------------------

def _run(tmp_path, name, path, *, n="2", prepare=None, inspect=None):
    with recording() as kept:
        run = A.run_scenario(reentry_env(n), name, path, workdir=str(tmp_path),
                             conservative=D(1), venue=D(10), prepare=prepare, inspect=inspect)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    assert run["reconcile"]["qty_match"]
    return run, kept[name]


REVERSALS_SENDS = [(0, "0.50", True), (0, "0.50", True), (5, "0.50", False), (10, "0.50", True),
                   (80, "0.01", True), (85, "0.01", True), (145, "0.01", True),
                   (150, "0.01", True)]


@pytest.mark.parametrize("restart_at", [None, 82, 100, 147])
def test_a_restart_resets_no_count(tmp_path, restart_at):
    """`reversals`: re-entry at 80, cover at 85, re-entry at 145, cover at
    150. A fresh executor over the same ledger file at any point between
    them sends exactly the same orders: every count is read from the rows."""
    seen = {"restarted": False, "states": {}}

    def prepare(sim):
        v = sim.venue

        def wrap(ex):
            step = ex.step

            def traced(**kw):
                out = step(**kw)
                if (restart_at is not None and kw["t_in_window_s"] >= restart_at
                        and not seen["restarted"]):
                    old = sim.ex
                    new = X.Btc5mExecutor(v, old.ledger_path, old.params, old._now_fn,
                                          old.max_live_orders, old._ev_waiver_fn,
                                          old._accum_arm_fn)
                    for field in ("presend_quote", "open_redecide_take", "open_redecide_book",
                                  "book_reread_fn"):
                        if hasattr(old, field):
                            setattr(new, field, getattr(old, field))
                    assert not hasattr(new, "_cycle_reentry_ctx")
                    assert X.cycle_reentry_counts(new._ledger["orders"], M0) \
                        == X.cycle_reentry_counts(old._ledger["orders"], M0)
                    assert X.cycle_window_counts(new._ledger["orders"], M0) \
                        == X.cycle_window_counts(old._ledger["orders"], M0)
                    sim.ex = sim.session.ex = new
                    v.cancel_owner_oracle = new.owns_venue_order_id
                    seen["restarted"] = True
                    wrap(new)
                return out
            ex.step = traced
        wrap(sim.ex)

    def inspect(sim, out):
        ex = sim.ex
        live = ex._ledger["orders"]
        rows = sorted(json.loads(json.dumps(live)).items(),
                      key=lambda kv: (str(kv[1]["created_at"]), kv[0]))
        assert X.cycle_reentry_counts(dict(rows), M0) == X.cycle_reentry_counts(live, M0)
        assert X.cycle_window_counts(dict(rows), M0) == X.cycle_window_counts(live, M0)

        def state(view):
            ex._ledger["orders"] = view
            try:
                return ex._cycle_reentry_state(M0, 160)
            finally:
                ex._ledger["orders"] = live
        seen["states"]["all"] = state(dict(rows))
        # one re-entry and its cover, reloaded: the second is allowed
        seen["states"]["after_one"] = state(dict(rows[:6]))
        # both re-entries sent (seven sends): a third is refused by the limit
        seven = dict(copy.deepcopy(rows[:7]))
        seen["states"]["after_two"] = state(seven)
        # the markers lost: the count of new-risk rows still refuses
        bare = copy.deepcopy(seven)
        for r in bare.values():
            for k in [k for k in r if k.startswith("cycle_reentry")]:
                del r[k]
        seen["states"]["markers_lost"] = state(bare)
        # every class marker lost as well: unreadable rows count as new risk
        for r in bare.values():
            r.pop(X.CYCLE_CLASS_KEY, None)
        seen["states"]["classes_lost"] = state(bare)
        # the second re-entry carried an abort that is NOT confirmed: a send
        doubt = copy.deepcopy(seven)
        last = doubt[rows[6][0]]
        last["presend_abort"] = {"why": "POSITION_CYCLE_SEND_CUTOFF"}
        seen["states"]["unconfirmed_abort"] = (
            X.cycle_reentry_counts(doubt, M0)["sent"], state(doubt))
        # ... and confirmed (cancelled, never at the venue, nothing filled): not one
        last.update(state=X.CANCELLED, venue_order_id=None, filled_qty="0", filled_cost="0")
        seen["states"]["confirmed_abort"] = (
            X.cycle_reentry_counts(doubt, M0)["sent"], state(doubt))

    run, kept = _run(tmp_path, "reversals", A.SCENARIOS["reversals"], prepare=prepare,
                     inspect=inspect)
    assert seen["restarted"] is (restart_at is not None)
    assert [(o["t"], o["qty"], o["post_only"]) for o in run["orders"]] == REVERSALS_SENDS
    assert len(marked(kept["rows"])) == 2 and kept["reentry"]["stake_usd"] == D("0.0091")
    rc = run["reconcile"]
    assert (rc["payoff_if_up_usd"], rc["payoff_if_down_usd"]) == ("0.0111", "0.0111")
    assert seen["states"] == {
        "all": "REENTRY_SEND_RESERVE", "after_one": None, "after_two": "REENTRY_LIMIT",
        "markers_lost": "REENTRY_NEW_RISK_LIMIT", "classes_lost": "REENTRY_NEW_RISK_LIMIT",
        "unconfirmed_abort": (2, "REENTRY_LIMIT"), "confirmed_abort": (1, None)}


@pytest.mark.parametrize("name", list(A.SCENARIOS))
def test_a_planner_that_keeps_asking_is_held_to_the_bounds(tmp_path, monkeypatch, name):
    """The planner alone is told, on every step, that it has two sends left
    (the existing forcing of tests/test_l5_btc5m_cycle_admission.py). What
    `_place` lets through is still: at most two marked re-entries, four
    new-risk maker orders and ten sends, each re-entry 0.01 from a balanced
    position; everything else it refuses by name and never sends."""
    real_plan = WW.position_cycle

    def plan(**kw):
        if "reentry" not in kw:
            kw["slots"] = max(kw.get("slots") or 0, 2)
        return real_plan(**kw)
    monkeypatch.setattr(WW, "position_cycle", plan)
    refused = []
    real_step = X.Btc5mExecutor.step

    def step(self, **kw):
        out = real_step(self, **kw)
        refused.extend(w for w in out.get("refused") or () if isinstance(w, dict))
        return out
    monkeypatch.setattr(X.Btc5mExecutor, "step", step)
    with recording() as kept:
        run = A.run_scenario(reentry_env("2"), name, A.SCENARIOS[name], workdir=str(tmp_path),
                             conservative=D(1), venue=D(10))
    assert not run.get("error") and run["reconcile"]["qty_match"]
    rows, orders = kept[name]["rows"], run["orders"]
    assert len(marked(rows)) <= 2 and kept[name]["reentry"]["sent"] == len(marked(rows))
    assert kept[name]["counts"][X.CYCLE_RISK] <= 4
    assert kept[name]["counts"]["sent"] == len(orders) <= 10
    assert kept[name]["reentry"]["stake_usd"] <= D("0.02")
    beyond = [o for o in orders[4:] if D(o["qty"]) > gap_of(o)]
    assert len(beyond) == len(marked(rows))
    for o in beyond:
        assert D(o["qty"]) == D(".01") and o["post_only"] and o["t"] < 210
        assert D(o["inv_before"][UP]) == D(o["inv_before"][DOWN]) > 0
    for w in refused:
        assert w["reason"] == "WINDOW_ORDER_CAP", w
        assert w["sent"] >= 4 and w["cap"] == 4
        assert w["reentry"] in (
            "REENTRY_LIMIT", "REENTRY_NEW_RISK_LIMIT", "REENTRY_WORKING_ORDER",
            "REENTRY_NOT_BALANCED", "REENTRY_NOT_WINWIN", "REENTRY_SEND_RESERVE",
            "REENTRY_LATE", "REENTRY_UNREADABLE", "REENTRY_QTY", "REENTRY_STAKE"), w
    if name in ("oscillating", "oscillating_fast", "reversals"):
        assert refused, "the forced planner was never refused"
        # the count that stopped it: the rule's own N, the new-risk rows, or
        # the sends kept back for covers
        assert {w["reentry"] for w in refused} & {
            "REENTRY_LIMIT", "REENTRY_NEW_RISK_LIMIT", "REENTRY_SEND_RESERVE"}


def _first_reentry_place(perturb, seen):
    """A `prepare` hook: the first re-entry `_place` of the run is made on a
    perturbed copy of the durable state (restored right after it)."""
    def prepare(sim):
        ex = sim.ex
        real = ex._place

        def place(market, order, now, report, *a, **k):
            cn = X.cycle_window_counts(ex._ledger["orders"], market)
            if ("done" in seen or cn["sent"] < 4 or order.get("post_only") is not True
                    or ex._cap_exempt(market, order["side"], order["qty"])):
                return real(market, order, now, report, *a, **k)
            seen["done"] = True
            L = ex._ledger
            orders, inv = copy.deepcopy(L["orders"]), copy.deepcopy(L["inventory"])
            ctx, fee_fn = copy.copy(ex._cycle_reentry_ctx), ex.cycle_recovery_fee
            setting = os.environ[X.CYCLE_REENTRY_ENV]
            before = len(report["refused"])
            try:
                order = perturb(ex, market, dict(order)) or order
                seen["exempt"] = ex._cap_exempt(market, order["side"], order["qty"])
                held = len(L["orders"])
                out = real(market, order, now, report, *a, **k)
            finally:
                seen["rows_added"] = len(L["orders"]) - held
                seen["refused"] = [dict(w) for w in report["refused"][before:]]
                L["orders"].clear()
                L["orders"].update(orders)
                L["inventory"].clear()
                L["inventory"].update(inv)
                ex._cycle_reentry_ctx = ctx
                ex.cycle_recovery_fee = fee_fn
                os.environ[X.CYCLE_REENTRY_ENV] = setting
                del report["refused"][before:]
            return out
        ex._place = place
    return prepare


def _rows(ex, market, **want):
    return [r for _, r in sorted(ex._ledger["orders"].items())
            if r["market"] == market and all(r.get(k) == v for k, v in want.items())]


def _fake(ex, market, side, n, **fields):
    src = _rows(ex, market, state=X.FILLED)[0]
    for i in range(n):
        ex._ledger["orders"]["fake-%d" % i] = dict(
            src, client_order_id="fake-%d" % i, side=side, **fields)


def _other(side):
    return DOWN if side == UP else UP


def _inv(ex, market, side, key, add):
    leg = ex._ledger["inventory"][market][side]
    leg[key] = str(D(str(leg[key])) + D(add))


def p_working_live(ex, m, o):
    r = _rows(ex, m, state=X.CANCELLED, post_only=True)[0]
    r["state"] = X.LIVE
    r.pop("cancel_requested", None)


def p_working_uncertain(ex, m, o):
    r = _rows(ex, m, state=X.CANCELLED, post_only=True)[0]
    r["state"] = X.UNCERTAIN
    r.pop("cancel_requested", None)


def p_unconfirmed_abort(ex, m, o):
    _rows(ex, m, state=X.FILLED)[0]["presend_abort"] = {"why": "PRESEND_TOUCH_MOVED"}


def p_gap(ex, m, o):
    _inv(ex, m, o["side"], "qty", ".01")


def p_floor_zero(ex, m, o):
    _inv(ex, m, _other(o["side"]), "cost", ".01")


def p_floor_negative(ex, m, o):
    _inv(ex, m, _other(o["side"]), "cost", ".03")


def p_stake(ex, m, o):
    _inv(ex, m, _other(o["side"]), "cost", ".006")


def p_crossing_filled(ex, m, o):
    r = _rows(ex, m, post_only=False)[0]
    r["filled_qty"] = "0.01"


def p_fee_unverified(ex, m, o):
    ex.cycle_recovery_fee = lambda market: {"state": X.RECOVERY_FEE_UNVERIFIED, "rows": []}


def p_sent_eight(ex, m, o):
    _fake(ex, m, _other(o["side"]), 4, **{X.CYCLE_CLASS_KEY: X.CYCLE_REDUCE})


def p_sent_ten(ex, m, o):
    _fake(ex, m, _other(o["side"]), 6, **{X.CYCLE_CLASS_KEY: X.CYCLE_REDUCE})


def p_limit(ex, m, o):
    _fake(ex, m, _other(o["side"]), 2, **{X.CYCLE_CLASS_KEY: X.CYCLE_REDUCE,
                                          X.CYCLE_REENTRY_KEY: True,
                                          X.CYCLE_REENTRY_STAKE_KEY: "0.001"})


def p_new_risk(ex, m, o):
    _fake(ex, m, _other(o["side"]), 2, **{X.CYCLE_CLASS_KEY: None})   # unreadable = new risk


def p_aborts(ex, m, o):
    _fake(ex, m, _other(o["side"]), 6, state=X.CANCELLED, venue_order_id=None,
          filled_qty="0", filled_cost="0", presend_abort={"why": "PRESEND_TOUCH_MOVED"},
          **{X.CYCLE_CLASS_KEY: X.CYCLE_RISK})


def p_unreadable_row(ex, m, o):
    _rows(ex, m, post_only=False)[0]["filled_qty"] = "abc"


def p_no_planner_call(ex, m, o):
    ex._cycle_reentry_ctx = None


def p_other_market_ctx(ex, m, o):
    ex._cycle_reentry_ctx = dict(ex._cycle_reentry_ctx, market="elsewhere")


def p_unreadable_fees(ex, m, o):
    ex._cycle_reentry_ctx = dict(ex._cycle_reentry_ctx, fees=None)


def p_budget_spent(ex, m, o):
    r = _rows(ex, m, state=X.FILLED)[0]
    r.update({X.CYCLE_REENTRY_KEY: True, X.CYCLE_REENTRY_STAKE_KEY: "0.0160"})


def p_budget_unreadable(ex, m, o):
    r = _rows(ex, m, state=X.FILLED)[0]
    r.update({X.CYCLE_REENTRY_KEY: True, X.CYCLE_REENTRY_STAKE_KEY: "?"})


def p_price(ex, m, o):
    return dict(o, price=D(str(o["price"])) + D(".03"))


def p_qty(ex, m, o):
    return dict(o, qty=D(".02"))


def p_ceiling_low(ex, m, o):
    ex._cycle_reentry_ctx = dict(ex._cycle_reentry_ctx, ceiling=D(".90"))


def p_ceiling_high(ex, m, o):
    ex._cycle_reentry_ctx = dict(ex._cycle_reentry_ctx, ceiling=D(".99"))


def p_late(ex, m, o):
    ex._cycle_reentry_ctx = dict(ex._cycle_reentry_ctx, t=210)


def p_setting_invalid(ex, m, o):
    os.environ[X.CYCLE_REENTRY_ENV] = "3"


@pytest.mark.parametrize("perturb,name", [
    (p_working_live, "REENTRY_WORKING_ORDER"),
    (p_working_uncertain, "REENTRY_WORKING_ORDER"),
    (p_unconfirmed_abort, "REENTRY_WORKING_ORDER"),
    (p_gap, "REENTRY_NOT_BALANCED"),
    (p_floor_zero, "REENTRY_NOT_WINWIN"),
    (p_floor_negative, "REENTRY_NOT_WINWIN"),
    (p_stake, "REENTRY_STAKE"),
    (p_crossing_filled, "REENTRY_AFTER_CROSSING"),
    (p_fee_unverified, "REENTRY_FEE_UNVERIFIED"),
    (p_sent_eight, "REENTRY_SEND_RESERVE"),
    (p_sent_ten, "REENTRY_SEND_RESERVE"),
    (p_limit, "REENTRY_LIMIT"),
    (p_new_risk, "REENTRY_NEW_RISK_LIMIT"),
    (p_aborts, "REENTRY_ABORT_LIMIT"),
    (p_unreadable_row, "REENTRY_UNREADABLE"),
    (p_no_planner_call, "REENTRY_UNREADABLE"),
    (p_other_market_ctx, "REENTRY_UNREADABLE"),
    (p_unreadable_fees, "REENTRY_UNREADABLE"),
    (p_budget_spent, "REENTRY_WINDOW_BUDGET"),
    (p_budget_unreadable, "REENTRY_WINDOW_BUDGET"),
    (p_price, "REENTRY_PRICE"),
    (p_qty, "REENTRY_QTY"),
    (p_ceiling_low, "REENTRY_PAIR_CEILING"),
    (p_ceiling_high, "REENTRY_PAIR_CEILING"),
    (p_late, "REENTRY_LATE"),
    (p_setting_invalid, "REENTRY_SETTING_INVALID"),
], ids=lambda v: getattr(v, "__name__", v))
def test_place_refuses_the_reentry_at_send_time(tmp_path, perturb, name):
    """`reversals`: the planner proposes the first re-entry at 80 s from the
    state it read. Between that and `_place` the durable state (or the
    order) is made to differ; `_place` checks the whole rule again and
    refuses WINDOW_ORDER_CAP with the rule's own reason. No row, no send."""
    seen = {}
    run, kept = _run(tmp_path, "reversals", A.SCENARIOS["reversals"],
                     prepare=_first_reentry_place(perturb, seen))
    assert X.CYCLE_REENTRY_ENV not in os.environ
    assert seen.get("done") and seen["exempt"] is False
    assert seen["rows_added"] == 0
    (w,) = seen["refused"]
    assert w["reason"] == "WINDOW_ORDER_CAP" and w["reentry"] == name, w
    assert w["cap"] == 4 and w["sent"] >= 4
    assert w["note"] == "orders that reduce unmatched inventory are not refused by this ceiling"
    # nothing reached the venue from that call; with the state restored the
    # run then goes on exactly as the unperturbed one, one step later at most
    assert [(o["t"], o["qty"]) for o in run["orders"][:4]] == [
        (t, q) for t, q, _ in REVERSALS_SENDS[:4]]
    assert len(run["orders"]) <= 8 and len(marked(kept["rows"])) <= 2
    assert all(D(r[X.CYCLE_REENTRY_FLOOR_KEY]) > 0 for r in marked(kept["rows"]))


def test_a_reentry_whose_presend_read_crosses_the_cutoff_is_vetoed(tmp_path):
    """The UP leg fills at the opening and DOWN strands; the crossing order
    does not fill and the maker cover of 15 s rests until the book comes back
    at about 204 s. At the 205 s step the position is balanced and Win-Win,
    four orders were sent, and the planner proposes a re-entry. Its pre-send
    read returns at 210 s, the existing cutoff for new risk, and the existing
    POSITION_CYCLE_SEND_CUTOFF veto stops it: a re-entry has no later cutoff
    than any other order that adds risk."""
    state = {}

    def prepare(sim):
        ex = sim.ex
        original = ex.step

        def step(**kw):
            if kw["t_in_window_s"] == 205:
                quote = ex.presend_quote

                def late_read():
                    value = quote()
                    if "delayed" not in state:
                        sim.clock.sleep(5)
                        state["delayed"] = sim.clock() - T0.timestamp()
                    return value
                ex.presend_quote = late_read
            return original(**kw)
        ex.step = step

    path = [(0, 0.50), (8, 0.50), (14, 0.45), (195, 0.45), (205, 0.52), (300, 0.52)]
    run, kept = _run(tmp_path, "cutoff", path, prepare=prepare)
    assert state.get("delayed") == 210
    assert [(o["t"], o["post_only"]) for o in run["orders"]] == [
        (0, True), (0, True), (10, False), (15, True)]
    (late,) = [r for r in kept["rows"] if r.get("presend_abort")]
    assert late["presend_abort"]["why"] == "POSITION_CYCLE_SEND_CUTOFF"
    assert late[X.CYCLE_REENTRY_KEY] is True and late[X.CYCLE_CLASS_KEY] == X.CYCLE_RISK
    assert D(late["qty"]) == D(".01") and late["state"] == X.CANCELLED
    assert D(late[X.CYCLE_REENTRY_FLOOR_KEY]) == D(".01")
    # proposed under the rule, never sent: it is not a send and spends no stake
    assert kept["counts"]["sent"] == 4 and kept["counts"]["aborted"] == 1
    assert kept["reentry"] == {"sent": 0, "stake_usd": D(0)}
    assert not kept["live"]
    assert D(run["final_inventory"][UP]["qty"]) == D(run["final_inventory"][DOWN]["qty"]) == D(".50")
    assert [t.get("why") for t in kept["traces"] if t["t"] == 205] == ["WINWIN_REENTRY"]
    assert not [t for t in kept["traces"] if t["t"] > 205 and t.get("why") == "WINWIN_REENTRY"]


def test_a_filled_reentry_whose_cover_never_fills_stays_winwin(tmp_path):
    """`reversals` until 110 s, then UP stays at 0.70: the DOWN re-entry of
    80 s fills, its UP cover (one maker order of exactly the 0.01 gap, under
    the existing ceiling) never does. Both settlement outcomes stay above
    zero and nothing further is sent."""
    path = [(0, 0.50), (50, 0.30), (110, 0.70), (300, 0.70)]
    run, kept = _run(tmp_path, "uncovered", path)
    orders = run["orders"]
    # the two opening legs leave in either order
    assert sorted((o["side"], o["t"], o["qty"], o["post_only"]) for o in orders[:2]) == [
        (DOWN, 0, "0.50", True), (UP, 0, "0.50", True)]
    assert [(o["t"], o["side"], o["qty"], o["post_only"]) for o in orders[2:5]] == [
        (5, DOWN, "0.50", False), (10, DOWN, "0.50", True), (80, DOWN, "0.01", True)]
    (re_row,) = marked(kept["rows"])
    assert D(re_row["filled_qty"]) == D(".01") and re_row["side"] == DOWN
    covers = orders[5:]
    assert covers and len(orders) <= 10
    for o in covers:
        # only the cover of the confirmed gap, never the crossing order
        assert o["side"] == UP and o["post_only"] is True
        assert D(o["qty"]) == gap_of(o) == D(".01")
        assert D(o["price"]) + D(re_row["price"]) <= D(".98")
    assert run["final_inventory"][UP]["qty"] == "0.50"
    assert run["final_inventory"][DOWN]["qty"] == "0.51"
    rc = run["reconcile"]
    assert D(rc["payoff_if_up_usd"]) == D("0.0053") and D(rc["payoff_if_down_usd"]) == D("0.0153")
    assert kept["reentry"] == {"sent": 1, "stake_usd": D("0.0047")}
    assert not kept["live"] and not run["refusals"]
    assert {t.get("reentry_state") for t in kept["traces"] if t["t"] > 90} <= {
        "REENTRY_NOT_BALANCED", "REENTRY_WORKING_ORDER"}


def test_the_crossing_order_never_covers_a_reentry(tmp_path):
    """`oscillating_fast` until 90 s, then UP stays at 0.62. No crossing order
    was used for the opening, so its one attempt is unspent and its 120 s
    deadline is still open when the re-entry of 85 s fills and its cover does
    not. Nothing crosses: the gap of 0.01 is worked by maker covers only."""
    sine = A.SCENARIOS["oscillating_fast"]

    def path(t):
        return sine(t) if t < 90 else {"bid": D(".61"), "ask": D(".63"), "age_s": 0.1}
    run, kept = _run(tmp_path, "frozen", path)
    orders = run["orders"]
    assert all(o["post_only"] is True for o in orders) and kept["counts"][X.CYCLE_TAKER] == 0
    (re_row,) = marked(kept["rows"])
    assert (re_row["side"], D(re_row["filled_qty"])) == (DOWN, D(".01"))
    sent_at = next(o["t"] for o in orders if o["side"] == DOWN and o["qty"] == "0.01"
                   and D(o["inv_before"][UP]) == D(o["inv_before"][DOWN]))
    after = [o for o in orders if o["t"] > sent_at]
    assert after and sent_at < 120
    for o in after:
        assert o["side"] == UP and D(o["qty"]) == gap_of(o) == D(".01")
    assert (run["final_inventory"][UP]["qty"], run["final_inventory"][DOWN]["qty"]) == (
        "0.51", "0.52")
    rc = run["reconcile"]
    assert min(D(rc["payoff_if_up_usd"]), D(rc["payoff_if_down_usd"])) > 0
    assert len(orders) <= 10 and not run["refusals"] and not kept["live"]


def test_place_refuses_a_crossing_order_once_a_reentry_row_exists(tmp_path):
    """By construction as well: `stranded_mild`, where the opening recovery
    crosses at 10 s. With a re-entry row of this market in the ledger at that
    moment the crossing order is refused and never sent."""
    seen = {}

    def prepare(sim):
        ex = sim.ex
        real = ex._place

        def place(market, order, now, report, *a, **k):
            if "done" in seen or order.get("post_only") is not False:
                return real(market, order, now, report, *a, **k)
            seen["done"] = True
            row = _rows(ex, market, state=X.FILLED)[0]
            row[X.CYCLE_REENTRY_KEY] = True
            before, held = len(report["refused"]), len(ex._ledger["orders"])
            try:
                return real(market, order, now, report, *a, **k)
            finally:
                del row[X.CYCLE_REENTRY_KEY]
                seen["refused"] = [dict(w) for w in report["refused"][before:]]
                seen["rows_added"] = len(ex._ledger["orders"]) - held
        ex._place = place

    run, kept = _run(tmp_path, "stranded_mild", A.SCENARIOS["stranded_mild"], prepare=prepare)
    assert seen["rows_added"] == 0
    (w,) = seen["refused"]
    assert (w["reason"], w["reentry"]) == ("WINDOW_TAKER_LIMIT", "REENTRY_NO_CROSSING")
    assert w["order"]["reason"] == X.TAKER_OPEN_COMPLETE_REASON
    assert not marked(kept["rows"])
