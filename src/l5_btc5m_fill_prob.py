"""BTC5m maker fill-probability estimator (DEFAULT OFF, logging only).

P(fill within horizon H | distance-to-touch, queue ahead, spread,
time left, recent touch-change rate) from a constant-hazard
(exponential survival) model:

    lambda = exp(beta . x)          per second
    P(fill <= H) = 1 - exp(-lambda * min(H, time_left))

x = [1, passive_dist, log1p(queue_ahead)/7, spread_ticks - 1,
     time_left_s / 300, touch_change_rate_per_s]

passive_dist = min(ticks_behind, 10) / 10, 0 for an order at or improving
the touch. The coefficients were fitted (ridge-penalised Poisson MLE,
censored by cancel) on our own 54 b2130c63 maker orders, see
analysis/l5/btc5m/econ/FILLPROB.md. With 27 fills they are a weak prior,
not a validated model.

`classify` separates PASSIVE (behind the touch) from COMPETITIVE (at or
improving the touch) maker orders. Nothing here changes an order: the
hybrid executor only adds a trace annotation when
L5_BTC5M_FILL_PROB_LOG is set to 1/true/on. Unset (the default) leaves
every code path unchanged.
"""
from __future__ import annotations

import math
import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

FLAG_ENV = "L5_BTC5M_FILL_PROB_LOG"
TICK = 0.01
FEATURES = ("const", "passive_dist", "log_queue", "spread_x", "time_left",
            "touch_rate")
#: fitted by analysis/l5/btc5m/econ/fillprob_fit.py (ridge 1.0, n=54, 27 fills)
DEFAULT_COEFS: Dict[str, float] = {
    "const": -1.0549,
    "passive_dist": -3.0535,
    "log_queue": -0.0297,
    "spread_x": -0.1414,
    "time_left": -0.8264,
    "touch_rate": 0.2258,
}
#: neutral values used for a missing input (sample medians)
NEUTRAL = {"queue_ahead": 270.0, "spread_ticks": 1.0, "time_left_s": 200.0,
           "touch_change_rate": 0.2}
DEFAULT_HORIZON_S = 30.0


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(FLAG_ENV, "")).strip().lower() in ("1", "true", "on", "yes")


def _f(x: Any, default: float) -> float:
    try:
        if x is None or isinstance(x, bool):
            return default
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def ticks_behind(side: str, price: Any, bid: Any, ask: Any) -> Optional[int]:
    """Ticks our BUY sits behind the own-side best bid (<=0: at/improving).
    `bid`/`ask` are the UP book; DOWN is mirrored."""
    p, b, a = _f(price, math.nan), _f(bid, math.nan), _f(ask, math.nan)
    if any(math.isnan(v) for v in (p, b, a)) or side not in ("UP", "DOWN"):
        return None
    sbid = b if side == "UP" else 1.0 - a
    return int(round((sbid - p) / TICK))


def classify(tb: Optional[int]) -> str:
    if tb is None:
        return "UNKNOWN"
    return "PASSIVE" if tb > 0 else "COMPETITIVE"


def features(*, ticks_behind: Optional[int], queue_ahead: Any = None,
             spread_ticks: Any = None, time_left_s: Any = None,
             touch_change_rate: Any = None) -> List[float]:
    tb = 0 if ticks_behind is None or ticks_behind <= 0 else min(ticks_behind, 10)
    q = max(_f(queue_ahead, NEUTRAL["queue_ahead"]), 0.0)
    return [1.0, tb / 10.0, math.log1p(q) / 7.0,
            max(_f(spread_ticks, NEUTRAL["spread_ticks"]), 1.0) - 1.0,
            min(max(_f(time_left_s, NEUTRAL["time_left_s"]), 0.0), 300.0) / 300.0,
            max(_f(touch_change_rate, NEUTRAL["touch_change_rate"]), 0.0)]


def hazard(x: Sequence[float], coefs: Optional[Mapping[str, float]] = None) -> float:
    c = DEFAULT_COEFS if coefs is None else coefs
    z = sum(c[k] * v for k, v in zip(FEATURES, x))
    return math.exp(max(min(z, 5.0), -20.0))


def p_fill(*, horizon_s: float = DEFAULT_HORIZON_S, time_left_s: Any = None,
           coefs: Optional[Mapping[str, float]] = None, **kw: Any) -> float:
    x = features(time_left_s=time_left_s, **kw)
    h = max(_f(horizon_s, DEFAULT_HORIZON_S), 0.0)
    tl = _f(time_left_s, math.inf)
    h = min(h, max(tl, 0.0))
    return 1.0 - math.exp(-hazard(x, coefs) * h)


def estimate(side: str, price: Any, *, bid: Any, ask: Any,
             queue_ahead: Any = None, time_left_s: Any = None,
             touch_change_rate: Any = None,
             horizon_s: float = DEFAULT_HORIZON_S) -> Dict[str, Any]:
    """Annotation for one maker BUY. Pure; never raises on bad input."""
    tb = ticks_behind(side, price, bid, ask)
    b, a = _f(bid, math.nan), _f(ask, math.nan)
    spread = None if math.isnan(a) or math.isnan(b) else round((a - b) / TICK)
    out: Dict[str, Any] = {"class": classify(tb), "ticks_behind": tb,
                           "horizon_s": horizon_s}
    if tb is None:
        out["p_fill"] = None
        return out
    out["p_fill"] = round(p_fill(horizon_s=horizon_s, ticks_behind=tb,
                                 queue_ahead=queue_ahead, spread_ticks=spread,
                                 time_left_s=time_left_s,
                                 touch_change_rate=touch_change_rate), 4)
    return out


class TouchRate:
    """Changes of the own-side touch per second over a trailing window."""

    def __init__(self, window_s: float = 30.0):
        self.window_s = window_s
        self._h: Dict[str, List[tuple]] = {"UP": [], "DOWN": []}

    def observe(self, t: float, bid: Any, ask: Any) -> None:
        b, a = _f(bid, math.nan), _f(ask, math.nan)
        if math.isnan(b) or math.isnan(a):
            return
        for side, v in (("UP", b), ("DOWN", round(1.0 - a, 4))):
            h = self._h[side]
            h.append((t, v))
            while h and h[0][0] < t - self.window_s:
                h.pop(0)

    def rate(self, side: str) -> Optional[float]:
        h = self._h.get(side) or []
        if len(h) < 2:
            return None
        ch = sum(1 for p, q in zip(h, h[1:]) if p[1] != q[1])
        return ch / max(h[-1][0] - h[0][0], 1.0)


def fit(records: Iterable[Mapping[str, Any]], ridge: float = 1.0,
        iters: int = 50) -> Dict[str, float]:
    """Poisson-hazard MLE with a ridge penalty (not on the intercept).
    Each record: ticks_behind, queue_ahead, spread_ticks, time_left_s,
    touch_change_rate, duration_s (fill time or cancel time), filled 0/1."""
    X, d, T = [], [], []
    for r in records:
        X.append(features(ticks_behind=int(_f(r.get("ticks_behind"), 0)),
                          queue_ahead=r.get("queue_ahead"),
                          spread_ticks=r.get("spread_ticks"),
                          time_left_s=r.get("time_left_s"),
                          touch_change_rate=r.get("touch_change_rate")))
        d.append(_f(r.get("filled"), 0.0))
        T.append(max(_f(r.get("duration_s"), 0.0), 0.05))
    k = len(FEATURES)
    ev, ex = sum(d), sum(T)
    beta = [math.log(max(ev, 0.5) / ex)] + [0.0] * (k - 1)
    for _ in range(iters):
        g = [0.0] * k
        H = [[0.0] * k for _ in range(k)]
        for x, di, ti in zip(X, d, T):
            mu = ti * math.exp(sum(b * v for b, v in zip(beta, x)))
            for i in range(k):
                g[i] += (di - mu) * x[i]
                for j in range(k):
                    H[i][j] += mu * x[i] * x[j]
        for i in range(1, k):
            g[i] -= ridge * beta[i]
            H[i][i] += ridge
        step = _solve(H, g)
        beta = [b + s for b, s in zip(beta, step)]
        if max(abs(s) for s in step) < 1e-9:
            break
    return {n: round(b, 4) for n, b in zip(FEATURES, beta)}


def _solve(A: List[List[float]], b: List[float]) -> List[float]:
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        if abs(M[c][c]) < 1e-12:
            continue
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [x - f * y for x, y in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] if abs(M[i][i]) > 1e-12 else 0.0 for i in range(n)]
