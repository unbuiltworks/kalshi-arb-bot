"""De-vigging of bookmaker odds: multiplicative, Shin, and the conservative
BAND between them. Pure functions; no network, no order path.

Shin's method (H. S. Shin 1992/1993, "Measuring the incidence of insider
trading in a market for state-contingent claims") models the overround as
the bookmaker's protection against a share z of informed bettors; unlike the
multiplicative rule it removes MORE margin from long shots (favourite-
longshot bias), so it moves a favourite's probability up and an outsider's
down. The formulas below are re-implemented from the published method and
checked against the reference implementation https://github.com/mberk/shin
(MIT licence, (c) 2020 Maurice Berk; v0.3-era `calculate_implied_
probabilities`): the closed form for two outcomes and the fixed-point
iteration for three or more. No code is vendored and no dependency is added
(the package ships a Rust extension this image does not need).

Why a band: the two rules are both defensible and differ most exactly where
a wrong fair costs most (lopsided alternate lines, props). A bid needs its
edge against the LOWER probability of the side it buys:

    YES bid: fair = min(multiplicative, shin) for that outcome
    NO  bid: fair = 1 - max(multiplicative, shin)

so the more conservative figure always decides (`band`)."""
from __future__ import annotations

from decimal import Decimal as D
from math import sqrt
from typing import Any, Iterable, List, Optional, Tuple

ONE = D(1)


def _inverse(decimal_odds: Iterable[Any]) -> Optional[List[float]]:
    try:
        prices = [D(str(o)) for o in decimal_odds]
        if len(prices) < 2 or any(not p.is_finite() or p <= ONE
                                  for p in prices):
            return None
        return [float(ONE / p) for p in prices]
    except Exception:                                    # noqa: BLE001
        return None


def multiplicative(decimal_odds: Iterable[Any]) -> Optional[List[D]]:
    """Implied 1/o normalised to sum 1 (the rule pmus_sports_sharp.devig
    has always used). None on any unusable price."""
    odds = list(decimal_odds)
    if _inverse(odds) is None:
        return None
    inv = [ONE / D(str(o)) for o in odds]      # exact, as SH.devig
    s = sum(inv)
    return [x / s for x in inv]


def shin_z(inv: List[float], *, max_iterations: int = 1000,
           tol: float = 1e-12) -> Optional[float]:
    """Shin's z (share of informed money) for inverse odds `inv`."""
    n, s = len(inv), sum(inv)
    if n < 2 or s <= 1.0:
        return 0.0 if n >= 2 and abs(s - 1.0) < 1e-12 else None
    if n == 2:
        d = inv[0] - inv[1]
        den = s * (d * d - 1.0)
        if den == 0:
            return None
        return ((s - 1.0) * (d * d - s)) / den
    z, delta, it = 0.0, 1.0, 0
    while delta > tol and it < max_iterations:
        z0 = z
        z = (sum(sqrt(z * z + 4.0 * (1.0 - z) * io * io / s)
                 for io in inv) - 2.0) / (n - 2)
        delta, it = abs(z - z0), it + 1
    return z if delta <= max(tol, 1e-9) else None


def shin(decimal_odds: Iterable[Any]) -> Optional[List[D]]:
    """Shin-implied probabilities (sum to 1). None on any unusable price,
    an underround book (sum of 1/o < 1) or a z outside [0, 1)."""
    inv = _inverse(decimal_odds)
    if inv is None:
        return None
    z = shin_z(inv)
    if z is None or not (0.0 <= z < 1.0):
        return None
    s = sum(inv)
    p = [(sqrt(z * z + 4.0 * (1.0 - z) * io * io / s) - z) /
         (2.0 * (1.0 - z)) for io in inv]
    tot = sum(p)
    if not (0.999999 <= tot <= 1.000001) or any(not 0.0 < x < 1.0
                                                for x in p):
        return None
    return [D(repr(x / tot)) for x in p]


def band(decimal_odds: Iterable[Any]) -> Optional[List[Tuple[D, D]]]:
    """Per outcome (lo, hi): the lower and higher of the multiplicative and
    Shin probabilities. None unless BOTH rules give an answer (a book only
    one rule can read is not a conservative fair)."""
    odds = list(decimal_odds)
    a, b = multiplicative(odds), shin(odds)
    if a is None or b is None:
        return None
    return [(min(x, y), max(x, y)) for x, y in zip(a, b)]


def band_of(fn: Any, *args: Any, **kw: Any) -> Optional[Tuple[D, D]]:
    """(lo, hi) of `fair_yes` from a sportsbook fair function called once
    per rule (`fn(..., devig_fn=rule)`; it may return a dict or a
    (dict, reason) pair). None unless BOTH rules price it: a fair only one
    rule can read is not a conservative fair."""
    vals = []
    for rule in (multiplicative, shin):
        try:
            r = fn(*args, devig_fn=rule, **kw)
        except Exception:                                # noqa: BLE001
            return None
        if isinstance(r, tuple):
            r = r[0]
        if not r or r.get("fair_yes") is None:
            return None
        v = D(str(r["fair_yes"]))
        if not (v.is_finite() and D(0) < v < ONE):
            return None
        vals.append(v)
    return min(vals), max(vals)


def conservative(decimal_odds: Iterable[Any]) -> Optional[List[D]]:
    """The LOWER probability of each outcome across the two rules: what a
    buyer of that outcome should measure an edge against. Sums to < 1."""
    b = band(decimal_odds)
    return None if b is None else [lo for lo, _hi in b]
