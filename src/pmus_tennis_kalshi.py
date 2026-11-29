"""Kalshi public order book as the independent tennis fair (29 Nov 2026).

Default OFF. Active only with BOTH PMUS_RN1_TENNIS=1 and
PMUS_RN1_TENNIS_KALSHI=1. With either flag off, no caller reaches this module
and the controller behaves exactly as before.

WHY (analysis/l5/sports/MORNING_COVERAGE_20261129.md). On 29 Nov the US venue
listed no ATP or WTA main-tour matches, and the international venue listed
few of the ATP Challenger and ITF matches. Kalshi listed 31 of 35 ATP
Challenger matches, mapped one-to-one with names and price verified. Its
spread was 1c at the median and its mid sat 0c from the US mid at the
median.

Kalshi does NOT lead the US venue: it had already moved for 59% of US moves,
against 83.5% for the international venue. So it is used only as a
CONSERVATIVE fair, never as a signal.

Every function here can only REFUSE; nothing raises a limit, and the 2c edge
rule is applied by the controller to the band this module returns.

(a) mapping `resolve`: the Kalshi event of the US league's own series. Both
    players must match one-to-one by their full order-free name words; a
    surname alone never matches. UNIQUE-MATCH GATE (review 30 Nov): EXACTLY
    ONE same-player event may exist across the series within +/- 2 days of
    the US date; its scheduled start (occurrence_datetime - START_OFFSET)
    must be within pmus_tennis.start_match_tol_s() of a US start field, and
    its competition class (series + product_metadata) must be unambiguous
    and agree with the US class when the US market states one
    (pmus_tennis.class_why). The ticker returned is that of the US YES
    player.
(b) settlement `SETTLEMENT` plus `settlement_why`: read from the Kalshi
    market's OWN rule text at resolve time, never assumed. The text must say
    the market resolves on a win "after a ball has been played", and its
    walkover clause must be the one the table expects. The US text must
    carry the official-winner retirement clause (pmus_tennis.us_settlement_ok).
    Kalshi ITF pays a walkover at $0.50 against the US last fair price, so it
    is compatible in play only. pmus_tennis.open_why already refuses every
    pre-match opening, and `fair` refuses an ITF fair before the match as a
    second line.
(c) quality `fair`: the quote must be two-sided, spread <= MAX_SPREAD
    (0.03), size at both bests >= MIN_DEPTH contracts, read <= MAX_AGE_S (5 s)
    ago, mid inside 5c..95c, and the mid within MAX_GAP (0.10) of the US mid
    (an orientation check by price). The band is mid +/- max(half the spread,
    MIN_BAND), so the YES side is priced from at most the Kalshi bid and the
    NO side from at least the Kalshi ask.
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from src import pmus_tennis as TN

#: US league -> Kalshi series that may list its singles matches.
SERIES: Dict[str, Tuple[str, ...]] = {
    "atp": ("KXATPMATCH", "KXATPCHALLENGERMATCH"),
    "wta": ("KXWTAMATCH", "KXWTACHALLENGERMATCH"),
    "itfme": ("KXITFMATCH",),
    "itfwo": ("KXITFWMATCH",),
}
#: per-series settlement as read on 29 Nov; re-verified from each market's
#: own text at resolve time. walkover: what a match that never starts pays.
#: in_play_only: the walkover rule differs from the US (last fair price).
SETTLEMENT: Dict[str, Dict[str, Any]] = {
    "KXATPMATCH": {"walkover": "fair price", "in_play_only": False},
    "KXATPCHALLENGERMATCH": {"walkover": "fair price", "in_play_only": False},
    "KXWTAMATCH": {"walkover": "fair price", "in_play_only": False},
    "KXWTACHALLENGERMATCH": {"walkover": "fair price",
                             "in_play_only": False},
    "KXITFMATCH": {"walkover": "$0.50", "in_play_only": True},
    "KXITFWMATCH": {"walkover": "$0.50", "in_play_only": True},
}
WIN_CLAUSE = "after a ball has been played"
WALKOVER_CLAUSE = "walkover, forfeiture, or any other cancellation"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"


def _f(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def enabled() -> bool:
    return os.getenv("PMUS_RN1_TENNIS", "0").strip() == "1" and \
        os.getenv("PMUS_RN1_TENNIS_KALSHI", "0").strip() == "1"


# Review 29 Nov: every gate below can be TIGHTENED by its variable, never
# loosened past the reviewed value (spread <= 3c, depth >= 100, age <= 5 s,
# gap <= 10c, band >= 0.5c).
def max_spread() -> float:
    return min(0.03, _f("PMUS_RN1_TENNIS_KALSHI_MAX_SPREAD", "0.03"))


def min_depth() -> float:
    return max(100.0, _f("PMUS_RN1_TENNIS_KALSHI_MIN_DEPTH", "100"))


def max_age_s() -> float:
    return min(5.0, _f("PMUS_RN1_TENNIS_KALSHI_MAX_AGE_S", "5"))


def min_band() -> float:
    return max(0.005, _f("PMUS_RN1_TENNIS_KALSHI_MIN_BAND", "0.005"))


def max_gap() -> float:
    return min(0.10, _f("PMUS_RN1_TENNIS_KALSHI_MAX_GAP", "0.10"))


def frozen_s() -> float:
    """Review 30 Nov: the quote age is measured from OUR receipt time (the
    /markets payload carries no book timestamp), so a cached or repeated
    payload would look fresh. A Kalshi top of book (prices, sizes, volume)
    unchanged for longer than this while the US mid moved >= 1c is refused.
    Tighten-only (<= 30 s)."""
    return min(30.0, _f("PMUS_RN1_TENNIS_KALSHI_FROZEN_S", "30"))


def unchanged_max_s() -> float:
    """An in-play Kalshi top of book unchanged for longer than this is
    refused whatever the US book did. Review 30 Nov: default 60 s (was
    300 s); on the 29 Nov ATP Challenger tri-venue frames (20 markets,
    13.7 in-play market-hours) a book unchanged > 60 s was 0.41% of in-play
    time and removed 0% of the fair-available and edge-passing side-seconds
    (analysis/l5/sports/coverage/kalshi_unchanged_cutoff.py). Tighten-only
    (<= 60 s)."""
    return min(60.0, _f("PMUS_RN1_TENNIS_KALSHI_UNCHANGED_MAX_S", "60"))


def series_of(ticker: Any) -> str:
    return str(ticker or "").split("-", 1)[0]


def kalshi_date(event_ticker: Any) -> Optional[datetime]:
    """26NOV29 in SERIES-26NOV29GUNILK -> 2026-11-29 (UTC midnight)."""
    try:
        part = str(event_ticker).split("-")[1][:7]
        return datetime.strptime(part, "%y%b%d").replace(tzinfo=timezone.utc)
    except (IndexError, ValueError):
        return None


#: UNIQUE-MATCH GATE: scheduled start = the market's occurrence_datetime
#: minus this. Verified 29 Nov on 19 ATP Challenger matches (occurrence
#: time = the US question's scheduled UTC time + 3 h in 17/19, the other two
#: within 25 min of the US gameStartTime). A series with no verified offset
#: is refused (kalshi_start_rule_unverified).
START_OFFSET: Dict[str, timedelta] = {
    "KXATPCHALLENGERMATCH": timedelta(hours=3)}
#: series -> competition class (pmus_tennis.MAIN / CHALLENGER / OTHER)
SERIES_CLASS: Dict[str, str] = {
    "KXATPMATCH": TN.MAIN, "KXATPCHALLENGERMATCH": TN.CHALLENGER,
    "KXWTAMATCH": TN.OTHER, "KXWTACHALLENGERMATCH": TN.OTHER,
    "KXITFMATCH": TN.OTHER, "KXITFWMATCH": TN.OTHER}


def kalshi_class(km: Mapping[str, Any], ev: Mapping[str, Any]
                 ) -> Optional[str]:
    """Class from the series AND the event's product_metadata.competition;
    None (ambiguous) unless both are present and agree. (The rule text is
    checked against the series by settlement_why.)"""
    ser = SERIES_CLASS.get(series_of(km.get("ticker")))
    comp = " ".join(str((ev.get("product_metadata") or {}).get(
        "competition") or "").split()).lower()
    if not ser or not comp:
        return None
    if comp.startswith("atp challenger"):
        c = TN.CHALLENGER
    elif comp.startswith("atp "):
        c = TN.MAIN
    elif comp.startswith(("itf", "wta")):
        c = TN.OTHER
    else:
        return None
    return c if c == ser else None


def settlement_why(km: Mapping[str, Any]) -> Optional[str]:
    """Why this Kalshi market's own rule text is not the verified one."""
    ser = series_of(km.get("ticker"))
    row = SETTLEMENT.get(ser)
    if row is None:
        return "kalshi_series_settlement_unverified"
    prim = " ".join(str(km.get("rules_primary") or "").split()).lower()
    sec = " ".join(str(km.get("rules_secondary") or "").split()).lower()
    if WIN_CLAUSE not in prim or "doubles" in prim + sec:
        return "kalshi_win_clause_missing"
    # review 30 Nov: the competition named by the rule text must be the
    # series' own (a Challenger series names a Challenger event, a main
    # tour series does not)
    if ("CHALLENGER" in ser) != ("challenger" in prim):
        return "kalshi_competition_mismatch"
    if WALKOVER_CLAUSE not in sec:
        return "kalshi_walkover_clause_missing"
    pays = sec.split(WALKOVER_CLAUSE, 1)[1][:120]
    if row["walkover"] not in pays:
        return "kalshi_walkover_pays_otherwise"
    other = "$0.50" if row["walkover"] == "fair price" else "fair price"
    if other in pays:
        return "kalshi_walkover_ambiguous"
    return None


def resolve(slug: str, pm_market: Optional[Mapping[str, Any]],
            events: List[Mapping[str, Any]],
            info: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Kalshi ticker pricing the US YES player of `slug`, or None.
    `events`: Kalshi events of this league's series with nested markets."""
    info = {} if info is None else info
    lg = TN.league_of(slug)
    if lg not in SERIES:
        info["why"] = "kalshi_no_series_for_league"
        return None
    if not pm_market or not TN.us_settlement_ok(pm_market):
        info["why"] = "us_settlement_unverified"
        return None
    pl = TN.us_players(pm_market)
    if not pl or any("/" in p for p in pl):
        info["why"] = "us_players_unreadable"
        return None
    yes_w, no_w = TN.words(pl[0]), TN.words(pl[1])
    if len(yes_w) < 2 or len(no_w) < 2 or yes_w == no_w:
        info["why"] = "us_names_not_full"
        return None
    t0 = TN._when(pm_market.get("gameStartTime"))
    if t0 is None:
        info["why"] = "us_start_unknown"
        return None
    day0 = t0.replace(hour=0, minute=0, second=0, microsecond=0)
    # UNIQUE-MATCH GATE (review 30 Nov): every same-player event of the
    # league's series within +/- CANDIDATE_DAYS is a candidate; exactly one
    # may exist, and it must then pass start, class and settlement.
    hits, evs = [], []
    for ev in events or []:
        evt = str(ev.get("event_ticker") or "")
        if series_of(evt) not in SERIES[lg]:
            continue
        kd = kalshi_date(evt)
        if kd is None or abs(kd - day0) > timedelta(days=TN.CANDIDATE_DAYS):
            continue
        ms = [m for m in ev.get("markets") or []
              if m.get("status") in ("active", "open")]
        if len(ms) != 2:
            continue
        wa, wb = TN.words(ms[0].get("yes_sub_title")), \
            TN.words(ms[1].get("yes_sub_title"))
        if wa == yes_w and wb == no_w:
            hits.append(ms[0])
            evs.append(ev)
        elif wb == yes_w and wa == no_w:
            hits.append(ms[1])
            evs.append(ev)
    if len(hits) != 1:
        info["why"] = "kalshi_not_listed" if not hits else \
            "kalshi_ambiguous_%d" % len(hits)
        return None
    why = settlement_why(hits[0])
    if why:
        info["why"] = why
        return None
    ser = series_of(hits[0].get("ticker"))
    off = START_OFFSET.get(ser)
    if off is None:
        info["why"] = "kalshi_start_rule_unverified"
        return None
    occ = TN._when(hits[0].get("occurrence_datetime"))
    if occ is None:
        info["why"] = "kalshi_start_unknown"
        return None
    if not TN.start_ok(occ - off, TN.us_times(pm_market)):
        info["why"] = "kalshi_start_drift"
        return None
    cw = TN.class_why(TN.us_class(slug, pm_market),
                      kalshi_class(hits[0], evs[0]))
    if cw:
        info["why"] = "kalshi_" + cw
        return None
    info["why"] = None
    info["in_play_only"] = SETTLEMENT[series_of(hits[0]["ticker"])][
        "in_play_only"]
    return str(hits[0]["ticker"])


def fair(q: Optional[Mapping[str, Any]], now: float, us_bid: Any,
         us_ask: Any, *, live: bool, in_play_only: bool
         ) -> Tuple[Optional[Dict[str, float]], Optional[str]]:
    """({"mid","lo","hi","spread"}, None) or (None, why). Pure."""
    if not q:
        return None, "kalshi_no_quote"
    if in_play_only and not live:
        return None, "kalshi_walkover_rule_differs_prematch"
    try:
        b, a = float(q["bid"]), float(q["ask"])
        bs, as_ = float(q["bid_size"]), float(q["ask_size"])
        age = now - float(q["t"])
    except (KeyError, TypeError, ValueError):
        return None, "kalshi_quote_unreadable"
    if age > max_age_s() or age < -1.0:
        return None, "kalshi_stale"
    if not (0 < b < a < 1):
        return None, "kalshi_one_sided"
    sp = a - b
    if sp > max_spread() + 1e-9:
        return None, "kalshi_wide"
    if min(bs, as_) < min_depth():
        return None, "kalshi_thin"
    mid = (a + b) / 2
    if not 0.05 <= mid <= 0.95:
        return None, "kalshi_fair_outside_band"
    try:
        ub, ua = float(us_bid), float(us_ask)
    except (TypeError, ValueError):
        return None, "us_book_unreadable"
    if not ua > ub:
        return None, "us_book_unreadable"
    if abs((ub + ua) / 2 - mid) > max_gap() + 1e-9:
        return None, "kalshi_venues_disagree"
    band = max(sp / 2, min_band())
    return {"mid": mid, "lo": mid - band, "hi": mid + band,
            "spread": sp}, None


#: optional public-read meter: called with the path of EVERY Kalshi GET,
#: before it is sent (review 30 Nov: the engine wires its keyless
#: gateway meter here, so PMUS_TWO_SIDED_PUBLIC_RPS_MAX sees Kalshi reads).
#: Counting only; never the signed budget or the request scheduler. A
#: meter that raises is ignored.
METER: Optional[Callable[[str], None]] = None
#: the per-request timeout of every Kalshi GET (seconds)
TIMEOUT_S = 4.0


def _metered(get_json: Callable[[str], Any]) -> Callable[[str], Any]:
    def run(path: str) -> Any:
        m = METER
        if m is not None:
            try:
                m(path)
            except Exception:                             # noqa: BLE001
                pass
        return get_json(path)
    return run


def _get(path: str, timeout: float = TIMEOUT_S) -> Any:
    import json
    import urllib.request
    req = urllib.request.Request(KALSHI + path,
                                 headers={"Accept": "application/json",
                                          "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


class Reader:
    """Read-only Kalshi poller: series listings (slow) and batched top of
    book (fast) for the tickers of noted markets. No key, GETs only."""

    def __init__(self, get_json: Callable[[str], Any] = _get, *,
                 clock: Callable[[], float] = time.time,
                 list_ttl_s: float = 600.0, poll_s: float = 1.0):
        self.get, self.clock = _metered(get_json), clock
        self.list_ttl, self.poll_s = list_ttl_s, poll_s
        self._lists: Dict[str, Tuple[float, list]] = {}
        self.pending: Dict[str, Mapping[str, Any]] = {}
        self.mapped: Dict[str, Optional[Dict[str, Any]]] = {}
        self.top: Dict[str, Dict[str, Any]] = {}
        self.stats = {"polls": 0, "errors": 0, "last_err": None}
        self._fail_streak = 0
        self._mapped_t: Dict[str, float] = {}
        # ticker -> (signature, time it last changed); kept across drops so
        # a payload that reappears unchanged is not taken as new
        self._chg: Dict[str, Tuple[tuple, float]] = {}
        # ticker -> (change time, US mid seen first after that change)
        self._us_ref: Dict[str, Tuple[float, float]] = {}
        self._lock = threading.Lock()
        self._th: Optional[threading.Thread] = None
        self.stop = False

    def note(self, slug: str, pm_market: Mapping[str, Any]) -> None:
        with self._lock:
            mp = self.mapped.get(slug)
            if mp is None:
                self.pending[slug] = pm_market
            elif not mp.get("ticker") and self.clock() - \
                    self._mapped_t.get(slug, 0.0) >= (
                        60.0 if str(mp.get("why") or "").startswith("error")
                        else self.list_ttl):
                # review 29 Nov: a refused / failed mapping is retried
                # (after the listing TTL, or 60 s after an error), never
                # kept as a permanent miss; it stays refused meanwhile
                self.pending[slug] = pm_market

    def events(self, series: str) -> list:
        hit = self._lists.get(series)
        if hit and self.clock() - hit[0] < self.list_ttl:
            return hit[1]
        rows: list = []
        cursor = ""
        for _ in range(10):
            d = self.get(f"/events?series_ticker={series}&status=open"
                         f"&with_nested_markets=true&limit=200"
                         + (f"&cursor={cursor}" if cursor else "")) or {}
            rows.extend(d.get("events") or [])
            cursor = d.get("cursor") or ""
            if not cursor:
                break
        self._lists[series] = (self.clock(), rows)
        return rows

    def resolve_pending(self) -> None:
        with self._lock:
            todo = list(self.pending.items())
            self.pending.clear()
        for slug, m in todo:
            info: Dict[str, Any] = {}
            try:
                evs = [e for s in SERIES.get(TN.league_of(slug), ())
                       for e in self.events(s)]
                tk = resolve(slug, m, evs, info)
            except Exception as exc:                      # noqa: BLE001
                tk, info["why"] = None, f"error:{type(exc).__name__}"
            self.mapped[slug] = {**info, "ticker": tk}
            self._mapped_t[slug] = self.clock()

    def poll_once(self) -> None:
        self.resolve_pending()
        want = sorted({v["ticker"] for v in self.mapped.values()
                       if v and v.get("ticker")})
        ok = True
        for i in range(0, len(want), 50):
            chunk = want[i:i + 50]
            try:
                d = self.get("/markets?tickers=" + ",".join(chunk)) or {}
                now = self.clock()
                for km in d.get("markets") or []:
                    if km.get("status") not in ("active", "open"):
                        self.top.pop(str(km.get("ticker")), None)
                        continue
                    try:
                        tk = str(km["ticker"])
                        q = {"bid": float(km["yes_bid_dollars"]),
                             "ask": float(km["yes_ask_dollars"]),
                             "bid_size": float(km["yes_bid_size_fp"]),
                             "ask_size": float(km["yes_ask_size_fp"]),
                             "t": now}
                        sig = (q["bid"], q["ask"], q["bid_size"],
                               q["ask_size"], str(km.get("volume_fp",
                                                   km.get("volume"))))
                        old = self._chg.get(tk)
                        q["chg"] = old[1] if old and old[0] == sig else now
                        self._chg[tk] = (sig, q["chg"])
                        self.top[tk] = q
                    except (KeyError, TypeError, ValueError):
                        self.top.pop(str(km.get("ticker")), None)
                self.stats["polls"] += 1
                seen = {str(km.get("ticker")) for km in
                        d.get("markets") or []}
                for tk in chunk:
                    if tk not in seen:
                        self.top.pop(tk, None)
            except Exception as exc:                      # noqa: BLE001
                ok = False
                self.stats["errors"] += 1
                self.stats["last_err"] = f"{type(exc).__name__}"[:60]
                # Kalshi unreachable: the old quotes are DROPPED, never
                # reused (the 5 s age gate would refuse them anyway)
                for tk in chunk:
                    self.top.pop(tk, None)
        self._fail_streak = 0 if ok else min(self._fail_streak + 1, 6)

    def fair(self, slug: str, us_bid: Any, us_ask: Any, *, live: bool
             ) -> Tuple[Optional[Dict[str, float]], Optional[str]]:
        mp = self.mapped.get(slug)
        if not mp or not mp.get("ticker"):
            return None, (mp or {}).get("why") or "kalshi_unmapped"
        tk = mp["ticker"]
        q = self.top.get(tk)
        now = self.clock()
        why = self.frozen_why(tk, q, now, us_bid, us_ask)
        if why:
            return None, why
        return fair(q, now, us_bid,
                    us_ask, live=live,
                    in_play_only=bool(mp.get("in_play_only", True)))

    def frozen_why(self, tk: str, q: Optional[Mapping[str, Any]],
                   now: float, us_bid: Any, us_ask: Any) -> Optional[str]:
        """Fail closed when freshness cannot be shown by change: receipt
        time alone does not prove a quote is live."""
        if not q:
            return None                          # fair() refuses it
        try:
            chg = float(q["chg"])
            um = (float(us_bid) + float(us_ask)) / 2
        except (KeyError, TypeError, ValueError):
            return "kalshi_change_unknown"
        ref = self._us_ref.get(tk)
        if ref is None or ref[0] != chg:
            self._us_ref[tk] = ref = (chg, um)
        still = now - chg
        if still > unchanged_max_s():
            return "kalshi_book_unchanged"
        if still > frozen_s() and abs(um - ref[1]) >= 0.01 - 1e-9:
            return "kalshi_book_frozen_while_us_moved"
        return None

    def _run(self) -> None:
        # never raises out (a dead thread = no fresh quotes = refused);
        # paced at poll_s, backing off to 64x on consecutive failures
        while not self.stop:
            try:
                self.poll_once()
            except Exception as exc:                      # noqa: BLE001
                self._fail_streak = min(self._fail_streak + 1, 6)
                self.stats["errors"] += 1
                self.stats["last_err"] = f"{type(exc).__name__}"[:60]
            time.sleep(self.poll_s * (2 ** self._fail_streak))

    def start(self) -> None:
        if self._th is None:
            self._th = threading.Thread(target=self._run, daemon=True,
                                        name="kalshi-tennis")
            self._th.start()


_READER: Optional[Reader] = None


def reader() -> Reader:
    """The process reader, started on first use (flag on only)."""
    global _READER
    if _READER is None:
        _READER = Reader()
        _READER.start()
    return _READER
