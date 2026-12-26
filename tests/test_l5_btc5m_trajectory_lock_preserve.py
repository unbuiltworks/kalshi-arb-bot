"""LOCK PRESERVE: once held inventory is a win-win lock, the trajectory
floor is the lock itself (DEFAULT OFF).

WHY (offline audit of 93 live BTC5m windows, 2026-11-21 .. 2026-12-05 R1).
74 windows reached a lock with positive worst outcome; in 65 a later fill
took it below zero and only 32 ended locked. Of 245 fills that reduced an
existing lock, 204 were sized by TRAJECTORY_ADD (the 0.02 dip allowance).
A subset replay that drops/truncates only those fills (never adds one)
cut losing windows 52 -> 15 and summed losses -0.98 -> -0.52; the net
P&L change was not statistically distinguishable from zero. So this is an
opt-in experiment switch, not a default.

These tests pin: OFF is byte-identical; ON never sizes a trajectory leg
that lowers a held lock; FLAT and below-zero states keep their existing
floors; WIN_WIN completion sizing is unaffected; env parsing is exact.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X

DIP = D("0.02")
KW = dict(partner_room=D("0.25"), pair_room=D("0.50"))
#: locked: UP 0.08 @0.36 + DOWN 0.08 @0.60 -> both outcomes +0.0032
LOCKED = {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0480"))}
FLAT = {C.UP: (D("0"), D("0")), C.DOWN: (D("0"), D("0"))}
#: below zero: UP heavy, DOWN light -> worst outcome < 0
UNDER = {C.UP: (D("0.10"), D("0.0600")), C.DOWN: (D("0.02"), D("0.0080"))}


def P(on):
    return C.Params(straddle_trajectory_dip_usd=DIP,
                    straddle_trajectory_lock_preserve=on)


def _w(inv):
    return min(C._ww_outcomes(inv, []))


def test_default_is_off():
    assert C.Params().straddle_trajectory_lock_preserve is False
    assert C.Params(straddle_trajectory_dip_usd=DIP
                    ).straddle_trajectory_lock_preserve is False


def test_locked_floor_is_the_lock_when_on_and_lock_minus_dip_when_off():
    assert _w(LOCKED) > 0
    assert C.trajectory_floor(LOCKED, [], P(False)) == _w(LOCKED) - DIP
    assert C.trajectory_floor(LOCKED, [], P(True)) == _w(LOCKED)


@pytest.mark.parametrize("inv", [FLAT, UNDER])
def test_flat_and_below_zero_floors_are_unchanged(inv):
    assert (C.trajectory_floor(inv, [], P(True))
            == C.trajectory_floor(inv, [], P(False)))


def test_dip_off_still_means_trajectory_off():
    p = C.Params(straddle_trajectory_lock_preserve=True)
    assert C.trajectory_floor(LOCKED, [], p) is None


@pytest.mark.parametrize("side,px,partner", [
    (C.UP, D("0.36"), D("0.60")), (C.DOWN, D("0.60"), D("0.36")),
    (C.UP, D("0.30"), D("0.66")), (C.DOWN, D("0.50"), D("0.46")),
])
def test_on_never_sizes_a_trajectory_leg_below_a_held_lock(side, px, partner):
    off = C.trajectory_quantity(LOCKED, side, px, D("0"), partner, [],
                                D("0.5"), D("0.01"), P(False), **KW)
    on = C.trajectory_quantity(LOCKED, side, px, D("0"), partner, [],
                               D("0.5"), D("0.01"), P(True), **KW)
    assert off["qty"] is not None and off["why"] == "TRAJECTORY_ADD"
    assert on["qty"] is None
    assert on["why"] in ("TRAJECTORY_NO_ROOM_ABOVE_FLOOR",
                         "TRAJECTORY_FLOOR_ALREADY_SPENT")


def test_flat_opening_trajectory_is_identical():
    for side, px, partner in ((C.UP, D("0.50"), D("0.46")),
                              (C.DOWN, D("0.45"), D("0.51"))):
        a = C.trajectory_quantity(FLAT, side, px, D("0"), partner, [],
                                  D("0.5"), D("0.01"), P(False), **KW)
        b = C.trajectory_quantity(FLAT, side, px, D("0"), partner, [],
                                  D("0.5"), D("0.01"), P(True), **KW)
        assert a == b


def test_payoff_quantity_off_is_identical_to_parent_grid():
    """OFF: every payoff_quantity result equals the result with the field
    absent (the parent's Params)."""
    base = C.Params(straddle_trajectory_dip_usd=DIP)
    for inv in (LOCKED, FLAT, UNDER):
        for side in (C.UP, C.DOWN):
            for c in range(5, 95, 7):
                px = D(c) / 100
                partner = D("0.96") - px
                a = C.payoff_quantity(side, px, inv, px, px + D("0.01"),
                                      base, D("0.5"), partner_price=partner,
                                      **KW)
                b = C.payoff_quantity(side, px, inv, px, px + D("0.01"),
                                      P(False), D("0.5"),
                                      partner_price=partner, **KW)
                assert a == b


def test_on_payoff_quantity_never_lowers_a_held_lock():
    for side in (C.UP, C.DOWN):
        for c in range(5, 95, 3):
            px = D(c) / 100
            r = C.payoff_quantity(side, px, LOCKED, px, px + D("0.01"),
                                  P(True), D("0.5"),
                                  partner_price=D("0.96") - px, **KW)
            if r["qty"] is not None:
                after = min(C._ww_outcomes(LOCKED, [(side, px, r["qty"])]))
                assert after >= _w(LOCKED), (side, px, r)


def test_env_parsing_is_exact(monkeypatch):
    e = X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV
    monkeypatch.delenv(e, raising=False)
    assert X.straddle_trajectory_lock_preserve() is False
    for v in ("", "yes", "1", "ON", "TRUE", "YES please"):
        monkeypatch.setenv(e, v)
        assert X.straddle_trajectory_lock_preserve() is False
    monkeypatch.setenv(e, "YES")
    assert X.straddle_trajectory_lock_preserve() is True
    monkeypatch.setenv(e, " YES ")
    assert X.straddle_trajectory_lock_preserve() is True
