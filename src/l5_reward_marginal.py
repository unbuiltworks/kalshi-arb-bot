"""Offline reward accounting. Inputs are projected final UTC-day totals,
not accrued-to-date rewards. No venue calls or trading authority."""
from decimal import Decimal as D

def payable_delta(baseline, candidate, *, minimum="1"):
    """Scenario-level incremental payout, before expectation across paths.

    baseline/candidate: complete account-wide program-period totals for
    the SAME UTC day, under HOLD and the alternative respectively.
    None means unknown, not zero. No carryover or per-market threshold.
    The observed daily payout rule must be verified by the caller.
    """
    if baseline is None or candidate is None:
        return None
    b, c, m = (D(str(x)) for x in (baseline, candidate, minimum))
    if not all(x.is_finite() and x >= 0 for x in (b, c, m)):
        raise ValueError("invalid reward total")
    return (c if c >= m else D(0)) - (b if b >= m else D(0))

def expected_delta(scenarios, *, minimum="1"):
    """Joint weighted paths (probability, baseline, candidate).
    Unknown positive-weight path => unknown expectation.
    Do not threshold the average projected payout."""
    rows = [(D(str(w)), b, c) for w,b,c in scenarios]
    if any(not w.is_finite() or w < 0 for w,_,_ in rows):
        raise ValueError("invalid scenario weight")
    if sum((w for w,_,_ in rows), D(0)) != D(1):
        raise ValueError("scenario weights must sum to one")
    result = D(0)
    for w,b,c in rows:
        if not w:
            continue
        delta = payable_delta(b,c,minimum=minimum)
        if delta is None:
            return None
        result += w * delta
    return result


def projected_pool_share(pool, own_score, other_score):
    """Conditional model only: caller must verify proportional allocation,
    score units, eligibility and program-period identity. Scores are
    projected FINAL scores, not instantaneous book depth."""
    if any(x is None for x in (pool, own_score, other_score)):
        return None
    p, a, b = (D(str(x)) for x in (pool, own_score, other_score))
    if not all(x.is_finite() and x >= 0 for x in (p,a,b)):
        raise ValueError("invalid pool or score")
    if a == 0:
        return D(0)
    return p * a / (a+b)

def daily_plan_delta(programs, *, minimum="1"):
    """One common scenario, one UTC payout day. Each unique program-period
    row: (identity, pool, own_hold_score, own_candidate_score,
    other_hold_score, other_candidate_score).
    Caller must supply ALL account programs, including unchanged ones.
    Never sum the same shared pool separately for each market."""
    seen = set()
    hold = candidate = D(0)
    for key, pool, h, c, oh, oc in programs:
        if not key or key in seen:
            raise ValueError("missing or duplicate program-period")
        seen.add(key)
        x = projected_pool_share(pool,h,oh)
        y = projected_pool_share(pool,c,oc)
        if x is None or y is None:
            return None
        hold += x
        candidate += y
    return payable_delta(hold,candidate,minimum=minimum)
