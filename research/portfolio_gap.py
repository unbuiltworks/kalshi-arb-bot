"""Offline, research only. Whole-position admission of ONE gap-reducing maker bid when the selector holds.

  A  the bid, if filled, strictly raises the fee-inclusive worst settlement payoff
  B  as A, and both settlement payoffs are strictly positive after the fill

Benefit is measured on the post-fill position (portfolio_accum.assess is a reserve check that includes
no fill, so it cannot show a benefit). The existing risk check still applies with the bid reserved, and
protected profit (peak / 2) is still held in reserve. Quantity is capped at the gap net of buys already
outstanding on the light side, so a fill can never flip the heavy side. No transport or live hook.
"""
from decimal import Decimal as D

from research import portfolio_accum as PA
from src import l5_btc5m_winwin_seed as ww

ZERO = D(0)
UP, DOWN = "UP", "DOWN"


def payoffs(qty, cost):
    c = cost[UP] + cost[DOWN]
    return {s: qty[s] - c for s in (UP, DOWN)}


def after_fill(qty, cost, b, filled=None):
    """settlement payoffs with `filled` (default all) of the bid filled; the whole fee is charged."""
    q = b.qty if filled is None else filled
    p = payoffs(qty, cost)
    return {s: p[s] + (q if s == b.side else ZERO) - q * b.price - (b.fee if q > 0 else ZERO) for s in p}


def pick(qty, cost, peak, resting, candidates, limits, *, ready, mode, pending_light=ZERO):
    """the one bid to admit, or None. `pending_light` = buy quantity already outstanding on the light side
    (resting, unacknowledged or cancel-pending)."""
    if ready is not True or mode not in ("A", "B") or qty[UP] == qty[DOWN]:
        return None
    if min(qty.values()) <= 0 or min(cost.values()) <= 0:
        return None
    resting = tuple(resting)
    if len(resting) > 1 or not all(PA.valid(b) for b in resting):
        return None
    light = UP if qty[UP] < qty[DOWN] else DOWN
    if any(r.side == light for r in resting):
        return None
    cap = abs(qty[UP] - qty[DOWN]) - pending_light
    cap = (cap // PA.STEP) * PA.STEP
    if cap <= 0:
        return None
    before = min(payoffs(qty, cost).values())
    best, score = None, None
    for b in candidates:
        if not PA.valid(b) or b.side != light or b.fill_probability <= 0:
            continue
        if b.qty > cap:
            b = b._replace(qty=cap)      # the fee stays the full-order upper bound: a rounded fee is not prorated
        aft = after_fill(qty, cost, b)
        if not min(aft.values()) > before:
            continue
        if mode == "B" and not min(aft.values()) > 0:
            continue
        worst, ok = PA.assess(qty, cost, resting + (b,), limits)
        if not ok or (peak > 0 and min(worst.values()) < peak / 2):
            continue
        ev = b.fill_probability * (b.qty * (b.value - b.price) - b.fee)
        rank = (min(aft.values()), ev)
        if score is None or rank > score:
            best, score = b, rank
    return best
