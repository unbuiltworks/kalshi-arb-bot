"""Liquidity-program discovery + qualification for the two-sided sports bot.

THEORETICAL. Nothing here places, moves or cancels an order, holds a
credential, or talks to any host but the public gateway the caller's
``get_json`` reaches. Program rewards are NEVER counted in P&L: a reward is
only real once credited by the venue and source-accounted.

The pure functions below are COPIED (not imported) from
``src/pmus_incentive_recorder.py`` on
``feat/pmus-sports-incentive-recorder-20261113`` so the probe image does not
pull the collector. Scoring per docs.polymarket.us/incentives/liquidity.md:
per side, ``score = DF ** ticks_from_best * size`` for the levels where
cumulative size walked from the best price first reaches Target Size; with
``maxSpread`` BOTH sides must meet Target Size and have their size-adjusted
price within maxSpread of the mid, or neither side scores.

Size-adjusted price and Max Spread (venue API reference, re-read 2 Dec 2026):
the size-adjusted price of a side is the PRICE LEVEL at which the whole-level
walk reaches Target Size (not a size-weighted average), and the Max Spread
midpoint is halfway between the two size-adjusted prices (not the touch
mid). A second pays iff both sides reach Target Size and the two
size-adjusted prices are at most 2 x maxSpread apart. Results still carry
``mid`` (the touch mid, as before) and now also ``size_adj_mid``.

Pool scope: polymarket.us/rewards says the reward pool is "the total amount
paid out for a time period, shared across the program's markets -- never
summed per market"; the docs call a daily period "a per-day pool on an
event". How it is split between the markets is not published. ``pool_rate_
usd_s`` stays the published pool / period seconds (per-market reading, an
UPPER bound); ``pool_rate_usd_s_event`` / ``rate_usd_s_event_shared`` divide
it by the number of markets of the same event in the programme that the
caller fetched (``M_event_auto``, from ``event_key``), the conservative
central reading. Rewards under $1.00 are not paid (``payable_after_floor``);
the grouping the floor applies to is not published.

Book orientation: the public book is in YES terms. Our YES bid is a YES-book
bid; our NO bid at ``n`` is economically a YES offer at ``1 - n``.
"""
from __future__ import annotations

import math
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

LABEL = "THEORETICAL_NOT_REALIZED"
SYMBOLS_BATCH = 60
SYMBOLS_CAP_GUARD = 100
MIN_GAP_S = 0.5                     # <= 2 rps on the public gateway
LIVE_HOURS_DEFAULT = 3.0
EPS = 1e-9
# Liquidity time-period fields this module understands (every field the
# venue's /v1/incentives payload carried in 40,793 recorded periods on
# 10 Sep 2026 and in the active slate on 27 Nov 2026, plus maxSpread). The
# CFTC rule filing PMX-2026-70 describes OPTIONAL programme terms (an
# executed-notional reward cap, a minimum volume) that no payload has shown
# so far. A period carrying ANY other field may carry such a term, so it is
# not credited as payable (fail closed) until this module is taught it.
KNOWN_PERIOD_KEYS = frozenset((
    "programId", "programType", "start", "rewardPool", "status",
    "discountFactor", "targetSize", "period", "createdAt", "maxSpread",
    # documented TimePeriod field (api-reference/incentives): "ISO 8601 end
    # timestamp (optional; omitted for ongoing programs)". Not a payout term.
    "end"))
import os as _os
UNKNOWN_TERMS_FAIL_CLOSED = _os.getenv(
    "PMUS_REWARD_UNKNOWN_TERMS", "fail_closed").strip().lower() != "ignore"


def unknown_terms(tp: Mapping[str, Any]) -> list:
    """Fields of a time period this module does not understand."""
    return sorted(str(k) for k in tp.keys() if k not in KNOWN_PERIOD_KEYS)


_DATE_RE = None


def event_key(slug: str) -> str:
    """The event a market belongs to, from its slug: the slug without its
    product prefix, up to and including the first YYYY-MM-DD date
    (``astatc-nba-bkn-okc-2026-12-02-3pm-x-gte1`` -> ``nba-bkn-okc-2026-12-02``;
    ``cpceth-eth-above-day-2026-12-02-1560`` -> ``eth-above-day-2026-12-02``).
    A slug without a date is its own event. Heuristic; used only to count
    markets that may share one programme pool."""
    import re
    global _DATE_RE
    if _DATE_RE is None:
        _DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
    s = str(slug or "")
    m = _DATE_RE.search(s)
    if not m:
        return s
    head = s[:m.end()]
    return head.split("-", 1)[1] if "-" in head[:m.start()] else head


def modeled_period_reward(own_score: float, competing_score: float,
                          pool_usd: float, uptime: float = 1.0,
                          pool_divisor: float = 1.0) -> float:
    """MODELED reward of ONE side over one time period: a constant own score
    against a constant competing score on that side, for ``uptime`` of the
    period's seconds (seconds that do not qualify, or forfeit under Max
    Spread, count toward the period and pay nothing). Each side is half of
    the per-second pool (both sides are normalised to 1.0 per snapshot).
    ``pool_divisor``: markets sharing the published pool (1 = per market)."""
    tot = float(own_score) + float(competing_score)
    if own_score <= 0 or tot <= 0:
        return 0.0
    return (float(pool_usd) / max(1.0, float(pool_divisor)) * 0.5 *
            float(own_score) / tot * max(0.0, min(1.0, float(uptime))))


def payable_after_floor(usd: float, floor: float = 1.0) -> float:
    """Venue: "Rewards under $1.00 are not paid out." Apply to the amount of
    the (unpublished) payout grouping; a market-day row is the finest one."""
    return float(usd) if float(usd) >= floor - EPS else 0.0


PAYOUT_GROUPINGS = {
    # one venue row (market x ET date): the finest grouping available
    "row": lambda r: (r.get("slug"), r.get("date")),
    # programme x time period x ET date, summed over markets (UNVERIFIED)
    "program_period_date": lambda r: (r.get("programId"), r.get("period"),
                                      r.get("date")),
    "account_date": lambda r: (r.get("date"),),
}


def payable_by_grouping(items: Iterable[Mapping[str, Any]],
                        grouping: Any = "row", floor: float = 1.0) -> dict:
    """MODELED payout after the $1 floor under a PLUGGABLE grouping (the
    venue does not publish what the floor is aggregated over). ``items``:
    dicts with ``usd`` and the keys the grouping reads (slug, date,
    programId, period). ``grouping``: a name in PAYOUT_GROUPINGS or a
    callable item -> hashable key. Returns totals and per-group detail."""
    key = PAYOUT_GROUPINGS[grouping] if isinstance(grouping, str) \
        else grouping
    groups: dict = defaultdict(float)
    for it in items or ():
        groups[key(it)] += float(it.get("usd") or 0.0)
    paid = {k: payable_after_floor(v, floor) for k, v in groups.items()}
    return {"grouping": grouping if isinstance(grouping, str) else
            "custom", "modeled_usd": sum(groups.values()),
            "payable_usd": sum(paid.values()),
            "groups": len(groups),
            "groups_below_floor": sum(1 for v in groups.values()
                                      if v < floor - EPS),
            "by_group": {str(k): {"usd": groups[k], "payable": paid[k]}
                         for k in groups},
            "label": LABEL}


# ------------------------------------------------- copied from the recorder

def _num(v: Any) -> Optional[float]:
    if isinstance(v, Mapping):
        v = v.get("value") if v.get("value") is not None else v.get("px")
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _ts(s: Any) -> Optional[datetime]:
    if not s or not isinstance(s, str):
        return None
    s = s.strip().replace(" ", "T")
    if s.endswith("+00"):
        s += ":00"
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse_levels(levels: Any) -> list:
    out = []
    for lv in levels or ():
        if not isinstance(lv, Mapping):
            continue
        px = _num(lv.get("px") if "px" in lv else lv.get("price"))
        qty = _num(lv.get("qty") if "qty" in lv else lv.get("size"))
        if px is None or qty is None or qty <= 0 or not (0.0 < px < 1.0):
            continue
        out.append((px, qty))
    return out


def book_sides(book_md: Mapping[str, Any]) -> tuple:
    """(bids, asks) best-first; ``offers`` is authoritative when present."""
    bids = parse_levels(book_md.get("bids"))
    asks = parse_levels(book_md.get("offers") if "offers" in book_md
                        else book_md.get("asks"))
    bids.sort(key=lambda x: -x[0])
    asks.sort(key=lambda x: x[0])
    return bids, asks


def walk_side(levels: list, tick: float, df: float, target: float,
              our_qty: float = 0.0) -> dict:
    if not levels:
        if our_qty <= 0:
            return {"qualifies": False, "reason": "empty_side", "share": 0.0,
                    "others_score": 0.0, "our_score": 0.0,
                    "in_range_size": 0.0, "levels_in_range": 0,
                    "size_adj_px": None, "best": None}
        return {"qualifies": our_qty >= target, "reason": "only_us",
                "share": 1.0 if our_qty >= target else 0.0,
                "others_score": 0.0, "our_score": float(our_qty),
                "in_range_size": float(our_qty), "levels_in_range": 0,
                "size_adj_px": None, "best": None}
    best = levels[0][0]
    cum = float(our_qty)
    others = 0.0
    used = 0
    adj = best
    for i, (px, qty) in enumerate(levels):
        if i > 0 and cum >= target:
            break
        k = int(round(abs(px - best) / tick)) if tick > 0 else 0
        others += (df ** k) * qty
        cum += qty
        used += 1
        adj = px
    qualifies = cum >= target - EPS
    our_score = float(our_qty)
    total = our_score + others
    return {"qualifies": qualifies,
            "reason": None if qualifies else "target_not_met",
            "share": (our_score / total) if (qualifies and total > 0) else 0.0,
            "others_score": others, "our_score": our_score,
            "in_range_size": cum, "levels_in_range": used,
            # the price LEVEL where the walk reaches Target Size (venue rule)
            "size_adj_px": adj if cum > 0 else None,
            "best": best}


def quote_shares(bids: list, asks: list, tick: float, df: float,
                 target: float, q: float,
                 max_spread: Optional[float] = None) -> dict:
    b = walk_side(bids, tick, df, target, q)
    a = walk_side(asks, tick, df, target, q)
    mid = ((bids[0][0] + asks[0][0]) / 2.0) if (bids and asks) else None
    ms_ok, sa_mid = max_spread_check(b, a, max_spread)
    if max_spread is not None and not ms_ok:
        b = {**b, "share": 0.0, "reason": b.get("reason") or "max_spread"}
        a = {**a, "share": 0.0, "reason": a.get("reason") or "max_spread"}
    return {"bid": b, "ask": a, "mid": mid, "size_adj_mid": sa_mid,
            "max_spread_ok": ms_ok}


def max_spread_check(b: Mapping[str, Any], a: Mapping[str, Any],
                     max_spread: Optional[float]) -> tuple:
    """(max_spread_ok, size_adjusted_mid) under the venue rule: both sides
    reach Target Size and each size-adjusted price (the level where the walk
    reaches Target Size) is within ``max_spread`` of the midpoint of the two
    size-adjusted prices (a gap of exactly 2 x max_spread passes).
    ``max_spread`` None -> (None, mid or None): no book-level test."""
    bp, ap = b.get("size_adj_px"), a.get("size_adj_px")
    both = bool(b.get("qualifies") and a.get("qualifies")
                and bp is not None and ap is not None)
    sa_mid = ((bp + ap) / 2.0) if both else None
    if max_spread is None:
        return None, sa_mid
    ok = bool(both and abs(bp - sa_mid) <= max_spread + EPS
              and abs(ap - sa_mid) <= max_spread + EPS)
    return ok, sa_mid


def _max_spread(tp: Mapping[str, Any]) -> Optional[float]:
    v = _num(tp.get("maxSpread"))
    return v if (v is not None and v > 0) else None


def period_pacing(tp: Mapping[str, Any], event_start: Optional[datetime],
                  now: float, event_live: bool,
                  live_hours: float = LIVE_HOURS_DEFAULT) -> tuple:
    """(paying_now, period_seconds, basis) for one liquidity time period."""
    per = str(tp.get("period") or "")
    st = _ts(tp.get("start"))
    nowd = datetime.fromtimestamp(now, timezone.utc)
    if str(tp.get("status") or "active") != "active":
        return False, None, "status_not_active"
    if st and st > nowd:
        return False, None, "not_started"
    en = _ts(tp.get("end"))
    if en is not None and nowd >= en:
        return False, None, "ended"
    if per in ("daily", "daily_event"):
        return True, 86400.0, "daily_24h"
    if per == "live":
        live = event_live or (event_start is not None and nowd >= event_start)
        return live, live_hours * 3600.0, "live_assumed_%gh" % live_hours
    if per == "day_of":
        if event_start is None:
            return False, None, "day_of_no_event_start"
        ok = event_start - timedelta(hours=6) <= nowd < event_start
        return ok, 6 * 3600.0, "day_of_6h"
    if per == "early":
        if event_start is None or st is None:
            return False, None, "early_no_bounds"
        end = event_start - timedelta(hours=6)
        return (nowd < end), max(3600.0, (end - st).total_seconds()), \
            "early_start_to_event_minus_6h"
    return False, None, "unknown_period:%s" % per


def fetch_programs(get_json: Callable, slugs: Iterable[str],
                   batch: int = SYMBOLS_BATCH) -> tuple:
    """{slug: program_row} via repeated ``symbols=`` params (the endpoint's
    pagination loops, so it is never paged). Returns (found, diag)."""
    found: dict = {}
    diag = {"requests": 0, "errors": [], "split": 0}
    slugs = sorted({str(s) for s in slugs if s})

    def query(chunk: list) -> None:
        diag["requests"] += 1
        d = get_json("/v1/incentives?" + "&".join(
            "symbols=" + urllib.parse.quote(s, safe="") for s in chunk))
        progs = (d or {}).get("programs") if isinstance(d, Mapping) else None
        progs = progs if isinstance(progs, list) else []
        if len(progs) >= SYMBOLS_CAP_GUARD and len(chunk) > 1:
            diag["split"] += 1
            h = len(chunk) // 2
            query(chunk[:h])
            query(chunk[h:])
            return
        for p in progs:
            if isinstance(p, Mapping) and p.get("marketSlug"):
                found[str(p["marketSlug"])] = dict(p)

    for i in range(0, len(slugs), batch):
        try:
            query(slugs[i:i + batch])
        except Exception as exc:                              # noqa: BLE001
            diag["errors"].append("%s:%s" % (type(exc).__name__,
                                              str(exc)[:80]))
    return found, diag


def build_program_map(found: Mapping[str, Mapping[str, Any]],
                      event_of: Optional[Mapping[str, str]] = None) -> dict:
    """{slug: {event, instrumentState, eventStartTime, periods:[...]}} for
    liquidity periods only (same shape as the recorder's)."""
    event_of = event_of or {}
    by_prog: dict = defaultdict(set)
    by_prog_ev: dict = defaultdict(set)
    by_prog_auto: dict = defaultdict(set)
    for slug, row in found.items():
        for tp in row.get("timePeriods") or ():
            if not isinstance(tp, Mapping):
                continue
            if tp.get("programType") not in (None, "liquidityProgram"):
                continue
            key = (tp.get("programId"), tp.get("start"))
            by_prog[key].add(slug)
            by_prog_ev[key + (event_of.get(slug, slug),)].add(slug)
            by_prog_auto[key + (event_key(slug),)].add(slug)
    out = {}
    for slug, row in found.items():
        periods = []
        ev = event_of.get(slug, slug)
        for tp in row.get("timePeriods") or ():
            if not isinstance(tp, Mapping):
                continue
            if tp.get("programType") not in (None, "liquidityProgram"):
                continue
            pool = _num(tp.get("rewardPool"))
            df = _num(tp.get("discountFactor"))
            target = _num(tp.get("targetSize"))
            if pool is None or df is None or target is None:
                continue
            key = (tp.get("programId"), tp.get("start"))
            periods.append({
                "programId": tp.get("programId"), "pool": pool,
                "period": tp.get("period"), "df": df, "target": target,
                "maxSpread": _max_spread(tp),
                "maxSpread_raw": tp.get("maxSpread"),
                "status": tp.get("status"), "start": tp.get("start"),
                "end": tp.get("end"),
                "unknown_terms": unknown_terms(tp),
                "M_event": max(1, len(by_prog_ev[key + (ev,)])),
                # markets of the same event (event_key) in this programme
                # period among those FETCHED: a lower bound of the sharing
                # count, so dividing by it is still an upper-bound rate
                "M_event_auto": max(1, len(by_prog_auto[key + (
                    event_key(slug),)])),
                "M_program": max(1, len(by_prog[key])),
            })
        if periods:
            out[slug] = {"event": ev,
                         "instrumentState": row.get("instrumentState"),
                         "eventStartTime": row.get("eventStartTime") or None,
                         "periods": periods}
    return out


# ------------------------------------------------- bot-side helpers (new)

class SpacedGet:
    """Minimum spacing between this module's gateway reads (<= 2 rps)."""

    def __init__(self, get: Callable, gap_s: float = MIN_GAP_S,
                 sleep: Callable = time.sleep,
                 clock: Callable = time.monotonic):
        self.get, self.gap_s, self.sleep, self.clock = get, gap_s, sleep, clock
        self.last: Optional[float] = None
        self.n = 0

    def __call__(self, path: str):
        if self.last is not None:
            wait = self.gap_s - (self.clock() - self.last)
            if wait > 0:
                self.sleep(wait)
        self.last = self.clock()
        self.n += 1
        return self.get(path)


def paying_period(prog: Mapping[str, Any], now: Optional[float] = None,
                  event_live: bool = True) -> Optional[dict]:
    """The paying liquidity period with the highest pool rate (USD/s), as a
    flat dict, or None. ``event_live`` defaults True: the bot only trades
    markets on the live slate."""
    now = time.time() if now is None else now
    est = _ts(prog.get("eventStartTime"))
    best = None
    for p in prog.get("periods") or ():
        if UNKNOWN_TERMS_FAIL_CLOSED and p.get("unknown_terms"):
            continue           # a possible cap / minimum volume: not payable
        paying, secs, basis = period_pacing(p, est, now, event_live)
        if not paying or not secs:
            continue
        rate = p["pool"] / secs
        if best is None or rate > best["pool_rate_usd_s"]:
            best = {"programId": p["programId"], "pool": p["pool"],
                    "period": p["period"], "df": p["df"],
                    "targetSize": p["target"], "maxSpread": p["maxSpread"],
                    "period_s": secs, "pacing": basis,
                    "start": p.get("start"),
                    "pool_rate_usd_s": rate,
                    "pool_rate_usd_s_event":
                        rate / max(1, int(p.get("M_event_auto", 1) or 1)),
                    "M_event": p.get("M_event", 1),
                    "M_event_auto": p.get("M_event_auto", 1),
                    "M_program": p.get("M_program", 1)}
    return best


def legs_within_max_spread(yes_px: float, no_px: float, best_bid: float,
                           best_ask: float, max_spread: Optional[float]
                           ) -> bool:
    """Our YES bid and our NO bid (= a YES offer at 1 - no_px) both within
    maxSpread of the observed mid. No maxSpread -> True.

    BOT POLICY, not the venue rule: the venue's Max Spread is a test of the
    BOOK (size-adjusted prices of both sides, see ``max_spread_check``);
    an order outside this band can still score once the second qualifies."""
    if max_spread is None:
        return True
    mid = (best_bid + best_ask) / 2.0
    return (abs(yes_px - mid) <= max_spread + EPS and
            abs((1.0 - no_px) - mid) <= max_spread + EPS)


def estimate(book_md: Mapping[str, Any], period: Mapping[str, Any],
             q: float, tick: float) -> dict:
    """THEORETICAL qualification + share for Q joined at both touches.
    Note: once our orders rest they are already in the public book, so this
    double-counts our size (understates our share slightly)."""
    bids, asks = book_sides(book_md or {})
    s = quote_shares(bids, asks, tick, period["df"], period["targetSize"], q,
                     period["maxSpread"])
    sb, sa = s["bid"]["share"], s["ask"]["share"]
    return {"qualifies": bool(sb > 0 and sa > 0) if period["maxSpread"]
            else bool(sb > 0 or sa > 0),
            "est_share": round(0.5 * (sb + sa), 6),
            "bid_share": round(sb, 6), "ask_share": round(sa, 6),
            "max_spread_ok": s["max_spread_ok"], "mid": s["mid"],
            "est_usd_per_day_per_market_reading": round(
                period["pool_rate_usd_s"] * 0.5 * (sb + sa) * 86400.0, 4),
            "label": LABEL}


# ------------------------------------------------- reward-first (2026-11-15)
# Venue rule (docs.polymarket.us/incentives/liquidity.md): every second a
# random snapshot; per side, walk from the best price outward, LEVEL BY
# LEVEL, until cumulative raw size reaches targetSize; every order in the
# walked levels scores discountFactor ** ticks_from_best * size, beyond = 0;
# each side normalized to 1.0 per snapshot; payout proportional to score
# share. Rewards < $1.00 are not paid. THEORETICAL estimates only.

def side_score(levels: list, our_px: Optional[float], our_qty: float,
               tick: float, df: float, target: float, is_bid: bool,
               own_resting: float = 0.0) -> dict:
    """Our score share on ONE side with ``our_qty`` resting at ``our_px``.

    ``levels`` best-first [(px, qty)] as the public book shows them.
    ``own_resting`` is the size of our order already in that public book at
    ``our_px``; it is removed first so our order is counted exactly once."""
    return ladder_side_score(levels, [] if our_px is None else
                             [(our_px, our_qty)], tick, df, target, is_bid,
                             [] if our_px is None else [(our_px, own_resting)])


def ladder_side_score(levels: list, proposed: list, tick: float, df: float,
                      target: float, is_bid: bool, own_resting: list) -> dict:
    """Score a complete proposed side, replacing known visible own levels."""
    if tick <= 0:
        raise ValueError("tick must be > 0")
    lv: dict = {}
    ours_by_level: dict = {}
    for px, q in levels:
        k = int(round(px / tick))
        lv[k] = lv.get(k, 0.0) + float(q)
    for px, q in own_resting:
        k = int(round(px / tick))
        lv[k] = max(0.0, lv.get(k, 0.0) - max(0.0, float(q)))
    for px, q in proposed:
        k = int(round(px / tick))
        q = max(0.0, float(q))
        ours_by_level[k] = ours_by_level.get(k, 0.0) + q
        lv[k] = lv.get(k, 0.0) + q
    keys = sorted((k for k, q in lv.items() if q > EPS), reverse=is_bid)
    out = {"inside": False, "qualifies": False, "share": 0.0,
           "our_score": 0.0, "total_score": 0.0, "ticks_from_best": None,
           "in_range_size": 0.0, "levels_in_range": 0, "size_adj_px": None,
           "best": (keys[0] * tick) if keys else None}
    if not keys:
        return out
    best = keys[0]
    cum = total = ours = 0.0
    used = 0
    adj = best
    for i, k in enumerate(keys):
        if i > 0 and cum >= target - EPS:
            break
        t = abs(k - best)
        q = lv[k]
        total += (df ** t) * q
        cum += q
        used += 1
        adj = k
        if ours_by_level.get(k, 0.0) > 0:
            out["inside"] = True
            if out["ticks_from_best"] is None:
                out["ticks_from_best"] = t
            ours += (df ** t) * ours_by_level[k]
    qual = cum >= target - EPS
    out.update(qualifies=qual, our_score=ours, total_score=total,
               share=(ours / total) if (qual and total > 0) else 0.0,
               in_range_size=cum, levels_in_range=used,
               size_adj_px=(adj * tick) if cum > 0 else None)
    return out


def quote_estimate(book_md: Mapping[str, Any], period: Mapping[str, Any],
                   yes_px: Optional[float], no_px: Optional[float],
                   qty: float, tick: float, own_yes: float = 0.0,
                   own_no: float = 0.0, *,
                   yes_qty: Optional[float] = None,
                   no_qty: Optional[float] = None) -> dict:
    """THEORETICAL share / reward rate for our YES bid at ``yes_px`` and our
    NO bid at ``no_px`` (= a YES offer at ``1 - no_px``), ``qty`` each; a
    leg passed as None is not quoted. ``own_*`` = our size already in the
    public book at those prices (removed so it is not double-counted).

    share = 0.5 * (bid_side_share + ask_side_share) (each side is normalized
    to 1.0 per snapshot, so the two sides are equal halves of the pool);
    with maxSpread BOTH sides must qualify and have their size-adjusted
    price within maxSpread of the mid, or neither side scores.
    rate_usd_s = pool_rate_usd_s * share; est_usd_per_day = rate * 86400."""
    yq = qty if yes_qty is None else yes_qty
    nq = qty if no_qty is None else no_qty
    bids, asks = book_sides(book_md or {})
    df, target = float(period["df"]), float(period["targetSize"])
    b = side_score(bids, yes_px, yq if yes_px is not None else 0.0, tick,
                   df, target, True, own_yes)
    a = side_score(asks, None if no_px is None else 1.0 - no_px,
                   nq if no_px is not None else 0.0, tick, df, target,
                   False, own_no)
    return _combine_side_scores(b, a, period, yes_px is not None,
                                no_px is not None)


def ladder_quote_estimate(book_md: Mapping[str, Any], period: Mapping[str, Any],
                          yes_levels: list, no_levels: list, tick: float,
                          own_yes: list, own_no: list) -> dict:
    """Estimate complete replacement ladders. NO prices are contract prices.
    Own levels must be confirmed visible by the caller."""
    bids, asks = book_sides(book_md or {})
    df, target = float(period["df"]), float(period["targetSize"])
    b = ladder_side_score(bids, yes_levels, tick, df, target, True, own_yes)
    a = ladder_side_score(asks, [(1.0-p, q) for p, q in no_levels],
                          tick, df, target, False,
                          [(1.0-p, q) for p, q in own_no])
    return _combine_side_scores(b, a, period, bool(yes_levels), bool(no_levels))


def _combine_side_scores(b: dict, a: dict, period: Mapping[str, Any],
                         has_yes: bool, has_no: bool) -> dict:
    mid = ((b["best"] + a["best"]) / 2.0) if (b["best"] is not None and
                                              a["best"] is not None) else None
    ms = period.get("maxSpread")
    ms = float(ms) if ms not in (None, "", 0) else None
    ms_ok, sa_mid = max_spread_check(b, a, ms)
    sb = b["share"] if ms_ok in (None, True) else 0.0
    sa = a["share"] if ms_ok in (None, True) else 0.0
    share = 0.5 * (sb + sa)
    rate = float(period.get("pool_rate_usd_s") or 0.0) * share
    ev_rate = period.get("pool_rate_usd_s_event")
    ev_rate = rate if ev_rate is None else float(ev_rate) * share
    legs = [x for x, present in ((b, has_yes), (a, has_no)) if present]
    return {"share": round(share, 9), "bid_share": round(sb, 9),
            "ask_share": round(sa, 9),
            "inside_walk": bool(legs) and all(x["inside"] for x in legs),
            "bid_inside": b["inside"], "ask_inside": a["inside"],
            "bid_qualifies": b["qualifies"], "ask_qualifies": a["qualifies"],
            "bid_ticks_from_best": b["ticks_from_best"],
            "ask_ticks_from_best": a["ticks_from_best"],
            "max_spread_ok": ms_ok, "mid": mid, "size_adj_mid": sa_mid,
            "rate_usd_s": rate, "rate_usd_s_event_shared": ev_rate,
            "est_usd_per_hour": round(rate * 3600.0, 6),
            "est_usd_per_day": round(rate * 86400.0, 6), "label": LABEL}


def marginal_ladder_reward(book_md: Mapping[str, Any],
                           period: Mapping[str, Any],
                           yes_levels: list, no_levels: list, tick: float,
                           own_yes: list, own_no: list,
                           side: str, price: float, quantity: float) -> dict:
    """Incremental theoretical reward of adding one order, same snapshot.
    Does not authorize execution or estimate fill losses."""
    if side not in ("YES", "NO") or not (0 < price < 1) or quantity <= 0:
        raise ValueError("invalid candidate")
    before = ladder_quote_estimate(book_md, period, yes_levels, no_levels,
                                   tick, own_yes, own_no)
    y, n = list(yes_levels), list(no_levels)
    (y if side == "YES" else n).append((price, quantity))
    after = ladder_quote_estimate(book_md, period, y, n, tick, own_yes, own_no)
    delta = after["rate_usd_s"] - before["rate_usd_s"]
    return {"before": before, "after": after,
            "incremental_reward_usd_per_hour": delta * 3600,
            "incremental_notional_usd": price * quantity,
            "label": LABEL}


# ------------------------------------------- reward ledger (measurement)
# PMUS_REWARD_LEDGER (engine flag, default off). Pure functions: what OUR
# resting orders actually score in one book snapshot. Nothing here decides
# an order. THEORETICAL throughout.

def paying_periods(prog: Mapping[str, Any], now: float,
                   event_live: bool = True) -> list:
    """EVERY liquidity period of the programme that is paying now (not only
    the richest one, see paying_period). A period carrying a field this
    module does not understand is returned with ``eligible`` False: it is
    measured, never projected as payable."""
    est = _ts(prog.get("eventStartTime"))
    out = []
    for p in prog.get("periods") or ():
        try:
            paying, secs, basis = period_pacing(p, est, now, event_live)
            if not paying or not secs:
                continue
            out.append({"programId": p["programId"], "pool": p["pool"],
                        "period": p["period"], "df": p["df"],
                        "targetSize": p["target"],
                        "maxSpread": p.get("maxSpread"),
                        "period_s": secs, "pacing": basis,
                        "start": p.get("start"),
                        "pool_rate_usd_s": p["pool"] / secs,
                        "pool_rate_usd_s_event": p["pool"] / secs / max(
                            1, int(p.get("M_event_auto", 1) or 1)),
                        "M_event_auto": p.get("M_event_auto", 1),
                        "unknown_terms": list(p.get("unknown_terms") or ()),
                        "eligible": not (UNKNOWN_TERMS_FAIL_CLOSED and
                                         p.get("unknown_terms"))})
        except Exception:                                 # noqa: BLE001
            continue
    return out


def own_side_detail(levels: list, own: list, tick: float, df: float,
                    target: float, is_bid: bool, add: Iterable = ()
                    ) -> dict:
    """One book side as the venue scores it, split into OUR orders and
    everyone else's.

    ``levels`` is the public side best-first [(px, qty)], our own size
    INCLUDED (it rests in that book). ``own`` is [(px, qty)] of our orders
    on this side in the same price terms, each already capped at the size
    the public book shows at that price by the caller. Competing size at a
    level = public size - our size, so our orders are never counted in the
    competitor denominator. The walk is the venue's: from the best price
    outward, level by level, until cumulative RAW size reaches Target Size;
    levels beyond score nothing. ``add``: [(px, qty)] of our orders that
    are NOT in that public book (not shown yet, or hypothetical): their
    size is added to the book and counted as ours."""
    if tick <= 0:
        raise ValueError("tick must be > 0")
    lv: dict = {}
    for px, q in levels:
        k = int(round(px / tick))
        lv[k] = lv.get(k, 0.0) + float(q)
    mine: dict = {}
    for px, q in own:
        k = int(round(px / tick))
        q = max(0.0, float(q))
        if q > 0:
            mine[k] = mine.get(k, 0.0) + q
            lv[k] = max(lv.get(k, 0.0), mine[k])
    for px, q in add:
        k = int(round(px / tick))
        q = max(0.0, float(q))
        if q > 0:
            mine[k] = mine.get(k, 0.0) + q
            lv[k] = lv.get(k, 0.0) + q
    keys = sorted((k for k, q in lv.items() if q > EPS), reverse=is_bid)
    out = {"qualifies": False, "best": (keys[0] * tick) if keys else None,
           "own_levels": [], "own_qty": sum(mine.values()),
           "own_qty_inside": 0.0, "own_score": 0.0, "competing_score": 0.0,
           "competing_size_in_range": 0.0, "in_range_size": 0.0,
           "levels_in_range": 0, "size_adj_px": None, "share": 0.0}
    if not keys:
        return out
    best = keys[0]
    cum = ours = comp = comp_sz = 0.0
    inside = set()
    used = 0
    adj = best
    for i, k in enumerate(keys):
        if i > 0 and cum >= target - EPS:
            break
        t = abs(k - best)
        q = lv[k]
        o = min(q, mine.get(k, 0.0))
        w = df ** t
        ours += w * o
        comp += w * (q - o)
        comp_sz += q - o
        adj = k
        cum += q
        used += 1
        inside.add(k)
    qual = cum >= target - EPS
    for k in sorted(mine, reverse=is_bid):
        t = abs(k - best)
        ins = k in inside
        out["own_levels"].append({
            "px": round(k * tick, 6), "qty": mine[k], "ticks_from_best": t,
            "inside_walk": ins,
            "score": (df ** t) * mine[k] if (ins and qual) else 0.0})
    out.update(qualifies=qual, own_score=ours if qual else 0.0,
               competing_score=comp, competing_size_in_range=comp_sz,
               in_range_size=cum, levels_in_range=used,
               size_adj_px=(adj * tick) if cum > 0 else None,
               own_qty_inside=sum(mine[k] for k in mine if k in inside),
               share=(ours / (ours + comp)) if (qual and ours + comp > 0)
               else 0.0)
    return out


def resting_qualification(book_md: Mapping[str, Any],
                          period: Mapping[str, Any], own_yes: list,
                          own_no: list, tick: float,
                          add_yes: Iterable = (), add_no: Iterable = ()
                          ) -> dict:
    """What our RESTING orders score right now in one programme period.

    ``own_yes`` / ``own_no``: [(contract px, qty)] of our visible resting
    YES bids and NO bids (a NO bid at n is a YES offer at 1 - n). Returns
    the pool share, the size that qualifies, the competing eligible depth
    (our size excluded) and, per own level, whether it is inside the
    Target Size walk and inside maxSpread of the mid. With maxSpread both
    sides must reach Target Size with a size-adjusted price within
    maxSpread of the mid, or NOTHING scores that second. ``add_yes`` /
    ``add_no``: our orders NOT in that book (see own_side_detail)."""
    bids, asks = book_sides(book_md or {})
    df, target = float(period["df"]), float(period["targetSize"])
    b = own_side_detail(bids, list(own_yes), tick, df, target, True,
                        list(add_yes))
    a = own_side_detail(asks, [(1.0 - p, q) for p, q in own_no], tick, df,
                        target, False, [(1.0 - p, q) for p, q in add_no])
    mid = ((b["best"] + a["best"]) / 2.0) if (
        b["best"] is not None and a["best"] is not None) else None
    ms = period.get("maxSpread")
    ms = float(ms) if ms not in (None, "", 0) else None
    ms_ok, sa_mid = max_spread_check(b, a, ms)
    ref_mid = sa_mid if sa_mid is not None else mid
    scoring = ms_ok in (None, True)
    why = None
    if not bids or not asks:
        why = "no_two_sided_book"
    elif ms is not None and not ms_ok:
        why = "max_spread_or_target_not_met"
    sides = {}
    qual_qty = score = 0.0
    for name, s, to_contract in (("YES", b, lambda p: p),
                                 ("NO", a, lambda p: 1.0 - p)):
        ok = scoring and s["qualifies"]
        lv = []
        for o in s["own_levels"]:
            q_ok = ok and o["inside_walk"]
            lv.append({"px": round(to_contract(o["px"]), 6), "qty": o["qty"],
                       "ticks_from_best": o["ticks_from_best"],
                       "inside_walk": o["inside_walk"],
                       # informational: the venue test is of the BOOK
                       # (size-adjusted prices), not of each order
                       "within_max_spread": None if (ms is None or
                                                     ref_mid is None) else
                       bool(abs(o["px"] - ref_mid) <= ms + EPS),
                       "qualifying": q_ok,
                       "score": o["score"] if q_ok else 0.0})
            if q_ok:
                qual_qty += o["qty"]
                score += o["score"]
        sides[name] = {"share": s["share"] if ok else 0.0,
                       "side_reaches_target": s["qualifies"],
                       "own_qty": s["own_qty"],
                       "own_score": s["own_score"] if ok else 0.0,
                       "competing_score": s["competing_score"],
                       "competing_size_in_range":
                           s["competing_size_in_range"],
                       "in_range_size": s["in_range_size"],
                       "size_adj_px": s["size_adj_px"], "levels": lv}
    share = 0.5 * (sides["YES"]["share"] + sides["NO"]["share"])
    rate = float(period.get("pool_rate_usd_s") or 0.0) * share
    ev_rate = period.get("pool_rate_usd_s_event")
    return {"share": share, "sides": sides, "mid": mid,
            "size_adj_mid": sa_mid,
            "max_spread": ms, "max_spread_ok": ms_ok, "why": why,
            "resting_qty": b["own_qty"] + a["own_qty"],
            "qualifying_qty": qual_qty, "own_score": score,
            "competing_score": b["competing_score"] + a["competing_score"],
            "competing_size_in_range": b["competing_size_in_range"] +
            a["competing_size_in_range"],
            "rate_usd_s": rate,
            "rate_usd_s_event_shared": rate if ev_rate is None else
            float(ev_rate) * share,
            "label": LABEL}


# ------------------------------------------- pool reporting (PMUS_RC5_*)

def pool_class(pool: Any) -> str:
    """"positive" (pool > 0), "zero", or "unknown" (missing, not a number,
    negative). Reporting only: no eligibility rule reads this."""
    v = _num(pool)
    if v is None or v != v or v < 0:
        return "unknown"
    return "positive" if v > 0 else "zero"


def pool_counts(periods: Iterable[Any]) -> dict:
    """{paying_positive_pool, paying_zero_pool, paying_unknown_pool} over
    paying periods (flat dicts with "pool")."""
    n = {"positive": 0, "zero": 0, "unknown": 0}
    for per in periods:
        n[pool_class(per.get("pool") if isinstance(per, Mapping)
                     else None)] += 1
    return {"paying_positive_pool": n["positive"],
            "paying_zero_pool": n["zero"],
            "paying_unknown_pool": n["unknown"]}


def programme_pool_counts(progs: Iterable[Any]) -> dict:
    """{positive, zero, unknown} over programme-map entries: positive when
    any period's pool is > 0, zero when every known pool is 0."""
    n = {"positive": 0, "zero": 0, "unknown": 0}
    for pr in progs:
        cl = [pool_class(p.get("pool")) for p in (
            pr.get("periods") or ()) if isinstance(p, Mapping)] \
            if isinstance(pr, Mapping) else []
        n["positive" if "positive" in cl else
          "zero" if "zero" in cl else "unknown"] += 1
    return n
