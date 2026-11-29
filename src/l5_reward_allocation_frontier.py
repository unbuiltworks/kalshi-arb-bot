"""Offline allocation research; no order submission or authorization.

Reward floor: the venue's payment test follows the account's total for an
Eastern reward date (125 of 135 resolved rows), not the single row. The
floor is therefore applied to the SUM of modelled payouts per
(reward family, Eastern date) over the chosen set, never per candidate.
Sports and crypto totals are kept separate until cross-family pooling is
verified by a paid row. All results are modelled lower estimates.
"""
from dataclasses import dataclass
from decimal import Decimal as D

FLOOR = D("1")
BUFFER = D("0.25")          # provisional uncertainty buffer; not validated
MAX_STATES = 200000


@dataclass(frozen=True)
class Candidate:
    program_period: str
    capital: D
    worst_loss: D
    pool: D
    own_score_lower: D
    competing_score_upper: D
    trading_net_lower: D
    verified: bool
    family: str = "sports"      # reward family: "sports" or "crypto"
    reward_date: str = ""       # Eastern date the row would carry


def _check(c, floor, buffer):
    values = (c.capital, c.worst_loss, c.pool, c.own_score_lower,
              c.competing_score_upper, c.trading_net_lower, floor, buffer)
    if any(not v.is_finite() for v in values):
        raise ValueError("nonfinite input")
    if min(c.capital, c.worst_loss, c.pool, c.own_score_lower,
           c.competing_score_upper, floor, buffer) < 0:
        raise ValueError("negative input")


def payout_lower(c: Candidate, floor=FLOOR, buffer=BUFFER):
    """Modelled row amount before any payment floor. Scores must cover the
    whole reward period, not a snapshot. Unverified, unnamed or undated
    candidates earn nothing."""
    _check(c, floor, buffer)
    if (not c.verified or not c.program_period or not c.family
            or not c.reward_date or c.own_score_lower == 0):
        return D(0)
    return c.pool * c.own_score_lower / (c.own_score_lower
                                         + c.competing_score_upper)


def reward_lower(c: Candidate, floor=FLOOR, buffer=BUFFER):
    """A candidate held ALONE: its row counts only if it clears the floor
    by itself. Use portfolio_reward for a set."""
    return portfolio_reward((c,), floor, buffer)


def portfolio_reward(chosen, floor=FLOOR, buffer=BUFFER):
    """Sum of modelled rows, counting a (family, Eastern date) group only
    when the group's total clears floor + buffer. Families never pool."""
    totals = {}
    seen = set()
    for c in chosen:
        if c.program_period in seen:
            raise ValueError("duplicate reward pool")
        seen.add(c.program_period)
        p = payout_lower(c, floor, buffer)
        if p > 0:
            k = (c.family, c.reward_date)
            totals[k] = totals.get(k, D(0)) + p
    return sum((t for t in totals.values() if t >= floor + buffer), D(0))


def portfolio_net(chosen, floor=FLOOR, buffer=BUFFER):
    return (portfolio_reward(chosen, floor, buffer)
            + sum((c.trading_net_lower for c in chosen), D(0)))


def frontier(candidates, capital_limit, loss_limit, floor=FLOOR,
             buffer=BUFFER):
    """Best whole combination: at most one alternative per program-period
    (duplicate-pool protection), within the shared capital and aggregate
    worst-loss limits, maximising reward-adjusted net. Value is not
    additive (the floor acts on date totals), so combinations are scored
    whole; exact search over a small universe. Caller supplies additive
    worst-loss bounds. Returns (capital, worst_loss, net, chosen); the
    empty set (net 0) wins unless a combination is strictly better."""
    if any(not v.is_finite() or v < 0 for v in (capital_limit, loss_limit)):
        raise ValueError("invalid limits")
    groups = {}
    for c in candidates:
        _check(c, floor, buffer)
        if c.verified and c.program_period:
            groups.setdefault(c.program_period, []).append(c)
    states = [(D(0), D(0), ())]
    for group in groups.values():
        expanded = list(states)
        for cap, risk, chosen in states:
            for c in group:
                if (cap + c.capital <= capital_limit
                        and risk + c.worst_loss <= loss_limit):
                    expanded.append((cap + c.capital, risk + c.worst_loss,
                                     chosen + (c,)))
        if len(expanded) > MAX_STATES:
            raise ValueError("frontier too large for offline exact search")
        states = expanded
    best = (D(0), D(0), D(0), ())
    for cap, risk, chosen in states:
        net = portfolio_net(chosen, floor, buffer)
        if (net, -risk, -cap) > (best[2], -best[1], -best[0]):
            best = (cap, risk, net, chosen)
    return best
