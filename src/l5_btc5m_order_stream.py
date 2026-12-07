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

THE CLIENT IS src/pmus_private_ws.py, UNMODIFIED (the sports lineage's
`OrderStream`): same handshake headers, same subscribe frames, same parser.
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
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional

STREAM_ENV = "L5_BTC5M_PRIVATE_ORDER_STREAM"
SHADOW_ENV = "L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW"
#: the flag this one depends on (spelled here so this module imports
#: nothing of the runner)
OWN_FILL_WAKE_ENV = "L5_BTC5M_OWN_FILL_WAKE"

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
                 mode_: str = MODE_HINTS) -> None:
        self.mode = mode_
        self.clock = clock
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

    def on_frame(self, msg: Any) -> None:
        """Before the client parses a frame: count it by kind, keep an
        update's execution id for the callback, log error frames."""
        try:
            typ = frame_type(msg)
            meta = _update_meta(msg) if typ == "order_update" else {}
            line = None
            with self._lock:
                self._frame_types[typ] = self._frame_types.get(typ, 0) + 1
                if typ == "error":
                    text = redact_text(json.dumps(msg, default=str))
                    n = self._error_texts.get(text, 0)
                    if n or len(self._error_texts) < ERROR_FRAMES_LOGGED:
                        self._error_texts[text] = n + 1
                    if not n and self._errors_logged < ERROR_FRAMES_LOGGED:
                        self._errors_logged += 1
                        line = text
            self._ctx = meta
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
                "connections": CONNECTIONS_NOTE,
                "label": ("HINT ONLY: an event can only start the next "
                          "reconciliation step sooner; it never records a "
                          "fill, and silence is never read as no fills. "
                          "Wire format unvalidated until wire_ok is seen "
                          "on the venue.")}

    def tick(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """LOOP THREAD, once per loop iteration: the periodic status line.
        Rate-limited; never raises."""
        try:
            now = self.clock()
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
           "wire_format": "UNVALIDATED on the venue"}
    if m["mode"] == MODE_OFF:
        emit(KIND_BOOT, doc)
        return None
    try:
        b = Bridge(stream_factory=stream_factory, emit=emit,
                   mode_=m["mode"])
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
