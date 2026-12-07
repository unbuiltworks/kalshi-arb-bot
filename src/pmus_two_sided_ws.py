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
# RC4 CAUSAL FRESHNESS (PMUS_RC4_CAUSAL_FRESHNESS, default OFF). A book is
# current only if THAT market carried a data frame within max_quiet_s
# (venue timestamp when the frame has one, else receipt time). Connection
# status and other markets' frames never make a quiet book fresh. LIVE
# 2026-12-07 RC3 heartbeat: connected=true with last_frame_age_s 2114.5.
CAUSAL_FRESHNESS = os.getenv("PMUS_RC4_CAUSAL_FRESHNESS", "0").strip() \
    .lower() in ("1", "true", "on")
#: protocol ping cadence while the socket is idle (name kept for the env)
IDLE_HEARTBEAT_S = float(os.getenv("PMUS_TWO_SIDED_WS_HEARTBEAT_S", "20"))
SILENT_RECONNECT_S = float(os.getenv("PMUS_TWO_SIDED_WS_SILENT_S", "60"))
BACKOFF_MAX_S = float(os.getenv("PMUS_TWO_SIDED_WS_BACKOFF_MAX_S", "30"))
STALE_LOG_S = 60.0
# a long connection accumulates subscriptions for markets the bot released;
# beyond this many unwanted seats, reconnect with a fresh subscription set
MAX_DEAD_SUBS = 16


def max_quiet_s() -> float:
    """Per-market quiet limit: PMUS_TWO_SIDED_WS_MAX_QUIET_S (default 8 s),
    never above the idle heartbeat setting."""
    try:
        q = float(os.getenv("PMUS_TWO_SIDED_WS_MAX_QUIET_S", "8"))
    except ValueError:
        q = 8.0
    return max(0.0, min(q, IDLE_HEARTBEAT_S))


_VENUE_TS_KEYS = ("transactTime", "timestamp", "ts", "time")


def venue_age_s(msg: Any, now_wall: float) -> Optional[float]:
    """Age of a frame by its own venue timestamp (epoch s / ms / ISO), or
    None when the frame carries none. Receipt time is used otherwise."""
    if not isinstance(msg, Mapping):
        return None
    for src in (msg, msg.get("marketData") if isinstance(
            msg.get("marketData"), Mapping) else None):
        if not src:
            continue
        for k in _VENUE_TS_KEYS:
            v = src.get(k)
            if v is None:
                continue
            try:
                if isinstance(v, (int, float)) or str(v).replace(
                        ".", "", 1).isdigit():
                    x = float(v)
                    x = x / 1000.0 if x > 1e11 else x
                else:
                    x = datetime.fromisoformat(
                        str(v).replace("Z", "+00:00")).timestamp()
                return max(0.0, now_wall - x)
            except (ValueError, TypeError):
                continue
    return None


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


def _lvl_qty(levels: Any) -> Optional[str]:
    if isinstance(levels, list) and levels and isinstance(levels[0], Mapping):
        q = levels[0].get("qty", levels[0].get("size",
                                               levels[0].get("quantity")))
        return _px(q)
    return None


def parse_top_qty(msg: Any, out: Optional[list] = None,
                  slug_hint: str = "") -> List[Tuple[str, Optional[str],
                                                     Optional[str]]]:
    """(slug, best bid qty, best ask qty) for every frame that carries
    level LISTS (first level = best, as the venue serves them). Memory
    only, for the L5 hybrid shadow's depth input."""
    if out is None:
        out = []
    if isinstance(msg, list):
        for item in msg:
            parse_top_qty(item, out, slug_hint)
        return out
    if not isinstance(msg, Mapping):
        return out
    slug = str(msg.get("marketSlug") or msg.get("market_slug")
               or msg.get("slug") or slug_hint or "")
    asks = msg.get("offers") if "offers" in msg else msg.get("asks")
    bids = msg.get("bids")
    if slug and (isinstance(bids, list) or isinstance(asks, list)):
        out.append((slug, _lvl_qty(bids), _lvl_qty(asks)))
    for v in msg.values():
        if isinstance(v, (list, Mapping)):
            parse_top_qty(v, out, slug)
    return out


def _dec(v: Optional[str]) -> Optional[D]:
    try:
        return None if v is None else D(str(v))
    except Exception:
        return None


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
        if CAUSAL_FRESHNESS:
            return self._fresh_bbo_causal(slug, now)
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

    def market_age_s(self, slug: str, now: Optional[float] = None
                     ) -> Optional[float]:
        """Seconds since THIS market's last data frame (venue-timestamp
        corrected when the frame had one), None if never seen."""
        now = self.clock() if now is None else now
        top = self._top.get(slug)
        dq = (self.__dict__.get("_top_qty") or {}).get(slug)
        ts = [x for x in ((top or {}).get("t"), (dq or {}).get("t"))
              if x is not None]
        if not ts:
            return None
        age = now - max(ts)
        lag = max((x.get("venue_lag_s") or 0.0) for x in (top or {}, dq or {}))
        return age + lag

    def _fresh_bbo_causal(self, slug: str, now: float
                          ) -> Optional[Dict[str, D]]:
        q = max_quiet_s()
        with self._lock:
            top = self._top.get(slug)
            age = None if top is None else self.market_age_s(slug, now)
            two = bool(top and top["bid"] is not None and
                       top["ask"] is not None and top["ask"] > top["bid"])
            if two and age is not None and age <= q:
                self.ws_hits += 1
                return {"bid": top["bid"], "ask": top["ask"]}
            self.fallbacks += 1
            why = ("no_book" if top is None else "not_two_sided"
                   if not two else "stale_quiet")
            self.fallback_why[why] = self.fallback_why.get(why, 0) + 1
        return None

    def fresh_depth(self, slug: str, max_age_s: float = 10.0,
                    now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Top-of-book quantities last seen on the socket, or None."""
        now = self.clock() if now is None else now
        with self._lock:
            hit = (self.__dict__.get("_top_qty") or {}).get(slug)
        if not hit or now - hit["t"] > max_age_s or (
                hit.get("bid_qty") is None and hit.get("ask_qty") is None):
            return None
        return {"bid_qty": hit.get("bid_qty"), "ask_qty": hit.get("ask_qty"),
                "source": "ws"}

    def depth_probe(self, slug: str, max_age_s: float = 10.0,
                    now: Optional[float] = None
                    ) -> "tuple[Optional[Dict[str, Any]], Optional[str]]":
        """(depth, None) or (None, precise reason), LOCK-FREE (a dict read
        under the GIL; the feed thread replaces entries whole) so the
        shadow hook never waits on the socket lock. Depth is current when
        a quantity frame arrived within max_age_s, or the socket that
        delivered it is still the open one (a quiet book on a live stream
        is still the book). Reasons: no_depth_seen, empty_levels,
        stale_disconnected:<age>s, stale_other_connection:<age>s."""
        now = self.clock() if now is None else now
        hit = (self.__dict__.get("_top_qty") or {}).get(slug)
        if not hit:
            return None, ("no_depth_seen:not_subscribed"
                          if slug not in self._want else "no_depth_seen")
        if hit.get("bid_qty") is None and hit.get("ask_qty") is None:
            return None, "empty_levels"
        age = now - hit["t"]
        if CAUSAL_FRESHNESS:
            age = self.market_age_s(slug, now)
            if age is None or age > min(max_age_s, max_quiet_s()):
                return None, "stale_quiet:%.1fs" % (age or 0.0)
            return {"bid_qty": hit.get("bid_qty"),
                    "ask_qty": hit.get("ask_qty"), "source": "ws",
                    "age_s": round(age, 3)}, None
        if age > max_age_s:
            if not self.connected:
                return None, "stale_disconnected:%.1fs" % age
            if hit.get("conn") != self.conn_id:
                return None, "stale_other_connection:%.1fs" % age
        out = {"bid_qty": hit.get("bid_qty"), "ask_qty": hit.get("ask_qty"),
               "source": "ws", "age_s": round(age, 3)}
        return out, None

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
        vage = venue_age_s(msg, time.time()) if CAUSAL_FRESHNESS else None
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
                                   "conn": self.conn_id,
                                   "venue_lag_s": vage}
                self.updates += 1
                if prev and None not in (prev["bid"], prev["ask"], nb, na) \
                        and (prev["bid"] != nb or prev["ask"] != na):
                    changes.append((slug, prev, {"bid": nb, "ask": na}))
            try:
                dq = self.__dict__.setdefault("_top_qty", {})
                for slug, bq, aq in parse_top_qty(msg):
                    cur = dq.get(slug) or {}
                    dq[slug] = {"bid_qty": _dec(bq) if bq is not None
                                else cur.get("bid_qty"),
                                "ask_qty": _dec(aq) if aq is not None
                                else cur.get("ask_qty"), "t": now,
                                "conn": self.conn_id,
                                "venue_lag_s": vage}
            except Exception:                             # noqa: BLE001
                pass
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
