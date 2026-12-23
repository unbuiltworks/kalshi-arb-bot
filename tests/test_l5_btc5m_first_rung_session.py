"""Offline first-rung sessions. Only scripted quotes move the simulated venue.
The observation hooks record fills and open orders without forcing any fill.
These paths test execution and accounting, not empirical fill probabilities.
"""
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_venue_constraints as VC
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_retention_controls import lane, maker, settings  # noqa: F401
from tests.test_l5_btc5m_winwin_live_fix2 import T0

# Seconds, UP bid in cents. The spread stays one cent.
STATIC = [(0, 65), (3, 66), (7, 63), (15, 35)]
FALLING = STATIC + [(23, 34), (45, 28), (75, 21), (110, 20), (130, 12)]
REVERSALS = STATIC + [(23, 34), (45, 40), (75, 26), (88, 18), (108, 42),
                      (138, 68), (165, 89), (195, 70), (219, 61)]
MIRROR = [(0, 38), (3, 39), (7, 36), (15, 32), (23, 21), (45, 14), (75, 28),
          (88, 33), (108, 45), (138, 71), (165, 88), (195, 62), (219, 29)]


def session(tmp_path, settings, path, *, enabled=True, venue_change=None):
    env = dict(settings, L5_BTC5M_WW_PROFIT_KEEP='{"retain":"0.60"}',
               L5_BTC5M_WW_FINISH_GAP="REPAIR", L5_BTC5M_VENUE_CONSTRAINTS="REQUIRE")
    for key in ("OPEN_FAST_PAIR", "OPEN_REJECT_RETRY", "OPEN_PAIR_LINK_ON_SECOND",
                "OPEN_PAIR_ABORT_ONCE", "OPEN_REDECIDE_STABLE", "OPEN_PRECLAIM_RECHECK",
                "WHOLE_POSITION_REBALANCE"):
        env["L5_BTC5M_" + key] = "ON"
    if enabled:
        env[X.FIRST_RUNG_ENV] = "ON"
    else:
        env.pop(X.FIRST_RUNG_ENV, None)
    assert not A.limits_not_raised(settings, env)
    assert D(env["L5_BTC5M_OPEN_QTY"]) == D(".50")

    def book(t):
        bid = D(next((p for when, p in reversed(path) if when <= t), path[0][1])) / 100
        row = dict(bid=bid, ask=bid + D(".01"), age_s=D(".1"),
                   venue_tick=D(".01"), min_trade_qty=D(".01"), fee_coefficient=D(".11"))
        if venue_change == "missing" and t >= 7:
            row.pop("min_trade_qty")
        if (venue_change == "large" and t >= 7) or (venue_change == "after_add" and t >= 23):
            row["min_trade_qty"] = D(".05")
        return row

    fills, faults, resting = [], [], []

    def observe(sim):
        v = sim.venue
        original, submit, step = v.fill, v.before_submit, sim.ex.step

        read = v.order

        def order(oid):
            row = read(oid)
            if (venue_change == "slow" and 25 <= sim.clock() - T0.timestamp() <= 50
                    and row["state"] == "ORDER_STATE_NEW" and D(v.by_oid[oid]["qty"]) == D(".01")):
                sim.clock.sleep(3)
            return row

        v.order = order

        def fill(oid, qty=None):
            if venue_change == "crossed" and D(v.by_oid[oid]["qty"]) == D(".01"):
                return None  # exact ID is still NEW despite the crossing quote
            before = D(v.cum[oid])
            result = original(oid, qty)
            delta = D(v.cum[oid]) - before
            if delta > 0:
                order = v.by_oid[oid]
                fills.append((order["side"], delta, D(order["price"])))
            return result

        def before_submit(o):
            fault = VC.check_order(o["price"], o["qty"], VC.from_book(sim.ex._step_book))
            if fault:
                faults.append(fault)
            return submit(o)

        def after_step(**kwargs):
            result = step(**kwargs)
            for oid, o in v.by_oid.items():
                if (oid not in v.retired and oid not in v.full and o["side"] == "UP"
                        and D(o["price"]) == D(".35") and D(o["qty"]) == D(".01")):
                    resting.append((oid, sim.clock() - T0.timestamp()))
            return result

        v.fill, v.before_submit, sim.ex.step = fill, before_submit, after_step

    def inspect(sim, report):
        assert not sim.venue.open_orders()

    result = A.run_scenario(env, "first_rung", book, conservative=D(".7604"), venue=D("20.7"),
                            workdir=str(tmp_path), settle_px="0", prepare=observe, inspect=inspect)
    assert not result.get("error") and result["preflight"] == "PASSED"
    assert not faults
    assert all(o["post_only"] and D(o["qty"]) == (D(".50") if i < 2 else D(".01"))
               for i, o in enumerate(result["orders"]))
    assert D(result["peak_reserved_gross_usd"]) <= D("1")
    assert D(result["peak_worst_case_loss_usd"]) <= D(".50")
    assert result["first_reservation_refusal"] is None
    if venue_change != "after_add":
        assert result["refusals"] == {}

    # Independent payoff floor after each fill, including an unmatched add.
    held = {"UP": D(0), "DOWN": D(0)}
    paid = high = D(0)
    floors = []
    for side, quantity, price in fills:
        held[side] += quantity
        paid += quantity * price
        if min(held.values()) >= D(".50"):
            floor = min(held.values()) - paid
            high = max(high, floor)
            floors.append(floor)
            assert floor >= D(".60") * high
    r = result["reconcile"]
    assert r["qty_match"] and D(r["fees_usd"]) == 0
    assert all(D(r["ledger_qty"][s]) == held[s] for s in held)
    assert all(D(r["rows_cost_incl_fees"][s]) == D(r["ledger_cost"][s]) for s in held)
    assert sum(D(c) for c in r["ledger_cost"].values()) == paid
    assert floors[0] == D(".0100")
    return result, [(s, p) for s, q, p in fills[2:]], floors, resting


def test_unchanged_default_holds_after_opening(tmp_path, settings):
    r, fills, _, _ = session(tmp_path, settings, REVERSALS, enabled=False)
    assert r["sent"] == 2 and not fills


@pytest.mark.parametrize("path,prices,low,final", [
    (REVERSALS, [("UP", ".35"), ("DOWN", ".63"), ("UP", ".40"), ("DOWN", ".58"),
                 ("DOWN", ".20"), ("UP", ".78")], ".0062", ".0106"),
    (MIRROR, [("UP", ".22"), ("DOWN", ".76"), ("DOWN", ".28"), ("UP", ".70")],
     ".0074", ".0104"),
])
def test_filled_maker_reversals(tmp_path, settings, path, prices, low, final):
    r, fills, floors, _ = session(tmp_path, settings, path)
    assert fills == [(s, D(p)) for s, p in prices]
    assert min(floors) == D(low)
    assert all(D(r["reconcile"][k]) == D(final) for k in ("payoff_if_up_usd", "payoff_if_down_usd"))


def test_no_reversal_does_not_assume_completion(tmp_path, settings):
    r, fills, floors, _ = session(tmp_path, settings, FALLING)
    assert fills == [("UP", D(".35"))]
    assert r["orders"][-1]["side"] == "DOWN" and D(r["orders"][-1]["price"]) == D(".63")
    assert floors[-1] == D(".0065")
    assert D(r["reconcile"]["payoff_if_up_usd"]) == D(".0165")
    assert D(r["reconcile"]["payoff_if_down_usd"]) == D(".0065")


def test_static_book_keeps_one_order_without_churn(tmp_path, settings):
    r, fills, _, resting = session(tmp_path, settings, STATIC)
    assert not fills
    assert len([o for o in r["orders"] if o["side"] == "UP" and D(o["price"]) == D(".35")]) == 1
    assert len({oid for oid, _ in resting}) == 1
    assert resting[-1][1] - resting[0][1] >= 90


@pytest.mark.parametrize("change", ["large", "missing"])
def test_unverified_or_larger_lot_blocks_add(tmp_path, settings, change):
    r, fills, _, _ = session(tmp_path, settings, REVERSALS, venue_change=change)
    assert r["sent"] == 2 and not fills


def test_lot_changed_before_complement_refuses_without_rounding_up(tmp_path, settings):
    r, fills, floors, _ = session(tmp_path, settings, REVERSALS, venue_change="after_add")
    assert fills == [("UP", D(".35"))] and floors[-1] == D(".0065")
    assert set(r["refusals"]) == {"QTY_BELOW_VENUE_MINIMUM:0.01<0.05"}
    assert all(o["t"] < 23 for o in r["orders"])

@pytest.mark.parametrize("case", ["slow", "crossed"])
def test_stop_retaining_stale_or_crossed_rung(tmp_path, settings, case):
    path = STATIC if case == "slow" else STATIC + [(23, 33)]
    r, fills, _, resting = session(tmp_path, settings, path, venue_change=case)
    assert not fills and resting
    first = resting[0][0]
    assert all(t < (25 if case == "slow" else 23) for oid, t in resting if oid == first)


@pytest.mark.parametrize("case", [
    "valid", "missing_bid", "missing_ask", "wrong_source", "stale", "mismatch",
    "no_depth", "low_retention", "unbalanced", "foreign_order", "tight_cap",
    "quote_above_budget", "clock_reversed", "unexpected_tick", "huge_min",
])
def test_single_protected_order(tmp_path, settings, monkeypatch, case):
    from datetime import timedelta
    from src import l5_btc5m_winwin_seed as W
    from src import l5_btc5m_dynamic_inventory as I
    from src import l5_btc5m_profit_keep as P
    for k in list(os.environ):
        if k.startswith(("PMUS_", "L5_")):
            monkeypatch.delenv(k)
    for k, v in settings.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(P.ENV, '{"retain":0.59}' if case == "low_retention" else '{"retain":0.60}')
    monkeypatch.setenv(X.FIRST_RUNG_ENV, "ON")
    ex = X.Btc5mExecutor(None, tmp_path / "test.json")
    q, c = dict(UP=D(".50"), DOWN=D(".50")), dict(UP=D(".32"), DOWN=D(".17"))
    if case == "unbalanced":
        q["DOWN"] += D(".01")
    st = dict(ok=True, qty=q, cost=c, ww_observed_peak=D(".010"), pending=[],
              fills=[(s, q[s], c[s]) for s in q])
    ex._mh_lots = lambda m: [dict(id=s, side=s, qty=q[s], cost=c[s]) for s in q]
    bid = D(".41") if case == "quote_above_budget" else D(".40")
    ask = bid + D(".01")
    book = dict(bid=bid, ask=ask, auth_bid=bid, auth_ask=ask, bid_shares=2, ask_shares=2,
                age_s=".1", price_source="AUTH_WS", min_trade_qty=".01", venue_tick=".01")
    book.update({"missing_bid": dict(auth_bid=None), "missing_ask": dict(auth_ask=None),
                 "wrong_source": dict(price_source="HTTP"), "stale": dict(age_s="3"),
                 "mismatch": dict(auth_ask=".58"), "no_depth": dict(bid_shares="0"),
                 "unexpected_tick": dict(venue_tick=".005"), "huge_min": dict(min_trade_qty=".50")
                 }.get(case, {}))
    ex._step_book = book
    cap = D(".493") if case == "tight_cap" else D("1")
    limits = dict(exposure_usd=D(1), side_usd=D(1), window_loss_usd=D(".50"), unmatched_usd=D(".40"))
    pending = [("UP", D(".01"), D(".2"), D(0))] if case == "foreign_order" else []
    st["pending"] = pending
    at = ex._now() + timedelta(seconds=5 if case == "clock_reversed" else 0)
    out, tr = ex._winwin_cheap_ladder(
        "fixture", [], st, pending, [], [], D(70), W.config(), I.engine_config(),
        limits, D(0), cap, W.cheap_ladder_config(), W.lot_complement_ceiling(), book_at=at)
    if case == "valid":
        assert tr.get("first_rung") == "NO_RUNG_FITS_RETRY"
        assert [(r["side"], r["qty"], r["price"], r["post_only"]) for r in out] == [
            ("UP", D(".01"), bid, True)]
    else:
        assert not out
