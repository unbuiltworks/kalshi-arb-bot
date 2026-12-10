"""DETERIORATION vs TEMPORARY BOOK WEAKNESS (owner #251, 2026-12-10).
DEFAULT OFF. OFFLINE CANDIDATE, not live economic eligibility.

Problem: the dynamic accumulation step adds to a side when it gets cheaper
(e.g. UP bought at 0.31 after 0.33+ and DOWN won). Cheap is not value, and
our inventory does not predict the winner.

Signal (causal: only observations at or before the current step):
  * the side's book midpoint fell by >= drop_ticks from its maximum within
    the last lookback_s seconds of THIS window, and
  * the controller's own probability input for that side (the settlement
    filter P(UP) carried in the arm when readable and fresh, else the
    reference model p_up: BTC vs strike vs time to expiry) fell over the
    same span by >= p_share of the midpoint drop
  -> DETERIORATION: no OPEN/EXTEND on that side, and our resting OPEN/EXTEND
     accumulation order on that side is cancelled by exact id. The opposite
     side / pair completion stay available through the unchanged candidate
     logic. Completion (a buy on the SHORT side) is never refused.
  * midpoint fell but the probability did not -> TEMPORARY_WEAKNESS: the
    add is allowed exactly as without the flag.
  * midpoint fell and the probability is unavailable -> DETERIORATION
    (fail conservative: hold).

The flag only REFUSES or CANCELS; it never adds, never sizes up, never
changes a cap, never crosses, never takes. Unset/empty -> OFF and the step is
byte-identical. "ON" -> on. Any other value fails closed in the caller
(DACC_DETERIORATION_CONFIG_INVALID: no add, own accumulation withdrawn).

`use_p=False` is the MIDPOINT-TRAJECTORY-ONLY comparison arm used offline;
it is not selectable by env.
"""
from __future__ import annotations

import os
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional

ENV = "L5_BTC5M_DACC_DETERIORATION"
STABLE = "STABLE"
DETERIORATION = "DETERIORATION"
TEMPORARY = "TEMPORARY_WEAKNESS"
SIDES = ("UP", "DOWN")


@dataclass(frozen=True)
class DetConfig:
    lookback_s: float = 30.0
    drop_ticks: int = 2
    p_share: float = 0.5
    tick: float = 0.01
    use_p: bool = True


def from_env(env: Optional[Mapping[str, str]] = None) -> Optional[DetConfig]:
    """None = OFF. Raises ValueError on a present-but-invalid value."""
    env = os.environ if env is None else env
    raw = env.get(ENV)
    if raw is None or raw.strip() == "":
        return None
    if raw != "ON":
        raise ValueError(ENV)
    return DetConfig()


def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


class Tracker:
    """Per-side (t, mid_side, p_side) history within one window. Resets when
    the in-window clock goes backwards (a new window)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.hist: Dict[str, deque] = {s: deque() for s in SIDES}
        self.last_t: Optional[float] = None

    def observe(self, t: Any, mid_up: Any, p_up: Any,
                cfg: DetConfig) -> Dict[str, Dict[str, Any]]:
        tt, m = _f(t), _f(mid_up)
        p = _f(p_up)
        if p is not None and not (0.0 <= p <= 1.0):
            p = None
        if tt is None or m is None:
            return {s: {"state": DETERIORATION, "why": "UNREADABLE"}
                    for s in SIDES}
        if self.last_t is not None and tt < self.last_t:
            self.reset()
        self.last_t = tt
        out = {}
        for s in SIDES:
            ms = m if s == "UP" else 1.0 - m
            ps = None if p is None else (p if s == "UP" else 1.0 - p)
            h = self.hist[s]
            h.append((tt, ms, ps))
            while h and tt - h[0][0] > cfg.lookback_s:
                h.popleft()
            out[s] = classify(h, cfg)
        return out


def classify(h, cfg: DetConfig) -> Dict[str, Any]:
    t_now, m_now, p_now = h[-1]
    pk = max(h, key=lambda r: (r[1], r[0]))       # latest maximum
    drop = pk[1] - m_now
    row = {"mid_drop": round(drop, 6), "lookback_s": cfg.lookback_s}
    if drop < cfg.drop_ticks * cfg.tick - 1e-9:
        return dict(row, state=STABLE)
    if not cfg.use_p:
        return dict(row, state=DETERIORATION, why="MID_ONLY")
    if pk[2] is None or p_now is None:
        return dict(row, state=DETERIORATION, why="P_UNAVAILABLE")
    dp = pk[2] - p_now
    row["p_drop"] = round(dp, 6)
    if dp >= cfg.p_share * drop:
        return dict(row, state=DETERIORATION, why="P_FELL")
    return dict(row, state=TEMPORARY, why="P_HELD")


TRACKER = Tracker()


def p_input(arm: Any, p_up: Any, max_age_s: float) -> Any:
    """The settlement-filter P(UP) from the arm when ok and fresh, else the
    reference p_up. Both are existing controller inputs (BTC/strike/TTE)."""
    st = arm.get("settle") if isinstance(arm, Mapping) else None
    if isinstance(st, Mapping) and st.get("ok") is True:
        ps, age = _f(st.get("p_up")), _f(st.get("age_s"))
        if ps is not None and 0.0 <= ps <= 1.0 and age is not None \
                and 0.0 <= age <= max_age_s:
            return ps
    return p_up if not isinstance(p_up, Decimal) else float(p_up)
