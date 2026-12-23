"""Offline fee-inclusive opening recovery, including quantities and arrival risk."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_taker_open as TO
from tests.test_l5_btc5m_r10_admission import A, LANE
from tests.test_l5_btc5m_partial_recovery import _Ex, up_book


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("arrival", [".59", ".60"])
def test_recovery_limit_includes_booked_fee(tmp_path, reverse, arrival):
    lane = A.proposed(LANE, ".50", scaled=True)
    lane[X.TAKER_FEE_BOOKING_FLOOR_ENV] = "ON"
    lane[X.TAKER_SLIPPAGE_TICKS_ENV] = "1"
    assert not X.blocked_open_experiments(lane)
    assert lane[X.WW_OPEN_TAKER_FEE_ROUNDING_ENV] == "VENUE"
    assert D(lane[X.WW_OPEN_TAKER_LOSS_ENV]) == D(".04")
    side, mid, end = ("UP", .55, .58) if reverse else ("DOWN", .45, .42)
    points = [(0, .50), (8, .50), (14, mid), (23, end), (300, end)]
    events = []

    def cross(sim, oid, intent):
        if intent["post_only"]:
            return
        limit, qty = D(str(intent["price"])), D(str(intent["qty"]))
        events.append((intent["reason"], intent["side"], limit, qty))
        if D(arrival) <= limit:
            sim.venue.fill(oid, qty)

    def inspect(sim, out):
        out["working"] = list(sim.ex.live_orders())
        out["plans"] = [f["plan"] for s in sim.steps()
                        if (f := (s.get("maker_hybrid") or {}).get("fallback") or {}).get("attempt")]

    r = A.run_scenario(lane, "stranded_mild", points, conservative=D(".7604"), venue=D("20"),
                       workdir=str(tmp_path), post_submit=cross, inspect=inspect)
    assert not r.get("error") and r["preflight"] == "PASSED"
    assert events == [(X.TAKER_OPEN_COMPLETE_REASON, side, D(".59"), D(".50"))]
    plan, = r["plans"]
    assert D(plan["booking_floor_clipped_from"]) == D(".60")
    assert D(plan["charge_usd"]) == D(".04") and D(plan["loss_per_contract"]) == D(".08")
    rec = r["reconcile"]
    assert rec["qty_match"] and not r["working"]
    if arrival == ".59":
        assert r["recovery_check"]["ok"] and D(rec["fees_usd"]) == D(".02")
        assert D(rec["payoff_if_up_usd"]) == D(rec["payoff_if_down_usd"]) == D("-.04")
    else:
        assert not r["recovery_check"]["ok"] and D(rec["fees_usd"]) == 0
        assert D(rec["payoff_if_" + side.lower() + "_usd"]) == D("-.225")


def quote(*, ask=".59", spent="0", risk=lambda legs: (True, None), **kw):
    args = dict(book=up_book(ask, "50"), cfg=dict(pair_cap=D("1.15"), max_open_loss_usd=D(".04"),
                pair_ceiling_all_in=D("1.15")), light="UP", gap=D(".50"), heavy_avg=D(".45"),
                room_usd=D(".40"), coef=D(".11"), slip_ticks=1, haircut=D(".25"), min_qty=D(".01"),
                risk_ok=risk, spent_usd=D(spent), per_contract=D(".08"), clip_booking_slip=True)
    return TO.plan_light_partial(**dict(args, **kw))


def test_clipping_is_not_new_eligibility():
    assert quote(venue_rounding=True)["legs"] == [("UP", D(".50"), D(".60"), D(".01"))]
    assert quote(clip_booking_slip=False)["legs"] == [("UP", D(".37"), D(".60"), D(".01"))]
    assert quote(ask=".56")["legs"] == [("UP", D(".50"), D(".57"), D(".02"))]
    assert not quote(ask=".60")["ok"]
    assert not quote(book=up_book(".59", ".01"))["ok"]
    for reject in (D(".59"), D(".60")):
        r = quote(risk=lambda legs: (legs[0][2] != reject, "RISK"))
        assert not r["ok"] or D(r["qty"]) < D(".50")


def test_cumulative_booking_floor_survives_partial_and_uncertain_attempts():
    def row(state):
        return dict(market="M", reason=X.TAKER_OPEN_COMPLETE_REASON, side="UP",
                    price=".60", qty=".20", filled_qty=".10", state=state)
    ex = _Ex(True, {"partial": row(X.CANCELLED), "pending": row(X.UNCERTAIN)})
    prev = ex._recovery_spent("M", "UP", D(".45"), D(".11"), False, (X.TAKER_OPEN_COMPLETE_REASON,))
    # .10 * .05 + .01 and .20 * .05 + .01. No credit for a working remainder.
    assert prev == dict(spent_usd=D(".035"), working_light_qty=D(".10"))
    assert not quote(spent=prev["spent_usd"], working_light_qty=prev["working_light_qty"])["ok"]


@pytest.mark.parametrize("floor,venue", [("ON", False), ("OFF", True)])
def test_ledger_charge_uses_same_rounding_as_new_plan(floor, venue):
    from tests.test_l5_btc5m_lockin_recheck import exercise

    def setup(ex, env):
        env[X.TAKER_FEE_BOOKING_FLOOR_ENV] = floor

    trace, ex = exercise(first=".57", fresh=".57", heavy=".45", wait=0, setup=setup)
    assert ex._place.called, trace
    assert len(ex._recovery_spent.call_args_list) >= 2
    assert all(call.args[4] is venue for call in ex._recovery_spent.call_args_list)
    assert D(trace["plan"]["fee"]) == (D(".01") if venue else D(".02"))
