"""Venue attestation of the cost basis of settled positions this ledger did
not open -- and the bounded, auditable retroactive correction it drives.

THE DEFECT (2026-11-13, owner-approved fix: "Yes, and correct today too").
The account-wide ledger adopts positions it did not open -- another
strategy's legs, e.g. BTC5m's in `cpc-btc-updown-5m-*` -- at a $1.00/share
upper bound, because it never saw their price. BTC5m rests at $0.08, so a
lone losing leg books 12.5x its real cost and a completed pair books 0
instead of its gain. On 2026-11-13 that put the published daily figure near
-39.53 against a $40 halt, on losses that never happened.

WHAT THIS DOES. After a market has settled AT THE BOUND (its retired row
says `UNKNOWN_COST_UPPER_BOUND`), it reads the VENUE's own record of the
account's fills -- `/v1/portfolio/activities`, through the service's
existing signed transport (`l5_cost_basis_audit.walk_activities`, the same
reader and the same production-validated row parser the cost-basis audit
uses) -- and hands the per-side fills to
`InventoryStore.attest_retired_market_cost`, which re-derives the cost and
replaces the bound only where the venue's quantity equals the held quantity
exactly. Everything else keeps the $1 bound.

WHY AFTER SETTLEMENT, NOT BEFORE. Doing it on the retired row leaves every
OPEN position, and therefore every exposure cap, risk floor and $1 bound
the submission path reads, exactly as it was. The only thing that moves is
the realized figure of a market that has already settled -- on the UTC day
it settled, through a correction record that keeps the old row verbatim.

WHEN THE WALK IS ENOUGH. The feed is account-scoped and newest-first. A walk
is SUFFICIENT for a set of markets when either it reached the end of the
feed, or (cheaper) every dated row it read was in non-increasing time order
and it has passed a row older than every market's floor -- the market's
slug time minus `LOOKBACK_S`. The walk is started only AFTER the markets
were retired, so their fills cannot be newer than its first page. A walk
that stops short can only MISS fills, and a missed fill makes the quantity
fall short of what the ledger held, which refuses: truncation fails closed.

INCREMENTAL (OFF unless `L5_INCREMENTAL_ATTESTATION` is "shadow", or "1"
with `L5_INCREMENTAL_ATTESTATION_SHADOW_CLEARED` set; see
`l5_activity_index.mode`). On the live feed the time-floor proof never holds (`monotonic: false`), so every
walk reads to the end of the feed -- ~261 pages, ~16 minutes. With the
switch on, `l5_activity_index` keeps a durable index of the feed (a full
base read, then a chain of head reads each closing on the previous read's
boundary rows, verified by periodic full reads that latch it off on any
sign the feed changes below the head). A market at the bound is then read
from the index after a head walk of a page or two (`IndexWalk`,
`INCREMENTAL_PROOF`). Only a CORRECTION is taken from the index: any other
outcome spends no attempt and hands the market to the full walk, which
decides it exactly as without the switch. A full walk in flight is parked
while a new settlement is read from the head. Off, nothing here changes.

SHADOW ("shadow"). The index is built and kept exactly as live, and a head
walk is read for every market at the bound, but the index's evaluation runs
against a THROWAWAY COPY of the store (`_Sandbox`): no correction, no
attempt, no file. The full walk runs exactly as with the switch off and is
the only writer. When it evaluates a market the index also evaluated, one
`L5_INCREMENTAL_ATTEST_SHADOW` line compares them (outcome, pnl, agree,
latency from settlement). The head walk reads a page or two per settlement
on top of the full walk's reads, in the same tick; the full walk's pacing
(`next_allowed`, `last_step`) is never touched by it. Index anomalies,
latches and chain breaks are logged as `L5_INCREMENTAL_INDEX_EVENT` in
shadow and live.

BOUNDED. A few pages per step, a minimum interval between steps, a few
corrections per step, a bounded number of attempts per market (recorded
durably, so a restart does not re-run a market forever), and a hard floor
on how far back it corrects: `RETRO_FLOOR_UTC_DAY`, the day the owner
approved. Older bound rows are reported and never touched.

FAIL CLOSED. Any exception in this path is caught by the caller; the bound
stays and trading is not affected.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional, Tuple

from src import l5_activity_index as AIX
from src import l5_cost_basis_audit as CBA

UPPER_BOUND = "UNKNOWN_COST_UPPER_BOUND"
SHADOW_LINE = "L5_INCREMENTAL_ATTEST_SHADOW"
INDEX_EVENT_LINE = "L5_INCREMENTAL_INDEX_EVENT"
REFUSED_LINE = "L5_INCREMENTAL_ATTESTATION_REFUSED"
#: shadow comparisons waiting for their other half, at most
SHADOW_PENDING_MAX = 256


def _emit(kind: str, doc: Mapping[str, Any]) -> None:
    """One log line, the runner's format. Never raises."""
    try:
        print("%s %s" % (kind, json.dumps(doc, default=str,
                                          separators=(",", ":"))), flush=True)
    except Exception:                                          # noqa: BLE001
        pass
STATE_KEY = "venue_cost_attestation"

#: the owner approved correcting "today" (2026-11-13) and forward. Rows that
#: settled before this UTC day are reported and never corrected here. An
#: environment value can only move the floor LATER, never earlier.
RETRO_FLOOR_UTC_DAY = "2026-11-13"
RETRO_FLOOR_ENV = "L5_VENUE_ATTEST_FLOOR_UTC_DAY"

#: how long before a market's slug time a fill of it is assumed impossible
#: for the cheaper time-floor proof. If it is wrong the fill is simply
#: missed and the quantity check refuses -- the bound stays.
LOOKBACK_S = 12 * 3600.0
PAGES_PER_STEP = 2
STEP_INTERVAL_S = 5.0
ERROR_BACKOFF_S = 60.0
MAX_WALK_PAGES = 400
MAX_MARKETS_PER_WALK = 64
MAX_CORRECTIONS_PER_STEP = 8
MAX_ATTEMPTS = 3
#: a market is first read this long after it settled, so the venue's feed has
#: caught up with its last fill; a refused market is re-read no sooner than
#: RETRY_S later. Both are wall-clock.
SETTLE_AGE_S = 120.0
RETRY_S = 600.0

#: THE SIBLING-LEDGER FORM. OFF unless this is exactly the token below.
#:
#: A market in another registered strategy's series (the 5-minute lane)
#: is traded two-sided and fast; this ledger adopts one net snapshot of it
#: and retires it at the $1 bound, so the exact forms can never match. With
#: the switch on, a refusal `VENUE_QTY_NE_LEDGER_QTY` on such a market is
#: retried ONCE per pass with that strategy's own order ledger as second
#: evidence -- see `InventoryStore._sibling_refusal` for everything that
#: must then agree. Off, nothing here changes.
SIBLING_ENV = "L5_SIBLING_LEDGER_ATTESTATION"
SIBLING_TOKEN = "VENUE_FILLS_AND_SIBLING_LEDGER"
#: where each other strategy publishes its order ledger (read-only GET)
SIBLING_FEED_ENVS = {"BTC5M": "L5_BTC5M_FILLS_URL",
                     "SPORTS": "L5_SPORTS_FILLS_URL"}
#: THE SPORTS CONTROLLER'S MARKETS ARE IN SCOPE ONLY FROM A DAY THE OWNER
#: NAMES. Owner 2026-11-22: "never simply subtract $10.95 from a safety
#: ledger". Registering the sports series must not, by being deployed,
#: restate rows that are already booked. So for a strategy listed here the
#: sibling form is OFF unless its feed is configured AND this variable holds
#: a UTC day, and it then applies only to markets this ledger settled on or
#: after that day. Unset or malformed: off, and nothing about a sports row
#: changes (it keeps the exact forms and the $1 bound it has today).
SIBLING_FLOOR_ENVS = {"SPORTS": "L5_SPORTS_ATTEST_FLOOR_UTC_DAY"}
SIBLING_TIMEOUT_S = 3.0
#: a market already exhausted under the exact forms gets this many tries
#: under the sibling form, recorded durably, then is left alone again
MAX_SIBLING_ATTEMPTS = 3
QTY_REASON = "VENUE_QTY_NE_LEDGER_QTY"


#: THE SPORTS SETTLEMENT FORM (2026-11-27). OFF unless exactly "1". With it
#: on, a market in the sports controller's registered series that this
#: ledger holds at the $1 bound is SETTLED from that controller's own fill
#: feed, confirmed order by order by our own venue reads and by the venue's
#: net position (`InventoryStore.settle_from_sibling_feed`), instead of being
#: booked at the bound and published as unresolved. It is a separate switch
#: on purpose: the sibling switch above is a post-settlement restatement that
#: is already on in production, and turning it on must not, by being
#: deployed, change how a settlement is booked. It also requires the sports
#: scope (`sibling_in_scope`: the feed configured and the owner's floor day).
#: Any miss falls back to the bound exactly as before. The pass below then
#: CONFIRMS each such row trade by trade from the activity walk, whatever
#: the switch says now; it never re-applies one.
SPORTS_SETTLE_ENV = "L5_SPORTS_SETTLE_FROM_FEED"
SPORTS_SETTLE_TOKEN = "1"
FEED_SETTLEMENT = "SIBLING_FEED_ATTESTED_AT_SETTLEMENT"
MAX_CONFIRM_ATTEMPTS = 3


def sports_settle_enabled() -> bool:
    return (os.environ.get(SPORTS_SETTLE_ENV) or "").strip() == \
        SPORTS_SETTLE_TOKEN


def feed_confirm_pending(row: Mapping[str, Any],
                         rec: Mapping[str, Any]) -> bool:
    """A row settled from the sports feed that the venue walk has not yet
    confirmed or contradicted, with confirmation attempts left."""
    if not isinstance(row, Mapping) or \
            row.get("pnl_provenance") != FEED_SETTLEMENT:
        return False
    ev = row.get("sibling_feed_settlement") or {}
    if ev.get("venue_confirmation") in ("CONFIRMED", "CONTRADICTED"):
        return False
    return int(rec.get("confirm_attempts") or 0) < MAX_CONFIRM_ATTEMPTS


def sibling_enabled() -> bool:
    return (os.environ.get(SIBLING_ENV) or "").strip() == SIBLING_TOKEN


def _strategy_of(market: str) -> Optional[str]:
    try:
        from src import l5_live_execution as LX
        owner = LX.ORIGIN.ledger_owner_of_market(market)
        return None if owner in (None, LX.OWN_STRATEGY) else str(owner)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return None


def sibling_in_scope(market: str, settled_t: Any) -> bool:
    """May the sibling form be used for this market, settled at this time?

    A strategy with no entry in `SIBLING_FLOOR_ENVS` (the 5-minute lane) is
    exactly as before: in scope whenever the form is on. One with an entry
    needs its feed configured and an owner-named floor day, and the row's
    own settlement day must not be before it.
    """
    owner = _strategy_of(market)
    if owner is None:
        return False
    env = SIBLING_FLOOR_ENVS.get(owner)
    if env is None:
        return True
    feed = SIBLING_FEED_ENVS.get(owner)
    if not feed or not (os.environ.get(feed) or "").strip():
        return False
    floor = (os.environ.get(env) or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", floor):
        return False
    day = str(settled_t or "")[:10]
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)) and day >= floor


def sibling_evidence(market: str, *, fetch: Any = None) -> Dict[str, Any]:
    """The other strategy's own orders for `market`, or why not. GET only.

    {"ok": True, "evidence": {...}} | {"ok": False, "reason": ...}. Never
    raises. An order with no venue id, or the same venue id twice, refuses:
    the store matches by venue order id and must not be handed a guess.
    """
    if not sibling_enabled():
        return {"ok": False, "reason": "SIBLING_FORM_OFF"}
    owner = _strategy_of(market)
    if owner is None:
        return {"ok": False, "reason": "NOT_ANOTHER_STRATEGYS_MARKET"}
    env = SIBLING_FEED_ENVS.get(owner)
    url = (os.environ.get(env) or "").strip() if env else ""
    if not url:
        return {"ok": False, "reason": "SIBLING_FEED_NOT_CONFIGURED"}
    try:
        if fetch is None:
            import json as _json
            import urllib.request as _ur
            with _ur.urlopen(url, timeout=SIBLING_TIMEOUT_S) as r:  # noqa: S310
                doc = _json.loads(r.read().decode("utf-8"))
        else:
            doc = fetch(url)
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return {"ok": False,
                "reason": "SIBLING_FEED_UNREACHABLE:%s" % type(exc).__name__}
    if not isinstance(doc, Mapping) or doc.get("readable") is not True:
        return {"ok": False, "reason": "SIBLING_FEED_NOT_READABLE"}
    if str(doc.get("strategy") or "") != owner:
        return {"ok": False, "reason": "SIBLING_FEED_IS_ANOTHER_STRATEGYS"}
    orders: Dict[str, Dict[str, Any]] = {}
    for o in doc.get("orders") or ():
        if not isinstance(o, Mapping):
            return {"ok": False, "reason": "SIBLING_ORDER_UNREADABLE"}
        if str(o.get("market") or "") != market:
            continue
        q = CBA._d(o.get("filled_qty"))
        if q is None:
            return {"ok": False, "reason": "SIBLING_ORDER_UNREADABLE"}
        if q == 0:
            continue
        vid = str(o.get("venue_order_id") or "").strip()
        if not vid or vid in orders:
            return {"ok": False,
                    "reason": "SIBLING_ORDER_ID_MISSING_OR_REPEATED"}
        orders[vid] = {"side": o.get("side"),
                       "filled_qty": o.get("filled_qty"),
                       "filled_cost": o.get("filled_cost")}
    if not orders:
        return {"ok": False, "reason": "SIBLING_HAS_NO_FILLS_IN_MARKET"}
    return {"ok": True, "evidence": {
        "strategy": owner, "orders": orders,
        "as_of_utc": doc.get("as_of_utc"),
        "source": "%s_ORDER_LEDGER_FEED" % owner}}


_SLUG_TIME = re.compile(r"(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})z$")
_ROW_TIME_KEYS = ("time", "createTime", "transactTime", "tradeTime",
                  "executionTime", "createdAt", "created_at", "timestamp",
                  "lastTransactTime")


def retro_floor_day() -> str:
    raw = str(os.getenv(RETRO_FLOOR_ENV, "") or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw) and raw > RETRO_FLOOR_UTC_DAY:
        return raw
    return RETRO_FLOOR_UTC_DAY


def slug_time(market: str) -> Optional[dt.datetime]:
    m = _SLUG_TIME.search(str(market or ""))
    if not m:
        return None
    try:
        y, mo, d, hh, mm = (int(x) for x in m.groups())
        return dt.datetime(y, mo, d, hh, mm, tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def parse_time(raw: Any) -> Optional[dt.datetime]:
    """An ISO-8601 instant (nanoseconds and `Z` tolerated), or None."""
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    m = re.match(r"^(.*T\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", s)
    if m:
        frac = (m.group(2) or "")[:7]
        s = m.group(1) + frac + m.group(3)
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t


def row_time(row: Mapping[str, Any]) -> Optional[dt.datetime]:
    body = CBA._payload(row) if isinstance(row, Mapping) else {}
    for src in (body, row):
        if not isinstance(src, Mapping):
            continue
        for k in _ROW_TIME_KEYS:
            t = parse_time(src.get(k))
            if t is not None:
                return t
    return None


def _row_id(row: Mapping[str, Any]) -> Optional[str]:
    body = CBA._payload(row)
    for k in ("tradeId", "id"):
        v = body.get(k) if isinstance(body, Mapping) else None
        if v not in (None, ""):
            return str(v)
    return None


def candidates(store: Any, *, now: Optional[dt.datetime] = None
               ) -> List[Tuple[str, str]]:
    """(retired_t, market) still at the bound, in scope, not exhausted, old
    enough and not refused too recently -- oldest settlement first."""
    now = now or dt.datetime.now(dt.timezone.utc)
    st = getattr(store, "state", {}) or {}
    floor = retro_floor_day()
    book = ((st.get(STATE_KEY) or {}).get("markets") or {})
    out = []
    for m, row in (st.get("retired_markets") or {}).items():
        if not isinstance(row, Mapping):
            continue
        rec = book.get(m) or {}
        t = str(row.get("t") or "")
        if feed_confirm_pending(row, rec):
            rt = parse_time(t)
            last = parse_time(rec.get("t")) if rec.get(
                "confirm_attempts") else None
            if rt is not None and (now - rt).total_seconds() >= SETTLE_AGE_S \
                    and (last is None
                         or (now - last).total_seconds() >= RETRY_S):
                out.append((t, str(m)))
            continue
        if row.get("pnl_provenance") != UPPER_BOUND:
            continue
        if row.get("cost_superseded") or row.get("venue_cost_attested"):
            continue
        if not t or t[:10] < floor:
            continue
        if rec.get("status") == "CORRECTED":
            continue
        if rec.get("status") == "UPPER_BOUND_KEPT" and not sibling_retry(
                m, rec, settled_t=t) and not round_trip_retry(rec):
            continue
        rt = parse_time(t)
        if rt is not None and (now - rt).total_seconds() < SETTLE_AGE_S:
            continue
        last = parse_time(rec.get("t"))
        if last is not None and (now - last).total_seconds() < RETRY_S:
            continue
        out.append((t, str(m)))
    out.sort()
    return out


def sibling_retry(market: str, rec: Mapping[str, Any], *,
                  settled_t: Any = None) -> bool:
    """May an EXHAUSTED market be read again under the sibling form?

    Only with the switch on, only for another strategy's market, only when
    what exhausted it was the quantity rule (the one thing the sibling form
    addresses), and only `MAX_SIBLING_ATTEMPTS` times, counted durably.
    """
    if not sibling_enabled() or _strategy_of(market) is None:
        return False
    if not sibling_in_scope(market, settled_t):
        return False
    if not str(rec.get("last_reason") or "").startswith(QTY_REASON) \
            and not int(rec.get("sibling_attempts") or 0):
        return False
    return int(rec.get("sibling_attempts") or 0) < MAX_SIBLING_ATTEMPTS


class Walk:
    """One paced walk of the activity feed for a fixed set of markets."""

    def __init__(self, markets: List[str], *, started_at: dt.datetime) -> None:
        self.markets = list(markets)
        self.mset = set(self.markets)
        self.started_at = started_at
        floors = [slug_time(m) for m in self.markets]
        self.floor: Optional[dt.datetime] = (
            None if (not floors or any(f is None for f in floors))
            else min(floors) - dt.timedelta(seconds=LOOKBACK_S))
        self.rows: List[Dict[str, Any]] = []
        self.seen_ids: set = set()
        self.cursor: Optional[str] = None
        self.pages = 0
        self.ended: Optional[str] = None      # None while still walking
        self.last_t: Optional[dt.datetime] = None
        self.monotonic = True
        self.dated_rows = 0
        self.sufficient = False
        self.by: Optional[str] = None
        self.evaluated: set = set()
        #: with `L5_INCREMENTAL_ATTESTATION` on, every row this walk reads
        #: is also handed to a durable-index read, so a walk that reaches
        #: the venue's `eof` builds or verifies the index at no extra cost.
        #: None (the default) changes nothing.
        self.tap: Optional[AIX.FeedWalk] = None

    def step(self, transport: Any, pages: int) -> None:
        for _ in range(max(1, int(pages))):
            if self.ended is not None or self.sufficient:
                return
            if self.pages >= MAX_WALK_PAGES:
                self.ended = "max_pages"
                return
            got = CBA.walk_activities(transport, max_pages=self.pages + 1,
                                      cursor=self.cursor, rows=[],
                                      pages_done=self.pages)
            ended = str(got.get("ended") or "")
            if ended.startswith("error"):
                self.ended = ended
                return
            self.pages = int(got.get("pages") or self.pages + 1)
            if self.tap is not None:
                self.tap.pages = self.pages
                for r in got.get("rows") or ():
                    self.tap.add(r)
                if ended == "eof":
                    self.tap.ended = "eof"
            for r in got.get("rows") or ():
                if not isinstance(r, Mapping):
                    continue
                t = row_time(r)
                if t is not None:
                    self.dated_rows += 1
                    if self.last_t is not None and t > self.last_t:
                        self.monotonic = False
                    self.last_t = t
                if CBA._row_market(r) not in self.mset:
                    continue
                rid = _row_id(r)
                if rid is not None:
                    if rid in self.seen_ids:
                        continue          # a re-served row is not a new fill
                    self.seen_ids.add(rid)
                self.rows.append(dict(r))
            if ended in ("eof", "no_cursor"):
                self.ended = ended
                self.sufficient, self.by = True, "END_OF_FEED"
                return
            nxt = got.get("next_cursor")
            if not nxt:
                self.ended = "no_continuation"
                return
            self.cursor = str(nxt)
            if (self.floor is not None and self.monotonic
                    and self.last_t is not None and self.last_t < self.floor):
                self.sufficient, self.by = True, "TIME_FLOOR"
                return

    def proof(self) -> Dict[str, Any]:
        return {"sufficient": bool(self.sufficient), "by": self.by,
                "pages": self.pages, "ended": self.ended,
                "started_at": self.started_at.isoformat(),
                "floor": None if self.floor is None else self.floor.isoformat(),
                "monotonic": self.monotonic,
                "oldest_dated_row": (None if self.last_t is None
                                     else self.last_t.isoformat())}


INCREMENTAL_PROOF = "INCREMENTAL_HEAD_TO_DURABLE_BOUNDARY"


class _NoAttempts:
    """The store, with its two attempt-recording verbs made no-ops: an
    evaluation on the index's rows can correct a market but can never spend
    or exhaust its attempts. Every other attribute is the store's own."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)

    def note_venue_cost_attempt(self, market: str, **_kw: Any
                                ) -> Dict[str, Any]:
        return {}

    def note_sibling_feed_confirm_attempt(self, market: str, **_kw: Any
                                          ) -> Dict[str, Any]:
        return {}


class _Sandbox:
    """A THROWAWAY COPY of the store for shadow evaluation: the store's own
    methods run on a deep copy of its state, and `save` writes nothing. The
    real store object is never handed to the shadow path."""

    def __init__(self, store: Any) -> None:
        cls = type(store)
        inner = cls.__new__(cls)
        inner.__dict__.update({k: v for k, v in
                               getattr(store, "__dict__", {}).items()
                               if k != "state"})
        inner.state = copy.deepcopy(getattr(store, "state", {}) or {})
        inner.path = None
        inner.fill_calibration = None
        inner.save = lambda *a, **k: None           # instance shadows class
        self.inner = inner


class IndexWalk:
    """The rows of a set of markets as the DURABLE ACTIVITY INDEX holds them
    once a head walk -- started after every one of them was retired -- has
    met the index's boundary (see `l5_activity_index`). Same surface as
    `Walk` for the evaluation below; the quantity rule is unchanged."""

    def __init__(self, markets: List[str], *, started_at: dt.datetime,
                 rows: List[Dict[str, Any]], head: Mapping[str, Any],
                 index: Mapping[str, Any]) -> None:
        self.markets = list(markets)
        self.mset = set(self.markets)
        self.started_at = started_at
        self.rows = list(rows)
        self.evaluated: set = set()
        self.sufficient = True
        self.by = INCREMENTAL_PROOF
        self.ended = "boundary"
        self.pages = int(head.get("pages") or 0)
        self._head = dict(head)
        self._index = dict(index)

    def proof(self) -> Dict[str, Any]:
        base = self._index.get("base") or {}
        return {"sufficient": True, "by": self.by, "pages": self.pages,
                "ended": self.ended,
                "started_at": self.started_at.isoformat(), "floor": None,
                "monotonic": None, "oldest_dated_row": None,
                "base_started_at": base.get("started_at"),
                "base_pages": base.get("pages"),
                "chain": self._index.get("chain"),
                "verified": self._index.get("verified"),
                "head_rows_read": self._head.get("rows_read")}


def legs_from_rows(rows: List[Mapping[str, Any]], market: str
                   ) -> Dict[str, Any]:
    """Per-side venue fills for one market, or a refusal. NO RECONCILIATION
    HERE: the quantity rule lives in exactly one place, the store's verb.

    Every fill row of the market must have a readable outcome side (an
    unreadable one could be either leg's), and each side's fills must pass
    `establish_basis` -- quantity, price, fee and trade id present, and the
    venue's own per-fill `cost` (where the row carries one) agreeing with
    qty x own price + fee to within a cent of rounding. All origins count:
    the ledger's own fills are in the feed too, and the result REPLACES the
    market's cost, so nothing is counted twice.
    """
    mine = [r for r in rows if CBA._row_market(r) == market
            and str(r.get("kind") or r.get("type") or "").strip().lower()
            in CBA.FILL_KINDS]
    sideless = [r for r in mine if CBA._row_side(r) is None]
    if sideless:
        return {"ok": False, "reason": "FILL_SIDE_UNREADABLE",
                "rows": len(sideless)}
    if not mine:
        return {"ok": False, "reason": "NO_VENUE_FILLS_FOUND"}
    legs: Dict[str, Any] = {}
    for side in ("UP", "DOWN"):
        fills = CBA.classify_fills(mine, market=market, side=side,
                                   our_coids=set(),
                                   our_venue_orders=set())["fills"]
        if not fills:
            continue
        qsum = D(0)
        for f in fills:
            q = CBA._d(f.get("qty"))
            if q is None or q <= 0:
                return {"ok": False, "reason": "%s:FILL_WITHOUT_QUANTITY"
                        % side}
            qsum += q
        basis = CBA.establish_basis(fills, expect_qty=qsum, side=side)
        if not basis.get("established"):
            return {"ok": False,
                    "reason": "%s:%s" % (side, basis.get("reason")),
                    "detail": {k: v for k, v in basis.items()
                               if k in ("worst_gap_usd", "trade_id")}}
        if any(not f.get("trade_id") for f in fills):
            return {"ok": False, "reason": "FILL_WITHOUT_TRADE_ID",
                    "side": side}
        legs[side] = {
            "qty": basis["qty"], "cost": basis["actual_cost_usd"],
            "fees": basis.get("fees_usd"),
            "fills": [{"trade_id": f.get("trade_id"),
                       "venue_order_id": f.get("venue_order_id"),
                       "qty": f.get("qty"), "price": f.get("price"),
                       "fee": f.get("fee")} for f in fills]}
    return {"ok": True, "legs": legs}


#: THE ROUND-TRIP FORM (owner 2026-11-26: "Fix the underlying accounting
#: mechanism"). LIVE 2026-11-26: the owner bought 469 NO in
#: `aec-cbb-duke-uconn-2026-11-25` at 02:07 and sold all 469 at 02:14. The
#: ledger adopted the venue's 469 at the $1/share bound at 02:12, never saw
#: the position close, and at settlement (02:26) booked -469.00. The venue's
#: own result was -20.63. The exact forms above could never correct it:
#: `establish_basis` reads every fill as a purchase, so the SALE failed the
#: per-fill cross-check (COST_CROSSCHECK_FAILED) and the bound stayed.
#:
#: A market whose venue fills buy and SELL the same outcome is evaluated
#: here instead: every trade row's own direction (the order intent:
#: BUY_LONG / SELL_LONG / BUY_SHORT / SELL_SHORT) and our executed shares
#: are read, and the form applies ONLY when the venue's net position on
#: every side is exactly zero -- the position was closed before settlement,
#: so settlement redeemed nothing and the market's whole result is the sum
#: of the venue's own per-trade `realizedPnl` (fee-inclusive). Anything
#: unreadable, or a position still open at settlement, refuses: the bound
#: stays. Its attempts are counted separately and bounded.
ROUND_TRIP_FORM = "VENUE_ROUND_TRIP_CLOSED_BEFORE_SETTLEMENT"
MAX_ROUND_TRIP_ATTEMPTS = 3
#: The round-trip READER's version. Attempts are counted per reader: a
#: market refused by an older reader is read again by a corrected one, with
#: its own bounded attempts. LIVE 2026-11-26: release 086380d88's reader
#: (every trade must carry `realizedPnl`) spent all three attempts on
#: UConn, NHL and two others; e69e20ac7's time-order replay never ran on
#: them because those attempts were stored as final. Bump this only when
#: the reader itself changes.
ROUND_TRIP_READER = 2
_INTENTS = {"ORDER_INTENT_BUY_LONG": ("UP", 1),
            "ORDER_INTENT_SELL_LONG": ("UP", -1),
            "ORDER_INTENT_BUY_SHORT": ("DOWN", 1),
            "ORDER_INTENT_SELL_SHORT": ("DOWN", -1)}


def round_trip_from_rows(rows: List[Mapping[str, Any]], market: str
                         ) -> Dict[str, Any]:
    """{"sells": bool, "ok": bool, ...}: the market's venue trades read as
    signed per-side quantities with the venue's own realized result.

    THE VENUE OMITS `realizedPnl` ON A TRADE THAT REALIZES NOTHING. LIVE
    2026-11-26: the UConn buy row carried none and the sale row carried the
    whole -20.63 (the sports audit counts 1,203 of 1,209 trade rows without
    it). So the trades are replayed in time order against the venue's NET
    position (UP - DOWN, the venue nets the two outcomes): a trade that
    only moves the net AWAY from zero opens or adds and realizes nothing,
    and a missing figure there is 0; a trade that moves it TOWARD zero (or
    through it) closes, and must carry the venue's figure or the form
    refuses.

    `sells` False: no sale was found and the round-trip form does not apply
    (the exact forms decide). `ok` True only when every trade row is
    readable (intent, executed shares, time, trade id), every closing trade
    carries realizedPnl, no trade id repeats, and the net position on both
    sides is exactly zero at the end."""
    mine = [r for r in rows if CBA._row_market(r) == market
            and str(r.get("kind") or r.get("type") or "").strip().lower()
            in CBA.FILL_KINDS]
    parsed: List[Dict[str, Any]] = []
    sells = False
    problem: Optional[str] = None
    seen: set = set()
    for r in mine:
        b = CBA._payload(r)
        ours = CBA._exec_objects(b) if isinstance(b, Mapping) else []
        order = (ours[0].get("order") if ours and isinstance(
            ours[0].get("order"), Mapping) else None)
        intent = str((order or {}).get("intent") or "").strip().upper()
        side_dir = _INTENTS.get(intent)
        if side_dir and side_dir[1] < 0:
            sells = True
        qty = CBA._d(CBA._first_present(ours, CBA.EXEC_QTY_KEYS)) \
            if ours else None
        rp = CBA._d(b.get("realizedPnl")) if isinstance(b, Mapping) else None
        tid = str((b or {}).get("id") or (b or {}).get("tradeId") or "")
        t = row_time(r)
        if problem is None:
            if side_dir is None:
                problem = "TRADE_INTENT_UNREADABLE"
            elif qty is None or qty <= 0:
                problem = "TRADE_QTY_UNREADABLE"
            elif not tid:
                problem = "TRADE_ID_MISSING"
            elif tid in seen:
                problem = "TRADE_ID_REPEATED"
            elif t is None:
                problem = "TRADE_TIME_UNREADABLE"
        if problem is not None:
            continue
        seen.add(tid)
        parsed.append({"t": t, "tid": tid, "side": side_dir[0],
                       "sign": side_dir[1], "qty": qty, "rp": rp,
                       "intent": intent,
                       "vid": str((order or {}).get("id") or "") or None,
                       "manual": (order or {}).get("manualOrderIndicator")})
    if not sells:
        return {"sells": False, "ok": False, "reason": "NO_SALE_FOUND"}
    if problem is not None:
        return {"sells": True, "ok": False, "reason": problem}
    parsed.sort(key=lambda f: f["t"])
    net = {"UP": D(0), "DOWN": D(0)}
    realized = D(0)
    fills: List[Dict[str, Any]] = []
    for f in parsed:
        before = net["UP"] - net["DOWN"]
        net[f["side"]] += f["sign"] * f["qty"]
        after = net["UP"] - net["DOWN"]
        opening = abs(after) > abs(before) and (before == 0 or
                                                (after > 0) == (before > 0))
        rp = f["rp"]
        if rp is None:
            if not opening:
                return {"sells": True, "ok": False,
                        "reason": "CLOSING_TRADE_WITHOUT_REALIZED_PNL",
                        "trade_id": f["tid"]}
            rp = D(0)
        realized += rp
        fills.append({"trade_id": f["tid"], "venue_order_id": f["vid"],
                      "intent": f["intent"], "side": f["side"],
                      "qty": str(f["qty"]), "realized_pnl": str(rp),
                      "realized_pnl_on_row": f["rp"] is not None,
                      "opening": opening, "t": f["t"].isoformat(),
                      "manual_indicator": f["manual"]})
    if net["UP"] < 0 or net["DOWN"] < 0:
        return {"sells": True, "ok": False, "reason": "SOLD_MORE_THAN_BOUGHT",
                "venue_net": {k: str(v) for k, v in net.items()}}
    if net["UP"] - net["DOWN"] != 0:
        # the venue NETS the two outcomes: a market is closed when its net
        # position is zero (a YES and an equal NO held together were netted
        # away at the venue by the closing trade, which carried the result)
        return {"sells": True, "ok": False,
                "reason": "POSITION_OPEN_AT_SETTLEMENT",
                "venue_net": {k: str(v) for k, v in net.items()}}
    return {"sells": True, "ok": True, "realized": str(realized),
            "fills": fills, "venue_net": {k: "0" for k in net},
            "gross_bought": {k: str(v) for k, v in net.items()},
            "all_manual": bool(fills) and all(
                f["manual_indicator"] == "MANUAL_ORDER_INDICATOR_MANUAL"
                for f in fills)}


def round_trip_state(rec: Mapping[str, Any]) -> Tuple[int, bool]:
    """(attempts, final) spent by THIS reader. Anything an older reader
    recorded (or a record without a reader version) counts as nothing."""
    try:
        reader = int(rec.get("round_trip_reader") or 0)
    except (TypeError, ValueError):
        reader = 0
    if reader != ROUND_TRIP_READER:
        return 0, False
    return (int(rec.get("round_trip_attempts") or 0),
            bool(rec.get("round_trip_final")))


def round_trip_retry(rec: Mapping[str, Any]) -> bool:
    """An exhausted market is read again for the round-trip form until that
    form (this reader) has had its own bounded attempts or has ruled itself
    out."""
    n, final = round_trip_state(rec)
    return not final and n < MAX_ROUND_TRIP_ATTEMPTS


def _feed_counts(st: Mapping[str, Any]) -> Dict[str, Any]:
    out = {"switch_on": sports_settle_enabled(), "PENDING": 0,
           "CONFIRMED": 0, "CONTRADICTED": 0}
    for row in (st.get("retired_markets") or {}).values():
        if isinstance(row, Mapping) and \
                row.get("pnl_provenance") == FEED_SETTLEMENT:
            k = str((row.get("sibling_feed_settlement") or {}).get(
                "venue_confirmation") or "PENDING")
            k = k if k in ("CONFIRMED", "CONTRADICTED") else "PENDING"
            out[k] += 1
    return out


class Attestor:
    """The paced pass. Holds only the in-flight walk in memory; everything
    that must survive a restart is in the store's durable record."""

    def __init__(self) -> None:
        self.walk: Optional[Walk] = None
        self.last_step = 0.0
        self.next_allowed = 0.0
        self.last_error: Optional[str] = None
        self.steps = 0
        self.last_result: List[Dict[str, Any]] = []
        #: incremental mode only (`l5_activity_index`, OFF by default)
        self._idx: Optional[AIX.ActivityIndex] = None
        self._bg: Optional[AIX.FeedWalk] = None
        self.last_incremental: Optional[Dict[str, Any]] = None
        #: markets the index could not attest: the FULL walk decides them,
        #: and only the full walk spends their attempts
        self._defer: set = set()
        self._parked: Optional[Walk] = None
        #: shadow mode only: the head walk, the halves of comparisons
        #: waiting for each other, and counters for the heartbeat
        self._shadow_head: Optional[AIX.FeedWalk] = None
        self._shadow_next = 0.0
        self._shadow: Dict[str, Dict[str, Any]] = {}
        self.shadow_counts: Dict[str, int] = {
            "compared": 0, "agree": 0, "disagree": 0, "unsafe": 0,
            "index_unusable_ticks": 0, "full_without_index": 0}
        self.shadow_last: Optional[Dict[str, Any]] = None
        self._event_seen: Optional[Tuple[Any, Any]] = None
        self._refusal_logged = False

    def step(self, store: Any, transport: Any, now: float) -> Dict[str, Any]:
        try:
            return self._step(store, transport, now)
        finally:
            if self._idx is not None:
                self._index_events()

    def _step(self, store: Any, transport: Any, now: float
              ) -> Dict[str, Any]:
        fix = getattr(store, "repair_round_trips_inside_cash_anchor", None)
        if callable(fix):
            repaired = fix(reader=ROUND_TRIP_READER)
            if repaired:
                self.last_result = [dict(r, repaired=True) for r in repaired]
        if transport is None:
            return {"idle": "NO_TRANSPORT"}
        if now < self.next_allowed or now - self.last_step < STEP_INTERVAL_S:
            return {"idle": "PACED"}
        self.last_step = now
        mode = AIX.mode()
        if mode == AIX.LIVE:
            got = self._step_incremental(store, transport, now)
            if got is not None:
                return got
        elif self.walk is not None and not isinstance(self.walk, Walk):
            self.walk = None            # the switch went off mid-read
        if mode == AIX.OFF and AIX.refused() and not self._refusal_logged:
            self._refusal_logged = True
            _emit(REFUSED_LINE, {"requested": AIX.TOKEN,
                                 "missing": AIX.CLEARED_ENV,
                                 "acting_as": AIX.OFF})
        shadow = mode == AIX.SHADOW
        if shadow:
            self._shadow_tick(store, transport, now)
        if self.walk is None:
            cands = candidates(store)
            if not cands:
                if shadow:
                    return self._shadow_idle(store, transport, now)
                return {"idle": "NO_CANDIDATES"}
            # WALL CLOCK, not the tick's `now`: the walk's start is compared
            # with the rows' retirement stamps, which are wall-clock.
            self.walk = Walk([m for _t, m in cands[:MAX_MARKETS_PER_WALK]],
                             started_at=dt.datetime.now(dt.timezone.utc))
            if mode in (AIX.LIVE, AIX.SHADOW):
                idx = self._index(store)
                if idx is not None and not idx.latched():
                    # it reads from the head; if it reaches `eof` it also
                    # builds (or verifies) the durable index
                    self.walk.tap = idx.new_walk(
                        "full", started_at=self.walk.started_at)
                    if shadow and self._bg is not None:
                        self._bg = None     # the full walk builds/verifies
                self._defer.difference_update(self.walk.markets)
        w = self.walk
        self.steps += 1
        if not w.sufficient and w.ended is None:
            w.step(transport, PAGES_PER_STEP)
            self._tap_done(w)
        if not w.sufficient:
            if w.ended is None:
                return {"walking": w.proof()}
            if str(w.ended).startswith("error"):
                # a transport fault (a 429, a timeout) is not evidence about
                # any market: no attempt is spent, the walk is dropped and
                # retried after a back-off.
                self.last_error = w.ended
                self.walk = None
                self.next_allowed = now + ERROR_BACKOFF_S
                return {"walk_failed": w.ended}
            # stopped short with no proof: every market keeps its bound and
            # spends one attempt.
            out = []
            for m in w.markets:
                got = self._refuse(store, m, "WALK_INSUFFICIENT:%s"
                                   % w.ended)
                out.append(got)
                if shadow:
                    self._shadow_full(store, m, got)
            self.walk = None
            self.last_result = out
            return {"refused": out}
        return self._evaluate_walk(store, w)

    def _evaluate_walk(self, store: Any, w: Any) -> Dict[str, Any]:
        out = []
        for m in w.markets:
            if m in w.evaluated:
                continue
            if len(out) >= MAX_CORRECTIONS_PER_STEP:
                break
            w.evaluated.add(m)
            if isinstance(w, IndexWalk):
                out.append(self._evaluate_from_index(store, w, m))
            else:
                got = self._evaluate(store, w, m)
                out.append(got)
                if AIX.mode() == AIX.SHADOW:
                    self._shadow_full(store, m, got)
        if all(m in w.evaluated for m in w.markets):
            self.walk = None
        self.last_result = out
        return {"evaluated": out}

    # ------------------------------------------------- incremental (flagged)
    def _index(self, store: Any) -> Optional[AIX.ActivityIndex]:
        if self._idx is None:
            p = AIX.path_for(store)
            if p is None:
                return None
            self._idx = AIX.ActivityIndex(p)
        return self._idx

    def _evaluate_from_index(self, store: Any, w: "IndexWalk",
                             market: str) -> Dict[str, Any]:
        """The ordinary evaluation, on the index's rows. Only a CORRECTION
        is taken from it: any other outcome writes nothing -- no attempt,
        no ruling-out -- and the market is handed to the full walk, which
        decides it exactly as without the switch."""
        proxy = _NoAttempts(store)
        got = self._evaluate(proxy, w, market)
        if got.get("attested") or got.get("skipped"):
            return got
        self._defer.add(market)
        return dict(got, deferred_to_full_walk=True,
                    attempt_not_spent=True)

    def _tap_done(self, w: Any) -> None:
        """A legacy walk that reached the venue's `eof` from the head is a
        full read: it builds the index, or verifies the one there is."""
        tap = getattr(w, "tap", None)
        if tap is None or w.ended is None:
            return
        w.tap = None
        if tap.ended != "eof" or self._idx is None:
            return
        self.last_incremental = {"tap": self._idx.verify(tap)}
        self._save(self._idx)

    @staticmethod
    def _save(idx: AIX.ActivityIndex) -> bool:
        """Persist the index. A failure (disk full, read-only volume) must
        never wedge the pass: the index is marked unusable in memory (any
        doubt -> the full walk) and the caller has already dropped the walk
        it was holding."""
        try:
            idx.save()
            return True
        except Exception as exc:                               # noqa: BLE001
            idx.break_chain("INDEX_SAVE_FAILED:%s" % type(exc).__name__)
            return False

    def _step_incremental(self, store: Any, transport: Any, now: float
                          ) -> Optional[Dict[str, Any]]:
        """None hands the tick to the full walk (the default path).

        A full walk in flight (the index was unusable when it began, or it
        decides markets the index deferred) is PARKED while a settlement the
        index can serve is read from the head, and resumed afterwards -- a
        sixteen-minute walk never makes a new settlement wait behind it."""
        idx = self._index(store)
        if idx is None:
            return None
        w = self.walk
        if isinstance(w, IndexWalk):
            return self._evaluate_walk(store, w)
        if isinstance(w, AIX.FeedWalk):
            return self._advance_head(store, transport, now, idx, w)
        busy = w.mset if isinstance(w, Walk) else (
            self._parked.mset if self._parked is not None else set())
        cands = candidates(store) if (idx.usable() or w is None) else []
        bound: List[str] = []
        if idx.usable():
            # only rows AT THE BOUND are read from the index; a row settled
            # from the sports feed, one the index could not attest, or one a
            # full walk already holds, is left to the full walk
            retired = (getattr(store, "state", {}) or {}).get(
                "retired_markets") or {}
            bound = [m for _t, m in cands if m not in self._defer
                     and m not in busy
                     and (retired.get(m) or {}).get("pnl_provenance")
                     == UPPER_BOUND]
        if bound:
            if isinstance(w, Walk):
                self._parked, self.walk = w, None
            if self._bg is not None and self._bg.mode == "head":
                self._bg = None         # one head walk at a time
            self.walk = idx.new_walk(
                "head", markets=bound[:MAX_MARKETS_PER_WALK],
                started_at=dt.datetime.now(dt.timezone.utc))
            return self._advance_head(store, transport, now, idx, self.walk)
        if isinstance(w, Walk):
            return None                 # the full walk continues
        if self._parked is not None:
            self.walk, self._parked = self._parked, None
            return None                 # resume it
        if cands:
            self._bg = None             # the full walk will build/verify
            return None
        return self._maintain(transport, now, idx)

    def _advance_head(self, store: Any, transport: Any, now: float,
                      idx: AIX.ActivityIndex, w: AIX.FeedWalk
                      ) -> Dict[str, Any]:
        self.steps += 1
        w.step(transport, PAGES_PER_STEP)
        if w.ended is not None and str(w.ended).startswith("error"):
            # a transport fault is not evidence about any market
            self.last_error = w.ended
            self.walk = None
            self.next_allowed = now + ERROR_BACKOFF_S
            return {"walk_failed": w.ended, "incremental": True}
        if w.broken is not None:
            # NOT evidence about any market either: no attempt is spent. The
            # index is unusable until a new base; the full walk serves.
            self.walk = None
            idx.break_chain(w.broken)
            self._save(idx)
            self.last_incremental = {"chain_broken": w.proof()}
            return {"incremental_chain_broken": w.broken,
                    "walk": w.proof()}
        if w.closed_at is None:
            return {"walking": w.proof()}
        self.walk = None                # never merged twice
        merged = idx.merge_head(w)
        if merged["added"] or merged["superseded"] or idx.latched():
            if not self._save(idx):
                self.last_incremental = {"save_failed": True,
                                         "head": merged}
                return {"incremental_save_failed": True}
        self.last_incremental = {"head": merged, "walk": w.proof()}
        if idx.latched():
            self.walk = None
            return {"incremental_latched": idx.data.get("anomaly")}
        iw = IndexWalk(w.markets, started_at=w.started_at,
                       rows=idx.rows_for(w.markets), head=w.proof(),
                       index={k: idx.data.get(k) for k in
                              ("base", "chain", "verified")})
        self.walk = iw
        return self._evaluate_walk(store, iw)

    def _maintain(self, transport: Any, now: float,
                  idx: AIX.ActivityIndex, *, backoff: bool = True
                  ) -> Dict[str, Any]:
        """Idle only: build the base, verify it, keep the head fresh.
        `backoff` False (shadow) never touches the full walk's pacing."""
        idle: Dict[str, Any] = {"idle": "NO_CANDIDATES"}
        if idx.latched():
            return idle
        bg = self._bg
        if bg is None:
            wall = dt.datetime.now(dt.timezone.utc)
            last_v = parse_time(idx.data.get("last_verified_at"))
            last_h = parse_time(idx.data.get("last_head_at"))
            if not idx.has_base() or \
                    int(idx.data.get("verified") or 0) < AIX.MIN_VERIFICATIONS \
                    or last_v is None \
                    or (wall - last_v).total_seconds() >= AIX.REBASE_S:
                bg = idx.new_walk("full")
            elif last_h is None or \
                    (wall - last_h).total_seconds() >= AIX.HEAD_REFRESH_S:
                bg = idx.new_walk("head")
            else:
                return idle
            self._bg = bg
        bg.step(transport, PAGES_PER_STEP)
        if bg.ended is not None and str(bg.ended).startswith("error"):
            self._bg = None
            if backoff:
                self.next_allowed = now + ERROR_BACKOFF_S
            else:
                self._shadow_next = now + ERROR_BACKOFF_S
            return dict(idle, maintenance_failed=bg.ended)
        if bg.mode == "head":
            if bg.broken is not None:
                self._bg = None
                idx.break_chain(bg.broken)
                self._save(idx)
            elif bg.closed_at is not None:
                self._bg = None
                merged = idx.merge_head(bg)
                self.last_incremental = {"head": merged}
                if merged["added"] or merged["superseded"] or idx.latched():
                    self._save(idx)
        elif bg.ended == "eof":
            self._bg = None
            self.last_incremental = {"verify": idx.verify(bg)}
            self._save(idx)
        elif bg.ended is not None:
            self._bg = None             # incomplete: nothing learned
        return dict(idle, maintenance=bg.proof())

    # ---------------------------------------------------------- shadow mode
    @staticmethod
    def _outcome(got: Mapping[str, Any]) -> str:
        if got.get("attested"):
            return "attested"
        if got.get("confirmed"):
            return "confirmed"
        if got.get("skipped"):
            return "skipped:%s" % got.get("skipped")
        return "refused:%s" % got.get("reason")

    @staticmethod
    def _pnl(got: Mapping[str, Any], store: Any, market: str
             ) -> Optional[str]:
        if not (got.get("attested") or got.get("confirmed")):
            return None
        v = got.get("new_pnl")
        if v is None:
            row = (((getattr(store, "state", {}) or {}).get(
                "retired_markets") or {}).get(market)) or {}
            v = row.get("settlement_pnl") if isinstance(row, Mapping) \
                else None
        return None if v is None else str(v)

    @staticmethod
    def _settled_at(store: Any, market: str) -> Optional[dt.datetime]:
        row = (((getattr(store, "state", {}) or {}).get(
            "retired_markets") or {}).get(market))
        return parse_time(row.get("t")) if isinstance(row, Mapping) else None

    def _shadow_bound(self, store: Any) -> List[str]:
        """Markets at the bound a live index would read (same filter as
        `_step_incremental`), without a pending index result."""
        retired = (getattr(store, "state", {}) or {}).get(
            "retired_markets") or {}
        return [m for _t, m in candidates(store)
                if (retired.get(m) or {}).get("pnl_provenance") == UPPER_BOUND
                and "index" not in (self._shadow.get(m) or {})]

    def _shadow_tick(self, store: Any, transport: Any, now: float) -> None:
        """Start or advance the shadow head walk; on close, merge it into
        the index (exactly as live) and evaluate its markets on a sandbox.
        Writes nothing to the store; never touches the full walk, its pacing
        or its error. Any fault is swallowed: shadow can never stop a tick."""
        try:
            idx = self._index(store)
            if idx is None:
                return
            hw = self._shadow_head
            if hw is None:
                if now < self._shadow_next or idx.latched():
                    return
                bound = self._shadow_bound(store)
                if not bound:
                    return
                if not idx.usable():
                    self.shadow_counts["index_unusable_ticks"] += 1
                    return
                if self._bg is not None and self._bg.mode == "head":
                    self._bg = None         # one head walk at a time
                hw = idx.new_walk(
                    "head", markets=bound[:MAX_MARKETS_PER_WALK],
                    started_at=dt.datetime.now(dt.timezone.utc))
                self._shadow_head = hw
            hw.step(transport, PAGES_PER_STEP)
            if hw.ended is not None and str(hw.ended).startswith("error"):
                self._shadow_head = None
                self._shadow_next = now + ERROR_BACKOFF_S
                return
            if hw.broken is not None:
                self._shadow_head = None
                idx.break_chain(hw.broken)
                self._save(idx)
                self.last_incremental = {"chain_broken": hw.proof()}
                return
            if hw.closed_at is None:
                return
            self._shadow_head = None
            merged = idx.merge_head(hw)
            if merged["added"] or merged["superseded"] or idx.latched():
                if not self._save(idx):
                    return
            self.last_incremental = {"head": merged, "walk": hw.proof()}
            if idx.latched():
                return
            iw = IndexWalk(hw.markets, started_at=hw.started_at,
                           rows=idx.rows_for(hw.markets), head=hw.proof(),
                           index={k: idx.data.get(k) for k in
                                  ("base", "chain", "verified")})
            sb = _NoAttempts(_Sandbox(store).inner)
            for m in hw.markets:
                got = self._evaluate(sb, iw, m)
                if got.get("skipped") == "RETIRED_AFTER_WALK" or \
                        got.get("skipped") == "NO_LONGER_AT_BOUND":
                    continue
                self._shadow_put(store, m, "index", {
                    "outcome": self._outcome(got),
                    "pnl": self._pnl(got, sb, m),
                    "at": dt.datetime.now(dt.timezone.utc),
                    "head_pages": hw.pages})
        except Exception:                                      # noqa: BLE001
            self._shadow_head = None
            self._shadow_next = now + ERROR_BACKOFF_S

    def _shadow_idle(self, store: Any, transport: Any, now: float
                     ) -> Dict[str, Any]:
        """No full-walk candidates: keep the index (base, verification,
        head refresh) exactly as live does -- never while a shadow head walk
        is open, and never touching the full walk's pacing."""
        idle: Dict[str, Any] = {"idle": "NO_CANDIDATES"}
        try:
            idx = self._index(store)
            if idx is None or self._shadow_head is not None or \
                    now < self._shadow_next:
                return idle
            return self._maintain(transport, now, idx, backoff=False)
        except Exception:                                      # noqa: BLE001
            self._bg = None
            return idle

    def _shadow_full(self, store: Any, market: str,
                     got: Mapping[str, Any]) -> None:
        """The full walk's half of a comparison. Never raises."""
        try:
            if got.get("skipped") == "RETIRED_AFTER_WALK":
                return                  # not decided yet: the next walk is
            rec = self._shadow.get(market)
            hw = self._shadow_head
            if (rec is None or "index" not in rec) and not (
                    hw is not None and market in hw.markets):
                self.shadow_counts["full_without_index"] += 1
                return
            self._shadow_put(store, market, "full", {
                "outcome": self._outcome(got),
                "pnl": self._pnl(got, store, market),
                "at": dt.datetime.now(dt.timezone.utc)})
        except Exception:                                      # noqa: BLE001
            pass

    def _shadow_put(self, store: Any, market: str, half: str,
                    val: Dict[str, Any]) -> None:
        rec = self._shadow.setdefault(market, {})
        rec[half] = val
        if "settled" not in rec:
            rec["settled"] = self._settled_at(store, market)
        if "index" in rec and "full" in rec:
            self._shadow.pop(market, None)
            self._shadow_log(market, rec)
        while len(self._shadow) > SHADOW_PENDING_MAX:
            self._shadow.pop(next(iter(self._shadow)))

    def _shadow_log(self, market: str, rec: Mapping[str, Any]) -> None:
        ix, fu, st = rec["index"], rec["full"], rec.get("settled")

        def lat(at: dt.datetime) -> Optional[float]:
            return None if st is None else round(
                (at - st).total_seconds(), 1)

        def same(a: Optional[str], b: Optional[str]) -> bool:
            if a is None or b is None:
                return a is None and b is None
            try:
                return D(a) == D(b)
            except (ArithmeticError, ValueError):
                return a == b
        agree = ix["outcome"] == fu["outcome"] and same(ix["pnl"], fu["pnl"])
        # what live mode would have WRITTEN that the full walk would not
        unsafe = (not agree) and ix["outcome"] == "attested"
        line = {"market": market, "index_outcome": ix["outcome"],
                "index_pnl": ix["pnl"], "full_outcome": fu["outcome"],
                "full_pnl": fu["pnl"], "agree": agree,
                "live_would_write_differently": unsafe,
                "index_latency_s": lat(ix["at"]),
                "full_latency_s": lat(fu["at"]),
                "index_head_pages": ix.get("head_pages"),
                "labels": "shadow: the index wrote nothing; the full walk "
                          "is the only writer"}
        c = self.shadow_counts
        c["compared"] += 1
        c["agree" if agree else "disagree"] += 1
        if unsafe:
            c["unsafe"] += 1
        self.shadow_last = {k: line[k] for k in
                            ("market", "agree", "index_outcome",
                             "full_outcome")}
        _emit(SHADOW_LINE, line)

    def _index_events(self) -> None:
        """Log an index anomaly, latch or chain break once, when it first
        appears (shadow and live). Never raises."""
        try:
            d = self._idx.data
            key = ((d.get("anomaly") or {}).get("reason"),
                   (d.get("chain_broken") or {}).get("reason"))
            if key == self._event_seen:
                return
            first = self._event_seen is None
            self._event_seen = key
            if first and key == (None, None):
                return
            _emit(INDEX_EVENT_LINE, {
                "mode": AIX.mode(), "anomaly": d.get("anomaly"),
                "chain_broken": d.get("chain_broken"),
                "verified": d.get("verified"),
                "latched": bool(d.get("anomaly")),
                "load_error": self._idx.load_error})
        except Exception:                                      # noqa: BLE001
            pass

    def _refuse(self, store: Any, market: str, reason: str) -> Dict[str, Any]:
        row = (((getattr(store, "state", {}) or {}).get("retired_markets")
                or {}).get(market))
        if isinstance(row, Mapping) and \
                row.get("pnl_provenance") == FEED_SETTLEMENT:
            # a feed-settled row is never put back at the bound by a walk
            # that proved nothing: one confirmation attempt is spent
            got = store.note_sibling_feed_confirm_attempt(
                market, reason="CONFIRM:%s" % reason)
            return {"market": market, "confirmed": False,
                    "reason": "CONFIRM:%s" % reason,
                    "confirm_attempts": got.get("confirm_attempts")}
        rec = (((getattr(store, "state", {}) or {}).get(STATE_KEY) or {})
               .get("markets") or {}).get(market) or {}
        final = int(rec.get("attempts") or 0) + 1 >= MAX_ATTEMPTS
        store.note_venue_cost_attempt(market, reason=reason, final=final)
        return {"market": market, "attested": False, "reason": reason,
                "final": final}

    def _evaluate(self, store: Any, w: Walk, market: str) -> Dict[str, Any]:
        try:
            row = ((store.state.get("retired_markets") or {}).get(market))
            is_feed = isinstance(row, Mapping) and \
                row.get("pnl_provenance") == FEED_SETTLEMENT
            if not isinstance(row, Mapping) or (
                    row.get("pnl_provenance") != UPPER_BOUND and not is_feed):
                return {"market": market, "skipped": "NO_LONGER_AT_BOUND"}
            rt = parse_time(row.get("t"))
            if rt is None:
                return self._refuse(store, market, "RETIRED_T_UNREADABLE")
            if rt > w.started_at:
                # retired after the walk began: its fills may be newer than
                # the first page. Not an attempt; the next walk covers it.
                return {"market": market, "skipped": "RETIRED_AFTER_WALK"}
            if is_feed:
                return self._confirm_feed(store, w, market)
            rt = round_trip_from_rows(w.rows, market)
            if rt.get("sells"):
                return self._evaluate_round_trip(store, w, market, rt)
            rec0 = (((getattr(store, "state", {}) or {}).get(STATE_KEY) or {})
                    .get("markets") or {}).get(market) or {}
            if rec0.get("status") == "UPPER_BOUND_KEPT" and \
                    not sibling_retry(market, rec0, settled_t=row.get("t")):
                # re-read only for the round-trip form, which does not
                # apply: rule it out for good, spend nothing else
                store.note_venue_cost_attempt(
                    market, reason=None, final=True,
                    count_attempt=False, round_trip_final=True,
                    round_trip_reader=ROUND_TRIP_READER)
                return {"market": market, "attested": False,
                        "reason": "ROUND_TRIP:NO_SALE_FOUND", "final": True}
            got = legs_from_rows(w.rows, market)
            if not got.get("ok"):
                return self._refuse(store, market, str(got.get("reason")))
            out = store.attest_retired_market_cost(
                market, legs=got["legs"], walk=w.proof(),
                correction_id="venue-attest|%s" % market)
            if out.get("attested"):
                return {"market": market, "attested": True,
                        "old_pnl": out.get("old_pnl"),
                        "new_pnl": out.get("new_pnl"),
                        "delta": out.get("delta")}
            if str(out.get("reason")) == QTY_REASON and sibling_enabled() \
                    and not isinstance(store, _NoAttempts) \
                    and _strategy_of(market) is not None \
                    and sibling_in_scope(market, row.get("t")):
                return self._evaluate_sibling(store, w, market, got)
            return self._refuse(store, market, str(out.get("reason")))
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            try:
                return self._refuse(store, market,
                                    "EXCEPTION:%s" % type(exc).__name__)
            except BaseException:                              # noqa: BLE001
                return {"market": market, "attested": False,
                        "reason": "EXCEPTION:%s" % type(exc).__name__}

    def _confirm_feed(self, store: Any, w: Walk, market: str
                      ) -> Dict[str, Any]:
        """A row settled from the sports feed, read against the venue's own
        trades. Confirms (consuming the trade ids once) or contradicts (the
        row becomes unresolved: fail closed). Never re-applies the row and
        moves no money. Unreadable walk rows spend one bounded attempt."""
        rt = round_trip_from_rows(w.rows, market)
        if rt.get("sells"):
            # the sports controller only buys: a sale in its market is not
            # in its feed
            return self._contradict(store, w, market,
                                    "VENUE_SALE_IN_MARKET")
        got = legs_from_rows(w.rows, market)
        if not got.get("ok"):
            if got.get("reason") == "NO_VENUE_FILLS_FOUND":
                return self._contradict(store, w, market,
                                        "NO_VENUE_FILLS_FOUND")
            return self._refuse(store, market, str(got.get("reason")))
        out = store.confirm_sibling_feed_settlement(
            market, venue_legs=got["legs"], walk=w.proof())
        return dict(out, form=FEED_SETTLEMENT)

    def _contradict(self, store: Any, w: Walk, market: str,
                    reason: str) -> Dict[str, Any]:
        out = store.confirm_sibling_feed_settlement(
            market, venue_legs={}, walk=w.proof(), contradiction=reason)
        return dict(out, form=FEED_SETTLEMENT)

    def _evaluate_round_trip(self, store: Any, w: Walk, market: str,
                             rt: Mapping[str, Any]) -> Dict[str, Any]:
        """See ROUND_TRIP_FORM. Every outcome but a correction spends one
        ROUND-TRIP attempt and leaves the bound exactly where it was."""
        out: Mapping[str, Any] = {}
        if rt.get("ok"):
            out = store.attest_retired_round_trip(
                market, round_trip=rt, walk=w.proof(),
                correction_id="venue-round-trip|%s" % market)
            if out.get("attested"):
                return {"market": market, "attested": True,
                        "form": ROUND_TRIP_FORM,
                        "old_pnl": out.get("old_pnl"),
                        "new_pnl": out.get("new_pnl"),
                        "delta": out.get("delta")}
        reason = "ROUND_TRIP:%s" % (out.get("reason") or rt.get("reason"))
        rec = (((getattr(store, "state", {}) or {}).get(STATE_KEY) or {})
               .get("markets") or {}).get(market) or {}
        n = round_trip_state(rec)[0] + 1
        final = n >= MAX_ROUND_TRIP_ATTEMPTS
        store.note_venue_cost_attempt(market, reason=reason, final=True,
                                      count_attempt=False,
                                      round_trip_attempts=n,
                                      round_trip_final=final,
                                      round_trip_reader=ROUND_TRIP_READER)
        return {"market": market, "attested": False, "reason": reason,
                "round_trip_attempts": n, "final": final}

    def _evaluate_sibling(self, store: Any, w: Walk, market: str,
                          got: Mapping[str, Any]) -> Dict[str, Any]:
        """The same venue fills, with the other strategy's ledger beside
        them. Every outcome but a correction spends one SIBLING attempt and
        leaves the bound exactly where it was."""
        ev = sibling_evidence(market)
        if ev.get("ok"):
            out = store.attest_retired_market_cost(
                market, legs=got["legs"], walk=w.proof(),
                correction_id="venue-attest|%s" % market,
                sibling=ev["evidence"])
            if out.get("attested"):
                return {"market": market, "attested": True,
                        "form": "VENUE_FILLS_EQUAL_SIBLING_LEDGER",
                        "old_pnl": out.get("old_pnl"),
                        "new_pnl": out.get("new_pnl"),
                        "delta": out.get("delta")}
            reason = "%s:SIBLING:%s" % (QTY_REASON, out.get("sibling")
                                        or out.get("reason"))
        else:
            reason = "%s:SIBLING:%s" % (QTY_REASON, ev.get("reason"))
        rec = (((getattr(store, "state", {}) or {}).get(STATE_KEY) or {})
               .get("markets") or {}).get(market) or {}
        n = int(rec.get("sibling_attempts") or 0) + 1
        final = n >= MAX_SIBLING_ATTEMPTS
        store.note_venue_cost_attempt(market, reason=reason, final=final,
                                      count_attempt=False,
                                      sibling_attempts=n)
        return {"market": market, "attested": False, "reason": reason,
                "sibling_attempts": n, "final": final}

    def _heartbeat_incremental(self) -> Dict[str, Any]:
        mode = AIX.mode()
        if mode == AIX.LIVE:
            return {"incremental": dict(
                (self._idx.summary() if self._idx is not None
                 else {"enabled": True, "usable": False}),
                last=self.last_incremental)}
        if mode == AIX.SHADOW:
            return {"incremental": dict(
                {"mode": AIX.SHADOW},
                **(self._idx.brief() if self._idx is not None else {}),
                shadow=dict(self.shadow_counts,
                            pending=len(self._shadow),
                            last=self.shadow_last))}
        if AIX.refused():
            return {"incremental": {"mode": AIX.REFUSED,
                                    "missing": AIX.CLEARED_ENV}}
        return {}

    def heartbeat(self, store: Any) -> Dict[str, Any]:
        st = getattr(store, "state", {}) or {}
        floor = retro_floor_day()
        book = ((st.get(STATE_KEY) or {}).get("markets") or {})
        recs = [r for r in (st.get("cost_basis_corrections") or [])
                if isinstance(r, Mapping)
                and r.get("kind") == "VENUE_ATTESTED_MARKET_COST"]
        delta = D(0)
        for r in recs:
            d = CBA._d(r.get("delta"))
            if d is not None:
                delta += d
        reasons: Dict[str, int] = {}
        pending = kept = before_floor = 0
        for m, row in (st.get("retired_markets") or {}).items():
            if not isinstance(row, Mapping) or \
                    row.get("pnl_provenance") != UPPER_BOUND:
                continue
            if str(row.get("t") or "")[:10] < floor:
                before_floor += 1
                continue
            rec = book.get(m) or {}
            if rec.get("status") == "UPPER_BOUND_KEPT":
                kept += 1
            else:
                pending += 1
            why = str(rec.get("last_reason") or "NOT_YET_ATTEMPTED")
            reasons[why] = reasons.get(why, 0) + 1
        return {
            "attested": sum(1 for r in book.values()
                            if isinstance(r, Mapping)
                            and r.get("status") == "CORRECTED"),
            "corrections_applied": len(recs),
            "corrections_delta_usd": str(delta),
            "corrections": [{"market": r.get("market"),
                             "settlement_utc_day": r.get(
                                 "settlement_utc_day"),
                             "old_pnl": r.get("old_pnl"),
                             "new_pnl": r.get("new_pnl"),
                             "delta": r.get("delta")} for r in recs[-12:]],
            "still_upper_bound": {"count": pending + kept,
                                  "pending": pending,
                                  "kept_after_max_attempts": kept,
                                  "reasons": reasons},
            "upper_bound_before_floor_not_in_scope": before_floor,
            # rows settled from the sports feed, by venue-walk outcome
            "sibling_feed_settlements": _feed_counts(st),
            "retro_floor_utc_day": floor,
            "walk": None if self.walk is None else self.walk.proof(),
            "last_error": self.last_error,
            **self._heartbeat_incremental(),
            "labels": ("venue-attested cost basis for settled positions this "
                       "ledger did not open. A correction replaces the $1/"
                       "share bound only where the venue's fills reconcile "
                       "exactly; it stays on the market's settlement day and "
                       "is account-wide realized, NOT verified L5. Anything "
                       "not attested keeps the bound."),
        }
