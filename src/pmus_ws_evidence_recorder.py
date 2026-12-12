"""Authenticated READ-ONLY Polymarket US market-data WS recorder.

Issue #167 comment 5515986195. Subscribes to the authenticated markets
stream (`wss://api.polymarket.us/v1/ws/markets`) — full order book,
market stats, and the real-time TRADE tape that the public gateway
structurally withholds — and appends every received message verbatim to
daily JSONL under a persistent root. This closes the PMUS evidence-gate
blocker (true two-sided book + trade tape).

STRUCTURALLY READ-ONLY: the only frames this process ever sends are
subscribe, unsubscribe, and heartbeat echoes (see OUTBOUND_FRAME_KEYS —
enforced at send time AND by structural tests). No order endpoint of any
kind, no HTTP mutation, and no private-stream subscription exists in
this worker. Credentials grant read access to market data only as used
here.

Environment (names only; never commit values):
  PMUS_API_KEY_ID       API key identifier from polymarket.us/developer
                        (opaque string, e.g. UUID-like) — sent as
                        X-PM-Access-Key
  PMUS_API_SECRET_KEY   the portal's Secret Key, base64; decoded and its
                        first 32 bytes used as the Ed25519 seed (exactly
                        the scheme in the official auth docs)
  PMUS_WS_ROOT          state root (default /state/pmus-ws)
  PMUS_WS_MARKETS       optional comma list of market slugs; when empty,
                        targets are discovered from the public gateway
                        (live league markets + active-incentive markets,
                        same rules as the keyless collector)
  PMUS_WS_LEAGUES       discovery leagues (default "mlb"; "all" = every
                        league the venue lists)
  PMUS_WS_PREFIXES      optional slug-prefix filter; default EMPTY = every
                        market on live events, props included
  PMUS_WS_MAX_MARKETS   venue subscription cap (default 24). Above the
                        cap a core of the most active observed markets is
                        pinned and the remainder rotates every discovery
                        cycle — nothing is silently excluded
  PMUS_WS_DISCOVERY_SECONDS  rediscovery interval (default 300)
  PMUS_WS_ADDON_LEAGUES optional event-slug heads (e.g. "atp,wta,itfme,
                        itfwo,utr,setkameua,setkamemd"). Unset = OFF and
                        discovery is unchanged. Set: the live events of these
                        leagues are recorded NEXT TO PMUS_WS_SERIES, and
                        REPLACE the full-slate league discovery otherwise
  PMUS_WS_ADDON_REWARD_ONLY  "1" (default) keeps only markets with an active
                        liquidity programme (/v1/incentives?symbols=)
  PMUS_WS_ADDON_MAX     add-on market cap (default 48), moneylines first
  PMUS_WS_ADDON_REFRESH_S  add-on gateway refresh (default 300; reads are
                        paced <= 2 GET/s and cached between refreshes)
  PMUS_WS_HYDRATE_MAX_BYTES  restart hydration read bound over the tape
                        parts of today + yesterday (default 64MiB total,
                        newest first; 0 = unbounded)
  PMUS_WS_RAW_MAX_BYTES  RAW TAPE BUDGET on the volume (default 12GiB).
                        The tape is written in HOURLY parts; the oldest
                        parts are deleted at boot and every discovery
                        cycle until the raw directory fits the budget.
                        LIVE 2026-09-08 00:40Z: the unbounded daily tape
                        filled the 50GB volume (ENOSPC) and the recorder
                        crash-looped, taking the probe's evidence with it.
  PMUS_WS_RAW_SWEEP_TO_PCT  low watermark, percent of the budget the
                        sweep deletes DOWN TO once the budget is exceeded
                        (default 100 = stop at the budget, as before).
  PMUS_WS_RAW_MIN_FREE_BYTES  volume free-space floor (default 0 = off):
                        below it the oldest parts are deleted even when
                        the tape is inside its budget.
  PMUS_WS_RAW_GZIP      exactly "1": closed hourly parts older than
                        PMUS_WS_RAW_GZIP_AFTER_HOURS (default 3) are
                        gzipped in the background (verified byte-for-byte
                        before the source is unlinked). Lossless; the
                        budget then holds several times more hours.
  PMUS_WS_PERSISTENT_SUBS  exactly "1" keeps ONE socket open across
                        rediscovery: discovery runs while connected, only
                        added markets are subscribed on the live socket,
                        every real disconnect (and boot) writes an explicit
                        `gap` tape row. Unset/anything else = unchanged
                        reconnect-per-cycle behaviour. See PERSIST_ENV.
  PMUS_WS_PERSIST_MAX_SUBS  subscriptions (subscribe frames) the venue
                        accepts per connection (default 10, measured live
                        2026-12-07). Persistent mode never sends more: it
                        refreshes instead, and a refused subscribe
                        triggers an immediate refresh (PMUS_WS_VENUE_ERROR).
  PMUS_WS_PERSIST_UNSUB  exactly "1": release dead subscribe frames and
                        fold live ones on the open socket so no refresh is
                        needed. UNVERIFIED on the venue: the first venue
                        error attributable to it disables it for the life
                        of the process (PMUS_WS_ALARM unsubscribe_disabled).
  PMUS_WS_PERSIST_CLOSE_TIMEOUT_S  close-handshake bound in persistent
                        mode (default 2 s; the library default is 10 s).

Fails closed with NO_CREDENTIALS (exit 2) when the two key envs are
absent. Reconnects with exponential backoff (1..30s).

    python3 -m src.pmus_ws_evidence_recorder            # runs forever
    python3 -m src.pmus_ws_evidence_recorder --minutes 30
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

WS_URL = "wss://api.polymarket.us/v1/ws/markets"
WS_PATH = "/v1/ws/markets"

KEY_ENV = "PMUS_API_KEY_ID"
SECRET_ENV = "PMUS_API_SECRET_KEY"
ROOT_ENV = "PMUS_WS_ROOT"
DEFAULT_ROOT = "/state/pmus-ws"
MARKETS_ENV = "PMUS_WS_MARKETS"
SERIES_ENV = "PMUS_WS_SERIES"        # recurring series, rolled per window
SERIES_LEAD_S = 60.0                 # admit the next window this early
LEAGUES_ENV = "PMUS_WS_LEAGUES"
MAX_MARKETS_ENV = "PMUS_WS_MAX_MARKETS"
DISCOVERY_ENV = "PMUS_WS_DISCOVERY_SECONDS"
PREFIXES_ENV = "PMUS_WS_PREFIXES"          # default "" = ALL markets (props too)
HYDRATE_BYTES_ENV = "PMUS_WS_HYDRATE_MAX_BYTES"
DEFAULT_HYDRATE_BYTES = 64 * 1024 * 1024   # total over the newest parts; 0 = unbounded
RAW_MAX_BYTES_ENV = "PMUS_WS_RAW_MAX_BYTES"
RAW_SWEEP_TO_PCT_ENV = "PMUS_WS_RAW_SWEEP_TO_PCT"    # low watermark, % of budget
RAW_MIN_FREE_ENV = "PMUS_WS_RAW_MIN_FREE_BYTES"      # volume free-space floor
DEFAULT_RAW_MAX_BYTES = 12 * 1024 ** 3      # raw tape budget on the volume
TAPE_WRITE_ERRORS = {"n": 0, "last_alarm": 0.0}
EXPAND_PAGES_ENV = "PMUS_WS_EXPAND_PAGES"  # 0 disables global enumeration
# Slugs that must never lose a seat, comma-separated. The markets the executor
# holds risk in: the settlement auditor and residual accounting both read those
# streams, so eviction there is the one that can actually hurt.
#
# HONEST LIMIT: this is OPERATOR-SET, not derived. The recorder does not read
# portfolio positions and deliberately does not start doing so here -- adding an
# authenticated call to this service's hot path while doubling its subscription
# load would be the wrong thing to change in the same step. `plan(protected=...)`
# is implemented and tested; automatic wiring from live positions is NOT done.
PROTECTED_ENV = "PMUS_WS_PROTECTED_SLUGS"

#: Resubscribe the instant a fixed-period window rolls over, instead of
#: waiting out the rediscovery timer.
#:
#: WHY. The websocket session runs for PMUS_WS_DISCOVERY_SECONDS (default
#: 300) before reconnecting with fresh targets, so a BTC15m window that opens
#: at :45:00 can wait up to five minutes to be subscribed at all. Measured on
#: the raw tape: the authenticated two-sided book first appeared 429.4s and
#: 513.5s into two consecutive 900s windows, while the venue traded 73 times
#: in one of them. That is not the venue being quiet and it is not the public
#: gateway -- it is us arriving late to a market we are entitled to watch
#: from its first second.
#:
#: Set to the window period in seconds (900 for BTC15m). 0 or unset is off,
#: and the recorder behaves exactly as before.
ROLLOVER_ENV = "PMUS_WS_ROLLOVER_SECONDS"

#: the series whose live window must always keep its subscription seat
ROLLOVER_SLUG_ENV = "PMUS_WS_ROLLOVER_SLUG_PREFIX"


def rollover_period_s() -> float:
    try:
        v = float(str(os.getenv(ROLLOVER_ENV, "")).strip() or "0")
    except ValueError:
        return 0.0
    return v if v > 0 else 0.0


#: ADDITIONAL fixed-period series forced the same way, OFF BY DEFAULT.
#: "prefix:period[,prefix:period...]", e.g. "cpc-btc-updown-5m-:300". Each
#: entry adds its live window plus the next one(s) to the forced/protected
#: slugs and resubscribes at its own boundaries. Unset, empty or malformed
#: entries add nothing, so the recorder behaves exactly as before. Bounded to
#: ROLLOVER_EXTRA_MAX entries so a bad value cannot claim many seats.
ROLLOVER_EXTRA_ENV = "PMUS_WS_ROLLOVER_EXTRA"
ROLLOVER_EXTRA_MAX = 4
_EXTRA_PREFIX_RE = re.compile(r"^[a-z0-9][a-z0-9-]*-$")


def rollover_extra() -> list:
    """[(prefix, period_s)] from PMUS_WS_ROLLOVER_EXTRA; [] when unset/bad."""
    out = []
    raw = str(os.getenv(ROLLOVER_EXTRA_ENV, "") or "")
    for item in raw.split(","):
        item = item.strip()
        if not item or ":" not in item:
            continue
        prefix, _, per = item.rpartition(":")
        prefix = prefix.strip()
        try:
            period = float(per.strip())
        except ValueError:
            continue
        # whole-minute periods between 1 min and 1 day only
        if not _EXTRA_PREFIX_RE.match(prefix) or not (60 <= period <= 86400) \
                or period % 60:
            continue
        if (prefix, period) not in out:
            out.append((prefix, period))
        if len(out) >= ROLLOVER_EXTRA_MAX:
            break
    return out


def next_window_boundary(now: Optional[float] = None,
                         period_s: Optional[float] = None) -> Optional[float]:
    """The next wall-clock instant a window opens, or None when off.

    With period_s None, the earliest boundary of the main rollover series and
    any PMUS_WS_ROLLOVER_EXTRA series."""
    period = rollover_period_s() if period_s is None else period_s
    periods = [period] if period else []
    if period_s is None:
        periods += [p for _, p in rollover_extra()]
    if not periods:
        return None
    now = time.time() if now is None else now
    return min((int(now // p) + 1) * p for p in periods)


def _window_slugs(prefix: str, period: float, now: float, ahead: int) -> list:
    start = int(now // period) * period
    out = []
    for i in range(0, max(1, ahead + 1)):
        t = datetime.fromtimestamp(start + i * period, timezone.utc)
        out.append("%s%s-%02d%02dz" % (prefix, t.strftime("%Y-%m-%d"),
                                       t.hour, t.minute))
    return out


def rolling_window_slugs(now: Optional[float] = None,
                         period_s: Optional[float] = None,
                         ahead: int = 1) -> list:
    """The window trading NOW plus the next `ahead`, as market slugs.

    A static PMUS_WS_PROTECTED_SLUGS cannot express "the window trading now"
    for a product that rotates every fifteen minutes, so the live window is
    computed from the clock and protected alongside the static list.
    """
    prefix = str(os.getenv(ROLLOVER_SLUG_ENV, "") or "").strip()
    period = rollover_period_s() if period_s is None else period_s
    now = time.time() if now is None else now
    out = _window_slugs(prefix, period, now, ahead) if prefix and period else []
    if period_s is None:
        # PMUS_WS_ROLLOVER_EXTRA series (off unless configured)
        for xprefix, xperiod in rollover_extra():
            for slug in _window_slugs(xprefix, xperiod, now, ahead):
                if slug not in out:
                    out.append(slug)
    return out
PLANNER_ENV = "PMUS_WS_PLANNER"            # "priority" (default) | "rotation"

# last discovery diagnostics (issue #167 comment 5520693117): merged into
# the status line so an incomplete embedded page can never hide again
DISCOVERY_DIAG: dict = {}

SUB_MARKET_DATA = 1
SUB_TRADE = 3
# LIVE 2026-09-07 ~09:35Z: the authenticated stream went from ~1,000
# frames/min to ~1 frame per connection while the venue kept trading
# (keyless gateway BBO moved, our socket book froze). The stream is now
# accounted frame by frame and kept alive per the venue's own guidance
# (docs api-reference/websocket/overview: keep-alive, reconnect when
# heartbeats stop, limit subscriptions). Read-only; never evidence.
SUB_CHUNK_ENV = "PMUS_WS_SUB_CHUNK"            # slugs per subscribe frame
DEFAULT_SUB_CHUNK = 32
IDLE_HEARTBEAT_S = float(os.getenv("PMUS_WS_IDLE_HEARTBEAT_S", "20"))
STARVED_S = float(os.getenv("PMUS_WS_STARVED_S", "120"))
STARVED_RECONNECT_MAX = int(os.getenv("PMUS_WS_STARVED_RECONNECT_MAX", "5"))
STREAM_ALARM_S = float(os.getenv("PMUS_WS_STREAM_ALARM_S", "300"))
FRAME_LOG_FIRST = 3                            # frames echoed per connection
OUTBOUND_FRAME_KEYS = frozenset({"subscribe", "unsubscribe", "heartbeat"})
STATUS_EVERY_ENV = "PMUS_WS_STATUS_EVERY_SECONDS"
DEFAULT_STATUS_EVERY_S = 60.0


# ---------------- authenticated-stream state + status line ----------------

def _walk_market_events(msg: Any, out: list, slug_hint: str = "") -> None:
    """Tolerant extractor over the LIVE documented WS schema (camelCase
    like `marketData`/`marketSlug`/`lastTradePx`/`offers`, with snake_case
    equivalents accepted): collects book and trade events wherever they
    appear in the message tree."""
    if isinstance(msg, list):
        for item in msg:
            _walk_market_events(item, out, slug_hint)
        return
    if not isinstance(msg, Mapping):
        return
    slug = str(msg.get("marketSlug") or msg.get("market_slug")
               or msg.get("slug") or slug_hint or "")
    asks = msg.get("offers") if "offers" in msg else msg.get("asks")
    if slug and ("bids" in msg or "offers" in msg or "asks" in msg
                 or "bestBid" in msg or "best_bid" in msg
                 or "bestAsk" in msg or "best_ask" in msg):
        out.append({"kind": "book", "slug": slug,
                    "bids": msg.get("bids"), "asks": asks,
                    "best_bid": msg.get("bestBid") or msg.get("best_bid"),
                    "best_ask": msg.get("bestAsk") or msg.get("best_ask"),
                    "last_trade_px": msg.get("lastTradePx")
                    or msg.get("last_trade_px")})
    if slug and "price" in msg and ("qty" in msg or "quantity" in msg
                                    or "size" in msg):
        out.append({"kind": "trade", "slug": slug,
                    "price": _px(msg.get("price")),
                    "qty": _px(msg.get("qty") or msg.get("quantity")
                               or msg.get("size")),
                    "trade_time": msg.get("tradeTime")
                    or msg.get("trade_time"),
                    "maker": msg.get("maker"), "taker": msg.get("taker"),
                    "side": msg.get("side") or msg.get("takerSide")
                    or msg.get("taker_side")})
    for v in msg.values():
        _walk_market_events(v, out, slug)


def _trade_direction(ev: Mapping[str, Any],
                     market: Mapping[str, Any]) -> str:
    """Resolve taker direction: explicit side, then taker/maker side
    fields, then price vs current BBO, else unknown."""
    side = str(ev.get("side") or "").upper()
    if side in ("BUY", "SELL"):
        return side.lower()
    for part, flip in (("taker", False), ("maker", True)):
        p = ev.get(part)
        if isinstance(p, Mapping):
            ps = str(p.get("side") or "").upper()
            if ps in ("BUY", "SELL"):
                if flip:
                    return "sell" if ps == "BUY" else "buy"
                return ps.lower()
    try:
        from decimal import Decimal as D
        px = D(str(ev["price"]))
        bid = D(str(market.get("bid"))) if market.get("bid") else None
        ask = D(str(market.get("ask"))) if market.get("ask") else None
        if ask is not None and px >= ask:
            return "buy"
        if bid is not None and px <= bid:
            return "sell"
    except Exception:
        pass
    return "unknown"


def _px(value: Any) -> Optional[str]:
    if isinstance(value, Mapping):
        return value.get("value") or value.get("px")
    return None if value is None else str(value)


#: Which markets retain the FULL ladder, as a comma-separated list of exact
#: slugs. EMPTY BY DEFAULT, which keeps the memory profile byte-for-byte what
#: it is today. This is deliberately not a pattern and not "all": `prune_state`
#: exists because `mstate` reached 8.27 GB RSS holding top-of-book alone, and a
#: 16-rung two-sided ladder over 240 snapshots is ~300 KB per market -- fine for
#: the handful of markets we actually quote, 460 MB over a 1,500-market COLD
#: rotation. The bound lands before the cap, not after.
LADDER_MARKETS_ENV = "PMUS_WS_LADDER_MARKETS"
LADDER_RUNGS_ENV = "PMUS_WS_LADDER_RUNGS"
LADDER_HISTORY_ENV = "PMUS_WS_LADDER_HISTORY"
LADDER_RUNGS_DEFAULT = 16
LADDER_HISTORY_DEFAULT = 240      # ~one 15m window at a 4s cadence
LADDER_RUNGS_CAP = 64
LADDER_HISTORY_CAP = 1000


#: Follow the rotating window. A 15m product retires its slug every quarter
#: hour, so a STATIC exact list goes stale within one window and retains a
#: ladder for a market that no longer trades. This resolves the live slug from
#: the clock, which keeps the selection EXACT -- never a pattern -- while
#: still tracking the rotation. `ahead` of 1 covers the boundary, where the
#: next window opens before the current one settles.
LADDER_ROLLING_ENV = "PMUS_WS_LADDER_ROLLING"
LADDER_ROLLING_AHEAD_ENV = "PMUS_WS_LADDER_ROLLING_AHEAD"
LADDER_ROLLING_AHEAD_DEFAULT = 1
LADDER_ROLLING_AHEAD_CAP = 3


def ladder_rolling() -> bool:
    return str(os.getenv(LADDER_ROLLING_ENV) or "").strip().upper() == "YES"


#: SPORTS LADDERS, OFF BY DEFAULT. When exactly "YES", the ladder selection
#: also includes the current Sports cover set (`sports_cover_slugs()`): EXACT
#: slugs, at most PMUS_WS_SPORTS_MAX of them, read from the cache the
#: discovery thread fills -- never a pattern and never a network read here.
LADDER_SPORTS_ENV = "PMUS_WS_LADDER_SPORTS"


def ladder_sports() -> bool:
    return str(os.getenv(LADDER_SPORTS_ENV) or "").strip().upper() == "YES"


def ladder_markets(now: Optional[float] = None,
                   sports: bool = True) -> frozenset:
    """Exact slugs retaining a ladder. Unreadable or unset means NONE.

    Two sources, both exact: the static allowlist, and -- when
    PMUS_WS_LADDER_ROLLING is YES -- the slug of the window trading now plus
    the next one, computed from the clock by `rolling_window_slugs`. A pattern
    is never matched, so the number of markets holding rungs stays small and
    countable, which is what keeps the memory bound meaningful.
    """
    raw = os.getenv(LADDER_MARKETS_ENV) or ""
    out = set(p.strip() for p in raw.split(",") if p.strip())
    if ladder_rolling():
        ahead = _bounded_int(LADDER_ROLLING_AHEAD_ENV,
                             LADDER_ROLLING_AHEAD_DEFAULT,
                             LADDER_ROLLING_AHEAD_CAP)
        try:
            out.update(rolling_window_slugs(now, ahead=ahead) or ())
        except Exception:
            # a bad prefix or period must not take the recorder down, and
            # must not silently widen the selection either
            pass
    if sports and ladder_sports():
        try:
            out.update(sports_cover_slugs())
        except Exception:                                 # noqa: BLE001
            pass
    return frozenset(out)


#: SHADOW POLICY EVALUATION, OFF BY DEFAULT. Built lazily and only when
#: L5_SHADOW_POLICY_EVAL is YES, so an unset or unreadable variable leaves this
#: process byte-identical to what it is today. Read-only: it scores decisions
#: against evidence this process already holds, opens no socket, signs nothing
#: and has no path to an order.
_SHADOW_POLICY_LOG = None
_SHADOW_POLICY_BROKEN = False


def shadow_policy_log():
    """The per-process shadow log, or None when the feature is off.

    THE FLAG IS RE-READ EVERY CALL, not cached with the object. Caching the
    answer would mean unsetting L5_SHADOW_POLICY_EVAL did nothing until a
    restart, and the documented rollback for this feature is exactly that
    unset. A disable therefore takes effect on the next event.

    A construction that raises sets `_SHADOW_POLICY_BROKEN` and is never
    retried, so a broken evaluator costs one attempt rather than one per
    event, and can never take the recorder down.
    """
    global _SHADOW_POLICY_LOG
    global _SHADOW_POLICY_BROKEN
    if _SHADOW_POLICY_BROKEN:
        return None
    try:
        from . import l5_shadow_policy_eval as SPE
        if not SPE.enabled():
            return None
        if _SHADOW_POLICY_LOG is None:
            from decimal import Decimal
            _SHADOW_POLICY_LOG = SPE.ShadowPolicyLog(
                tick=Decimal("0.01"), min_qty=Decimal("0.01"),
                depth_ticks=1, cash_envelope=Decimal("2.00"),
                max_worst_case_loss=Decimal("2.00"))
    except Exception:
        _SHADOW_POLICY_BROKEN = True
        _SHADOW_POLICY_LOG = None
        return None
    return _SHADOW_POLICY_LOG


def drop_stale_ladders(state: dict, keep: frozenset) -> int:
    """Release rungs for markets no longer selected.

    WHY THIS AND NOT prune_state. prune_state evicts a whole market only
    after it has been idle for two hours, because admission reads trades_1h
    off it. A rotating 15m product leaves eight retired windows inside that
    grace period, each still holding a ladder -- so the ladders have to be
    released on their own schedule, by selection rather than by idleness.
    Only the ladder is dropped; every other piece of that market's evidence
    is left exactly where it is.
    """
    dropped = 0
    for slug, s in state.items():
        if slug in keep:
            continue
        if isinstance(s, dict) and s.pop("ladder_history", None) is not None:
            dropped += 1
    return dropped


def _bounded_int(env: str, default: int, cap: int) -> int:
    """A positive int at or under `cap`. Anything unreadable reads as the
    default, never as unbounded."""
    try:
        v = int(str(os.getenv(env) or default).strip())
    except (TypeError, ValueError):
        return default
    if v < 1:
        return default
    return min(v, cap)


def ladder_rungs() -> int:
    return _bounded_int(LADDER_RUNGS_ENV, LADDER_RUNGS_DEFAULT, LADDER_RUNGS_CAP)


def ladder_history() -> int:
    return _bounded_int(LADDER_HISTORY_ENV, LADDER_HISTORY_DEFAULT,
                        LADDER_HISTORY_CAP)


def _levels(levels: Any, rungs: int) -> list:
    """Up to `rungs` [px, qty] pairs, in the order the venue served them.

    WHY THIS EXISTS. `_level` below returns levels[0] and nothing else, so the
    35-40 rung ladder the venue sends is discarded at ingestion. Our maker
    intents rest a median 8 ticks behind the touch, so top-of-book depth cannot
    describe the level we would join, and `l5_maker_fill_model.Ladder` -- which
    exists precisely to answer "what was ahead of us at the level we joined?"
    -- has nothing to read. A rung whose price or quantity will not parse is
    DROPPED rather than carried as a zero: an unknown queue must stay unknown,
    because treating it as zero puts us at the front of a queue we cannot see.
    """
    if not isinstance(levels, list):
        return []
    out = []
    for lv in levels[:max(0, int(rungs))]:
        if not isinstance(lv, Mapping):
            continue
        px = _px(lv.get("px") or lv.get("price"))
        qty = lv.get("qty")
        if px is None or qty is None:
            continue
        out.append([str(px), str(qty)])
    return out


def _level(levels: Any) -> tuple[Optional[str], Optional[str]]:
    if isinstance(levels, list) and levels and isinstance(levels[0], Mapping):
        lv = levels[0]
        return _px(lv.get("px") or lv.get("price")), \
            (str(lv.get("qty")) if lv.get("qty") is not None else None)
    return None, None


def apply_events(state: dict, msg: Any, now: float) -> None:
    """Fold one received message into per-market state (pure dict)."""
    events: list = []
    _walk_market_events(msg, events)
    for ev in events:
        s = state.setdefault(ev["slug"], {
            "bid": None, "bid_qty": None, "ask": None, "ask_qty": None,
            "both_sides_served": False, "trades": [], "book_updates": 0})
        if ev["kind"] == "book":
            bid, bid_qty = _level(ev.get("bids"))
            ask, ask_qty = _level(ev.get("asks"))
            s["bid"] = _px(ev.get("best_bid")) or bid or s["bid"]
            s["ask"] = _px(ev.get("best_ask")) or ask or s["ask"]
            if _px(ev.get("last_trade_px")):
                s["last_trade_px"] = _px(ev.get("last_trade_px"))
            if bid_qty is not None:
                s["bid_qty"] = bid_qty
            if ask_qty is not None:
                s["ask_qty"] = ask_qty
            if bid_qty is not None and ask_qty is not None:
                s["both_sides_served"] = True
            s["book_updates"] += 1
            # bounded TIME-ALIGNED snapshot history: slot replay must use
            # the book that actually existed at each slot, never the
            # current BBO (issue #167 comment 5517600205)
            # ask_qty is stamped HERE, alongside bid_qty, for the same reason
            # the prices are: the faithful translation caps a crossing at the
            # depth that existed AT THE ACTION, and reading the live snapshot
            # later would staple present depth onto a past state.
            s.setdefault("bbo_history", []).append({
                "t": now, "bid": s["bid"], "ask": s["ask"],
                "bid_qty": s["bid_qty"], "ask_qty": s["ask_qty"],
                "ask_book_missing": not s["both_sides_served"]})
            del s["bbo_history"][:-2000]
            # THE RUNGS, for the handful of markets we actually quote. Kept in
            # its own bounded history rather than widening bbo_history, so the
            # existing slot replay is untouched and the memory this adds is
            # confined to the allowlisted slugs.
            if ev["slug"] in ladder_markets(now):
                rungs = ladder_rungs()
                s.setdefault("ladder_history", []).append({
                    "t": now,
                    "bids": _levels(ev.get("bids"), rungs),
                    "asks": _levels(ev.get("asks"), rungs),
                    "rungs_cap": rungs,
                })
                del s["ladder_history"][:-ladder_history()]
                _spl = shadow_policy_log()
                # the shadow policy evaluator scores the BTC windows only:
                # a Sports ladder (PMUS_WS_LADDER_SPORTS) is never fed to it
                if _spl is not None and (
                        not ladder_sports()
                        or ev["slug"] in ladder_markets(now, sports=False)):
                    # the touch named EXACTLY as emit_new_ladders names it --
                    # the top rung of each side -- so the evaluator sees the
                    # same book the emitted evidence rows show.
                    _h = s["ladder_history"][-1]
                    _b = list(_h.get("bids") or [])
                    _a = list(_h.get("asks") or [])
                    _spl.observe_book(ev["slug"], dict(
                        _h, bid=(_b[0][0] if _b else None),
                        ask=(_a[0][0] if _a else None)))
        else:
            # fail closed PER ROW: a malformed price/qty is dropped and
            # counted, never persisted, never allowed to crash the status
            # layer or the recorder
            try:
                from decimal import Decimal
                px = Decimal(str(ev.get("price")))
            except Exception:
                s["bad_trade_rows"] = s.get("bad_trade_rows", 0) + 1
                continue
            # THE BOOK AT THE INSTANT OF THE TRADE, stamped onto the row.
            #
            # Without it, `dir` cannot be interpreted. Proving what "buy" and
            # "sell" mean requires comparing the print against the book it
            # executed into, and the only book a reader can otherwise reach is
            # the PUBLIC gateway's ~30-second cache -- which is not that book.
            # Measured over 184 resolvable rows: the forward reading
            # (buy lifts the ask) held 46.2% of the time and the inverted one
            # 35.3%, with 18.5% of prints strictly inside the quoted spread
            # where neither reading can even apply. That is not a close call
            # between two hypotheses, it is the wrong book.
            #
            # `s["bid"]`/`s["ask"]` are the authenticated top of book this
            # same handler maintains, and `_trade_direction` already consults
            # them, so recording them costs nothing and makes the direction
            # field checkable instead of a matter of belief.
            s["trades"].append({
                "t": now, "px": str(px),
                "qty": ev.get("qty"),
                "trade_time": ev.get("trade_time"),
                "bid_at_trade": s.get("bid"),
                "ask_at_trade": s.get("ask"),
                "dir": _trade_direction({**ev, "price": str(px)}, s)})
            del s["trades"][:-500]
            _spl = shadow_policy_log()
            if _spl is not None:
                _spl.observe_trade(ev["slug"], now, str(px), ev.get("qty"))


def ws_gate(s: Mapping[str, Any], now: float, window_s: float = 3600.0) -> dict:
    """Sequential maker-first gate on AUTHENTICATED evidence: real trades,
    genuinely served two-sided book. Reuses the tape-report slot mechanics
    via the same fill semantics; THEORETICAL throughout."""
    from decimal import Decimal as D
    from src import pmus_status_report as rep
    trades = []
    for t in s.get("trades", []):
        if not t.get("px") or now - t["t"] > window_s:
            continue
        try:
            trades.append({"t": t["t"], "px": D(str(t["px"])), "vol": 1.0,
                           "dir_inferred": t["dir"]})
        except Exception:
            continue          # belt-and-braces: bad row never crashes status
    dirs = {t["dir_inferred"] for t in trades} - {"unknown"}
    history = [h for h in s.get("bbo_history", [])
               if h.get("bid") and h.get("ask")
               and now - h["t"] <= window_s + rep.SLOT_S]

    def prevailing(slot_start: float, slot_end: float) -> Optional[dict]:
        """The book that actually existed for this slot: the last
        snapshot at/before slot_start, else the first one appearing
        inside the slot. No snapshot -> no verdict (NO_QUOTE), never the
        current BBO (issue #167 comment 5517600205)."""
        before = [h for h in history if h["t"] <= slot_start]
        if before:
            return before[-1]
        inside = [h for h in history if slot_start < h["t"] <= slot_end]
        return inside[0] if inside else None

    counts: dict = {}
    if history and trades:
        # start the slot grid 1ms BEFORE the first trade: slot_replay's
        # in-slot filter is strictly '>', so a grid anchored exactly on
        # the first trade would drop that trade from its own slot
        t0 = min(t["t"] for t in trades) - 0.001
        t_end = max(t["t"] for t in trades)
        t = t0
        while t <= t_end:
            snap = prevailing(t, t + rep.SLOT_S)
            if snap is None:
                counts["NO_QUOTE"] = counts.get("NO_QUOTE", 0) + 1
                t += rep.SLOT_S
                continue
            # +1ms guard: isoformat() truncates to microseconds, which can
            # land the observation a hair BEFORE slot_start and fail
            # slot_replay's >= entry lookup
            row = rep.slot_replay(
                [{"t": datetime.fromtimestamp(
                    t + 0.001, timezone.utc).isoformat(),
                  "bid": snap["bid"], "ask": snap["ask"],
                  "bid_qty": snap.get("bid_qty"),
                  "ask_book_missing": snap.get("ask_book_missing", True)}],
                trades, t)
            counts[row["status"]] = counts.get(row["status"], 0) + 1
            t += rep.SLOT_S
    matched = counts.get("MATCHED", 0)
    q1 = bool(s.get("bid_qty")) and float(s.get("bid_qty") or 0) >= 1
    if matched >= 2 and s.get("both_sides_served") and q1:
        status = "Q1_GATE_CLEARED"
    elif len(dirs) == 2 and q1:
        status = "SHADOW_CANDIDATE"
    else:
        status = "NOT_READY"
    return {"trades_1h": len(trades), "two_sided_trades": len(dirs) == 2,
            "slot_counts_theoretical": counts, "gate_status": status}


def _l5_compact(s: Mapping[str, Any], now: float,
                gate: Mapping[str, Any]) -> dict:
    """Compact per-market L5 action-shadow fields (issue #167 comments
    5519672916/5519746304): THEORETICAL clone state + ranked next
    relation from the frozen canonical model, alongside the pair gate.
    A shadow failure is contained to this field — never the status line,
    never the gate."""
    try:
        from src import pmus_l5_action_shadow as l5s
        row = l5s.market_shadow_row(s, now, gate)
        v2 = row.get("persistence_v2") or {}
        return {"l5_state": row["l5_state"],
                "last_rel": row["last_rel"],
                "sim_inventory": row["sim_inventory"],
                "next_relation_ranked": row["next_relation_ranked"][:3],
                "l5_next_relation": row["comparison"]["l5_next_relation"],
                "off_distribution": row["off_distribution"],
                "divergent_vs_pair_gate": row["comparison"]["divergent"],
                "model_sha256_16": row["model_sha256_16"],
                "v2": ({"recommended_relation": v2.get(
                            "recommended_relation"),
                        "persist_extend_p": v2.get("persist_extend_p"),
                        "switch_complete_p": v2.get("switch_complete_p"),
                        "side": v2.get("side"),
                        "price_zone": v2.get("price_zone"),
                        "next_reevaluation_s": v2.get(
                            "next_reevaluation_s"),
                        "off_distribution": v2.get("off_distribution"),
                        "model_sha256_16": v2.get("model_sha256_16")}
                       if not v2.get("error") else v2),
                "labels": "THEORETICAL"}
    except Exception as exc:
        return {"error": f"l5_shadow_unavailable:{type(exc).__name__}"}


def _market_row(slug: str, s: Mapping[str, Any], now: float,
                l5: bool = True) -> dict:
    gate = ws_gate(s, now)
    if isinstance(s, dict):
        # persist the latest slot verdicts so the priority planner's
        # completion-probability component scores on real evidence
        s["_slot_counts"] = gate.get("slot_counts_theoretical")
    from src import pmus_priority_queue as pq
    last_t = pq.last_authenticated_t(s)
    return {"slug": slug, "bid": s.get("bid"), "bid_qty": s.get("bid_qty"),
            "ask": s.get("ask"), "ask_qty": s.get("ask_qty"),
            "both_sides_served": s.get("both_sides_served", False),
            "book_updates": s.get("book_updates", 0),
            # age of the last authenticated update, from the recorder's own
            # bounded history (the enrichment layer may overwrite it)
            "last_authenticated_update_age_s": (round(now - last_t, 1)
                                                if last_t is not None else None),
            **gate,
            # expensive per-market L5 state only for the allocated top
            # candidates (issue #167 comment 5521210994 funnel step 4)
            "l5_shadow": (_l5_compact(s, now, gate) if l5
                          else {"skipped": "not_allocated"})}


SPRING_WATCH_LIMIT = int(os.getenv("PMUS_SPRING_WATCH_LIMIT", "10"))


def pq_stale_env() -> str:
    from src import pmus_priority_queue as pq
    return pq.STALE_S_ENV


POOL_ALARM_S = float(os.getenv("PMUS_WS_POOL_ALARM_S", "600"))
_POOL_EMPTY_SINCE: dict = {"t": None}


def pool_alarm(discovery: Mapping[str, Any], fresh_rows: Mapping[str, Any],
               watch: list, now: float) -> dict:
    """24/7 requirement (issue #167 comment 5571884826): when the venue
    lists live events but the served candidate pool is stale or empty
    for longer than POOL_ALARM_S, say so with the exact reason instead of
    idling silently. Pure bookkeeping; never changes admission."""
    live_events = int(discovery.get("v1_live_events") or discovery.get("live_events") or 0)
    fresh_live = int(discovery.get("fresh_live_subscribed") or len(fresh_rows))
    empty = (live_events > 0) and (fresh_live == 0 or not watch)
    since = _POOL_EMPTY_SINCE["t"]
    if empty and since is None:
        _POOL_EMPTY_SINCE["t"] = now
        since = now
    if not empty:
        _POOL_EMPTY_SINCE["t"] = None
    dur = (now - since) if (empty and since is not None) else 0.0
    reason = None
    if empty:
        reason = ("no fresh authenticated market in the subscription set" if fresh_live == 0
                  else "no fresh two-sided market inside the 0.35-0.65 spring band")
    out = {"live_events": live_events, "fresh_subscribed": fresh_live,
           "spring_watch_rows": len(watch), "pool_empty_for_s": round(dur, 1),
           "alarm": bool(empty and dur >= POOL_ALARM_S), "reason": reason,
           "labels": "alarm = live events exist but no fresh candidate served for >= POOL_ALARM_S; logging only"}
    if out["alarm"]:
        print("PMUS_WS_ALARM " + json.dumps({"kind": "pool_stale_or_empty", **out},
                                             separators=(",", ":"), default=str), flush=True)
    return out
def snapshot_state(state: Mapping[str, Any]) -> dict:
    """A copy of the per-market state safe to hand to a worker thread:
    the reader keeps mutating the live dicts and lists; the copy never
    aliases them (entries themselves are append-only records)."""
    return {slug: {**s, "trades": list(s.get("trades") or []),
                   "bbo_history": list(s.get("bbo_history") or [])}
            for slug, s in list(state.items())}


def rss_gb() -> Optional[float]:
    try:
        import resource
        kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(kb / (1024.0 * 1024.0), 3)
    except Exception:                                  # noqa: BLE001
        return None


def live_events_of(discovery: Optional[Mapping[str, Any]]) -> int:
    d = discovery or {}
    return int(d.get("v1_live_events") or d.get("live_events") or 0)


def classify_frame(msg: Any) -> str:
    """heartbeat / error / trade / book / ack / other for one received
    frame (market data only; nothing here is ever sent)."""
    if isinstance(msg, Mapping):
        if "heartbeat" in msg:
            return "heartbeat"
        if "error" in msg:
            return "error"
    events: list = []
    _walk_market_events(msg, events)
    if any(e.get("kind") == "trade" for e in events):
        return "trade"
    if any(e.get("kind") == "book" for e in events):
        return "book"
    if isinstance(msg, Mapping) and "request_id" in msg:
        return "ack"
    return "other"


class StreamHealth:
    """Frame accounting that survives reconnects (pure; clock injected):
    per-connection counts plus a 300 s window of frame kinds so a starved
    socket is visible across the 300 s rediscovery cadence."""
    KINDS = ("book", "trade", "heartbeat", "ack", "error", "other")

    def __init__(self, now: float):
        self.recent: list = []
        self.last_book_t: Optional[float] = None
        self.last_frame_t: Optional[float] = None
        self.new_session(now)

    def new_session(self, now: float) -> None:
        self.session_start = now
        self.counts = {k: 0 for k in self.KINDS}
        self.max_proc_s = 0.0
        self.sum_proc_s = 0.0

    def note_proc(self, seconds: float) -> None:
        """Wall time the reader spent OFF ws.recv() handling one frame:
        LIVE 2026-09-07 the in-process shadow report and the status build
        held the reader for ~90 s per tick, which starved the socket."""
        self.max_proc_s = max(self.max_proc_s, seconds)
        self.sum_proc_s += seconds

    def note(self, kind: str, now: float) -> None:
        self.counts[kind if kind in self.counts else "other"] += 1
        self.recent.append((now, kind))
        self.last_frame_t = now
        if kind in ("book", "trade"):
            self.last_book_t = now
        cut = now - 300.0
        while self.recent and self.recent[0][0] < cut:
            self.recent.pop(0)
        del self.recent[:-5000]

    def snapshot(self, now: float) -> dict:
        r60 = [k for t, k in self.recent if t >= now - 60.0]
        r300 = [k for t, k in self.recent if t >= now - 300.0]
        return {"conn_age_s": round(now - self.session_start, 1),
                "frames_60s": len(r60),
                "books_300s": sum(1 for k in r300 if k == "book"),
                "trades_300s": sum(1 for k in r300 if k == "trade"),
                "last_book_age_s": (None if self.last_book_t is None
                                    else round(now - self.last_book_t, 1)),
                "last_frame_age_s": (None if self.last_frame_t is None
                                     else round(now - self.last_frame_t, 1)),
                "max_frame_proc_s": round(getattr(self, "max_proc_s", 0.0), 3),
                "sum_frame_proc_s": round(getattr(self, "sum_proc_s", 0.0), 3),
                "counts": dict(self.counts)}


def should_reconnect_starved(health: StreamHealth, live_events: int,
                             now: float, starved_reconnects: int) -> bool:
    """Reconnect (fresh subscriptions) when live events exist but no
    book/trade frame arrived for STARVED_S; bounded to
    STARVED_RECONNECT_MAX consecutive attempts, then the normal cadence."""
    if live_events <= 0 or starved_reconnects >= STARVED_RECONNECT_MAX:
        return False
    ref = health.last_book_t if health.last_book_t is not None \
        else health.session_start
    return (now - ref) >= STARVED_S


_STREAM_STARVED_SINCE: dict = {"t": None, "last_alarm": None}


def stream_alarm(snapshot: Mapping[str, Any], live_events: int,
                 subscribed: int, now: float) -> dict:
    """24/7 requirement: live events exist, seats are subscribed, and the
    authenticated socket delivered no market-data frame for
    STREAM_ALARM_S -> PMUS_WS_ALARM stream_starved (at most once per
    window). Logging only; never changes admission."""
    books = int(snapshot.get("books_300s") or 0) + \
        int(snapshot.get("trades_300s") or 0)
    starved = live_events > 0 and subscribed > 0 and books == 0
    st = _STREAM_STARVED_SINCE
    if starved and st["t"] is None:
        st["t"] = now
    if not starved:
        st["t"] = None
        st["last_alarm"] = None
    dur = (now - st["t"]) if (starved and st["t"] is not None) else 0.0
    alarm = bool(starved and dur >= STREAM_ALARM_S)
    out = {"live_events": live_events, "subscribed": subscribed,
           "market_data_frames_300s": books,
           "starved_for_s": round(dur, 1), "alarm": alarm,
           "reason": ("no book/trade frame on the authenticated stream "
                      "while live events exist") if starved else None,
           "labels": "alarm = live events exist but the socket delivered "
                     "no market-data frame for >= STREAM_ALARM_S; "
                     "logging only"}
    if alarm and (st["last_alarm"] is None
                  or now - st["last_alarm"] >= STREAM_ALARM_S):
        st["last_alarm"] = now
        print("PMUS_WS_ALARM " + json.dumps({"kind": "stream_starved", **out},
                                             separators=(",", ":"),
                                             default=str), flush=True)
    return out


def _gw_value(v: Any) -> Optional[str]:
    if isinstance(v, Mapping):
        v = v.get("value")
    return None if v is None else str(v)


def gateway_xcheck(slugs: list, state: Mapping[str, Any], http_get_json,
                   now: float, limit: int = 3) -> list[dict]:
    """DIAGNOSTIC ONLY: the keyless public gateway BBO for a few served
    slugs next to our authenticated socket book, so a frozen socket is
    provable in the log. Never written into market state or evidence."""
    out = []
    for slug in list(slugs)[:limit]:
        row: dict = {"slug": slug}
        try:
            md = (http_get_json(f"/v1/markets/{slug}/bbo") or {}).get(
                "marketData") or {}
            row.update({
                "gateway_bid": _gw_value(md.get("bestBid")),
                "gateway_ask": _gw_value(md.get("bestAsk")),
                "gateway_last_trade_px": _gw_value(md.get("lastTradePx")),
                "gateway_shares_traded": md.get("sharesTraded"),
                "gateway_sample_ts": (md.get("lastPriceSample") or {}).get("ts"),
                "gateway_state": md.get("state")})
        except Exception as exc:                       # noqa: BLE001
            row["gateway_error"] = f"{type(exc).__name__}:{str(exc)[:80]}"
        s = state.get(slug) or {}
        hist = s.get("bbo_history") or []
        row.update({
            "ws_bid": None if s.get("bid") is None else str(s.get("bid")),
            "ws_ask": None if s.get("ask") is None else str(s.get("ask")),
            "ws_book_updates": s.get("book_updates"),
            "ws_trades_total": len(s.get("trades") or []),
            "ws_last_update_age_s": (round(now - float(hist[-1]["t"]), 1)
                                     if hist else None)})
        try:
            if "gateway_error" in row:
                raise ValueError("gateway unavailable")
            gb, ga = row.get("gateway_bid"), row.get("gateway_ask")
            row["book_diverged"] = bool(
                gb is not None and row["ws_bid"] is not None
                and (float(gb) != float(row["ws_bid"])
                     or (ga is not None and row["ws_ask"] is not None
                         and float(ga) != float(row["ws_ask"]))))
        except (TypeError, ValueError):
            row["book_diverged"] = None
        row["labels"] = ("DIAGNOSTIC ONLY: keyless gateway vs authenticated "
                         "socket; never evidence")
        out.append(row)
    return out


SPRING_WATCH_LO = 0.35   # OWNER DECISION 5533476555: observation 35-65
SPRING_WATCH_HI = 0.65


def spring_watch(rows: Mapping[str, Mapping[str, Any]],
                 l5_alloc: Optional[set] = None,
                 limit: Optional[int] = None) -> list[dict]:
    """Bounded spring prefilter over ALL currently tracked markets (issue
    #167 comment 5521430953), so a 45-55c spring-fit market stays visible
    to the selector even when higher-activity out-of-band markets occupy
    the display rows. Prefilters ONLY on spring-relevant observational
    facts — YES bid inside the band with a genuinely served two-sided
    book — then ranks by two-sided trade flow, trades_1h, displayed
    depth. Advisory visibility only: NOT an execution admission; the
    canonical spring gate + micro_eligible stay authoritative."""
    picked = []
    stale_s = float(os.getenv(pq_stale_env(), "900"))
    for slug, r in rows.items():
        try:
            b = float(r.get("bid"))
        except (TypeError, ValueError):
            continue
        if not (SPRING_WATCH_LO <= b <= SPRING_WATCH_HI):
            continue
        if not r.get("both_sides_served"):
            continue
        # a frozen book (resolved market, or a dead feed) is not a spring
        # candidate: the selector would only refuse it as market_closed
        # (issue #167 comment 5571181823)
        try:
            age = float(r.get("last_authenticated_update_age_s"))
        except (TypeError, ValueError):
            age = None
        if age is not None and age > stale_s:
            continue
        try:
            depth = min(float(r.get("bid_qty") or 0),
                        float(r.get("ask_qty") or 0))
        except (TypeError, ValueError):
            depth = 0.0
        shadow = r.get("l5_shadow") or {}
        picked.append(({
            "slug": slug, "bid": r.get("bid"), "ask": r.get("ask"),
            "bid_qty": r.get("bid_qty"), "ask_qty": r.get("ask_qty"),
            "trades_1h": r.get("trades_1h"),
            "two_sided_trades": r.get("two_sided_trades"),
            "gate_status": r.get("gate_status"),
            "l5_allocated": (slug in l5_alloc) if l5_alloc is not None
            else None,
            "off_distribution": shadow.get("off_distribution"),
            "labels": "SHADOW/THEORETICAL; advisory only, not an "
                      "execution admission",
        }, depth))
    picked.sort(key=lambda rd: (not rd[0].get("two_sided_trades"),
                                -int(rd[0].get("trades_1h") or 0),
                                -rd[1], str(rd[0]["slug"])))
    lim = SPRING_WATCH_LIMIT if limit is None else limit
    return [r for r, _ in picked[:max(0, lim)]]


def build_status(state: Mapping[str, Any], connected: bool, msgs: int,
                 subscribed: int, now: Optional[float] = None,
                 discovery: Optional[Mapping[str, Any]] = None,
                 l5_alloc: Optional[set] = None,
                 stream_health: Optional[Mapping[str, Any]] = None) -> dict:
    now = now or time.time()
    # Gate every tracked market once per cycle: a Q1_GATE_CLEARED market
    # outside the five-row display must still be visible to the supervisor.
    rows = {slug: _market_row(slug, s, now,
                              l5=(l5_alloc is None or slug in l5_alloc))
            for slug, s in state.items()}
    stale_s = float(os.getenv(pq_stale_env(), "900"))
    def _fresh(slug: str) -> bool:
        age = rows[slug].get("last_authenticated_update_age_s")
        return age is None or float(age) <= stale_s
    fresh_rows = {slug: r for slug, r in rows.items() if _fresh(slug)}
    tops = sorted(((slug, state[slug]) for slug in fresh_rows),
                  key=lambda kv: -len(kv[1].get("trades", [])))[:5]
    eligible = sorted(
        (r for r in fresh_rows.values() if r.get("gate_status") == "Q1_GATE_CLEARED"),
        key=lambda r: (-int(r.get("trades_1h") or 0), str(r.get("slug"))))
    alarm = pool_alarm(discovery or {}, fresh_rows, spring_watch(fresh_rows, l5_alloc), now)
    status = {
        "t": datetime.now(timezone.utc).isoformat(),
        "conn": "connected" if connected else "reconnecting",
        "auth": "ok" if connected else "unknown",
        "subscribed_markets": subscribed,
        "messages_received": msgs,
        "labeling": "authenticated stream; fills/economics THEORETICAL",
        "top_markets": [rows[slug] for slug, _ in tops],
        "eligible_markets": eligible,
        "eligible_total": len(eligible),
        "fresh_markets": len(fresh_rows),
        "stale_markets": len(rows) - len(fresh_rows),
        "pool_alarm": alarm,
        "spring_watch": spring_watch(fresh_rows, l5_alloc),
    }
    if stream_health is not None:
        status["stream_health"] = dict(stream_health)
        status["stream_alarm"] = stream_alarm(
            stream_health, live_events_of(discovery), subscribed, now)
    if discovery:
        status["discovery"] = dict(discovery)
    return status


def has_credentials() -> bool:
    return bool(os.getenv(KEY_ENV, "").strip()) and \
        bool(os.getenv(SECRET_ENV, "").strip())


def auth_headers(key_id: str, secret_b64: str,
                 path: str = WS_PATH,
                 now_ms: Optional[int] = None) -> dict:
    """Ed25519 signature over `{ts}GET{path}` — the documented scheme."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    ts = str(now_ms if now_ms is not None else int(time.time() * 1000))
    seed = base64.b64decode(secret_b64)[:32]
    key = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
    sig = base64.b64encode(key.sign(f"{ts}GET{path}".encode())).decode()
    return {"X-PM-Access-Key": key_id, "X-PM-Timestamp": ts,
            "X-PM-Signature": sig}


def subscribe_frames(slugs: list[str],
                     chunk: Optional[int] = None) -> list[dict]:
    """One subscribe frame per subscription type per chunk of slugs.
    chunk None / <= 0 keeps the original single frame per type."""
    ordered = sorted(slugs)
    if not chunk or chunk <= 0 or len(ordered) <= chunk:
        parts = [ordered]
    else:
        parts = [ordered[i:i + chunk] for i in range(0, len(ordered), chunk)]
    out = []
    for kind, st in (("mkt", SUB_MARKET_DATA), ("trd", SUB_TRADE)):
        for ci, part in enumerate(parts):
            out.append({"subscribe": {
                "request_id": f"{kind}{ci}-{uuid.uuid4().hex[:10]}",
                "subscription_type": st,
                "market_slugs": list(part)}})
    return out


def guard_outbound(frame: Mapping[str, Any]) -> Mapping[str, Any]:
    """Every frame leaving this process passes through here."""
    bad = set(frame) - OUTBOUND_FRAME_KEYS
    if bad:
        raise RuntimeError(f"blocked non-read-only outbound frame keys: {bad}")
    return frame


def root_dir() -> Path:
    return Path(os.getenv(ROOT_ENV, DEFAULT_ROOT))


def daily_path(root: Path, now: Optional[datetime] = None) -> Path:
    """The tape part being written NOW: hourly parts since 2026-09-08
    (`pmus_ws_YYYYMMDD_HH.jsonl`) so retention can drop whole old parts
    without ever rewriting a file. The pre-existing daily files
    (`pmus_ws_YYYYMMDD.jsonl`) stay readable and sweepable."""
    now = now or datetime.now(timezone.utc)
    return root / "raw" / f"pmus_ws_{now:%Y%m%d_%H}.jsonl"


def tape_parts(root: Path) -> list:
    """Every raw tape part, oldest first (daily file of a day sorts before
    that day's hourly parts: '.' < '_'). Parts gzipped by
    compress_closed_parts (`*.jsonl.gz`) are included; read any part with
    read_tape_tail / open_tape_text."""
    raw = root / "raw"
    if not raw.exists():
        return []
    return sorted(p for pat in ("pmus_ws_*.jsonl", "pmus_ws_*.jsonl.gz")
                  for p in raw.glob(pat) if p.is_file())


def open_tape_text(path: Path):
    """Text handle on one tape part, plain or gzipped."""
    if path.name.endswith(".gz"):
        import gzip
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open("r", encoding="utf-8", errors="replace")


def read_tape_tail(path: Path, budget: Optional[int]) -> tuple:
    """(text, bytes_taken, truncated) for the NEWEST `budget` bytes of one
    part (None = all of it). A gzipped part has no cheap tail: it is
    decompressed and the tail of the plain bytes is taken."""
    if path.name.endswith(".gz"):
        import gzip
        with gzip.open(path, "rb") as f:
            data = f.read()
        size = len(data)
        take = size if budget is None else min(size, budget)
        data = data[size - take:]
    else:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            take = size if budget is None else min(size, budget)
            f.seek(size - take)
            data = f.read()
    return data.decode("utf-8", errors="replace"), take, take < size


def raw_max_bytes() -> int:
    return int(os.getenv(RAW_MAX_BYTES_ENV, str(DEFAULT_RAW_MAX_BYTES)))


def raw_sweep_to_pct() -> float:
    """Low watermark in percent of the budget, clamped to [10, 100];
    100 (the default, and any unparsable value) is the old behaviour."""
    try:
        v = float(os.getenv(RAW_SWEEP_TO_PCT_ENV, "") or 100.0)
    except ValueError:
        return 100.0
    return min(100.0, max(10.0, v))


def raw_min_free_bytes() -> int:
    try:
        return max(0, int(os.getenv(RAW_MIN_FREE_ENV, "") or 0))
    except ValueError:
        return 0


def volume_usage(root: Path) -> Optional[dict]:
    """total/used/free bytes of the filesystem holding the tape, or None."""
    try:
        probe = root / "raw"
        du = shutil.disk_usage(probe if probe.exists() else root)
        return {"total": du.total, "used": du.used, "free": du.free}
    except OSError:
        return None


# ---- volume free-space alarm and per-directory sizes (both OFF by default) ----
#: PMUS_WS_FREE_ALARM_BYTES > 0: the hourly retention row raises
#: PMUS_WS_ALARM volume_low_free when the volume's free space is below it.
#: Alarm only: it deletes nothing (PMUS_WS_RAW_MIN_FREE_BYTES is the floor
#: that acts, and only on the raw tape).
FREE_ALARM_ENV = "PMUS_WS_FREE_ALARM_BYTES"
#: PMUS_WS_DIR_SIZES=1: the hourly retention row carries the apparent size of
#: each top-level entry under the root (read-only walk, no deletion).
DIR_SIZES_ENV = "PMUS_WS_DIR_SIZES"
DIR_SIZES_MAX_FILES = 200000     # walk bound: a pathological tree cannot stall


def free_alarm_bytes() -> int:
    try:
        return max(0, int(str(os.getenv(FREE_ALARM_ENV, "")).strip() or 0))
    except ValueError:
        return 0


def volume_free_alarm(usage: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """The alarm payload when free space is below the threshold, else None.
    None whenever the threshold is unset/0 or usage is unknown."""
    floor = free_alarm_bytes()
    if floor <= 0 or not usage or usage.get("free") is None:
        return None
    free = int(usage["free"])
    if free >= floor:
        return None
    return {"kind": "volume_low_free", "free_bytes": free,
            "alarm_below_bytes": floor, "used_bytes": usage.get("used"),
            "total_bytes": usage.get("total")}


def dir_sizes_enabled() -> bool:
    return str(os.getenv(DIR_SIZES_ENV, "")).strip() == "1"


def dir_sizes(root: Path, max_files: int = DIR_SIZES_MAX_FILES) -> dict:
    """{top-level name: bytes} of the apparent file sizes under `root`.
    Read-only; symlinks are not followed; errors are counted, never raised.
    `_truncated` is set when the walk hit `max_files`."""
    out: dict = {}
    seen = errors = 0
    truncated = False
    try:
        tops = list(os.scandir(root))
    except OSError:
        return {"_errors": 1}
    for top in tops:
        total = 0
        stack = [top]
        while stack:
            ent = stack.pop()
            try:
                if ent.is_symlink():
                    continue
                if ent.is_dir(follow_symlinks=False):
                    stack.extend(os.scandir(ent.path))
                    continue
                total += ent.stat(follow_symlinks=False).st_size
                seen += 1
            except OSError:
                errors += 1
            if seen >= max_files:
                truncated = True
                break
        out[top.name] = total
        if truncated:
            break
    if errors:
        out["_errors"] = errors
    if truncated:
        out["_truncated"] = True
    return out


#: PMUS_WS_RAW_SWEEP_DRY_RUN=1: the raw sweep computes and reports what it
#: WOULD delete (`would_delete`) and unlinks nothing. Use it for the first
#: deployment of any new retention margin (e.g. PMUS_WS_RAW_MIN_FREE_BYTES).
#: Unset = today's behaviour (the existing 20 GiB budget keeps acting).
RAW_SWEEP_DRY_RUN_ENV = "PMUS_WS_RAW_SWEEP_DRY_RUN"


def raw_sweep_dry_run() -> bool:
    return str(os.getenv(RAW_SWEEP_DRY_RUN_ENV, "")).strip() == "1"


def sweep_raw_tapes(root: Path, max_bytes: Optional[int] = None,
                    now: Optional[datetime] = None,
                    usage: Optional[Mapping[str, Any]] = None,
                    dry_run: Optional[bool] = None) -> dict:
    """Delete the OLDEST tape parts until the raw directory fits
    `max_bytes`; the part being written now is never deleted. Returns an
    audit row (deleted parts, bytes freed, bytes kept). Errors never
    propagate: a sweep that cannot delete reports it and the write path
    raises its own alarm.

    Two optional margins, both inert by default:
      * PMUS_WS_RAW_SWEEP_TO_PCT < 100: once the budget is exceeded the
        sweep continues down to that percentage of it, so the tape does
        not sit at the budget between sweeps;
      * PMUS_WS_RAW_MIN_FREE_BYTES > 0: when the VOLUME has less free
        space than that (whoever filled it), oldest parts go until it does.
    A part being gzipped right now is skipped, never deleted mid-copy.
    Only `<root>/raw/pmus_ws_*.jsonl[.gz]` is ever touched: ledgers, fills,
    settlements, shadow/campaign evidence and md parts are out of scope.
    dry_run (default: PMUS_WS_RAW_SWEEP_DRY_RUN) reports without deleting."""
    if dry_run is None:
        dry_run = raw_sweep_dry_run()
    budget = raw_max_bytes() if max_bytes is None else int(max_bytes)
    current = daily_path(root, now)
    parts = tape_parts(root)
    sizes = {}
    for p in parts:
        try:
            sizes[p] = p.stat().st_size
        except OSError:
            sizes[p] = 0
    total = sum(sizes.values())
    target = budget
    if budget > 0 and total > budget:
        target = int(budget * raw_sweep_to_pct() / 100.0)
    min_free = raw_min_free_bytes()
    vol = dict(usage) if usage is not None else (
        volume_usage(root) if min_free > 0 else None)
    free = vol["free"] if vol else None
    deleted, freed, errors = [], 0, []
    for p in parts:
        over_budget = budget > 0 and total > target
        low_space = min_free > 0 and free is not None and free < min_free
        if not (over_budget or low_space):
            break
        if p == current or p.name in GZIP_BUSY:
            continue
        try:
            if not dry_run:
                p.unlink()
            deleted.append(p.name)
            freed += sizes[p]
            total -= sizes[p]
            if free is not None:
                free += sizes[p]
        except OSError as exc:
            errors.append(f"{p.name}:{type(exc).__name__}")
    out = {"budget_bytes": budget, "parts_before": len(parts),
           "deleted": deleted, "freed_bytes": freed, "kept_bytes": total,
           "kept_parts": len(parts) - len(deleted), "errors": errors}
    if dry_run:
        # nothing was unlinked: report the plan under its own key so no
        # consumer mistakes it for a deletion.
        out["dry_run"] = True
        out["would_delete"] = out.pop("deleted")
        out["deleted"] = []
        out["would_free_bytes"] = out.pop("freed_bytes")
        out["freed_bytes"] = 0
        out["kept_bytes"] = total + out["would_free_bytes"]
        out["kept_parts"] = len(parts)
    if target != budget:
        out["sweep_to_bytes"] = target
    if min_free > 0:
        out["min_free_bytes"] = min_free
        out["free_bytes_after"] = free
    return out


# ---- lossless compression of CLOSED hourly parts (OFF unless enabled) ----
#: MEASURED 2026-12-07: one hourly part is ~1.03-1.08 GB of JSON text, so a
#: 20 GiB budget holds ~12 hours and the tape sits at 95-100% of the budget
#: permanently (the sweep only ever removes the one oldest part). gzip keeps
#: every byte and makes the same budget hold several times more hours.
RAW_GZIP_ENV = "PMUS_WS_RAW_GZIP"
RAW_GZIP_AFTER_H_ENV = "PMUS_WS_RAW_GZIP_AFTER_HOURS"
DEFAULT_RAW_GZIP_AFTER_H = 3.0
GZIP_BUSY: set = set()               # part names being compressed right now
GZIP_STATS = {"compressed": 0, "bytes_before": 0, "bytes_after": 0,
              "errors": 0, "last_error": None, "running": False}


def raw_gzip() -> bool:
    return os.getenv(RAW_GZIP_ENV, "") == "1"


def raw_gzip_after_hours() -> float:
    try:
        v = float(os.getenv(RAW_GZIP_AFTER_H_ENV, "")
                  or DEFAULT_RAW_GZIP_AFTER_H)
    except ValueError:
        return DEFAULT_RAW_GZIP_AFTER_H
    return max(1.0, v)               # never the part of the last hour


def part_hour(path: Path) -> Optional[datetime]:
    """UTC start of the hour (or day) a tape part covers, from its name."""
    stem = path.name.split(".", 1)[0][len("pmus_ws_"):]
    for fmt in ("%Y%m%d_%H", "%Y%m%d"):
        try:
            return datetime.strptime(stem, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def gzip_candidates(root: Path, now: Optional[datetime] = None,
                    after_hours: Optional[float] = None) -> list:
    """Plain HOURLY parts that closed at least `after_hours` ago, oldest
    first. Never the part being written; never a legacy daily file (its
    name does not say when it closed)."""
    now = now or datetime.now(timezone.utc)
    after = raw_gzip_after_hours() if after_hours is None \
        else max(1.0, float(after_hours))
    current = daily_path(root, now)
    out = []
    for p in tape_parts(root):
        if p.name.endswith(".gz") or p == current or "_" not in \
                p.name[len("pmus_ws_"):]:
            continue
        start = part_hour(p)
        if start is None:
            continue
        if (now - start).total_seconds() >= (after + 1.0) * 3600.0:
            out.append(p)
    return out


def _sha256_stream(fh) -> str:
    import hashlib
    h = hashlib.sha256()
    for block in iter(lambda: fh.read(1 << 20), b""):
        h.update(block)
    return h.hexdigest()


def gzip_part(path: Path, level: int = 6) -> dict:
    """gzip one closed part and VERIFY before unlinking the source: the
    source goes only when the archive decompresses to the same sha256
    (the rule of src/l5_state_retention.compress). Any failure leaves the
    source in place and removes the partial archive. Never raises."""
    import gzip
    gz = path.with_name(path.name + ".gz")
    tmp = path.with_name(path.name + ".gz.tmp")
    try:
        st = path.stat()
        with path.open("rb") as fin:
            src_sha = _sha256_stream(fin)
        with path.open("rb") as fin, gzip.open(tmp, "wb",
                                               compresslevel=level) as fout:
            shutil.copyfileobj(fin, fout, 1 << 20)
        with gzip.open(tmp, "rb") as back:
            if _sha256_stream(back) != src_sha:
                raise OSError("archive does not match source")
        if path.stat().st_size != st.st_size:
            raise OSError("source changed while compressing")
        after = tmp.stat().st_size
        os.utime(tmp, (st.st_atime, st.st_mtime))   # readers filter by age
        tmp.replace(gz)
        path.unlink()
        return {"ok": True, "part": path.name, "bytes_before": st.st_size,
                "bytes_after": after, "sha256": src_sha}
    except Exception as exc:                      # noqa: BLE001
        try:
            tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "part": path.name,
                "err": f"{type(exc).__name__}:{str(exc)[:120]}"}


def compress_closed_parts(root: Path, now: Optional[datetime] = None,
                          max_parts: int = 1) -> list:
    """Compress up to `max_parts` eligible parts (oldest first). Blocking:
    call it on a thread (start_gzip_worker)."""
    done = []
    for p in gzip_candidates(root, now)[:max(0, int(max_parts))]:
        GZIP_BUSY.add(p.name)
        try:
            res = gzip_part(p)
        finally:
            GZIP_BUSY.discard(p.name)
        if res["ok"]:
            GZIP_STATS["compressed"] += 1
            GZIP_STATS["bytes_before"] += res["bytes_before"]
            GZIP_STATS["bytes_after"] += res["bytes_after"]
        else:
            GZIP_STATS["errors"] += 1
            GZIP_STATS["last_error"] = res["err"]
        done.append(res)
    return done


def start_gzip_worker(root: Path) -> bool:
    """One part per call on a daemon thread; a no-op while one is running,
    when the flag is off or when nothing is eligible. The event loop and
    the tape writer never wait for it."""
    if not raw_gzip() or GZIP_STATS["running"]:
        return False
    try:
        if not gzip_candidates(root):
            return False
    except Exception:                             # noqa: BLE001
        return False
    GZIP_STATS["running"] = True

    def _work() -> None:
        try:
            for res in compress_closed_parts(root, max_parts=1):
                print("PMUS_WS_STATUS " + json.dumps(
                    {"raw_gzip": {**res, "totals": {
                        k: GZIP_STATS[k] for k in
                        ("compressed", "bytes_before", "bytes_after",
                         "errors")}}},
                    separators=(",", ":"), default=str), flush=True)
        except Exception as exc:                  # noqa: BLE001
            GZIP_STATS["errors"] += 1
            GZIP_STATS["last_error"] = f"{type(exc).__name__}:{str(exc)[:120]}"
        finally:
            GZIP_STATS["running"] = False
    threading.Thread(target=_work, name="pmus-raw-gzip", daemon=True).start()
    return True


def append(root: Path, row: Mapping[str, Any]) -> bool:
    """Append one tape row. Fail-SOFT: on a full volume (ENOSPC) the
    sweep runs once and the write is retried; a second failure is
    counted and alarmed (PMUS_WS_ALARM tape_write_failed, at most once a
    minute) instead of crashing the recorder -- the probe reads the
    status document, and a crash-looping recorder starves it."""
    path = daily_path(root)
    line = json.dumps(row, separators=(",", ":"), default=str) + "\n"
    for attempt in (0, 1):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as sink:
                sink.write(line)
            return True
        except OSError as exc:
            if attempt == 0:
                sw = sweep_raw_tapes(root)
                if sw["deleted"]:
                    print("PMUS_WS_STATUS " + json.dumps(
                        {"raw_retention": {**sw, "trigger": "write_error",
                                           "err": f"{type(exc).__name__}:{str(exc)[:80]}"}},
                        separators=(",", ":"), default=str), flush=True)
                continue
            TAPE_WRITE_ERRORS["n"] += 1
            now = time.time()
            if now - TAPE_WRITE_ERRORS["last_alarm"] >= 60.0:
                TAPE_WRITE_ERRORS["last_alarm"] = now
                print("PMUS_WS_ALARM " + json.dumps(
                    {"kind": "tape_write_failed", "errors": TAPE_WRITE_ERRORS["n"],
                     "err": f"{type(exc).__name__}:{str(exc)[:120]}",
                     "part": path.name,
                     "labels": "tape row dropped; stream/status unaffected; logging only"},
                    separators=(",", ":"), default=str), flush=True)
    return False


# The status document the spring probe's admission guard reads
# (PMUS_SPRING_EVIDENCE_STATUS_PATH). The recorder has always PRINTED its
# status; printing it only to logs meant the payload had to be copied by
# hand into an env var inside its own 120s freshness bound. Persisting it
# costs one small write per status tick and removes the copy.
STATUS_DOC_NAME = "pmus_ws_status.jsonl"
STATUS_DOC_KEEP = 64          # newest N documents; this is a handoff, not a tape


def status_doc_path(root: Path) -> Path:
    return root / "status" / STATUS_DOC_NAME


def write_status_doc(root: Path, status: Mapping[str, Any]) -> None:
    """Persist the newest status atomically, keeping a short tail.

    Never raises: a handoff-file problem must not cost the connection or
    the tape, exactly like the status print it accompanies.
    """
    try:
        path = status_doc_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(status, separators=(",", ":"), default=str)
        prev: list = []
        if path.exists():
            prev = path.read_text(encoding="utf-8").splitlines()[
                -(STATUS_DOC_KEEP - 1):]
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join([*prev, line]) + "\n", encoding="utf-8")
        tmp.replace(path)       # readers never see a half-written document
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Per-market authenticated trade tail for the PMUS passive L5 surface.
# OFF by default; GET-only; same recorder process/port; no order capability.
TRADES_HTTP_PATH = "/trades"
TRADES_ENV = "PMUS_WS_TRADES_HTTP"
TRADES_PER_MARKET = 200
_LIVE_TRADES: dict[str, Any] = {"line": None, "utc": None, "n": 0}


def trades_http_enabled() -> bool:
    """OFF unless explicitly turned on."""
    return str(os.getenv(TRADES_ENV, "")).strip().lower() in (
        "1", "true", "yes", "on")


def trades_payload(state: Mapping[str, Any], now: float) -> dict:
    """Per-market trade tail: {t, px, qty, dir}, newest last."""
    markets: dict = {}
    for slug, s in (state or {}).items():
        raw = list((s or {}).get("trades") or [])
        markets[slug] = {
            "trades": [{"t": t.get("t"), "px": t.get("px"),
                        "qty": t.get("qty"), "dir": t.get("dir")}
                       for t in raw[-TRADES_PER_MARKET:]],
            "ring_full": len(raw) >= 500,
            "bad_trade_rows": (s or {}).get("bad_trade_rows", 0),
        }
    return {"t": datetime.now(timezone.utc).isoformat(), "now": now,
            "markets": markets,
            "labels": ("AUTHENTICATED trade tape, read-only. ring_full means "
                       "older trades in an interval may have been dropped, so "
                       "an empty result no longer means nobody traded.")}


def publish_live_trades(state: Mapping[str, Any], now: float) -> None:
    """Publish the newest trade tail for the HTTP handler. Never raises."""
    if not trades_http_enabled():
        return
    try:
        line = json.dumps(trades_payload(state, now),
                          separators=(",", ":"), default=str)
        _LIVE_TRADES["line"] = (line + "\n").encode("utf-8")
        _LIVE_TRADES["utc"] = datetime.now(timezone.utc).isoformat()
        _LIVE_TRADES["n"] = int(_LIVE_TRADES.get("n") or 0) + 1
    except Exception:
        pass


#: Bounded INCREMENTAL emission of authenticated trade rows to the existing
#: log stream. OFF by default; the value is the per-market cap per emission.
#:
#: WHY THE LOG AND NOT THE /trades ENDPOINT. The rows are already held in this
#: process and the analysis only needs to READ them. Serving them over HTTP
#: means a port, a route and -- to be reachable from outside Railway's private
#: network -- a public domain, which is a new access-control surface for data
#: that the existing log stream can carry with no surface at all. The narrowest
#: safe method is the one that adds nothing.
#:
#: INCREMENTAL, so the log is a TAPE and not a repeated snapshot. Each emission
#: carries only rows not already emitted, keyed on the row's own identity, so a
#: consumer can concatenate emissions without deduplicating and without holes.
TRADES_LOG_ENV = "PMUS_WS_TRADES_LOG"
_TRADES_LOG_SEEN: dict = {}


def trades_log_cap() -> int:
    """0 (off) unless set to a positive integer."""
    try:
        v = int(str(os.getenv(TRADES_LOG_ENV, "")).strip() or "0")
    except ValueError:
        return 0
    return max(0, min(v, TRADES_LOG_CAP_MAX))


#: Ceiling for PMUS_WS_TRADES_LOG. 500 is the per-market trade buffer
#: (`del s["trades"][:-500]`), so a larger emission cap could carry nothing more.
#: The configured VALUE still decides behaviour; raising this ceiling changes
#: nothing unless the variable is raised above 200.
TRADES_LOG_CAP_MAX = 500

#: Markets per PMUS_TRADE_ROWS document. 0 (default) keeps the historical
#: single document per emission. A positive value splits the emission into
#: self-contained documents of that many markets each, so a larger cap cannot
#: produce one oversized line that the log platform truncates.
TRADES_LOG_MARKETS_PER_DOC_ENV = "PMUS_WS_TRADES_LOG_MARKETS_PER_DOC"


def trades_log_markets_per_doc() -> int:
    """0 (single document) unless set to a positive integer; bounded at 64."""
    try:
        v = int(str(os.getenv(TRADES_LOG_MARKETS_PER_DOC_ENV, "")).strip()
                or "0")
    except ValueError:
        return 0
    return max(0, min(v, 64))


def _trade_row_key(slug: str, t: Mapping[str, Any]) -> str:
    return "|".join((slug, str(t.get("t")), str(t.get("px")),
                     str(t.get("qty")), str(t.get("trade_time")),
                     str(t.get("dir"))))


def emit_new_trades(state: Mapping[str, Any]) -> Optional[dict]:
    """Print rows first seen since the last emission. Never raises.

    Read-only by construction: it formats data this process already holds and
    sends it to stdout. It opens no socket, serves no request and cannot reach
    an order path.
    """
    cap = trades_log_cap()
    if not cap:
        return None
    out = {}
    total = 0
    for slug, s in (state or {}).items():
        rows = list((s or {}).get("trades") or [])
        fresh = []
        seen = _TRADES_LOG_SEEN.setdefault(slug, set())
        for t in rows:
            k = _trade_row_key(slug, t)
            if k in seen:
                continue
            seen.add(k)
            fresh.append({"t": t.get("t"), "px": t.get("px"),
                          "qty": t.get("qty"),
                          "trade_time": t.get("trade_time"),
                          "bid_at_trade": t.get("bid_at_trade"),
                          "ask_at_trade": t.get("ask_at_trade"),
                          "dir": t.get("dir")})
        if len(seen) > 4000:                      # bounded memory
            _TRADES_LOG_SEEN[slug] = set(list(seen)[-2000:])
        if fresh:
            out[slug] = fresh[-cap:]
            total += len(out[slug])
    if not out:
        return None
    doc = {"t": datetime.now(timezone.utc).isoformat(),
           "kind": "authenticated_trade_rows",
           "markets": out, "rows": total, "cap_per_market": cap,
           "schema": "t=receipt epoch, px=trade price, qty=size, "
                     "trade_time=venue time, bid_at_trade/ask_at_trade="
                     "AUTHENTICATED top of book at the instant of the trade, "
                     "dir=taker direction from _trade_direction "
                     "(buy|sell|unknown)",
           "labels": "AUTHENTICATED read-only trade tape. Not a fill of ours; "
                     "queue position is not implied."}
    try:
        per_doc = trades_log_markets_per_doc()
        if not per_doc:
            print("PMUS_TRADE_ROWS " + json.dumps(
                doc, separators=(",", ":"), default=str), flush=True)
        else:
            slugs = list(out)
            for i in range(0, len(slugs), per_doc):
                part = {s: out[s] for s in slugs[i:i + per_doc]}
                print("PMUS_TRADE_ROWS " + json.dumps(
                    {**doc, "markets": part,
                     "rows": sum(len(v) for v in part.values())},
                    separators=(",", ":"), default=str), flush=True)
    except Exception:                                    # noqa: BLE001
        return None
    return doc


#: Bounded INCREMENTAL emission of AUTHENTICATED BOOK state to the log.
#:
#: WHY THIS EXISTS. The L5 observer reads the PUBLIC gateway, which exposes a
#: BTC15m market only PARTWAY INTO its own window: probed at 21:36Z the LIVE
#: 21:30 window returned HTTP 404 while 21:15 had shown a deep book at 21:28Z,
#: thirteen minutes into itself. The authenticated stream sees the same market
#: trading from +6.8s. So the observer was STRUCTURALLY blind exactly while L5
#: opens his sequence, and NO_BOOK was being recorded as venue illiquidity
#: when it was our own blindness.
#:
#: This process already holds the authenticated book. It formats what it holds
#: and writes it to stdout -- no socket, no route, no credential, no new
#: access surface, and no order path. OFF by default; the value is the cap of
#: snapshots per market per emission.
#:
#: NOTHING IS FABRICATED. Each row is a book state the venue actually sent,
#: stamped with OUR receipt time. No BBO is derived from trades, no price is
#: interpolated and no gap is backfilled. A market with no usable book emits
#: its STATUS, not a guessed price.
BOOK_LOG_ENV = "PMUS_WS_BOOK_LOG"

#: comma-separated substrings; a market is emitted only if its slug contains
#: one of them. Empty means every watched market, which is what the first
#: deployment did -- and the platform TRUNCATED the result at 81920 bytes,
#: splitting one document across several log entries and leaving every
#: fragment unparseable. A tape that cannot be parsed is not evidence, so the
#: study names the series it wants and the sports slate stays out of it.
BOOK_LOG_MARKETS_ENV = "PMUS_WS_BOOK_LOG_MARKETS"

#: hard ceiling on markets per PRINTED document, so no single log line can
#: approach the platform's limit again even with no filter set. Emissions are
#: split across several documents, each self-contained and independently
#: parseable, rather than one oversized line.
BOOK_LOG_MARKETS_PER_DOC = 8
#: Optional LOWER markets-per-document for PMUS_BOOK_ROWS. Unset/unreadable
#: -> 8 (unchanged). Bounded to [1, 8]: it can only make lines smaller.
BOOK_LOG_MARKETS_PER_DOC_ENV = "PMUS_WS_BOOK_LOG_MARKETS_PER_DOC"


def book_log_markets_per_doc() -> int:
    try:
        v = int(str(os.getenv(BOOK_LOG_MARKETS_PER_DOC_ENV, "")).strip()
                or "0")
    except ValueError:
        return BOOK_LOG_MARKETS_PER_DOC
    if v <= 0:
        return BOOK_LOG_MARKETS_PER_DOC
    return min(v, BOOK_LOG_MARKETS_PER_DOC)

_BOOK_LOG_SEEN: dict = {}

#: a snapshot older than this at emission is reported STALE rather than fresh
BOOK_STALE_S = 15.0


def book_log_cap() -> int:
    """0 (off) unless set to a positive integer."""
    try:
        v = int(str(os.getenv(BOOK_LOG_ENV, "")).strip() or "0")
    except ValueError:
        return 0
    return max(0, min(v, 400))


def book_log_markets() -> list:
    """Substrings a market slug must contain to be emitted; [] means all."""
    raw = str(os.getenv(BOOK_LOG_MARKETS_ENV, "") or "")
    return [p.strip() for p in raw.split(",") if p.strip()]


def book_log_wanted(slug: str, wanted: list) -> bool:
    return (not wanted) or any(w in str(slug) for w in wanted)


def book_status(snap: Mapping[str, Any], now: float,
                connected: bool = True) -> str:
    """Explicit state. Absence is always named, never implied by a null."""
    if not connected:
        return "DISCONNECTED"
    bid, ask = snap.get("bid"), snap.get("ask")
    if bid is None and ask is None:
        return "NO_BOOK"
    if bid is None or ask is None:
        return "ONE_SIDED"
    t = snap.get("t")
    if t is not None and (now - float(t)) > BOOK_STALE_S:
        return "STALE"
    return "OK"


#: THE LADDER TAPE. `ladder_history` is captured for the markets
#: PMUS_WS_LADDER_ROLLING selects, but nothing ever printed it, so the depth
#: at the level our maker intents would JOIN was recorded and unreadable:
#: emit_new_books carries top-of-book only, the status document carries
#: ladder_release only, and the service has no domain. This prints it, using
#: the same incremental-tape discipline as emit_new_books so a consumer can
#: concatenate emissions without deduplicating and without holes.
#:
#: BOUNDED THREE WAYS, because a 16-rung ladder at ~1 snapshot/second would
#: otherwise dwarf every other line: rungs per side (LADDER_LOG_RUNGS),
#: snapshots per emission (LADDER_LOG_CAP) and markets per document. It adds
#: no capture, no subscription and no state -- it only reads what is already
#: there.
LADDER_LOG_RUNGS = 4
LADDER_LOG_CAP = 40
#: Optional override of LADDER_LOG_CAP (snapshots per market per emission).
#: Unset or unreadable -> 40, exactly the historical behaviour. Bounded to
#: [1, LADDER_LOG_CAP_MAX] so no value can make the tape unbounded. Measured
#: 2026-12-08 on BTC 5m/15m: ~45 book states per market per 5 s emission
#: (p99 61, max ~160), so 40 drops ~13% of states; 80 drops ~0.2%.
LADDER_LOG_CAP_ENV = "PMUS_WS_LADDER_LOG_CAP"
LADDER_LOG_CAP_MAX = 400
LADDER_LOG_MARKETS_PER_DOC = 2
_LADDER_LOG_SEEN: dict = {}


def ladder_log_cap() -> int:
    """LADDER_LOG_CAP unless PMUS_WS_LADDER_LOG_CAP is a positive integer."""
    try:
        v = int(str(os.getenv(LADDER_LOG_CAP_ENV, "")).strip() or "0")
    except ValueError:
        return LADDER_LOG_CAP
    if v <= 0:
        return LADDER_LOG_CAP
    return min(v, LADDER_LOG_CAP_MAX)


def emit_new_ladders(state: Mapping[str, Any], *, connected: bool = True,
                     now: Optional[float] = None) -> Optional[dict]:
    """Print ladder snapshots first seen since the last emission.

    Selection is EXACTLY `ladder_markets()`: a market that is not retaining a
    ladder is not emitted, so this can never widen what is captured. Never
    raises, for the same reason emit_new_books does not: an evidence
    convenience must not be able to stop the capture it observes.
    """
    try:
        keep = ladder_markets(now)
        if not keep:
            return None
        cap = ladder_log_cap()
        now = time.time() if now is None else now
        out: dict = {}
        total = 0
        for slug, s in (state or {}).items():
            if slug not in keep or not isinstance(s, Mapping):
                continue
            hist = list((s or {}).get("ladder_history") or [])
            if not hist:
                continue
            seen = _LADDER_LOG_SEEN.setdefault(slug, set())
            fresh = []
            for h in hist:
                ts = h.get("t")
                if ts is None or ts in seen:
                    continue
                seen.add(ts)
                bids = list(h.get("bids") or [])[:LADDER_LOG_RUNGS]
                asks = list(h.get("asks") or [])[:LADDER_LOG_RUNGS]
                # the touch, named explicitly, so a consumer never has to
                # infer which rung was best from ordering alone
                fresh.append({
                    "t": ts,
                    "bid": (bids[0][0] if bids else None),
                    "ask": (asks[0][0] if asks else None),
                    "bids": bids, "asks": asks,
                    "rungs_cap": h.get("rungs_cap"),
                    "status": book_status(
                        {"bid": (bids[0][0] if bids else None),
                         "ask": (asks[0][0] if asks else None),
                         "t": ts}, now, connected),
                })
            if len(seen) > 4000:
                _LADDER_LOG_SEEN[slug] = set(list(seen)[-2000:])
            if fresh:
                out[slug] = fresh[-cap:]
                total += len(out[slug])
        if not out:
            return None

        def document(markets: dict) -> dict:
            return {
                "t": datetime.now(timezone.utc).isoformat(),
                "kind": "authenticated_ladder_rows",
                "markets": markets,
                "rows": sum(len(v) for v in markets.values()),
                "rungs_per_side": LADDER_LOG_RUNGS,
                "cap_per_market": cap,
                "connected": connected,
                "schema": ("t=OUR receipt epoch for that book state; bids/asks"
                           "=[[price, quantity], ...] best-first, AUTHENTICATED"
                           " as the venue served them, truncated to "
                           "rungs_per_side; bid/ask repeat rung 0 for "
                           "convenience; status=OK|STALE|ONE_SIDED|NO_BOOK|"
                           "DISCONNECTED"),
                "labels": ("AUTHENTICATED read-only ladder tape. DEPTH IS NOT "
                           "A FILL: these rungs say what was resting ahead of "
                           "a joiner at that price, not that any order of ours "
                           "executed. Nothing here is derived, interpolated or "
                           "backfilled, and the same marketSlug keys the book "
                           "and trade tapes."),
            }

        slugs = list(out)
        for i in range(0, len(slugs), LADDER_LOG_MARKETS_PER_DOC):
            chunk = {s: out[s] for s in slugs[i:i + LADDER_LOG_MARKETS_PER_DOC]}
            print("PMUS_LADDER_ROWS " + json.dumps(
                document(chunk), separators=(",", ":"), default=str),
                flush=True)
        doc = document(out)
        doc["rows"] = total
        return doc
    except Exception:                                    # noqa: BLE001
        return None


def emit_new_books(state: Mapping[str, Any], *, connected: bool = True,
                   now: Optional[float] = None) -> Optional[dict]:
    """Print authenticated book snapshots first seen since the last emission.

    INCREMENTAL, so the log is a TAPE and not a repeated snapshot: each
    emission carries only history entries not already emitted, keyed on their
    own receipt timestamp, so a consumer can concatenate emissions without
    deduplicating and without holes. Never raises: an evidence convenience
    must not be able to stop the capture it observes.
    """
    cap = book_log_cap()
    if not cap:
        return None
    now = time.time() if now is None else now
    out: dict = {}
    total = 0
    wanted = book_log_markets()
    try:
        for slug, s in (state or {}).items():
            if not book_log_wanted(slug, wanted):
                continue
            hist = list((s or {}).get("bbo_history") or [])
            if not hist:
                continue
            seen = _BOOK_LOG_SEEN.setdefault(slug, set())
            fresh = []
            for h in hist:
                k = str(h.get("t"))
                if k in seen:
                    continue
                seen.add(k)
                fresh.append({
                    # every field comes from THIS history entry. Reading depth
                    # from the live snapshot `s` would backdate present depth
                    # onto a past book state. A state captured before the
                    # ask_qty field existed reports null depth, which the
                    # faithful rule refuses as NO_DEPTH -- it never guesses.
                    "t": h.get("t"),
                    "bid": h.get("bid"), "ask": h.get("ask"),
                    "bid_qty": h.get("bid_qty"), "ask_qty": h.get("ask_qty"),
                    "ask_book_missing": h.get("ask_book_missing"),
                    "status": book_status(
                        {"bid": h.get("bid"), "ask": h.get("ask"),
                         "t": h.get("t")}, now, connected),
                })
            if len(seen) > 4000:
                _BOOK_LOG_SEEN[slug] = set(list(seen)[-2000:])
            if fresh:
                out[slug] = fresh[-cap:]
                total += len(out[slug])
        if not out:
            return None

        def document(markets: dict) -> dict:
            return {
                "t": datetime.now(timezone.utc).isoformat(),
                "kind": "authenticated_book_rows",
                "markets": markets,
                "rows": sum(len(v) for v in markets.values()),
                "cap_per_market": cap,
                "connected": connected,
                "identity": {slug: {"marketSlug": slug,
                                    "book_updates": (state.get(slug) or {}).get(
                                        "book_updates"),
                                    "ws_trades": len((state.get(slug) or {}).get(
                                        "trades") or [])}
                             for slug in markets},
                "schema": ("t=OUR receipt epoch for that book state; bid/ask="
                           "AUTHENTICATED top of book as the venue sent it; "
                           "bid_qty/ask_qty=displayed depth AT THAT STATE, "
                           "null when the venue had not served that side; "
                           "status=OK|STALE|ONE_SIDED|NO_BOOK|DISCONNECTED"),
                "labels": ("AUTHENTICATED read-only book tape. Nothing is "
                           "derived from trades, interpolated or backfilled. "
                           "The same marketSlug keys the trade tape, so book "
                           "and trades resolve to ONE market identity."),
            }

        # SPLIT across several self-contained documents. One oversized line is
        # truncated by the log platform and every fragment of it is
        # unparseable, which loses the whole emission; several smaller lines
        # lose nothing.
        slugs = list(out)
        _per = book_log_markets_per_doc()
        for i in range(0, len(slugs), _per):
            chunk = {s: out[s] for s in slugs[i:i + _per]}
            print("PMUS_BOOK_ROWS " + json.dumps(
                document(chunk), separators=(",", ":"), default=str),
                flush=True)
        doc = document(out)
        doc["rows"] = total
        return doc
    except Exception:                                    # noqa: BLE001
        return None


def live_trades_bytes() -> Optional[bytes]:
    """Newest published trade tail, or None when unset/disabled."""
    if not trades_http_enabled():
        return None
    v = _LIVE_TRADES.get("line")
    return v if isinstance(v, (bytes, bytearray)) else None


# ---------------------------------------------------------------------------
# RECORDER FRESHNESS (BTC5m lane recorder gate, issue #251, 2026-12-09).
#
# GET-only, OFF by default (PMUS_WS_FRESHNESS_HTTP=ON), on the existing
# status port (Railway private network; the service has no public domain).
# Exposes ONLY slugs, timestamps, ages and counts -- no order, account,
# price-level, inventory or credential data.
#
# SOURCE OF TRUTH: an in-memory per-market record updated by the recording
# loop right AFTER each tape write of a frame carrying that market's book,
# with the write's outcome. No snapshot cache, no disk scan, no network read.
# Ages are computed at REQUEST time from the server clock. All access is
# under one lock; the handler reads a copy.
#
# CONTRACT (what src/l5_btc5m_recorder_gate.py, e5f637c6, parses):
#   GET /freshness[?market=<slug>]
#   200 {"markets": {slug: [{"t": <epoch of last ladder row>}]},
#        "forced_window_subscribe": [slugs],
#        "now", "connected": true, "per_market": {slug: {...}}}
#   A slug is in "markets" only when it has ladder rows AND its last book
#   write succeeded; in "forced_window_subscribe" only when it is subscribed
#   AND fresh (successful book write within FRESHNESS_BOOK_HORIZON_S).
#   per_market[slug]: market, subscribed, fresh, why, last_book_t,
#   last_book_age_s, last_ladder_t, last_ladder_age_s, ladder_rows,
#   book_updates, last_trade_age_s, trade_rows, write_ok, write_failures.
#
# FAIL CLOSED: disconnected or any internal error -> 503 (client: FETCH_FAILED);
# unknown / no book yet / failed last write -> absent (MARKET_NOT_ON_TAPE);
# old timestamps are served as-is (TAPE_STALE) and per_market.fresh=false.
#
# AUTH: if L5_RECORDER_FRESHNESS_TOKEN is set, a constant-time
# "Authorization: Bearer <token>" is REQUIRED (401 otherwise).
FRESHNESS_HTTP_PATH = "/freshness"
FRESHNESS_ENV = "PMUS_WS_FRESHNESS_HTTP"
FRESHNESS_TOKEN_ENV = "L5_RECORDER_FRESHNESS_TOKEN"
FRESHNESS_BOOK_HORIZON_S = 120.0


def freshness_http_enabled() -> bool:
    return str(os.getenv(FRESHNESS_ENV, "")).strip().lower() in (
        "1", "true", "yes", "on")


def freshness_authorized(header: Any) -> bool:
    """True when no token is configured; else constant-time bearer check."""
    import hmac
    tok = str(os.getenv(FRESHNESS_TOKEN_ENV) or "").strip()
    if not tok:
        return True
    got = str(header or "")
    if not got.startswith("Bearer "):
        return False
    return hmac.compare_digest(got[len("Bearer "):], tok)


class FreshnessTracker:
    """Per-market recording freshness. Thread-safe; O(markets) memory."""

    def __init__(self, clock: Callable[[], float] = time.time):
        import threading
        self._lock = threading.Lock()
        self.clock = clock
        self._connected = False
        self._subscribed: frozenset = frozenset()
        self._m: dict = {}

    def set_connected(self, connected: bool) -> None:
        with self._lock:
            self._connected = bool(connected)

    def set_subscribed(self, slugs: Any) -> None:
        with self._lock:
            self._subscribed = frozenset(str(x) for x in (slugs or []))

    def _rec(self, slug: str) -> dict:
        return self._m.setdefault(slug, {
            "last_book_t": None, "last_ladder_t": None, "ladder_rows": 0,
            "book_updates": 0, "last_trade_t": None, "trade_rows": 0,
            "write_ok": None, "write_failures": 0})

    def note_frame(self, msg: Any, write_ok: bool,
                   state: Optional[Mapping[str, Any]] = None) -> None:
        """Call AFTER the tape write of `msg`, with its outcome. Never raises."""
        try:
            evs: list = []
            _walk_market_events(msg, evs)
            if not evs:
                return
            now = self.clock()
            with self._lock:
                for ev in evs:
                    slug = str(ev.get("slug"))
                    r = self._rec(slug)
                    if not write_ok:
                        r["write_ok"] = False
                        r["write_failures"] += 1
                        continue
                    r["write_ok"] = True
                    if ev.get("kind") == "book":
                        r["last_book_t"] = now
                        r["book_updates"] += 1
                        hist = ((state or {}).get(slug) or {}).get(
                            "ladder_history") or []
                        if hist and isinstance(hist[-1], Mapping) and \
                                isinstance(hist[-1].get("t"), (int, float)):
                            r["last_ladder_t"] = hist[-1]["t"]
                            r["ladder_rows"] = len(hist)
                    else:
                        r["last_trade_t"] = now
                        r["trade_rows"] += 1
        except Exception:                                # noqa: BLE001
            pass

    def view(self) -> dict:
        with self._lock:
            return {"connected": self._connected,
                    "subscribed": set(self._subscribed),
                    "per_market": {k: dict(v) for k, v in self._m.items()}}


FRESHNESS = FreshnessTracker()


def _age(now: float, t: Any) -> Optional[float]:
    return round(now - float(t), 1) if isinstance(t, (int, float)) else None


def freshness_response(view: Any, now: float,
                       market: Optional[str] = None,
                       horizon_s: float = FRESHNESS_BOOK_HORIZON_S) -> tuple:
    """(http_status, body dict). Fail closed on every doubtful input."""
    base = {"now": now, "kind": "recorder_freshness",
            "labels": "read-only freshness; timestamps and counts only"}
    if not isinstance(view, Mapping):
        return 503, {**base, "fresh": False, "why": "NO_TRACKER"}
    if not view.get("connected"):
        return 503, {**base, "fresh": False, "why": "RECORDER_NOT_CONNECTED"}
    per = dict(view.get("per_market") or {})
    subs = set(view.get("subscribed") or ())
    slugs = set(per) | subs
    if market is not None:
        slugs = {market} & slugs
    markets: dict = {}
    forced: list = []
    diag: dict = {}
    for slug in sorted(slugs):
        m = per.get(slug) or {}
        bt, lt = m.get("last_book_t"), m.get("last_ladder_t")
        bage = _age(now, bt)
        sub = slug in subs
        if m.get("write_ok") is False:
            why = "WRITE_FAILED"
        elif bt is None:
            why = "NO_BOOK"
        elif bage is None or bage > horizon_s or bage < -5.0:
            why = "BOOK_STALE"
        elif not sub:
            why = "NOT_SUBSCRIBED"
        else:
            why = None
        if m.get("write_ok") is not False and isinstance(lt, (int, float)):
            markets[slug] = [{"t": lt}]
        if why is None:
            forced.append(slug)
        diag[slug] = {
            "market": slug, "subscribed": sub, "fresh": why is None,
            "why": why, "last_book_t": bt, "last_book_age_s": bage,
            "last_ladder_t": lt, "last_ladder_age_s": _age(now, lt),
            "ladder_rows": int(m.get("ladder_rows") or 0),
            "book_updates": int(m.get("book_updates") or 0),
            "last_trade_age_s": _age(now, m.get("last_trade_t")),
            "trade_rows": int(m.get("trade_rows") or 0),
            "write_ok": m.get("write_ok"),
            "write_failures": int(m.get("write_failures") or 0)}
    return 200, {**base, "connected": True, "markets": markets,
                 "forced_window_subscribe": forced, "per_market": diag}


def freshness_http(path_qs: str, auth_header: Any,
                   tracker: Optional[FreshnessTracker] = None) -> tuple:
    """(status, body bytes or None) for the handler. Never raises."""
    try:
        if not freshness_http_enabled():
            return 404, None
        if not freshness_authorized(auth_header):
            return 401, None
        import urllib.parse as _up
        q = _up.parse_qs((path_qs.split("?", 1) + [""])[1])
        mk = (q.get("market") or [None])[0]
        mk = str(mk).strip() if mk else None
        tr = FRESHNESS if tracker is None else tracker
        code, body = freshness_response(tr.view(), tr.clock(), mk)
    except Exception as exc:                             # noqa: BLE001
        code, body = 503, {"fresh": False, "why": "INTERNAL_ERROR:%s"
                           % type(exc).__name__}
    return code, json.dumps(body, separators=(",", ":"),
                            default=str).encode()

# Read-only status handoff over Railway's private network. The spring
# probe and the recorder sit on different volumes, so the status document
# cannot be shared as a file; this serves the SAME document the recorder
# already writes, byte for byte. GET only, no state, no credentials, no
# order path. "0" disables it.
STATUS_PORT_ENV = "PMUS_WS_STATUS_PORT"
DEFAULT_STATUS_PORT = 8080
STATUS_HTTP_PATHS = ("/status", "/status/pmus_ws_status.jsonl")
# OWNER (maximize legitimate evidence turnover): the recorder runs the
# read-only multi-market L5 shadow over EVERY subscribed market and serves
# its report beside the status document. "0" disables the shadow.
SHADOW_HTTP_PATH = "/l5_shadow"
#: set once the recorder is running; None before that
LIVE_MSTATE: Optional[dict] = None

SHADOW_ENV = "PMUS_L5_MULTI_SHADOW"
SHADOW_TICK_S = 1.0
SHADOW_MARKET_STATE_OF = None     # enrichment may install a cache reader


def shadow_report_path(root: Path) -> Path:
    from src import pmus_l5_multi_shadow as ms
    return root / "l5_shadow" / ms.REPORT_FILE


def start_multi_shadow(root: Path):
    """The multi-market shadow, or None when disabled / unavailable. A
    shadow failure can never block the recorder."""
    if os.getenv(SHADOW_ENV, "1").strip() == "0":
        return None
    try:
        from src import pmus_l5_multi_shadow as ms
        sh = ms.MultiShadow(root / "l5_shadow",
                            market_state_of=SHADOW_MARKET_STATE_OF)
        print("PMUS_L5_SHADOW " + json.dumps(
            {"kind": "shadow_start", "restore": sh.restore, "model_sha": sh.model_sha,
             "code_sha": ms.CODE_SHA, "lookup_version": ms.LOOKUP_VERSION,
             "labels": ms.LABELS}, separators=(",", ":"), default=str), flush=True)
        return sh
    except Exception as exc:                          # noqa: BLE001
        print("PMUS_L5_SHADOW " + json.dumps(
            {"kind": "shadow_unavailable", "err": f"{type(exc).__name__}:{str(exc)[:120]}"}),
            flush=True)
        return None


def shadow_compact(rep: Mapping[str, Any]) -> dict:
    b, e = rep.get("behavioral_layer") or {}, rep.get("executable_layer") or {}
    return {"kind": "shadow_report",
            **{k: rep.get(k) for k in ("markets_shadowed", "markets_with_decisions",
                                       "unique_decisions", "post_fill_decisions",
                                       "theoretical_fills")},
            "funnel": rep.get("funnel"),
            "behavioral": {k: b.get(k) for k in ("scored_decisions", "l1_sampled_vs_l5",
                                                 "off_distribution_rate_pct")},
            "behavioral_post_fill": (b.get("post_fill") or {}).get("complete_freq_gap_pp_sampled"),
            "executable": {k: e.get(k) for k in ("execution_eligible", "eligible_share",
                                                 "refusals_by_reason")},
            "complete_counterfactual": e.get("complete_counterfactual"),
            "lookup_provenance": rep.get("lookup_provenance")}


def status_port() -> int:
    raw = os.getenv(STATUS_PORT_ENV, "").strip() or os.getenv(
        "PORT", "").strip() or str(DEFAULT_STATUS_PORT)
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


#: the bounded shadow-records path. ABSENT unless a token is configured:
#: with no token the handler 404s, so the default deployment serves nothing
#: new at all. The existing status paths carry NO authentication and are
#: protected only by this service having no public domain -- which is a
#: network fact, not a control, and is not good enough for records that
#: carry inventory and cost. This path therefore brings its own.
SHADOW_RECORDS_PATH = "/shadow-policy"
SHADOW_RECORDS_TOKEN_ENV = "L5_SHADOW_POLICY_TOKEN"
SHADOW_RECORDS_MAX_LIMIT = 200


def shadow_records_token() -> str:
    """The bearer token, or empty when the path is disabled."""
    return str(os.getenv(SHADOW_RECORDS_TOKEN_ENV) or "").strip()


def shadow_records_authorized(header: Any) -> bool:
    """Constant-time bearer check. Empty token => never authorized.

    The token is never logged, never echoed and never compared with `==`.
    """
    import hmac
    tok = shadow_records_token()
    if not tok:
        return False
    got = str(header or "")
    prefix = "Bearer "
    if not got.startswith(prefix):
        return False
    return hmac.compare_digest(got[len(prefix):], tok)


def serve_status_doc(root: Path, port: int):
    """Serve the status document read-only on a daemon thread.

    Returns the server (so tests can learn the bound port and shut it
    down) or None when disabled/unbindable. Never raises: a handoff
    failure must not cost the connection or the tape.
    """
    if port <= 0:
        return None
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from src import l5_recorder_calib_export as _export

    doc = status_doc_path(root)
    # With the export enabled, requests get their own threads so a long,
    # paced export never holds /freshness or /status. Off: unchanged.
    _Server: Any = HTTPServer
    if _export.enabled():
        from socketserver import ThreadingMixIn

        class _Threaded(ThreadingMixIn, HTTPServer):
            daemon_threads = True
        _Server = _Threaded

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:     # keep stdout for status
            pass

        def do_GET(self) -> None:                     # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == _export.EXPORT_PATH:
                # read-only calib export; bare 404 (as any unknown path)
                # unless L5_RECORDER_EXPORT_TOKEN is set
                _export.handle(self, root)
                return
            if path == TRADES_HTTP_PATH:
                blob = live_trades_bytes()
                if blob is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)
                return
            if path == FRESHNESS_HTTP_PATH:
                code, blob = freshness_http(
                    self.path, self.headers.get("Authorization"))
                self.send_response(code)
                if code == 401:
                    self.send_header("WWW-Authenticate", "Bearer")
                if blob is not None:
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(blob)))
                    self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if blob is not None:
                    self.wfile.write(blob)
                return
            if path == SHADOW_RECORDS_PATH:
                if not shadow_records_token():
                    self.send_response(404)       # the path does not exist
                    self.end_headers()
                    return
                if not shadow_records_authorized(
                        self.headers.get("Authorization")):
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", "Bearer")
                    self.end_headers()
                    return
                _spl = shadow_policy_log()
                if _spl is None:
                    self.send_response(503)
                    self.end_headers()
                    return
                try:
                    import urllib.parse as _up
                    q = _up.parse_qs(
                        (self.path.split("?", 1) + [""])[1])
                    lim = int((q.get("limit") or ["50"])[0])
                except Exception:
                    lim = 50
                lim = max(1, min(lim, SHADOW_RECORDS_MAX_LIMIT))
                try:
                    blob = json.dumps(_spl.records_view(limit=lim),
                                      separators=(",", ":"),
                                      default=str).encode()
                except Exception:
                    self.send_response(503)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(blob)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(blob)
                return
            if path == SHADOW_HTTP_PATH:
                # the read-only multi-market L5 shadow report (same
                # handoff pattern as the status document)
                src_path = shadow_report_path(root)
            elif path in STATUS_HTTP_PATHS:
                src_path = doc
            else:
                self.send_response(404)
                self.end_headers()
                return
            try:
                body = src_path.read_bytes()
            except OSError:
                self.send_response(503)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    class DualStack(_Server):
        # Railway private networking is IPv6-only; "::" also accepts v4.
        address_family = socket.AF_INET6
        allow_reuse_address = True

        def server_bind(self) -> None:
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6,
                                       socket.IPV6_V6ONLY, 0)
            except (OSError, AttributeError):
                pass
            super().server_bind()

    try:
        try:
            srv = DualStack(("::", port), Handler)
        except OSError:
            srv = _Server(("0.0.0.0", port), Handler)
    except OSError as exc:
        print("PMUS_WS_STATUS " + json.dumps(
            {"status_http": "unbound", "port": port, "err": str(exc)[:80]}),
            flush=True)
        return None
    threading.Thread(target=srv.serve_forever, name="pmus-ws-status-http",
                     daemon=True).start()
    print("PMUS_WS_STATUS " + json.dumps(
        {"status_http": "serving", "port": srv.server_address[1],
         "paths": list(STATUS_HTTP_PATHS), "read_only": True}), flush=True)
    return srv


def heartbeat_file(root: Path, **fields: Any) -> None:
    tmp = root / "heartbeat.tmp"
    root.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps({"t": datetime.now(timezone.utc).isoformat(),
                               "mode": "READ_ONLY_WS_RECORDER", **fields},
                              indent=1))
    os.replace(tmp, root / "heartbeat.json")


def series_slugs(series_slug: str) -> list:
    """The window of a recurring series that is trading NOW, plus the next.

    A recurring 15-minute series creates every window hours ahead and expires
    each one on a hard clock, so "which market is this series right now" is a
    wall-clock question, not a `live=true` flag the venue only sets for
    sports. A static PMUS_WS_MARKETS list cannot express it: each window is
    its own market, so the list goes dead within fifteen minutes -- and
    because explicit discovery returns EARLY, it would take the sports slate
    down with it while it lived.

    Closed windows are excluded. A window whose start is within
    SERIES_LEAD_S is admitted so its first seconds are not lost at rollover.

    Inlined rather than imported: `src/pmus_book_tape.py` is not in this
    image's COPY set, and this needs no dependency the recorder lacks.
    """
    from datetime import datetime, timedelta, timezone
    from src import pmus_sports_collector as col
    now = datetime.now(timezone.utc)
    try:
        sid = None
        off = 0
        while off < 2000 and sid is None:
            d = col.http_get_json("/v1/series?limit=100&offset=%d" % off) or {}
            rows = d.get("series") or []
            if not rows:
                break
            for r in rows:
                if str(r.get("slug")) == series_slug:
                    sid = str(r.get("id"))
                    break
            off += len(rows)
        if sid is None:
            return []
        evs, off = [], 0
        while off < 4000:
            # closed=false: the venue lists a series' events OLDEST first, so
            # without it the 40-page cap was spent on closed windows and never
            # reached today's (measured 2026-12-05: offset 3900 still in early
            # November, universe 0, ~50 wasted GETs per cycle).
            d = col.http_get_json(
                "/v1/events?series_id=%s&closed=false&limit=100&offset=%d"
                % (sid, off)) or {}
            rows = d.get("events") or []
            if not rows:
                break
            evs += rows
            off += len(rows)
            if len(rows) < 100:
                break
    except Exception:                                    # noqa: BLE001
        return []
    live = []
    for e in evs:
        if e.get("closed"):
            continue
        try:
            start = datetime.fromisoformat(
                str(e.get("startTime")).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        live.append((start, e))
    live.sort(key=lambda r: r[0])
    out = []
    for start, e in live:
        if start > now + timedelta(seconds=SERIES_LEAD_S):
            break
        mkts = [m for m in (e.get("markets") or []) if m.get("slug")]
        keep_n = series_near_money().get(series_slug)
        if keep_n is not None:
            keep = set(near_money(mkts, keep_n))
            mkts = [m for m in mkts if str(m["slug"]) in keep]
        for m in mkts:
            out.append(str(m["slug"]))
    return out


# ---- near-money series filter and additive series (both OFF by default) ----
#: PMUS_WS_SERIES_NEAR_MONEY="series:n[,series:n]": for a listed series, keep
#: only the n markets per event whose displayed YES mid is closest to 0.5,
#: read from the event payload's bestBidQuote/bestAskQuote (no extra GET).
#: Unlisted series, and the variable unset, keep every market as before.
SERIES_NEAR_MONEY_ENV = "PMUS_WS_SERIES_NEAR_MONEY"
#: PMUS_WS_ADDON_SERIES="series[,series]": series whose live windows are
#: APPENDED to whatever discovery is configured (full slate, narrow leagues,
#: PMUS_WS_SERIES or explicit markets). Unlike PMUS_WS_SERIES it never
#: replaces sports discovery. Unset = discovery byte-for-byte as before.
ADDON_SERIES_ENV = "PMUS_WS_ADDON_SERIES"


def series_near_money() -> dict:
    out: dict = {}
    for item in str(os.getenv(SERIES_NEAR_MONEY_ENV, "") or "").split(","):
        name, sep, n = item.strip().rpartition(":")
        if not sep or not name.strip():
            continue
        try:
            v = int(n.strip())
        except ValueError:
            continue
        if v >= 0:
            out[name.strip()] = v
    return out


def _quote(x: Any) -> Optional[float]:
    if isinstance(x, dict):
        x = x.get("value")
    if x in (None, ""):
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def near_money(markets: Iterable[Mapping[str, Any]], n: int) -> list:
    """The n slugs of one event whose displayed YES mid is closest to 0.5.
    Same rule as src/pmus_crypto_combo.near_money (dev/l5-crypto-combo-scan
    6609f3c2): a missing bid reads 0, a missing ask reads 1, a market with
    neither is skipped; ties break by slug."""
    scored = []
    for m in markets:
        b, a = _quote(m.get("bestBidQuote")), _quote(m.get("bestAskQuote"))
        if b is None and a is None:
            continue
        mid = ((b if b is not None else 0.0) + (a if a is not None else 1.0)) / 2
        scored.append((round(abs(mid - 0.5), 9), str(m.get("slug") or "")))
    scored.sort()
    return [s for _, s in scored[:max(0, int(n))] if s]


def addon_series() -> list:
    return [s.strip() for s in str(os.getenv(ADDON_SERIES_ENV, "") or "")
            .split(",") if s.strip()]


def _with_addon_series(base: list) -> list:
    """Append the add-on series rows to `base` (deduplicated, base first).
    Identity when PMUS_WS_ADDON_SERIES is unset."""
    names = addon_series()
    if not names:
        return base
    seen = {t["slug"] for t in base}
    out = list(base)
    added = 0
    for name in names:
        for slug in series_slugs(name):
            if slug not in seen:
                seen.add(slug)
                out.append({"slug": slug, "league": None,
                            "why": "addon_series:%s" % name,
                            "event_state": None, "prop": False,
                            "market_meta": {"series": name}})
                added += 1
    DISCOVERY_DIAG["addon_series_markets"] = added
    return out


# ------------- narrow, reward-eligible sports add-on (default OFF) -------------
#
# The recorder runs either the full live slate (league discovery) or a series
# (BTC15m). The add-on records a NAMED set of leagues next to whatever else is
# configured, without pulling in the full slate: every reward-eligible market of
# a live event whose slug head is listed (tennis "atp,wta,itfme,itfwo,utr", table
# tennis "setkameua,setkamemd,...", or e.g. "nba" for reward-eligible props).
# Unset = discovery byte-for-byte as before.
ADDON_LEAGUES_ENV = "PMUS_WS_ADDON_LEAGUES"         # event-slug heads, comma list
ADDON_REWARD_ONLY_ENV = "PMUS_WS_ADDON_REWARD_ONLY"  # default "1"
ADDON_MAX_ENV = "PMUS_WS_ADDON_MAX"                 # default 48 markets
ADDON_REFRESH_ENV = "PMUS_WS_ADDON_REFRESH_S"       # default 300 s
ADDON_DEFAULT_MAX = 48
ADDON_DEFAULT_REFRESH_S = 300.0
ADDON_DETAIL_TTL_S = 1800.0     # an event's market list is near-static
ADDON_MAX_DETAIL_GETS = 40      # per refresh; the rest wait for the next one
ADDON_GET_SPACING_S = 0.5       # <= 2 GET/s while refreshing
ADDON_SYMBOLS_BATCH = 60        # /v1/incentives?symbols= per request
ADDON_CACHE: dict = {"t": None, "rows": [], "diag": {}, "detail": {}}


def addon_leagues() -> list:
    return [x.strip().lower() for x in
            os.getenv(ADDON_LEAGUES_ENV, "").split(",") if x.strip()]


def _addon_int(name: str, default: int) -> int:
    try:
        return max(0, int(str(os.getenv(name, "")).strip() or default))
    except ValueError:
        return default


def _addon_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(str(os.getenv(name, "")).strip() or default))
    except ValueError:
        return default


def _active_liquidity_slugs(programs: Any) -> set:
    out = set()
    for p in programs or []:
        if not isinstance(p, Mapping) or not p.get("marketSlug"):
            continue
        for tp in p.get("timePeriods") or []:
            if isinstance(tp, Mapping) and \
                    tp.get("programType") in (None, "liquidityProgram") and \
                    str(tp.get("status") or "active") == "active":
                out.add(str(p["marketSlug"]))
                break
    return out


def addon_targets(get_json, leagues: list, now: float, *,
                  reward_only: bool = True, cap: int = ADDON_DEFAULT_MAX,
                  sleep=time.sleep, spacing_s: float = ADDON_GET_SPACING_S,
                  detail_cache: Optional[dict] = None,
                  primary_only: bool = False) -> tuple:
    """(targets, diag) for the named leagues' live events. GET-only, bounded:
    one live-events read (<= LIVE_EVENTS_MAX_PAGES pages), an event-detail
    read only where the live list embeds fewer markets than the event declares
    (cached ADDON_DETAIL_TTL_S, at most ADDON_MAX_DETAIL_GETS per call), and
    ceil(n/ADDON_SYMBOLS_BATCH) incentive reads. Moneylines rank before props;
    `cap` bounds the result. Failure degrades to what was gathered and is
    reported in diag -- it never raises."""
    from src import pmus_sports_collector as col
    detail_cache = {} if detail_cache is None else detail_cache
    want = [x.lower() for x in leagues]
    diag: dict = {"addon_leagues": want, "addon_live_events": 0,
                  "addon_detail_gets": 0, "addon_detail_cached": 0,
                  "addon_detail_deferred": 0, "addon_incentive_gets": 0,
                  "addon_candidates": 0, "addon_reward_eligible": None,
                  "addon_capped": 0, "addon_error": None}
    gets = {"n": 0}

    def paced(path: str):
        if gets["n"] and spacing_s > 0:
            sleep(spacing_s)
        gets["n"] += 1
        return get_json(path)

    try:
        live, ldiag = col.fetch_live_events(paced)
        if ldiag.get("v1_live_error"):
            diag["addon_error"] = "live:%s" % ldiag["v1_live_error"]
    except Exception as exc:                              # noqa: BLE001
        live = []
        diag["addon_error"] = "live:%s:%s" % (type(exc).__name__,
                                              str(exc)[:80])
    rows: list = []
    seen: set = set()
    for ev in live:
        head = str(ev.get("slug") or "").split("-", 1)[0].lower()
        if head not in want:
            continue
        diag["addon_live_events"] += 1
        markets = [m for m in ev.get("markets") or [] if isinstance(m, Mapping)]
        declared = (ev.get("marketCounts") or {}).get("numMarkets") \
            if isinstance(ev.get("marketCounts"), Mapping) else None
        if isinstance(declared, int) and declared > len(markets):
            ent = detail_cache.get(ev["slug"])
            if ent and now - ent[0] < ADDON_DETAIL_TTL_S:
                markets = ent[1]
                diag["addon_detail_cached"] += 1
            elif diag["addon_detail_gets"] >= ADDON_MAX_DETAIL_GETS:
                diag["addon_detail_deferred"] += 1
            else:
                diag["addon_detail_gets"] += 1
                try:
                    d = paced("/v1/events/slug/%s" % ev["slug"])
                    e = d.get("event") if isinstance(d, Mapping) and \
                        isinstance(d.get("event"), Mapping) else d
                    full = [m for m in (e or {}).get("markets") or []
                            if isinstance(m, Mapping)]
                    if full:
                        markets = full
                        detail_cache[ev["slug"]] = (now, full)
                except Exception as exc:                  # noqa: BLE001
                    diag["addon_error"] = "detail:%s" % type(exc).__name__
        state = col._event_state_summary(ev)
        for m in markets:
            slug = str(m.get("slug") or "")
            if not slug or slug in seen or m.get("closed"):
                continue
            seen.add(slug)
            rows.append({"slug": slug, "league": head,
                         "why": "addon_live_event_market",
                         "event_state": state,
                         "prop": not slug.startswith(
                             col.PRIMARY_MARKET_PREFIXES),
                         "market_meta": col._market_meta(m)})
    if primary_only:
        # moneylines only (the markets the Sports lane quotes); props are
        # dropped BEFORE the incentive reads, so this never adds a GET
        rows = [r for r in rows if not r["prop"]]
    diag["addon_candidates"] = len(rows)
    for slug in [k for k, v in detail_cache.items()
                 if now - v[0] >= ADDON_DETAIL_TTL_S]:
        detail_cache.pop(slug, None)
    if reward_only and rows:
        eligible: set = set()
        slugs = [r["slug"] for r in rows]
        import urllib.parse
        for i in range(0, len(slugs), ADDON_SYMBOLS_BATCH):
            chunk = slugs[i:i + ADDON_SYMBOLS_BATCH]
            diag["addon_incentive_gets"] += 1
            try:
                d = paced("/v1/incentives?" + "&".join(
                    "symbols=" + urllib.parse.quote(s, safe="")
                    for s in chunk))
                eligible |= _active_liquidity_slugs(
                    (d or {}).get("programs") if isinstance(d, Mapping)
                    else None) & set(chunk)
            except Exception as exc:                      # noqa: BLE001
                diag["addon_error"] = "incentives:%s" % type(exc).__name__
        for r in rows:
            r["market_meta"] = {**r["market_meta"], "reward_eligible": True} \
                if r["slug"] in eligible else r["market_meta"]
        rows = [r for r in rows if r["slug"] in eligible]
        diag["addon_reward_eligible"] = len(rows)
    order = {lg: i for i, lg in enumerate(want)}
    rows.sort(key=lambda r: (r["prop"], order.get(r["league"], 99),
                             r["slug"]))
    if cap >= 0 and len(rows) > cap:
        diag["addon_capped"] = len(rows) - cap
        rows = rows[:cap]
    diag["addon_targets"] = len(rows)
    diag["addon_gets"] = gets["n"]
    return rows, diag


def cached_addon_targets(now: Optional[float] = None) -> tuple:
    """addon_targets() refreshed at most every PMUS_WS_ADDON_REFRESH_S, so the
    45 s discovery cadence does not multiply gateway reads. ([], {}) when the
    add-on is off."""
    leagues = addon_leagues()
    if not leagues:
        return [], {}
    now = time.time() if now is None else now
    refresh = _addon_float(ADDON_REFRESH_ENV, ADDON_DEFAULT_REFRESH_S)
    if ADDON_CACHE["t"] is not None and now - ADDON_CACHE["t"] < refresh \
            and ADDON_CACHE.get("leagues") == leagues:
        return list(ADDON_CACHE["rows"]), {**ADDON_CACHE["diag"],
                                           "addon_cache_age_s":
                                           round(now - ADDON_CACHE["t"], 1)}
    from src import pmus_sports_collector as col
    rows, diag = addon_targets(
        col.http_get_json, leagues, now,
        reward_only=str(os.getenv(ADDON_REWARD_ONLY_ENV, "1")).strip()
        != "0",
        cap=_addon_int(ADDON_MAX_ENV, ADDON_DEFAULT_MAX),
        detail_cache=ADDON_CACHE["detail"])
    ADDON_CACHE.update({"t": now, "rows": list(rows), "diag": dict(diag),
                        "leagues": leagues})
    return rows, {**diag, "addon_cache_age_s": 0.0}


# ------------- bounded Sports cover set (default OFF) -------------
#
# PMUS_WS_SPORTS_LEAGUES names event-slug heads (e.g. "nba,nhl,epl") whose
# LIVE, reward-eligible markets are recorded as an EXACT, BOUNDED set: at most
# PMUS_WS_SPORTS_MAX markets (default 12, ceiling SPORTS_MAX_CAP), moneylines
# only unless PMUS_WS_SPORTS_PROPS is "1", ranked in the order the leagues are
# listed. Same GET-only, paced, cached machinery as the add-on, with its own
# cache and cap, so it never takes a seat from the add-on leagues' budget and
# the add-on can never crowd it out. The set is protected in the plan (it
# keeps its seats), and is the exact slug source for PMUS_WS_LADDER_SPORTS.
# Unset = byte-for-byte the previous behaviour.
SPORTS_LEAGUES_ENV = "PMUS_WS_SPORTS_LEAGUES"
SPORTS_MAX_ENV = "PMUS_WS_SPORTS_MAX"
SPORTS_PROPS_ENV = "PMUS_WS_SPORTS_PROPS"
SPORTS_DEFAULT_MAX = 12
SPORTS_MAX_CAP = 32
SPORTS_CACHE: dict = {"t": None, "rows": [], "diag": {}, "detail": {}}


def sports_leagues() -> list:
    return [x.strip().lower() for x in
            os.getenv(SPORTS_LEAGUES_ENV, "").split(",") if x.strip()]


def sports_max() -> int:
    try:
        v = int(str(os.getenv(SPORTS_MAX_ENV, "")).strip()
                or SPORTS_DEFAULT_MAX)
    except ValueError:
        return SPORTS_DEFAULT_MAX
    if v < 1:
        return SPORTS_DEFAULT_MAX
    return min(v, SPORTS_MAX_CAP)


def _sports_diag(diag: Mapping[str, Any]) -> dict:
    return {("sports_" + k[len("addon_"):]) if k.startswith("addon_")
            else ("sports_" + k): v for k, v in (diag or {}).items()}


def cached_sports_targets(now: Optional[float] = None, get_json=None) -> tuple:
    """(rows, diag) for the Sports cover set, refreshed at most every
    PMUS_WS_ADDON_REFRESH_S. ([], {}) when PMUS_WS_SPORTS_LEAGUES is unset."""
    leagues = sports_leagues()
    if not leagues:
        return [], {}
    now = time.time() if now is None else now
    refresh = _addon_float(ADDON_REFRESH_ENV, ADDON_DEFAULT_REFRESH_S)
    cap = sports_max()
    props = str(os.getenv(SPORTS_PROPS_ENV, "")).strip() == "1"
    key = (tuple(leagues), cap, props)
    if SPORTS_CACHE["t"] is not None and now - SPORTS_CACHE["t"] < refresh \
            and SPORTS_CACHE.get("key") == key:
        return list(SPORTS_CACHE["rows"]), {
            **SPORTS_CACHE["diag"],
            "sports_cache_age_s": round(now - SPORTS_CACHE["t"], 1)}
    if get_json is None:
        from src import pmus_sports_collector as col
        get_json = col.http_get_json
    rows, diag = addon_targets(
        get_json, leagues, now, reward_only=True, cap=cap,
        detail_cache=SPORTS_CACHE["detail"], primary_only=not props)
    rows = [{**r, "why": "sports_cover"} for r in rows][:cap]
    diag = _sports_diag(diag)
    SPORTS_CACHE.update({"t": now, "rows": list(rows), "diag": dict(diag),
                         "key": key})
    return rows, {**diag, "sports_cache_age_s": 0.0}


def sports_cover_slugs() -> list:
    """The current Sports cover set, from the cache only (no network): [] when
    off or not yet discovered. Never more than PMUS_WS_SPORTS_MAX slugs."""
    if not sports_leagues():
        return []
    return [r["slug"] for r in SPORTS_CACHE.get("rows") or []][:sports_max()]


def _with_addon(base: list) -> list:
    """Append the add-on rows (and the Sports cover rows) to `base`
    (deduplicated, base first) and publish their diagnostics. Identity when
    both are off."""
    rows, diag = cached_addon_targets()
    srows, sdiag = cached_sports_targets()
    if not diag and not sdiag:
        return base
    seen = {t["slug"] for t in base}
    out = list(base)
    for r in list(srows) + list(rows):
        if r["slug"] not in seen:
            seen.add(r["slug"])
            out.append(r)
    DISCOVERY_DIAG.clear()
    DISCOVERY_DIAG.update(diag)
    DISCOVERY_DIAG.update(sdiag)
    return out


def discover_universe() -> list[dict]:
    """Configured discovery plus the PMUS_WS_ADDON_SERIES rows (if any)."""
    return _with_addon_series(_discover_universe_base())


def _discover_universe_base() -> list[dict]:
    """Public-gateway discovery of the FULL live sports universe — props
    included. No hardcoded market-type/prefix assumption is applied
    unless the operator sets PMUS_WS_PREFIXES; market/event/league
    metadata is preserved so the engine stays market-agnostic
    (issue #167 comment 5519422461)."""
    explicit = [s.strip() for s in os.getenv(MARKETS_ENV, "").split(",")
                if s.strip()]
    if explicit:
        return [{"slug": s, "league": None, "why": "explicit_env",
                 "event_state": None, "prop": False, "market_meta": {}}
                for s in explicit]
    series = [s.strip() for s in os.getenv(SERIES_ENV, "").split(",")
              if s.strip()]
    if series:
        out = []
        for name in series:
            for slug in series_slugs(name):
                out.append({"slug": slug, "league": None,
                            "why": "series:%s" % name,
                            "event_state": None, "prop": False,
                            "market_meta": {"series": name}})
        return _with_addon(out)
    if addon_leagues() or sports_leagues():
        # narrow mode: the named leagues REPLACE the full-slate discovery
        # (BTC15m windows still arrive through PMUS_WS_ROLLOVER_* forcing)
        return _with_addon([])
    from src import pmus_sports_collector as col
    leagues = [x.strip() for x in
               os.getenv(LEAGUES_ENV, "mlb").split(",") if x.strip()]
    if leagues == ["all"]:
        # full-slate discovery: every league the venue lists (removes the
        # configured-league blind spot; incentive markets still added below)
        try:
            lg = col.http_get_json("/v2/leagues")
            rows = lg if isinstance(lg, list) else lg.get("leagues") or []
            leagues = [r["slug"] for r in rows if r.get("slug")]
        except Exception:
            leagues = ["mlb"]
    events_by_league = {}
    for lg in leagues:
        try:
            # limit=500: the default events page is capped at 10/league
            # (issue #167 comment 5520693117 — coverage audit)
            ev = col.http_get_json(
                f"/v2/leagues/{lg}/events?limit={col.EVENTS_PAGE_LIMIT}")
            events_by_league[lg] = ev if isinstance(ev, list) \
                else ev.get("events") or []
        except Exception:
            events_by_league[lg] = []
    try:
        incentives = col.http_get_json("/v1/incentives")
    except Exception:
        incentives = {}
    prefixes = [p.strip() for p in
                os.getenv(PREFIXES_ENV, "").split(",") if p.strip()]
    targets = col.discover_targets(events_by_league, incentives, prefixes,
                                   True)
    embedded_n = len(targets)
    # PRIMARY live surface (issue #167 comments 5525261365/5525293221/
    # 5525317831): the server-side /v1/events?live=true set carries the
    # complete live slate with complete embedded market sets (measured
    # live; the legacy global-market join below buried live rows beyond
    # its page cap). Failure is surfaced in diagnostics and behavior
    # degrades to the legacy league path — never silently.
    v1_diag: dict = {"v1_live_events": 0, "v1_live_error": "not_run"}
    v1_added = 0
    try:
        live_events, v1_diag = col.fetch_live_events(col.http_get_json)
        seen = {t["slug"] for t in targets}
        for row in col.live_event_targets(live_events, prefixes):
            if row["slug"] not in seen:
                seen.add(row["slug"])
                targets.append(row)
                v1_added += 1
    except Exception as exc:
        v1_diag = {"v1_live_events": 0,
                   "v1_live_error": f"{type(exc).__name__}:{str(exc)[:80]}"}
    # Legacy full-universe expansion kept as supplemental/fallback; its
    # (measured) emptiness is now explained by the join diagnostics
    # instead of hidden. PMUS_WS_EXPAND_PAGES=0 disables it.
    pages = 0
    expanded: list[dict] = []
    open_rows: list = []
    max_pages = 0
    try:
        max_pages = int(os.getenv(EXPAND_PAGES_ENV,
                                  str(col.ENUM_MAX_PAGES_DEFAULT)))
        if max_pages > 0:
            open_rows, pages = col.enumerate_open_markets(
                col.http_get_json, max_pages)
            expanded = col.expand_live_event_markets(events_by_league,
                                                     open_rows)
    except Exception:
        expanded = []
    seen = {t["slug"] for t in targets}
    for row in expanded:
        if prefixes and not row["slug"].startswith(tuple(prefixes)):
            continue
        if row["slug"] not in seen:
            seen.add(row["slug"])
            targets.append(row)
    try:
        join_diag = col.enumeration_join_diagnostics(
            events_by_league, open_rows, pages >= max_pages > 0)
    except Exception:
        join_diag = {}
    DISCOVERY_DIAG.clear()
    DISCOVERY_DIAG.update({
        "events_discovered": sum(len(v) for v in events_by_league.values()),
        "markets_embedded": embedded_n,
        "markets_expanded": len(targets) - embedded_n - v1_added,
        "v1_live_markets_added": v1_added,
        "enumeration_pages_fetched": pages,
        **v1_diag,
        **join_diag,
    })
    return targets


def _activity_score(s: Mapping[str, Any], now: float) -> float:
    """Observed-evidence priority for subscription planning: real recent
    trades dominate, a genuinely served two-sided book and book flow
    break ties. Unobserved markets score 0 and are covered by rotation."""
    trades = sum(1 for t in s.get("trades", [])
                 if now - t.get("t", 0) <= 3600.0)
    return (trades * 10.0
            + (5.0 if s.get("both_sides_served") else 0.0)
            + min(float(s.get("book_updates", 0)), 500.0) / 100.0)


def subscription_plan(targets: list[dict], state: Mapping[str, Any],
                      cap: int, cycle: int,
                      now: Optional[float] = None) -> dict:
    """Deterministic full-coverage plan under the venue subscription cap.

    <= cap markets: subscribe everything. Above cap: pin a CORE of the
    most active observed markets and fill the rest of the cap with a
    ROTATING window over the remainder, advancing every discovery cycle —
    so no market (props included) is ever silently excluded; each is
    observed within a bounded number of cycles. Never loosens the gate."""
    now = now or time.time()
    cap = max(1, int(cap))
    slugs_seen: set = set()
    uniq = []
    for t in targets:
        if t["slug"] not in slugs_seen:
            slugs_seen.add(t["slug"])
            uniq.append(t)
    props_discovered = sum(1 for t in uniq if t.get("prop"))
    if len(uniq) <= cap:
        subs = [t["slug"] for t in uniq]
        excluded: list[dict] = []
    else:
        ranked = sorted(
            uniq, key=lambda t: (-_activity_score(
                state.get(t["slug"], {}), now), t["slug"]))
        rotate_n = max(1, cap // 4)
        core = ranked[:cap - rotate_n]
        rest = ranked[cap - rotate_n:]
        start = (cycle * rotate_n) % len(rest)
        window = (rest + rest)[start:start + rotate_n]
        subs = [t["slug"] for t in core] + [t["slug"] for t in window]
        chosen = set(subs)
        excluded = [{"slug": t["slug"], "reason": "rotation_pending"}
                    for t in uniq if t["slug"] not in chosen]
    chosen = set(subs)
    return {
        "subscribe": subs,
        "excluded": excluded,
        "diagnostics": {
            "discovered_total": len(uniq),
            "subscribed_total": len(subs),
            "excluded_total": len(excluded),
            "excluded_reasons": sorted({e["reason"] for e in excluded}),
            "props_discovered": props_discovered,
            "props_subscribed": sum(1 for t in uniq
                                    if t.get("prop") and t["slug"] in chosen),
            "rotation_cycle": cycle,
        },
    }


STATE_MAX_MARKETS_ENV = "PMUS_WS_STATE_MAX_MARKETS"   # default 1500
STATE_MAX_IDLE_ENV = "PMUS_WS_STATE_MAX_IDLE_S"       # default 7200 s


def prune_state(mstate: dict, keep: Iterable[str], now: Optional[float] = None,
                max_idle_s: Optional[float] = None,
                max_markets: Optional[int] = None) -> dict:
    """Bound the IN-MEMORY market state, the way sweep_raw_tapes bounds disk.

    WHY THIS EXISTS. `mstate` was never pruned: it kept one entry per market
    EVER observed, each holding up to 2,000 bbo_history snapshots and 500
    trades. COLD rotation samples the whole discovered universe by design
    (11,201 live markets measured 2026-09-13), so the dict grows monotonically
    for the life of the process. Measured RSS before this change: 8.27 GB. That
    is the memory analogue of the 2026-09-08 ENOSPC, and raising the
    subscription cap doubles the rate markets enter the dict -- so the bound has
    to land BEFORE the cap does, not after.

    WHAT IT WILL NOT DO. Admission reads trades_1h / two_sided_trades off this
    state, so evicting a market throws away the evidence that makes it
    admissible. Eviction is therefore deliberately conservative:
      * never evicts anything in `keep` (currently subscribed + protected),
        whatever its age;
      * only evicts markets IDLE beyond max_idle_s (default 2 h -- comfortably
        longer than the 1 h window trades_1h needs), so a market cannot lose
        its evidence while that evidence is still live;
      * only then, if still over max_markets, drops the oldest-idle first.
    A never-observed entry has no authenticated timestamp and is treated as
    maximally idle -- it carries no evidence to lose."""
    now = time.time() if now is None else now
    if max_idle_s is None:
        max_idle_s = float(os.getenv(STATE_MAX_IDLE_ENV, "7200"))
    if max_markets is None:
        max_markets = int(os.getenv(STATE_MAX_MARKETS_ENV, "1500"))
    keep = set(keep or ())
    from src import pmus_priority_queue as _pq
    ages: list[tuple[float, str]] = []
    for slug, st in mstate.items():
        if slug in keep:
            continue
        t = _pq.last_authenticated_t(st)
        ages.append(((now - t) if t is not None else float("inf"), slug))
    evicted_idle = [s for age, s in ages if age > max_idle_s]
    for slug in evicted_idle:
        mstate.pop(slug, None)
    evicted_cap: list[str] = []
    if len(mstate) > max_markets:
        remaining = sorted(((age, s) for age, s in ages if s in mstate),
                           reverse=True)
        for _age, slug in remaining:
            if len(mstate) <= max_markets:
                break
            mstate.pop(slug, None)
            evicted_cap.append(slug)
    return {"kept": len(mstate), "evicted_idle": len(evicted_idle),
            "evicted_over_cap": len(evicted_cap), "protected": len(keep),
            "max_idle_s": max_idle_s, "max_markets": max_markets}


def discover_slugs() -> list[str]:
    """Back-compat single-shot discovery: full universe, cycle-0 plan."""
    cap = int(os.getenv(MAX_MARKETS_ENV, "24"))
    return subscription_plan(discover_universe(), {}, cap, 0)["subscribe"]


# ----------------- restart hydration from the persisted tape -----------------

def iter_recent_tape_rows(root: Path, now: Optional[float] = None,
                          max_bytes: int = 0):
    """Yield (epoch_t, msg) from the persisted tape parts of yesterday and
    today, in order, bounded to the NEWEST `max_bytes` in total (the tail
    of the newest parts). Malformed lines are skipped -- hydration can
    never crash startup."""
    now_dt = datetime.fromtimestamp(now or time.time(), timezone.utc)
    from datetime import timedelta
    days = {f"{d:%Y%m%d}" for d in (now_dt - timedelta(days=1), now_dt)}
    parts = [p for p in tape_parts(root)
             if p.name[len("pmus_ws_"):len("pmus_ws_") + 8] in days]
    chunks = []                      # newest first, then reversed
    budget = max_bytes if max_bytes else None
    for path in reversed(parts):
        if budget is not None and budget <= 0:
            break
        try:
            data, take, truncated = read_tape_tail(path, budget)
        except Exception:                         # noqa: BLE001
            continue
        lines = data.splitlines()
        if truncated and lines:
            lines = lines[1:]                     # drop the partial first line
        chunks.append(lines)
        if budget is not None:
            budget -= take
    for lines in reversed(chunks):
        for line in lines:
            try:
                row = json.loads(line)
                if not isinstance(row, Mapping) or row.get("kind") != "ws":
                    continue
                dt = datetime.fromisoformat(
                    str(row["t"]).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                yield dt.timestamp(), row.get("msg")
            except Exception:
                continue


def hydrate_state(state: dict, rows, now: Optional[float] = None,
                  window_s: float = 3600.0) -> dict:
    """Rebuild in-memory gate evidence from persisted authenticated tape
    rows so a restart/deploy does not reset MATCHED history to zero.
    Each row is folded at ITS RECORDED timestamp, so time-alignment and
    provenance are exactly what the live fold would have produced; rows
    older than the gate horizon are skipped and thus still age out
    (issue #167 comment 5519422461)."""
    from src import pmus_status_report as rep
    now = now or time.time()
    cutoff = now - (window_s + 2 * rep.SLOT_S)
    used = skipped = 0
    for t, msg in rows:
        if t < cutoff or t > now:
            skipped += 1
            continue
        apply_events(state, msg, t)
        used += 1
    return {"hydrated_rows": used, "skipped_rows": skipped,
            "hydrated_markets": len(state)}


# ---------------- persistent subscriptions (OFF unless enabled) ----------------
#: Keep ONE socket open across rediscovery instead of closing it every cycle.
#:
#: MEASURED 2026-12-07 16:39-17:05Z: the session loop below closes the socket
#: every PMUS_WS_DISCOVERY_SECONDS (45 s live) and at every rolling-window
#: boundary, then runs the whole synchronous gateway discovery BEFORE it
#: reconnects. 37 reconnects in 26 min, mean blind gap 4.0 s, worst 20 s.
#:
#: Exactly "1" enables it; anything else (unset included) leaves the
#: recorder byte-for-byte on the reconnect-per-cycle path.
#:
#: With it on: discovery runs on a thread WHILE the socket keeps reading;
#: only ADDED markets are subscribed, in new subscribe frames on the live
#: socket (the same thing src/l5_pmus_auth_book.py and the sports engine's
#: pmus_two_sided_ws.py already do against this venue). Markets that left
#: the plan stay subscribed ("dead") until a full refresh, because the only
#: unsubscribe shape this repository has ever sent names a request_id (a
#: whole subscribe frame, not one market) and its effect on a live socket
#: has never been observed. The socket never
#: carries more than max(PMUS_WS_MAX_MARKETS, wanted) markets: when an add
#: would exceed that, the session does ONE full refresh (close, reconnect
#: with exactly the wanted set, no gateway read in between).
PERSIST_ENV = "PMUS_WS_PERSISTENT_SUBS"
#: Exactly "1": additionally release a whole subscribe frame (by its
#: request_id) once EVERY market in it has left the plan. UNPROVEN on a
#: live socket, hence separately gated; frames that keep arriving under a
#: released request_id raise PMUS_WS_ALARM unsubscribe_ineffective once and
#: the markets are counted against the cap again.
PERSIST_UNSUB_ENV = "PMUS_WS_PERSIST_UNSUB"
#: Upper bound on one persistent session; the refresh drops dead markets.
PERSIST_MAX_SESSION_ENV = "PMUS_WS_PERSIST_MAX_SESSION_S"
DEFAULT_PERSIST_MAX_SESSION_S = 3600.0
#: Added to the discovery interval in persistent mode. The reconnect path
#: spends >= ~1.5 s per cycle disconnected (measured minimum), which is part
#: of its gateway-read period; without this pad the persistent path would
#: read the gateway slightly MORE often than today.
PERSIST_HTTP_PAD_S = 2.0
#: a released request_id may legitimately deliver in-flight frames this long
PERSIST_UNSUB_GRACE_S = 15.0
#: MEASURED LIVE 2026-12-07 18:48-19:53Z (deployment 230d25d6, 31db1a86):
#: the venue accepts 10 subscriptions (subscribe frames, market-data and
#: trade counted separately) on one connection. The 11th and every later
#: one is answered with
#:   {"requestId": ..., "error": "max subscriptions per connection reached"}
#: and delivers NOTHING -- twice in a row the connect burst (6 frames) plus
#: two incremental adds (4 frames) worked and every add after that was
#: rejected, so the markets in it (every new BTC 5m window among them) went
#: unrecorded until the next full refresh. The ledger therefore counts
#: subscribe frames, never asks for more than this many, and treats a
#: rejected subscribe as a reason to refresh at once.
PERSIST_MAX_SUBS_ENV = "PMUS_WS_PERSIST_MAX_SUBS"
DEFAULT_PERSIST_MAX_SUBS = 10
#: Close handshake bound in persistent mode. The one refresh observed live
#: spent 10.06 s between leaving the session and being connected again --
#: the websockets default close_timeout -- while reconnecting itself takes
#: well under a second.
PERSIST_CLOSE_TIMEOUT_ENV = "PMUS_WS_PERSIST_CLOSE_TIMEOUT_S"
DEFAULT_PERSIST_CLOSE_TIMEOUT_S = 2.0
#: an error frame without a request id is attributed to the frame this
#: process sent at most this long before it
PERSIST_ERROR_ATTRIB_S = 5.0
#: silence that counts as an idle socket (the reconnect path's recv timeout)
PERSIST_IDLE_S = 15.0


def persistent_subs() -> bool:
    return os.getenv(PERSIST_ENV, "") == "1"


def persist_unsub() -> bool:
    return os.getenv(PERSIST_UNSUB_ENV, "") == "1"


def persist_max_subs() -> int:
    try:
        v = int(os.getenv(PERSIST_MAX_SUBS_ENV, "")
                or DEFAULT_PERSIST_MAX_SUBS)
    except ValueError:
        return DEFAULT_PERSIST_MAX_SUBS
    return v if v >= 2 else DEFAULT_PERSIST_MAX_SUBS


def persist_close_timeout_s() -> float:
    try:
        v = float(os.getenv(PERSIST_CLOSE_TIMEOUT_ENV, "")
                  or DEFAULT_PERSIST_CLOSE_TIMEOUT_S)
    except ValueError:
        return DEFAULT_PERSIST_CLOSE_TIMEOUT_S
    return v if v > 0 else DEFAULT_PERSIST_CLOSE_TIMEOUT_S


def sub_frames_for(n_slugs: int, chunk: Optional[int]) -> int:
    """Subscribe frames subscribe_frames() emits for n slugs (0 for none)."""
    if n_slugs <= 0:
        return 0
    parts = 1 if not chunk or chunk <= 0 else -(-n_slugs // chunk)
    return 2 * parts


def persist_max_session_s() -> float:
    try:
        v = float(os.getenv(PERSIST_MAX_SESSION_ENV, "")
                  or DEFAULT_PERSIST_MAX_SESSION_S)
    except ValueError:
        return DEFAULT_PERSIST_MAX_SESSION_S
    return v if v > 0 else DEFAULT_PERSIST_MAX_SESSION_S


class SubLedger:
    """What ONE open socket is subscribed to, by subscribe frame.

    A batch is the set of slugs sent in one chunk, with the request_ids of
    its market-data and trade frames. Pure bookkeeping; sends nothing."""

    def __init__(self) -> None:
        self.batches: list = []
        self.released: dict = {}          # request_id -> released batch
        self.rejected: set = set()        # request_ids the venue refused
        self.unsub_ineffective = False

    def add(self, slugs: list, chunk: Optional[int] = None) -> list:
        """Frames subscribing `slugs`; records them as live batches."""
        frames = subscribe_frames(list(slugs), chunk) if slugs else []
        by_part: dict = {}
        for f in frames:
            sub = f["subscribe"]
            key = tuple(sub["market_slugs"])
            b = by_part.get(key)
            if b is None:
                b = by_part[key] = {"slugs": frozenset(key), "rids": [],
                                    "released_at": None}
                self.batches.append(b)
            b["rids"].append(sub["request_id"])
        return frames

    def live_batches(self) -> list:
        return [b for b in self.batches if b["released_at"] is None]

    def on_socket(self) -> set:
        out: set = set()
        for b in self.live_batches():
            out |= b["slugs"]
        return out

    def live_rids(self) -> list:
        return [r for b in self.live_batches() for r in b["rids"]]

    def releasable(self, wanted: Iterable[str]) -> list:
        want = set(wanted)
        return [b for b in self.live_batches() if not (b["slugs"] & want)]

    def release(self, batch: dict, now: float) -> list:
        """Mark released; returns the unsubscribe frames for it."""
        batch["released_at"] = now
        for r in batch["rids"]:
            self.released[r] = batch
        return [{"unsubscribe": {"request_id": r}} for r in batch["rids"]]

    def note_frame_rid(self, rid: Any, now: float) -> Optional[dict]:
        """A frame arrived under `rid`. Returns the batch (once) when it was
        released longer ago than the grace period -- i.e. the unsubscribe
        did not take -- and puts the batch back on the socket's books."""
        b = self.released.get(rid) if rid else None
        if b is None or now - b["released_at"] <= PERSIST_UNSUB_GRACE_S:
            return None
        b["released_at"] = None
        for r in b["rids"]:
            self.released.pop(r, None)
        self.unsub_ineffective = True
        return b

    def live_frames(self) -> int:
        """Subscriptions this socket is believed to hold at the venue."""
        return len(self.live_rids())

    def batch_of(self, rid: Any) -> Optional[dict]:
        """The batch (live or released) a request id belongs to."""
        if not rid:
            return None
        for b in self.batches:
            if rid in b["rids"]:
                return b
        return None

    def drop(self, batch: dict) -> None:
        """Forget a batch the venue REJECTED: it was never on the socket."""
        self.batches = [b for b in self.batches if b is not batch]
        for r in batch["rids"]:
            self.released.pop(r, None)
            self.rejected.add(r)

    def restore(self, batch: dict) -> None:
        """A release that did not take: the batch counts again."""
        batch["released_at"] = None
        for r in batch["rids"]:
            self.released.pop(r, None)

    def released_since(self, t: float) -> list:
        return [b for b in self.batches if b["released_at"] is not None
                and b["released_at"] >= t]

    def overlap_slugs(self) -> set:
        """Slugs carried by more than one batch (released ones included:
        a release is only a request). Only these can ever be duplicated."""
        seen: set = set()
        dup: set = set()
        for b in self.batches:
            dup |= seen & b["slugs"]
            seen |= b["slugs"]
        return dup


def persist_decision(on_socket: Iterable[str], wanted: list, cap: int) -> dict:
    """Pure: what an already-open socket needs to carry `wanted`.

    add     wanted markets not yet on the socket (order preserved)
    dead    markets on the socket that left the plan
    refresh True when adding would put more than max(cap, len(wanted))
            markets on the socket -- the cap is never exceeded by dead
            subscriptions; the caller then reconnects with exactly `wanted`
    """
    on = set(on_socket)
    uniq = list(dict.fromkeys(wanted))
    add = [s for s in uniq if s not in on]
    dead = sorted(on - set(uniq))
    limit = max(int(cap), len(uniq))
    return {"add": add, "dead": dead, "limit": limit,
            "refresh": len(on) + len(add) > limit}


def slot_plan(ledger: SubLedger, wanted: Iterable[str], add: list,
              max_subs: int, chunk: Optional[int], allow_unsub: bool,
              market_limit: Optional[int] = None) -> dict:
    """Pure: how to carry `add` on a socket that holds at most `max_subs`
    subscriptions (and at most `market_limit` markets).

    Without unsubscribe the only choices are "add" or "refresh". With it:
      release   batches none of whose markets are wanted any more
      fold      live batches that are unsubscribed and whose still-wanted
                markets are re-subscribed together with `add` in ONE new
                batch -- several subscriptions become one, and the dead
                markets they carried leave the socket
    sub_first is True when the new batch fits BEFORE the folded ones are
    released: the market is then never without a subscription and the
    overlap is removed by FrameDedup. Folding starts two frames below
    `max_subs` so that this is the normal case. Otherwise the folded batches are
    released first and their markets resume with the new batch's snapshot.
    refresh=True means no arrangement fits: reconnect with exactly `wanted`.
    """
    want = set(wanted)
    live = ledger.live_batches()
    release = [b for b in live if not (b["slugs"] & want)] \
        if allow_unsub else []
    keep = [b for b in live if not any(b is r for r in release)]
    subscribe = list(dict.fromkeys(add))
    fold: list = []

    def used() -> int:
        return sum(len(b["rids"]) for b in keep)

    def need() -> int:
        return sub_frames_for(len(subscribe), chunk)

    def on_after() -> set:
        out = set(subscribe)
        for b in keep:
            out |= b["slugs"]
        return out

    def fold_one(b: dict) -> None:
        nonlocal keep, subscribe
        keep = [x for x in keep if x is not b]
        fold.append(b)
        have = set(subscribe)
        subscribe = subscribe + sorted((b["slugs"] & want) - have)

    used_before_fold = used()
    # With unsubscribe, one frame pair is kept free whenever possible, so
    # the NEXT fold can subscribe the replacement before releasing anything.
    reserve = 2 if max_subs >= 6 else 0
    if allow_unsub:
        if subscribe and used() + need() > max_subs - reserve:
            # fewest still-wanted markets first: the least re-subscribed
            for b in sorted(keep, key=lambda x: (len(x["slugs"] & want),
                                                 len(x["slugs"]))):
                fold_one(b)
                if used() + need() <= max_subs - reserve:
                    break
        while market_limit is not None and len(on_after()) > market_limit:
            dead = [b for b in keep if b["slugs"] - want]
            if not dead:
                break
            fold_one(max(dead, key=lambda x: len(x["slugs"] - want)))
    after = on_after()
    refresh = used() + need() > max_subs or (
        market_limit is not None and len(after) > market_limit)
    return {"release": release, "fold": fold, "subscribe": subscribe,
            "frames_after": used() + need(), "on_after": after,
            "sub_first": bool(fold) and used_before_fold + need() <= max_subs,
            "refresh": refresh,
            "why": None if not refresh else (
                "sub_slots" if used() + need() > max_subs else "cap")}


def venue_error_info(msg: Mapping[str, Any], ledger: SubLedger,
                     last_sent: Mapping[str, Any], now_mono: float) -> dict:
    """What an error frame is about, as far as this process can tell.

    A frame WITH a request id is the venue's answer to that subscribe (or,
    for a released id, to that unsubscribe). One WITHOUT is attributed to
    the last frame sent, when that was recent. Nothing is guessed beyond
    that: `attributed_to` is "unknown" otherwise."""
    rid = msg.get("requestId") or msg.get("request_id")
    err = msg.get("error")
    text = err if isinstance(err, str) else json.dumps(err, default=str)
    batch = ledger.batch_of(rid)
    age = now_mono - float(last_sent.get("mono") or 0.0) \
        if last_sent.get("kind") else None
    recent = {k for k, t in (last_sent.get("kinds") or {}).items()
              if now_mono - t <= PERSIST_ERROR_ATTRIB_S}
    if batch is not None:
        to = "subscribe" if batch["released_at"] is None else "unsubscribe"
    elif rid and rid in ledger.rejected:
        to = "subscribe_already_rejected"
    elif "unsubscribe" in recent:
        # the unverified frame takes the blame when it is a candidate
        to = "unsubscribe"
    elif age is not None and age <= PERSIST_ERROR_ATTRIB_S:
        to = str(last_sent["kind"])
    else:
        to = "unknown"
    slugs = sorted(batch["slugs"]) if batch is not None else []
    return {"error": str(text)[:200], "request_id": rid,
            "subscription_type": msg.get("subscriptionType")
            or msg.get("subscription_type"),
            "attributed_to": to, "n_markets": len(slugs),
            "markets": slugs[:12],
            "initial_batch": bool(batch and batch.get("initial")),
            "last_sent": last_sent.get("kind"),
            "last_sent_age_s": round(age, 3) if age is not None else None,
            "live_sub_frames": ledger.live_frames(),
            "max_subs_error": "max subscriptions" in str(text).lower()}


def frame_slug(msg: Any) -> str:
    """The market a received frame is about ("" when it names none)."""
    if isinstance(msg, Mapping):
        for v in msg.values():
            if isinstance(v, Mapping):
                slug = v.get("marketSlug") or v.get("market_slug")
                if slug:
                    return str(slug)
    events: list = []
    _walk_market_events(msg, events)
    return events[0]["slug"] if events else ""


def frame_identity(msg: Any) -> tuple:
    """(slug, request_id, digest of the WHOLE frame minus its request id).

    The digest covers every field the venue sent -- book levels, quantities,
    timestamps, trade ids -- so two frames share it only when they are
    byte-for-byte the same message delivered under different subscriptions.
    """
    import hashlib
    rid = None
    body = msg
    if isinstance(msg, Mapping):
        rid = msg.get("requestId") or msg.get("request_id")
        body = {k: v for k, v in msg.items()
                if k not in ("requestId", "request_id")}
    slug = frame_slug(msg)
    digest = hashlib.blake2b(
        json.dumps(body, sort_keys=True, separators=(",", ":"),
                   default=str).encode("utf-8"), digest_size=16).digest()
    return slug, rid, digest


class FrameDedup:
    """Drop a frame ONLY when the identical frame was already delivered by
    a DIFFERENT subscription more times than by this one.

    Never compares frames of one subscription with each other, so a venue
    that genuinely repeats a message on one stream loses nothing; and never
    keys on price alone (see frame_identity). Bounded per market."""

    def __init__(self, max_keys: int = 512) -> None:
        self.max_keys = max(8, int(max_keys))
        self.seen: dict = {}
        self.dropped = 0

    def is_duplicate(self, slug: str, rid: Any, digest: bytes) -> bool:
        from collections import OrderedDict
        per = self.seen.setdefault(slug, OrderedDict())
        counts = per.get(digest)
        if counts is None:
            counts = per[digest] = {}
            if len(per) > self.max_keys:
                per.popitem(last=False)
        else:
            per.move_to_end(digest)
        mine = counts.get(rid, 0)
        others = max((n for r, n in counts.items() if r != rid), default=0)
        counts[rid] = mine + 1
        if mine < others:
            self.dropped += 1
            return True
        return False


def last_heartbeat_epoch(root: Path) -> Optional[float]:
    """When this recorder last proved it was alive (heartbeat.json), or
    None. Read once at boot to bound the restart gap; never raises."""
    try:
        doc = json.loads((root / "heartbeat.json").read_text())
        return datetime.fromisoformat(str(doc["t"])).timestamp()
    except Exception:                                 # noqa: BLE001
        return None


def gap_record(gap: Mapping[str, Any], end: float) -> dict:
    """The explicit tape/log record for one blind interval. `start` is the
    last moment data is known to have been received (None = unknown, e.g.
    first boot on an empty volume); nothing in between is reconstructed."""
    def iso(v: Any) -> Optional[str]:
        return (datetime.fromtimestamp(float(v), timezone.utc).isoformat()
                if v is not None else None)
    start = gap.get("start")
    markets = sorted(gap.get("markets") or [])
    return {"kind": "gap", "t": iso(end), "start": iso(start),
            "end": iso(end),
            "seconds": round(end - start, 3) if start is not None else None,
            "reasons": list(gap.get("reasons") or []),
            "disconnected_at": iso(gap.get("disconnected_at")),
            "connected_at": iso(gap.get("connected_at")),
            "n_markets": len(markets), "markets": markets,
            "note": "no data was received in this interval; nothing is "
                    "backfilled"}


async def run(minutes: Optional[float]) -> int:
    import websockets
    root = root_dir()
    deadline = time.monotonic() + minutes * 60 if minutes else None
    backoff = 1.0
    rediscover_s = float(os.getenv(DISCOVERY_ENV, "300"))
    status_every = float(os.getenv(STATUS_EVERY_ENV,
                                   str(DEFAULT_STATUS_EVERY_S)))
    msgs = 0
    mstate: dict = {}
    last_status = 0.0
    cycle = 0
    # Calibration capture (full depth + trades + both clocks + gaps). Off
    # unless PMUS_MD_CAPTURE=1. offer() is a put_nowait on a bounded queue:
    # it cannot block this loop; all gzip/disk work is on its own thread.
    try:
        from src import md_capture as _mdc
        md_cap = _mdc.from_env(root)
    except Exception:                             # noqa: BLE001
        md_cap = None
    # Restart hydration: rebuild gate evidence from the persisted tape so
    # a deploy does not cold-start MATCHED history to zero. Failure here
    # can never block startup.
    # Retention FIRST: a full volume must be freed before the first write
    # or the first hydration read (LIVE 2026-09-08 00:40Z ENOSPC crash loop)
    try:
        sweep = sweep_raw_tapes(root)
    except Exception as exc:                      # noqa: BLE001
        sweep = {"error": f"{type(exc).__name__}:{str(exc)[:120]}"}
    print("PMUS_WS_STATUS " + json.dumps(
        {"raw_retention": {**sweep, "trigger": "boot",
                           "volume": volume_usage(root),
                           "gzip": raw_gzip()}},
        separators=(",", ":"), default=str), flush=True)
    try:
        hyd_bytes = int(os.getenv(HYDRATE_BYTES_ENV,
                                  str(DEFAULT_HYDRATE_BYTES)))
        hydration = hydrate_state(
            mstate, iter_recent_tape_rows(root, max_bytes=hyd_bytes))
    except Exception as exc:
        hydration = {"hydration_error": str(exc)[:120]}
    print("PMUS_WS_STATUS " + json.dumps(
        {"hydration": hydration}, separators=(",", ":"), default=str),
        flush=True)
    plan_state: dict = {}
    l5_alloc: Optional[set] = None
    fast_realloc_count = 0
    serve_status_doc(root, status_port())
    shadow = start_multi_shadow(root)
    # P0.1: a reference (not a copy) to the live per-market state, so an
    # in-process reader can take a consistent snapshot whenever it needs one
    # instead of replaying the whole tape minutes later. Reading it never
    # mutates it; writers are unaffected.
    global LIVE_MSTATE
    LIVE_MSTATE = mstate
    last_shadow_tick = 0.0
    health = StreamHealth(time.time())
    starved_reconnects = 0
    import concurrent.futures
    loop = asyncio.get_running_loop()
    worker = concurrent.futures.ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="pmus-side")
    side_busy = {"status": False, "tick": False, "settle": False}
    #: the last scorecard body emitted, so an unchanged fold is not reprinted.
    #: schedule_settlement runs on the status cadence, not only at rollover,
    #: so an unconditional emit printed the same ~2KB line every ~50 seconds.
    last_scorecard = {"body": None}
    side_state = {"slugs": [], "discovery": {}, "l5_alloc": None}

    def _status_job(snap: dict, connected: bool, msgs_now: int,
                    n_slugs: int, disc: dict, alloc: Optional[set],
                    sh: dict) -> None:
        """Runs on the worker thread over a snapshot: the reader never
        waits for the status build, the report or the gateway check."""
        try:
            try:
                st = build_status(snap, connected, msgs_now, n_slugs,
                                  discovery=disc, l5_alloc=alloc,
                                  stream_health=sh)
                print("PMUS_WS_STATUS " + json.dumps(
                    st, separators=(",", ":"), default=str), flush=True)
                write_status_doc(root, st)
                publish_live_trades(snap, time.time())
                emit_new_trades(snap)
                emit_new_books(snap, connected=connected)
                emit_new_ladders(snap, connected=connected)
                try:
                    from src import pmus_sports_collector as col
                    xs = gateway_xcheck(
                        [r["slug"] for r in (st.get("spring_watch") or [])]
                        or [r["slug"] for r in (st.get("top_markets") or [])],
                        snap, col.http_get_json, time.time())
                    if xs:
                        print("PMUS_WS_XCHECK " + json.dumps(
                            {"t": st["t"], "rows": xs},
                            separators=(",", ":"), default=str), flush=True)
                except Exception as exc:              # noqa: BLE001
                    print("PMUS_WS_XCHECK " + json.dumps(
                        {"error": str(exc)[:120]}), flush=True)
            except Exception as exc:                  # noqa: BLE001
                # a status bug must never cost the connection or the tape
                print("PMUS_WS_STATUS " + json.dumps(
                    {"status_error": str(exc)[:120],
                     "messages_received": msgs_now}), flush=True)
            if shadow is not None:
                try:
                    rep = shadow.write_report(time.time())
                    if rep:
                        print("PMUS_L5_SHADOW " + json.dumps(
                            shadow_compact(rep) if "error" not in rep
                            else {"kind": "shadow_report_error", **rep},
                            separators=(",", ":"), default=str), flush=True)
                except Exception as exc:              # noqa: BLE001
                    print("PMUS_L5_SHADOW " + json.dumps(
                        {"kind": "shadow_report_error",
                         "err": f"{type(exc).__name__}:{str(exc)[:120]}"}),
                        flush=True)
        finally:
            side_busy["status"] = False

    def schedule_status(connected: bool) -> bool:
        """Due and not already running -> snapshot on the reader thread
        (milliseconds) and hand the work to the worker. Called after a
        frame AND on a silent socket so a starved stream still reports
        and alarms."""
        nonlocal last_status
        if status_every <= 0 or side_busy["status"] or \
                time.monotonic() - last_status < status_every:
            return False
        last_status = time.monotonic()
        side_busy["status"] = True
        snap = snapshot_state(mstate)
        sh = {**health.snapshot(time.time()),
              "starved_reconnects": starved_reconnects,
              "rss_gb": rss_gb(),
              "shadow_enabled": shadow is not None}
        loop.run_in_executor(
            worker, _status_job, snap, connected, msgs,
            len(side_state["slugs"]), dict(side_state["discovery"]),
            side_state["l5_alloc"], sh)
        return True

    def schedule_settlement(spl: Any) -> None:
        """Reconcile pending residuals on the side worker, never inline.

        Never overlaps itself (`side_busy["settle"]`), never raises into the
        loop, and each read carries SETTLEMENT_HTTP_TIMEOUT_S rather than the
        collector's 15s default. If the reader is unavailable the pass is
        abandoned and capture continues untouched.
        """
        if spl is None or side_busy.get("settle"):
            return
        side_busy["settle"] = True

        def _settle() -> None:
            try:
                from functools import partial
                from src import l5_shadow_policy_eval as _SPE
                from src import pmus_sports_collector as _col
                _get = partial(_col.http_get_json,
                               timeout=_SPE.SETTLEMENT_HTTP_TIMEOUT_S)
                done = spl.reconcile_pending(_get)
                if done:
                    print("PMUS_SHADOW_SETTLED " + json.dumps(
                        {"rows": len(done),
                         "markets": [{"market": r.get("market"),
                                      "reconciled": r.get("reconciled"),
                                      "basis": _SPE.settlement_basis(r),
                                      "reason": r.get("reconcile_reason"),
                                      "attempts": r.get("reconcile_attempts"),
                                      "net_usd": {
                                          k: (r.get("net") or {}).get(
                                              k, {}).get("net_usd")
                                          for k in ("HOLD", "REPRICE",
                                                    "CROSS", "BLIND")},
                                      # the variants' SETTLED net. Without
                                      # this the depth comparison resolves
                                      # into the volume store and never
                                      # reaches any readable surface, which
                                      # is the section 41 observability gap
                                      # recurring in the settlement path.
                                      "variants": {
                                          lbl: {kk: vv.get(kk) for kk in (
                                              "net_usd",
                                              "matched_pair_net_usd",
                                              "residual_settlement_net_usd",
                                              "matched_qty", "residual_qty",
                                              "split_basis", "priced")}
                                          for lbl, vv in (
                                              r.get("variants") or {}).items()
                                      } or None}
                                     for r in done],
                         "labels": ("venue-confirmed OUTCOME only; the fills "
                                    "remain MODELLED")},
                        separators=(",", ":"), default=str), flush=True)
                # THE SCORECARD EMITS ON EVERY SETTLEMENT PASS, NOT ONLY WHEN
                # ONE RESOLVED. Inside `if done:` it stayed silent on every
                # pass that resolved nothing -- which is most of them -- so
                # its absence carried no information. At rollover cadence it
                # is a heartbeat: a missing line now means the pass itself
                # did not run.
                # THE SCORECARD IS A PURE FOLD, NOT A SECOND STORE.
                # spl.latest already holds every record, rebuilt from the
                # append-only store at construction (last line wins per
                # market), so this needs no file, no network and no state of
                # its own: idempotent because it is a recomputation,
                # restart-safe because what it recomputes from is. It runs on
                # this same side worker, so it is off the capture path, and is
                # wrapped separately so a scorecard fault can never cost the
                # settlement line that was already printed.
                try:
                    body = json.dumps(
                        _SPE.depth_scorecard(list(spl.latest.values())),
                        separators=(",", ":"), default=str, sort_keys=True)
                    # CHANGE-ONLY. The fold is deterministic, so an identical
                    # body means nothing has resolved since the last emit and
                    # reprinting it carries no information. A changed body
                    # still prints immediately, so the line remains the
                    # signal that the pipeline advanced.
                    if body != last_scorecard["body"]:
                        last_scorecard["body"] = body
                        print("PMUS_SHADOW_SCORECARD " + body, flush=True)
                except Exception:                          # noqa: BLE001
                    pass
            except Exception:                              # noqa: BLE001
                try:
                    spl.reconcile_errors += 1
                except Exception:                          # noqa: BLE001
                    pass
            finally:
                side_busy["settle"] = False

        loop.run_in_executor(worker, _settle)

    def schedule_shadow_tick() -> None:
        nonlocal last_shadow_tick
        if shadow is None or side_busy["tick"] or \
                time.monotonic() - last_shadow_tick < SHADOW_TICK_S:
            return
        last_shadow_tick = time.monotonic()
        side_busy["tick"] = True
        snap = snapshot_state(mstate)
        now = time.time()

        def _tick() -> None:
            try:
                shadow.tick(snap, now)
            except Exception as exc:                  # noqa: BLE001
                print("PMUS_L5_SHADOW " + json.dumps(
                    {"kind": "shadow_tick_error",
                     "err": f"{type(exc).__name__}:{str(exc)[:120]}"}),
                    flush=True)
            finally:
                side_busy["tick"] = False
        loop.run_in_executor(worker, _tick)

    retention_logged = {"t": time.monotonic()}

    def sweep_cycle() -> None:
        try:
            sweep = sweep_raw_tapes(root)
            # an hourly row even when nothing was deleted, so the tape and
            # volume numbers are always in the log (one stat per part)
            hourly = time.monotonic() - retention_logged["t"] >= 3600.0
            if sweep["deleted"] or sweep["errors"] or hourly:
                retention_logged["t"] = time.monotonic()
                vol = volume_usage(root)
                extra: dict = {}
                if dir_sizes_enabled():
                    extra["dir_sizes"] = dir_sizes(root)
                alarm = volume_free_alarm(vol)
                if alarm:
                    print("PMUS_WS_ALARM " + json.dumps(
                        alarm, separators=(",", ":"), default=str),
                        flush=True)
                print("PMUS_WS_STATUS " + json.dumps(
                    {"raw_retention": {**sweep, "trigger": "discovery",
                                       "volume": vol, **extra,
                                       "gzip": {k: GZIP_STATS[k] for k in
                                                ("compressed", "bytes_before",
                                                 "bytes_after", "errors",
                                                 "last_error")}
                                       if raw_gzip() else False}},
                    separators=(",", ":"), default=str), flush=True)
            start_gzip_worker(root)
        except Exception as exc:                  # noqa: BLE001
            print("PMUS_WS_STATUS " + json.dumps(
                {"raw_retention": {"error": f"{type(exc).__name__}:{str(exc)[:120]}"}}),
                flush=True)

    def plan_cycle(targets: list) -> tuple:
        """One planning pass over already-discovered targets: seats, forced
        rolling windows, ladder release, state prune, the recorder_start
        row. No network. Returns (slugs, discovery_diag, protected_now)."""
        nonlocal plan_state, l5_alloc, cycle
        cap = int(os.getenv(MAX_MARKETS_ENV, "24"))
        protected_now = [x.strip() for x in
                         os.getenv(PROTECTED_ENV, "").split(",") if x.strip()]
        # the live window and the one about to open never lose their seat
        for _slug in rolling_window_slugs():
            if _slug not in protected_now:
                protected_now.append(_slug)
        # then the Sports cover set (bounded by PMUS_WS_SPORTS_MAX; empty
        # unless PMUS_WS_SPORTS_LEAGUES is set). AFTER the BTC windows, so a
        # pin list longer than the cap can never cost BTC its seat.
        for _slug in sports_cover_slugs():
            if _slug not in protected_now:
                protected_now.append(_slug)
        if os.getenv(PLANNER_ENV, "priority").strip() == "rotation":
            plan = subscription_plan(targets, mstate, cap, cycle)
            slugs = plan["subscribe"]
            l5_alloc = None
            discovery_diag = {**plan["diagnostics"], **DISCOVERY_DIAG}
        else:
            # HOT/WARM/COLD priority tiers (issue #167 comment 5521210994)
            from src import pmus_priority_queue as pq
            p = pq.plan(targets, mstate, cap, cycle, plan_state,
                        protected=protected_now)
            plan_state = p["state"]
            slugs = p["subscribe"]
            l5_alloc = set(p["l5_allocated"])
            discovery_diag = {**p["diagnostics"], **DISCOVERY_DIAG}
            append(root, {"kind": "priority_plan",
                          "t": datetime.now(timezone.utc).isoformat(),
                          "diagnostics": p["diagnostics"],
                          "per_market": p["per_market"]})
        # P0.2: the BTC15m cadence is DETERMINISTIC, so the live window and the
        # one about to open are subscribed BY NAME rather than waited for.
        # Generic discovery resolves this series through the public gateway,
        # which does not expose a window until minutes into it -- so discovery
        # cannot name the market at T=0 even when the venue is already
        # trading it. Measured: first authenticated two-sided book at +545.6s
        # into a 900s window. Computing the slug removes that dependency
        # entirely; it costs one subscription seat and no lookup.
        _forced = [x for x in rolling_window_slugs() if x not in slugs]
        if _forced:
            slugs = list(slugs) + _forced
            print("PMUS_WS_STATUS " + json.dumps(
                {"forced_window_subscribe": _forced,
                 "reason": "deterministic slug; discovery cannot name a "
                           "BTC15m window at its open"},
                separators=(",", ":")), flush=True)
        cycle += 1
        # Bound memory the same way and at the same cadence as disk. Runs AFTER
        # the plan so the newly-chosen seats are protected from their own sweep.
        try:
            # RUNS BEFORE prune_state, on its own schedule. prune_state keeps a
            # market for two hours after its last frame because admission reads
            # trades_1h off it; a 15m product leaves eight retired windows
            # inside that grace period, and each would still be holding a
            # ladder. Selection, not idleness, is what releases rungs.
            ladder_keep = ladder_markets()
            if ladder_keep or any("ladder_history" in (v or {})
                                  for v in mstate.values() if isinstance(v, dict)):
                _spl = shadow_policy_log()
                if _spl is not None:
                    _scored = _spl.rollover(
                        keep=ladder_markets(sports=False)
                        if ladder_sports() else ladder_keep)
                    if _scored:
                        print("PMUS_SHADOW_POLICY " + json.dumps(
                            _spl.emit_document(_scored),
                            separators=(",", ":"), default=str), flush=True)
                    # SETTLEMENT, OFF THE EVENT LOOP. This block runs
                    # inside `async def run`, so a synchronous GET here
                    # blocks the websocket exactly as long as it takes --
                    # the collector's default timeout is 15s and four
                    # pending windows would be a minute of lost capture.
                    # It therefore goes to the SAME side worker and the
                    # SAME busy-flag pattern that schedule_status and
                    # schedule_shadow_tick already use, with a short
                    # explicit timeout. Capture outranks reconciliation.
                    schedule_settlement(_spl)
                released = drop_stale_ladders(mstate, ladder_keep)
                if released:
                    print("PMUS_WS_STATUS " + json.dumps(
                        {"ladder_release": {"markets": released,
                                            "retaining": sorted(ladder_keep)}},
                        separators=(",", ":"), default=str), flush=True)
            pruned = prune_state(mstate, set(slugs) | set(protected_now))
            if pruned["evicted_idle"] or pruned["evicted_over_cap"]:
                print("PMUS_WS_STATUS " + json.dumps(
                    {"state_prune": pruned}, separators=(",", ":"),
                    default=str), flush=True)
        except Exception as exc:                  # noqa: BLE001
            print("PMUS_WS_STATUS " + json.dumps(
                {"state_prune": {"error": f"{type(exc).__name__}:{str(exc)[:120]}"}}),
                flush=True)
        FRESHNESS.set_subscribed(slugs)
        side_state.update({"slugs": list(slugs), "discovery": dict(discovery_diag),
                           "l5_alloc": l5_alloc})
        append(root, {"kind": "recorder_start",
                      "t": datetime.now(timezone.utc).isoformat(),
                      "subscribed": slugs, "read_only": True,
                      "discovery": discovery_diag,
                      "note": "subscribe/heartbeat frames only; no order "
                              "path exists in this worker"})
        return slugs, discovery_diag, protected_now

    # ---- persistent subscriptions (PMUS_WS_PERSISTENT_SUBS=1; else inert)
    persist = persistent_subs()
    max_session_s = persist_max_session_s()
    disc_pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="pmus-disc") if persist else None
    disc_fut = None        # discovery running on disc_pool while connected
    carry = None           # a plan made while connected, for the next connect
    plan_at = 0.0
    last_frame_wall: Optional[float] = None
    dedup = FrameDedup()
    ledger = SubLedger()
    pstats = {"adds": 0, "sub_frames": 0, "unsub_frames": 0, "refreshes": 0,
              "discoveries_connected": 0, "folds": 0, "venue_errors": 0,
              "sub_rejected": 0, "unsub_verified": False}
    # run-lifetime: what the venue has taught this process
    learned = {"max_subs": None,      # lowered when a subscribe is refused
               "unsub_off": None,     # why unsubscribe was abandoned
               "hb_off": False}       # the venue refused our heartbeat frame
    last_sent: dict = {"kind": None, "mono": 0.0, "kinds": {}}

    def note_sent(kind: str) -> None:
        t = time.monotonic()
        last_sent["kind"], last_sent["mono"] = kind, t
        last_sent["kinds"][kind] = t

    def eff_max_subs() -> int:
        m = persist_max_subs()
        return m if learned["max_subs"] is None else min(m, learned["max_subs"])

    def unsub_abandon(why: str, markets: Iterable[str]) -> None:
        if learned["unsub_off"] is None:
            learned["unsub_off"] = str(why)[:200]
            print("PMUS_WS_ALARM " + json.dumps(
                {"kind": "unsubscribe_disabled", "why": learned["unsub_off"],
                 "markets": sorted(markets)[:24],
                 "labels": "no further unsubscribe frames in this process; "
                           "dead subscriptions are dropped by a full "
                           "refresh instead (the behaviour without "
                           + PERSIST_UNSUB_ENV + ")"},
                separators=(",", ":")), flush=True)
    # BOOT is a gap too: its start is the last heartbeat the previous
    # process wrote (None when there is none); it is closed by the first
    # frame of the first session, like every other gap.
    gap_open: Optional[dict] = {
        "start": last_heartbeat_epoch(root), "disconnected_at": None,
        "reasons": ["boot"], "markets": set()} if persist else None

    def open_gap(reason: str) -> None:
        nonlocal gap_open
        now = time.time()
        if gap_open is None:
            gap_open = {"start": last_frame_wall if last_frame_wall
                        is not None else now, "disconnected_at": now,
                        "reasons": [], "markets": set()}
        if len(gap_open["reasons"]) < 20:
            gap_open["reasons"].append(str(reason)[:160])
        gap_open["markets"] |= ledger.on_socket()

    def close_gap(end: float) -> None:
        nonlocal gap_open
        rec = gap_record(gap_open, end)
        gap_open = None
        append(root, rec)
        if md_cap is not None:
            md_cap.mark_session("gap", rec)
        print("PMUS_WS_GAP " + json.dumps(rec, separators=(",", ":"),
                                          default=str), flush=True)

    while deadline is None or time.monotonic() < deadline:
        cap = int(os.getenv(MAX_MARKETS_ENV, "24"))
        if carry is not None:
            # planned while still connected (or moments before an error):
            # reconnect straight away, no gateway read while blind
            targets, slugs, discovery_diag, protected_now = carry
            carry = None
            _late = [x for x in rolling_window_slugs() if x not in slugs]
            if _late:
                slugs = list(slugs) + _late
        else:
            sweep_cycle()
            if disc_fut is not None:
                # a discovery was already in flight when the socket dropped
                _fut, disc_fut = disc_fut, None
                try:
                    targets = await _fut
                except Exception:                 # noqa: BLE001
                    targets = discover_universe()
            else:
                targets = discover_universe()
            slugs, discovery_diag, protected_now = plan_cycle(targets)
            plan_at = time.monotonic()
        ledger = SubLedger()
        try:
            headers = auth_headers(os.environ[KEY_ENV].strip(),
                                   os.environ[SECRET_ENV].strip())
            _conn_kw = {"close_timeout": persist_close_timeout_s()} \
                if persist else {}
            async with websockets.connect(
                    WS_URL, additional_headers=headers,
                    max_size=8 * 1024 * 1024, **_conn_kw) as ws:
                backoff = 1.0
                chunk = int(os.getenv(SUB_CHUNK_ENV, str(DEFAULT_SUB_CHUNK)))
                if persist and slugs and \
                        sub_frames_for(len(slugs), chunk) > eff_max_subs():
                    # more frames than the venue accepts on one connection
                    # are CERTAIN to be refused; larger frames are the only
                    # way to carry the plan
                    _fit = -(-len(slugs) // max(1, eff_max_subs() // 2))
                    print("PMUS_WS_STATUS " + json.dumps(
                        {"persist_chunk_raised": {
                            "from": chunk, "to": _fit, "markets": len(slugs),
                            "max_subs": eff_max_subs()}},
                        separators=(",", ":")), flush=True)
                    chunk = _fit
                frames = ledger.add(slugs, chunk) if persist \
                    else subscribe_frames(slugs, chunk)
                for _b in ledger.batches:
                    _b["initial"] = True
                for frame in frames:
                    await ws.send(json.dumps(guard_outbound(frame)))
                if persist and frames:
                    note_sent("subscribe")
                session_start = time.monotonic()
                FRESHNESS.set_subscribed(slugs)
                FRESHNESS.set_connected(True)
                health.new_session(time.time())
                if md_cap is not None:
                    md_cap.mark_session("connect", {"subscribed": len(slugs)})
                session_reason = "rediscover"
                last_hb_sent = time.monotonic()
                frames_logged = 0
                print("PMUS_WS_CONN " + json.dumps(
                    {"kind": "connect", "subscribed": len(slugs),
                     "subscribe_frames": len(frames), "chunk": chunk,
                     "starved_reconnects": starved_reconnects},
                    separators=(",", ":")), flush=True)
                rollover_at = next_window_boundary()
                next_disc_at = session_start + rediscover_s + PERSIST_HTTP_PAD_S
                last_idle = session_start
                last_rx_mono = session_start
                overlap: set = set()
                pending_first: dict = {}
                pstats["sub_frames"] += len(frames) if persist else 0
                if gap_open is not None:
                    gap_open["connected_at"] = time.time()
                    gap_open["markets"] |= set(slugs)
                while deadline is None or time.monotonic() < deadline:
                    recv_timeout = 15.0
                    if persist:
                        # THE SOCKET STAYS OPEN. The timer and the window
                        # boundary only START a discovery (on its own
                        # thread); its result is applied to this socket.
                        _boundary = rollover_at is not None and \
                            time.time() >= rollover_at
                        if _boundary:
                            rollover_at = next_window_boundary()
                        if disc_fut is None and (
                                _boundary or time.monotonic() >= next_disc_at):
                            disc_fut = loop.run_in_executor(
                                disc_pool, discover_universe)
                        if disc_fut is not None and disc_fut.done():
                            _fut, disc_fut = disc_fut, None
                            try:
                                targets = _fut.result()
                            except Exception as exc:  # noqa: BLE001
                                # keep the socket and the previous targets;
                                # the forced windows below need no gateway
                                print("PMUS_WS_STATUS " + json.dumps(
                                    {"persist_discovery_error":
                                     f"{type(exc).__name__}:{str(exc)[:120]}"}),
                                    flush=True)
                            pstats["discoveries_connected"] += 1
                            sweep_cycle()
                            _want, discovery_diag, protected_now = \
                                plan_cycle(targets)
                            plan_at = time.monotonic()
                            cap = int(os.getenv(MAX_MARKETS_ENV, "24"))
                            _allow = persist_unsub() and \
                                learned["unsub_off"] is None and \
                                not ledger.unsub_ineffective
                            _max_subs = eff_max_subs()
                            _dec = persist_decision(
                                ledger.on_socket(), _want, cap)
                            _sp = slot_plan(ledger, _want, _dec["add"],
                                            _max_subs, chunk, _allow,
                                            _dec["limit"])
                            _why = _sp["why"] if _sp["refresh"] else (
                                "max_session" if time.monotonic()
                                - session_start > max_session_s else None)
                            slugs = list(_want)
                            if _why:
                                # ONE real reconnect with exactly the wanted
                                # set; the plan is carried so nothing is
                                # read from the gateway while disconnected
                                carry = (targets, slugs, discovery_diag,
                                         protected_now)
                                pstats["refreshes"] += 1
                                session_reason = "persist_refresh:" + _why
                                break
                            _now = time.time()
                            _rel = _sp["release"] + _sp["fold"]
                            _un_dead = [f for _b in _sp["release"]
                                        for f in ledger.release(_b, _now)]
                            _un_fold = [f for _b in _sp["fold"]
                                        for f in ledger.release(_b, _now)]
                            _n_before = len(ledger.batches)
                            _subs = ledger.add(_sp["subscribe"], chunk)
                            _seq = sum(len(_b["rids"])
                                       for _b in ledger.batches)
                            for _b in ledger.batches[_n_before:]:
                                _b["seq"] = _seq
                            _unsub = _un_dead + _un_fold
                            # fully dead frames go first, so the venue never
                            # holds more than the limit even momentarily; a
                            # folded frame is released AFTER its replacement
                            # whenever a slot is free for that
                            _order = _un_dead + (
                                _subs + _un_fold if _sp["sub_first"]
                                else _un_fold + _subs)
                            for _f in _order:
                                await ws.send(json.dumps(guard_outbound(_f)))
                                note_sent(next(iter(_f)))
                            pstats["unsub_frames"] += len(_unsub)
                            pstats["sub_frames"] += len(_subs)
                            pstats["adds"] += len(_dec["add"])
                            pstats["folds"] += len(_sp["fold"])
                            overlap = ledger.overlap_slugs()
                            for _s in _dec["add"]:
                                pending_first[_s] = time.monotonic()
                            _on_now = ledger.on_socket()
                            _pd = {"on_socket": len(_on_now),
                                   "wanted": len(slugs),
                                   "dead": len(_on_now - set(slugs)),
                                   "limit": _dec["limit"],
                                   "sub_slots": ledger.live_frames(),
                                   "max_subs": _max_subs,
                                   "session_s": round(time.monotonic()
                                                      - session_start, 1),
                                   "dup_dropped": dedup.dropped,
                                   "unsub_ineffective":
                                   ledger.unsub_ineffective,
                                   "unsub_disabled": learned["unsub_off"],
                                   **pstats}
                            discovery_diag = {**discovery_diag, "persist": _pd}
                            side_state["discovery"] = dict(discovery_diag)
                            # one line per applied discovery: it replaces
                            # the per-cycle PMUS_WS_CONN pair as the place
                            # the capture counters are visible
                            print("PMUS_WS_SUB " + json.dumps(
                                {"kind": "incremental" if _subs or _unsub
                                 else "steady",
                                 "added": _dec["add"],
                                 "subscribe_frames": len(_subs),
                                 "unsubscribe_frames": len(_unsub),
                                 "released": sorted(
                                     x for _b in _sp["release"]
                                     for x in _b["slugs"]),
                                 "folded_frames": sum(
                                     len(_b["rids"]) for _b in _sp["fold"]),
                                 "resubscribed": len(_sp["subscribe"])
                                 - len(_dec["add"]),
                                 "fold_order": (
                                     "subscribe_first" if _sp["sub_first"]
                                     else "unsubscribe_first")
                                 if _sp["fold"] else None,
                                 **_pd, "counts": health.counts,
                                 "md_capture": md_cap.stats()
                                 if md_cap is not None else None},
                                separators=(",", ":"), default=str),
                                flush=True)
                            next_disc_at = time.monotonic() + rediscover_s \
                                + PERSIST_HTTP_PAD_S
                        if disc_fut is not None:
                            recv_timeout = 0.05
                        else:
                            recv_timeout = min(recv_timeout, max(
                                0.05, next_disc_at - time.monotonic()))
                            if rollover_at is not None:
                                recv_timeout = min(recv_timeout, max(
                                    0.05, rollover_at - time.time()))
                    else:
                        if time.monotonic() - session_start > rediscover_s:
                            break                 # reconnect w/ fresh targets
                        if rollover_at is not None and \
                                time.time() >= rollover_at:
                            # a new window just opened: resubscribe NOW
                            # rather than arriving minutes into a market that
                            # is already trading. O(1) per frame, exact at
                            # the boundary.
                            break
                    try:
                        raw = await asyncio.wait_for(ws.recv(),
                                                     timeout=recv_timeout)
                        recv_wall_ns = time.time_ns()
                        recv_mono_ns = time.monotonic_ns()
                    except asyncio.TimeoutError:
                        # In persistent mode the short timeouts are timer
                        # wake-ups, not silence. IDLE means what it means on
                        # the reconnect path: no frame for 15 s. (LIVE
                        # 2026-12-07: a wake-up on a BUSY socket was taken
                        # for idle once per discovery and the keep-alive
                        # frame sent then is the one frame this process
                        # sends at the moments the venue answered
                        # {"error":"invalid_message"} -- 12 of the 30 error
                        # frames of that session.)
                        if persist and recv_timeout < 15.0 and \
                                time.monotonic() - max(
                                    last_idle, last_rx_mono) < PERSIST_IDLE_S:
                            continue              # a scheduling wake-up only
                        last_idle = time.monotonic()
                        heartbeat_file(root, messages=msgs,
                                       subscribed=len(slugs))
                        if time.monotonic() - last_hb_sent >= IDLE_HEARTBEAT_S \
                                and not learned["hb_off"]:
                            # keep-alive on an idle socket (venue guidance)
                            await ws.send(json.dumps(guard_outbound({"heartbeat": {}})))
                            last_hb_sent = time.monotonic()
                            note_sent("heartbeat")
                        schedule_status(True)
                        if should_reconnect_starved(
                                health, live_events_of(discovery_diag),
                                time.time(), starved_reconnects):
                            starved_reconnects += 1
                            session_reason = "starved"
                            break                 # fresh subscriptions
                        continue
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        msg = {"raw": str(raw)[:2000]}
                    if persist:
                        last_rx_mono = recv_mono_ns / 1e9
                        last_frame_wall = recv_wall_ns / 1e9
                        if gap_open is not None:
                            close_gap(last_frame_wall)   # before the frame
                        if ledger.released and isinstance(msg, Mapping):
                            _b = ledger.note_frame_rid(
                                msg.get("requestId") or msg.get("request_id"),
                                last_frame_wall)
                            if _b is not None:
                                overlap = ledger.overlap_slugs()
                                unsub_abandon(
                                    "frames still arrive under a released "
                                    "request_id", _b["slugs"])
                                print("PMUS_WS_ALARM " + json.dumps(
                                    {"kind": "unsubscribe_ineffective",
                                     "markets": sorted(_b["slugs"]),
                                     "labels": "frames still arrive under a "
                                               "released request_id; no "
                                               "further releases this "
                                               "session; markets counted "
                                               "against the cap again"},
                                    separators=(",", ":")), flush=True)
                        if overlap or pending_first:
                            _slug = frame_slug(msg)
                            if _slug in pending_first:
                                print("PMUS_WS_SUB " + json.dumps(
                                    {"kind": "first_frame", "slug": _slug,
                                     "after_s": round(
                                         time.monotonic()
                                         - pending_first.pop(_slug), 3)},
                                    separators=(",", ":")), flush=True)
                                _nb = [b for b in ledger.live_batches()
                                       if _slug in b["slugs"]]
                                if _nb and ledger.released and \
                                        not pstats["unsub_verified"] and \
                                        _nb[-1].get("seq", 0) > eff_max_subs():
                                    # data under a subscription the venue
                                    # would have refused had the released
                                    # ones still counted
                                    pstats["unsub_verified"] = True
                                    print("PMUS_WS_SUB " + json.dumps(
                                        {"kind": "unsub_verified",
                                         "slug": _slug,
                                         "frames_sent_this_session":
                                         _nb[-1]["seq"],
                                         "max_subs": eff_max_subs(),
                                         "sub_slots": ledger.live_frames()},
                                        separators=(",", ":")), flush=True)
                            if _slug in overlap and \
                                    dedup.is_duplicate(*frame_identity(msg)):
                                continue          # same frame, other sub
                    if md_cap is not None:
                        md_cap.offer(msg, recv_wall_ns, recv_mono_ns)
                    if isinstance(msg, dict) and "heartbeat" in msg:
                        await ws.send(json.dumps(guard_outbound({"heartbeat": {}})))
                        last_hb_sent = time.monotonic()
                    kind = classify_frame(msg)
                    health.note(kind, time.time())
                    if kind in ("book", "trade"):
                        starved_reconnects = 0
                    if frames_logged < FRAME_LOG_FIRST or kind == "error":
                        frames_logged += 1
                        print("PMUS_WS_FRAME " + json.dumps(
                            {"kind": kind, "n": msgs + 1,
                             "frame": json.dumps(msg, default=str)[:600]},
                            separators=(",", ":")), flush=True)
                    _wrote = append(root, {"kind": "ws",
                                  "t": datetime.now(timezone.utc).isoformat(),
                                  "msg": msg})
                    msgs += 1
                    if persist and kind == "error" and \
                            isinstance(msg, Mapping):
                        pstats["venue_errors"] += 1
                        _ei = venue_error_info(msg, ledger, last_sent,
                                               time.monotonic())
                        _eb = ledger.batch_of(_ei["request_id"])
                        _act = "none"
                        _refresh = False
                        if _ei["attributed_to"] == "subscribe":
                            # the venue refused this subscribe: its markets
                            # are NOT being recorded
                            pstats["sub_rejected"] += 1
                            if ledger.released and \
                                    learned["unsub_off"] is None:
                                unsub_abandon(
                                    "subscribe refused after a release: "
                                    "unsubscribe did not free a slot ("
                                    + _ei["error"] + ")", _eb["slugs"])
                            elif _ei["max_subs_error"] and \
                                    not _eb.get("initial"):
                                learned["max_subs"] = max(2, min(
                                    eff_max_subs(), ledger.live_frames()
                                    - len(_eb["rids"])))
                            if _eb.get("initial"):
                                # a reconnect would send the same burst
                                _eb["rejected"] = True
                                _act = "alarm_only"
                            else:
                                ledger.drop(_eb)
                                _refresh = True
                                _act = "refresh"
                        elif _ei["attributed_to"] == "unsubscribe":
                            _back = [_eb] if _eb is not None else \
                                ledger.released_since(
                                    time.time() - PERSIST_ERROR_ATTRIB_S)
                            for _b in _back:
                                ledger.restore(_b)
                            overlap = ledger.overlap_slugs()
                            unsub_abandon(
                                "venue error after an unsubscribe frame ("
                                + _ei["error"] + ")",
                                [x for _b in _back for x in _b["slugs"]])
                            _act = "unsubscribe_disabled"
                        elif _ei["attributed_to"] == "heartbeat":
                            learned["hb_off"] = True
                            _act = "client_heartbeat_disabled"
                        print("PMUS_WS_VENUE_ERROR " + json.dumps(
                            {**_ei, "action": _act,
                             "max_subs": eff_max_subs(),
                             "session_s": round(time.monotonic()
                                                - session_start, 1),
                             "n": msgs},
                            separators=(",", ":"), default=str), flush=True)
                        if _refresh:
                            carry = (targets, slugs, discovery_diag,
                                     protected_now)
                            pstats["refreshes"] += 1
                            session_reason = "persist_refresh:sub_rejected"
                            break
                    proc_t0 = time.monotonic()
                    apply_events(mstate, msg, time.time())
                    # after the tape write (and the ladder fold): freshness
                    # advances only on a SUCCESSFUL write; in-memory only
                    FRESHNESS.note_frame(msg, _wrote is not False, mstate)
                    schedule_shadow_tick()
                    if msgs % 200 == 0:
                        heartbeat_file(root, messages=msgs,
                                       subscribed=len(slugs))
                    if status_every > 0 and not side_busy["status"] and \
                            time.monotonic() - last_status >= status_every:
                        # fast intra-cycle L5 allocation (issue #167
                        # comment 5524827113): re-rank the CURRENT
                        # subscribed slugs on CURRENT evidence every
                        # status tick — the expensive per-market shadow
                        # follows activity between discovery cycles. No
                        # resubscribe, no planner-state mutation.
                        if l5_alloc is not None:
                            try:
                                from src import pmus_priority_queue as pq
                                new_alloc = set(pq.allocate_l5(
                                    slugs, mstate, targets=targets))
                                fast_realloc_count += 1
                                discovery_diag = {
                                    **discovery_diag,
                                    "l5_fast_realloc_count":
                                    fast_realloc_count,
                                    "l5_fast_realloc_changed":
                                    new_alloc != l5_alloc}
                                l5_alloc = new_alloc
                            except Exception as exc:
                                discovery_diag = {
                                    **discovery_diag,
                                    "l5_fast_realloc_error":
                                    str(exc)[:80]}
                            side_state.update({"discovery": dict(discovery_diag),
                                               "l5_alloc": l5_alloc})
                        schedule_status(True)
                    health.note_proc(time.monotonic() - proc_t0)
                # venue guidance: release subscriptions explicitly before
                # the socket closes so a key never accumulates orphaned
                # subscriptions across the reconnect cadence
                unsubscribed = 0
                for _rid in ([r for b in ledger.live_batches()
                              if not b.get("rejected") for r in b["rids"]]
                             if persist else
                             [f["subscribe"]["request_id"] for f in frames]):
                    try:
                        await ws.send(json.dumps(guard_outbound({"unsubscribe": {"request_id": _rid}})))
                        unsubscribed += 1
                    except Exception:                 # noqa: BLE001
                        break
                if md_cap is not None:
                    md_cap.mark_session("disconnect", {"reason": session_reason})
                print("PMUS_WS_CONN " + json.dumps(
                    {"kind": "disconnect", "reason": session_reason,
                     "unsubscribed": unsubscribed,
                     "duration_s": round(time.monotonic() - session_start, 1),
                     "counts": health.counts,
                     "md_capture": md_cap.stats() if md_cap is not None else None,
                     "starved_reconnects": starved_reconnects},
                    separators=(",", ":"), default=str), flush=True)
                FRESHNESS.set_connected(False)
                if persist:
                    open_gap(session_reason)
        except Exception as exc:
            FRESHNESS.set_connected(False)
            if persist:
                open_gap(f"error:{type(exc).__name__}:{str(exc)[:100]}")
                if carry is None and plan_at and \
                        time.monotonic() - plan_at < rediscover_s:
                    # the plan is still fresh: reconnect on it instead of
                    # reading the gateway while blind (and never more often
                    # than the discovery interval)
                    carry = (targets, slugs, discovery_diag, protected_now)
            if md_cap is not None:
                md_cap.mark_session("disconnect", {"err": str(exc)[:150]})
            append(root, {"kind": "error",
                          "t": datetime.now(timezone.utc).isoformat(),
                          "err": str(exc)[:150], "backoff_s": backoff})
            print("PMUS_WS_STATUS " + json.dumps(
                {**build_status(mstate, False, msgs, len(slugs)),
                 "last_error": str(exc)[:120]},
                separators=(",", ":"), default=str), flush=True)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--minutes", type=float, default=None)
    args = ap.parse_args()
    role = os.getenv("PMUS_SERVICE_ROLE", "").strip()
    if role and role != "ws-recorder":
        raise SystemExit(
            "SERVICE_ROLE_MISMATCH: this image runs the 'ws-recorder' "
            f"worker but the service declares PMUS_SERVICE_ROLE={role!r}")
    if not has_credentials():
        print(json.dumps({"verdict": "NO_CREDENTIALS",
                          "need_env_names": [KEY_ENV, SECRET_ENV],
                          "note": "read-only recorder; fails closed"}))
        return 2
    return asyncio.run(run(args.minutes))


if __name__ == "__main__":
    raise SystemExit(main())
