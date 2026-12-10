"""SETTLEMENT-AWARE VALUATION FILTER (owner #251, 2026-12-10). DEFAULT OFF.

Flag: L5_BTC5M_VALUATION_SETTLE_FILTER. Unset/empty = OFF (nothing here
runs; byte-identical). Exactly "ON" = on. Anything else = INVALID, which the
dynamic accumulation step treats as fail-closed (no OPEN/EXTEND).

VERIFIED SETTLEMENT RULE (venue market `description`; 256/256 windows match
the venue's 1-s candles at windowStart-1 / windowEnd-1): strike and
settlement are each the simple average of 60 BRTI 1-s prices over the last
minute before the time, ROUNDED TO 2 DP; UP wins iff close >= open.

The venue serves only rolling 60-s averages A_t = mean(x_{t-59..t}) (each
rounded to the cent). The raw 1-s x cannot be reconstructed exactly (rolling
sums have a 59-dim null space and each difference carries +/-$0.30 of
rounding noise), so this is the Kalman filter of the offline prototype
(analysis scratch SETTLE.md): 60-dim state x_{t-59..t}, random-walk prior on
x with per-second sd sigma (the reference model's sigma_used), observation =
the rounded 60-mean with variance 0.01^2/12. Offline: settlement sd 0.84x the
current model for tau in [30,60); Brier -0.0040 [-0.0053,-0.0027] on all
steps vs the current model, still +0.004 WORSE than the market mid. It is a
VALUATION AND REFUSAL INPUT, NOT AN EDGE CLAIM.

Pure Python (the live image ships no numpy). The filter is incremental: one
O(60^2) update per new 1-s bucket; a gap, a non-monotone bucket or a bad
value resets it, and it answers None until WARMUP_S consecutive buckets have
been absorbed. Any missing / stale / unreadable input returns None (the
caller fails closed for OPEN/EXTEND; completion is unaffected).

Probability: settlement S ~ N(mu, var); rounded R = round_half_up(S, 2);
UP iff R >= K with K already on the cent grid, i.e. S >= K - 0.005. The
boundary S == K - 0.005 rounds UP to K (tie -> UP).
"""
from __future__ import annotations

import math
import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

ENV = "L5_BTC5M_VALUATION_SETTLE_FILTER"
N = 60
R_OBS = 0.01 ** 2 / 12.0
WARMUP_S = 300
MAX_AGE_S = 3.0
DIFFUSE = 1e8


def mode(env: Optional[Mapping[str, str]] = None) -> str:
    env = os.environ if env is None else env
    raw = env.get(ENV)
    if raw is None or raw.strip() == "":
        return "OFF"
    return "ON" if raw == "ON" else "INVALID"


def phi(z: float) -> float:
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def rwvar(lo: int, hi: int) -> float:
    """Var of sum_{j=lo..hi} W_j / sigma^2 for a unit random walk from 0:
    sum_{i,j} min(i, j)."""
    if hi < lo:
        return 0.0
    tot = 0.0
    for i in range(lo, hi + 1):
        # sum_j min(i, j) over j in [lo, hi]
        below = sum(range(lo, min(i, hi + 1)))          # j < i -> j
        tot += below + i * (hi - max(i, lo) + 1)          # j >= i -> i
    return tot


def p_up_from(mu: float, var: float, strike: float) -> Optional[float]:
    """P(round2(S) >= K) for S ~ N(mu, var); K on the cent grid."""
    if not (math.isfinite(mu) and math.isfinite(var) and
            math.isfinite(strike)) or var <= 0:
        return None
    k = round(float(strike), 2)
    p = phi((mu - (k - 0.005)) / math.sqrt(var))
    return min(1.0, max(0.0, p)) if math.isfinite(p) else None


def settles_up(settle_avg: float, strike: float) -> bool:
    """The exact venue rule on a realised average: round to 2 dp (half up),
    UP iff >= strike."""
    from decimal import Decimal, ROUND_HALF_UP
    r = Decimal(repr(float(settle_avg))).quantize(Decimal("0.01"),
                                                  rounding=ROUND_HALF_UP)
    return r >= Decimal(repr(float(strike))).quantize(Decimal("0.01"))


class SettleFilter:
    """Incremental 60-dim Kalman filter over the rolling 60-s average."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.m: List[float] = [0.0] * N
        self.P: List[List[float]] = [[0.0] * N for _ in range(N)]
        self.last_t: Optional[int] = None
        self.n = 0

    def _init(self, t: int, a: float) -> None:
        self.m = [a] * N
        self.P = [[DIFFUSE if i == j else 0.0 for j in range(N)]
                  for i in range(N)]
        self.last_t, self.n = t, 0
        self._update(a)

    def _update(self, a: float) -> None:
        P = self.P
        ph = [sum(row) / N for row in P]                 # P h
        s = sum(ph) / N + R_OBS                           # h'Ph + R
        if not (s > 0 and math.isfinite(s)):
            raise ValueError("S")
        k = [v / s for v in ph]
        innov = a - sum(self.m) / N
        self.m = [mi + ki * innov for mi, ki in zip(self.m, k)]
        for i in range(N):
            ki, row = k[i], P[i]
            for j in range(N):
                row[j] -= ki * ph[j]
        self.n += 1

    def _predict(self, q: float) -> None:
        P = self.P
        newP = [row[1:] + [row[-1]] for row in P[1:]]
        newP.append(list(newP[-1]))
        newP[-1][-1] += q
        self.P = newP
        self.m = self.m[1:] + [self.m[-1]]

    def feed(self, series: Iterable[Tuple[int, float]], sigma: float) -> None:
        """Absorb every bucket newer than the last one seen. A gap resets."""
        q = float(sigma) ** 2
        if not (q > 0 and math.isfinite(q)):
            self.reset()
            return
        for t, a in series:
            t, a = int(t), float(a)
            if self.last_t is not None and t <= self.last_t:
                continue
            if not (math.isfinite(a) and a > 0):
                self.reset()
                continue
            if self.last_t is None or t != self.last_t + 1:
                self._init(t, a)
                continue
            self._predict(q)
            self._update(a)
            self.last_t = t

    def settlement(self, *, tau: int, sigma: float
                   ) -> Optional[Tuple[float, float]]:
        """(mean, var) of the settlement average tau seconds after the last
        absorbed bucket, or None."""
        if self.last_t is None or self.n < WARMUP_S or tau <= 0:
            return None
        c = [0.0] * N
        if tau >= N:
            c[-1] = 1.0
            fv = rwvar(tau - (N - 1), tau) / (N * N)
        else:
            for i in range(N - (N - tau), N):
                c[i] += 1.0 / N
            c[-1] += tau / N
            fv = rwvar(1, tau) / (N * N)
        mu = sum(ci * mi for ci, mi in zip(c, self.m))
        pc = [sum(row[j] * c[j] for j in range(N) if c[j]) for row in self.P]
        var = sum(ci * v for ci, v in zip(c, pc)) + float(sigma) ** 2 * fv
        if not (math.isfinite(mu) and math.isfinite(var)) or var <= 0:
            return None
        return mu, var


def estimate(filt: SettleFilter, *, series: List[Tuple[int, float]],
             strike: Any, window_end: Any, now: float,
             sigma_used: Any) -> Dict[str, Any]:
    """Settlement-filter P(UP) or the reason for none (ok False). Pure but
    for advancing `filt`."""
    def no(why: str) -> Dict[str, Any]:
        return {"ok": False, "p_up": None, "reason": why,
                "source": "SETTLE_FILTER"}
    try:
        if not series:
            return no("NO_INDEX")
        sig = float(sigma_used) if sigma_used is not None else None
        k = float(strike) if strike is not None else None
        if sig is None or not (sig > 0 and math.isfinite(sig)):
            return no("NO_SIGMA")
        if k is None or not (k > 0 and math.isfinite(k)):
            return no("NO_STRIKE")
        filt.feed(series, sig)
        bucket = int(series[-1][0])
        if filt.last_t != bucket:
            return no("FILTER_BEHIND")
        age = float(now) - (bucket + 1.0)
        if age > MAX_AGE_S or age < -2.0:
            return no("INDEX_STALE")
        tau = int(round(float(window_end) - 1.0 - bucket))
        if tau <= 0:
            return no("WINDOW_OVER")
        got = filt.settlement(tau=tau, sigma=sig)
        if got is None:
            return no("FILTER_WARMUP")
        mu, var = got
        p = p_up_from(mu, var, k)
        if p is None:
            return no("NOT_FINITE")
        return {"ok": True, "p_up": p, "reason": None, "mean": mu,
                "sd": math.sqrt(var), "strike": k, "seconds_left": tau,
                "bucket_t": bucket, "age_s": age, "source": "SETTLE_FILTER",
                "label": "MODELED settlement probability; not an edge"}
    except Exception as exc:                                   # noqa: BLE001
        filt.reset()
        return no("ERROR:%s" % type(exc).__name__)
