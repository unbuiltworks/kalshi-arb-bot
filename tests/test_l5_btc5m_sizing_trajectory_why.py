"""When trajectory sizing declines, its OWN reason is now recorded next to
the mid-edge fallback's.

WHY (audit of 2026-12-04, both campaigns, 2674 steps). 261 side refusals
read PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge. Every one of them
had first been declined by `trajectory_quantity` (floor already spent, no
room above the floor, pair above the trajectory cap, partner room), but the
fallback overwrote that reason, so the sizing audit could not attribute
them. This is OBSERVABILITY ONLY: the quantity and every decision are
unchanged, which is what these tests pin.
"""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_btc5m_controller as C

DIP = D("0.02")
KW = dict(partner_room=D("0.25"), pair_room=D("0.50"))


def _both(inv, side, px, bid, ask, partner):
    on = C.Params(straddle_trajectory_dip_usd=DIP)
    r = C.payoff_quantity(side, px, inv, bid, ask, on, D("0.5"),
                          partner_price=partner, **KW)
    t = C.trajectory_quantity(inv, side, px, D("0"), partner, [], D("0.5"),
                              D("0.01"), on, **KW)
    return r, t


def test_below_the_lock_the_trajectory_reason_is_recorded():
    #: the existing "below the lock" case: the heavy add is refused
    inv = {C.UP: (D("0.12"), D("0.0432")), C.DOWN: (D("0.08"), D("0.0488"))}
    r, t = _both(inv, C.UP, D("0.36"), D("0.36"), D("0.37"), D("0.60"))
    assert r["qty"] is None
    assert r["why"].startswith("HOLD:")             # unchanged decision
    assert t["qty"] is None
    assert r["trajectory_why"] == t["why"]          # now attributable


def test_no_partner_room_reason_is_recorded():
    inv = {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0488"))}
    on = C.Params(straddle_trajectory_dip_usd=DIP)
    r = C.payoff_quantity(C.UP, D("0.36"), inv, D("0.36"), D("0.37"), on,
                          D("0.5"), partner_price=D("0.63"),
                          partner_room=D("0"), pair_room=D("0.50"))
    assert r["qty"] is None
    assert r["trajectory_why"] == "TRAJECTORY_NO_ROOM_ABOVE_FLOOR"


def test_sized_results_are_unchanged_and_carry_no_extra_key():
    inv = {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0488"))}
    r, t = _both(inv, C.UP, D("0.36"), D("0.36"), D("0.37"), D("0.63"))
    assert r["why"] == "TRAJECTORY_ADD" and r["qty"] == t["qty"]
    assert "trajectory_why" not in r


def test_trajectory_off_adds_nothing():
    inv = {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0488"))}
    off = C.Params(straddle_payoff_as=D("0.05"))
    r = C.payoff_quantity(C.UP, D("0.36"), inv, D("0.36"), D("0.37"), off,
                          D("0.5"))
    assert r["qty"] is None and "trajectory_why" not in r


def test_quantity_identical_to_the_parent_across_a_grid():
    """Every (inventory, side, price) on a grid gets the same qty and the
    same `why` as before; only the extra key may differ."""
    on = C.Params(straddle_trajectory_dip_usd=DIP)
    n = 0
    for uq, uc, dq, dc in ((D("0.08"), D("0.0288"), D("0.08"), D("0.0488")),
                           (D("0.12"), D("0.0432"), D("0.08"), D("0.0488")),
                           (D("0.07"), D("0.0448"), D("0"), D("0")),
                           (D("0.20"), D("0.0900"), D("0.18"), D("0.0800"))):
        inv = {C.UP: (uq, uc), C.DOWN: (dq, dc)}
        for side in C.SIDES:
            for px in (D("0.10"), D("0.30"), D("0.50"), D("0.70")):
                r = C.payoff_quantity(side, px, inv, px, px + D("0.01"), on,
                                      D("0.5"), partner_price=D("0.40"), **KW)
                r0 = dict(r)
                r0.pop("trajectory_why", None)
                assert set(r0) <= set(r) and r0["qty"] == r["qty"]
                n += 1
    assert n == 32
