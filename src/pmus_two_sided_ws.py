"""Realtime top-of-book feed for the PMUS sports two-sided maker bot.

OWNER 2026-11-14: "react to price changes in real time, stop being picked
off". Evidence: the first leg of a pair filled a median 19s after placement
and 41% within 15s -- stale quotes hit right after a game event, while the
bot polled the public gateway BBO only every LOOP_S=5s.

This module is a READ-ONLY market-data client. It opens the same
authenticated market stream the evidence recorder uses
(`src/pmus_ws_evidence_recorder.py`: WS_URL, Ed25519 `{ts}GET{path}` handshake
headers, `subscribe` frame with subscription_type 1 = market data, venue
heartbeat echo) and keeps a thread-safe {slug: bid, ask, t}. It sends only
`subscribe` frames (guard_outbound) and has no order path; the bot's main
thread does every cancel/place.

RELIABILITY 2026-12-02 (analysis/l5/ops/RELIABILITY_20261202.md): the venue
answers an application `{"heartbeat": {}}` with `{"error":
"invalid_message"}` (seen every ~20 s of idle in production, and on the
private stream on 29 Nov), and those error replies were counted as data
frames -- refreshing the liveness clock of a socket that delivered no
market data. Now: nothing but `subscribe` is sent; the link is kept and
proved alive by the websocket protocol ping/pong; an error frame is counted
and logged but is never liveness and never makes a cached top fresh.

Signing is `src/pmus_auth.signed_headers` (the order-free signer, tested
byte-identical to the executor); `tests/test_pmus_sports_two_sided.py`
asserts these headers, the subscribe frame and the top-of-book parse match
the recorder's so the two clients cannot drift silently.

Inert unless the bot runs with PMUS_TWO_SIDED_WS=1.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

WS_URL = "wss://api.polymarket.us/v1/ws/markets"      # == recorder.WS_URL
WS_PATH = "/v1/ws/markets"                              # == recorder.WS_PATH
SUB_MARKET_DATA = 1                                     # == recorder value
#: the venue SDK sends only subscribe/unsubscribe; an application
#: {"heartbeat": {}} is answered {"error": "invalid_message"}
OUTBOUND_FRAME_KEYS = frozenset({"subscribe"})

FRESH_S = float(os.getenv("PMUS_TWO_SIDED_WS_FRESH_S", "3"))
#: protocol ping cadence while the socket is idle (name kept for the env)
IDLE_HEARTBEAT_S = float(os.getenv("PMUS_TWO_SIDED_WS_HEARTBEAT_S", "20"))
SILENT_RECONNECT_S = float(os.getenv("PMUS_TWO_SIDED_WS_SILENT_S", "60"))
BACKOFF_MAX_S = float(os.getenv("PMUS_TWO_SIDED_WS_BACKOFF_MAX_S", "30"))
STALE_LOG_S = 60.0
# a long connection accumulates subscriptions for markets the bot released;
# beyond this many unwanted seats, reconnect with a fresh subscription set
MAX_DEAD_SUBS = 16


def _log(kind: str, **kw: Any) -> None:
    print("PMUS_TWO_SIDED " + json.dumps(
        {"kind": kind, "t": datetime.now(timezone.utc).isoformat(), **kw},
        default=str, separators=(",", ":")), flush=True)


# ------------------------------------------------------------- wire format

def ws_headers(now_ms: Optional[int] = None) -> dict:
    """Handshake headers: the recorder's scheme via the order-free signer.
    Content-Type is an HTTP-body header the recorder never sends."""
    from src import pmus_auth
    h = pmus_auth.signed_headers("GET", WS_PATH, now_ms)
    h.pop("Content-Type", None)
    return h


def subscribe_frame(slugs) -> dict:
    return {"subscribe": {"request_id": f"tsws-{uuid.uuid4().hex[:10]}",
                          "subscription_type": SUB_MARKET_DATA,
                          "market_slugs": sorted(slugs)}}


def guard_outbound(frame: Mapping[str, Any]) -> Mapping[str, Any]:
    bad = set(frame) - OUTBOUND_FRAME_KEYS
    if bad:
        raise RuntimeError(f"blocked outbound frame keys: {bad}")
    return frame


def _px(value: Any) -> Optional[str]:
    if isinstance(value, Mapping):
        return value.get("value") or value.get("px")
    return None if value is None else str(value)


def _top(levels: Any) -> Optional[str]:
    if isinstance(levels, list) and levels and isinstance(levels[0], Mapping):
        return _px(levels[0].get("px") or levels[0].get("price"))
    return None


def parse_tops(msg: Any, out: Optional[list] = None,
               slug_hint: str = "") -> List[Tuple[str, Optional[str],
                                                  Optional[str]]]:
    """(slug, best_bid, best_ask) for every book event in a frame. Same
    tolerant walk as recorder._walk_market_events/apply_events: explicit
    bestBid/bestAsk first, else the first level of bids / offers(asks);
    None = this frame did not carry that side."""
    if out is None:
        out = []
    if isinstance(msg, list):
        for item in msg:
            parse_tops(item, out, slug_hint)
        return out
    if not isinstance(msg, Mapping):
        return out
    slug = str(msg.get("marketSlug") or msg.get("market_slug")
               or msg.get("slug") or slug_hint or "")
    if slug and ("bids" in msg or "offers" in msg or "asks" in msg
                 or "bestBid" in msg or "best_bid" in msg
                 or "bestAsk" in msg or "best_ask" in msg):
        asks = msg.get("offers") if "offers" in msg else msg.get("asks")
        bid = _px(msg.get("bestBid") or msg.get("best_bid")) or \
            _top(msg.get("bids"))
        ask = _px(msg.get("bestAsk") or msg.get("best_ask")) or _top(asks)
        out.append((slug, bid, ask))
    for v in msg.values():
        parse_tops(v, out, slug)
    return out


def _dec(v: Optional[str]) -> Optional[D]:
    try:
        return None if v is None else D(str(v))
    except Exception:
        return None


def _strict_depth(msg: Mapping[str, Any]) -> Optional[Dict[str, D]]:
    """One atomic two-sided depth update; never carry sizes forward.

    This assumes both arrays describe a current book (verify on real wire
    frames before enabling). Explicit BBO, when present, must agree.
    Malformed, zero-size, duplicate, or incomplete levels are unusable.
    """
    def levels(rows, best):
        if not isinstance(rows, list) or not rows:
            return None
        vals = {}
        for row in rows:
            if not isinstance(row, Mapping):
                return None
            p = _dec(_px(row.get("px") if "px" in row else row.get("price")))
            q = _dec(_px(row.get("qty")))
            if (p is None or q is None or not p.is_finite()
                    or not q.is_finite() or not D(0) < p < D(1)
                    or q <= 0 or p in vals):
                return None
            vals[p] = q
        p = best(vals)
        return p, vals[p]
    b = levels(msg.get("bids"), max)
    a = levels(msg.get("offers") if "offers" in msg else msg.get("asks"), min)
    if b is None or a is None or b[0] >= a[0]:
        return None
    for keys, expected in ((("bestBid", "best_bid"), b[0]),
                           (("bestAsk", "best_ask"), a[0])):
        for key in keys:
            if key in msg:
                explicit = _dec(_px(msg[key]))
                if explicit is None or not explicit.is_finite() or explicit != expected:
                    return None
    return {"bid": b[0], "bid_qty": b[1], "ask": a[0], "ask_qty": a[1]}


def parse_depth_updates(msg: Any, out=None, slug_hint: str = "",
                        ts_hint=None) -> list:
    """Return (slug, depth or None, raw venue timestamp).
    An incomplete book invalidates depth; timestamp is evidence only.
    """
    if out is None:
        out = []
    if isinstance(msg, list):
        for item in msg:
            parse_depth_updates(item, out, slug_hint, ts_hint)
    elif isinstance(msg, Mapping):
        for key in ("transactTime", "transact_time", "timestamp", "ts",
                    "updateTime", "update_time", "eventTime", "event_time"):
            if msg.get(key) not in (None, ""):
                ts_hint = msg[key]
                break
        slug = str(msg.get("marketSlug") or msg.get("market_slug")
                   or msg.get("slug") or slug_hint or "")
        if slug and any(k in msg for k in (
                "bids", "offers", "asks", "bestBid", "bestAsk",
                "best_bid", "best_ask")):
            out.append((slug, _strict_depth(msg), ts_hint))
        for item in msg.values():
            parse_depth_updates(item, out, slug, ts_hint)
    return out


# ------------------------------------------------------------- the feed

ChangeFn = Callable[[str, Dict[str, D], Dict[str, D], float], None]


class TwoSidedWs:
    """Thread-safe latest top of book per slug, fed by a background socket.

    `on_change(slug, prev, new, t_mono)` is called from the socket thread
    whenever a slug's best bid or ask changes; the consumer must only
    enqueue there (the bot's state stays single-threaded)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 fresh_s: Optional[float] = None,
                 log: Callable[..., None] = _log):
        self.clock = clock
        self.fresh_s = FRESH_S if fresh_s is None else fresh_s
        self.log = log
        self._lock = threading.Lock()
        self._top: Dict[str, Dict[str, Any]] = {}
        self.capture_depth = (
            os.getenv("PMUS_EDGE_TAKER_WS_DEPTH", "0").strip() == "1"
            or os.getenv("PMUS_XV_SYNC_WS_RESEARCH", "0").strip() == "1")
        self._depth: Dict[str, Dict[str, Any]] = {}
        self._want: set = set()
        self.on_change: Optional[ChangeFn] = None
        self.conn_id = 0
        self.connected = False
        self.last_frame_t: Optional[float] = None
        self.reconnects = 0
        self.frames = 0
        self.updates = 0
        self.ws_hits = 0
        self.fallbacks = 0
        # REPORTING ONLY (2026-11-28 request audit): why the caller was sent
        # to the gateway. "no_book" = this socket never carried the market
        # (a candidate, a combo leg); "other_connection" = its last top came
        # on an earlier connection and the market is no longer subscribed;
        # "not_two_sided" = a one-sided or crossed top; "stale" = a
        # subscribed market on a socket that has gone quiet.
        self.fallback_why: Dict[str, int] = {}
        self.last_error: Optional[str] = None
        # error frames: counted, logged, never liveness (see module doc)
        self.error_frames = 0
        # last proof the link is up on THIS connection: a data frame or a
        # protocol pong. Decides the silent-stream reconnect only; book
        # freshness still needs a data frame (last_frame_t).
        self.last_alive_t: Optional[float] = None
        self._stale_logged: Dict[str, float] = {}
        self._stop = False
        self._thread: Optional[threading.Thread] = None

    # ---------------------------------------------------- consumer side
    def set_slugs(self, slugs) -> None:
        with self._lock:
            self._want = set(slugs)
            if self.capture_depth:
                self._depth = {s: v for s, v in self._depth.items()
                               if s in self._want}

    def wanted(self) -> set:
        with self._lock:
            return set(self._want)

    def fresh_bbo(self, slug: str, now: Optional[float] = None
                  ) -> Optional[Dict[str, D]]:
        """{'bid','ask'} when the WS view is current, else None (caller
        falls back to the gateway poll). Current = a two-sided, uncrossed
        top that either changed within fresh_s, or arrived on the socket
        that is open now and that socket delivered a frame within fresh_s
        (a book that did not change on a live stream is still the book)."""
        now = self.clock() if now is None else now
        with self._lock:
            top = self._top.get(slug)
            live = (self.connected and self.last_frame_t is not None and
                    now - self.last_frame_t <= self.fresh_s)
            ok = bool(top and top["bid"] is not None and
                      top["ask"] is not None and top["ask"] > top["bid"] and
                      (now - top["t"] <= self.fresh_s or
                       (live and top["conn"] == self.conn_id)))
            if ok:
                self.ws_hits += 1
                return {"bid": top["bid"], "ask": top["ask"]}
            self.fallbacks += 1
            why = ("no_book" if top is None else
                   "not_two_sided" if (top["bid"] is None or
                                       top["ask"] is None or
                                       top["ask"] <= top["bid"]) else
                   "other_connection" if top["conn"] != self.conn_id
                   else "stale")
            self.fallback_why[why] = self.fallback_why.get(why, 0) + 1
        if top is not None and \
                now - self._stale_logged.get(slug, -1e9) >= STALE_LOG_S:
            self._stale_logged[slug] = now
            self.log("ws_stale", slug=slug, age_s=round(now - top["t"], 2),
                     connected=self.connected, fallback="gateway_poll")
        return None

    def fresh_depth(self, slug: str, now: Optional[float] = None
                    ) -> Optional[Dict[str, D]]:
        """Strict per-market receive age, current connection, matching top.

        A pong or another market's update never refreshes depth. No REST
        fallback here. Local receive freshness is not exchange-time proof.
        """
        sample = self.fresh_depth_evidence(slug, now)
        return sample["depth"] if sample is not None else None

    def fresh_depth_evidence(self, slug: str, now: Optional[float] = None
                             ) -> Optional[Dict[str, Any]]:
        """Research provenance alongside the same strict depth snapshot."""
        now = self.clock() if now is None else now
        with self._lock:
            d = self._depth.get(slug)
            top = self._top.get(slug)
            if (not self.capture_depth or not self.connected
                    or slug not in self._want or d is None or top is None
                    or d["conn"] != self.conn_id or top["conn"] != self.conn_id
                    or not 0 <= now - d["t"] <= self.fresh_s
                    or d["data"]["bid"] != top["bid"]
                    or d["data"]["ask"] != top["ask"]):
                return None
            return {"depth": dict(d["data"]), "age_s": now - d["t"],
                    "source_ts": d.get("source_ts"), "conn_id": d["conn"]}

    def status(self) -> Dict[str, Any]:
        now = self.clock()
        with self._lock:
            return {"connected": self.connected, "conn_id": self.conn_id,
                    # nothing subscribed: the client deliberately holds no
                    # socket (it reconnects within ~1 s once a market is
                    # wanted); not a feed failure
                    "idle_no_markets": not self._want and not self.connected,
                    "error_frames": self.error_frames,
                    "last_alive_age_s": (None if self.last_alive_t is None
                                         else round(now - self.last_alive_t,
                                                    2)),
                    "reconnects": self.reconnects, "frames": self.frames,
                    "book_updates": self.updates,
                    "subscribed_want": len(self._want),
                    "last_frame_age_s": (None if self.last_frame_t is None
                                         else round(now - self.last_frame_t, 2)),
                    "ws_bbo_hits": self.ws_hits,
                    "gateway_fallbacks": self.fallbacks,
                    "gateway_fallbacks_by_cause": dict(self.fallback_why),
                    "last_error": self.last_error}

    # ---------------------------------------------------- feed side
    def ingest(self, msg: Any, now: Optional[float] = None) -> int:
        """Fold one received frame; fire on_change per moved slug."""
        now = self.clock() if now is None else now
        tape = getattr(self, "tape_fn", None)
        if tape is not None:
            try:
                tape(msg)                 # recording only; never raises
            except Exception:             # noqa: BLE001
                pass
        if isinstance(msg, Mapping) and msg.get("error"):
            # a rejection is not market data: it proves neither that the
            # subscription delivers nor that a cached top is current
            with self._lock:
                self.error_frames += 1
            return 0
        changes = []
        with self._lock:
            self.frames += 1
            self.last_frame_t = now
            self.last_alive_t = now
            for slug, b, a in parse_tops(msg):
                bid, ask = _dec(b), _dec(a)
                cur = self._top.get(slug)
                prev = None if cur is None else {"bid": cur["bid"],
                                                 "ask": cur["ask"]}
                nb = bid if bid is not None else (cur or {}).get("bid")
                na = ask if ask is not None else (cur or {}).get("ask")
                self._top[slug] = {"bid": nb, "ask": na, "t": now,
                                   "conn": self.conn_id}
                self.updates += 1
                if prev and None not in (prev["bid"], prev["ask"], nb, na) \
                        and (prev["bid"] != nb or prev["ask"] != na):
                    changes.append((slug, prev, {"bid": nb, "ask": na}))
            if self.capture_depth:
                for slug, data, source_ts in parse_depth_updates(msg):
                    if data is None or slug not in self._want:
                        self._depth.pop(slug, None)
                    else:
                        self._depth[slug] = {"data": data, "t": now,
                                             "conn": self.conn_id,
                                             "source_ts": source_ts}
        cb = self.on_change
        if cb is not None:
            for slug, prev, new in changes:
                try:
                    cb(slug, prev, new, now)
                except Exception as exc:                  # noqa: BLE001
                    self.log("ws_callback_error", err=str(exc)[:160])
        return len(changes)

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._thread_main,
                                             name="pmus-two-sided-ws",
                                             daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def _thread_main(self) -> None:
        import asyncio
        try:
            asyncio.run(self._run())
        except Exception as exc:                          # noqa: BLE001
            self.log("ws_thread_exit", err=f"{type(exc).__name__}:"
                                           f"{str(exc)[:160]}")

    async def _run(self) -> None:
        import asyncio
        import websockets
        backoff = 1.0
        while not self._stop:
            if not self.wanted():
                await asyncio.sleep(1.0)
                continue
            err = None
            try:
                async with websockets.connect(
                        WS_URL, additional_headers=ws_headers(),
                        max_size=8 * 1024 * 1024, open_timeout=10) as ws:
                    with self._lock:
                        self.conn_id += 1
                        self.connected = True
                        self.last_frame_t = self.clock()
                        self.last_alive_t = self.last_frame_t
                    backoff = 1.0
                    subscribed: set = set()
                    last_ping = self.clock()
                    pong = None
                    self.log("ws_connected", conn_id=self.conn_id,
                             want=len(self.wanted()))
                    while not self._stop:
                        want = self.wanted()
                        add = want - subscribed
                        if add:
                            await ws.send(json.dumps(guard_outbound(
                                subscribe_frame(add))))
                            subscribed |= add
                        if len(subscribed - want) > MAX_DEAD_SUBS:
                            err = "resubscribe_fresh_set"
                            break
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except asyncio.TimeoutError:
                            now = self.clock()
                            if pong is not None and pong.done():
                                if not pong.cancelled() and \
                                        pong.exception() is None:
                                    with self._lock:
                                        self.last_alive_t = now
                                pong = None
                            if pong is None and \
                                    now - last_ping >= IDLE_HEARTBEAT_S:
                                # protocol ping, not an application frame
                                pong = await ws.ping()
                                last_ping = now
                            alive = self.last_alive_t
                            if alive is not None and \
                                    now - alive > SILENT_RECONNECT_S:
                                err = "silent_stream"
                                self.log("ws_stale", reason="silent_stream",
                                         silent_s=round(now - alive))
                                break
                            continue
                        try:
                            msg = json.loads(raw)
                        except (TypeError, ValueError):
                            continue
                        if isinstance(msg, dict) and msg.get("error"):
                            self.log("ws_error_frame",
                                     frame=json.dumps(msg)[:300],
                                     count=self.error_frames + 1)
                        self.ingest(msg)
            except Exception as exc:                      # noqa: BLE001
                err = f"{type(exc).__name__}:{str(exc)[:160]}"
            finally:
                with self._lock:
                    self.connected = False
            if self._stop:
                break
            self.reconnects += 1
            self.last_error = err
            self.log("ws_reconnect", attempt=self.reconnects,
                     backoff_s=backoff, err=err)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX_S)
