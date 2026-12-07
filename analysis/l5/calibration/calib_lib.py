"""Pure helpers for the fill / markout calibration (no I/O, no venue calls).

Tested by tests/test_l5_calibration_lib.py.
"""
from __future__ import annotations

import bisect
import datetime as dt
import math
import random
from decimal import ROUND_HALF_EVEN, Decimal as D
from typing import Dict, List, Optional, Sequence, Tuple

TICK = 0.01


def ts(s: Optional[str]) -> Optional[float]:
    """ISO-8601 (venue nanosecond 'Z' or '+00:00') -> epoch seconds."""
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    head, _, tz = s.partition("+")
    if "." in head:
        a, frac = head.split(".")
        head = a + "." + frac[:6]
    return dt.datetime.fromisoformat(head + "+" + (tz or "00:00")).timestamp()


def side_book(up_bid, up_ask, up_bid_sh, up_ask_sh, side: str):
    """The UP-quoted book seen from `side`: (bid, ask, bid_shares, ask_shares).
    DOWN bid = 1 - UP ask (and its size is the UP ask size); DOWN ask =
    1 - UP bid. A missing UP level gives a missing DOWN level."""
    f = lambda x: None if x is None else float(x)
    b, a, bs, as_ = f(up_bid), f(up_ask), f(up_bid_sh), f(up_ask_sh)
    if side == "UP":
        return b, a, bs, as_
    return (None if a is None else round(1 - a, 4),
            None if b is None else round(1 - b, 4), as_, bs)


def offset_ticks(price: float, side_bid: Optional[float]) -> Optional[int]:
    """Price of a BUY relative to the side's best bid, in ticks:
    0 joins the bid, +k improves it by k ticks, -k sits k ticks behind."""
    if side_bid is None:
        return None
    return int(round((price - side_bid) / TICK))


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[Optional[float], Optional[float]]:
    if n == 0:
        return (None, None)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))


def cluster_boot(groups: Dict[str, List[float]], stat, n: int = 2000,
                 seed: int = 7) -> Tuple[Optional[float], Optional[float]]:
    """95% bootstrap interval of stat(list_of_values), resampling CLUSTERS
    (windows), so correlated orders in one window are not counted as
    independent evidence."""
    keys = [k for k in groups if groups[k]]
    if not keys:
        return (None, None)
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        vals = []
        for _k in range(len(keys)):
            vals.extend(groups[rng.choice(keys)])
        v = stat(vals)
        if v is not None:
            out.append(v)
    if not out:
        return (None, None)
    out.sort()
    return (out[int(0.025 * len(out))], out[int(0.975 * len(out)) - 1])


def mean(v: Sequence[float]) -> Optional[float]:
    return sum(v) / len(v) if v else None


def value_at(times: Sequence[float], vals: Sequence[Optional[float]],
             t: float, tol: float) -> Optional[float]:
    """First series value at or after t, if it lies within `tol` seconds.
    `times` ascending. Causal-forward lookup for markouts."""
    i = bisect.bisect_left(times, t)
    while i < len(times) and vals[i] is None:
        i += 1
    if i < len(times) and times[i] - t <= tol:
        return vals[i]
    return None


def fee_cents(theta, qty, price) -> D:
    """theta*q*p*(1-p), banker's rounded to the cent (pmus_fees._fee cents)."""
    raw = D(str(theta)) * D(str(qty)) * D(str(price)) * (1 - D(str(price)))
    return raw.quantize(D("0.01"), rounding=ROUND_HALF_EVEN)


def fee_exact(theta, qty, price) -> D:
    return (D(str(theta)) * D(str(qty)) * D(str(price))
            * (1 - D(str(price)))).quantize(D("0.000001"))


def logistic_fit(X: List[List[float]], y: List[int], l2: float = 1.0,
                 iters: int = 50):
    """Ridge-penalised logistic regression by Newton/IRLS (numpy). Returns
    the coefficient vector (intercept first; X must not include it)."""
    import numpy as np
    A = np.column_stack([np.ones(len(X)), np.asarray(X, float)])
    yy = np.asarray(y, float)
    w = np.zeros(A.shape[1])
    R = l2 * np.eye(A.shape[1])
    R[0, 0] = 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-A @ w))
        g = A.T @ (p - yy) + R @ w
        H = A.T @ (A * (p * (1 - p))[:, None]) + R
        step = np.linalg.solve(H, g)
        w -= step
        if np.max(np.abs(step)) < 1e-8:
            break
    return w


def logistic_predict(w, X: List[List[float]]) -> List[float]:
    import numpy as np
    A = np.column_stack([np.ones(len(X)), np.asarray(X, float)])
    return list(1 / (1 + np.exp(-A @ np.asarray(w))))


def brier(p: Sequence[float], y: Sequence[int]) -> float:
    return sum((a - b) ** 2 for a, b in zip(p, y)) / len(y)


def logloss(p: Sequence[float], y: Sequence[int]) -> float:
    e = 1e-6
    return -sum(b * math.log(min(1 - e, max(e, a))) + (1 - b) *
                math.log(min(1 - e, max(e, 1 - a))) for a, b in zip(p, y)) / len(y)


def outcome_from_last_mid(mid: Optional[float], t: Optional[float],
                          lo: float = 0.10, hi: float = 0.90,
                          min_t: float = 260.0) -> Optional[str]:
    """PROXY settlement from the last recorded UP mid late in the window.
    None (unresolved) unless the mid is decisive and late enough."""
    if mid is None or t is None or t < min_t:
        return None
    if mid >= hi:
        return "UP"
    if mid <= lo:
        return "DOWN"
    return None


def fill_price(side: str, limit_price, avg_px) -> float:
    """Our per-share BUY price on `side`. The venue's `avgPx` is quoted in
    YES (UP) terms for BOTH outcomes (observed: a DOWN buy limited at 0.58
    reports avgPx 0.4200), so a DOWN fill costs 1 - avgPx. Falls back to the
    limit price when avgPx is absent or zero."""
    a = None if avg_px in (None, "") else float(avg_px)
    if not a:
        return float(limit_price)
    return round(1 - a, 4) if side == "DOWN" else a
