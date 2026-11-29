"""PRODUCTION SHADOW for spread / total markets (29 Nov, issue #251):
verify, price and log what the trading-first gate WOULD bid -- with no
order path at all.

    PMUS_RN1_MKT_SHADOW=spread,total      (default empty = off: nothing is
                                           constructed, no thread, no read)

Why it cannot place an order: `MarketShadow` is constructed from two READ
callables only (the PMUS public gateway GET and a public international
GET). It never receives the venue, the engine, the book or the guard, it
imports nothing that can submit, and the engine never reads anything back
from it except `status()` for the heartbeat. It is independent of
PMUS_RN1_MARKET_TYPES: with that flag at its default the controller still
trades moneylines only and no line market can enter the slate.

What it does, every PMUS_RN1_MKT_SHADOW_EVERY_S (default 20 s):
  1. games: the public listing (one GET per PMUS_RN1_MKT_SHADOW_SLATE_S,
     default 300 s) -> NBA/NHL/NFL/CBB/CFB games (PMUS_RN1_MKT_SPORTS)
     from 4 h after start to PMUS_RN1_MKT_SHADOW_LEAD_S (default 3600 s)
     before it;
  2. verification: the SAME strict resolver the live path uses
     (pmus_market_hooks.MarketTypes, families / periods / refuse lists and
     all), in its own instance that registers nothing with the engine;
  3. per verified market (at most PMUS_RN1_MKT_SHADOW_MAX, default 16;
     in-play games first, then NFL, NBA, NHL, CFB, CBB; the line nearest
     50/50, one per game and type): one US book read and one
     international book read;
  4. one MKT_SHADOW log row: both books, the conservative fair per side
     (international mid, lowest / highest over the last two samples; no
     fair when the international book is wider than
     PMUS_RN1_MKT_MAX_INTL_SPREAD), the edge at the US touch, the highest
     admissible bid (fair - PMUS_RN1_MKT_SHADOW_EDGE, default 0.02, floored
     to the tick, never at or through the ask), whether joining the touch
     would pass, and the displayed size AHEAD at the would-be price;
  5. MKT_SHADOW_FILL: a MODELLED touch fill of the previous row's
     would-bid (ask at or below it), labelled; nothing was placed.
Everything logged is THEORETICAL.

Request cost and pacing (review 29 Nov). Per tick: one US book read (the
venue's public gateway, counted in the engine's gateway counters) and one
international book read per market; per game one venue event read every
PMUS_RN1_MKT_REFRESH_S (120 s); one listing read every 300 s. At
PMUS_RN1_MKT_SHADOW_MAX=24 and 40 games that is about 1.5 venue reads a
second on average. Every venue read is at least
PMUS_RN1_MKT_SHADOW_MIN_GAP_S (default 0.25 s) after the previous one, so
the shadow can never exceed 4 venue reads a second whatever the latency;
an HTTP 429 or PMUS_RN1_MKT_SHADOW_PAUSE_ERRORS (5) failures in a row stop
all of its reads for PMUS_RN1_MKT_SHADOW_PAUSE_S (300 s)."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from decimal import ROUND_FLOOR, Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from src import pmus_market_hooks as MH
from src import pmus_market_types as MT

ONE = D(1)
SPORT_ORDER = ("nfl", "nba", "nhl", "cfb", "cbb")
CLOB = "https://clob.polymarket.com"


def shadow_kinds(raw: Optional[str] = None) -> Tuple[str, ...]:
    """Kinds PMUS_RN1_MKT_SHADOW names; an unknown word or `moneyline`
    disables the shadow (fail closed, reported by start())."""
    words = tuple(x.strip().lower() for x in (
        os.getenv("PMUS_RN1_MKT_SHADOW", "") if raw is None else raw
    ).split(",") if x.strip())
    if any(w not in ("spread", "total", "team_total") for w in words):
        return ()
    return tuple(dict.fromkeys(words))


def clob_get(path: str, timeout: float = 8.0) -> Any:
    import urllib.request
    req = urllib.request.Request(CLOB + path,
                                 headers={"User-Agent": "research-client"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read())


def _levels(rows: Any, px_key: Any, qty_key: str) -> List[Tuple[D, D]]:
    out = []
    for x in rows or []:
        try:
            p = x[px_key]["value"] if isinstance(x.get(px_key), Mapping) \
                else x[px_key]
            out.append((D(str(p)), D(str(x[qty_key]))))
        except Exception:                                # noqa: BLE001
            continue
    return out


def would_quote(us_bid: D, us_ask: D, us_bids: List[Tuple[D, D]],
                us_asks: List[Tuple[D, D]], fair_lo: Optional[D],
                fair_hi: Optional[D], tick: D, edge: D) -> Dict[str, Any]:
    """Per side: conservative fair, edge at the touch, highest admissible
    bid and the queue ahead of it. Pure."""
    out: Dict[str, Any] = {}
    for side in ("YES", "NO"):
        touch = us_bid if side == "YES" else ONE - us_ask
        ask = us_ask if side == "YES" else ONE - us_bid
        fair = None if fair_lo is None or fair_hi is None else (
            fair_lo if side == "YES" else ONE - fair_hi)
        row: Dict[str, Any] = {"touch": str(touch), "ask": str(ask),
                               "fair": None if fair is None else str(fair)}
        if fair is None:
            row.update(would_px=None, why="no_fair")
            out[side] = row
            continue
        mx = ((fair - edge) / tick).to_integral_value(ROUND_FLOOR) * tick
        mx = min(mx, ask - tick)                 # post-only: never cross
        row["edge_at_touch"] = str(fair - touch)
        row["max_px"] = str(mx)
        row["ticks_vs_touch"] = int((mx - touch) / tick)
        if mx <= 0:
            row.update(would_px=None, why="no_admissible_price")
            out[side] = row
            continue
        px = min(mx, touch) if touch > 0 else mx   # join, never chase above
        row["joins_touch"] = bool(mx >= touch)
        row["would_px"] = str(px)
        row["why"] = "would_bid_at_touch" if mx >= touch else \
            "would_rest_%d_ticks_behind" % int((touch - mx) / tick)
        # displayed size AHEAD at our price (own-side level)
        lv = us_bids if side == "YES" else [(ONE - p, q) for p, q in us_asks]
        ahead = [q for p, q in lv if p == px]
        better = sum((q for p, q in lv if p > px), D(0))
        row["queue_at_px"] = str(ahead[0]) if ahead else None
        row["size_ahead_better_px"] = str(better)
        out[side] = row
    return out


class MarketShadow:
    """Read-only. Holds: two GET callables, a verifier, a log callable."""

    def __init__(self, pm_get: Callable[[str], Any],
                 gamma_get: Callable[[str], Any],
                 clob: Callable[[str], Any], *, kinds: Tuple[str, ...],
                 log: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time):
        self.log = log or (lambda *a, **k: None)
        self.clock = clock
        self.kinds = tuple(kinds)
        # PACING of its own venue reads. The public gateway is limited per
        # source IP and the trading loop's own public reads leave from the
        # same address: every PMUS read this shadow (and its verifier)
        # makes is at least MIN_GAP_S after the one before, and a refused
        # read (HTTP 429) or PAUSE_ERRORS failures in a row stop ALL of its
        # reads for PAUSE_S. The trading loop is never paced by this.
        self.min_gap_s = max(0.0, float(os.getenv(
            "PMUS_RN1_MKT_SHADOW_MIN_GAP_S", "0.25")))
        self.pause_s = float(os.getenv("PMUS_RN1_MKT_SHADOW_PAUSE_S", "300"))
        self.pause_errors = int(os.getenv(
            "PMUS_RN1_MKT_SHADOW_PAUSE_ERRORS", "5"))
        self._pause_until = -1e18
        self._last_read = -1e18
        self._errs = 0
        self._sleep = time.sleep
        self._raw_get = pm_get
        self._pm_get, self._clob = self._paced_get, clob
        pm_get = self._paced_get               # the verifier's reads too
        self.every_s = float(os.getenv("PMUS_RN1_MKT_SHADOW_EVERY_S", "20"))
        self.slate_s = float(os.getenv("PMUS_RN1_MKT_SHADOW_SLATE_S", "300"))
        self.max_markets = int(os.getenv("PMUS_RN1_MKT_SHADOW_MAX", "16"))
        self.edge = D(os.getenv("PMUS_RN1_MKT_SHADOW_EDGE", "0.02"))
        self.lead_s = float(os.getenv("PMUS_RN1_MKT_SHADOW_LEAD_S", "3600"))
        self.book_max_width = float(os.getenv(
            "PMUS_RN1_MKT_BOOK_MAX_WIDTH", "0.08"))
        self.verifier = MH.MarketTypes(
            pm_get, gamma_get, log=None, clock=clock,
            kinds=("moneyline",) + self.kinds, register_siblings=False)
        self.verifier.per_event = 1
        self.stop = False
        self._slate_at = -1e18
        self._hist: Dict[str, list] = {}
        self._prev: Dict[str, Dict[str, Any]] = {}
        self.stats = {"ticks": 0, "rows": 0, "would_bid_at_touch": 0,
                      "modelled_fills": 0, "read_errors": 0, "games": 0,
                      "no_fair": 0, "last_tick_utc": None,
                      "venue_reads": 0, "http_429": 0, "pauses": 0,
                      "ticks_paused": 0}
        self._thread: Optional[threading.Thread] = None

    # ----------------------------------------------------------- pacing
    class Paused(Exception):
        """The shadow is backing off: no venue read is made."""

    def paused(self) -> bool:
        return self.clock() < self._pause_until

    def _pause(self, why: str) -> None:
        self._pause_until = self.clock() + self.pause_s
        self._errs = 0
        self.stats["pauses"] += 1
        self.log("market_shadow_paused", why=why, pause_s=self.pause_s,
                 label="the shadow makes no venue read while paused; "
                       "trading is not affected")

    def _paced_get(self, path: str) -> Any:
        if self.paused():
            raise MarketShadow.Paused("paused")
        wait = self.min_gap_s - (time.monotonic() - self._last_read)
        if wait > 0:
            self._sleep(wait)
        self._last_read = time.monotonic()
        self.stats["venue_reads"] += 1
        try:
            out = self._raw_get(path)
        except Exception as exc:                         # noqa: BLE001
            if getattr(exc, "code", None) == 429:
                self.stats["http_429"] += 1
                self._pause("http_429")
            else:
                self._errs += 1
                if self._errs >= self.pause_errors:
                    self._pause("read_errors")
            raise
        self._errs = 0
        return out

    # ------------------------------------------------------------ slate
    def refresh_slate(self) -> int:
        now = self.clock()
        if now - self._slate_at < self.slate_s:
            return self.stats["games"]
        self._slate_at = now

        def iso(t: float) -> str:
            return datetime.fromtimestamp(t, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ")
        d = self._pm_get(
            "/v1/events?active=true&closed=false&categories=sports&limit=500"
            "&startDateMin=%s&startDateMax=%s" % (
                iso(now - 4 * 3600), iso(now + self.lead_s)))
        evs = d.get("events") if isinstance(d, Mapping) else d
        tg = []
        for ev in evs or []:
            for m in (ev.get("markets") or []) if isinstance(ev, Mapping) \
                    else []:
                slug = str((m or {}).get("slug") or "")
                if slug.startswith("aec-"):
                    tg.append({"slug": slug, "game_start": MT._ts(
                        m.get("gameStartTime") or ev.get("startTime"))})
        self.verifier.note_siblings(tg)
        self.stats["games"] = len(self.verifier._want)
        return self.stats["games"]

    # ------------------------------------------------------------- tick
    def tick(self, sleep: Callable[[float], None] = time.sleep) -> int:
        """One pass. Returns the number of MKT_SHADOW rows logged."""
        self._sleep = sleep
        if self.paused():
            self.stats["ticks_paused"] += 1
            return 0
        self.refresh_slate()
        self.verifier.refresh_once(sleep=sleep)
        now = self.clock()
        # which markets get the read budget: games in play first, then the
        # deepest books (NFL, NBA, NHL, CFB, CBB), then one game after
        # another so a game's spread and total are read together
        rank = {s_: i for i, s_ in enumerate(SPORT_ORDER)}

        def order(t: Mapping[str, Any]) -> tuple:
            parts = str(t["slug"]).split("-")
            gs = t.get("game_start")
            started = gs is not None and now >= float(gs)
            return (0 if started else 1, rank.get(parts[1], 99),
                    float(gs or 0), MT.event_key(t["slug"]) or "", parts[0])
        tg = sorted(self.verifier.targets(), key=order)
        rows = 0
        for t in tg[:max(0, self.max_markets)]:
            slug = t["slug"]
            r = self.verifier.verified(slug)
            if r is None:
                continue
            if self.paused():
                break
            try:
                row = self._row(slug, r, now)
            except MarketShadow.Paused:
                break
            except Exception as exc:                     # noqa: BLE001
                self.stats["read_errors"] += 1
                self.log("MKT_SHADOW", slug=slug, mkt_kind=r["kind"],
                         skipped="read_error:%s" % type(exc).__name__)
                continue
            rows += 1
            self.log("MKT_SHADOW", **row)
        self.stats["ticks"] += 1
        self.stats["rows"] += rows
        self.stats["last_tick_utc"] = datetime.fromtimestamp(
            now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return rows

    def _row(self, slug: str, r: Mapping[str, Any], now: float
             ) -> Dict[str, Any]:
        d = (self._pm_get("/v1/markets/%s/book" % slug) or {}).get(
            "marketData") or {}
        ub = sorted(_levels(d.get("bids"), "px", "qty"), reverse=True)
        ua = sorted(_levels(d.get("offers"), "px", "qty"))
        ib_ = self._clob("/book?token_id=%s" % r["token"]) or {}
        ib = sorted(_levels(ib_.get("bids"), "price", "size"), reverse=True)
        ia = sorted(_levels(ib_.get("asks"), "price", "size"))
        row: Dict[str, Any] = {
            "slug": slug, "mkt_kind": r["kind"], "period": r["period"],
            "line": r["line"], "event": r["event"], "intl": r["intl"],
            "in_play": None if r.get("game_start") is None
            else bool(now >= float(r["game_start"])),
            "us_state": d.get("state"),
            "us_bid": str(ub[0][0]) if ub else None,
            "us_ask": str(ua[0][0]) if ua else None,
            "us_bid_qty": str(ub[0][1]) if ub else None,
            "us_ask_qty": str(ua[0][1]) if ua else None,
            "intl_bid": str(ib[0][0]) if ib else None,
            "intl_ask": str(ia[0][0]) if ia else None,
            "intl_bid_qty": str(ib[0][1]) if ib else None,
            "intl_ask_qty": str(ia[0][1]) if ia else None,
            "label": "SHADOW: would-quote only; nothing placed; "
                     "THEORETICAL"}
        self._modelled_fill(slug, row, ub, ua)
        if not ub or not ua or ua[0][0] <= ub[0][0]:
            self._prev.pop(slug, None)
            return dict(row, skipped="no_two_sided_us_book")
        lo = hi = None
        why = None
        if not ib or not ia or ia[0][0] <= ib[0][0]:
            why = "no_two_sided_intl_book"
            self._hist.pop(slug, None)
        else:
            width = ia[0][0] - ib[0][0]
            row["intl_width"] = str(width)
            if float(width) > self.verifier.max_intl_spread + 1e-9:
                why = "intl_book_too_wide"
                self._hist.pop(slug, None)
            else:
                mid = (ib[0][0] + ia[0][0]) / 2
                h = self._hist.setdefault(slug, [])
                h.append((now, mid))
                del h[:-2]
                if len(h) < 2 or now - h[0][0] > 3 * self.every_s:
                    why = "fair_not_settled"      # needs two fresh samples
                else:
                    lo, hi = min(x[1] for x in h), max(x[1] for x in h)
                    row["fair_yes"] = str(mid)
                    row["fair_yes_lo"], row["fair_yes_hi"] = str(lo), str(hi)
        tick = D(str(r.get("us_tick") or "0.01"))
        q = would_quote(ub[0][0], ua[0][0], ub, ua, lo, hi, tick, self.edge)
        # the alternative rule, logged side by side: the international BOOK
        # as the conservative band (YES vs its best bid, NO vs one minus
        # its best ask), any width up to book_max_width
        if ib and ia and ia[0][0] > ib[0][0] and \
                float(ia[0][0] - ib[0][0]) <= self.book_max_width + 1e-9:
            row["would_book"] = would_quote(
                ub[0][0], ua[0][0], ub, ua, ib[0][0], ia[0][0], tick,
                self.edge)
        if why:
            row["no_fair"] = why
            self.stats["no_fair"] += 1
        row["would"] = q
        row["edge_required"] = str(self.edge)
        if any(v.get("joins_touch") for v in q.values()):
            self.stats["would_bid_at_touch"] += 1
        self._prev[slug] = {"t": now, "q": {
            s: v.get("would_px") for s, v in q.items()
            if v.get("joins_touch")}}
        return row

    def _modelled_fill(self, slug: str, row: Dict[str, Any],
                       ub: list, ua: list) -> None:
        prev = self._prev.get(slug) or {}
        if not prev.get("q") or not ub or not ua:
            return
        for side, px in prev["q"].items():
            if px is None:
                continue
            ask = ua[0][0] if side == "YES" else ONE - ub[0][0]
            if ask <= D(px):
                self.stats["modelled_fills"] += 1
                self.log("MKT_SHADOW_FILL", slug=slug, side=side, px=px,
                         mkt_kind=row.get("mkt_kind"), quoted_t=prev["t"],
                         us_bid=row.get("us_bid"), us_ask=row.get("us_ask"),
                         intl_bid=row.get("intl_bid"),
                         intl_ask=row.get("intl_ask"),
                         label="MODELLED touch fill of a shadow would-bid; "
                               "nothing was placed; not P&L")

    # ------------------------------------------------------------ thread
    def _loop(self) -> None:
        while not self.stop:
            try:
                self.tick()
            except Exception as exc:                     # noqa: BLE001
                self.stats["read_errors"] += 1
                self.log("market_shadow_error", err="%s:%s" % (
                    type(exc).__name__, str(exc)[:120]))
            time.sleep(max(1.0, self.every_s))

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="market-shadow")
            self._thread.start()

    def status(self) -> Dict[str, Any]:
        v = self.verifier.status()
        return dict(self.stats, kinds=list(self.kinds),
                    verified=v.get("verified"), events_read=v.get(
                        "events_read"), refused_top=v.get("refused_top"),
                    places_orders=False)


def start(pm_get: Callable[[str], Any], log: Optional[Callable] = None,
          gamma_get: Optional[Callable] = None,
          clob: Optional[Callable] = None) -> Optional[MarketShadow]:
    """A running MarketShadow when PMUS_RN1_MKT_SHADOW names a kind, else
    None. Takes the public-gateway GET only -- never the venue object."""
    raw = os.getenv("PMUS_RN1_MKT_SHADOW", "").strip()
    kinds = shadow_kinds()
    if not kinds:
        if raw and log:
            log("market_shadow_config_error", value=raw,
                effect="shadow off (unknown word)")
        return None
    if gamma_get is None:
        from src import pmus_sports_xv as XV
        gamma_get = XV.gamma_get
    sh = MarketShadow(pm_get, gamma_get, clob or clob_get, kinds=kinds,
                      log=log)
    sh.start()
    if log:
        log("market_shadow_enabled", kinds=list(kinds),
            every_s=sh.every_s, max_markets=sh.max_markets,
            edge=str(sh.edge), sports=list(sh.verifier.sports),
            periods=list(sh.verifier.periods),
            families=None if sh.verifier.families is None
            else sorted(sh.verifier.families), places_orders=False,
            label="SHADOW ONLY: verifies, prices and logs would-quotes for "
                  "spread / total markets; it has no order path")
    return sh
