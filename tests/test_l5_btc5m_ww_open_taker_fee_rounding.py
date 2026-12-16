"""OPENING RECOVERY FEE ROUNDING (L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING, exact
"VENUE"; default unset = the formula fee rounded UP, unchanged).

The venue documents nearest-cent, half-to-even rounding with the order's
total commission never above the banker's rounding of its cumulative exact
fee (docs.polymarket.us/fees). Every crossing fill of this lane on record
(2026-12-15/16, coefficient 0.11) is listed below with the fee the venue
charged. Offline arithmetic only; nothing here is evidence of profit.
"""
from __future__ import annotations

import inspect
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_taker_open as TO

COEF = D("0.11")
#: (qty, venue average fill price, venue-charged fee) -- no order ids
FILLS = [("0.06", "0.73", "0.00"), ("0.5", "0.61", "0.01"),
         ("0.5", "0.81", "0.01"), ("0.5", "0.65", "0.01"),
         ("0.5", "0.72", "0.00"), ("0.5", "0.33", "0.01"),
         ("0.5", "0.34", "0.01")]


@pytest.mark.parametrize("q,p,charged", FILLS)
def test_venue_rule_bounds_every_recorded_fill(q, p, charged):
    venue = TO.leg_fee(D(p), D(q), COEF, venue_rounding=True)
    assert D(charged) <= venue <= TO.leg_fee(D(p), D(q), COEF)


def test_recorded_fills_match_venue_rule_except_one_charged_zero():
    eq = [D(c) == TO.leg_fee(D(p), D(q), COEF, venue_rounding=True)
          for q, p, c in FILLS]
    up = [D(c) == TO.leg_fee(D(p), D(q), COEF) for q, p, c in FILLS]
    assert eq.count(True) == 6 and up.count(True) == 1


def test_default_rounding_is_unchanged_round_up():
    assert TO.leg_fee(D("0.65"), D("0.5"), COEF) == D("0.02")
    assert TO.worst_fee(D("0.65"), D("0.65"), D("0.5"), COEF) == D("0.02")
    assert TO.leg_fee(D("0.65"), D("0.5"), COEF, True) == D("0.01")
    #: half to even: 0.0125 -> 0.01, 0.0150 -> 0.02
    assert TO.leg_fee(D("0.5"), D("0.6"), D("0.1"), True) == D("0.02")


def _plan(ask, venue, heavy="0.48"):
    cfg = {"pair_cap": D("1.15"), "max_open_loss_usd": D("0.08"),
           "pair_ceiling_all_in": D("1.15")}
    book = {"bid": str(D(ask) - D("0.01")), "ask": ask,
            "ask_shares": "100", "bid_shares": "100"}
    return TO.plan_light(
        book=book, cfg=cfg, light="UP", gap=D("0.5"), heavy_avg=D(heavy),
        held_cost_usd=D(heavy) * D("0.5"), matched_after=D("0.5"),
        room_usd=D("0.40"), coef=COEF, slip_ticks=0, haircut=D("1"),
        risk_ok=lambda legs: (True, None),
        **({"venue_rounding": True} if venue else {}))


def test_0520z_refusal_reproduced_and_admitted_under_venue_rule():
    """05:20Z, 54.8 s: DOWN 0.5 @ 0.48 held, UP offered at 0.65."""
    old = _plan("0.65", False)
    assert old["ok"] is False and old["why"] == "PAIR_ABOVE_CEILING_ALL_IN"
    assert old["fee"] == "0.02" and D(old["pair_all_in"]) == D("1.17")
    new = _plan("0.65", True)
    assert new["ok"] is True and new["fee"] == "0.01"
    assert D(new["pair_all_in"]) == D("1.15")
    assert D(new["projected_loss_usd"]) == D("0.075")
    assert new["fee_rounding"] == "VENUE" and "fee_rounding" not in old


def test_cap_and_allowance_still_bind_under_venue_rule():
    r = _plan("0.66", True)                     # 0.48 + 0.66 + 0.02 = 1.16
    assert r["ok"] is False and r["why"] == "PAIR_ABOVE_CEILING_ALL_IN"
    r = _plan("0.68", True)                     # above 1.15 - 0.48
    assert r["ok"] is False and r["why"] == "LIGHT_ABOVE_CAP"


def test_switch_is_exact_and_scoped_to_seed_opening_recovery():
    assert X.WW_OPEN_TAKER_FEE_ROUNDING_ENV == \
        "L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING"
    src = inspect.getsource(X)
    assert src.count("venue_rounding") == 1
    i = src.index("venue_rounding")
    near = src[i - 80:i + 220]
    assert 'mcfg.get("seed_open_recovery")' in near
    assert 'WW_OPEN_TAKER_FEE_ROUNDING_ENV) == "VENUE"' in near
    #: booking and the fee-above-formula stop keep the round-up formula
    assert 'rounding="ROUND_CEILING"' in inspect.getsource(X.booked_order_fee)
