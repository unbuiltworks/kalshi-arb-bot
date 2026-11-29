"""Priority token-bucket scheduler for every SIGNED venue request.

DEFAULT OFF (PMUS_TWO_SIDED_REQ_SCHED=1 selects it in place of the plain
`pmus_request_budget.RequestBudget`; unset = exactly the budget as before).
It is a drop-in for that class (same `acquire`, `safety`, `in_safety`,
`note_route`, `note_429`, `report`, `stats`), so `GovernedTransport` and
every caller are unchanged.

Why (29 Nov 2026 scaling work): the plain budget never delays a cancel, an
exact order read or the open-order list, and lets them run the bucket into
deficit. At 2 slots that is 0.31 request/s; at 8-32 markets the never-delayed
class alone exceeds the one request a second this key is allowed, and the
venue answers 429 on whatever comes next (28 Nov: 41 HTTP 429, 16 account
reads lost). Here the bucket is HARD for everything that can wait and the
order in which waiting requests are served is explicit:

  0 cancel      POST .../cancel (single, batched, cancel-all), anything a
                caller runs inside `lane("cancel")`, and safety reads
                (account audit, inventory reconcile: `safety()`).
  1 completion  placements inside `lane("completion")` (a completion
                reduces risk).
  2 opening     every other order placement / preview.
  3 status      order-status and open-order reads, portfolio reads.
  4 research    everything else; only from spare budget, never queued.

Rules:
  * One token per request, refilled at `rps`, capacity `burst`. Classes
    1-4 NEVER take the bucket below zero. One token is held back for
    class 0 (`cancel_reserve`), so a cancel normally finds a token at once.
  * A cancel waits at most `cancel_wait_s` for a token and is then sent
    anyway (counted in `overdraft`): cancellation is never refused and
    never held long. An overdraft is repaid before anything else is sent.
  * A status read is never refused either (fill truth): it waits at most
    `status_wait_s`, then is sent (counted in `overdraft`).
  * Waiting requests are served by class, then -- inside a class -- the
    market that has used the fewest tokens over the last `fair_window_s`
    first, then arrival order (per-market fairness).
  * Ageing: every `age_step_s` a waiting request moves up one class (never
    above class 0's own waiters in arrival order), so no class starves.
  * Openings are refused at once (BudgetDeferred: nothing was sent, the
    engine retries on a later pass) when the bucket is contended and that
    market has already used more than its fair share of the window.
  * A 429 starts the same cool-down as before; only class 0 and status
    reads are sent during it.

Pure apart from the clock/sleep it is given; it places and cancels nothing.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from src.pmus_request_budget import (BudgetDeferred, RequestBudget,
                                     classify)

CANCEL, COMPLETION, OPENING, STATUS, RESEARCH = 0, 1, 2, 3, 4
NAMES = {CANCEL: "cancel", COMPLETION: "completion", OPENING: "opening",
         STATUS: "status", RESEARCH: "research"}
_LANES = {"cancel": CANCEL, "completion": COMPLETION, "opening": OPENING,
          "status": STATUS}

_CANCEL_RX = re.compile(r"^/v1/order/[^/]+/cancel$|^/v1/orders/open/cancel$"
                        r"|^/v1/orders/batched/cancel$")
_PLACE_RX = re.compile(r"^/v1/orders$|^/v1/orders/batched$"
                       r"|^/v1/orders/batched/modify$|^/v1/order/preview$"
                       r"|^/v1/order/[^/]+/modify$")
_STATUS_RX = re.compile(r"^/v1/order/[^/]+$|^/v1/orders/open$"
                        r"|^/v1/portfolio/|^/v1/account/")


def priority_of(method: str, path: str) -> int:
    """The class a request has from its route alone (a lane or a safety
    context can only raise it)."""
    p = str(path).split("?", 1)[0]
    m = str(method).upper()
    if m == "POST" and _CANCEL_RX.match(p):
        return CANCEL
    if m == "POST" and _PLACE_RX.match(p):
        return OPENING
    if m == "GET" and _STATUS_RX.match(p):
        return STATUS
    return RESEARCH if classify(method, path) == "research" else STATUS


class PriorityBudget(RequestBudget):
    def __init__(self, rps: float = 1.0, burst: float = 4.0,
                 cooldown_s: float = 15.0, reserve: float = 0.5,
                 normal_wait_s: float = 3.0, safety_wait_s: float = 20.0,
                 cancel_wait_s: float = 0.5, status_wait_s: float = 5.0,
                 opening_wait_s: float = 0.5, cancel_reserve: float = 1.0,
                 age_step_s: float = 2.0, fair_window_s: float = 60.0,
                 fair_min_share: float = 2.0,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        super().__init__(rps=rps, burst=burst, cooldown_s=cooldown_s,
                         reserve=reserve, normal_wait_s=normal_wait_s,
                         safety_wait_s=safety_wait_s, clock=clock,
                         sleep=sleep)
        self.cancel_wait_s = float(cancel_wait_s)
        self.status_wait_s = float(status_wait_s)
        self.opening_wait_s = float(opening_wait_s)
        self.cancel_reserve = max(0.0, float(cancel_reserve))
        self.age_step_s = max(0.05, float(age_step_s))
        self.fair_window_s = float(fair_window_s)
        self.fair_min_share = float(fair_min_share)
        self._seq = 0
        self._waiters: Dict[int, Dict[str, Any]] = {}
        self._used: Deque[Tuple[float, str, int]] = deque()
        self.stats.update({
            "scheduler": True,
            "by_priority": {n: 0 for n in NAMES.values()},
            "deferred_by_priority": {n: 0 for n in NAMES.values()},
            "overdraft": {"cancel": 0, "status": 0},
            "waited_s_max": {n: 0.0 for n in NAMES.values()},
            "fair_deferred": 0, "aged": 0})

    # ------------------------------------------------------------ lanes
    def lane(self, kind: str, market: Optional[str] = None) -> "_Lane":
        """Context: signed requests made by THIS thread inside it belong to
        `kind` ("cancel", "completion", "opening", "status") for `market`.
        A lane can only RAISE a request above its route's class."""
        return _Lane(self, _LANES.get(str(kind), STATUS), market)

    def _ctx(self) -> Tuple[Optional[int], Optional[str]]:
        return (getattr(self._tl, "lane", None),
                getattr(self._tl, "market", None))

    # ---------------------------------------------------------- fairness
    def _trim(self, now: float) -> None:
        u = self._used
        while u and now - u[0][0] > self.fair_window_s:
            u.popleft()

    def market_used(self, market: Optional[str],
                    prio: Optional[int] = None) -> int:
        """Tokens `market` used inside the fairness window (optionally of
        one class). Reporting and ordering only."""
        if market is None:
            return 0
        return sum(1 for _t, m, p in self._used
                   if m == market and (prio is None or p == prio))

    def _fair_share(self) -> float:
        mk = {m for _t, m, _p in self._used if m}
        mk |= {w["market"] for w in self._waiters.values() if w["market"]}
        n = max(1, len(mk))
        return max(self.fair_min_share,
                   self.rps * self.fair_window_s / n)

    # ----------------------------------------------------------- acquire
    def acquire(self, cls: str) -> None:
        self.acquire_route(cls, "", "")

    def acquire_route(self, cls: str, method: str, path: str) -> None:
        """`cls` is the plain budget's class (critical / normal / safety /
        research); the route (when given) and this thread's lane decide
        the priority. GovernedTransport calls this when it exists."""
        lane, market = self._ctx()
        if cls == "critical" and self.in_safety():
            # a cancel or an exact order / open-order read made INSIDE a
            # safety context (the audit's orphan cancel, a completion's
            # status read) stays what the plain budget makes it: sent,
            # never refused. It goes first and waits at most the cancel
            # cap -- it is NOT turned into a deferrable safety read.
            self._take(CANCEL, market, safety=False)
            return
        if cls == "safety" or self.in_safety():
            prio = CANCEL
        elif cls == "research":
            prio = RESEARCH
        elif method or path:
            prio = priority_of(method, path)
        else:
            prio = STATUS if cls == "critical" else OPENING
        if lane is not None and prio != RESEARCH:
            prio = min(prio, lane)
        self._take(prio, market, safety=(cls == "safety" or
                                         self.in_safety()))

    def _wait_cap(self, prio: int, safety: bool) -> float:
        if safety:
            cap = getattr(self._tl, "max_wait", None)
            return self.safety_wait_s if cap is None else \
                min(self.safety_wait_s, cap)
        return {CANCEL: self.cancel_wait_s, COMPLETION: self.normal_wait_s,
                OPENING: self.opening_wait_s, STATUS: self.status_wait_s,
                RESEARCH: 0.0}[prio]

    def _eff(self, w: Dict[str, Any], now: float) -> int:
        """Effective class of a waiting request: its own, moved up one
        class per age_step_s waited."""
        return max(CANCEL, w["prio"] - int((now - w["t0"]) /
                                           self.age_step_s))

    def _best(self, now: float) -> Optional[int]:
        if not self._waiters:
            return None
        return min(self._waiters, key=lambda k: (
            self._eff(self._waiters[k], now),
            0 if self._waiters[k]["prio"] == CANCEL else 1,
            self.market_used(self._waiters[k]["market"]),
            k))

    def _sent(self, prio: int, market: Optional[str], now: float,
              waited: float) -> None:
        name = NAMES[prio]
        self.stats["by_priority"][name] += 1
        self.stats["sent"]["critical" if prio in (CANCEL, STATUS) else
                           "research" if prio == RESEARCH else
                           "normal"] += 1
        if waited > self.stats["waited_s_max"][name]:
            self.stats["waited_s_max"][name] = round(waited, 3)
        self._used.append((now, market or "", prio))

    def _take(self, prio: int, market: Optional[str],
              safety: bool = False) -> None:
        t0 = self.clock()
        cap = self._wait_cap(prio, safety)
        never_refused = prio in (CANCEL, STATUS) and not safety
        with self._lock:
            self._refill()
            self._trim(t0)
            if prio == RESEARCH:
                if not self.cooling() and not self._waiters and \
                        self._tokens - 1 >= max(self.reserve * self.burst,
                                                self.cancel_reserve):
                    self._tokens -= 1
                    self._sent(prio, market, t0, 0.0)
                    return
                self.stats["deferred"]["research"] += 1
                self.stats["deferred_by_priority"]["research"] += 1
                raise BudgetDeferred("research request deferred "
                                     "(shared budget)")
            if prio == OPENING and market and \
                    self._tokens < self.burst / 2.0 and \
                    self.market_used(market) >= self._fair_share():
                # contended bucket and this market is over its share
                self.stats["fair_deferred"] += 1
                self.stats["deferred"]["normal"] += 1
                self.stats["deferred_by_priority"]["opening"] += 1
                raise BudgetDeferred("opening deferred (per-market "
                                     "fairness, shared budget)")
            self._seq += 1
            wid = self._seq
            self._waiters[wid] = {"prio": prio, "market": market, "t0": t0}
        try:
            while True:
                with self._lock:
                    now = self.clock()
                    self._refill()
                    self._trim(now)
                    w = self._waiters[wid]
                    eff = self._eff(w, now)
                    if eff < w.get("eff", w["prio"]):
                        self.stats["aged"] += 1
                    w["eff"] = eff
                    mine = self._best(now) == wid
                    cooling = self.cooling()
                    floor = 0.0 if eff == CANCEL else self.cancel_reserve
                    ok = mine and self._tokens - 1 >= floor and \
                        (not cooling or never_refused)
                    if ok:
                        self._tokens -= 1
                        if cooling:
                            self.stats["critical_in_cooldown"] += 1
                        self._sent(prio, market, now, now - t0)
                        return
                    if now - t0 >= cap:
                        if never_refused:
                            # sent anyway; the debt is repaid by everyone
                            self._tokens = max(-self.burst,
                                               self._tokens - 1)
                            self.stats["overdraft"][NAMES[prio]] += 1
                            self._sent(prio, market, now, now - t0)
                            return
                        name = NAMES[prio]
                        self.stats["deferred"][
                            "safety" if safety else "normal"] += 1
                        self.stats["deferred_by_priority"][name] += 1
                        raise BudgetDeferred(
                            "%s request deferred (shared budget%s)" % (
                                name, " / 429 cool-down" if cooling
                                else ""))
                    need = (1 + floor - self._tokens) / self.rps \
                        if self.rps > 0 else cap
                    wait = min(max(need, 0.01), 0.1, max(0.01,
                                                         cap - (now - t0)))
                self.sleep(wait)
        finally:
            with self._lock:
                self._waiters.pop(wid, None)

    def report(self) -> Dict[str, Any]:
        out = super().report()
        with self._lock:
            out["waiting"] = len(self._waiters)
            out["tokens"] = round(self._tokens, 2)
            out["label"] = ("priority token bucket: cancels and safety "
                            "reads, completions, openings, status; hard "
                            "for every class that can wait")
        return out



class _Lane:
    def __init__(self, budget: PriorityBudget, prio: int,
                 market: Optional[str]):
        self._b, self._p, self._m = budget, prio, market
        self._prev: Tuple[Optional[int], Optional[str]] = (None, None)

    def __enter__(self) -> "_Lane":
        tl = self._b._tl
        self._prev = (getattr(tl, "lane", None), getattr(tl, "market", None))
        tl.lane = self._p if self._prev[0] is None else \
            min(self._prev[0], self._p)
        tl.market = self._m if self._m is not None else self._prev[1]
        return self

    def __exit__(self, *exc: Any) -> None:
        self._b._tl.lane, self._b._tl.market = self._prev


class _Null:
    def __enter__(self) -> "_Null":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


def lane(transport: Any, kind: str, market: Optional[str] = None) -> Any:
    """`with lane(transport, "cancel", slug):` -- a no-op context unless
    the transport's budget is a PriorityBudget."""
    b = getattr(transport, "budget", None)
    fn = getattr(b, "lane", None)
    return fn(kind, market) if callable(fn) else _Null()


def enabled() -> bool:
    return os.getenv("PMUS_TWO_SIDED_REQ_SCHED", "0").strip() == "1"


def from_env() -> PriorityBudget:
    def f(name: str, default: str) -> float:
        try:
            return float(os.getenv(name, default))
        except ValueError:
            return float(default)
    return PriorityBudget(
        rps=f("PMUS_TWO_SIDED_SIGNED_RPS", "1.0"),
        burst=f("PMUS_TWO_SIDED_SIGNED_BURST", "4"),
        cooldown_s=f("PMUS_TWO_SIDED_429_COOLDOWN_S", "15"),
        reserve=f("PMUS_TWO_SIDED_RESEARCH_RESERVE", "0.5"),
        safety_wait_s=f("PMUS_TWO_SIDED_SAFETY_WAIT_S", "20"),
        cancel_wait_s=f("PMUS_REQ_SCHED_CANCEL_WAIT_S", "0.5"),
        status_wait_s=f("PMUS_REQ_SCHED_STATUS_WAIT_S", "5"),
        opening_wait_s=f("PMUS_REQ_SCHED_OPENING_WAIT_S", "0.5"),
        cancel_reserve=f("PMUS_REQ_SCHED_CANCEL_RESERVE", "1"),
        age_step_s=f("PMUS_REQ_SCHED_AGE_STEP_S", "2"),
        fair_window_s=f("PMUS_REQ_SCHED_FAIR_WINDOW_S", "60"),
        fair_min_share=f("PMUS_REQ_SCHED_FAIR_MIN_SHARE", "2"))
