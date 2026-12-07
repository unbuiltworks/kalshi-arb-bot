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
