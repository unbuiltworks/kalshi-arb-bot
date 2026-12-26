"""Explicit, findable pins for the last checks before the opening recovery
crosses: the per-contract loss bound at send time, confirmation of the
withdrawn sibling, and the opening leg's commission in the all-in cost.

Offline only. The rigs are those of test_l5_btc5m_first_check_race and
test_l5_btc5m_first_check_fees: simulated venue, real executor and gates.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_first_check_fees import _run
from tests.test_l5_btc5m_first_check_race import _race


# ---- 1. the $0.08 per-contract bound, on confirmed inventory at send time ----

@pytest.mark.parametrize("heavy_cost,why", [
    ("0.2400", None),                               # .53 + .04 + .48 - 1 = .05
    ("0.2550", None),                               # .53 + .04 + .51 - 1 = .08 exactly: just inside
    ("0.2551", "FIRST_CHECK_PER_CONTRACT_LOSS"),    # .0802: just over
    ("0.2600", "FIRST_CHECK_PER_CONTRACT_LOSS"),    # a .01 opening commission too many
])
def test_per_contract_bound_just_inside_and_just_over(monkeypatch, heavy_cost, why):
    # reserved fee: .11 * .50 * .53 * .47 = .0137 -> .02, i.e. .04 per contract
    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
    assert X.first_check_per_contract_fault(
        D(".53"), D(".50"), D(".50"), D(heavy_cost), D(".08")) == why


@pytest.mark.parametrize("args", [
    (None, ".50", ".50", ".24", ".08"), ("n/a", ".50", ".50", ".24", ".08"),
    (".53", None, ".50", ".24", ".08"), (".53", "0", ".50", ".24", ".08"),
    (".53", ".50", None, ".24", ".08"), (".53", ".50", "0", ".24", ".08"),
    (".53", ".50", ".50", None, ".08"), (".53", ".50", ".50", "-.01", ".08"),
    (".53", ".50", ".50", ".24", None), (".53", ".50", ".50", ".24", "0"),
    (".53", ".50", ".50", ".24", ".10"),          # a wider bound is not accepted here
    (".53", ".60", ".50", ".24", ".08"),          # larger than the confirmed heavy quantity
    ("1.00", ".50", ".50", ".24", ".08"), ("0", ".50", ".50", ".24", ".08"),
])
def test_per_contract_bound_refuses_unreadable_input(args):
    assert X.first_check_per_contract_fault(*args) == "FIRST_CHECK_PER_CONTRACT_UNREADABLE"


def _refusals(monkeypatch):
    refused = []
    real = X.Btc5mExecutor.step

    def step(self, **kw):
        out = real(self, **kw)
        refused.extend(out.get("refused") or ())
        return out
    monkeypatch.setattr(X.Btc5mExecutor, "step", step)
    return refused


@pytest.mark.parametrize("verdict", ["FIRST_CHECK_PER_CONTRACT_LOSS",
                                     "FIRST_CHECK_PER_CONTRACT_UNREADABLE"])
def test_placement_asks_the_bound_with_confirmed_figures_and_obeys_it(tmp_path, monkeypatch, verdict):
    """`_place` hands the check the IOC's own limit and quantity and the
    CONFIRMED heavy leg (.50 for .24), with the .08 bound; when the check
    refuses, nothing crosses."""
    asked = []

    def check(price, qty, heavy_qty, heavy_cost, limit):
        asked.append((D(str(price)), D(str(qty)), D(str(heavy_qty)), D(str(heavy_cost)), limit))
        return verdict
    monkeypatch.setattr(X, "first_check_per_contract_fault", check)
    refused = _refusals(monkeypatch)
    try:
        _, seen = _race(tmp_path, "UP")
    except AssertionError:
        seen = None                                # the rig's own expectations assume a crossing
    assert asked and asked[0] == (D(".53"), D(".50"), D(".50"), D(".24"), D(".08"))
    reasons = {w["reason"] for w in refused if isinstance(w, dict)}
    assert verdict in reasons
    assert all(w["order"]["post_only"] is False for w in refused
               if isinstance(w, dict) and w["reason"] == verdict)
    if seen is not None:
        assert not [o for o in seen["sent"] if o["post_only"] is False]


def test_the_real_bound_lets_the_reference_recovery_through(tmp_path):
    # .48 opening + .53 offer + .02 fee on .50: .05 per contract, inside .08
    _, seen = _race(tmp_path, "UP")
    order, = seen["sent"]
    assert order["post_only"] is False and D(order["price"]) == D(".53")


# ---- 2. sibling confirmation before the crossing ----

@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_ioc_is_sent_only_after_both_withdrawn_makers_are_read_terminal(tmp_path, heavy):
    _, seen = _race(tmp_path, heavy)
    # at the moment of the crossing: second 5, after one refreshed book, and
    # no maker of ours still working at the venue
    assert seen["ioc"] == [(5, 1, [])]
    trace = seen["report"]["opening_cancel_fill"]
    # each withdrawn order was read again after its cancel: confirmation and
    # the terminal read that states its final filled quantity
    for oid in seen["cancel"].values():
        assert seen["books"][0].count(oid) >= 2
    cancelled = {c["side"]: c for c in seen["report"]["cancelled"]}
    assert all(c["terminal"] for c in cancelled.values())
    light = "DOWN" if heavy == "UP" else "UP"
    assert cancelled[heavy]["filled"] == D(".50") and cancelled[light]["filled"] == D("0")
    assert D(trace["withdrawn_reconciled"][cancelled[heavy]["id"]]) == D(".50")
    order, = seen["sent"]
    assert order["side"] == light and D(order["qty"]) == D(".50")     # the confirmed gap


@pytest.mark.parametrize("fault,outcome", [
    ("pending", "OPENING_NOT_CONFIRMED"),          # cancel not yet terminal
    ("read_error", "OPENING_NOT_CONFIRMED"),       # terminal read failed
    ("reconcile_error", "WITHDRAWN_NOT_RECONCILED"),
])
def test_no_ioc_while_the_sibling_is_not_confirmed_terminal(tmp_path, fault, outcome):
    _, seen = _race(tmp_path, fault=fault)
    assert seen["sent"] == [] and not [o for o in seen["sent"] if o["post_only"] is False]
    assert seen["report"]["opening_cancel_fill"]["outcome"] == outcome


@pytest.mark.parametrize("state,leaves", [("ORDER_STATE_CANCEL_REQUESTED", None),
                                          ("ORDER_STATE_CANCEL_REJECTED", None)])
def test_no_ioc_on_an_ambiguous_cancel_of_the_sibling(tmp_path, state, leaves):
    _, seen = _race(tmp_path, fault=(state, leaves))
    assert not seen["sent"]
    light, = [c for c in seen["report"]["cancelled"] if c["side"] == "DOWN"]
    assert not light["terminal"] and light["state"] == X.UNCERTAIN


def test_a_partial_fill_found_during_withdrawal_sizes_the_ioc_to_the_confirmed_gap(tmp_path):
    # the heavy opening leg turns out filled for .30 only when it is cancelled:
    # the crossing order is .30, not the .50 that was posted
    _, _, _, crosses = _run(tmp_path, ask=".52", paid=".30")
    cross, = crosses
    assert D(cross["qty"]) == D(".30") and D(cross["price"]) == D(".52")


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_a_fill_of_the_missing_side_during_withdrawal_means_no_ioc_at_all(tmp_path, heavy):
    """What the code does, stated plainly: the crossing order exists only for
    an EMPTY side. If the sibling on that side fills .10 while it is being
    withdrawn the side is no longer empty and no IOC is sent (it is not
    shrunk to .40); the remaining gap is left to maker orders."""
    _, seen = _race(tmp_path, heavy, fault="sibling")
    assert seen["sent"] == [] and not seen["ioc"]
    fallback = seen["report"]["maker_hybrid"]["fallback"]
    assert fallback["raced_fill"] is True and fallback["outcome"] == "NO_EMPTY_LEG_TO_COVER"


# ---- 3. the opening leg's commission is part of the all-in cost ----

def test_opening_commission_is_counted_in_the_all_in_cost(tmp_path):
    free, report0, _, crosses0 = _run(tmp_path / "a", ask=".52")
    paid, report1, _, crosses1 = _run(tmp_path / "b", ask=".52", maker_fee=".01")
    assert len(crosses0) == len(crosses1) == 1
    plan0 = report0["maker_hybrid"]["fallback"]["plan"]
    plan1 = report1["maker_hybrid"]["fallback"]["plan"]
    assert D(plan0["heavy_avg"]) == D(".48")                  # .24 / .50
    assert D(plan1["heavy_avg"]) == D(".50")                  # (.24 + .01) / .50
    # .50 * (.48 + .52) + .02 IOC fee = .52 -> -.02 ; with the .01 commission -.03
    assert D(plan1["marginal_loss_usd"]) - D(plan0["marginal_loss_usd"]) == D(".01")
    assert all(D(free["reconcile"]["payoff_if_" + s + "_usd"]) == D("-.02") for s in ("up", "down"))
    assert all(D(paid["reconcile"]["payoff_if_" + s + "_usd"]) == D("-.03") for s in ("up", "down"))
    assert D(paid["reconcile"]["fees_usd"]) == D(".03")


def test_opening_commission_turns_a_marginal_cross_into_a_refusal(tmp_path):
    # same book, same quantity: .01 of commission crosses, .02 does not
    _, _, _, crosses = _run(tmp_path / "a", ask=".52", maker_fee=".01")
    assert len(crosses) == 1
    run, _, orders, crosses = _run(tmp_path / "b", ask=".52", maker_fee=".02")
    assert not crosses and all(o["post_only"] for o in orders)
    assert D(run["reconcile"]["fees_usd"]) == D(".02")       # only the opening commission was paid


def test_opening_commission_is_in_the_per_contract_figure_at_placement(tmp_path, monkeypatch):
    asked = []
    real = X.first_check_per_contract_fault

    def check(price, qty, heavy_qty, heavy_cost, limit):
        asked.append((D(str(qty)), D(str(heavy_qty)), D(str(heavy_cost))))
        return real(price, qty, heavy_qty, heavy_cost, limit)
    monkeypatch.setattr(X, "first_check_per_contract_fault", check)
    _, _, _, crosses = _run(tmp_path, ask=".52", maker_fee=".01")
    assert len(crosses) == 1
    assert asked == [(D(".50"), D(".50"), D(".25"))]          # .24 paid + .01 commission
