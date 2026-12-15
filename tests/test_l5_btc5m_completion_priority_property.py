"""COMPLETION_BUDGET_PRIORITY safety property (randomized, seeded; offline).

For random states -- partial fills, fees from the venue fee coefficient (taker 0.11 x q x p x (1-p) on crossing
fills and on a taker-fallback candidate; maker 0), several outstanding orders on both sides, prior-window losses
consumed from the campaign room, and other markets' pending worst cases / holds -- an order is ADMITTED exactly as
the executor admits it: cap = priority_cap(classify(...)) and `held + notional <= cap` (RESV.reserve).

For every admitted order this checks, independently of the module under test (brute force over fill subsets):
  * total reserved after the order <= the $2.00 gross aggregate cap;
  * this market's gross commitment (filled cost + every outstanding notional + the order) <= the per-market ceiling
    (enforced upstream; asserted here as part of the state generator's contract and never exceeded by the lift);
  * the window's worst-case loss when every outstanding order (and the order) fills in the worst order -- and for
    every partial-fill combination -- plus the other holds stays within the loss-derived cap
    (min(daily room, campaign room after prior losses, campaign room - other pending worst cases)).
And without the switch the admitted set is never larger than with it only for COMPLETIONs (an ADD's cap never rises).
"""
from __future__ import annotations

import itertools
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_completion_priority as CP

UP, DN = "UP", "DOWN"
GROSS = D("2.00")
PER_MARKET = D("2.00")
COEF = D("0.11")
C = D("0.01")


def fee(q, px, taker):
    return (COEF * q * px * (1 - px)).quantize(D("0.000001")) if taker else D(0)


def payoff_brute(qty, cost, legs):
    """min over outcomes and over every fill fraction (0, 1/2, 1) of every leg: the window's floor."""
    worst = None
    for fr in itertools.product((D(0), D("0.5"), D(1)), repeat=len(legs)):
        for o in (UP, DN):
            v = qty[o] - cost[UP] - cost[DN]
            for (side, q, px, f), x in zip(legs, fr):
                v += (q * x if side == o else 0) - (q * px + f) * x
            worst = v if worst is None else min(worst, v)
    return worst


def rand_state(rng):
    qty, cost = {}, {}
    for s in (UP, DN):
        n = rng.randint(0, 4)
        q_tot, c_tot = D(0), D(0)
        for _ in range(n):
            px = C * rng.randint(5, 95)
            q = D("0.50") * D(rng.choice([1, 1, 1, 2])) * D(rng.choice(["1", "0.5", "0.25", "0.01", "0.37"]))
            q = q.quantize(C)
            taker = rng.random() < 0.2
            q_tot += q
            c_tot += q * px + fee(q, px, taker)
        qty[s], cost[s] = q_tot, c_tot
    pending = []
    for _ in range(rng.randint(0, 4)):
        side = rng.choice((UP, DN))
        px = C * rng.randint(5, 95)
        q = (D("0.50") * D(rng.choice(["1", "0.5", "0.25"]))).quantize(C)
        pending.append((side, q, px, fee(q, px, False)))
    return qty, cost, pending


def rand_rooms(rng):
    daily_room = D("5.00") - C * rng.randint(0, 450)
    campaign_room = D("2.00") - C * rng.randint(0, 190)                      # prior windows' gross losses
    pending_other = C * rng.randint(0, 60)                                   # unsettled windows' worst cases
    base_cap = min(GROSS, daily_room, campaign_room, campaign_room - pending_other)
    others_held = C * rng.randint(0, 120)                                    # other markets' holds (gross)
    return base_cap, others_held


@pytest.mark.parametrize("seed", range(8))
def test_priority_never_breaks_a_limit(seed):
    rng = random.Random(1000 + seed)
    admitted = lifted = 0
    for _ in range(4000):
        qty, cost, pending = rand_state(rng)
        base_cap, others_held = rand_rooms(rng)
        if base_cap <= 0:
            continue
        own_held = cost[UP] + cost[DN] + sum(q * px for _s, q, px, _f in pending)
        if own_held > PER_MARKET:
            continue                                         # the upstream per-market check holds the state
        side = rng.choice((UP, DN))
        px = C * rng.randint(5, 95)
        q = (D("0.50") * D(rng.choice(["1", "0.5", "0.25"]))).quantize(C)
        taker = rng.random() < 0.3                           # maker rung or taker-fallback completion
        cand = [(side, q, px, fee(q, px, taker))]
        notional = q * px
        c = CP.classify(qty, cost, pending, cand)
        cap, why = CP.priority_cap(kind=c["kind"], base_cap=base_cap, gross_cap=GROSS,
                                   worst_after=c["worst_after"], others_held=others_held,
                                   headroom=CP.completion_headroom(qty, cost, pending))
        assert cap <= GROSS
        if c["kind"] != CP.COMPLETION:
            assert cap <= base_cap                           # an ADD's cap can only fall
        held = others_held + own_held
        if held + notional > cap:
            continue                                         # RESV.reserve refuses
        if own_held + notional > PER_MARKET:
            continue                                         # the per-market ceiling refuses (unchanged, upstream)
        admitted += 1
        lifted += int(cap > base_cap)
        # 1. total reserved <= the gross cap
        assert held + notional <= GROSS
        # 2. per-market
        assert own_held + notional <= PER_MARKET
        # 3. worst-case window loss (all orders filled in the worst order, and every partial combination)
        floor = payoff_brute(qty, cost, pending + cand)
        loss = max(D(0), -floor)
        if cap > base_cap:
            #: a lifted completion: its loss + every other hold fits the loss-derived cap
            assert others_held + loss <= base_cap + D("0.000001"), (qty, cost, pending, cand, base_cap)
            #: and a lifted completion never lowers the floor
            assert floor >= payoff_brute(qty, cost, pending) - D("0.000001")
        else:
            #: unchanged admission (the base rule): the gross accounting bounds the loss up to the fees it does not
            #: reserve -- RESV.reserve charges price x qty only, so a taker candidate's fee (<= 0.11 x q x p x (1-p))
            #: is outside it. PRE-EXISTING base behaviour, identical with the switch off; not introduced here.
            unreserved_fees = sum((f for *_x, f in pending + cand), D(0))
            assert others_held + loss <= cap + unreserved_fees + D("0.000001")
    assert admitted > 500 and lifted > 20, (admitted, lifted)


def test_off_means_no_lift(monkeypatch):
    for k in CP.ALL_ENVS:
        monkeypatch.delenv(k, raising=False)
    assert CP.priority_on() is False and CP.any_on() is False
