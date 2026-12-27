"""WINWIN_SURPLUS_REENTRY_V1: one test per finding of the two reviews.

Offline, simulated venue, mechanism only. Each test names the finding it
reproduces; every one of them failed on the code as reviewed unless its
docstring says it is evidence only."""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_cycle_admission as CA
from tests import test_l5_btc5m_cycle_reentry_bounds as B
from tests.test_l5_btc5m_cycle_reentry_admission import (marked, recording, reentry_env,
                                                        reentry_package)
from tests.test_l5_btc5m_first_check_package import _disarmed
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package
from tests.test_l5_btc5m_winwin_live_fix2 import M0, T0

UP, DOWN = "UP", "DOWN"
NONE = {UP: False, DOWN: False}
STATE = dict(B.GOOD, replaced=0, replaces=NONE, maker_fee_unstated=0)


def fault(**change):
    kw = dict(STATE, **B.ORDER)
    kw.update(change)
    return WW.reentry_fault(**kw)


# ---- findings 1 and 8: the cover's replace budget ------------------------------

def test_the_predicate_keeps_one_replace_for_the_cover():
    """After the re-entry and the first send of its cover, one re-send of an
    unfilled cancelled order must remain (limit 2), whichever side it is."""
    assert WW.REENTRY_REPLACE_LIMIT == X.CYCLE_UNFILLED_REPLACE_LIMIT == 2
    assert fault() is None and WW.reentry_fault(**STATE) is None
    assert fault(replaced=1) is None
    assert fault(replaces={UP: True, DOWN: False}) is None
    assert fault(replaces={UP: False, DOWN: True}) is None
    for change in (dict(replaced=2), dict(replaced=3),
                   dict(replaced=1, replaces={UP: True, DOWN: False}),
                   dict(replaced=1, replaces={UP: False, DOWN: True}),
                   dict(replaces={UP: True, DOWN: True}),
                   dict(replaced=2, replaces={UP: True, DOWN: True})):
        assert fault(**change) == "REENTRY_REPLACE_RESERVE", change
        # a state row: the planner's check and the send-time check agree
        assert WW.reentry_fault(**dict(STATE, **change)) == "REENTRY_REPLACE_RESERVE"
    for change in (dict(replaced=None), dict(replaced=-1), dict(replaced="0"),
                   dict(replaced=True), dict(replaces=None), dict(replaces={UP: False}),
                   dict(replaces={UP: 0, DOWN: 0}), dict(replaces={UP: None, DOWN: False}),
                   dict(replaces=B._Raises())):
        assert fault(**change) == "REENTRY_UNREADABLE", change
    # checked after the counts, before the confirmed inventory
    assert fault(replaced=2, aborted=6) == "REENTRY_ABORT_LIMIT"
    assert fault(replaced=2, working=1) == "REENTRY_REPLACE_RESERVE"


def _cancelled_unfilled(ex, market, side, *, at=79, reentry=True, venue=None):
    """A maker order of ours on `side`, sent at `at` s and cancelled with no
    fill. With `venue` it is known there as cancelled (stays for the run)."""
    src = B._rows(ex, market, state=X.FILLED)[0]
    row = dict(src, client_order_id="unfilled-" + side, side=side, qty="0.01", price="0.40",
               state=X.CANCELLED, filled_qty="0", filled_cost="0",
               venue_order_id="unfilled-" + side,
               created_at=(T0 + dt.timedelta(seconds=at)).isoformat(),
               **{X.CYCLE_CLASS_KEY: X.CYCLE_RISK if reentry else X.CYCLE_REDUCE})
    row.pop(X.CYCLE_REPLACE_KEY, None)
    if reentry:
        row.update({X.CYCLE_REENTRY_KEY: True, X.CYCLE_REENTRY_STAKE_KEY: "0.0040",
                    X.CYCLE_REENTRY_FLOOR_KEY: "0.0100"})
    ex._ledger["orders"][row["client_order_id"]] = row
    if venue is not None:
        venue.by_oid[row["venue_order_id"]] = {
            "client_order_id": row["client_order_id"], "market": market, "side": side,
            "price": row["price"], "qty": row["qty"], "mode": "MAKER", "post_only": True,
            "action": "BUY", "reason": row.get("reason")}
        venue.cum[row["venue_order_id"]] = "0"
        venue.retired.add(row["venue_order_id"])
    return row


def _mark_replaced(ex, market, n):
    for r in B._rows(ex, market, state=X.FILLED)[:n]:
        r[X.CYCLE_REPLACE_KEY] = True


def p_replace_budget_spent(ex, m, o):
    _mark_replaced(ex, m, 2)


def p_one_replace_left_and_the_cover_is_one(ex, m, o):
    _mark_replaced(ex, m, 1)
    _cancelled_unfilled(ex, m, B._other(o["side"]))


def p_one_replace_left_and_the_reentry_is_one(ex, m, o):
    _mark_replaced(ex, m, 1)
    _cancelled_unfilled(ex, m, o["side"])


def p_both_sides_would_replace(ex, m, o):
    _cancelled_unfilled(ex, m, UP, reentry=False)
    _cancelled_unfilled(ex, m, DOWN, reentry=False)


@pytest.mark.parametrize("perturb", [
    p_replace_budget_spent, p_one_replace_left_and_the_cover_is_one,
    p_one_replace_left_and_the_reentry_is_one, p_both_sides_would_replace,
], ids=lambda v: v.__name__)
def test_place_refuses_a_reentry_whose_cover_could_not_be_resent(tmp_path, perturb):
    """Finding 1, at `_place`: the first re-entry of `reversals` meets a
    ledger in which too little of the unfilled-replace budget is left."""
    seen = {}
    B._run(tmp_path, "reversals", A.SCENARIOS["reversals"],
           prepare=B._first_reentry_place(perturb, seen))
    assert seen.get("done") and seen["exempt"] is False and seen["rows_added"] == 0
    (w,) = seen["refused"]
    assert (w["reason"], w["reentry"]) == ("WINDOW_ORDER_CAP", "REENTRY_REPLACE_RESERVE"), w


def _from_first_reentry(change, seen):
    """A `prepare` hook: `change(sim, market, order)` is applied to the
    durable state at the first re-entry `_place` of the run, and STAYS."""
    def prepare(sim):
        ex = sim.ex
        real, real_step = ex._place, ex.step

        def place(market, order, now, report, *a, **k):
            cn = X.cycle_window_counts(ex._ledger["orders"], market)
            if ("done" not in seen and cn["sent"] >= 4 and order.get("post_only") is True
                    and not ex._cap_exempt(market, order["side"], order["qty"])):
                seen["done"] = dict(order)
                change(sim, market, order)
            return real(market, order, now, report, *a, **k)

        def step(**kw):
            out = real_step(**kw)
            seen.setdefault("refused", []).extend(
                (kw["t_in_window_s"], w.get("reason"), w.get("reentry"))
                for w in out.get("refused") or () if isinstance(w, dict))
            return out
        ex._place, ex.step = place, step
    return prepare


def test_no_reentry_is_sent_when_its_cover_could_never_be_sent(tmp_path):
    """Finding 1, whole window (`reversals`). Both replaces are spent and the
    latest UP order was cancelled unfilled, so a cover on UP would be a third
    replace. As reviewed: the DOWN re-entry of 80 s was sent and filled, its
    UP cover was never sent and 0.01 stayed unmatched to settlement. Now the
    re-entry is refused by name and the position stays balanced."""
    seen = {}

    def change(sim, market, order):
        assert order["side"] == DOWN
        _mark_replaced(sim.ex, market, 2)
        _cancelled_unfilled(sim.ex, market, UP, venue=sim.venue)

    run, kept = B._run(tmp_path, "reversals", A.SCENARIOS["reversals"],
                       prepare=_from_first_reentry(change, seen))
    assert seen.get("done")
    assert [(o["t"], o["qty"]) for o in run["orders"]] == [
        (t, q) for t, q, _ in B.REVERSALS_SENDS[:4]]
    assert run["final_inventory"][UP]["qty"] == run["final_inventory"][DOWN]["qty"] == "0.50"
    assert [r["client_order_id"] for r in marked(kept["rows"])] == ["unfilled-UP"]
    assert kept["counts"]["replaced"] == 2
    assert (80, "WINDOW_ORDER_CAP", "REENTRY_REPLACE_RESERVE") in seen["refused"]
    assert not [w for w in seen["refused"] if w[1] == "WINDOW_UNFILLED_REPLACE_LIMIT"]
    assert {t.get("reentry_state") for t in kept["traces"] if t["t"] > 80
            and "reentry_state" in t} <= {"REENTRY_REPLACE_RESERVE", "REENTRY_LATE"}
    rc = run["reconcile"]
    assert (rc["payoff_if_up_usd"], rc["payoff_if_down_usd"]) == ("0.0100", "0.0100")


def test_the_cover_of_a_reentry_is_still_sent_after_an_unfilled_one_on_its_side(tmp_path):
    """Finding 8 (evidence; passed as reviewed). A first re-entry on UP was
    cancelled unfilled; the second, on DOWN, fills. Its cover on UP is a
    re-send of an unfilled cancelled order: it is marked as one, it is sent,
    and one further re-send is still left for it."""
    seen = {}

    def change(sim, market, order):
        assert order["side"] == DOWN
        _cancelled_unfilled(sim.ex, market, UP, venue=sim.venue)

    run, kept = B._run(tmp_path, "reversals", A.SCENARIOS["reversals"],
                       prepare=_from_first_reentry(change, seen))
    assert [(o["t"], o["side"], o["qty"]) for o in run["orders"][4:6]] == [
        (80, DOWN, "0.01"), (85, UP, "0.01")]
    cover = next(r for r in kept["rows"] if r["side"] == UP and r["qty"] == "0.01"
                 and r["client_order_id"] != "unfilled-UP")
    assert cover[X.CYCLE_REPLACE_KEY] is True and cover[X.CYCLE_CLASS_KEY] == X.CYCLE_REDUCE
    assert D(cover["filled_qty"]) == D(".01")
    assert kept["counts"]["replaced"] == 1 < X.CYCLE_UNFILLED_REPLACE_LIMIT
    assert run["final_inventory"][UP]["qty"] == run["final_inventory"][DOWN]["qty"] == "0.51"
    assert not seen["refused"] and len(marked(kept["rows"])) == 2    # the limit of two


# ---- findings 2 and 7: a maker fill whose commission the venue has not stated ----

def test_the_predicate_refuses_while_a_maker_fill_has_no_stated_commission():
    assert fault(maker_fee_unstated=0) is None
    for n in (1, 2, 7):
        assert fault(maker_fee_unstated=n) == "REENTRY_FEE_UNVERIFIED"
        assert WW.reentry_fault(**dict(STATE, maker_fee_unstated=n)) == "REENTRY_FEE_UNVERIFIED"
    for bad in (None, -1, "0", True, 0.0):
        assert fault(maker_fee_unstated=bad) == "REENTRY_UNREADABLE", bad
    assert fault(maker_fee_unstated=1, crossing_filled=True) == "REENTRY_AFTER_CROSSING"
    assert fault(maker_fee_unstated=1, qty={UP: D(".51"), DOWN: D(".50")}) \
        == "REENTRY_FEE_UNVERIFIED"


def _filled_maker(ex, m):
    return B._rows(ex, m, state=X.FILLED, post_only=True)[0]


def p_fee_never_stated(ex, m, o):
    r = _filled_maker(ex, m)
    r.pop("venue_fees", None)
    r.pop("venue_fees_terminal", None)


def p_fee_stated_only_before_the_terminal_read(ex, m, o):
    _filled_maker(ex, m).pop("venue_fees_terminal", None)


def p_fee_unreadable(ex, m, o):
    _filled_maker(ex, m)["venue_fees_terminal"] = "abc"


def p_fee_negative(ex, m, o):
    _filled_maker(ex, m)["venue_fees_terminal"] = "-0.01"


def p_filled_qty_unreadable(ex, m, o):
    _filled_maker(ex, m)["filled_qty"] = "abc"


def p_fee_stated_and_counted(ex, m, o):
    r = _filled_maker(ex, m)
    r["venue_fees"] = r["venue_fees_terminal"] = "0.0060"     # floor .004: stake .0047 too much


def p_fee_stated_takes_the_whole_floor(ex, m, o):
    r = _filled_maker(ex, m)
    r["venue_fees"] = r["venue_fees_terminal"] = "0.0100"


@pytest.mark.parametrize("perturb,name", [
    (p_fee_never_stated, "REENTRY_FEE_UNVERIFIED"),
    (p_fee_stated_only_before_the_terminal_read, "REENTRY_FEE_UNVERIFIED"),
    (p_fee_unreadable, "REENTRY_FEE_UNVERIFIED"),
    (p_fee_negative, "REENTRY_FEE_UNVERIFIED"),
    (p_filled_qty_unreadable, "REENTRY_UNREADABLE"),
    (p_fee_stated_and_counted, "REENTRY_STAKE"),
    (p_fee_stated_takes_the_whole_floor, "REENTRY_NOT_WINWIN"),
], ids=lambda v: getattr(v, "__name__", v))
def test_place_refuses_a_reentry_on_an_unstated_maker_commission(tmp_path, perturb, name):
    """Finding 2, at `_place`: the floor is confirmed only when a terminal
    read stated the commission of every filled maker order of the window."""
    seen = {}
    B._run(tmp_path, "reversals", A.SCENARIOS["reversals"],
           prepare=B._first_reentry_place(perturb, seen))
    assert seen.get("done") and seen["rows_added"] == 0
    (w,) = seen["refused"]
    assert (w["reason"], w["reentry"]) == ("WINDOW_ORDER_CAP", name), w


@pytest.mark.parametrize("name", ["reversals", "oscillating_fast"])
def test_a_venue_that_states_no_commission_gets_no_reentry(tmp_path, name):
    """Finding 2, whole window: the venue's order rows carry no commission
    field at all. As reviewed both re-entries were sent on a floor that
    assumed zero. Now none is: the default package's orders, nothing else."""
    def prepare(sim):
        real = sim.venue.order

        def order(oid):
            row = real(oid)
            row.pop("commissionNotionalTotalCollected", None)
            return row
        sim.venue.order = order

    run, kept = B._run(tmp_path, name, A.SCENARIOS[name], prepare=prepare)
    assert not marked(kept["rows"]) and kept["reentry"] == {"sent": 0, "stake_usd": D(0)}
    assert all(r.get("venue_fees_terminal") is None for r in kept["rows"])
    states = {t["reentry_state"] for t in kept["traces"] if "reentry_state" in t}
    assert "REENTRY_FEE_UNVERIFIED" in states and "ELIGIBLE" not in states
    # exactly what the package without the rule sends on the same venue
    with recording():
        base = A.run_scenario(CA.proposed(), name, A.SCENARIOS[name],
                              workdir=str(tmp_path / "base"), conservative=D(1), venue=D(10),
                              prepare=prepare)
    # (the two opening legs leave in either order)
    sends = lambda r: sorted((o["t"], o["side"], o["qty"], o["price"], o["post_only"])  # noqa: E731
                             for o in r["orders"])
    assert sends(run) == sends(base) and run["final_inventory"] == base["final_inventory"]


# ---- findings 3 and 9: the setting after the package -------------------------------

def test_retirement_blanks_the_setting_of_a_reentry_package_only():
    """As reviewed, retirement left L5_BTC5M_CYCLE_WINWIN_REENTRY set and the
    next default package was refused on its bounds."""
    base = _package(CA.ARGS)
    assert X.CYCLE_REENTRY_ENV not in base["ownership"]["keys"]
    out = P.first_check_retirement(base, _disarmed(base), reconciled=True,
                                   provenance=base["ownership"])
    assert X.CYCLE_REENTRY_ENV not in out
    for n in ("1", "2"):
        pkg = reentry_package(n)
        own = pkg["ownership"]
        assert own == P.ownership_record(pkg["campaign_id"], pkg["arm_set"])
        assert own["keys"][X.CYCLE_REENTRY_ENV] == P._digest(n)
        assert set(own["keys"]) == set(base["ownership"]["keys"]) | {X.CYCLE_REENTRY_ENV}
        # the package's own closeout set was applied: the setting is blank already
        closed = _disarmed(pkg)
        assert closed[X.CYCLE_REENTRY_ENV] == ""
        out = P.first_check_retirement(pkg, closed, reconciled=True, provenance=own)
        assert out[X.CYCLE_REENTRY_ENV] == "" and set(out) == set(own["keys"])
        # the reviewed case: only the static disarm was applied, the setting is still on
        env = dict(closed, **{X.CYCLE_REENTRY_ENV: n})
        assert all(env[k] == v for k, v in P.closeout_set().items())
        out = P.first_check_retirement(pkg, env, reconciled=True, provenance=own)
        assert out[X.CYCLE_REENTRY_ENV] == "" and set(out) == set(own["keys"])
        assert set(out.values()) == {""}
        # the service after retirement, then an unchanged default package
        after = dict(env, **out)
        assert X.cycle_reentry_limit(after) == (None, None)
        later = dict(after, **base["arm_set"])
        assert X.CYCLE_REENTRY_ENV not in base["arm_set"]
        assert X.cycle_reentry_limit(later) == (None, None)
        # a setting that is no longer this package's value refuses the whole retirement
        other = "1" if n == "2" else "2"
        with pytest.raises(ValueError, match="GRANT_CONFLICT:" + X.CYCLE_REENTRY_ENV):
            P.first_check_retirement(pkg, dict(env, **{X.CYCLE_REENTRY_ENV: other}),
                                     reconciled=True, provenance=own)
        with pytest.raises(ValueError, match="GRANT_CONFLICT:" + X.CYCLE_REENTRY_ENV):
            P.first_check_retirement(pkg, dict(env, **{X.CYCLE_REENTRY_ENV: "3"}),
                                     reconciled=True, provenance=own)
        # the record of a package without the rule does not own the setting
        with pytest.raises(ValueError, match="FIRST_CHECK_NOT_OWNER"):
            P.first_check_retirement(pkg, env, reconciled=True,
                                     provenance=base["ownership"])
        # the closeout set blanks it as before
        assert pkg["closeout_set"][X.CYCLE_REENTRY_ENV] == ""


# ---- finding 4: the crossing-order guard counts sent re-entries only ---------------

@pytest.mark.parametrize("confirmed,refused", [(True, False), (False, True)])
def test_a_reentry_that_was_never_sent_does_not_block_the_crossing_order(
        tmp_path, confirmed, refused):
    """`stranded_mild`, the crossing order of 10 s. A re-entry row that is a
    CONFIRMED pre-send abort never reached the venue: as reviewed it refused
    the crossing order REENTRY_NO_CROSSING. A row whose abort is not
    confirmed counts as sent and still refuses it."""
    seen = {}

    def prepare(sim):
        ex = sim.ex
        real = ex._place

        def place(market, order, now, report, *a, **k):
            if "done" in seen or order.get("post_only") is not False:
                return real(market, order, now, report, *a, **k)
            seen["done"] = True
            src = B._rows(ex, market, state=X.FILLED)[0]
            ex._ledger["orders"]["vetoed"] = dict(
                src, client_order_id="vetoed", qty="0.01", state=X.CANCELLED,
                filled_qty="0", filled_cost="0",
                venue_order_id=None if confirmed else "v-unknown",
                presend_abort={"why": "POSITION_CYCLE_SEND_CUTOFF"},
                **{X.CYCLE_REENTRY_KEY: True, X.CYCLE_REENTRY_STAKE_KEY: "0.0040",
                   X.CYCLE_CLASS_KEY: X.CYCLE_RISK})
            seen["counted"] = X.cycle_reentry_counts(ex._ledger["orders"], market)["sent"]
            before = len(report["refused"])
            try:
                return real(market, order, now, report, *a, **k)
            finally:
                seen["refused"] = [dict(w) for w in report["refused"][before:]]
                if refused:
                    del report["refused"][before:]
                del ex._ledger["orders"]["vetoed"]
        ex._place = place

    run, kept = B._run(tmp_path, "stranded_mild", A.SCENARIOS["stranded_mild"], prepare=prepare)
    assert seen["counted"] == (0 if confirmed else 1)
    if refused:
        (w,) = seen["refused"]
        assert (w["reason"], w["reentry"]) == ("WINDOW_TAKER_LIMIT", "REENTRY_NO_CROSSING")
    else:
        assert not seen["refused"]
        assert [(o["t"], o["post_only"]) for o in run["orders"]][:3] == [
            (0, True), (0, True), (10, False)]


# ---- findings 5, 6, 3/9: what the approval summary must say ------------------------

def test_the_approval_summary_states_what_the_grades_do_not_show():
    for n in ("1", "2"):
        text = "\n".join(reentry_package(n)["approval_summary"])
        for needle in (
                "The six admission grades count orders, not size",
                "at most 0.02 contract",
                "not evidence that accumulation works",
                "only when both opening maker orders fill, or when the crossing order does "
                "not fill and a maker re-send does",
                "After a filled crossing order the rule sends nothing",
                "Break-even pairing rate about 96%",
                "every filled maker order of the window",
                "REENTRY_FEE_UNVERIFIED",
                "Confirm the venue's maker commission",
                "closeout_set or first_check_retirement",
                X.POSITION_CYCLE_INVALID + ":FIRST_CHECK_BOUNDS"):
            assert needle in text, needle
    plain = json.dumps(_package(CA.ARGS))
    assert "admission grades" not in plain and "REENTRY_FEE_UNVERIFIED" not in plain


def test_the_grades_are_met_with_one_hundredth_lots_only():
    """Findings 5 and 6, as figures: what the 6-of-6 run adds and when."""
    with recording() as kept:
        out = A.simulate_admission(reentry_env("2"), conservative_headroom="1.00")
    assert out["ok"]
    for name, run in out["runs"].items():
        opening = D(".50")
        final = {s: D(run["final_inventory"][s]["qty"]) for s in (UP, DOWN)}
        # all the rule ever adds to a 0.50 position: at most 0.02 a side
        assert max(final.values()) <= opening + 2 * X.CYCLE_REENTRY_QTY
        for r in marked(kept[name]["rows"]):
            assert D(r["qty"]) == X.CYCLE_REENTRY_QTY
        crossed = [r for r in kept[name]["rows"] if r["post_only"] is False
                   and D(r["filled_qty"]) > 0]
        # no run of the grader shows a re-entry after a filled crossing order
        assert not crossed
    gain = D(out["runs"]["reversals"]["reconcile"]["payoff_if_up_usd"]) - D("0.0100")
    assert gain == D("0.0011")
    strand = D("0.24")
    assert (strand / (strand + D("0.0100"))).quantize(D("0.001")) == D("0.960")
    assert (strand / (strand + D("0.0111"))).quantize(D("0.001")) == D("0.956")
