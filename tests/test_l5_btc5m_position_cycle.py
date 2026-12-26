"""Offline position-cycle tests through Session, real executor and scripted venue.

Every asserted placement is observed at transport.submit. Neither a proposal nor
a successful preflight qualifies as a fill.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import l5_btc5m_admission_check as A
from tests.l5_btc5m_inventory_first_admission import lane_env, plateau
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package
from tests.test_l5_btc5m_package_inventory_first import COMMON

UP, DOWN = "UP", "DOWN"
DROP = [(0, ".50"), (5, ".38"), (10, ".20"), (35, ".10")]
BOUNCE = DROP + [(45, ".68")]


def _run(tmp_path, *, heavy=UP, points=BOUNCE, partial=True,
         cancel_race=False, incomplete=False, first_buy_at_bid=False, partial_cover=False,
         fee=D(0)):
    args = COMMON + ["--winwin-phased", "2", "--two-sided-open", "--maker-only",
                     "--orders-per-window", "4", "--position-cycle"]
    # Omit only the harness defaults that are absent from this package.
    # Explicitly supplied lane variables survive lane_env unchanged.
    env = lane_env(_package(args)["arm_set"])
    assert env["L5_BTC5M_POSITION_CYCLE"] == "ON"
    light = DOWN if heavy == UP else UP
    path = points if callable(points) else plateau([
        (t, D(p) if heavy == UP else 1-D(p)) for t, p in points])
    evidence = {"subsets": []}

    def prepare(sim):
        v = sim.venue
        initial = {}
        submit, fill, read = v.submit, v.fill, v.order

        def record(intent):
            result = submit(intent)
            initial.setdefault(intent["side"], result["order_id"])
            return result

        def on_fill(oid, qty=None):
            if partial and oid == initial.get(heavy):
                # Only the first 0.20 executes. The remaining opening size
                # expires at the venue and must never appear in inventory.
                fill(oid, "0.20")
                v.retired.add(oid)
                evidence["partial"] = oid
                if cancel_race:
                    v.fill_on_cancel.add(initial[light])
            else:
                fill(oid, qty)

        def poll(oid):
            response = read(oid)
            if D(v.cum[oid]) > 0:
                response["commissionNotionalTotalCollected"] = {"value": str(fee)}
            if incomplete and v.by_oid[oid]["side"] == light and oid != initial[light]:
                if response["state"] == "ORDER_STATE_NEW":
                    evidence["incomplete"] = oid
                    response.pop("leavesQuantity", None)
            return response

        before = v.before_submit

        def check_live(intent):
            # At a speculative same-side add there must already be a
            # confirmed, live cover for the deficit, not just an intent.
            if intent["side"] == heavy and ("partial" in evidence or "cover" in evidence) and not cancel_race:
                live = [(oid, o) for oid, o in v.accepted_snapshot().items()
                        if oid not in v.full and oid not in v.retired and o["side"] == light]
                evidence.setdefault("backing", []).append([
                    (D(str(o["qty"])) - D(v.cum[oid]), v.reads[oid]) for oid, o in live])
            accepted = v.accepted_snapshot()
            # Verify every possible subset at the submission boundary.
            # Even a hedge being cancelled remains at risk until terminal.
            live = [(o["side"], D(str(o["qty"])) - D(v.cum[oid]), D(str(o["price"])))
                    for oid, o in accepted.items() if oid not in v.full and oid not in v.retired]
            live.append((intent["side"], D(str(intent["qty"])), D(str(intent["price"]))))
            held = {s: sum((D(v.cum[oid]) for oid, o in accepted.items() if o["side"] == s), D(0))
                    for s in (UP, DOWN)}
            cost = sum((D(v.cum[oid]) * D(str(o["price"])) for oid, o in accepted.items()), D(0))
            cost += sum(fee for oid in accepted if D(v.cum[oid]) > 0)
            if (intent["side"] == heavy and held[heavy] > held[light] and
                    any(s == light for s, _, _ in live)):
                # If the cover fills first, the add can still trade before
                # a cancellation. Include each partial cover at its limit.
                for s, size, px in live:
                    if s != light:
                        continue
                    for i in range(1, int(size * 100) + 1):
                        prefix = D(i)/100
                        locked = min(held[heavy], held[light]+prefix) - cost - prefix*px - fee
                        if locked > 0:
                            paid = D(str(intent["qty"])) * D(str(intent["price"])) + fee
                            assert locked - paid >= locked/2
            for mask in range(1 << len(live)):
                qty, paid = dict(held), cost
                for i, (s, size, px) in enumerate(live):
                    if mask & (1 << i):
                        qty[s] += size
                        paid += size * px + fee
                evidence["subsets"].append((qty, paid))
            before(intent)

        v.submit, v.fill, v.order, v.before_submit = record, on_fill, poll, check_live
        if first_buy_at_bid or partial_cover:
            original = sim.ex.step

            def step(**kwargs):
                if partial_cover and kwargs["t_in_window_s"] == 15:
                    # A seller takes part of our repriced hedge during an
                    # inter-snapshot move. The rest remains on the book.
                    [oid] = [key for key, order in v.by_oid.items()
                             if key not in v.retired and key not in v.full and order["side"] == light]
                    v.fill(oid, "0.20")
                    evidence["cover"] = oid
                if first_buy_at_bid and kwargs["t_in_window_s"] == 5 and heavy in initial:
                    oid = initial[heavy]
                    assert oid not in v.full and oid not in v.retired
                    v.fill(oid)
                    evidence["print"] = oid
                return original(**kwargs)
            sim.ex.step = step

    def inspect(sim, _):
        v = sim.venue
        evidence["open"] = set(v.by_oid) - v.retired - v.full
        evidence["raced"] = set(v.cancelled_ids()) & v.full
        evidence["venue_paid"] = sum(D(v.cum[k]) * D(str(o["price"])) for k, o in v.by_oid.items())
        evidence["venue_fees"] = sum(fee for k in v.by_oid if D(v.cum[k]) > 0)
        evidence["venue_paid"] += evidence["venue_fees"]
        evidence["venue_qty"] = {s: sum(D(v.cum[k]) for k, o in v.by_oid.items() if o["side"] == s)
                                 for s in (UP, DOWN)}

    run = A.run_scenario(env, "position_cycle", path, workdir=str(tmp_path),
                         conservative=D("1"), venue=D("1"), prepare=prepare, inspect=inspect)
    assert "error" not in run, run.get("error")
    assert run["transport_armed"] and not run["preflight_failed"], run["preflight_failed"]
    assert not run["blocked"] and run["first_reservation_refusal"] is None
    assert not evidence["open"] and run["reconcile"]["qty_match"]
    assert 0 < D(run["peak_reserved_gross_usd"]) <= 1
    assert D(run["peak_worst_case_loss_usd"]) <= D(".40")
    for qty, paid in evidence["subsets"]:
        assert paid <= 1
        assert min(qty.values()) - paid >= D("-.40")
        assert abs(qty[UP] - qty[DOWN]) <= D(".50")
    assert D(run["reconcile"]["fees_usd"]) == evidence["venue_fees"]
    for side, qty in evidence["venue_qty"].items():
        assert D(run["reconcile"]["rows_qty"][side]) == qty
        net = D(run["reconcile"]["payoff_if_" + side.lower() + "_usd"])
        assert qty - evidence["venue_paid"] == net
    orders = run["orders"]
    assert {o["side"] for o in orders[:2]} == {UP, DOWN}
    assert all(o["t"] == 0 and D(o["qty"]) == D(".50") for o in orders[:2])
    assert sum(D(o["price"]) for o in orders[:2]) <= D(".98")
    for n, o in enumerate(orders):
        assert o["post_only"] is True and o["reason"] == "WINWIN_SEED"
        q = D(o["qty"])
        assert 0 < q <= D(".50") and o["t"] < 270
        inv = o["inv_before"]
        other = DOWN if o["side"] == UP else UP
        gap = D(inv[other]) - D(inv[o["side"]])
        # REWRITTEN: the four-order limit counts orders that add new risk;
        # verified gap-reducing orders have their own finite budget.
        if o["t"] >= 210:
            assert q <= gap
        assert abs(gap-q) <= D(".50")
    new_risk = [o for o in orders if D(o["qty"]) > D(o["inv_before"][
        DOWN if o["side"] == UP else UP]) - D(o["inv_before"][o["side"]])]
    assert len(new_risk) <= 4
    assert len(orders) - len(new_risk) <= X.CYCLE_REDUCING_SEND_BUDGET
    if partial:
        assert "partial" in evidence
    return orders, run["reconcile"], evidence


@pytest.mark.parametrize("heavy,light", [(UP, DOWN), (DOWN, UP)])
def test_partial_then_covered_add_then_reversal(tmp_path, heavy, light):
    orders, rec, evidence = _run(tmp_path, heavy=heavy)
    opening = {o["side"]: D(o["price"]) for o in orders[:2]}
    cover, add = orders[2:4]
    assert cover["side"] == light and D(cover["qty"]) == D(".20")
    assert opening[light] < D(cover["price"]) <= D(".98") - opening[heavy]
    assert add["side"] == heavy and D(add["price"]) < opening[heavy]
    assert D(add["inv_before"][heavy]) == D(".20") and D(add["inv_before"][light]) == 0
    assert add["t"] > cover["t"]
    [(size, reads)] = evidence["backing"][0]
    assert size == D(".20") and reads > 0
    assert D(rec["rows_qty"][heavy]) > D(".20")
    assert D(rec["rows_qty"][light]) == D(rec["rows_qty"][heavy])
    assert min(D(rec[k]) for k in ("payoff_if_up_usd", "payoff_if_down_usd")) > 0


def test_missing_cover_confirmation_blocks_add(tmp_path):
    orders, _, evidence = _run(tmp_path, incomplete=True, points=DROP)
    assert evidence["incomplete"]
    assert len(orders) >= 3 and all(o["side"] == DOWN for o in orders[2:])


def test_cancel_race_changes_which_side_is_light(tmp_path):
    orders, rec, evidence = _run(tmp_path, cancel_race=True)
    assert evidence["raced"]
    assert orders[2]["side"] == UP
    assert D(orders[2]["inv_before"][DOWN]) == D(".50")
    assert D(orders[2]["inv_before"][UP]) == D(".20")
    assert D(orders[2]["qty"]) <= D(".30")
    assert D(rec["rows_qty"][DOWN]) >= D(".50")


def test_full_one_way_fill_cannot_grow_past_imbalance_limit(tmp_path):
    orders, rec, _ = _run(tmp_path, partial=False, points=DROP)
    assert all(o["side"] == DOWN for o in orders[2:])
    assert D(rec["rows_qty"][UP]) == D(".50")
    assert D(rec["rows_qty"][DOWN]) == 0
    opening = next(o for o in orders[:2] if o["side"] == UP)
    assert D(rec["payoff_if_down_usd"]) == -D(".50") * D(opening["price"])


@pytest.mark.parametrize("reversal", [False, True])
def test_0710_opening_shape_reprices_the_actual_resting_order(tmp_path, reversal):
    # Representative sequence, not a historical replay. A seller prints into
    # our resting UP order between snapshots. Only the last move differs.
    def book(t):
        bid = (".58" if t < 5 else ".57" if t < 15
               else ".59" if reversal else ".39")
        return {"bid": D(bid), "ask": D(bid)+D(".01"), "age_s": .1}

    orders, rec, evidence = _run(tmp_path, points=book, partial=False, first_buy_at_bid=True)
    assert evidence["print"]
    assert {o["side"]: D(o["price"]) for o in orders[:2]} == {UP: D(".57"), DOWN: D(".40")}
    cover = orders[2]
    assert cover["side"] == DOWN and D(cover["qty"]) == D(".50")
    assert cover["t"] in (5, 10) and D(cover["price"]) == D(".41")
    if reversal:
        assert D(rec["rows_qty"][DOWN]) >= D(".50")
        assert min(D(rec[k]) for k in ("payoff_if_up_usd", "payoff_if_down_usd")) > 0
    else:
        assert D(rec["rows_qty"][DOWN]) == 0
        assert D(rec["payoff_if_down_usd"]) == D("-.285")


@pytest.mark.parametrize("heavy,light", [(UP, DOWN), (DOWN, UP)])
@pytest.mark.parametrize("through", [False, True])
def test_full_open_then_partial_hedge_frees_only_filled_room(tmp_path, heavy, light, through):
    # A more expensive initial leg allows a small, cheap replenishment
    # without consuming the first positive partial-cover profit.
    path = [(0, ".70"), (5, ".38"), (10, ".20"), (35, ".10"), (40, ".04"), (45, ".80")]
    if through:
        path.append((55, ".91"))
    orders, rec, evidence = _run(tmp_path, heavy=heavy, partial=False, partial_cover=True,
                                 points=path)
    assert evidence["cover"]
    cover, add = orders[2:4]
    assert cover["side"] == light and D(cover["qty"]) == D(".50")
    assert add["side"] == heavy and add["t"] >= 15
    assert D(add["inv_before"][heavy]) == D(".50")
    assert D(add["inv_before"][light]) == D(".20")
    assert D(add["qty"]) <= D(".10")
    [(size, reads)] = evidence["backing"][0]
    assert size == D(".30") and reads > 0
    assert D(rec["rows_qty"][heavy]) > D(".50")
    if not through:
        # The repriced maker bid at .19 cannot fill at an ask of .21.
        assert D(rec["rows_qty"][light]) == D(".20")
        assert D(rec["payoff_if_" + light.lower() + "_usd"]) < 0
        return
    assert D(rec["rows_qty"][light]) == D(rec["rows_qty"][heavy])
    assert min(D(rec[k]) for k in ("payoff_if_up_usd", "payoff_if_down_usd")) > 0


@pytest.mark.parametrize("heavy", [UP, DOWN])
def test_partial_cover_race_blocks_spending_new_profit(tmp_path, heavy):
    # A 0.28 fill on the remaining 0.30 hedge at .53 would lock .0006.
    # No heavy add at these bids can both raise our next hedge bid and
    # preserve .0003 before we can cancel the add.
    # Wide opening book allows the original .45 entry competitively.
    # Retain the actual partial-profit race rather than weakening it
    # because selection now uses the real touch instead of deep shading.
    initial = plateau([(t,D(p) if heavy == UP else 1-D(p)) for t,p in DROP])
    def path(t):
        return {"bid": D(".45"), "ask": D(".55"), "age_s": .1} if t < 5 else initial(t)
    orders, rec, evidence = _run(tmp_path, heavy=heavy, partial=False, partial_cover=True,
                                 points=path)
    assert {D(o["price"]) for o in orders[:2]} == {D(".45")}
    assert evidence["cover"] and all(o["side"] != heavy for o in orders[2:])
    assert D(rec["rows_qty"][heavy]) == D(".50")


@pytest.mark.parametrize("bid,ask", [(".353", ".36"), (".35", ".364")])
def test_cycle_refuses_fractional_tick(bid, ask):
    from src import l5_btc5m_winwin_seed as W
    orders, trace = W.position_cycle(
        qty={UP: D(".20"), DOWN: D(0)}, cost={UP: D(".09"), DOWN: D(0)},
        fills=[(UP, D(".20"), D(".09"))], book={"bid": D(bid), "ask": D(ask)},
        own=[(DOWN, D(".20"), D(".53"))], confirmed={(DOWN, D(".20"), D(".53"))},
        pending=[], stable=True, t=15, cfg=W.DEFAULTS, limits={}, cap=D(1),
        peak=D(0), fees=(D(0),)*3, slots=1, unsettled=False)
    assert not orders and trace["why"] == "OFF_TICK_BOOK"


def test_dust_fee_can_block_even_an_apparent_reduction(tmp_path):
    orders, rec, _ = _run(tmp_path, fee=D(".01"))
    assert len(orders) == 2
    assert D(rec["fees_usd"]) == D(".01")
    assert D(rec["payoff_if_down_usd"]) == -D(".20") * D(orders[0]["price"]) - D(".01")


def test_smaller_fee_reduces_replacement_ceiling(tmp_path):
    orders, rec, _ = _run(tmp_path, fee=D(".003"), points=[(0, ".50"), (5, ".38"), (20, ".68")])
    cover = orders[2]
    assert cover["side"] == DOWN and D(cover["qty"]) == D(".20")
    # .98 minus .48 paid and two .003 commissions on the .20 shares.
    opening = next(o for o in orders[:2] if o["side"] == UP)
    assert D(cover["price"]) == D(".98") - D(opening["price"]) - 2 * D(".003") / D(".20")
    assert D(rec["fees_usd"]) == D(".006")
    assert min(D(rec[k]) for k in ("payoff_if_up_usd", "payoff_if_down_usd")) == D(".004")
