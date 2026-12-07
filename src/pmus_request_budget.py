"""One request budget for every SIGNED venue call the sports bot makes.

2026-11-21 rate-limit audit: one venue API key is shared by several services;
the sports bot got ~3 HTTP 429/min on its account read while its own
research threads (combo study, combo maker RFQ polls) spent the same budget.
This governor sits in front of the signed transport and orders the bot's
calls by what they protect:

  critical  cancels and exact order-status reads (POST .../cancel,
            GET /v1/order/{id}). Never delayed, never refused, even in a
            429 cool-down: cancellation and fill truth come first.
  normal    order placement, account / open-orders / positions reads
            (reconciliation). Wait for budget (bounded), and through a 429
            cool-down; refused with BudgetDeferred if still none.
  safety    account audit, inventory reconciliation and the reward read,
            marked by the caller with `budget.safety()`. LIVE 2026-11-23:
            both hourly audits of a campaign were refused because quote
            traffic had spent the bucket, so the bot ran 1 h 45 min with no
            account audit. A safety read waits longer (SAFETY_WAIT_S) and,
            while one is waiting, order placement and other normal reads
            stand aside: the next token goes to the safety read. Cancels
            and order-status reads are still never delayed.
  research  everything else (RFQs, incentives, activity, history). Only
            from spare budget -- never below RESERVE of the bucket, never in
            a cool-down -- and refused at once rather than queued.

A 429 from any call starts a cool-down. Counters are published in the
heartbeat (`venue_requests`), like l5-pmus-live's governor. Pure apart from
the clock/sleep it is given; it places and cancels nothing itself.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, Optional, Tuple

_ORDER_STATUS = re.compile(r"^/v1/order/[^/]+$")
_CANCEL = re.compile(r"^/v1/order/[^/]+/cancel$|^/v1/orders/open/cancel$")
_NORMAL_PREFIXES = ("/v1/orders", "/v1/order/preview", "/v1/portfolio",
                    "/v1/account", "/v1/market/")


class BudgetDeferred(Exception):
    """Refused by the shared budget (not sent to the venue)."""


def classify(method: str, path: str) -> str:
    p = str(path).split("?", 1)[0]
    m = str(method).upper()
    if m == "POST" and _CANCEL.match(p):
        return "critical"
    if m == "GET" and _ORDER_STATUS.match(p):
        return "critical"
    if p.startswith(_NORMAL_PREFIXES):
        return "normal"
    return "research"


_ROUTE_RULES = (
    (re.compile(r"^/v1/order/[^/]+/cancel$"), "/v1/order/:id/cancel"),
    (re.compile(r"^/v1/order/preview$"), "/v1/order/preview"),
    (re.compile(r"^/v1/order/[^/]+$"), "/v1/order/:id"),
    (re.compile(r"^/v1/markets/[^/]+/(bbo|book)$"), r"/v1/markets/:slug/\1"),
    (re.compile(r"^/v1/market/slug/[^/]+$"), "/v1/market/slug/:slug"),
    (re.compile(r"^/v1/rfqs/[^/]+/quotes/[^/]+/confirm$"),
     "/v1/rfqs/:id/quotes/:id/confirm"),
    (re.compile(r"^/v1/rfqs/[^/]+/quotes/[^/]+$"), "/v1/rfqs/:id/quotes/:id"),
)
ROUTE_FAMILIES_MAX = 64


def route_family(method: str, path: str) -> str:
    """"GET /v1/order/:id": the request's route with ids, slugs and the
    query removed, so a counter per route stays small. Reporting only."""
    p = str(path).split("?", 1)[0].rstrip("/") or "/"
    for rx, rep in _ROUTE_RULES:
        if rx.match(p):
            p = rx.sub(rep, p)
            break
    return "%s %s" % (str(method).upper(), p)


def count_route(table: Dict[str, int], key: str) -> None:
    """Bounded counter: an unexpected flood of distinct routes lands in
    "other" instead of growing the heartbeat."""
    if key not in table and len(table) >= ROUTE_FAMILIES_MAX:
        key = "other"
    table[key] = table.get(key, 0) + 1


def _is_429(exc: BaseException) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status", None)
    return code == 429 or "429" in str(exc)


class RequestBudget:
    def __init__(self, rps: float = 1.0, burst: float = 4.0,
                 cooldown_s: float = 15.0, reserve: float = 0.5,
                 normal_wait_s: float = 3.0, safety_wait_s: float = 20.0,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rps, self.burst = float(rps), float(burst)
        self.cooldown_s, self.reserve = float(cooldown_s), float(reserve)
        self.normal_wait_s = float(normal_wait_s)
        self.safety_wait_s = float(safety_wait_s)
        self._safety_waiting = 0
        self._tl = threading.local()
        self.clock, self.sleep = clock, sleep
        self._tokens = self.burst
        self._last = clock()
        self._cool_until = 0.0
        self._lock = threading.Lock()
        self.stats = {"sent": {"critical": 0, "safety": 0, "normal": 0,
                               "research": 0},
                      "deferred": {"safety": 0, "normal": 0, "research": 0},
                      "http_429": 0, "cooldowns": 0, "critical_in_cooldown": 0,
                      # REPORTING ONLY (2026-11-28 request audit): what was
                      # handed to the venue, deferred, and answered 429, per
                      # route family. Nothing reads these to decide anything.
                      "by_route": {}, "deferred_by_route": {},
                      "http_429_by_route": {}}
        self._t0 = clock()

    def _refill(self) -> None:
        now = self.clock()
        self._tokens = min(self.burst,
                           self._tokens + (now - self._last) * self.rps)
        self._last = now

    def cooling(self) -> bool:
        return self.clock() < self._cool_until

    def safety(self, max_wait_s: Optional[float] = None) -> "_Safety":
        """Context: signed requests made by THIS thread inside it are
        safety reads (see the module text). Re-entrant. `max_wait_s` caps
        how long a request inside it may wait (default safety_wait_s): a
        caller on the trading loop uses it so a cool-down cannot hold the
        loop (and the cancels it issues) longer than a normal request."""
        return _Safety(self, max_wait_s)

    def in_safety(self) -> bool:
        return getattr(self._tl, "depth", 0) > 0

    def _acquire_safety(self) -> None:
        cap = getattr(self._tl, "max_wait", None)
        deadline = self.clock() + (self.safety_wait_s if cap is None
                                   else min(self.safety_wait_s, cap))
        with self._lock:
            self._safety_waiting += 1
        try:
            while True:
                with self._lock:
                    self._refill()
                    if not self.cooling() and self._tokens >= 1:
                        self._tokens -= 1
                        self.stats["sent"]["safety"] += 1
                        return
                    wait = max(self._cool_until - self.clock(),
                               (1 - self._tokens) / self.rps
                               if self.rps > 0 else self.safety_wait_s)
                if self.clock() + min(wait, 0.5) > deadline:
                    with self._lock:
                        self.stats["deferred"]["safety"] += 1
                    raise BudgetDeferred("safety request deferred "
                                         "(shared budget / 429 cool-down)")
                self.sleep(min(max(wait, 0.05), 0.5))
        finally:
            with self._lock:
                self._safety_waiting -= 1

    def acquire(self, cls: str) -> None:
        if cls == "safety":
            return self._acquire_safety()
        deadline = self.clock() + self.normal_wait_s
        while True:
            with self._lock:
                self._refill()
                if cls == "critical":
                    if self.cooling():
                        self.stats["critical_in_cooldown"] += 1
                    # always sent; may run the bucket into deficit so the
                    # other classes yield to it
                    self._tokens = max(-self.burst, self._tokens - 1)
                    self.stats["sent"]["critical"] += 1
                    return
                if cls == "research":
                    if not self.cooling() and self._safety_waiting == 0 \
                            and self._tokens - 1 >= self.reserve * self.burst:
                        self._tokens -= 1
                        self.stats["sent"]["research"] += 1
                        return
                    self.stats["deferred"]["research"] += 1
                    raise BudgetDeferred("research request deferred "
                                         "(shared budget)")
                if not self.cooling() and self._tokens >= 1 and \
                        self._safety_waiting == 0:
                    self._tokens -= 1
                    self.stats["sent"]["normal"] += 1
                    return
                wait = max(self._cool_until - self.clock(),
                           (1 - self._tokens) / self.rps if self.rps > 0
                           else self.normal_wait_s)
            if self.clock() + min(wait, 0.5) > deadline:
                with self._lock:
                    self.stats["deferred"]["normal"] += 1
                raise BudgetDeferred("normal request deferred "
                                     "(shared budget / 429 cool-down)")
            self.sleep(min(max(wait, 0.05), 0.5))

    def note_route(self, table: str, method: str, path: str) -> None:
        """Count one request in a per-route table. Never raises."""
        try:
            key = route_family(method, path)
            with self._lock:
                count_route(self.stats[table], key)
        except Exception:                                 # noqa: BLE001
            pass

    def note_429(self) -> None:
        with self._lock:
            self.stats["http_429"] += 1
            if not self.cooling():
                self.stats["cooldowns"] += 1
            self._cool_until = self.clock() + self.cooldown_s

    def report(self) -> Dict[str, Any]:
        with self._lock:
            up = max(1e-9, self.clock() - self._t0)
            sent = sum(self.stats["sent"].values())
            return {"rps_budget": self.rps, "sent_rps": round(sent / up, 3),
                    "cooling": self.cooling(),
                    **{k: (dict(v) if isinstance(v, dict) else v)
                       for k, v in self.stats.items()},
                    "label": "shared signed-request budget: cancels and "
                             "order-status first, research only from spare"}


class _Safety:
    def __init__(self, budget: "RequestBudget",
                 max_wait_s: Optional[float] = None):
        self._b = budget
        self._cap = max_wait_s
        self._prev = None

    def __enter__(self) -> "_Safety":
        self._b._tl.depth = getattr(self._b._tl, "depth", 0) + 1
        self._prev = getattr(self._b._tl, "max_wait", None)
        if self._cap is not None:
            self._b._tl.max_wait = self._cap if self._prev is None \
                else min(self._prev, self._cap)
        return self

    def __exit__(self, *exc: Any) -> None:
        self._b._tl.depth = max(0, getattr(self._b._tl, "depth", 1) - 1)
        self._b._tl.max_wait = self._prev


class SafetyTransport:
    """A transport whose own requests are safety reads. Only the request
    itself is marked: whatever a caller runs between requests (the audit's
    order-management pass) keeps its ordinary class."""

    def __init__(self, t: Any):
        self._t = t

    def request(self, *a: Any, **k: Any) -> Any:
        b = getattr(self._t, "budget", None)
        if b is None:
            return self._t.request(*a, **k)
        with b.safety():
            return self._t.request(*a, **k)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._t, name)


class GovernedTransport:
    """Wraps the signed transport; every request goes through the budget."""

    def __init__(self, inner: Any, budget: RequestBudget):
        self._inner, self.budget = inner, budget

    def request(self, method: str, path: str, *a: Any, **kw: Any) -> Any:
        base = kw.get("base", a[1] if len(a) > 1 else None)
        if base is not None and "gateway" in str(base):
            # public, unsigned gateway reads are not on the key's budget
            return self._inner.request(method, path, *a, **kw)
        # a caller may raise ONE read to "critical" (never to anything
        # lower): the open-order list that replaces per-order status polls
        want = kw.pop("budget_class", None)
        cls = "critical" if want == "critical" else classify(method, path)
        if cls != "critical" and self.budget.in_safety():
            cls = "safety"
        note = getattr(self.budget, "note_route", None)
        try:
            # a scheduler that orders requests by route
            # (pmus_request_scheduler.PriorityBudget) is told the route;
            # the plain budget has no such method and is called as before
            by_route = getattr(self.budget, "acquire_route", None)
            if by_route is not None:
                by_route(cls, method, path)
            else:
                self.budget.acquire(cls)
        except BudgetDeferred:
            if note is not None:
                note("deferred_by_route", method, path)
            raise
        if note is not None:
            note("by_route", method, path)
        try:
            return self._inner.request(method, path, *a, **kw)
        except Exception as exc:                          # noqa: BLE001
            if _is_429(exc):
                self.budget.note_429()
                if note is not None:
                    note("http_429_by_route", method, path)
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def from_env() -> RequestBudget:
    def f(name: str, default: str) -> float:
        try:
            return float(os.getenv(name, default))
        except ValueError:
            return float(default)
    return RequestBudget(rps=f("PMUS_TWO_SIDED_SIGNED_RPS", "1.0"),
                         burst=f("PMUS_TWO_SIDED_SIGNED_BURST", "4"),
                         cooldown_s=f("PMUS_TWO_SIDED_429_COOLDOWN_S", "15"),
                         reserve=f("PMUS_TWO_SIDED_RESEARCH_RESERVE", "0.5"),
                         safety_wait_s=f("PMUS_TWO_SIDED_SAFETY_WAIT_S",
                                         "20"))


# ======================================================================
# PMUS_RC5_BUDGET_V2 (RC5.3): the PUBLIC keyless read budget
# ======================================================================
#
# PMUS_RC5_BUDGET_V2: a real budget over the PUBLIC keyless gateway reads.
#
# READ PACING AND REPORTING ONLY. Nothing here can place, cancel, size or
# gate an order; it only answers "may this public read be sent now?" for
# reads that are safe to postpone, and counts everything that is sent.
#
# Why (LIVE 2026-12-07, RC5.2, 14 min): the RC5.2 bucket let every
# "tracked" read through unconditionally AND debited it, so ~2.6 req/s of
# gateway BBO polls for flat markets without a socket book pinned the bucket
# at its negative floor; the deferrable classes (priced seats, spec reads)
# then never saw a token, and the qualifier lost its spec (`no_spec`).
#
# Classes
#   held        a market with a position or an open order (working / held
#               inventory, settlement). NEVER deferred, never paced; counted.
#   unclassified no classifier installed / it failed: treated as held.
#   background  direct gateway reads that have no deferral point (events,
#               incentives, price history, the qualifier's book read,
#               settlement / audit lookups). Never deferred; counted, and the
#               pacing of everything below shrinks to make room for them.
#   seat        a seated market that can be priced, or a flat selected one.
#   priced      an in-scope candidate with a fair tier >= 1, not seated.
#   discovery   everything else.
#   study       the paper / measurement threads' own polls (the cross-venue
#               paper scorer polls one /bbo every 0.35 s, ~2.6 req/s, on a
#               thread of its own): at most study_share x W, after every
#               reservation above.
#
# Budget (trailing window, default 60 s; allowance W = rps x window)
#   * a deferrable read is sent only while fewer than W reads of ANY class
#     were sent in the window, so the rolling rate stays <= rps and any
#     excess is exactly the never-deferred classes;
#   * reserved fractions: spec reads of seat / priced markets own
#     spec_share x W (others cannot take what is unused of it), seat /
#     priced bbo + book reads own seat_share x W against discovery,
#     discovery owns disc_floor x W while it is asking and never exceeds
#     disc_share x W;
#   * headroom: deferrable reads stop `headroom` reads short of W, where
#     headroom = the largest number of never-deferred (or forced) reads seen
#     in any 5 s of the window (+1, at least 2), so a burst of background
#     reads lands inside the allowance instead of on top of it;
#   * a small token bucket (burst) smooths deferrable reads; never-deferred
#     reads draw from it but it never goes below zero;
#   * gateway BBO polls that replace a missing socket book are paced per
#     market: interval = max(base_s, n_fallback_markets / available_rps),
#     available_rps = fallback_share x (rps - rolling rate of the reads
#     that cannot wait (never-deferred + spec) - unused spec reserve -
#     headroom); discovery markets wait twice as long (and count half).
#     Book reads that can wait take what the paced polls' plan leaves.

HELD = "held"
UNCLASSIFIED = "unclassified"
BACKGROUND = "background"
SEAT = "seat"
PRICED = "priced"
DISCOVERY = "discovery"
STUDY = "study"
NEVER_DEFERRED = (HELD, UNCLASSIFIED, BACKGROUND)
DEFERRABLE = (SEAT, PRICED, DISCOVERY, STUDY)

_TABLE_MAX = 32


def _bump(table: Dict[str, int], key: str, n: int = 1) -> None:
    if key not in table and len(table) >= _TABLE_MAX:
        key = "other"
    table[key] = table.get(key, 0) + n


class PublicBudget:
    """Thread-safe. `clock` is monotonic seconds (injected in tests)."""

    def __init__(self, rps: float, burst: float = 0.0, *,
                 window_s: float = 60.0, spec_share: float = 0.15,
                 seat_share: float = 0.50, disc_share: float = 0.15,
                 base_s: float = 5.0, max_s: float = 120.0,
                 fallback_share: float = 0.8, disc_floor: float = 0.05,
                 study_share: float = 0.2,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.rps = max(0.0, float(rps))
        self.window_s = max(1.0, float(window_s))
        # one loop pass asks for every seat at once: the burst must hold a
        # pass, or the markets stepped last are never polled
        self.cap = float(burst) if burst and burst > 0 else \
            max(8.0, 6.0 * self.rps)
        self.spec_share = min(1.0, max(0.0, float(spec_share)))
        self.seat_share = min(1.0, max(0.0, float(seat_share)))
        self.disc_share = min(1.0, max(0.0, float(disc_share)))
        self.base_s = max(0.0, float(base_s))
        self.max_s = max(self.base_s, float(max_s))
        self.fallback_share = min(1.0, max(0.05, float(fallback_share)))
        self.disc_floor = min(self.disc_share, max(0.0, float(disc_floor)))
        self.study_share = min(1.0, max(0.0, float(study_share)))
        self._disc_ask = -1e18              # last discovery ask
        self.clock = clock
        self._lock = threading.Lock()
        self._t0 = clock()
        self._tok = self.cap
        self._tok_t = self._t0
        # (t, route, class, kind, slug, fallback)
        self._sent: Deque[Tuple[float, str, str, str, Optional[str],
                                bool]] = deque()
        self._n: Dict[Any, int] = {}        # window counters
        # slug -> (last fallback ask, weight: discovery counts half)
        self._fb_ask: Dict[str, Tuple[float, float]] = {}
        self._fb_sent: Dict[str, float] = {}    # slug -> last fallback sent
        self.total_by_class: Dict[str, int] = {}
        self.deferred_by_route: Dict[str, int] = {}
        self.deferred_by_class: Dict[str, int] = {}
        self.deferred_by_reason: Dict[str, int] = {}
        self.spec_cache = {"served": 0, "served_stale": 0,
                           "max_age_s": 0.0, "last_age_s": None,
                           "forced_reads": 0}
        self._spec_recent: Deque[Tuple[float, float, bool]] = deque()
        self._interval = self.base_s
        self._nd: Dict[int, int] = {}       # 5 s bucket -> unconditional

    # ------------------------------------------------------ internals
    def _inc(self, key: Any, d: int) -> None:
        v = self._n.get(key, 0) + d
        if v:
            self._n[key] = v
        else:
            self._n.pop(key, None)

    def _keys(self, cls: str, kind: str, fb: bool) -> tuple:
        ks = ["all", ("c", cls)]
        if kind == "spec" and cls in (SEAT, PRICED):
            ks.append("spec_res")
        elif cls in (SEAT, PRICED):
            ks.append("seat_res")
        if fb:
            ks.append("fb")
        elif kind != "spec" and cls in DEFERRABLE:
            ks.append("soft")
        return tuple(ks)

    def _prune(self, now: float) -> None:
        lim = now - self.window_s
        q = self._sent
        while q and q[0][0] <= lim:
            _t, _r, cls, kind, _s, fb = q.popleft()
            for k in self._keys(cls, kind, fb):
                self._inc(k, -1)
        if self._nd:
            lo = int(lim // 5.0)
            for k in [k for k in self._nd if k < lo]:
                del self._nd[k]
        sr = self._spec_recent
        while sr and sr[0][0] <= lim:
            sr.popleft()
        if len(self._fb_ask) > 4096:
            self._fb_ask = {s: t for s, t in self._fb_ask.items()
                            if t[0] > lim}
        if len(self._fb_sent) > 4096:
            self._fb_sent = {s: t for s, t in self._fb_sent.items()
                             if t > now - self.max_s}

    def _refill(self, now: float) -> None:
        self._tok = min(self.cap, self._tok + max(
            0.0, now - self._tok_t) * self.rps)
        self._tok_t = now

    def _headroom(self) -> float:
        return max(2.0, 1.0 + max(self._nd.values(), default=0))

    def _record(self, now: float, route: str, cls: str, kind: str,
                slug: Optional[str], fb: bool,
                unconditional: bool = False) -> None:
        if unconditional:
            k = int(now // 5.0)
            self._nd[k] = self._nd.get(k, 0) + 1
        self._sent.append((now, route, cls, kind, slug, fb))
        for k in self._keys(cls, kind, fb):
            self._inc(k, 1)
        _bump(self.total_by_class, cls)
        self._tok = max(0.0, self._tok - 1.0)      # never below zero
        if fb and slug is not None:
            self._fb_sent[slug] = now

    def _spec_unused(self) -> float:
        return max(0.0, self.spec_share * self.rps * self.window_s
                   - self._n.get("spec_res", 0))

    def _fallback_interval(self, now: float) -> float:
        lim = now - self.window_s
        n_fb = sum(w for t, w in self._fb_ask.values() if t > lim)
        # everything that is not a paced poll or a book read that can wait
        other = self._n.get("all", 0) - self._n.get("fb", 0) \
            - self._n.get("soft", 0)
        avail = (self.rps - other / self.window_s
                 - (self._spec_unused() + self._headroom())
                 / self.window_s) * self.fallback_share
        iv = self.max_s if avail <= 1e-9 else n_fb / avail
        self._interval = min(self.max_s, max(self.base_s, iv))
        return self._interval

    def _disc_unused(self, now: float) -> float:
        """What is left of discovery's floor, while discovery is asking."""
        if now - self._disc_ask > self.window_s:
            return 0.0
        return max(0.0, self.disc_floor * self.rps * self.window_s
                   - self._n.get(("c", DISCOVERY), 0))

    def _fb_unused(self, now: float) -> float:
        """Reads kept for the paced polls: one per market whose next poll
        is due now (it takes it at its next ask)."""
        iv = self._fallback_interval(now)
        lim = now - self.window_s
        due = 0
        for slug, (t, wgt) in self._fb_ask.items():
            if t <= lim:
                continue
            last = self._fb_sent.get(slug)
            if last is None or now - last >= (iv if wgt >= 1.0
                                              else 2.0 * iv):
                due += 1
        return float(due)

    def _defer(self, route: str, cls: str, why: str) -> bool:
        _bump(self.deferred_by_route, route)
        _bump(self.deferred_by_class, cls)
        _bump(self.deferred_by_reason, why)
        return False

    # ------------------------------------------------------ interface
    def note_sent(self, route: str, cls: str, kind: str = "other",
                  slug: Optional[str] = None) -> None:
        """A read that is being sent without asking (never-deferred)."""
        with self._lock:
            now = self.clock()
            self._prune(now)
            self._refill(now)
            self._record(now, route, cls, kind, slug, False, True)

    def admit(self, route: str, cls: str, kind: str,
              slug: Optional[str] = None, fallback: bool = False,
              force: bool = False) -> bool:
        """May this read be sent now? True RECORDS it as sent (the caller
        must not count it again). Never-deferred classes: always True.
        `force`: a deferrable read the caller sends regardless (the first
        spec read of a priced market with nothing in memory); counted."""
        with self._lock:
            now = self.clock()
            self._prune(now)
            self._refill(now)
            if cls not in DEFERRABLE:
                self._record(now, route, cls, kind, slug, False, True)
                return True
            fb = bool(fallback and kind == "bbo" and slug is not None)
            if fb:
                self._fb_ask[slug] = (now, 0.5 if cls == DISCOVERY else 1.0)
            if force:
                self._record(now, route, cls, kind, slug, fb, True)
                return True
            w = self.rps * self.window_s - self._headroom()
            n = self._n.get("all", 0)
            spec = kind == "spec" and cls != DISCOVERY
            if cls == DISCOVERY:
                self._disc_ask = now
            if fb:
                iv = self._fallback_interval(now)
                if cls == DISCOVERY:
                    iv = min(self.max_s, 2.0 * iv)
                last = self._fb_sent.get(slug)
                if last is not None and now - last < iv:
                    return self._defer(route, cls, "fallback_interval")
            if spec and self._spec_unused() >= 1.0:
                ok = n + 1 <= w                 # inside the spec reserve
            elif spec:
                # past its reserve a spec refresh (the last-known spec is
                # served meanwhile) waits for the paced polls' plan
                ok = n + 1 + self._disc_unused(now) \
                    + self._fb_unused(now) <= w
            elif cls == STUDY:
                ok = n + 1 + self._spec_unused() + self._disc_unused(now) \
                    + self._fb_unused(now) <= w and \
                    self._n.get(("c", STUDY), 0) + 1 <= self.study_share * w
            elif cls != DISCOVERY:
                # a book read waits for the paced polls' planned share
                ok = n + 1 + self._spec_unused() + self._disc_unused(now) \
                    + (0.0 if fb else self._fb_unused(now)) <= w
            elif self._disc_unused(now) >= 1.0:
                ok = n + 1 <= w                 # inside discovery's floor
            else:
                seat_un = max(0.0, self.seat_share * w
                              - self._n.get("seat_res", 0))
                ok = n + 1 + self._spec_unused() + max(
                    seat_un, 0.0 if fb else self._fb_unused(now)) <= w and \
                    self._n.get(("c", DISCOVERY), 0) + 1 <= \
                    self.disc_share * w
            if not ok:
                return self._defer(route, cls, "window_budget")
            if self._tok < 1.0:
                return self._defer(route, cls, "burst")
            self._record(now, route, cls, kind, slug, fb)
            return True

    def note_spec_cache(self, age_s: float, stale: bool = False) -> None:
        with self._lock:
            sc = self.spec_cache
            sc["served"] += 1
            if stale:
                sc["served_stale"] += 1
            sc["last_age_s"] = round(float(age_s), 1)
            sc["max_age_s"] = max(sc["max_age_s"], round(float(age_s), 1))
            self._spec_recent.append((self.clock(), float(age_s), stale))
            while len(self._spec_recent) > 2048:
                self._spec_recent.popleft()

    def note_spec_forced(self) -> None:
        with self._lock:
            self.spec_cache["forced_reads"] += 1

    def rolling_count(self) -> int:
        with self._lock:
            self._prune(self.clock())
            return self._n.get("all", 0)

    def report(self) -> Dict[str, Any]:
        with self._lock:
            now = self.clock()
            self._prune(now)
            self._refill(now)
            by_route: Dict[str, int] = {}
            by_class: Dict[str, int] = {}
            fb: Dict[str, int] = {}
            for _t, route, cls, _k, slug, f_ in self._sent:
                _bump(by_route, route)
                _bump(by_class, cls)
                if f_ and slug is not None:
                    fb[slug] = fb.get(slug, 0) + 1
            n = self._n.get("all", 0)
            per_min = 60.0 / self.window_s
            excess = max(0.0, n - self.rps * self.window_s)
            never = sum(by_class.get(c, 0) for c in NEVER_DEFERRED)
            iv = self._fallback_interval(now)
            lim = now - self.window_s
            ages = [a for _t, a, _s in self._spec_recent]
            top = sorted(fb.items(), key=lambda kv: (-kv[1], kv[0]))[:24]
            return {
                "budget_v2": True, "rps_cap": self.rps,
                "window_s": self.window_s,
                "window_filled_s": round(min(self.window_s,
                                             now - self._t0), 1),
                "rolling_rps": round(n / self.window_s, 3),
                "rolling_sent": n,
                "rolling_by_route": by_route,
                "rolling_by_class": by_class,
                "rolling_rps_by_class": {
                    c: round(v / self.window_s, 3)
                    for c, v in by_class.items()},
                "rolling_rps_deferrable": round(
                    (n - never) / self.window_s, 3),
                "rolling_excess_reads": round(excess, 1),
                "excess_attributable_to": (
                    None if excess <= 0 else
                    {c: by_class.get(c, 0) for c in NEVER_DEFERRED
                     if by_class.get(c)}),
                "held_reads": self.total_by_class.get(HELD, 0)
                + self.total_by_class.get(UNCLASSIFIED, 0),
                "held_reads_rolling": by_class.get(HELD, 0)
                + by_class.get(UNCLASSIFIED, 0),
                "sent_by_class": dict(self.total_by_class),
                "burst": self.cap, "tokens": round(self._tok, 3),
                "deferred": sum(self.deferred_by_route.values()),
                "deferred_by_route": dict(self.deferred_by_route),
                "deferred_by_class": dict(self.deferred_by_class),
                "deferred_by_reason": dict(self.deferred_by_reason),
                "shares": {"spec": self.spec_share,
                           "seat": self.seat_share,
                           "discovery_max": self.disc_share,
                           "discovery_floor": self.disc_floor,
                           "study_max": self.study_share},
                "spec_reserve_unused": round(self._spec_unused(), 1),
                "headroom_reads": self._headroom(),
                "spec_cache": dict(
                    self.spec_cache,
                    served_rolling=len(ages),
                    max_age_s_rolling=round(max(ages), 1) if ages
                    else None),
                # kept under its RC5.2 name for dashboards
                "spec_cache_served": self.spec_cache["served"],
                "fallback": {
                    "markets": sum(1 for t in self._fb_ask.values()
                                   if t[0] > lim),
                    "share_of_remaining": self.fallback_share,
                    "interval_s": round(iv, 2),
                    "base_s": self.base_s, "max_s": self.max_s,
                    "polls_rolling": self._n.get("fb", 0),
                    "polls_per_market_per_min": {
                        s: round(c * per_min, 2) for s, c in top}},
                "label": "never deferred: held (position / open order), "
                         "unclassified, background direct reads; "
                         "deferrable: seat / priced / discovery bbo, "
                         "book and spec reads. Read pacing only"}
