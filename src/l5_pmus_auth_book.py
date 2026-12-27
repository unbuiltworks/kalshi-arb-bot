"""The AUTHENTICATED Polymarket US BTC15m book, held live for the L5 engine.

WHY THIS EXISTS. The public gateway exposes a BTC15m market only partway into
its own window (09ecc33): the live window 404s while the authenticated stream
already carries it trading at +6.8s. The L5 engine was therefore structurally
blind exactly while L5 opens his sequence. This module reads the book over the
authenticated markets WebSocket instead, the same stream and the same parser
the evidence recorder uses, so what the engine prices against is what the
recorder records.

REUSED, NOT REIMPLEMENTED: `auth_headers` (Ed25519 over `{ts}GET{path}`),
`subscribe_frames`, `guard_outbound` and `apply_events` all come from
`pmus_ws_evidence_recorder`. Only subscription to the clock-derived BTC15m
windows is new: the gateway does not list series 375's events at all, so the
slug comes from the wall clock, and the NEXT window is subscribed LEAD_S before
it opens so its first book is never missed.

READ-ONLY. The markets stream carries book and trade data only; every outbound
frame passes `guard_outbound`, which admits subscribe/unsubscribe/heartbeat and
nothing else.

OBSERVABILITY IS MEASURED, NOT ASSUMED. For every window it records the receipt
time of the first two-sided book and of the first trade, against the window's
own start, so "observable from the beginning" is a number per window.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import random
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from src import pmus_ws_evidence_recorder as R
from src import l5_asset_spec as ASPEC

#: The series this module's own window/slug helpers follow. `L5_ASSET_SPEC`
#: unset => btc15m, i.e. exactly the historical "cpc-btc-updown-15m-" / 900.
SPEC = ASPEC.selected("btc15m")
WINDOW_S = int(SPEC.window_s)
#: subscribe the next window this long before it opens
LEAD_S = 120.0
#: reconnect with a fresh subscription set once this many slugs accumulate
MAX_SUBSCRIBED = 6
#: an open window with no book forces a FRESH CONNECTION this often.
#: MEASURED 2026-09-24. A market-data subscription placed before a window
#: opens stays silent ~3 min (0015z +184.5s, 2345z +186.7s, 0115z +184.3s).
#: Re-sending the subscribe on the SAME connection does not help: 0115z got
#: 51 re-subscribes from +0.1s and still no book until +184.3s. A FRESH
#: connection subscribing to an already-live market gets the full snapshot
#: at once, three for three: 0000z +300.5s, 0030z +236.5s, 0100z +279.1s,
#: each the instant the restarted service connected.
#: 0415z: a reconnect at +0.1s landed before the market was live and went
#: silent; the 10s retry got the book at +10.8s, after trading began at
#: +6.9s. Retrying every 3s bounds that to ~+3s.
RESUB_EVERY_S = 3.0
#: after this many fruitless reconnects in one window, slow to RESUB_SLOW_S.
#: 2026-09-24 10:00Z (venue weekly maintenance, Thu 06:00-08:00 ET) produced
#: no frames at all and 3s reconnects ran ~12/min on the shared key; a
#: healthy window needs 1-2, so 10 is far outside normal and never delays one.
RESUB_FAST_MAX = 10
RESUB_SLOW_S = 30.0
#: a connected socket silent this long while the open window already has a
#: book is treated as dead and replaced. 2026-09-24 1215z, after the venue's
#: post-maintenance server restarts ("1001 server shutting down" x3), our
#: socket stayed open but delivered 26 book updates in the window while the
#: independent recorder received 1,747; 115 L5 actions were refused STALE.
#: A legitimately quiet market was measured silent ~2.8s, far below this.
STALL_S = 10.0
#: RECONNECT BACKOFF. 2026-12 BTC5m: while the venue held BTC markets at
#: MARKET_STATE_HALTED with empty books it closed the socket every 25-40 s
#: with 1001 "server shutting down"; the backoff was reset to 1 s on every
#: successful handshake, so ~250 connects ran in ~75 min. The backoff now
#: grows 1,2,4,8,16,30 s (with jitter) across repeated QUICK closes and is
#: reset only once a connection has survived BACKOFF_RESET_S or delivered
#: an OPEN two-sided book.
BACKOFF_STEPS_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
BACKOFF_JITTER = 0.2
BACKOFF_RESET_S = 60.0
#: a slug that delivered ANY market frame (book, or only a state such as
#: HALTED) this recently on the current connection is live on it: a fresh
#: connection cannot get it anything this one is not already receiving.
#: The resubscribe exists for SILENT subscriptions (measured 2026-09-24).
SLUG_LIVE_S = RESUB_SLOW_S
#: an {"error": "invalid_message"} arriving this soon after one of our
#: outbound heartbeats is attributed to that heartbeat.
INVALID_ATTRIB_S = 2.0


def window_start(now: Optional[float] = None) -> int:
    t = time.time() if now is None else now
    return int(t // WINDOW_S) * WINDOW_S


def slug_for(ws: int) -> str:
    d = dt.datetime.fromtimestamp(ws, dt.timezone.utc)
    return "%s%s-%02d%02dz" % (
        SPEC.market_prefix, d.strftime("%Y-%m-%d"), d.hour, d.minute)


def slug_start(slug: str) -> Optional[int]:
    try:
        d = dt.datetime.strptime(slug[-16:], "%Y-%m-%d-%H%Mz")
    except ValueError:
        return None
    return int(d.replace(tzinfo=dt.timezone.utc).timestamp())


def wanted_slugs(now: Optional[float] = None, lead_s: float = LEAD_S) -> List[str]:
    """The window trading now, plus the next one once it is within lead_s."""
    t = time.time() if now is None else now
    ws = window_start(t)
    out = [slug_for(ws)]
    if (ws + WINDOW_S) - t <= lead_s:
        out.append(slug_for(ws + WINDOW_S))
    return out


#: a lag above this says a reconnect backlog is draining, not that the venue
#: is slow. Two such bursts appeared in 8 recorded windows; outside them the
#: median lag was 0.0s and the p90 0.1s.
GAP_LAG_S = 1.0
#: how far back `snapshot`'s `gap_suspected` looks (receipt time)
GAP_RECENT_S = 10.0


def parse_venue_time(v: Any) -> Optional[float]:
    """The venue's RFC3339 trade timestamp as an epoch, or None.

    Nanosecond precision is truncated to microseconds because that is what
    `datetime` accepts; the discarded digits are far below the resolution any
    decision here uses. Unparseable is None and is COUNTED, never guessed at:
    a row we cannot time must not be allowed to look timely.
    """
    if not v:
        return None
    s = str(v).strip().replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        frac, tz = rest, ""
        for mark in ("+", "-"):
            if mark in rest:
                frac, tz = rest.split(mark, 1)
                tz = mark + tz
                break
        s = "%s.%s%s" % (head, (frac + "000000")[:6], tz)
    try:
        d = dt.datetime.fromisoformat(s)
    except Exception:                                          # noqa: BLE001
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.timestamp()



#: readiness failures that are NOT market-data integrity failures: the book
#: is correctly reconstructed and simply not tradable right now.
INTEGRITY_OK_REASONS = frozenset({"ONE_SIDED", "MARKET_NOT_OPEN"})


def book_invalid(s: Optional[Dict[str, Any]]) -> Optional[str]:
    """THE one validity rule for a top of book, shared by readiness and by
    snapshot() (which every execution path reads). None when usable."""
    if not s or (s.get("bid") is None and s.get("ask") is None):
        return "NO_BOOK"
    if s.get("bid") is None or s.get("ask") is None:
        return "ONE_SIDED"
    try:
        from decimal import Decimal
        if Decimal(str(s["ask"])) <= Decimal(str(s["bid"])):
            return "LOCKED_OR_CROSSED"
    except Exception:
        return "UNPARSEABLE"
    return None


class AuthBook:
    """Live authenticated book for the BTC15m windows, on a daemon thread."""

    def __init__(self, *, clock: Callable[[], float] = time.time,
                 lead_s: float = LEAD_S,
                 slugs_fn: Optional[Callable[[float, float],
                                             List[str]]] = None,
                 window_s: float = WINDOW_S) -> None:
        self.clock = clock
        self.lead_s = lead_s
        #: THE SERIES' WINDOW LENGTH. Defaults to 15 minutes, so every
        #: existing caller is unchanged. BTC5m passes 300: before this the
        #: fold judged a 5-minute market "open" for 15 minutes (resub_due)
        #: and looked for a 15-MINUTE slug when deciding whether a silent
        #: socket was dead (stall_due), so a stalled BTC5m socket was never
        #: replaced.
        self.window_s = float(window_s)
        #: NON-MARKET FRAMES (subscription acks, venue errors), sanitized
        #: and bounded. They were previously dropped unread, so a refused
        #: subscription was indistinguishable from a quiet market.
        self.control_frames: List[dict] = []
        self.control_frames_n = 0
        #: WHICH SLUGS THIS FEED SUBSCRIBES, as (now, lead_s) -> [slug].
        #: Defaults to the 15-minute `wanted_slugs`, so every existing
        #: caller is unchanged. The fold below -- ingest, snapshot, stall
        #: detection, resubscription -- reads no window length and is
        #: series-agnostic; only slug SELECTION is series-specific, which
        #: is why this is the one thing that needed injecting. BTC5m
        #: supplies a 5-minute selector so its preflight has the same
        #: authenticated-socket fallback BTC15m already relies on.
        self.slugs_fn = slugs_fn or wanted_slugs
        self.lock = threading.Lock()
        self.state: Dict[str, dict] = {}
        self.first_book: Dict[str, float] = {}
        self.first_trade: Dict[str, float] = {}
        #: DIAGNOSTIC ONLY: compact shape of the frames a market received
        #: before its first two-sided book, so a late first book can be
        #: attributed to the venue (one-sided / pre-open) or to our fold
        self.pre_book: Dict[str, List[dict]] = {}
        self.pre_book_n: Dict[str, int] = {}
        self.first_state: Dict[str, Dict[str, float]] = {}
        self.forced_reconnect = False
        self.stall_reconnects = 0
        self.last_stall_t = 0.0
        #: slug -> [first forced-reconnect t, last, count]
        self.resub: Dict[str, List[float]] = {}
        self.connected = False
        self.last_frame_t: Optional[float] = None
        self.connects = 0
        self.errors: List[str] = []
        self.subscribed: List[str] = []
        #: slugs whose subscription went out BEFORE their window opened
        self.subscribed_at_open: set = set()
        self._thread: Optional[threading.Thread] = None
        self._stop = False
        #: slug -> last time THIS connection delivered a market frame for it
        self.slug_frame_t: Dict[str, float] = {}
        #: reconnect backoff state (see BACKOFF_STEPS_S)
        self.backoff_i = 0
        self.last_backoff_s = 0.0
        self.quick_closes = 0
        self.conn_t: Optional[float] = None
        self.conn_open_book = False
        #: outbound heartbeats; switched off once the venue is seen to answer
        #: them with invalid_message (see note_control_frame)
        self.heartbeats_enabled = True
        self.heartbeats_sent = 0
        self.last_hb_sent_t: Optional[float] = None
        self.invalid_messages = 0
        self.invalid_after_heartbeat = 0
        self.empty_subscribes_skipped = 0

    # ------------------------------------------------------------ fold
        #: optional callable(raw_frame, now). See ingest().
        self.frame_observer: Optional[Callable[[Any, float], None]] = None
        self.observer_errors = 0

    @staticmethod
    def market_states(msg: Any, out: Optional[Dict[str, str]] = None
                      ) -> Dict[str, str]:
        """{slug: MARKET_STATE_*} wherever a frame carries one. The recorder's
        parser folds prices and depth only; the venue's own trading state is
        read here from the same frames (docs: marketData.state)."""
        out = {} if out is None else out
        if isinstance(msg, list):
            for m in msg:
                AuthBook.market_states(m, out)
        elif isinstance(msg, dict):
            slug = msg.get("marketSlug") or msg.get("market_slug")
            st = msg.get("state")
            if slug and isinstance(st, str) and st.startswith("MARKET_STATE_"):
                out[str(slug)] = st
            for v in msg.values():
                if isinstance(v, (dict, list)):
                    AuthBook.market_states(v, out)
        return out

    @staticmethod
    def frame_shapes(msg: Any, out: Optional[List[dict]] = None) -> List[dict]:
        """Every market-data dict in a frame, reduced to its shape."""
        out = [] if out is None else out
        if isinstance(msg, list):
            for m in msg:
                AuthBook.frame_shapes(m, out)
        elif isinstance(msg, dict):
            slug = msg.get("marketSlug") or msg.get("market_slug")
            if slug and any(k in msg for k in ("bids", "offers", "asks",
                                               "bestBid", "bestAsk", "state")):
                def top(v):
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        return {k: v[0].get(k) for k in ("px", "price", "qty")}
                    return v
                out.append({"slug": str(slug), "keys": sorted(msg)[:14],
                            "n_bids": (len(msg["bids"]) if isinstance(
                                msg.get("bids"), list) else None),
                            "n_offers": (len(msg.get("offers") or
                                             msg.get("asks") or [])
                                         if isinstance(msg.get("offers",
                                                       msg.get("asks")), list)
                                         else None),
                            "bid0": top(msg.get("bids")),
                            "offer0": top(msg.get("offers", msg.get("asks"))),
                            "bestBid": msg.get("bestBid"),
                            "bestAsk": msg.get("bestAsk"),
                            "state": msg.get("state")})
            for v in msg.values():
                if isinstance(v, (dict, list)):
                    AuthBook.frame_shapes(v, out)
        return out

    def ingest(self, msg: Any, now: float) -> None:
        """Fold one frame. Pure bookkeeping, separated for tests."""
        with self.lock:
            self.last_frame_t = now
            R.apply_events(self.state, msg, now)
            if (os.environ.get("L5_BTC5M_TAKER_OPEN") or "") == "YES":
                #: TAKER OPENING (default OFF): keep the first rungs of each
                #: served side, so the opening's depth walk can price beyond
                #: the touch. Every MARKET_DATA frame is a full book; a side
                #: served as a list replaces that side. Off: nothing kept.
                self._keep_ladder(msg)
            # FULL-LADDER OBSERVER, optional and additive. apply_events keeps
            # only top of book, so the 35-40 rungs the venue sends are
            # discarded here -- which is why a maker quote resting behind the
            # touch could never be given a queue position. An observer, when
            # one is attached, gets the raw frame before it is dropped. It
            # must never raise into the feed: a modelling error cannot be
            # allowed to take down the book that reconciliation depends on.
            obs = self.frame_observer
            if obs is not None:
                try:
                    obs(msg, now)
                except Exception:                              # noqa: BLE001
                    self.observer_errors += 1
            for sh in self.frame_shapes(msg):
                slug = sh.pop("slug")
                self.slug_frame_t[slug] = now
                if sh.get("state"):
                    self.first_state.setdefault(slug, {}).setdefault(
                        sh["state"], now)
                if slug in self.first_book:
                    continue
                n = self.pre_book_n.get(slug, 0) + 1
                self.pre_book_n[slug] = n
                if n <= 6 or (n % 25 == 0 and n <= 300):
                    sh["n"] = n
                    sh["t"] = round(now, 3)
                    self.pre_book.setdefault(slug, []).append(sh)
            if not self.frame_shapes(msg):
                self.note_control_frame(msg, now)
            for slug, st in self.market_states(msg).items():
                self.state.setdefault(slug, {"bid": None, "bid_qty": None,
                                             "ask": None, "ask_qty": None,
                                             "both_sides_served": False,
                                             "trades": [], "book_updates": 0})
                self.state[slug]["market_state"] = st
                self.slug_frame_t[slug] = now
            for slug, s in self.state.items():
                if (slug not in self.first_book and s.get("bid") is not None
                        and s.get("ask") is not None):
                    self.first_book[slug] = now
                if slug not in self.first_trade and s.get("trades"):
                    self.first_trade[slug] = s["trades"][0]["t"]
                if (not self.conn_open_book and s.get("bid") is not None
                        and s.get("ask") is not None
                        and str(s.get("market_state") or "MARKET_STATE_OPEN"
                                ).upper() == "MARKET_STATE_OPEN"):
                    self.conn_open_book = True

    #: rungs kept per side for the taker opening's depth walk
    LADDER_RUNGS = 10

    def _keep_ladder(self, msg: Any) -> None:
        evs: list = []
        try:
            R._walk_market_events(msg, evs)
        except Exception:                                      # noqa: BLE001
            return
        for ev in evs:
            if ev.get("kind") != "book":
                continue
            st = self.state.get(ev["slug"])
            if st is None:
                continue
            tt = ev.get("transact_time")
            if tt is not None and st.get("transact_time") is not None \
                    and str(tt) != st["transact_time"]:
                continue                       # an out-of-order frame
            for key, side in (("bid_levels", ev.get("bids")),
                              ("ask_levels", ev.get("asks"))):
                if not isinstance(side, list):
                    continue
                rows = []
                for lv in side:
                    if not isinstance(lv, dict):
                        continue
                    px, qty = R._px(lv.get("px") or lv.get("price")), lv.get("qty")
                    try:
                        if px is None or qty is None or float(qty) <= 0:
                            continue
                    except (TypeError, ValueError):
                        continue
                    rows.append([str(px), str(qty)])
                    if len(rows) >= self.LADDER_RUNGS:
                        break
                st[key] = rows

    def drop_books(self) -> None:
        """A new connection starts from the venue's fresh full snapshot:
        a top of book from the previous socket is never served across a
        reconnect. Trades, counters and first-seen marks are kept."""
        with self.lock:
            for st in self.state.values():
                for k in ("bid", "bid_qty", "ask", "ask_qty", "transact_time"):
                    st[k] = None
                st.pop("btc5m_frame_time", None)
                st.pop("btc5m_full_t", None)
                st.pop("bid_levels", None)
                st.pop("ask_levels", None)
            # liveness marks are per connection, like the books
            self.slug_frame_t.clear()
            self.conn_open_book = False

    # ------------------------------------------------------------ reads
    def snapshot(self, slug: str) -> Optional[Dict[str, Any]]:
        """The authenticated top of book NOW, in the frozen rule's shape.

        `stream_age_s` is the time since the socket last delivered ANY frame.
        A push stream sends nothing when nothing changes, so the age of the
        last CHANGE says nothing about freshness; the age of the last frame on
        a connected socket does. None unless connected and two-sided.
        """
        now = self.clock()
        with self.lock:
            s = self.state.get(slug)
            if not self.connected or not s:
                return None
            if book_invalid(s) is not None:
                return None
            hist = s.get("bbo_history") or []
            return {"bid": s["bid"], "ask": s["ask"],
                    "bid_shares": s.get("bid_qty"),
                    "ask_shares": s.get("ask_qty"),
                    "last_update_t": hist[-1]["t"] if hist else None,
                    **({"btc5m_frame_time": s["btc5m_frame_time"]}
                       if "btc5m_frame_time" in s else {}),
                    #: BTC5m position cycle only (key absent otherwise): age
                    #: of the last frame that served BOTH sides of THIS
                    #: market's book. None until one arrived on this
                    #: connection. Unlike stream_age_s it is not refreshed
                    #: by heartbeats, other markets, prints or a frame that
                    #: served one side only.
                    **({"btc5m_full_age_s": (
                        round(now - s["btc5m_full_t"], 3)
                        if s.get("btc5m_full_t") is not None else None)}
                       if "btc5m_frame_time" in s else {}),
                    "stream_age_s": (round(now - self.last_frame_t, 3)
                                     if self.last_frame_t else None),
                    "book_updates": s.get("book_updates"),
                    "market_state": s.get("market_state"),
                    "source": "authenticated_ws",
                    #: LIVENESS EVIDENCE (additive, read-only; nothing
                    #: above changed). See `liveness`.
                    **self._liveness(slug, s, hist, now),
                    #: present only while L5_BTC5M_TAKER_OPEN keeps them
                    **({"bid_levels": [list(r) for r in s["bid_levels"]],
                        "ask_levels": [list(r) for r in s["ask_levels"]]}
                       if s.get("bid_levels") and s.get("ask_levels")
                       else {})}

    def _liveness(self, slug: str, s: Dict[str, Any], hist: List[dict],
                  now: float) -> Dict[str, Any]:
        """What this socket itself knows about whether `slug`'s book is
        LIVE, apart from whether it changed. Caller holds the lock.

          connected            the receive loop is on an open socket
          conn_age_s           age of this connection (a new one starts
                               from the venue's full snapshot)
          stream_age_s         (existing key) age of the last frame of ANY
                               kind on the socket: this market's book or
                               state, another subscribed market's, a trade
                               print, a venue heartbeat or control frame
          slug_frame_age_s     age of the last market frame for THIS slug
                               on this connection
          book_change_age_s    age of the last top-of-book CHANGE
          gap_suspected        a print received in the last
                               GAP_RECENT_S arrived more than GAP_LAG_S
                               after the venue's own timestamp on it: a
                               reconnect backlog is draining, so the book
                               may be behind although frames are arriving
        The venue's frames carry no sequence number this client reads, and
        the socket is silent when nothing changes anywhere: there is NO
        signal here that separates "quiet and healthy" from "silently
        stalled" faster than the next frame (the library's protocol ping
        runs every ~20 s, an application heartbeat only after 20 s idle,
        STALL_S replaces a silent socket after 10 s)."""
        gap = False
        for r in reversed(s.get("trades") or ()):
            t = r.get("t")
            if t is None or now - float(t) > GAP_RECENT_S:
                break
            src = parse_venue_time(r.get("trade_time"))
            if src is not None and float(t) - src > GAP_LAG_S:
                gap = True
                break
        sf = self.slug_frame_t.get(slug)
        ct = hist[-1].get("t") if hist else None
        return {"connected": bool(self.connected),
                "conn_age_s": (round(now - self.conn_t, 3)
                               if self.conn_t is not None else None),
                "slug_frame_age_s": (round(now - sf, 3)
                                     if sf is not None else None),
                "book_change_age_s": (round(now - float(ct), 3)
                                      if ct is not None else None),
                "gap_suspected": gap}

    def trades(self, slug: str) -> List[dict]:
        """A copy of the rolling trade prints for one slug.

        A COPY, under the lock: the feed thread appends to this list and
        trims it to the last 500, so handing out the live list would let a
        reader iterate it while it is mutated.
        """
        with self.lock:
            s = self.state.get(slug) or {}
            return list(s.get("trades") or ())

    def window_report(self, slug: str) -> Dict[str, Any]:
        ws = slug_start(slug)
        with self.lock:
            s = self.state.get(slug) or {}
            fb, ft = self.first_book.get(slug), self.first_trade.get(slug)
            return {
                "slug": slug,
                "first_book_offset_s": (round(fb - ws, 1)
                                        if fb is not None and ws else None),
                "first_trade_offset_s": (round(ft - ws, 1)
                                         if ft is not None and ws else None),
                "book_before_first_trade": (fb is not None and
                                            (ft is None or fb <= ft)),
                "book_updates": s.get("book_updates", 0),
                "trades_seen": len(s.get("trades") or []),
                "subscribed_before_open": slug in self.subscribed_at_open,
                "pre_book_frames": self.pre_book_n.get(slug, 0),
                "book_resubscribes": (
                    {"first_offset_s": round(self.resub[slug][0] - ws, 1),
                     "count": self.resub[slug][2]}
                    if slug in self.resub and ws else None),
                "pre_book_sample": [
                    dict(f, t_offset_s=round(f["t"] - ws, 1) if ws else None)
                    for f in self.pre_book.get(slug, [])],
                "state_first_seen_offset_s": {
                    k: round(v - ws, 1) if ws else None
                    for k, v in self.first_state.get(slug, {}).items()},
            }

    def resub_due(self, now: float) -> List[str]:
        """Open windows we subscribed to that still have no book."""
        out = []
        for slug in self.subscribed:
            st = slug_start(slug)
            if st is None or now < st or now >= st + self.window_s:
                continue
            if slug in self.first_book:
                continue
            # SUBSCRIBED AND RECEIVING (even HALTED / empty-book frames):
            # a fresh connection would get the same thing. Re-subscribing
            # here only churned the socket ~1 per 25 s per slug.
            ft = self.slug_frame_t.get(slug)
            if ft is not None and now - ft < SLUG_LIVE_S:
                continue
            r = self.resub.get(slug)
            every = RESUB_EVERY_S if (r is None or r[2] < RESUB_FAST_MAX) \
                else RESUB_SLOW_S
            if r is None or now - r[1] >= every:
                out.append(slug)
        return out

    def stall_due(self, now: float) -> bool:
        """The open window has a book, yet the socket has gone silent."""
        if not self.connected or self.last_frame_t is None:
            return False
        if now - self.last_frame_t < STALL_S:
            return False
        if now - self.last_stall_t < (STALL_S if self.stall_reconnects < RESUB_FAST_MAX
                                      else RESUB_SLOW_S):
            return False
        # the series' OWN current window, from the injected selector: with
        # no lead it returns exactly the window trading now. The old
        # `slug_for(window_start(now))` always named a 15-minute slug.
        try:
            cur = (self.slugs_fn(now, 0.0) or [None])[0]
        except Exception:                                      # noqa: BLE001
            return False
        return cur in self.first_book

    def note_resub(self, slug: str, now: float) -> None:
        r = self.resub.get(slug)
        self.resub[slug] = [now, now, 1] if r is None else [r[0], now, r[2] + 1]

    @staticmethod
    def market_data_frame(slug: str) -> dict:
        """A MARKET-DATA-only subscribe: the trade subscription already
        works from the first second and is not duplicated."""
        import uuid
        return {"subscribe": {"request_id": "mkre-%s" % uuid.uuid4().hex[:10],
                              "subscription_type": R.SUB_MARKET_DATA,
                              "market_slugs": [slug]}}

    def event_timing(self, slug: Optional[str] = None,
                     n: int = 200) -> Dict[str, Any]:
        """SOURCE-TO-RECEIPT lag, which is what event timing actually means.

        WHY `stream_age_s` IS NOT THAT, and why reading it as staleness was
        wrong. It is the age of the last frame of ANY kind on a connected
        socket. A push stream sends nothing when nothing changes, so on a
        quiet book it grows without anything being late; a reader who treats
        it as event lag concludes the feed is 25 seconds behind when the
        prints are arriving within a tenth of a second.

        The honest measure was already on every row and simply never
        summarised: the recorder stamps both `trade_time` (the VENUE's own
        timestamp) and `t` (our receipt). Their difference is the lag, needs
        no new feed, and is the only number that says whether a print can be
        ordered against a placement of ours.

        `gap_suspected` marks the ONE pattern that does invalidate timing: a
        reconnect drains a backlog, so prints arrive with lag rising
        monotonically through the burst. Measured over 29,327 recorded prints
        in 8 windows, every lag above 1s belonged to one of two such bursts
        and 6 of the 8 windows contained none. Queue measurement must EXCLUDE
        a suspected gap rather than average through it.
        """
        now = self.clock()
        with self.lock:
            slugs = [slug] if slug else list(self.state)
            rows: List[dict] = []
            for sl in slugs:
                rows.extend((self.state.get(sl) or {}).get("trades") or ())
        rows = sorted((r for r in rows if r.get("t") is not None),
                      key=lambda r: r["t"])[-max(1, int(n)):]
        lags = []
        for r in rows:
            src = parse_venue_time(r.get("trade_time"))
            if src is not None:
                lags.append(round(float(r["t"]) - src, 3))
        last_event_t = rows[-1]["t"] if rows else None
        ordered = sorted(lags)
        def q(f):
            return ordered[min(len(ordered) - 1, int(f * len(ordered)))] \
                if ordered else None
        return {
            "prints_measured": len(ordered),
            "unstamped_rows": len(rows) - len(ordered),
            "last_event_age_s": (round(now - last_event_t, 3)
                                 if last_event_t else None),
            "source_to_receipt_lag_s": {
                "median": q(0.5), "p90": q(0.9),
                "max": (ordered[-1] if ordered else None)},
            "gap_suspected": bool(ordered and ordered[-1] > GAP_LAG_S),
            "labels": ("lag is the VENUE timestamp subtracted from our "
                       "receipt, over the most recent prints. last_event_age_s "
                       "is the age of the last EVENT, not of the last frame: a "
                       "quiet book is not a late one. gap_suspected means a "
                       "reconnect backlog is draining and timing in this "
                       "window must not be used for queue measurement."),
        }

    #: keys a venue control frame may carry that are safe and useful to keep
    CONTROL_KEYS = ("type", "error", "code", "message", "msg", "reason",
                    "status", "request_id", "requestId", "subscription_type")

    def note_control_frame(self, msg: Any, now: float) -> None:
        """Record a frame that carried no market data: a subscription ack,
        an error, anything the venue says about our session. SANITIZED: only
        named keys, values truncated, and our outbound frames never pass
        here. Heartbeats are counted, not stored. Caller holds the lock."""
        if isinstance(msg, dict) and set(msg) <= {"heartbeat"}:
            return
        self.control_frames_n += 1
        if "invalid_message" in json.dumps(msg, default=str)[:2000]:
            self.invalid_messages += 1
            if (self.last_hb_sent_t is not None
                    and 0.0 <= now - self.last_hb_sent_t <= INVALID_ATTRIB_S):
                # the venue rejects our heartbeat frame: stop sending it.
                # Liveness is unaffected -- the websockets library keeps
                # its own protocol-level ping, and STALL_S still replaces
                # a silent socket.
                self.invalid_after_heartbeat += 1
                self.heartbeats_enabled = False

        def pick(d: Any) -> Dict[str, Any]:
            out: Dict[str, Any] = {}
            if isinstance(d, dict):
                out["keys"] = sorted(str(k) for k in d)[:10]
                for k in self.CONTROL_KEYS:
                    if k in d and not isinstance(d[k], (dict, list)):
                        out[k] = str(d[k])[:160]
                for k, v in d.items():
                    if isinstance(v, dict) and len(out) < 14:
                        sub = {kk: str(vv)[:160] for kk, vv in v.items()
                               if kk in self.CONTROL_KEYS
                               and not isinstance(vv, (dict, list))}
                        if sub:
                            out[str(k)[:24]] = sub
            else:
                out["type"] = type(d).__name__
            return out

        rec = pick(msg)
        rec["t"] = round(now, 3)
        self.control_frames.append(rec)
        del self.control_frames[:-10]

    def readiness(self, slug: str, max_age_s: float,
                  now: Optional[float] = None) -> Dict[str, Any]:
        """Is THIS market's authenticated book usable right now? READ-ONLY.

        Fails closed and names the first unmet condition, in order:
        socket connected, market subscribed, subscribed before it opened,
        a two-sided book received, the last frame fresh, the venue state
        (when reported) OPEN. Nothing here substitutes stale or foreign
        data: it only reports what this socket itself holds for `slug`."""
        now = self.clock() if now is None else now
        with self.lock:
            s = self.state.get(slug) or {}
            out: Dict[str, Any] = {
                "slug": slug, "connected": self.connected,
                "subscribed": slug in self.subscribed,
                "subscribed_before_open": slug in self.subscribed_at_open,
                "first_book": slug in self.first_book,
                "bid": s.get("bid"), "ask": s.get("ask"),
                "book_updates": s.get("book_updates", 0),
                "pre_book_frames": self.pre_book_n.get(slug, 0),
                "market_state": s.get("market_state"),
                "frame_age_s": (round(now - self.last_frame_t, 3)
                                if self.last_frame_t else None)}
        def no(why: str) -> Dict[str, Any]:
            #: `ok` is TRADING ELIGIBILITY and is what execution gates on.
            #: `integrity_ok` is separate: a correctly reconstructed book
            #: that is merely one-sided (e.g. near settlement) or not open
            #: is sound market data that must not be traded, while stale,
            #: locked, crossed or unparseable books are integrity failures.
            return dict(out, ok=False, reason=why,
                        integrity_ok=why in INTEGRITY_OK_REASONS)
        if not out["connected"]:
            return no("NOT_CONNECTED")
        if not out["subscribed"]:
            return no("NOT_SUBSCRIBED")
        if not out["subscribed_before_open"]:
            return no("NOT_SUBSCRIBED_BEFORE_OPEN")
        if out["bid"] is None and out["ask"] is None:
            return no("NO_BOOK_FRAMES" if not out["pre_book_frames"]
                      else "NO_BOOK_YET")
        bad = book_invalid(out)
        if bad is not None:
            return no(bad)
        if out["frame_age_s"] is None or out["frame_age_s"] > max_age_s:
            return no("STALE")
        st = out["market_state"]
        if st is not None and str(st).upper() != "MARKET_STATE_OPEN":
            return no("MARKET_NOT_OPEN")
        return dict(out, ok=True, reason=None, integrity_ok=True)

    def health(self, slug: str, max_age_s: float) -> Dict[str, Any]:
        """Sanitized socket health for one market: status, the last venue
        control frames, and readiness. No credentials, no raw frames."""
        st = self.status()
        st.pop("event_timing", None)
        with self.lock:
            st["control_frames_n"] = self.control_frames_n
            st["control_frames"] = list(self.control_frames[-3:])
            st["resubscribes"] = {k: int(v[2]) for k, v in self.resub.items()
                                  if k == slug}
            #: compact SHAPES (keys, level counts, top level) of the frames
            #: this market received before any two-sided book -- already
            #: sanitized by frame_shapes; no raw frames
            st["pre_book_sample"] = [
                {k: (str(v)[:120] if not isinstance(v, (int, float, type(None)))
                     else v) for k, v in f.items()}
                for f in (self.pre_book.get(slug) or [])[-2:]]
        st["window_s"] = self.window_s
        st["readiness"] = self.readiness(slug, max_age_s)
        return st

    def status(self) -> Dict[str, Any]:
        now = self.clock()
        out = {"connected": self.connected, "connects": self.connects,
               "stall_reconnects": self.stall_reconnects,
               "quick_closes": self.quick_closes,
               "last_backoff_s": self.last_backoff_s,
               "heartbeats_enabled": self.heartbeats_enabled,
               "heartbeats_sent": self.heartbeats_sent,
               "invalid_messages": self.invalid_messages,
               "invalid_after_heartbeat": self.invalid_after_heartbeat,
               "subscribed": list(self.subscribed),
               # KEPT, and now explicitly named for what it measures. The old
               # key is retained so existing readers do not break, beside the
               # measure that answers the question they were asking.
               "stream_age_s": (round(now - self.last_frame_t, 1)
                                if self.last_frame_t else None),
               "last_frame_age_s": (round(now - self.last_frame_t, 1)
                                    if self.last_frame_t else None),
               "stream_age_means": ("time since the last frame of ANY kind on "
                                    "a connected socket. NOT event lag: a push "
                                    "stream sends nothing when nothing "
                                    "changes. See event_timing."),
               "errors": self.errors[-3:]}
        try:
            out["event_timing"] = self.event_timing()
        except Exception as exc:                               # noqa: BLE001
            # telemetry must never take down the status layer
            out["event_timing"] = {"error": "%s: %s" % (
                type(exc).__name__, str(exc)[:80])}
        return out

    # ------------------------------------------------------------ socket
    def start(self) -> "AuthBook":
        self._thread = threading.Thread(target=self._run_thread,
                                        name="auth-book", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop = True

    def _run_thread(self) -> None:
        asyncio.run(self._run())

    # ------------------------------------------------------------ backoff
    def note_connected(self, now: float) -> None:
        self.conn_t = now
        self.conn_open_book = False

    def next_backoff(self, now: float,
                     rand: Callable[[], float] = random.random) -> float:
        """Delay before the next connect after a close at `now`. A
        connection that survived BACKOFF_RESET_S or delivered an OPEN
        two-sided book resets the ladder; a quick close climbs it."""
        healthy = self.conn_open_book or (
            self.conn_t is not None and now - self.conn_t >= BACKOFF_RESET_S)
        if healthy:
            self.backoff_i = 0
        else:
            self.quick_closes += 1
        base = BACKOFF_STEPS_S[min(self.backoff_i, len(BACKOFF_STEPS_S) - 1)]
        self.backoff_i = min(self.backoff_i + 1, len(BACKOFF_STEPS_S) - 1)
        j = 1.0 + BACKOFF_JITTER * (2.0 * rand() - 1.0)
        self.last_backoff_s = round(min(base * j, BACKOFF_STEPS_S[-1]), 3)
        self.conn_t = None
        return self.last_backoff_s

    async def _send_heartbeat(self, ws) -> bool:
        if not self.heartbeats_enabled:
            return False
        await ws.send(json.dumps(R.guard_outbound({"heartbeat": {}})))
        with self.lock:
            self.heartbeats_sent += 1
            self.last_hb_sent_t = self.clock()
        return True

    async def _subscribe(self, ws, slugs: List[str]) -> None:
        if not slugs:
            # an empty market_slugs subscribe is not a valid request
            self.empty_subscribes_skipped += 1
            return
        for frame in R.subscribe_frames(slugs):
            await ws.send(json.dumps(R.guard_outbound(frame)))
        now = self.clock()
        for s in slugs:
            self.subscribed.append(s)
            st = slug_start(s)
            if st is not None and now < st:
                self.subscribed_at_open.add(s)

    async def _run(self) -> None:
        import websockets
        while not self._stop:
            try:
                headers = R.auth_headers(os.environ[R.KEY_ENV].strip(),
                                         os.environ[R.SECRET_ENV].strip())
                async with websockets.connect(
                        R.WS_URL, additional_headers=headers,
                        max_size=8 * 1024 * 1024) as ws:
                    self.connected = True
                    self.connects += 1
                    self.subscribed = []
                    self.drop_books()
                    self.note_connected(self.clock())
                    await self._subscribe(ws, self.slugs_fn(self.clock(),
                                                            self.lead_s))
                    last_hb = time.monotonic()
                    while not self._stop:
                        want = [s for s in self.slugs_fn(self.clock(),
                                                         self.lead_s)
                                if s not in self.subscribed]
                        if want:
                            if len(self.subscribed) + len(want) > MAX_SUBSCRIBED:
                                break                  # fresh, small set
                            await self._subscribe(ws, want)
                        now = self.clock()
                        if self.stall_due(now):
                            self.stall_reconnects += 1
                            self.last_stall_t = now
                            self.forced_reconnect = True
                            break                  # dead socket: replace it
                        due = self.resub_due(now)
                        if due:
                            for slug in due:
                                self.note_resub(slug, now)
                            self.forced_reconnect = True
                            break                  # fresh connection, below
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5)
                        except asyncio.TimeoutError:
                            if time.monotonic() - last_hb >= R.IDLE_HEARTBEAT_S:
                                await self._send_heartbeat(ws)
                                last_hb = time.monotonic()
                            continue
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(msg, dict) and "heartbeat" in msg:
                            await self._send_heartbeat(ws)
                            last_hb = time.monotonic()
                        self.ingest(msg, self.clock())
            except Exception as exc:                           # noqa: BLE001
                self.errors.append("%s: %s" % (type(exc).__name__,
                                               str(exc)[:160]))
                del self.errors[:-20]
            self.connected = False
            if self._stop:
                break
            if self.forced_reconnect:
                self.forced_reconnect = False
                self.conn_t = None
                continue                           # no backoff: planned
            await asyncio.sleep(self.next_backoff(self.clock()))
