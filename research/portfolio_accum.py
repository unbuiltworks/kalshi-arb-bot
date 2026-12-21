"""Offline BTC5m add selection. Existing controller supplies eligible maker
clips, fill-conditioned value estimates and limits. No transport or live hook.
"""
from decimal import Decimal as D
from itertools import product
from typing import NamedTuple

from src import l5_btc5m_winwin_seed as ww

ZERO = D(0)
STEP = D(".01")


class Bid(NamedTuple):
    side: str
    qty: D
    price: D
    fee: D  # upper bound for all executions of this order including rounding
    value: D  # conservative per-share value conditional on filling
    fill_probability: D


def valid(b):
    return (isinstance(b, Bid) and b.side in ww.SIDES
            and all(isinstance(x, D) and x.is_finite() for x in b[1:])
            and ZERO < b.qty <= 1 and b.qty % STEP == 0
            and ZERO < b.price < 1 and b.fee >= 0
            and ZERO <= b.value <= 1 and ZERO <= b.fill_probability <= 1)


def assess(qty, cost, orders, limits):
    # Charge every fee in full even for a partial fill, conservatively.
    paid = cost.copy()
    pending = []
    for b in orders:
        paid[b.side] += b.fee
        pending.append((b.side, b.qty, b.price, ZERO))
    worst = ww.reserved(qty, paid, pending)
    return worst, ww.subset_risk(qty, paid, pending, limits)["ok"]


def select(qty, cost, peak, resting, candidates, limits, *, ready, risk_left=ZERO):
    """Select one fresh clip per vacant side at most. Caller refreshes after
    every fill. ready must include ownership, fresh data, no uncertain/cancel
    state and all upstream gates. risk_left is remaining cumulative allowance
    for a nonprofitable position; no automatic reset or budget creation.
    """
    if ready is not True or not isinstance(limits, dict) or set(limits) != set(ww.TWO_SIDED_LIMITS):
        return ()
    if set(qty) != set(ww.SIDES) or set(cost) != set(ww.SIDES):
        return ()
    if not all(isinstance(x,D) and x.is_finite() and x >= 0
               for x in (*qty.values(), *cost.values(), *limits.values(), risk_left, peak)):
        return ()
    if min(limits.values()) <= 0 or min(qty.values()) <= 0 or min(cost.values()) <= 0:
        return ()  # opening and stranded-opening recovery remain with L5
    resting = tuple(resting)
    candidates = tuple(candidates)
    if len(resting) > 1 or not all(valid(b) for b in resting + candidates):
        return ()
    floor = ww.floor(qty, cost)
    if peak < floor:
        return ()
    retain = peak / 2 if peak > 0 else floor - risk_left
    choices = {s: [None] for s in ww.SIDES}
    for b in candidates:
        if any(r.side == b.side for r in resting):
            continue
        if b.fill_probability > 0 and b.qty*(b.value-b.price) > b.fee:
            choices[b.side].append(b)
    best, score = (), (ZERO, floor)
    for pair in product(*choices.values()):
        group = tuple(b for b in pair if b)
        if not group:
            continue
        worst, ok = assess(qty, cost, resting + group, limits)
        if not ok or min(worst.values()) < retain:
            continue
        # Full-clip EV sensitivity, not a forecast of actual earnings.
        ev = sum(b.fill_probability*(b.qty*(b.value-b.price)-b.fee) for b in group)
        rank = (ev, min(worst.values()))
        if rank > score:
            best, score = group, rank
    return best
