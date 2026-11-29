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

RAISING THE RATE SAFELY (29 Nov 2026, all neutral unless set; the rate
itself stays PMUS_TWO_SIDED_SIGNED_RPS, default 1.0, an owner setting):
  * EMERGENCY BUCKET (PMUS_REQ_SCHED_EMERGENCY_RPS / _BURST): a second
    bucket only class 0 (cancels, safety reads) can draw from, refilled at
    its own rate. Openings, completions, status and research can never
    consume it, whatever the main rate is.
  * BACK-OFF ON ANY 429 (PMUS_REQ_SCHED_BACKOFF_RPS / _BACKOFF_S): after
    the cool-down the main bucket refills at no more than BACKOFF_RPS for
    BACKOFF_S; every further 429 restarts the clock. The emergency bucket
    is not slowed.
  * PER-ROUTE CAPS (PMUS_REQ_SCHED_ROUTE_CAPS="POST /v1/orders=1,GET
    /v1/order/:id=2"): a bucket per route family. A capped opening,
    completion or research request waits or is deferred; a cancel is never
    capped; a status read waits inside its cap up to its own bound.
  * SOURCE-IP BUDGET (PMUS_REQ_SCHED_IP_RPS / _IP_BURST / _IP_RESERVE): the
    venue limits per source IP, and the public gateway reads this bot
    makes leave from the same IP. Every signed request and every public
    read (note_public) draws from this bucket; openings and research are
    withheld while it is under its reserve. Cancels, status reads and
    public reads are never held by it.
  * CROSS-SERVICE STATE (set_shared; PMUS_REQ_SCHED_SHARED_URL): another
    service's 429 or a published cap for this lane slows the main bucket
    here too. With a URL configured, a missing or stale document means
    BACKOFF_RPS (fail closed to the slow rate), never the full one.

  * ADAPTIVE RATE (PMUS_REQ_SCHED_ADAPTIVE=1, default off; for a source
    address that may be shared with unknown tenants, where a 429 can be
    caused by traffic that is not ours and no fixed rate is known safe):
    every 429 -- at most once per cool-down -- HALVES the main bucket's
    ceiling (never below ADAPTIVE_FLOOR_RPS, default 0.25); every
    ADAPTIVE_RECOVER_S (default 300) without one raises it by
    ADAPTIVE_STEP_RPS (default 0.25) until it is back at the configured
    rate. The ceiling can only LOWER the rate; cancels and safety reads
    keep the emergency bucket and their overdraft exactly as before.

ATOMIC PLACEMENT (PMUS_REQ_SCHED_ATOMIC_PLACE=1; 29 Nov review finding).
A placement is a SEQUENCE of signed requests: the venue's preview, then the
order. Taken one token at a time, each needing the bucket above the cancel
reserve inside a 0.5 s wait, the preview usually got its token and the order
then missed: the order was deferred and the preview wasted (0.27 placements
a pass against 1.20 on the plain budget at four markets). `sequence(n, kind,
market)` takes all n tokens in ONE acquisition before the first request is
sent -- still above the cancel reserve, still behind cancels and safety
reads, completions ahead of openings, same fairness and cool-down rules --
or raises BudgetDeferred with nothing sent. The n placement requests made by
that thread inside the context then use the reserved tokens and cannot be
deferred; tokens not used (a preview the venue refused) are returned. It may
wait up to PMUS_REQ_SCHED_SEQUENCE_WAIT_S (default 2 s) for the tokens: one
bounded wait instead of two unbounded chances to waste a request.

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
                                     classify, route_family)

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
                 emergency_rps: float = 0.0, emergency_burst: float = 0.0,
                 backoff_rps: Optional[float] = None,
                 backoff_s: float = 900.0,
                 route_caps: Optional[Dict[str, float]] = None,
                 ip_rps: float = 0.0, ip_burst: float = 0.0,
                 ip_reserve: float = 0.2,
                 shared_required: bool = False,
                 shared_max_age_s: float = 30.0,
                 sequence_wait_s: float = 2.0,
                 adaptive: bool = False, adaptive_floor_rps: float = 0.25,
                 adaptive_recover_s: float = 300.0,
                 adaptive_step_rps: float = 0.25,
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
        # ---- raising the rate safely (all neutral by default)
        self.emergency_rps = max(0.0, float(emergency_rps))
        self.emergency_burst = max(0.0, float(emergency_burst)) or (
            4.0 if self.emergency_rps > 0 else 0.0)
        self._etok = self.emergency_burst
        self.backoff_rps = None if backoff_rps is None else \
            max(0.01, float(backoff_rps))
        self.backoff_s = float(backoff_s)
        self._slow_until = 0.0
        self.adaptive = bool(adaptive)
        self.adaptive_floor_rps = max(0.01, float(adaptive_floor_rps))
        self.adaptive_recover_s = max(1.0, float(adaptive_recover_s))
        self.adaptive_step_rps = max(0.01, float(adaptive_step_rps))
        self._ceil: Optional[float] = None      # None = configured rate
        self._ceil_t = -1e18                    # last cut or last step up
        self._cut_t = -1e18
        self.route_caps = {str(k): float(v)
                           for k, v in (route_caps or {}).items() if v > 0}
        self._rtok: Dict[str, float] = {
            k: max(1.0, 2.0 * v) for k, v in self.route_caps.items()}
        self.ip_rps = max(0.0, float(ip_rps))
        self.ip_burst = max(0.0, float(ip_burst)) or (
            2.0 * self.ip_rps if self.ip_rps > 0 else 0.0)
        self.ip_reserve = max(0.0, min(1.0, float(ip_reserve)))
        self._iptok = self.ip_burst
        self.shared_required = bool(shared_required)
        self.shared_max_age_s = float(shared_max_age_s)
        self._shared: Optional[Dict[str, Any]] = None
        self.sequence_wait_s = float(sequence_wait_s)
        self._seq = 0
        self._waiters: Dict[int, Dict[str, Any]] = {}
        self._used: Deque[Tuple[float, str, int]] = deque()
        self.stats.update({
            "scheduler": True,
            "by_priority": {n: 0 for n in NAMES.values()},
            "deferred_by_priority": {n: 0 for n in NAMES.values()},
            "overdraft": {"cancel": 0, "status": 0},
            "waited_s_max": {n: 0.0 for n in NAMES.values()},
            "fair_deferred": 0, "aged": 0,
            "sequences": 0, "sequence_deferred": 0, "sequence_tokens": 0,
            "sequence_returned": 0,
            "emergency_used": 0, "backoffs": 0, "route_capped": {},
            "adaptive_cuts": 0, "adaptive_steps_up": 0,
            "ip_public": 0, "ip_withheld": 0, "shared_slow": 0})

    # ------------------------------------------------- rate and buckets
    def slow(self) -> Optional[str]:
        """Why the main bucket refills at the back-off rate, or None."""
        now = self.clock()
        if self.backoff_rps is not None and now < self._slow_until:
            return "http_429"
        sh = self._shared
        if self.shared_required:
            if sh is None or now - float(sh.get("t", -1e18)) > \
                    self.shared_max_age_s:
                return "shared_state_stale"
        if sh is not None and now - float(sh.get("t", -1e18)) <= \
                self.shared_max_age_s and sh.get("cooling"):
            return "shared_429"
        return None

    def ceiling(self) -> Optional[float]:
        """The adaptive ceiling right now (None = the configured rate),
        after any step up that has come due."""
        if self._ceil is None:
            return None
        now = self.clock()
        while self._ceil is not None and \
                now - self._ceil_t >= self.adaptive_recover_s:
            self._ceil_t += self.adaptive_recover_s
            self._ceil += self.adaptive_step_rps
            self.stats["adaptive_steps_up"] += 1
            if self._ceil >= self.rps - 1e-9:
                self._ceil = None
        return self._ceil

    def rate(self) -> float:
        """The main bucket's refill rate right now."""
        r = self.rps
        c = self.ceiling()
        if c is not None:
            r = min(r, c)
        why = self.slow()
        if why is not None:
            r = min(r, self.backoff_rps if self.backoff_rps is not None
                    else 1.0)
        sh = self._shared
        if sh is not None and sh.get("rps_cap") is not None and \
                self.clock() - float(sh.get("t", -1e18)) <= \
                self.shared_max_age_s:
            r = min(r, max(0.01, float(sh["rps_cap"])))
        return r

    def _refill(self) -> None:
        now = self.clock()
        dt = now - self._last
        self._tokens = min(self.burst, self._tokens + dt * self.rate())
        if self.emergency_rps > 0:
            self._etok = min(self.emergency_burst,
                             self._etok + dt * self.emergency_rps)
        for k, v in self.route_caps.items():
            self._rtok[k] = min(max(1.0, 2.0 * v), self._rtok[k] + dt * v)
        if self.ip_rps > 0:
            self._iptok = min(self.ip_burst, self._iptok + dt * self.ip_rps)
        self._last = now

    def note_429(self) -> None:
        if self.adaptive:
            with self._lock:
                self._refill()                 # settle at the old rate
                now = self.clock()
                if now - self._cut_t >= self.cooldown_s:
                    cur = self.ceiling()
                    cur = self.rps if cur is None else cur
                    new = max(min(self.adaptive_floor_rps, self.rps),
                              cur / 2.0)
                    if new < self.rps:
                        self._ceil = new
                        self.stats["adaptive_cuts"] += 1
                    self._cut_t = now
                self._ceil_t = now             # the quiet period restarts
                self._tokens = min(self._tokens, 1.0)
        super().note_429()
        if self.backoff_rps is not None:
            with self._lock:
                if self.clock() >= self._slow_until:
                    self.stats["backoffs"] += 1
                self._slow_until = self.clock() + self.cooldown_s + \
                    self.backoff_s
                # what was saved up at the fast rate is not spent after a
                # refusal
                self._tokens = min(self._tokens, 1.0)

    def note_public(self, n: int = 1) -> None:
        """A public (keyless) gateway read left from the same source IP.
        Never blocked; it only draws the IP bucket down."""
        if self.ip_rps <= 0:
            return
        with self._lock:
            self._refill()
            self._iptok = max(-self.ip_burst, self._iptok - n)
            self.stats["ip_public"] += n

    def set_shared(self, state: Optional[Dict[str, Any]]) -> None:
        """Cross-service state: {"cooling": bool, "rps_cap": float | None}.
        Stamped here with this process's clock. None = unreadable."""
        with self._lock:
            self._shared = None if state is None else dict(
                state, t=self.clock())

    def _ip_ok(self, prio: int) -> bool:
        # only openings and research are withheld by the source-IP
        # bucket: a completion reduces risk and is never held by it
        if self.ip_rps <= 0 or prio in (CANCEL, COMPLETION, STATUS):
            return True
        return self._iptok - 1 >= self.ip_reserve * self.ip_burst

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
        if getattr(self._tl, "seq_left", 0) > 0 and \
                str(method).upper() == "POST" and _PLACE_RX.match(
                    str(path).split("?", 1)[0]):
            # a placement request inside sequence(): its token was taken
            # with the rest of the sequence; it cannot be deferred now
            with self._lock:
                self._tl.seq_left -= 1
                self._sent(getattr(self._tl, "seq_prio", OPENING), market,
                           self.clock(), 0.0)
            return
        if cls == "critical" and self.in_safety():
            # a cancel or an exact order / open-order read made INSIDE a
            # safety context (the audit's orphan cancel, a completion's
            # status read) stays what the plain budget makes it: sent,
            # never refused. It goes first and waits at most the cancel
            # cap -- it is NOT turned into a deferrable safety read.
            self._take(CANCEL, market, safety=False, own_cancel=True)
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
        fam = route_family(method, path) if (method or path) else None
        self._take(prio, market, safety=(cls == "safety" or
                                         self.in_safety()),
                   route=fam if fam in self.route_caps else None,
                   # the emergency bucket is for cancels and safety READS:
                   # an order placement raised to class 0 (a completion in
                   # the safety class, or inside a cancel lane) is served
                   # first from the MAIN bucket but never draws the reserve
                   own_cancel=(prio == CANCEL and not _PLACE_RX.match(
                       str(path).split("?", 1)[0])))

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
        if self.ip_rps > 0:
            self._iptok = max(-self.ip_burst, self._iptok - 1)
        self.stats["by_priority"][name] += 1
        self.stats["sent"]["critical" if prio in (CANCEL, STATUS) else
                           "research" if prio == RESEARCH else
                           "normal"] += 1
        if waited > self.stats["waited_s_max"][name]:
            self.stats["waited_s_max"][name] = round(waited, 3)
        self._used.append((now, market or "", prio))

    def sequence(self, n: int, kind: str = "opening",
                 market: Optional[str] = None) -> "_Sequence":
        """Context: reserve the n tokens of one placement (preview + order,
        or the order alone) in a single acquisition; see the module text.
        Raises BudgetDeferred on entry -- before anything is sent -- when
        they cannot be had inside sequence_wait_s."""
        return _Sequence(self, max(1, int(n)),
                         _LANES.get(str(kind), OPENING), market)

    def _take(self, prio: int, market: Optional[str],
              safety: bool = False, route: Optional[str] = None,
              own_cancel: bool = False, n: int = 1,
              seq: bool = False) -> None:
        t0 = self.clock()
        cap = self._wait_cap(prio, safety)
        if seq:
            # an opening waits its own bound; a completion never less than
            # it would have waited request by request
            cap = self.sequence_wait_s if prio == OPENING else \
                max(cap, self.sequence_wait_s)
        never_refused = prio in (CANCEL, STATUS) and not safety
        with self._lock:
            self._refill()
            self._trim(t0)
            if own_cancel and self._etok >= 1 and not (
                    safety and self.cooling()):
                # the reserved bucket: nothing but class 0 ever draws it
                self._etok -= 1
                self.stats["emergency_used"] += 1
                if self.cooling():
                    self.stats["critical_in_cooldown"] += 1
                self._sent(prio, market, t0, 0.0)
                return
            if prio == RESEARCH:
                if not self.cooling() and not self._waiters and \
                        self._tokens - 1 >= max(self.reserve * self.burst,
                                                self.cancel_reserve) and \
                        self._ip_ok(prio) and (
                            route is None or self._rtok[route] >= 1):
                    self._tokens -= 1
                    if route is not None:
                        self._rtok[route] -= 1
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
                    if own_cancel and self._etok >= 1 and \
                            (not cooling or never_refused):
                        self._etok -= 1
                        self.stats["emergency_used"] += 1
                        if cooling:
                            self.stats["critical_in_cooldown"] += 1
                        self._sent(prio, market, now, now - t0)
                        return
                    r_ok = route is None or prio == CANCEL or \
                        self._rtok[route] >= 1
                    i_ok = self._ip_ok(prio)
                    if mine and not r_ok and not w.get("rc"):
                        w["rc"] = True
                        self.stats["route_capped"][route] = \
                            self.stats["route_capped"].get(route, 0) + 1
                    if mine and not i_ok and not w.get("ic"):
                        w["ic"] = True
                        self.stats["ip_withheld"] += 1
                    if seq and self.ip_rps > 0 and prio == OPENING:
                        i_ok = self._iptok - n >= \
                            self.ip_reserve * self.ip_burst
                    ok = mine and self._tokens - n >= floor and \
                        (not cooling or never_refused) and r_ok and i_ok
                    if ok:
                        self._tokens -= n
                        if seq:
                            # counted request by request as they are sent
                            self.stats["sequences"] += 1
                            self.stats["sequence_tokens"] += n
                            name = NAMES[prio]
                            if now - t0 > self.stats["waited_s_max"][name]:
                                self.stats["waited_s_max"][name] = \
                                    round(now - t0, 3)
                            return
                        if route is not None and prio != CANCEL:
                            self._rtok[route] -= 1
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
                        if seq:
                            self.stats["sequence_deferred"] += 1
                        raise BudgetDeferred(
                            "%s request deferred (shared budget%s)" % (
                                name, " / 429 cool-down" if cooling
                                else ""))
                    need = (n + floor - self._tokens) / self.rps \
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
            out["rate_now"] = self.rate()
            out["slow"] = self.slow()
            if self.adaptive:
                out["adaptive_ceiling_rps"] = self.ceiling()
            if self.emergency_rps > 0:
                out["emergency_tokens"] = round(self._etok, 2)
            if self.ip_rps > 0:
                out["ip_tokens"] = round(self._iptok, 2)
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


class _Sequence:
    """See PriorityBudget.sequence. Also a lane of its kind."""

    def __init__(self, budget: PriorityBudget, n: int, prio: int,
                 market: Optional[str]):
        self._b, self._n, self._p, self._m = budget, n, prio, market
        self._lane = _Lane(budget, prio, market)
        self._prev = (0, None)

    def __enter__(self) -> "_Sequence":
        b, tl = self._b, self._b._tl
        if getattr(tl, "seq_left", 0) > 0:
            self._n = 0                    # nested: the outer one holds it
            self._lane.__enter__()
            return self
        # refused here = nothing was sent
        b._take(self._p, self._m, n=self._n, seq=True)
        self._prev = (getattr(tl, "seq_left", 0),
                      getattr(tl, "seq_prio", None))
        tl.seq_left, tl.seq_prio = self._n, self._p
        self._lane.__enter__()
        return self

    def __exit__(self, *exc: Any) -> None:
        b, tl = self._b, self._b._tl
        self._lane.__exit__(*exc)
        if self._n == 0:
            return
        left = getattr(tl, "seq_left", 0)
        tl.seq_left, tl.seq_prio = self._prev
        if left > 0:
            with b._lock:                  # unused tokens go back
                b._tokens = min(b.burst, b._tokens + left)
                b.stats["sequence_returned"] += left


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


def atomic_place() -> bool:
    return os.getenv("PMUS_REQ_SCHED_ATOMIC_PLACE", "0").strip() == "1"


def placement(transport: Any, kind: str, market: Optional[str] = None,
              n: int = 2) -> Any:
    """Context for ONE placement of n signed requests. With a
    PriorityBudget and PMUS_REQ_SCHED_ATOMIC_PLACE=1 the n tokens are
    reserved at once (BudgetDeferred before anything is sent if they
    cannot be); otherwise exactly `lane(transport, kind, market)`."""
    b = getattr(transport, "budget", None)
    fn = getattr(b, "sequence", None)
    if callable(fn) and atomic_place():
        return fn(n, kind, market)
    return lane(transport, kind, market)


def enabled() -> bool:
    return os.getenv("PMUS_TWO_SIDED_REQ_SCHED", "0").strip() == "1"


def parse_route_caps(text: str) -> Dict[str, float]:
    """"POST /v1/orders=1,GET /v1/order/:id=2" -> {family: rps}. Anything
    unreadable is dropped (no cap), never guessed."""
    out: Dict[str, float] = {}
    for part in str(text or "").split(","):
        if "=" not in part:
            continue
        k, v = part.rsplit("=", 1)
        try:
            if float(v) > 0 and k.strip():
                out[k.strip()] = float(v)
        except ValueError:
            continue
    return out


def shared_state(doc: Any, lane: str = "sports",
                 now_utc: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The cross-service document -> set_shared()'s argument, or None when
    it cannot be read. Shape: {"cooling_until_utc": epoch | null,
    "rps_cap": {lane: rps}}. A 429 reported by ANY service is one for
    all: the venue counts per source IP."""
    try:
        if not isinstance(doc, dict):
            return None
        now = time.time() if now_utc is None else now_utc
        cu = doc.get("cooling_until_utc")
        cap = (doc.get("rps_cap") or {}).get(lane)
        return {"cooling": cu is not None and float(cu) > now,
                "rps_cap": None if cap is None else float(cap)}
    except Exception:                                     # noqa: BLE001
        return None


def start_shared_reader(budget: PriorityBudget, url: str,
                        fetch: Optional[Callable[[str], Any]] = None,
                        every_s: float = 5.0, lane: str = "sports") -> Any:
    """Background reader of the cross-service document (read-only GET).
    An unreadable document is passed on as None: with shared_required the
    main bucket then runs at the back-off rate."""
    if fetch is None:
        from src import l5_account_risk as AR
        fetch = AR.fetch_json

    def loop() -> None:                                   # pragma: no cover
        while True:
            try:
                budget.set_shared(shared_state(fetch(url), lane))
            except Exception:                             # noqa: BLE001
                budget.set_shared(None)
            time.sleep(every_s)
    t = threading.Thread(target=loop, name="pmus-req-shared", daemon=True)
    t.start()
    return t


def from_env() -> PriorityBudget:
    def f(name: str, default: str) -> float:
        try:
            return float(os.getenv(name, default))
        except ValueError:
            return float(default)
    _bo = os.getenv("PMUS_REQ_SCHED_BACKOFF_RPS", "").strip()
    return PriorityBudget(
        emergency_rps=f("PMUS_REQ_SCHED_EMERGENCY_RPS", "0"),
        emergency_burst=f("PMUS_REQ_SCHED_EMERGENCY_BURST", "0"),
        backoff_rps=float(_bo) if _bo else None,
        backoff_s=f("PMUS_REQ_SCHED_BACKOFF_S", "900"),
        route_caps=parse_route_caps(os.getenv("PMUS_REQ_SCHED_ROUTE_CAPS",
                                              "")),
        ip_rps=f("PMUS_REQ_SCHED_IP_RPS", "0"),
        ip_burst=f("PMUS_REQ_SCHED_IP_BURST", "0"),
        ip_reserve=f("PMUS_REQ_SCHED_IP_RESERVE", "0.2"),
        shared_required=bool(os.getenv("PMUS_REQ_SCHED_SHARED_URL",
                                       "").strip()),
        shared_max_age_s=f("PMUS_REQ_SCHED_SHARED_MAX_AGE_S", "30"),
        sequence_wait_s=f("PMUS_REQ_SCHED_SEQUENCE_WAIT_S", "2"),
        adaptive=os.getenv("PMUS_REQ_SCHED_ADAPTIVE", "0") == "1",
        adaptive_floor_rps=f("PMUS_REQ_SCHED_ADAPTIVE_FLOOR_RPS", "0.25"),
        adaptive_recover_s=f("PMUS_REQ_SCHED_ADAPTIVE_RECOVER_S", "300"),
        adaptive_step_rps=f("PMUS_REQ_SCHED_ADAPTIVE_STEP_RPS", "0.25"),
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
