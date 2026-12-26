"""Synthetic first-check orders. Exercise Session with an actual venue double.

Start with two equal resting makers. A scripted fill beats the cancellation
of one. Refresh market terms and the opposing ask only after cancellation.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_shared_reservation as RESV
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_winwin_live_fix2 import M0, T0


def _run(tmp_path, *, ask, heavy="UP", paid=".50", maker_fee="0",
         coefficient=".11", minimum=".01", invalid=None, reread_delay=0,
         zero_ioc_commission=False, ioc_commission=None, inspect=None):
    seen = {"orders": [], "books": []}

    def path(t):
        # Before the cancellation the missing side would cost .54. Both
        # the new price and market terms must come from the refreshed book.
        after = seen.get("withdrawn")
        bid = (1 - D(ask)) if after else D(".49") if t < 5 else D(".46")
        offer = bid + D(".02")
        if heavy == "DOWN":
            bid, offer = 1 - offer, 1 - bid
        return dict(bid=bid, ask=offer, age_s=.05, venue_tick=D(".01"),
                    min_trade_qty=D(minimum) if after else D(".01"),
                    fee_coefficient=D(coefficient) if after else D(".11"))

    def prepare(sim):
        v = sim.venue
        sim.session.book_fn = lambda m: path(sim.clock() - T0.timestamp())
        cancel, order = v.cancel, v.order
        fresh, step = sim.session._reread_step_book, sim.ex.step

        def cancel_open(oid, market_slug=None):
            if sim.clock() - T0.timestamp() == 5:
                seen["withdrawn"] = True
                if v.by_oid[oid]["side"] == heavy:
                    seen["cancel_requested"] = True
                    if not invalid:
                        v.fill(oid, D(paid))
            return cancel(oid, market_slug)

        def commission(oid):
            row = order(oid)
            if (invalid and sim.clock() - T0.timestamp() == 5
                    and v.by_oid[oid]["side"] == heavy and v.by_oid[oid]["post_only"]
                    and (invalid[0] == "poll" or seen.get("cancel_requested"))):
                # The simulated venue never filled this order. A response
                # for a different order must not create hedgeable inventory.
                row.update(state="ORDER_STATE_FILLED", cumQuantity=".50", leavesQuantity="0")
                row[invalid[1]] = "unrelated"
                seen["injected"] = True
            if D(row["cumQuantity"]):
                intent = v.by_oid[oid]
                fee = D(maker_fee) if intent["post_only"] else (
                    D(coefficient) * D(row["cumQuantity"]) * D(ask) * (1 - D(ask))
                ).quantize(D(".01"), rounding="ROUND_CEILING")
                if zero_ioc_commission and not intent["post_only"]:
                    fee = D(0)
                if ioc_commission is not None and not intent["post_only"]:
                    if ioc_commission == "missing":
                        row.pop("commissionNotionalTotalCollected", None)
                        return row                 # the venue states no commission
                    fee = D(ioc_commission)
                row["commissionNotionalTotalCollected"] = {"value": str(fee)}
            return row

        def reread(market):
            if reread_delay:
                sim.clock.sleep(reread_delay)
            book = fresh(market)
            seen["books"].append(dict(book))
            return book

        def trace(**kw):
            result = step(**kw)
            if kw["t_in_window_s"] == 5:
                seen["cancel_step"] = result
            if kw["t_in_window_s"] == 10:
                seen["next_reserve"] = RESV.aggregate()["usd"]
            return result

        v.cancel, v.order = cancel_open, commission
        sim.session._reread_step_book, sim.ex.step = reread, trace

    def on_send(sim, oid, intent):
        seen["orders"].append(dict(intent, reserve=RESV.aggregate()["usd"]))
        if not intent["post_only"]:
            sim.venue.fill(oid)

    run = A.run_scenario(first_check_env(), "fee_and_size", path,
                         workdir=str(tmp_path), conservative=D(1), venue=D(10),
                         prepare=prepare, post_submit=on_send, inspect=inspect)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    assert run["reconcile"]["qty_match"]
    assert {o["side"] for o in seen["orders"][:2] if o["post_only"]
            and D(o["price"]) == D(".48") and D(o["qty"]) == D(".50")} == {"UP", "DOWN"}
    report = seen["cancel_step"]
    assert not (report.get("winwin") or {}).get("why", "").startswith("INVENTORY_FIRST_ERROR")
    if invalid:
        assert seen.get("injected")
    else:
        assert any(f["side"] == heavy and f["qty"] == D(paid) for f in report["fills"])
        assert seen["books"] and seen["books"][0]["min_trade_qty"] == D(minimum)
        assert seen["books"][0]["fee_coefficient"] == D(coefficient)
    orders = seen["orders"][2:]
    crosses = [o for o in orders if not o["post_only"]]
    assert len(crosses) <= 1
    assert all(o["side"] != heavy and o["reason"] == X.TAKER_OPEN_COMPLETE_REASON
               and D(o["price"]) == D(ask) and D(o["qty"]) <= D(paid) for o in crosses)
    run["next_reserve"] = seen.get("next_reserve")
    return run, report, orders, crosses


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_zero_wait_when_first_fill_stamp_rounds_up(tmp_path, heavy):
    # The cancellation starts at 5.00, the refreshed book arrives at
    # 5.27, and the first observed fill is stamped 5.3. The price move
    # alone does not trigger a cross. Assert this step, not a later one.
    _, report, _, crosses = _run(tmp_path, heavy=heavy, ask=".54", reread_delay=.27)
    fallback = report["maker_hybrid"]["fallback"]
    assert not fallback["eval"]["by_move"] and fallback["eval"]["by_wait"]
    assert D(fallback["eval"]["elapsed_s"]) == 0
    assert fallback["outcome"] == "FILLED" and len(crosses) == 1


@pytest.mark.parametrize("when", ["poll", "cancel"])
@pytest.mark.parametrize("field", ["id", "marketSlug"])
def test_discard_an_unrelated_fill_before_booking_or_recovery(tmp_path, field, when):
    run, report, _, crosses = _run(tmp_path, ask=".54", invalid=(when, field))
    assert not report["fills"] and not crosses
    assert not [o for o in run["orders"] if o["t"] == 5]
    assert all(D(q) == 0 for q in run["reconcile"]["ledger_qty"].values())


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_edge_of_full_quantity_allowance_can_fail_partial_fee_bound(tmp_path, heavy):
    # .50 all-in basis, .54 limit, .02 fee on .50. A .20 fill can pay
    # .01 and cost .09 per share even though the full order fits exactly.
    _, report, _, crosses = _run(tmp_path, heavy=heavy, ask=".54", maker_fee=".01")
    assert not crosses
    assert report["opening_cancel_fill"]["outcome"] == "NO_CROSS:FIRST_CHECK_PARTIAL_FEE"


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_zero_ioc_commission_cannot_fund_a_new_maker(tmp_path, heavy):
    # The first venue statement may precede a fee correction. The pair
    # earns .01 before fees and loses .01 under the .02 recovery estimate.
    run, report, orders, crosses = _run(
        tmp_path, heavy=heavy, ask=".50", zero_ioc_commission=True)
    cross, = crosses
    assert D(cross["qty"]) == D(".50") and D(cross["price"]) == D(".50")
    fallback = report["maker_hybrid"]["fallback"]
    assert fallback["outcome"] == "FILLED"
    leg, = fallback["attempt"]["legs"].values()
    assert D(leg["fee"]) == 0 and D(leg["fee_formula"]) == D(".02")
    assert run["next_reserve"] == D(".51")
    assert D(run["reconcile"]["fees_usd"]) == 0
    assert not orders[orders.index(cross) + 1:]


@pytest.mark.parametrize("heavy", ["UP", "DOWN"])
def test_recovery_accounts_for_the_paid_maker_fee(tmp_path, heavy):
    run, report, _, crosses = _run(tmp_path, heavy=heavy, ask=".52", maker_fee=".01")
    cross, = crosses
    assert D(cross["qty"]) == D(".50")
    assert cross["reserve"] == D(".53")  # .24 + .01 paid, .26 + .02 reserved
    assert run["next_reserve"] == D(".53")
    plan = report["maker_hybrid"]["fallback"]["plan"]
    assert D(plan["heavy_avg"]) == D(".50")  # (.48 * .50 + .01) / .50
    assert D(plan["marginal_loss_usd"]) == D(".03")
    rec = run["reconcile"]
    assert D(rec["fees_usd"]) == D(".03")
    assert all(D(rec["payoff_if_" + side + "_usd"]) == D("-.03") for side in ("up", "down"))


def test_paid_maker_fee_can_turn_an_otherwise_admissible_cross_into_a_refusal(tmp_path):
    # The order with a one-cent paid fee passed above. A paid
    # commission of .02 on .50 shares makes that recovery ineligible.
    run, _, _, crosses = _run(tmp_path, ask=".52", maker_fee=".02")
    assert not crosses
    assert D(run["reconcile"]["fees_usd"]) == D(".02")


def test_no_cross_when_the_refreshed_fee_exceeds_the_reservation_basis(tmp_path):
    # At this offer a .23 coefficient would charge .03 on .50, but the
    # .11 reservation basis would hold only .02.
    _, _, _, crosses = _run(tmp_path, ask=".53", coefficient=".23")
    assert not crosses


def test_reduced_recovery_cannot_go_below_the_refreshed_minimum(tmp_path):
    # The usual planner could afford .37 at this price. The new minimum
    # is .50. Neither rounding up nor sending the .37 is permissible.
    _, _, orders, crosses = _run(tmp_path, ask=".57", minimum=".50")
    assert not crosses
    assert all(D(o["qty"]) >= D(".50") for o in orders)


def test_subminimum_gap_cannot_send_a_taker_or_resting_maker(tmp_path):
    # A partial fill may leave less inventory than the minimum order size.
    _, _, orders, _ = _run(tmp_path, ask=".54", minimum=".50", paid=".20")
    assert not orders


def test_full_recovery_does_not_allow_a_subminimum_followup_maker(tmp_path):
    run, _, orders, crosses = _run(tmp_path, ask=".54", minimum=".50")
    cross, = crosses
    assert D(cross["qty"]) == D(".50") and run["recovery_check"]["ok"]
    assert all(D(o["qty"]) >= D(".50") for o in orders)


@pytest.mark.parametrize("gross,loss,reason", [
    (".005", ".50", "RESERVATION_WOULD_EXCEED_CAP"),
    (".50", ".005", "RESERVATION_WOULD_EXCEED_LOSS_ROOM"),
])
def test_small_maker_needs_room_for_the_fee_before_submit(tmp_path, monkeypatch, gross, loss, reason):
    # A .01 share maker at .02 costs .0002. That amount alone fits each
    # cap. The potential one-cent charge must be held under the same lock.
    for key, value in first_check_env().items():
        monkeypatch.setenv(key, value)
    ex = X.Btc5mExecutor(None, str(tmp_path / "ledger.json"), now_fn=lambda: T0)
    ex._step_loss_room = D(loss)
    why, terms = ex._resv_split_terms(M0, "UP", D(".01"), D(".02"), True, T0, {})
    assert why is None and terms["usd"] >= D(".0102")
    path = str(tmp_path / "reservation.json")
    result = RESV.reserve(lane=X.STRATEGY, key="tiny-maker", now=T0,
                          usd=terms["usd"], cap_usd=D(gross), file_path=path, **terms["kw"])
    assert not result["ok"] and result["reason"] == reason
    assert RESV.aggregate(path)["usd"] == 0


# ---- terminal verification of the crossing order's commission, end to end ----

@pytest.mark.parametrize("commission,state", [
    (None, X.RECOVERY_FEE_VERIFIED),          # the formula fee (.02), equal to the reserve
    ("missing", X.RECOVERY_FEE_UNVERIFIED),   # never stated: not zero
    (".05", X.RECOVERY_FEE_EXCEEDED),         # above the reserved maximum
])
def test_terminal_fee_verification_through_a_session(tmp_path, commission, state):
    """A profitable recovery (.48 + .46 + fee): with a verified commission the
    cycle goes on and adds; with an unknown or excessive one no order that adds
    risk is sent for the rest of the window, and the session report says why."""
    seen = {}

    def inspect(sim, out):
        seen["state"] = sim.ex.cycle_recovery_fee(M0)
        seen["report"] = [e for e in sim.session.events if e.get("kind") == "L5_BTC5M_SESSION_REPORT"]
        seen["refused"] = [r.get("reason") if isinstance(r, dict) else r
                           for s in sim.steps() for r in (s.get("refused") or ())]
    run, report, orders, crosses = _run(tmp_path, ask=".46", ioc_commission=commission,
                                        inspect=inspect)
    cross, = crosses
    after = orders[orders.index(cross) + 1:]
    assert seen["state"]["state"] == state
    (report,) = seen["report"]
    assert report["recovery_fee"] == seen["state"]              # surfaced in the session report
    row, = seen["state"]["rows"]
    assert row["reserved_max"] == "0.02"                         # .11 * .50 * .46 * .54 = .0137 -> .02
    if state == X.RECOVERY_FEE_VERIFIED:
        # .24 + .23 + .02 = .49 paid for a .50 pair: one cent of surplus, and
        # the fourth send of the window is a small add (new risk)
        assert row["stated"] == row["counted"] == "0.02"
        assert D(seen["state"]["matched_loss_usd"]) == D("-.03") + D(".02")
        assert [(o["post_only"], D(o["qty"]) <= D(".10")) for o in after] == [(True, True)]
    else:
        assert not after                                         # nothing that adds risk, nothing at all
        if commission == "missing":
            assert row["stated"] is None and row["counted"] == "0.02"   # the reserve, not zero
            assert D(run["reconcile"]["fees_usd"]) == D(".02")
        else:
            assert row["stated"] == "0.05" and D(run["reconcile"]["fees_usd"]) == D(".05")
