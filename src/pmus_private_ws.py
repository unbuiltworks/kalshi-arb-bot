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
OUTBOUND_FRAME_KEYS = frozenset({"subscribe", "heartbeat"})

ON = os.getenv("PMUS_TWO_SIDED_PRIVATE_WS", "0").strip() == "1"
STALE_S = float(os.getenv("PMUS_PRIVATE_WS_STALE_S", "10"))
IDLE_HEARTBEAT_S = float(os.getenv("PMUS_PRIVATE_WS_HEARTBEAT_S", "5"))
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


def subscribe_frame() -> dict:
    return {"subscribe": {"requestId": "pws-%s" % uuid.uuid4().hex[:10],
                          "subscriptionType": SUB_ORDER}}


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
        self.last_frame_t: Optional[float] = None
        self._rows: Dict[str, Dict[str, Any]] = {}
        self._event_t: Dict[str, float] = {}
        self._snap_pending: Dict[str, Dict[str, Any]] = {}
        self.on_event: Optional[Callable[[str], None]] = None
        self.stats = {"frames": 0, "events": 0, "snapshots": 0,
                      "errors": 0, "reconnects": 0, "proved": 0,
                      "dirty": 0, "unhealthy": 0, "unknown_order": 0}
        self.last_error: Optional[str] = None
        self._stop = False
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------ connection
    def note_connected(self) -> None:
        with self._lock:
            self.conn_id += 1
            self.connected = True
            self.snapshot_t = None
            self.last_frame_t = self.clock()
            self._rows.clear()
            self._snap_pending.clear()
            # events of an earlier connection stay: they can only force
            # exact reads, never prove anything

    def note_disconnected(self, err: Optional[str] = None) -> None:
        with self._lock:
            self.connected = False
            self.snapshot_t = None
            self._rows.clear()
            self._snap_pending.clear()
            if err:
                self.last_error = err

    # ---------------------------------------------------------- ingest
    def ingest(self, msg: Any, now: Optional[float] = None) -> int:
        """Apply one decoded frame; returns how many orders it touched."""
        if not isinstance(msg, Mapping):
            return 0
        now = self.clock() if now is None else now
        touched = []
        with self._lock:
            self.stats["frames"] += 1
            self.last_frame_t = now
            if msg.get("error"):
                # an error frame says the subscription is not what we
                # think: nothing may be proved until a fresh snapshot
                self.stats["errors"] += 1
                self.last_error = str(msg.get("error"))[:160]
                self.snapshot_t = None
                self._rows.clear()
                self._snap_pending.clear()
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
                    for oid, row in self._snap_pending.items():
                        self._rows.setdefault(oid, row)
                    self._snap_pending.clear()
                    self.snapshot_t = now
                    self.stats["snapshots"] += 1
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
        cb = self.on_event
        if cb is not None:
            for oid in touched:
                try:
                    cb(oid)
                except Exception:                         # noqa: BLE001
                    pass
        return len(touched)

    # ---------------------------------------------------------- proofs
    def healthy(self, now: Optional[float] = None) -> bool:
        now = self.clock() if now is None else now
        with self._lock:
            return bool(self.connected and self.snapshot_t is not None and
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
                    "snapshot": self.snapshot_t is not None,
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
            try:
                async with websockets.connect(
                        WS_URL, additional_headers=ws_headers(),
                        max_size=8 * 1024 * 1024, open_timeout=10) as ws:
                    self.note_connected()
                    backoff = 1.0
                    await ws.send(json.dumps(guard_outbound(
                        subscribe_frame())))
                    last_hb = self.clock()
                    self.log("private_ws_connected", conn_id=self.conn_id)
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(),
                                                         timeout=1.0)
                        except asyncio.TimeoutError:
                            now = self.clock()
                            if now - last_hb >= IDLE_HEARTBEAT_S:
                                await ws.send(json.dumps(guard_outbound(
                                    {"heartbeat": {}})))
                                last_hb = now
                            lf = self.last_frame_t
                            if lf is not None and \
                                    now - lf > SILENT_RECONNECT_S:
                                err = "silent_stream"
                                break
                            continue
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", "replace")
                        try:
                            msg = json.loads(raw)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(msg, dict) and "heartbeat" in msg:
                            await ws.send(json.dumps(guard_outbound(
                                {"heartbeat": {}})))
                            last_hb = self.clock()
                        self.ingest(msg)
            except Exception as exc:                      # noqa: BLE001
                err = "%s:%s" % (type(exc).__name__, str(exc)[:160])
            finally:
                self.note_disconnected(err)
            if self._stop:
                break
            with self._lock:
                self.stats["reconnects"] += 1
            self.log("private_ws_reconnect", backoff_s=backoff, err=err)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX_S)
