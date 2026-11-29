"""Reward allocation ADVISORY (default OFF: PMUS_RN1_REWARD_ALLOC_ADVISORY=1).

Runs src/l5_reward_allocation_frontier.frontier (exact, exponential) in a
bounded BACKGROUND thread on a cached snapshot of executable candidates and
the actual remaining capital / risk. The execution loop only submits a
snapshot (non-blocking) and reads the last result; it never runs the search.

Advisory only: the result may move preferred markets to the front of the
existing allocator's candidate order. It never drops a candidate, never adds
one, and never feeds a reward number into any trading EV, gate, completion,
cancel, reconcile, loss-stop or watchdog path. Reward credit in live EV stays
0 (REWARD_CREDIT_USD below is a constant for attribution only).

PROVISIONAL: pooling the payment floor per (family, Eastern date) is based on
125 of 135 resolved historical rows; it is not a verified venue rule.

Bounds: at most MAX_CANDIDATES candidates and a pre-checked state bound
(prod(group size + 1) <= MAX_STATES) so the search terminates; a result that
finishes after TIMEOUT_S, is older than MAX_AGE_S, was computed for a
different capital/risk budget, or raised, is ignored.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

from src import l5_reward_allocation_frontier as F

ON = os.getenv("PMUS_RN1_REWARD_ALLOC_ADVISORY", "0").strip() == "1"
MAX_CANDIDATES = int(os.getenv("PMUS_RN1_REWARD_ALLOC_MAX_CANDIDATES", "12"))
MAX_STATES = int(os.getenv("PMUS_RN1_REWARD_ALLOC_MAX_STATES", "5000"))
TIMEOUT_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_TIMEOUT_S", "2"))
MAX_AGE_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_MAX_AGE_S", "120"))
MIN_INTERVAL_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_INTERVAL_S", "30"))
HORIZON_S = float(os.getenv("PMUS_RN1_REWARD_ALLOC_HORIZON_S", "3600"))
SHARE_HAIRCUT = D(os.getenv("PMUS_RN1_REWARD_ALLOC_SHARE_HAIRCUT", "0.5"))
REWARD_CREDIT_USD = D("0")          # never credited in live EV
DATE_POOLING = "provisional:125/135_historical_rows;not_verified_venue_rule"


def eastern_date(t: float) -> str:
    # fixed UTC-5 (conservative; DST ignored): label only
    return (datetime.fromtimestamp(t, timezone.utc)
            - timedelta(hours=5)).date().isoformat()


def candidate(slug: str, prog: Mapping[str, Any], est: Mapping[str, Any],
              now: float) -> Optional[F.Candidate]:
    """Conservative Candidate from a cached share estimate and the published
    programme. Missing / unreadable fields -> None (not a candidate)."""
    try:
        cap = D(str(est["capital_usd"]))
        share = D(str(est.get("share")))
        rate = D(str(prog["pool_rate_usd_s"]))
    except Exception:                                   # noqa: BLE001
        return None
    if not (cap.is_finite() and share.is_finite() and rate.is_finite()) \
            or cap <= 0 or share <= 0 or share >= 1 or rate <= 0:
        return None
    own = share * SHARE_HAIRCUT                         # lower own score
    period = str(prog.get("period") or "")
    return F.Candidate(
        program_period="%s|%s" % (slug, period) if period else "",
        capital=cap, worst_loss=cap,                    # bid cost bounds loss
        pool=rate * D(str(HORIZON_S)), own_score_lower=own,
        competing_score_upper=D(1) - own,
        trading_net_lower=D(0),                         # trading EV is gated elsewhere
        verified=bool(period), family="sports",
        reward_date=eastern_date(now))


def _states_bound(cands: List[F.Candidate]) -> int:
    g: Dict[str, int] = {}
    for c in cands:
        if c.verified and c.program_period:
            g[c.program_period] = g.get(c.program_period, 0) + 1
    n = 1
    for k in g.values():
        n *= k + 1
        if n > MAX_STATES:
            break
    return n


class Advisor:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._result: Optional[Dict[str, Any]] = None
        self._last_submit = -1e18
        self.stats = {"submitted": 0, "done": 0, "ignored": 0,
                      "skipped_size": 0, "error": 0}

    def submit(self, cands: Mapping[str, F.Candidate], capital: D,
               loss: D) -> bool:
        """Start one background computation if none is running and the
        interval elapsed. Never blocks; never raises."""
        now = self.clock()
        with self._lock:
            if (self._thread is not None and self._thread.is_alive()) or \
                    now - self._last_submit < MIN_INTERVAL_S:
                return False
            self._last_submit = now
            items = sorted(cands.items())[:max(0, MAX_CANDIDATES)]
            vals = [c for _s, c in items]
            if _states_bound(vals) > MAX_STATES:
                self.stats["skipped_size"] += 1
                return False
            try:
                capital, loss = max(D(0), D(capital)), max(D(0), D(loss))
            except Exception:                           # noqa: BLE001
                return False
            self.stats["submitted"] += 1
            t = threading.Thread(target=self._run, daemon=True,
                                 name="reward-alloc-advisory",
                                 args=(items, capital, loss, now))
            self._thread = t
        t.start()
        return True

    def _run(self, items, capital, loss, started) -> None:
        try:
            cap, risk, net, chosen = F.frontier(
                [c for _s, c in items], capital, loss)
            by = {id(c): s for s, c in items}
            res = {"slugs": [by[id(c)] for c in chosen],
                   "net_lower": str(net), "capital": str(cap),
                   "worst_loss": str(risk), "budget": (capital, loss),
                   "started": started, "finished": self.clock(),
                   "n": len(items)}
        except Exception as exc:                        # noqa: BLE001
            with self._lock:
                self.stats["error"] += 1
                self._result = {"error": type(exc).__name__,
                                "started": started, "finished": self.clock()}
            return
        with self._lock:
            self.stats["done"] += 1
            self._result = res

    def fresh(self, capital: D, loss: D) -> Optional[Dict[str, Any]]:
        """Last valid result, or None when absent, failed, late, stale or
        computed for a larger budget than now remains."""
        with self._lock:
            r = self._result
        if not r or "error" in r:
            return None
        now = self.clock()
        bad = (r["finished"] - r["started"] > TIMEOUT_S
               or now - r["started"] > MAX_AGE_S
               or r["budget"][0] > capital or r["budget"][1] > loss)
        if bad:
            self.stats["ignored"] += 1
            return None
        return dict(r, age_s=round(now - r["started"], 3))

    def staleness(self) -> Optional[float]:
        with self._lock:
            r = self._result
        return None if not r else round(self.clock() - r["started"], 3)


def prefer(scored: list, slugs: List[str]) -> list:
    """Stable: advised slugs first (in existing order), then the rest. Never
    adds or drops a row."""
    s = set(slugs)
    return [r for r in scored if r[2] in s] + \
        [r for r in scored if r[2] not in s]
