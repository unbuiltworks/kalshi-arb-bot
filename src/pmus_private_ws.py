"""Private order stream (wss://api.polymarket.us/v1/ws/private) as a
SECOND, cheaper witness for "this resting order has not changed".

DEFAULT OFF (PMUS_TWO_SIDED_PRIVATE_WS=1). READ-ONLY: the only frames it
sends are `subscribe` and `heartbeat` (guard_outbound); it has no order path.

Why: the fill poll proves an untouched order with `GET /v1/orders/open`
(up to 900 signed reads an hour, never delayed). The venue documents the
private stream as the replacement for exactly that poll
(docs.polymarket.us/api-reference/rate-limits, "Use WebSocket instead of
polling": `GET /v1/orders/open` -> `/v1/ws/private`
SUBSCRIPTION_TYPE_ORDER). Wire format from the venue's documentation and
its MIT-licensed Python SDK (github.com/Polymarket/polymarket-us-python
6fde8f2, polymarket_us/websocket/{base,private}.py): the REST Ed25519
headers on the handshake signed over "GET" + "/v1/ws/private";
{"subscribe": {"requestId", "subscriptionType"}}; an order snapshot
(`orderSubscriptionSnapshot` with `eof`), then `orderSubscriptionUpdate`
with one `execution` (carrying the `order`) per event; `heartbeat` frames.
Nothing of the SDK is imported: the image gains no dependency.

WHAT THE STREAM MAY AND MAY NOT DO HERE
  * It never records a fill. A fill is recorded only from the exact order
    read, as before. A stream event for an order marks it DIRTY, which
    forces that exact read at once (and wakes the loop).
  * It may prove "unchanged" -- and so save a list read -- only while ALL
    hold: connected; the order subscription's snapshot was received in full
    on THIS connection; a frame (heartbeat included) arrived within
    STALE_S; the order is known to the stream (snapshot row, or an event)
    as resting with the same filled quantity the book holds; no event for
    it is newer than its last exact read; that exact read happened on this
    connection, after the snapshot.
  * Silence is never evidence. A quiet, stale, reconnecting or erroring
    stream proves nothing: `proves_unchanged` returns None and the caller
    falls back to the open-order list and exact reads exactly as with the
    flag off. The periodic exact read of every open order is unchanged
    unless PMUS_PRIVATE_WS_EXACT_EVERY_S is set (default: not set).

WIRE CORRECTION (29 Nov, disarmed production check on release 4a70bb96f:
handshake accepted, then 13 frames in 70 s, every one {"error":
"invalid_message"}, no snapshot, no server heartbeat). The client was
sending {"heartbeat": {}} every 5 s; the venue's SDK never sends one (its
BaseWebSocket sends only `subscribe` / `unsubscribe` and leaves keep-alive
to the websocket protocol's own ping), and the venue rejects it. Now:
  * the ONLY frame ever sent is `subscribe`, built field for field as the
    SDK builds it ({"subscribe": {"requestId", "subscriptionType"}});
  * keep-alive and liveness are the websocket protocol's ping / pong (no
    application frame): a pong inside PING_TIMEOUT_S is "the connection is
    alive";
  * the SUBSCRIPTION is proved end to end, not assumed: besides the live
    order subscription a terminal order snapshot
    (SUBSCRIPTION_TYPE_ORDER_SNAPSHOT, the SDK's type) is requested every
    SNAPSHOT_EVERY_S, and nothing is proved unless a complete snapshot
    arrived inside SNAPSHOT_MAX_AGE_S AND a pong or frame inside STALE_S.
    An order this bot believes resting that a complete snapshot does not
    list is marked dirty (exact read);
  * any error frame discards every proof; REJECT_AFTER error frames on one
    connection with no snapshot mark it REJECTED: nothing is proved on it
    and snapshots are asked for only every 60 s (polling carries on);
  * once per connection the outgoing subscribe frames, the first error
    frame's full text and the first frames' key names are logged, so one
    production check is conclusive.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from decimal import Decimal as D
from typing import Any, Callable, Dict, Mapping, Optional

WS_URL = "wss://api.polymarket.us/v1/ws/private"
WS_PATH = "/v1/ws/private"
SUB_ORDER = "SUBSCRIPTION_TYPE_ORDER"
SUB_ORDER_SNAPSHOT = "SUBSCRIPTION_TYPE_ORDER_SNAPSHOT"
#: the venue's SDK sends nothing but subscribe / unsubscribe; an
#: application-level {"heartbeat": {}} is answered "invalid_message"
OUTBOUND_FRAME_KEYS = frozenset({"subscribe"})
PING_S = float(os.getenv("PMUS_PRIVATE_WS_PING_S", "5"))
PING_TIMEOUT_S = float(os.getenv("PMUS_PRIVATE_WS_PING_TIMEOUT_S", "5"))
SNAPSHOT_EVERY_S = float(os.getenv("PMUS_PRIVATE_WS_SNAPSHOT_EVERY_S", "20"))
SNAPSHOT_MAX_AGE_S = float(os.getenv(
    "PMUS_PRIVATE_WS_SNAPSHOT_MAX_AGE_S", "45"))
REJECT_HOLD_S = float(os.getenv("PMUS_PRIVATE_WS_REJECT_HOLD_S", "60"))
REJECT_AFTER = int(os.getenv("PMUS_PRIVATE_WS_REJECT_AFTER", "3"))

ON = os.getenv("PMUS_TWO_SIDED_PRIVATE_WS", "0").strip() == "1"
STALE_S = float(os.getenv("PMUS_PRIVATE_WS_STALE_S", "10"))
SILENT_RECONNECT_S = float(os.getenv("PMUS_PRIVATE_WS_SILENT_S", "30"))
BACKOFF_MAX_S = float(os.getenv("PMUS_PRIVATE_WS_BACKOFF_MAX_S", "30"))
#: unset = the engine's own FILL_EXACT_EVERY_S (no change). Set, it is the
#: periodic exact read used ONLY while the stream is healthy.
_ee = os.getenv("PMUS_PRIVATE_WS_EXACT_EVERY_S", "").strip()
EXACT_EVERY_S: Optional[float] = float(_ee) if _ee else None

_RESTING = ("ORDER_STATE_NEW", "ORDER_STATE_PARTIALLY_FILLED")


def ws_headers(now_ms: Optional[int] = None) -> dict:
    from src import pmus_auth
    h = pmus_auth.signed_headers("GET", WS_PATH, now_ms)
    h.pop("Content-Type", None)
    return h


def _row_key(r: Mapping[str, Any]) -> tuple:
    return tuple(str(_get(r, *k)) for k in (
        ("state",), ("leavesQuantity", "leaves_quantity"),
        ("cumQuantity", "cum_quantity"), ("quantity",)))


#: The venue documents TWO encodings of the same subscribe message: the
#: SDK / private-stream reference (camelCase names, enum names) and the
#: websocket overview ("snake_case field names", numeric enum: ORDER = 1),
#: which is the form this repo's market-data client has used in production
#: since 14 Nov. The SDK form is always tried first; only a connection the
#: venue REJECTED makes the next connection try the other.
ENCODINGS = ("sdk_camel", "docs_snake")
_NUMERIC = {SUB_ORDER: 1}


def subscribe_frame_snake(request_id: Optional[str] = None) -> dict:
    """The websocket overview's form of the live order subscription."""
    return {"subscribe": {
        "request_id": request_id or "pws-%s" % uuid.uuid4().hex[:10],
        "subscription_type": _NUMERIC[SUB_ORDER]}}


def subscribe_frame(subscription_type: str = SUB_ORDER,
                    request_id: Optional[str] = None) -> dict:
    """Exactly what the venue's SDK sends (polymarket_us/websocket/base.py
    `subscribe`): {"subscribe": {"requestId", "subscriptionType"}} and,
    only when filtering, "marketSlugs" (never sent here: all markets)."""
    return {"subscribe": {
        "requestId": request_id or "pws-%s" % uuid.uuid4().hex[:10],
        "subscriptionType": subscription_type}}


def guard_outbound(frame: Mapping[str, Any]) -> Mapping[str, Any]:
    bad = set(frame) - OUTBOUND_FRAME_KEYS
    if bad:
        raise RuntimeError("blocked outbound frame keys: %s" % sorted(bad))
    return frame


def _get(m: Any, *names: str) -> Any:
    if isinstance(m, Mapping):
        for n in names:
            if m.get(n) is not None:
                return m[n]
    return None


def row_filled(row: Mapping[str, Any]) -> Optional[D]:
    """Filled quantity an order row states, or None when unreadable."""
    try:
        for k in ("cumQuantityDecimal", "cumQuantity", "cum_quantity",
                  "filledQuantity"):
            if row.get(k) is not None and str(row.get(k)).strip() != "":
                v = D(str(row[k]))
                return v if v.is_finite() and v >= 0 else None
        q = _get(row, "quantityDecimal", "quantity")
        lv = _get(row, "leavesQuantityDecimal", "leavesQuantity",
                  "leaves_quantity")
        if q is not None and lv is not None:
            v = D(str(q)) - D(str(lv))
            return v if v.is_finite() and v >= 0 else None
    except Exception:                                     # noqa: BLE001
        return None
    return None


def close_info(exc: Any) -> Dict[str, Any]:
    """How a connection ended, from the exception the websocket library
    raised: the close frame's code and reason (received and sent), or the
    HTTP status of a handshake the venue refused. Shape only; never raises.
    Works across library versions (`rcvd` / `sent` close frames, the older
    `code` / `reason`, `response.status_code` or `status_code`)."""
    out: Dict[str, Any] = {"error": type(exc).__name__}
    try:
        for side in ("rcvd", "sent"):
            fr = getattr(exc, side, None)
            if fr is not None and getattr(fr, "code", None) is not None:
                out[side + "_code"] = int(fr.code)
                out[side + "_reason"] = str(
                    getattr(fr, "reason", "") or "")[:120]
        code = getattr(exc, "code", None)
        if "rcvd_code" not in out and isinstance(code, int) \
                and not isinstance(code, bool):
            out["rcvd_code"] = code
            out["rcvd_reason"] = str(getattr(exc, "reason", "") or "")[:120]
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status is None:
            status = getattr(exc, "status_code", None)
        if isinstance(status, int) and not isinstance(status, bool):
            out["http_status"] = status
    except Exception:                                     # noqa: BLE001
        pass
    return out


class OrderStream:
    """Thread-safe view of the private order stream. Pure state machine in
    `ingest`; the socket thread only feeds it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 stale_s: Optional[float] = None,
                 log: Optional[Callable[..., None]] = None):
        self.clock = clock
        self.stale_s = STALE_S if stale_s is None else float(stale_s)
        self.log = log or (lambda *a, **k: None)
        self._lock = threading.Lock()
        self.connected = False
        self.conn_id = 0
        self.snapshot_t: Optional[float] = None    # eof seen, this conn
        self.last_snapshot_t: Optional[float] = None   # newest complete
        self.last_frame_t: Optional[float] = None
        self.rejected = False              # this connection: see module
        self.rejected_conns = 0            # consecutive, picks the encoding
        self.encoding = ENCODINGS[0]
        self._conn_errors = 0
        self._logged: set = set()
        self.snapshot_max_age_s = SNAPSHOT_MAX_AGE_S
        self._rows: Dict[str, Dict[str, Any]] = {}
        self._event_t: Dict[str, float] = {}
        self._snap_pending: Dict[str, Dict[str, Any]] = {}
        self.on_event: Optional[Callable[[str], None]] = None
        self.stats = {"frames": 0, "events": 0, "snapshots": 0,
                      "errors": 0, "reconnects": 0, "proved": 0,
                      "dirty": 0, "unhealthy": 0, "unknown_order": 0,
                      "pongs": 0, "ping_timeouts": 0, "heartbeats": 0,
                      "snapshot_missing_marked": 0}
        self._snap0 = 0
        self.last_error: Optional[str] = None
        self._stop = False
        self._reconnect_req = False
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------ connection
    def note_connected(self) -> None:
        with self._lock:
            self.conn_id += 1
            self.connected = True
            self.snapshot_t = None
            self.last_snapshot_t = None
            self.encoding = ENCODINGS[self.rejected_conns % len(ENCODINGS)]
            self.rejected = False
            self._conn_errors = 0
            self._logged = set()
            self._snap0 = self.stats["snapshots"]
            self.last_frame_t = self.clock()
            self._rows.clear()
            self._snap_pending.clear()
            # events of an earlier connection stay: they can only force
            # exact reads, never prove anything

    def note_disconnected(self, err: Optional[str] = None) -> None:
        with self._lock:
            self.connected = False
            self.snapshot_t = None
            self.last_snapshot_t = None
            self._rows.clear()
            self._snap_pending.clear()
            if err:
                self.last_error = err

    # ----------------------------------------------------- measurement
    def note_measure(self, kind: str, **kw: Any) -> None:
        """A MEASURED observation from the socket loop: "connect" (s: the
        websocket handshake, dial to open), "ping_rtt" (s: protocol ping to
        pong), "closed" (how a connection ended: close code / reason, HTTP
        status of a refused handshake, the local reason). This client keeps
        none of it; an observer subclass may. Nothing here is sent."""

    def _measure(self, kind: str, **kw: Any) -> None:
        try:
            self.note_measure(kind, **kw)
        except Exception:                                 # noqa: BLE001
            pass

    def request_reconnect(self) -> None:
        """Ask the socket loop to close this connection and dial again (the
        ordinary reconnect path, backoff included). Sends nothing itself."""
        self._reconnect_req = True

    # ---------------------------------------------------------- ingest
    def ingest(self, msg: Any, now: Optional[float] = None) -> int:
        """Apply one decoded frame; returns how many orders it touched."""
        if not isinstance(msg, Mapping):
            return 0
        now = self.clock() if now is None else now
        touched = []
        self._log_frame(msg)
        if msg.get("error") and not self.rejected and \
                self._conn_errors + 1 >= REJECT_AFTER and \
                self.stats["snapshots"] == self._snap0:
            self.log("private_ws_rejected", conn_id=self.conn_id,
                     encoding=self.encoding,
                     errors=self._conn_errors + 1,
                     last_error=str(msg.get("error"))[:160],
                     action="stream proves nothing; polling carries on")
        with self._lock:
            self.stats["frames"] += 1
            self.last_frame_t = now
            if "heartbeat" in msg:
                self.stats["heartbeats"] += 1
                return 0
            if msg.get("error"):
                # an error frame says the subscription is not what we
                # think: nothing may be proved until a fresh snapshot
                self.stats["errors"] += 1
                self._conn_errors += 1
                self.last_error = str(msg.get("error"))[:160]
                self.snapshot_t = None
                self.last_snapshot_t = None
                self._rows.clear()
                self._snap_pending.clear()
                if self._conn_errors >= REJECT_AFTER and \
                        self.stats["snapshots"] == self._snap0:
                    if not self.rejected:
                        self.rejected_conns += 1
                    self.rejected = True
                return 0
            snap = _get(msg, "orderSubscriptionSnapshot", "ordersSnapshot",
                        "order_subscription_snapshot")
            if isinstance(snap, Mapping):
                for o in snap.get("orders") or []:
                    if isinstance(o, Mapping) and o.get("id"):
                        self._snap_pending[str(o["id"])] = dict(o)
                if snap.get("eof"):
                    # events that arrived while the snapshot was paged in
                    # are newer than its rows and win
                    listed = set(self._snap_pending)
                    for oid, row in self._snap_pending.items():
                        held = self._rows.get(oid)
                        if held is None:
                            self._rows[oid] = row
                        elif _row_key(held) != _row_key(row):
                            # a refresh that disagrees with what the
                            # events said: which is newer is unknowable,
                            # so the exact read decides
                            self._event_t[oid] = now
                            self.stats["snapshot_missing_marked"] += 1
                            touched.append(oid)
                    self._snap_pending.clear()
                    # an order we knew as resting that a COMPLETE snapshot
                    # does not list has changed: read it exactly
                    for oid in [o for o in self._rows if o not in listed]:
                        self._rows.pop(oid, None)
                        self._event_t[oid] = now
                        self.stats["snapshot_missing_marked"] += 1
                        touched.append(oid)
                    if self.snapshot_t is None:
                        self.snapshot_t = now
                    self.last_snapshot_t = now
                    self.rejected = False
                    self.rejected_conns = 0
                    self.stats["snapshots"] += 1
                if not touched:
                    return 0
            upd = _get(msg, "orderSubscriptionUpdate", "orderUpdate",
                       "order_subscription_update")
            if isinstance(upd, Mapping):
                ex = upd.get("execution")
                o = _get(ex, "order") if isinstance(ex, Mapping) else None
                if not isinstance(o, Mapping):
                    o = upd.get("order")
                oid = None if not isinstance(o, Mapping) else o.get("id")
                if oid:
                    oid = str(oid)
                    self._rows[oid] = dict(o)
                    self._event_t[oid] = now
                    self.stats["events"] += 1
                    touched.append(oid)
                    if len(self._event_t) > 5000:
                        keep = sorted(self._event_t,
                                      key=self._event_t.get)[-1000:]
                        self._event_t = {k: self._event_t[k] for k in keep}
                else:
                    # an update we cannot attribute: prove nothing until
                    # the next snapshot
                    self.stats["errors"] += 1
                    self.snapshot_t = None
                    self.last_snapshot_t = None
        cb = self.on_event
        if cb is not None:
            for oid in touched:
                try:
                    cb(oid)
                except Exception:                         # noqa: BLE001
                    pass
        return len(touched)

    def _log_frame(self, msg: Mapping[str, Any]) -> None:
        """Once per connection: the first error frame IN FULL and the key
        names of the first frames of each shape (no order content)."""
        try:
            if msg.get("error"):
                if "error" not in self._logged:
                    self._logged.add("error")
                    self.log("private_ws_first_error_frame",
                             conn_id=self.conn_id,
                             frame=json.dumps(msg, default=str)[:600])
                return
            shape = ",".join(sorted(str(k) for k in msg))
            if shape not in self._logged and len(self._logged) < 8:
                self._logged.add(shape)
                self.log("private_ws_frame_shape", conn_id=self.conn_id,
                         keys=sorted(str(k) for k in msg),
                         request_id=_get(msg, "requestId", "request_id"),
                         subscription_type=_get(msg, "subscriptionType",
                                                "subscription_type"))
        except Exception:                                 # noqa: BLE001
            pass

    def note_alive(self, now: Optional[float] = None) -> None:
        """A websocket-protocol pong: the connection is alive (it proves
        nothing about the subscription; the periodic snapshot does)."""
        with self._lock:
            self.last_frame_t = self.clock() if now is None else now
            self.stats["pongs"] += 1

    # ---------------------------------------------------------- proofs
    def healthy(self, now: Optional[float] = None) -> bool:
        now = self.clock() if now is None else now
        with self._lock:
            return bool(self.connected and not self.rejected and
                        self.snapshot_t is not None and
                        self.last_snapshot_t is not None and
                        now - self.last_snapshot_t <=
                        self.snapshot_max_age_s and
                        self.last_frame_t is not None and
                        now - self.last_frame_t <= self.stale_s)

    def dirty(self, oid: str, last_exact: Optional[float]) -> bool:
        """An event for this order is newer than its last exact read (true
        on any connection: an event only ever forces a read)."""
        with self._lock:
            ev = self._event_t.get(str(oid))
        return ev is not None and (last_exact is None or ev >= last_exact)

    def proves_unchanged(self, oid: str, book_filled: Any,
                         last_exact: Optional[float],
                         now: Optional[float] = None) -> Optional[bool]:
        """True  = the stream proves the order is resting, unchanged.
        False = the stream saw something: read it exactly now.
        None  = the stream proves nothing (stale / unknown / in doubt): the
                caller uses its polling path exactly as without a stream."""
        now = self.clock() if now is None else now
        oid = str(oid)
        try:
            if self.dirty(oid, last_exact):
                with self._lock:
                    self.stats["dirty"] += 1
                return False
            if not self.healthy(now):
                with self._lock:
                    self.stats["unhealthy"] += 1
                return None
            with self._lock:
                snap_t = self.snapshot_t
                row = self._rows.get(oid)
                if last_exact is None or snap_t is None or \
                        last_exact < snap_t:
                    # its last exact read predates this connection's
                    # snapshot: whatever happened in between is unknown
                    self.stats["unknown_order"] += 1
                    return None
                if row is None:
                    self.stats["unknown_order"] += 1
                    return None
                state = str(row.get("state") or "").upper()
                if state not in _RESTING:
                    return False
                got = row_filled(row)
                if got is None:
                    return None
                if got != D(str(book_filled or "0")):
                    return False
                self.stats["proved"] += 1
                return True
        except Exception:                                 # noqa: BLE001
            return None

    def status(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = self.clock() if now is None else now
        with self._lock:
            return {"connected": self.connected, "conn_id": self.conn_id,
                    "healthy": bool(
                        self.connected and not self.rejected and
                        self.last_snapshot_t is not None and
                        now - self.last_snapshot_t <=
                        self.snapshot_max_age_s and
                        self.last_frame_t is not None and
                        now - self.last_frame_t <= self.stale_s),
                    "rejected": self.rejected,
                    "encoding": self.encoding,
                    "snapshot": self.snapshot_t is not None,
                    "snapshot_age_s": None if self.last_snapshot_t is None
                    else round(now - self.last_snapshot_t, 1),
                    "frame_age_s": None if self.last_frame_t is None else
                    round(now - self.last_frame_t, 1),
                    "orders_known": len(self._rows),
                    "last_error": self.last_error, **dict(self.stats),
                    "label": "private order stream: forces exact reads on "
                             "events; proves 'unchanged' only while fresh "
                             "and complete; never records a fill"}

    # ------------------------------------------------------------ socket
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._thread_main,
                                            name="pmus-private-ws",
                                            daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def _thread_main(self) -> None:
        import asyncio
        try:
            asyncio.run(self._run())
        except Exception as exc:                          # noqa: BLE001
            self.note_disconnected("%s:%s" % (type(exc).__name__,
                                              str(exc)[:160]))
            self.log("private_ws_thread_exit", err=self.last_error)

    async def _run(self) -> None:                         # pragma: no cover
        import asyncio
        import websockets
        backoff = 1.0
        while not self._stop:
            err = None
            info: Dict[str, Any] = {}
            t_dial = self.clock()
            try:
                # ping_interval=None: this loop pings itself so a pong can
                # be recorded as liveness (the SDK leaves keep-alive to the
                # library's protocol ping; no application heartbeat is sent)
                async with websockets.connect(
                        WS_URL, additional_headers=ws_headers(),
                        max_size=8 * 1024 * 1024, open_timeout=10,
                        ping_interval=None) as ws:
                    self._measure("connect", s=self.clock() - t_dial)
                    self.note_connected()
                    backoff = 1.0
                    snake = self.encoding == "docs_snake"
                    live = subscribe_frame_snake() if snake else \
                        subscribe_frame(SUB_ORDER)
                    await ws.send(json.dumps(guard_outbound(live)))
                    self.log("private_ws_connected", conn_id=self.conn_id)
                    self.log("private_ws_subscribe_sent",
                             conn_id=self.conn_id, encoding=self.encoding,
                             frame=json.dumps(live))
                    t_conn = self.clock()
                    last_ping = last_snap = -1e18
                    first_snap = True
                    while not self._stop:
                        now = self.clock()
                        if self._reconnect_req:
                            self._reconnect_req = False
                            err = "requested_reconnect"
                            break
                        if self.rejected and now - t_conn >= REJECT_HOLD_S:
                            # rejected: leave it up long enough to log,
                            # then reconnect with the other encoding
                            err = "rejected:%s" % self.encoding
                            break
                        every = 60.0 if self.rejected else SNAPSHOT_EVERY_S
                        if now - last_snap >= every:
                            last_snap = now
                            fr = subscribe_frame_snake() if snake else \
                                subscribe_frame(SUB_ORDER_SNAPSHOT)
                            await ws.send(json.dumps(guard_outbound(fr)))
                            if first_snap:
                                first_snap = False
                                self.log("private_ws_subscribe_sent",
                                         conn_id=self.conn_id,
                                         encoding=self.encoding,
                                         frame=json.dumps(fr))
                        if now - last_ping >= PING_S:
                            last_ping = now
                            try:
                                t_ping = self.clock()
                                pong = await ws.ping()
                                await asyncio.wait_for(pong, PING_TIMEOUT_S)
                                self._measure("ping_rtt",
                                              s=self.clock() - t_ping)
                                self.note_alive()
                            except asyncio.TimeoutError:
                                with self._lock:
                                    self.stats["ping_timeouts"] += 1
                                err = "ping_timeout"
                                break
                        try:
                            raw = await asyncio.wait_for(ws.recv(),
                                                         timeout=1.0)
                        except asyncio.TimeoutError:
                            continue
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", "replace")
                        try:
                            msg = json.loads(raw)
                        except (TypeError, ValueError):
                            continue
                        self.ingest(msg)
            except Exception as exc:                      # noqa: BLE001
                err = "%s:%s" % (type(exc).__name__, str(exc)[:160])
                info = close_info(exc)
            finally:
                self._measure("closed", local=err, **info)
                self.note_disconnected(err)
            if self._stop:
                break
            with self._lock:
                self.stats["reconnects"] += 1
            self.log("private_ws_reconnect", backoff_s=backoff, err=err)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX_S)
