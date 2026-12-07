"""BTC5m <- the account's private order stream, as a HINT source only.

DEFAULT OFF. Two switches, each enabled only by the exact spelling ON:

  L5_BTC5M_PRIVATE_ORDER_STREAM=ON
      Order events for orders THIS ledger owns are handed to
      `Session.note_order_event(venue_order_id, kind, seq, conn)`, the
      entry point L5_BTC5M_OWN_FILL_WAKE already reads. REQUIRES
      L5_BTC5M_OWN_FILL_WAKE=ON; without it the stream is not started and
      the boot line says why.

  L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW=ON
      Connect and LOG HEALTH ONLY. No event is ever handed to a session,
      whatever else is set, and L5_BTC5M_OWN_FILL_WAKE is not needed. It is
      for validating the wire format on the venue from the disarmed
      resident state (L5_BTC5M_RESIDENT_WHEN_DISARMED) with nothing at
      risk. SHADOW wins when both are ON.

THE CLIENT IS src/pmus_private_ws.py (the sports lineage's `OrderStream`):
same handshake headers, same subscribe frames, same parser. Its socket loop
additionally reports three MEASURED observations to an observer (handshake
time, protocol ping round trip, how a connection closed) and can be asked
to reconnect; none of that sends a frame.

WHAT THE SHADOW RUN PUTS IN THE LOG (all redacted; no id, key or signature):
  * L5_BTC5M_PRIVATE_ORDER_STREAM_FRAME_SHAPE: per frame kind, the FIELD
    NAMES it carries (dotted paths with value types) and the enum words
    seen, each new shape once;
  * L5_BTC5M_PRIVATE_ORDER_STREAM_CLOSE: every connection end, with the
    close code / reason or the refused handshake's HTTP status, and whether
    it reads as a connection-limit or rate-limit signal;
  * in the status line: `measured` (handshake, connect to first frame and
    to first complete snapshot, ping round trip, the venue's own timestamps
    against local receipt), `sequence` (execution ids, duplicates, any
    field that looks like a sequence number and whether it only rises) and
    `verdict` (PASS / FAIL / NOT_OBSERVED per check).
EVERY FIGURE UNDER `measured` IS MEASURED ON THIS PROCESS; a difference
between a venue timestamp and local receipt includes the unmeasured clock
offset between the two machines and says so.

L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW_RECONNECT_S (default unset: never).
SHADOW mode only. A number of seconds, never less than 300: after a healthy
connection has been up that long the client is asked to reconnect, at most
SHADOW_RECONNECTS_MAX times per process, so reconnect and
snapshot-after-reconnect are in the log of one run.
ITS WIRE FORMAT IS UNVALIDATED ON THE VENUE -- its one recorded production
check (29 Nov) saw only `invalid_message` frames and no snapshot, and no
healthy snapshot is on record after the fix that followed. Nothing here
assumes it works.

WHAT AN EVENT MAY DO: nothing but ask for the NEXT RECONCILIATION STEP
sooner, through the own-fill-wake hint path with all of its bounds (one
early step per interval, minimum gap, per-window cap, fail closed on any
uncertain order). It books nothing. Inventory changes only through the
step's own signed poll, exactly as before. The stream sends no REST request
and adds none: the handshake headers are signed locally.

WHEN THE STREAM IS NOT TRUSTWORTHY -- not connected, no complete snapshot
on this connection, an error / invalid_message frame since the last
snapshot, rejected, or no frame or pong inside the client's stale bound --
its events are IGNORED, so the lane is exactly the lane with the stream off
(public-print hints and the 5 s reconciliation). Silence is never read as
"no fills": nothing anywhere waits on, or is skipped because of, the
stream.

THREADS. The client's socket thread only appends (order id, connection,
execution id, kind) to a bounded queue under a lock. The LOOP thread drains
it between steps (`drain`, from the sliced wait), asks the ledger whether
each id is ours there -- the ledger is never touched from the socket thread
-- and calls `Session.note_order_event`. Unowned ids (the account is shared
with other lanes) are dropped and counted; they never reach the session.

SEQUENCE NUMBERS. The venue's frames carry none that this client reads, so
`seq` is this bridge's own count of events handed over on a connection:
  * the same execution id seen again on one connection reuses its number,
    so the hint path counts it as a duplicate, not a second hint;
  * a queue overflow, or events ignored while the stream was untrustworthy,
    skip a number, so the hint path sees a GAP and asks for a
    reconciliation;
  * `conn` is the client's connection number; a change is a RECONNECT in
    the hint path. A reconnect noticed with no event to carry it is
    announced with one event naming an order of ours that is open.

ONE MORE AUTHENTICATED WEBSOCKET from this process (the market-data socket
stays). Whether the venue limits concurrent private connections per API
key is NOT KNOWN from anything in this repository, and other services use
the same account: see the status line's `connections` note.
"""
from __future__ import annotations

import json
import os
import re
import datetime as _dt
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional

STREAM_ENV = "L5_BTC5M_PRIVATE_ORDER_STREAM"
SHADOW_ENV = "L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW"
#: the flag this one depends on (spelled here so this module imports
#: nothing of the runner)
OWN_FILL_WAKE_ENV = "L5_BTC5M_OWN_FILL_WAKE"

SHADOW_RECONNECT_ENV = "L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW_RECONNECT_S"
#: never sooner than this after a connection became healthy
SHADOW_RECONNECT_FLOOR_S = 300.0
#: reconnects asked for per process, at most
SHADOW_RECONNECTS_MAX = 3

MODE_OFF, MODE_HINTS, MODE_SHADOW = "OFF", "HINTS", "SHADOW"

#: a connection that has produced no complete snapshot this long after it
#: opened is reported as such (it was already being ignored)
SNAPSHOT_WAIT_S = 30.0
#: the periodic status line
STATUS_EVERY_S = 60.0
#: events held between two drains; more than this is an overflow (a gap)
QUEUE_MAX = 1000
#: distinct error frames logged in full (redacted) per process
ERROR_FRAMES_LOGGED = 20
#: execution ids remembered per connection for duplicate detection
SEEN_MAX = 2000

KIND_BOOT = "L5_BTC5M_PRIVATE_ORDER_STREAM_BOOT"
KIND_STATUS = "L5_BTC5M_PRIVATE_ORDER_STREAM"
KIND_WS = "L5_BTC5M_PRIVATE_ORDER_STREAM_WS"
KIND_ERROR_FRAME = "L5_BTC5M_PRIVATE_ORDER_STREAM_ERROR_FRAME"
KIND_FRAME_SHAPE = "L5_BTC5M_PRIVATE_ORDER_STREAM_FRAME_SHAPE"
KIND_CLOSE = "L5_BTC5M_PRIVATE_ORDER_STREAM_CLOSE"

#: frame-shape lines per process, field paths kept per frame kind, enum
#: words kept per path, samples kept per measured series, closes kept
SHAPE_LINES_MAX = 40
SHAPE_PATHS_MAX = 160
SHAPE_ENUMS_MAX = 12
SAMPLES_MAX = 500
CLOSES_KEPT = 20
#: a venue timestamp further than this from local receipt is the stamp of
#: an older state (a resting order's creation, say), not of this frame
EVENT_LAG_WINDOW_S = 600.0

MEASURED = "MEASURED"
MEASURED_NOTE = (
    "MEASURED on this process: handshake, first-frame, snapshot and ping "
    "figures use one local monotonic clock. venue_ts_to_receipt_s is the "
    "local wall clock at receipt minus the newest timestamp the frame "
    "carries, so it INCLUDES the unmeasured offset between the venue's "
    "clock and this container's and can be negative. Nothing here is "
    "simulated; nothing here is an order round trip.")

#: an enum word (ORDER_STATE_FILLED): capital words joined by underscores,
#: no digit. The underscore is required: an id can be all capitals.
_ENUM = re.compile(r"^[A-Z]{2,24}(_[A-Z]{1,24}){1,7}$")
_ID_LEAF = re.compile(r"(id|key|token|signature|secret)$", re.I)
_TIME_KEY = re.compile(r"(time|timestamp)$|^ts$|_ts$", re.I)
_SEQ_KEY = re.compile(r"(seq|sequence|offset|version|nonce)", re.I)
#: what a close says when the venue is limiting connections or the call rate
_LIMIT_WORDS = re.compile(
    r"(limit|too many|max\w* conn|quota|throttl|\brate\b|exceed|concurrent)",
    re.I)
#: close codes that are a policy / capacity refusal: 1008 policy violation,
#: 1013 try again later, and the application range a venue defines itself
_LIMIT_CODES = frozenset({1008, 1013})
_LIMIT_HTTP = frozenset({403, 429, 503})

CONNECTIONS_NOTE = (
    "+1 authenticated websocket from this process; whether the venue "
    "limits concurrent private connections per API key is unknown, and "
    "other services share this account")

#: anything that could be an id, a key, a signature or a token: a run of
#: 12+ id characters holding at least one digit. Error words such as
#: invalid_message and enum names such as SUBSCRIPTION_TYPE_ORDER survive.
_SECRETISH = re.compile(r"(?=[A-Za-z0-9_\-+/=]*\d)[A-Za-z0-9_\-+/=]{12,}")
_SENSITIVE_KEY = re.compile(
    r"(id|key|sig|token|secret|auth|slug|account|user|owner)", re.I)
_PLAIN_KEYS = frozenset({"conn_id", "valid", "invalid"})


def _on(name: str, env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get(name) or "").strip() == "ON"


def mode(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """{"mode": OFF | HINTS | SHADOW, "why": ...}. Exact spelling ON only."""
    if _on(SHADOW_ENV, env):
        return {"mode": MODE_SHADOW,
                "why": "health logging only; no event reaches a session"}
    if not _on(STREAM_ENV, env):
        return {"mode": MODE_OFF, "why": "%s is not ON" % STREAM_ENV}
    if not _on(OWN_FILL_WAKE_ENV, env):
        return {"mode": MODE_OFF,
                "why": "%s=ON requires %s=ON, which is not set: stream "
                       "not started" % (STREAM_ENV, OWN_FILL_WAKE_ENV)}
    return {"mode": MODE_HINTS,
            "why": "owned order events become own-fill-wake hints"}


def configured(env: Optional[Mapping[str, str]] = None) -> bool:
    """Was either switch given ANY value? (Unset: nothing is even logged.)"""
    e = os.environ if env is None else env
    return bool((e.get(STREAM_ENV) or "").strip()
                or (e.get(SHADOW_ENV) or "").strip())


def redact(v: Any, key: Any = None) -> Any:
    """A copy safe to log: every id / key / signature / token-shaped value
    replaced. Key names, error words and enum names are kept."""
    if isinstance(v, Mapping):
        return {str(k): redact(x, k) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [redact(x, key) for x in v]
    if isinstance(v, bool) or v is None:
        return v
    if key is not None and str(key) not in _PLAIN_KEYS \
            and _SENSITIVE_KEY.search(str(key)) \
            and not isinstance(v, (int, float)):
        return "<redacted>"
    if isinstance(v, (int, float)):
        return v
    return _SECRETISH.sub("<redacted>", str(v))


def redact_text(s: Any, limit: int = 600) -> str:
    """Redact a frame given as text (JSON where it parses)."""
    s = str(s)
    try:
        return json.dumps(redact(json.loads(s)), sort_keys=True,
                          default=str)[:limit]
    except (TypeError, ValueError):
        return _SECRETISH.sub("<redacted>", s)[:limit]


def frame_type(msg: Any) -> str:
    """A frame's kind from its KEY NAMES only (no content)."""
    if not isinstance(msg, Mapping):
        return "not_an_object"
    for k in ("error", "heartbeat"):
        if msg.get(k) is not None and (k != "error" or msg.get(k)):
            return k
    for names, label in (
            (("orderSubscriptionSnapshot", "ordersSnapshot",
              "order_subscription_snapshot"), "order_snapshot"),
            (("orderSubscriptionUpdate", "orderUpdate",
              "order_subscription_update"), "order_update")):
        if any(isinstance(msg.get(n), Mapping) for n in names):
            return label
    keys = sorted(str(k) for k in msg if str(k) not in (
        "requestId", "request_id", "subscriptionType", "subscription_type"))
    return "other:" + ",".join(keys)[:80]


def frame_schema(msg: Any, limit: int = SHAPE_PATHS_MAX
                 ) -> Dict[str, Any]:
    """{"fields": {dotted path: value type}, "enums": {path: [words]}} for
    one frame. FIELD NAMES AND ENUM WORDS ONLY: no number, id, price,
    quantity or free text is kept. A key that is itself id-shaped (a map
    keyed by order id) is written `<key>`."""
    fields: Dict[str, str] = {}
    enums: Dict[str, List[str]] = {}

    def walk(v: Any, path: str, depth: int) -> None:
        if len(fields) >= limit or depth > 8:
            return
        if isinstance(v, Mapping):
            if path:
                fields.setdefault(path, "object")
            for k, x in v.items():
                name = str(k)
                if _SECRETISH.search(name) or len(name) > 48:
                    name = "<key>"
                walk(x, "%s.%s" % (path, name) if path else name,
                     depth + 1)
        elif isinstance(v, (list, tuple)):
            fields.setdefault(path, "array")
            for x in list(v)[:3]:
                walk(x, path + "[]", depth + 1)
        else:
            typ = ("null" if v is None else "bool" if isinstance(v, bool)
                   else "number" if isinstance(v, (int, float)) else "string")
            fields.setdefault(path, typ)
            if isinstance(v, str) and _ENUM.match(v) \
                    and not _ID_LEAF.search(path.rsplit(".", 1)[-1]):
                got = enums.setdefault(path, [])
                if v not in got and len(got) < SHAPE_ENUMS_MAX:
                    got.append(v)
    walk(msg, "", 0)
    return {"fields": fields, "enums": enums}


def parse_venue_ts(v: Any) -> Optional[float]:
    """A venue timestamp as epoch seconds: RFC 3339 text (nanoseconds are
    cut to microseconds) or an epoch number in s / ms / us / ns. None when
    it is not one."""
    try:
        if isinstance(v, bool) or v is None:
            return None
        if isinstance(v, str) and not v.strip().lstrip("-").replace(
                ".", "", 1).isdigit():
            t = v.strip().replace("Z", "+00:00")
            if "T" not in t:
                return None
            if "." in t:
                head, rest = t.split(".", 1)
                frac, tz = rest, ""
                for mark in ("+", "-"):
                    if mark in rest:
                        frac, tz = rest.split(mark, 1)
                        tz = mark + tz
                        break
                t = "%s.%s%s" % (head, (frac + "000000")[:6], tz)
            d = _dt.datetime.fromisoformat(t)
            if d.tzinfo is None:
                d = d.replace(tzinfo=_dt.timezone.utc)
            return d.timestamp()
        x = float(v)
        for scale in (1.0, 1e3, 1e6, 1e9):
            if 1e9 <= x / scale < 1e10:
                return x / scale
    except (TypeError, ValueError, OverflowError):
        return None
    return None


def frame_times(msg: Any) -> Dict[str, float]:
    """{key name: newest timestamp under that name} for one frame."""
    out: Dict[str, float] = {}
    n = [0]

    def walk(v: Any, depth: int) -> None:
        if n[0] > 400 or depth > 8:
            return
        if isinstance(v, Mapping):
            for k, x in v.items():
                n[0] += 1
                if isinstance(x, (Mapping, list, tuple)):
                    walk(x, depth + 1)
                elif _TIME_KEY.search(str(k)):
                    t = parse_venue_ts(x)
                    if t is not None and t > out.get(str(k), 0.0):
                        out[str(k)] = t
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, depth + 1)
    walk(msg, 0)
    return out


def frame_sequences(msg: Any) -> Dict[str, float]:
    """{key name: value} for every numeric field whose NAME looks like a
    sequence number. The values are compared, never logged."""
    out: Dict[str, float] = {}
    n = [0]

    def walk(v: Any, depth: int) -> None:
        if n[0] > 400 or depth > 8:
            return
        if isinstance(v, Mapping):
            for k, x in v.items():
                n[0] += 1
                if isinstance(x, (Mapping, list, tuple)):
                    walk(x, depth + 1)
                elif _SEQ_KEY.search(str(k)) and not isinstance(x, bool):
                    try:
                        out.setdefault(str(k)[:48], float(x))
                    except (TypeError, ValueError):
                        pass
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, depth + 1)
    walk(msg, 0)
    return out


def series_stats(xs: Any) -> Dict[str, Any]:
    """n / min / p50 / p95 / max / last of a series, in seconds."""
    xs = list(xs)
    if not xs:
        return {"n": 0}
    o = sorted(xs)

    def q(f: float) -> float:
        return round(o[min(len(o) - 1, int(f * len(o)))], 4)
    return {"n": len(o), "min": round(o[0], 4), "p50": q(0.5),
            "p95": q(0.95), "max": round(o[-1], 4),
            "last": round(xs[-1], 4)}


def limit_signal(doc: Mapping[str, Any]) -> Optional[str]:
    """Does a close read as the venue LIMITING us (connections per key,
    request rate)? The reason it does, or None."""
    http = doc.get("http_status")
    if http in _LIMIT_HTTP:
        return "HTTP_%s_ON_HANDSHAKE" % http
    code = doc.get("rcvd_code")
    if isinstance(code, int) and (code in _LIMIT_CODES
                                  or 4000 <= code <= 4999):
        return "CLOSE_CODE_%d" % code
    for k in ("rcvd_reason", "local"):
        if _LIMIT_WORDS.search(str(doc.get(k) or "")):
            return "CLOSE_TEXT:%s" % k
    return None


def shadow_reconnect_s(env: Optional[Mapping[str, str]] = None
                       ) -> Optional[float]:
    """The reconnect test's interval, or None (unset, unreadable, not a
    positive number). Never below SHADOW_RECONNECT_FLOOR_S."""
    e = os.environ if env is None else env
    try:
        v = float((e.get(SHADOW_RECONNECT_ENV) or "").strip())
    except ValueError:
        return None
    if not (v == v and 0 < v < float("inf")):
        return None
    return max(SHADOW_RECONNECT_FLOOR_S, v)


def _update_meta(msg: Mapping[str, Any]) -> Dict[str, Any]:
    """{order id: (execution id, kind)} for an update frame."""
    out: Dict[str, Any] = {}
    for n in ("orderSubscriptionUpdate", "orderUpdate",
              "order_subscription_update"):
        upd = msg.get(n)
        if not isinstance(upd, Mapping):
            continue
        ex = upd.get("execution")
        o = ex.get("order") if isinstance(ex, Mapping) else None
        if not isinstance(o, Mapping):
            o = upd.get("order")
        if isinstance(o, Mapping) and o.get("id"):
            xid = ex.get("id") if isinstance(ex, Mapping) else None
            kind = ex.get("type") if isinstance(ex, Mapping) else None
            out[str(o["id"])] = (None if xid is None else str(xid),
                                 str(kind or "ORDER_UPDATE"))
        break
    return out


class Bridge:
    """The client plus the hand-off. `on_frame` / `on_order_event` run on
    the client's thread; `attach`, `detach`, `drain`, `tick` on the loop
    thread; `status` anywhere."""

    def __init__(self, stream_factory: Optional[Callable[..., Any]] = None,
                 emit: Optional[Callable[[str, Mapping[str, Any]], None]]
                 = None, clock: Callable[[], float] = time.monotonic,
                 mode_: str = MODE_HINTS,
                 wall: Callable[[], float] = time.time,
                 reconnect_s: Optional[float] = None) -> None:
        self.mode = mode_
        self.clock = clock
        self.wall = wall
        #: SHADOW only (see SHADOW_RECONNECT_ENV)
        self.reconnect_s = reconnect_s if mode_ == MODE_SHADOW else None
        self.reconnects_asked = 0
        # ---- measurement (under the lock; written on the client thread)
        self._m: Dict[str, List[float]] = {
            "connect_handshake_s": [], "connect_to_first_frame_s": [],
            "connect_to_first_snapshot_s": [], "ping_rtt_s": []}
        self._lag: Dict[str, List[float]] = {}
        self._lag_keys: Dict[str, Dict[str, int]] = {}
        self._old_stamps = 0
        self._first_frame_done = self._first_snap_done = True
        self._shapes: Dict[str, Dict[str, Any]] = {}
        self._shape_lines = 0
        self._closes: List[Dict[str, Any]] = []
        self._close_counts: Dict[str, int] = {}
        self._limit_signals: List[str] = []
        self._healthy_conns: set = set()
        self._seqs = {"updates": 0, "with_execution_id": 0,
                      "duplicate_execution_ids": 0, "snapshots_complete": 0,
                      "snapshot_rows_last": None, "fields": {}}
        self._xids: Dict[str, int] = {}
        self._seq_last: Dict[str, float] = {}
        self._emit = emit or (lambda kind, doc: None)
        self._lock = threading.Lock()
        self._queue: List[tuple] = []
        self._ctx: Dict[str, Any] = {}        # client thread only
        self._connected_t: Optional[float] = None
        self._conn_seen = 0
        self._last_event_t: Optional[float] = None
        self._frame_types: Dict[str, int] = {}
        self._error_texts: Dict[str, int] = {}
        self._errors_logged = 0
        self.counts = {"events": 0, "forwarded": 0, "dropped_unowned": 0,
                       "ignored_unhealthy": 0, "ignored_shadow": 0,
                       "queue_overflow": 0, "duplicates": 0,
                       "reconnect_hints": 0, "drain_errors": 0}
        # loop-thread state
        self._sess: Any = None
        self._seq = 0
        self._seq_conn: Any = None
        self._seen: Dict[str, int] = {}
        self._skip = False
        self._announced_conn: Any = None
        self._last_status_t: Optional[float] = None
        self.started = False
        if stream_factory is None:
            stream_factory = _default_stream
        self.stream = stream_factory(self)

    # ---------------------------------------------------- client thread
    def log(self, event: str, **kw: Any) -> None:
        """The client's own log lines, redacted."""
        try:
            #: a frame arrives here as JSON text: redact it by key name
            #: as well as by shape
            doc = {k: (redact_text(v) if isinstance(v, str)
                       and v.lstrip().startswith(("{", "[")) else
                       redact(v, k)) for k, v in kw.items()}
            self._emit(KIND_WS, dict(doc, event=str(event)))
        except Exception:                                 # noqa: BLE001
            pass

    def on_connected(self) -> None:
        with self._lock:
            self._connected_t = self.clock()
            self._first_frame_done = self._first_snap_done = False
            #: a new connection: execution ids and sequence numbers start
            #: over (what the venue replays after a reconnect is counted
            #: as that connection's, not as a duplicate)
            self._xids, self._seq_last = {}, {}

    def _sample(self, series: Dict[str, List[float]], name: str,
                v: float) -> None:
        xs = series.setdefault(name, [])
        xs.append(float(v))
        if len(xs) > SAMPLES_MAX:
            del xs[:-SAMPLES_MAX]

    def on_measure(self, kind: str, **kw: Any) -> None:
        """The client's MEASURED observations (its thread). Never raises."""
        try:
            if kind == "connect":
                with self._lock:
                    self._sample(self._m, "connect_handshake_s", kw["s"])
            elif kind == "ping_rtt":
                with self._lock:
                    self._sample(self._m, "ping_rtt_s", kw["s"])
            elif kind == "closed":
                self._on_closed(dict(kw))
        except Exception:                                 # noqa: BLE001
            pass

    def _on_closed(self, kw: Dict[str, Any]) -> None:
        now = self.clock()
        doc = {k: (redact_text(v, 160) if isinstance(v, str) else v)
               for k, v in kw.items() if v is not None}
        #: the words are judged before redaction, the log line after
        sig = limit_signal(kw)
        with self._lock:
            up = None if self._connected_t is None \
                else round(now - self._connected_t, 1)
            key = ("HTTP_%s" % kw["http_status"] if "http_status" in kw
                   else "CODE_%s" % kw["rcvd_code"] if "rcvd_code" in kw
                   else "LOCAL:%s" % str(kw.get("local") or
                                         "none").split(":")[0][:40])
            self._close_counts[key] = self._close_counts.get(key, 0) + 1
            doc.update(conn_id=self._conn_id(), close=key,
                       handshake_completed=up is not None,
                       connected_for_s=up, connection_limit_signal=sig)
            self._closes.append(doc)
            del self._closes[:-CLOSES_KEPT]
            if sig is not None:
                self._limit_signals.append(sig)
                del self._limit_signals[:-CLOSES_KEPT]
            self._connected_t = None
        self._emit(KIND_CLOSE, dict(doc, label=MEASURED, note=(
            "how one connection ended; reason text redacted. "
            "connection_limit_signal names why a close reads as the venue "
            "limiting connections or the call rate, None when it does not")))

    def _observe(self, typ: str, msg: Any) -> Optional[Dict[str, Any]]:
        """Shape, timing and sequence bookkeeping for one frame. Called
        under the lock; returns a frame-shape line to emit, or None."""
        now, wall = self.clock(), self.wall()
        since = None if self._connected_t is None \
            else now - self._connected_t
        if not self._first_frame_done and since is not None:
            self._first_frame_done = True
            self._sample(self._m, "connect_to_first_frame_s", since)
        if typ == "order_snapshot":
            snap = next((msg[n] for n in (
                "orderSubscriptionSnapshot", "ordersSnapshot",
                "order_subscription_snapshot")
                if isinstance(msg.get(n), Mapping)), {})
            if snap.get("eof"):
                self._seqs["snapshots_complete"] += 1
                self._seqs["snapshot_rows_last"] = len(
                    snap.get("orders") or ())
                self._healthy_conns.add(self._conn_id())
                if not self._first_snap_done and since is not None:
                    self._first_snap_done = True
                    self._sample(self._m, "connect_to_first_snapshot_s",
                                 since)
        # ---- the venue's own timestamps against local receipt
        times = frame_times(msg)
        if times:
            key = max(times, key=times.get)
            lag = wall - times[key]
            if abs(lag) <= EVENT_LAG_WINDOW_S:
                self._sample(self._lag, typ, lag)
                ks = self._lag_keys.setdefault(typ, {})
                if key in ks or len(ks) < 12:
                    ks[key] = ks.get(key, 0) + 1
            else:
                self._old_stamps += 1
        # ---- sequence numbers, if the venue sends any
        if typ in ("order_update", "order_snapshot", "heartbeat") \
                or typ.startswith("other:"):
            for k, v in frame_sequences(msg).items():
                f = self._seqs["fields"]
                if k not in f and len(f) >= 12:
                    continue
                rec = f.setdefault(k, {"seen": 0, "went_back": 0,
                                       "repeated": 0, "skipped": 0})
                rec["seen"] += 1
                last = self._seq_last.get(k)
                if last is not None:
                    if v < last:
                        rec["went_back"] += 1
                    elif v == last:
                        rec["repeated"] += 1
                    elif v > last + 1:
                        rec["skipped"] += 1
                self._seq_last[k] = v
        # ---- the shape, once per new field
        have = self._shapes.setdefault(typ, {"fields": {}, "enums": {}})
        sch = frame_schema(msg)
        new = [p for p in sch["fields"] if p not in have["fields"]]
        new_enum = False
        for p, t in sch["fields"].items():
            if len(have["fields"]) < SHAPE_PATHS_MAX:
                have["fields"].setdefault(p, t)
        for p, words in sch["enums"].items():
            got = have["enums"].setdefault(p, [])
            for w in words:
                if w not in got and len(got) < SHAPE_ENUMS_MAX:
                    got.append(w)
                    new_enum = True
        if (new or new_enum) and self._shape_lines < SHAPE_LINES_MAX:
            self._shape_lines += 1
            return {"frame_type": typ, "conn_id": self._conn_id(),
                    "fields": ["%s:%s" % (p, t) for p, t in
                               sorted(have["fields"].items())],
                    "enums": {p: list(w) for p, w in
                              sorted(have["enums"].items())},
                    "new_fields": sorted(new)[:40],
                    "note": "field names, value types and enum words "
                            "only; no id, price, quantity or text"}
        return None

    def on_frame(self, msg: Any) -> None:
        """Before the client parses a frame: count it by kind, keep an
        update's execution id for the callback, log error frames."""
        try:
            typ = frame_type(msg)
            meta = _update_meta(msg) if typ == "order_update" else {}
            line = shape = None
            with self._lock:
                self._frame_types[typ] = self._frame_types.get(typ, 0) + 1
                try:
                    shape = self._observe(typ, msg)
                    if typ == "order_update":
                        self._seqs["updates"] += 1
                        for xid, _k in meta.values():
                            if xid is None:
                                continue
                            self._seqs["with_execution_id"] += 1
                            if xid in self._xids:
                                self._seqs["duplicate_execution_ids"] += 1
                            elif len(self._xids) < SEEN_MAX:
                                self._xids[xid] = 1
                except Exception:                         # noqa: BLE001
                    shape = None
                if typ == "error":
                    text = redact_text(json.dumps(msg, default=str))
                    n = self._error_texts.get(text, 0)
                    if n or len(self._error_texts) < ERROR_FRAMES_LOGGED:
                        self._error_texts[text] = n + 1
                    if not n and self._errors_logged < ERROR_FRAMES_LOGGED:
                        self._errors_logged += 1
                        line = text
            self._ctx = meta
            if shape is not None:
                self._emit(KIND_FRAME_SHAPE, shape)
            if line is not None:
                self._emit(KIND_ERROR_FRAME, {
                    "frame": line, "conn_id": self._conn_id(),
                    "note": "verbatim, ids and credentials redacted; the "
                            "stream is ignored until a complete snapshot"})
        except Exception:                                 # noqa: BLE001
            self._ctx = {}

    def on_order_event(self, oid: Any) -> None:
        """The client's `on_event(oid)`. Appends, nothing else."""
        try:
            oid = str(oid)
            xid, kind = self._ctx.get(oid) or (None, "SNAPSHOT_CHANGE")
            now = self.clock()
            ok = self._usable(now)
            with self._lock:
                self.counts["events"] += 1
                self._last_event_t = now
                if self.mode != MODE_HINTS:
                    self.counts["ignored_shadow"] += 1
                    return
                if not ok:
                    self.counts["ignored_unhealthy"] += 1
                    self._skip = True
                    return
                if len(self._queue) >= QUEUE_MAX:
                    self.counts["queue_overflow"] += 1
                    self._skip = True
                    return
                self._queue.append((oid, self._conn_id(), xid, kind))
        except Exception:                                 # noqa: BLE001
            pass

    def _conn_id(self) -> Any:
        return getattr(self.stream, "conn_id", None)

    def _usable(self, now: Optional[float] = None) -> bool:
        try:
            return bool(self.stream.healthy())
        except Exception:                                 # noqa: BLE001
            return False

    # ------------------------------------------------------ loop thread
    def start(self) -> "Bridge":
        self.stream.start()
        self.started = True
        return self

    def attach(self, sess: Any) -> None:
        """Bind the window's session. HINTS mode only: in SHADOW nothing is
        bound, so nothing can reach a session."""
        if self.mode != MODE_HINTS:
            return
        self._sess = sess
        try:
            vars(sess)["_order_stream"] = self
        except TypeError:
            pass

    def detach(self, sess: Any = None) -> None:
        if sess is None or sess is self._sess:
            self._sess = None
        try:
            if sess is not None:
                vars(sess).pop("_order_stream", None)
        except TypeError:
            pass

    def _next_seq(self, conn: Any, xid: Optional[str]) -> int:
        if conn != self._seq_conn:
            self._seq_conn, self._seq, self._seen = conn, 0, {}
        if xid is not None and xid in self._seen:
            self.counts["duplicates"] += 1
            return self._seen[xid]
        self._seq += 1
        if xid is not None:
            if len(self._seen) >= SEEN_MAX:
                self._seen.clear()
            self._seen[xid] = self._seq
        return self._seq

    def drain(self, sess: Any) -> int:
        """LOOP THREAD. Hand what the socket thread queued to
        `sess.note_order_event`, owned ids only. Never raises; no request.
        Returns how many events were handed over."""
        if self.mode != MODE_HINTS or sess is None:
            return 0
        try:
            with self._lock:
                items, self._queue = self._queue, []
                skip, self._skip = self._skip, False
            conn_now = self._conn_id()
            usable = self._usable()
            n = 0
            owns = sess.ex.owns_venue_order_id
            if skip:
                #: events were lost (overflow) or ignored (untrustworthy
                #: stream): leave a hole in the numbering so the next one
                #: handed over is a GAP in the hint path
                self._next_seq(self._seq_conn, None)
            for oid, conn, xid, kind in items:
                try:
                    owned = bool(owns(oid))
                except Exception:                         # noqa: BLE001
                    owned = False
                if not owned:
                    self.counts["dropped_unowned"] += 1
                    continue
                sess.note_order_event(oid, kind,
                                      seq=self._next_seq(conn, xid),
                                      conn=conn)
                self._announced_conn = conn
                self.counts["forwarded"] += 1
                n += 1
            if (usable and conn_now and self._announced_conn is not None
                    and conn_now != self._announced_conn):
                #: a new connection and no event yet to carry it: whatever
                #: happened in between is unknown. Say so with one event
                #: for an order of ours that is open (nothing is open:
                #: nothing can have filled, nothing to say).
                self._announced_conn = conn_now
                vid = self._an_open_owned_id(sess)
                if vid is not None:
                    sess.note_order_event(
                        vid, "STREAM_RECONNECT",
                        seq=self._next_seq(conn_now, None), conn=conn_now)
                    self.counts["reconnect_hints"] += 1
                    n += 1
            elif usable and conn_now and self._announced_conn is None:
                self._announced_conn = conn_now
            return n
        except Exception:                                 # noqa: BLE001
            self.counts["drain_errors"] += 1
            return 0

    @staticmethod
    def _an_open_owned_id(sess: Any) -> Optional[str]:
        try:
            live = sess.ex.live_orders()
            for r in (live or {}).values():
                vid = r.get("venue_order_id") if isinstance(r, Mapping) \
                    else None
                if isinstance(vid, str) and vid \
                        and r.get("market") == sess.market:
                    return vid
        except Exception:                                 # noqa: BLE001
            pass
        return None

    # ----------------------------------------------------------- status
    def status(self) -> Dict[str, Any]:
        now = self.clock()
        try:
            st = dict(self.stream.status())
        except Exception as exc:                          # noqa: BLE001
            st = {"status_error": type(exc).__name__}
        with self._lock:
            connected = bool(st.get("connected"))
            snapshot = bool(st.get("snapshot"))
            since = None if (self._connected_t is None or not connected) \
                else now - self._connected_t
            frame_age = st.get("frame_age_s")
            stale_s = getattr(self.stream, "stale_s", None)
            if not connected:
                why = "NOT_CONNECTED"
            elif st.get("rejected"):
                why = "REJECTED_BY_VENUE"
            elif not snapshot and st.get("last_error") \
                    and self._frame_types.get("error"):
                why = "ERROR_FRAMES_NO_SNAPSHOT"
            elif not snapshot and since is not None \
                    and since > SNAPSHOT_WAIT_S:
                why = "NO_SNAPSHOT_WITHIN_%ds" % int(SNAPSHOT_WAIT_S)
            elif not snapshot:
                why = "WAITING_FOR_SNAPSHOT"
            elif (frame_age is None or stale_s is None
                  or frame_age > stale_s):
                why = "SILENT"
            elif not st.get("healthy"):
                why = "SNAPSHOT_STALE"
            else:
                why = None
            if self.mode == MODE_SHADOW:
                effect = "SHADOW_LOG_ONLY"
            elif why is None:
                effect = "HINTS_ACTIVE"
            else:
                effect = "AS_STREAM_OFF:%s" % why
            return {
                "mode": self.mode, "effect": effect,
                "wire_ok": why is None, "wire_state": why or "HEALTHY",
                "connected": connected, "snapshot_received": snapshot,
                "snapshots": st.get("snapshots"),
                "events": self.counts["events"],
                "error_frames": st.get("errors"),
                "last_event_age_s": None if self._last_event_t is None
                else round(now - self._last_event_t, 1),
                "reconnects": st.get("reconnects"),
                "conn_id": st.get("conn_id"),
                "connected_for_s": None if since is None
                else round(since, 1),
                "frame_age_s": frame_age,
                "snapshot_age_s": st.get("snapshot_age_s"),
                "frames": st.get("frames"), "pongs": st.get("pongs"),
                "ping_timeouts": st.get("ping_timeouts"),
                "rejected": st.get("rejected"),
                "encoding": st.get("encoding"),
                "last_error": None if st.get("last_error") is None
                else redact_text(st.get("last_error"), 200),
                "frame_types": dict(self._frame_types),
                "error_frame_texts": dict(self._error_texts),
                "events_forwarded": self.counts["forwarded"],
                "events_dropped_unowned": self.counts["dropped_unowned"],
                "events_ignored_unhealthy":
                    self.counts["ignored_unhealthy"],
                "events_ignored_shadow": self.counts["ignored_shadow"],
                "duplicate_events": self.counts["duplicates"],
                "reconnect_hints": self.counts["reconnect_hints"],
                "queue_overflow": self.counts["queue_overflow"],
                "drain_errors": self.counts["drain_errors"],
                "session_attached": self._sess is not None,
                "measured": self._measured(),
                "sequence": self._sequence(),
                "closes": {"by_kind": dict(self._close_counts),
                           "last": [dict(c) for c in self._closes[-5:]],
                           "connection_limit_signals":
                               list(self._limit_signals)},
                "verdict": self._verdict(st, why),
                "connections": CONNECTIONS_NOTE,
                "label": ("HINT ONLY: an event can only start the next "
                          "reconciliation step sooner; it never records a "
                          "fill, and silence is never read as no fills. "
                          "Wire format unvalidated until wire_ok is seen "
                          "on the venue.")}

    # ------------------------------------- measurement, under the lock
    def _measured(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {k: series_stats(v)
                               for k, v in self._m.items()}
        out["venue_ts_to_receipt_s"] = {
            typ: dict(series_stats(xs),
                      newest_stamp_field=dict(self._lag_keys.get(typ) or {}))
            for typ, xs in self._lag.items()}
        out["frames_with_only_older_stamps"] = self._old_stamps
        out["label"] = MEASURED
        out["note"] = MEASURED_NOTE
        return out

    def _sequence(self) -> Dict[str, Any]:
        q = self._seqs
        return {"update_frames": q["updates"],
                "updates_with_execution_id": q["with_execution_id"],
                "duplicate_execution_ids_on_one_connection":
                    q["duplicate_execution_ids"],
                "complete_snapshots": q["snapshots_complete"],
                "orders_in_last_snapshot": q["snapshot_rows_last"],
                "sequence_like_fields": {k: dict(v) for k, v in
                                         q["fields"].items()},
                "connections_with_a_complete_snapshot":
                    len(self._healthy_conns),
                "note": ("counted in every mode, SHADOW included. "
                         "sequence_like_fields lists numeric fields whose "
                         "NAME looks like a sequence number and how they "
                         "moved; empty means the venue sent none this "
                         "client could see.")}

    def _verdict(self, st: Mapping[str, Any], why: Optional[str]
                 ) -> Dict[str, Any]:
        """PASS / FAIL / NOT_OBSERVED per check, from what THIS process has
        seen so far. NOT_OBSERVED is not a pass."""
        def tri(seen: bool, ok: bool) -> str:
            return "NOT_OBSERVED" if not seen else "PASS" if ok else "FAIL"
        closes = sum(self._close_counts.values())
        errors = int(st.get("errors") or 0)
        snaps = self._seqs["snapshots_complete"]
        m = self._m
        checks = {
            "handshake_accepted": tri(
                bool(m["connect_handshake_s"]) or closes > 0,
                bool(m["connect_handshake_s"])),
            "complete_snapshot_received": tri(
                bool(m["connect_handshake_s"]), snaps > 0),
            "no_error_frames": tri(bool(st.get("frames")), errors == 0),
            "not_rejected": tri(bool(m["connect_handshake_s"]),
                                not st.get("rejected")
                                and not int(st.get("ping_timeouts") or 0)),
            "protocol_ping_answered": tri(
                bool(m["connect_handshake_s"]), bool(m["ping_rtt_s"])),
            "snapshot_refresh_repeats": tri(snaps > 0, snaps >= 2),
            "no_connection_limit_signal": tri(
                bool(m["connect_handshake_s"]) or closes > 0,
                not self._limit_signals),
            "reconnect_then_snapshot": tri(
                closes > 0 and len(m["connect_handshake_s"]) >= 2,
                len(self._healthy_conns) >= 2),
            "order_update_format_seen": tri(
                self._seqs["updates"] > 0,
                self._seqs["updates"] > 0
                and self._seqs["with_execution_id"] > 0),
            "wire_healthy_now": "PASS" if why is None else "FAIL",
        }
        need = ("handshake_accepted", "complete_snapshot_received",
                "no_error_frames", "not_rejected",
                "protocol_ping_answered", "no_connection_limit_signal")
        #: wire_healthy_now is the state at this instant (it is FAIL for a
        #: moment in every reconnect): it can withhold a PASS, and only a
        #: check about what was SEEN can make a FAIL
        overall = ("FAIL" if any(v == "FAIL" for k, v in checks.items()
                                 if k != "wire_healthy_now")
                   else "PASS" if why is None
                   and all(checks[k] == "PASS" for k in need)
                   else "INCOMPLETE")
        return {"overall": overall, "checks": checks,
                "note": ("overall PASS needs handshake, a complete "
                         "snapshot, no error frame, no rejection or ping "
                         "timeout, a pong, no limit signal and a healthy "
                         "wire at this moment. "
                         "reconnect_then_snapshot and "
                         "order_update_format_seen stay NOT_OBSERVED "
                         "until a reconnect / an order update happens; an "
                         "update needs an order on this account to change, "
                         "which a disarmed lane does not cause.")}

    def _maybe_reconnect(self, now: float) -> None:
        """SHADOW's reconnect test (default off). Loop thread."""
        if (self.mode != MODE_SHADOW or self.reconnect_s is None
                or self.reconnects_asked >= SHADOW_RECONNECTS_MAX):
            return
        with self._lock:
            up = None if self._connected_t is None \
                else now - self._connected_t
        if up is None or up < self.reconnect_s or not self._usable(now):
            return
        ask = getattr(self.stream, "request_reconnect", None)
        if not callable(ask):
            return
        self.reconnects_asked += 1
        ask()
        self._emit(KIND_WS, {"event": "shadow_reconnect_requested",
                             "n": self.reconnects_asked,
                             "of_at_most": SHADOW_RECONNECTS_MAX,
                             "connected_for_s": round(up, 1)})

    def tick(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """LOOP THREAD, once per loop iteration: the periodic status line.
        Rate-limited; never raises."""
        try:
            now = self.clock()
            self._maybe_reconnect(now)
            if (not force and self._last_status_t is not None
                    and now - self._last_status_t < STATUS_EVERY_S):
                return None
            self._last_status_t = now
            doc = self.status()
            self._emit(KIND_STATUS, doc)
            return doc
        except Exception:                                 # noqa: BLE001
            return None


def _default_stream(bridge: Bridge) -> Any:
    """src/pmus_private_ws.OrderStream, unmodified; the subclass only lets
    the bridge look at each frame before the client parses it."""
    from src import pmus_private_ws as PWS

    class _Observed(PWS.OrderStream):

        def note_connected(self) -> None:
            super().note_connected()
            bridge.on_connected()

        def ingest(self, msg: Any, now: Optional[float] = None) -> int:
            bridge.on_frame(msg)
            return super().ingest(msg, now)

        def note_measure(self, kind: str, **kw: Any) -> None:
            bridge.on_measure(kind, **kw)

    s = _Observed(clock=bridge.clock, log=bridge.log)
    s.on_event = bridge.on_order_event
    return s


#: the process's one bridge (None: stream off). Set by `boot`, read by the
#: runner's loop.
ACTIVE: Optional[Bridge] = None


def boot(emit: Callable[[str, Mapping[str, Any]], None],
         env: Optional[Mapping[str, str]] = None,
         stream_factory: Optional[Callable[..., Any]] = None,
         start: bool = True) -> Optional[Bridge]:
    """Once at process start. Neither switch set: returns None and logs
    nothing (the process is the process without this module). Otherwise
    one boot line saying what was decided and why. Never raises."""
    global ACTIVE
    if not configured(env):
        return None
    m = mode(env)
    doc = {"mode": m["mode"], "why": m["why"], "started": False,
           "stream_flag": STREAM_ENV, "shadow_flag": SHADOW_ENV,
           "requires": OWN_FILL_WAKE_ENV,
           "own_fill_wake_on": _on(OWN_FILL_WAKE_ENV, env),
           "connections": CONNECTIONS_NOTE,
           "shadow_reconnect_test_s": (
               shadow_reconnect_s(env) if m["mode"] == MODE_SHADOW
               else None),
           "wire_format": "UNVALIDATED on the venue"}
    if m["mode"] == MODE_OFF:
        emit(KIND_BOOT, doc)
        return None
    try:
        b = Bridge(stream_factory=stream_factory, emit=emit,
                   mode_=m["mode"], reconnect_s=shadow_reconnect_s(env))
        if start:
            b.start()
        ACTIVE = b
        emit(KIND_BOOT, dict(doc, started=bool(start)))
        return b
    except Exception as exc:                              # noqa: BLE001
        emit(KIND_BOOT, dict(doc, mode=MODE_OFF,
                             why="START_FAILED:%s" % type(exc).__name__))
        return None


def tick() -> None:
    """The runner's per-iteration call. No bridge: nothing at all."""
    b = ACTIVE
    if b is not None:
        b.tick()


def attach(sess: Any) -> None:
    b = ACTIVE
    if b is not None:
        b.attach(sess)


def detach(sess: Any) -> None:
    b = ACTIVE
    if b is not None:
        b.detach(sess)


def drain(sess: Any) -> None:
    """From the sliced wait, loop thread. No bridge bound: nothing."""
    try:
        b = vars(sess).get("_order_stream")
    except TypeError:
        return
    if b is not None:
        b.drain(sess)
