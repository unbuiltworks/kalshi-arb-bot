"""PRE-GAME, SHARP-ODDS-ANCHORED quoting for the sports lane (owner
2026-11-18: "build the pre-game sharp odds mode").

WHY. Live two-sided quoting has no edge: a resting bid fills when the price
is moving through it (measured 10.6c completion drift vs ~7c quoted margin),
and the legs left unpaired lost 37 of 37 against ~18 implied. This mode
quotes only BEFORE a game, around the de-vigged price of a sharp sportsbook
(Pinnacle first), so the bot rests where the sharp market says the price is,
not where the thin Polymarket book happens to sit, and leaves before the
in-play adverse selection starts.

THIS MODULE IS PURE apart from `OddsClient.fetch`, which GETs The Odds API
(https://api.the-odds-api.com/v4) with the key read from ODDS_API_KEY. The
key is never logged, never placed in a returned value, and errors are
reported by type/status only (an HTTP error string can carry the URL).
Nothing here places, cancels or authorizes an order.

THE RULES (defaults are the owner-agreed spec; every one is an env knob):
  fair        Pinnacle h2h, de-vigged multiplicatively; else the median of
              the de-vigged probabilities across the books returned. Odds
              older than SHARP_MAX_ODDS_AGE_S -> no fair -> no quote.
  window      game starts between now + SHARP_CUTOFF_S (5 min) and
              now + SHARP_MAX_LEAD_S (6 h).
  match       YES = the market's long side team; the sportsbook event must
              have exactly the same two team names and a commence time within
              SHARP_MATCH_TOL_S of gameStartTime. Anything else: no quote.
  quote       YES bid = fair - margin, NO bid = (1 - fair) - margin
              (pair <= 1 - 2*margin, ~$0.94). Post-only: never at/through
              the opposite touch.
  underpriced if a side's ASK is >= SHARP_EDGE below its fair, quote that
              side alone (a one-sided, +EV-vs-sharp entry), at no more than
              fair - SHARP_UNDERPRICED_MARGIN, and do NOT quote the other side
              (it is overpriced vs sharp).
  residual    a leg left unpaired is HELD only while its cost is at least
              SHARP_HOLD_EDGE below the side's current fair; otherwise it may
              be completed only at a pair cost <= SHARP_COMPLETE_MAX.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import ROUND_FLOOR, Decimal as D
from statistics import median
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

ONE = D(1)
ODDS_BASE = "https://api.the-odds-api.com/v4"
KEY_ENV = "ODDS_API_KEY"

#: Polymarket slug sport code -> The Odds API sport key (moneyline / h2h).
#: Tennis keys are per-tournament and change weekly, so they are not in v1.
SPORT_KEYS: Dict[str, str] = {
    "nba": "basketball_nba",
    "nhl": "icehockey_nhl",
    "nfl": "americanfootball_nfl",
    "cbb": "basketball_ncaab",
    "wcbb": "basketball_wncaab",
    "cfb": "americanfootball_ncaaf",
}


def _env_d(name: str, default: str) -> D:
    try:
        return D(str(os.getenv(name, default)).strip())
    except Exception:                                    # noqa: BLE001
        return D(default)


MARGIN = _env_d("PMUS_SHARP_MARGIN", "0.03")
EDGE = _env_d("PMUS_SHARP_EDGE", "0.025")
UNDERPRICED_MARGIN = _env_d("PMUS_SHARP_UNDERPRICED_MARGIN", "0.02")
HOLD_EDGE = _env_d("PMUS_SHARP_HOLD_EDGE", "0.01")
COMPLETE_MAX = _env_d("PMUS_SHARP_COMPLETE_MAX", "0.98")
CUTOFF_S = float(os.getenv("PMUS_SHARP_CUTOFF_S", "300"))
MAX_LEAD_S = float(os.getenv("PMUS_SHARP_MAX_LEAD_S", "21600"))
MATCH_TOL_S = float(os.getenv("PMUS_SHARP_MATCH_TOL_S", "1800"))
MAX_ODDS_AGE_S = float(os.getenv("PMUS_SHARP_MAX_ODDS_AGE_S", "900"))


# ------------------------------------------------------------ fair value
def devig(decimal_odds: Iterable[Any]) -> Optional[List[D]]:
    """Multiplicative de-vig: implied 1/o, normalised to sum 1. None on any
    unusable price (<= 1.0, missing, unparsable)."""
    try:
        prices = [D(str(o)) for o in decimal_odds]
        if any(not p.is_finite() or p <= ONE for p in prices):
            return None
        inv = [ONE / p for p in prices]
    except Exception:                                    # noqa: BLE001
        return None
    if len(inv) < 2 or any(x <= 0 or x >= 1 for x in inv):
        return None
    s = sum(inv)
    return [x / s for x in inv]


def _ts(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")
                                      ).timestamp()
    except ValueError:
        return None


def _h2h(book: Mapping[str, Any], devig_fn: Any = None
         ) -> Optional[Tuple[Dict[str, D], float]]:
    for mk in book.get("markets") or []:
        if not isinstance(mk, Mapping) or mk.get("key") != "h2h":
            continue
        outs = [o for o in mk.get("outcomes") or [] if isinstance(o, Mapping)]
        if len(outs) != 2:                     # draws (3-way) are not ours
            return None
        names = [norm(o.get("name")) for o in outs]
        if not all(names) or len(set(names)) != 2:
            return None
        probs = (devig_fn or devig)([o.get("price") for o in outs])
        if probs is None:
            return None
        upd = _ts(mk.get("last_update") or book.get("last_update"))
        return ({norm(o.get("name")): p for o, p in zip(outs, probs)},
                upd or 0.0)
    return None


def fair_from_event(event: Mapping[str, Any], *, now: float,
                    prefer: str = "pinnacle", devig_fn: Any = None
                    ) -> Optional[Dict[str, Any]]:
    """{team(normalised): prob, ...} plus its source and age, or None."""
    books = [b for b in event.get("bookmakers") or [] if isinstance(b, Mapping)]
    pref = [b for b in books if b.get("key") == prefer]
    for b in pref:
        got = _h2h(b, devig_fn)
        if got and 0 <= now - got[1] <= MAX_ODDS_AGE_S:
            return {"probs": got[0], "source": prefer,
                    "age_s": round(now - got[1], 1)}
    fresh = []
    for b in books:
        got = _h2h(b, devig_fn)
        if got and 0 <= now - got[1] <= MAX_ODDS_AGE_S:
            fresh.append(got)
    if not fresh:
        return None
    teams = set(fresh[0][0])
    if any(set(f[0]) != teams for f in fresh):
        return None
    probs = {t: D(str(median(f[0][t] for f in fresh))) for t in teams}
    s = sum(probs.values())
    return {"probs": {t: p / s for t, p in probs.items()},
            "source": "median_of_%d" % len(fresh),
            "age_s": round(now - min(f[1] for f in fresh), 1)}


def raw_books(event: Mapping[str, Any], *, now: float, outcomes: int = 2,
              limit: int = 8) -> List[Dict[str, Any]]:
    """RAW h2h decimal prices of every fresh book of one feed event, for
    offline re-computation of de-vig rules (PMUS_SHARP_LOG_RAW_ODDS):
    [{"book", "age_s", "prices": {normalised outcome name: price}}]. Only
    books with exactly `outcomes` distinct named outcomes and a fresh
    last_update. Read-only; never used for a fair."""
    out: List[Dict[str, Any]] = []
    for b in event.get("bookmakers") or []:
        if not isinstance(b, Mapping):
            continue
        for mk in b.get("markets") or []:
            if not isinstance(mk, Mapping) or mk.get("key") != "h2h":
                continue
            outs = [o for o in mk.get("outcomes") or []
                    if isinstance(o, Mapping)]
            names = [norm(o.get("name")) for o in outs]
            upd = _ts(mk.get("last_update") or b.get("last_update"))
            if len(outs) != outcomes or not all(names) or \
                    len(set(names)) != outcomes or upd is None or \
                    not 0 <= now - upd <= MAX_ODDS_AGE_S:
                continue
            try:
                prices = {n: str(D(str(o.get("price"))))
                          for n, o in zip(names, outs)}
            except Exception:                            # noqa: BLE001
                continue
            out.append({"book": str(b.get("key")),
                        "age_s": round(now - upd, 1), "prices": prices})
            break
    out.sort(key=lambda r: (r["book"] != "pinnacle", r["book"]))
    return out[:max(0, limit)]


def raw_yes(market: Mapping[str, Any], events: Iterable[Mapping[str, Any]],
            *, now: float) -> Optional[Dict[str, Any]]:
    """{"yes": feed name of the market's YES team, "books": raw_books} for
    a two-way moneyline, or None."""
    if not is_moneyline(market):
        return None
    ev = match_event(market, events)
    teams = market_teams(market)
    if ev is None or teams is None:
        return None
    pair = teams_match(teams, ev.get("home_team"), ev.get("away_team")) or {}
    yes = norm(pair.get(teams[0], teams[0]))
    books = [b for b in raw_books(ev, now=now) if yes in b["prices"]]
    return {"yes": yes, "books": books} if books else None


# --------------------------------------------------------------- matching
def norm(name: Any) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", str(name or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


#: "exact" (default, unchanged) or "words": a market team name also matches a
#: feed name that contains it as whole words at its start or end ("Lightning"
#: ~ "Tampa Bay Lightning", "Air Force" ~ "Air Force Falcons"). Both teams
#: must pair one-to-one and the start time must agree, so a nickname shared by
#: two feed teams of the same game is still refused.
NAME_MATCH = os.getenv("PMUS_SHARP_NAME_MATCH", "exact").strip().lower()


def name_match(market_name: Any, feed_name: Any, mode: Optional[str] = None
               ) -> bool:
    a, b = norm(market_name), norm(feed_name)
    if not a or not b:
        return False
    if a == b:
        return True
    if (mode or NAME_MATCH) != "words":
        return False
    return b.startswith(a + " ") or b.endswith(" " + a) or \
        a.startswith(b + " ") or a.endswith(" " + b)


def teams_match(teams: Tuple[str, str], home: Any, away: Any,
                mode: Optional[str] = None) -> Optional[Dict[str, str]]:
    """{market team -> feed team} when both pair one-to-one, else None."""
    y, n = teams
    for fy, fn in ((home, away), (away, home)):
        if name_match(y, fy, mode) and name_match(n, fn, mode) and \
                not (name_match(y, fn, mode) or name_match(n, fy, mode)):
            return {y: str(fy), n: str(fn)}
    return None


def sport_code(slug: str) -> str:
    parts = str(slug).split("-")
    return parts[1] if len(parts) > 1 else ""


def market_teams(market: Mapping[str, Any]) -> Optional[Tuple[str, str]]:
    """(YES team, NO team) by full name from the market's sides, or None."""
    yes = no = None
    for s in market.get("marketSides") or []:
        if not isinstance(s, Mapping):
            continue
        name = (s.get("team") or {}).get("name") if isinstance(
            s.get("team"), Mapping) else None
        if not name:
            return None
        if s.get("long") is True:
            yes = name
        elif s.get("long") is False:
            no = name
    if not yes or not no or norm(yes) == norm(no):
        return None
    return yes, no


def match_event(market: Mapping[str, Any], events: Iterable[Mapping[str, Any]]
                ) -> Optional[Mapping[str, Any]]:
    """The ONE sportsbook event with exactly these two teams and a start
    within MATCH_TOL_S. Zero or several candidates -> None."""
    teams = market_teams(market)
    start = _ts(market.get("gameStartTime"))
    if teams is None or start is None:
        return None
    hits = []
    for ev in events:
        if not isinstance(ev, Mapping):
            continue
        t = _ts(ev.get("commence_time"))
        if teams_match(teams, ev.get("home_team"), ev.get("away_team")) \
                and t is not None and abs(t - start) <= MATCH_TOL_S:
            hits.append(ev)
    return hits[0] if len(hits) == 1 else None


def is_moneyline(market: Mapping[str, Any]) -> bool:
    """True only for a two-way full-game / match winner. The venue labels
    these `<sport>_team_full_game_winner` / `<sport>_match_winner` with
    sportsMarketTypeV2 SPORTS_MARKET_TYPE_MONEYLINE (catalogue 28 Nov). A
    period, half, quarter, set or regulation winner, a drawable (soccer
    full-time) outcome, a spread, a total or a prop is NOT. A market with no
    type at all keeps the previous behaviour (moneyline by construction of
    the caller); any other label is refused."""
    t = str(market.get("sportsMarketType") or "").strip().lower()
    v2 = str(market.get("sportsMarketTypeV2") or "").strip().upper()
    if not t and not v2:
        return True
    if v2 and v2 != "SPORTS_MARKET_TYPE_MONEYLINE":
        return False
    return t in ("moneyline", "h2h") or t.endswith("_team_full_game_winner") \
        or t.endswith("_match_winner") or (not t and bool(v2))


def fair_yes(market: Mapping[str, Any], events: Iterable[Mapping[str, Any]],
             *, now: float, devig_fn: Any = None
             ) -> Optional[Dict[str, Any]]:
    # Explicit non-moneyline contracts must never inherit h2h fair value.
    if not is_moneyline(market):
        return None
    ev = match_event(market, events)
    if ev is None:
        return None
    f = fair_from_event(ev, now=now, devig_fn=devig_fn)
    if f is None:
        return None
    yes, _no = market_teams(market)
    pair = teams_match(market_teams(market), ev.get("home_team"),
                       ev.get("away_team")) or {}
    p = f["probs"].get(norm(pair.get(yes, yes)))
    if p is None:
        return None
    return {"fair_yes": p, "source": f["source"], "age_s": f["age_s"],
            "event_id": ev.get("id")}


def diagnose(market: Mapping[str, Any], events: Iterable[Mapping[str, Any]],
             *, now: float) -> Dict[str, Any]:
    """READ-ONLY reason a market has no sportsbook fair (28 Nov, #251):
    which step fails -- teams unreadable, no event in the feed, team names
    that do not match exactly (with the nearest feed names, for the alias
    table), start-time mismatch, no two-way h2h, Pinnacle absent, or odds
    older than MAX_ODDS_AGE_S -- plus Pinnacle's and the freshest book's
    odds age. Never raises."""
    out: Dict[str, Any] = {}
    try:
        evs = [e for e in events if isinstance(e, Mapping)]
        out["feed_events"] = len(evs)
        teams = market_teams(market)
        start = _ts(market.get("gameStartTime"))
        if teams is None:
            out["why"] = "market_teams_unreadable"
            return out
        out["teams"] = [teams[0], teams[1]]
        want = {norm(teams[0]), norm(teams[1])}
        exact = [e for e in evs if teams_match(teams, e.get("home_team"),
                                               e.get("away_team"))]
        if not exact:
            words = set(" ".join(want).split())
            near = sorted(evs, key=lambda e: -len(words & set(
                ("%s %s" % (norm(e.get("home_team")),
                            norm(e.get("away_team")))).split())))[:1]
            out["why"] = "no_exact_team_match" if evs else "feed_empty"
            if near:
                out["nearest"] = [near[0].get("home_team"),
                                  near[0].get("away_team")]
            return out
        timed = [e for e in exact if start is not None and
                 _ts(e.get("commence_time")) is not None and
                 abs(_ts(e.get("commence_time")) - start) <= MATCH_TOL_S]
        if len(timed) != 1:
            out["why"] = "start_time_mismatch" if not timed else \
                "ambiguous_event"
            return out
        ev = timed[0]
        ct = _ts(ev.get("commence_time"))
        out["live"] = bool(ct is not None and ct <= now)
        books = [b for b in ev.get("bookmakers") or []
                 if isinstance(b, Mapping)]
        out["books"] = len(books)
        ages = {}
        for b in books:
            got = _h2h(b)
            if got:
                ages[str(b.get("key"))] = round(now - got[1], 1)
        out["pinnacle"] = "pinnacle" in ages
        out["pinnacle_age_s"] = ages.get("pinnacle")
        out["freshest_age_s"] = min(ages.values()) if ages else None
        if not ages:
            out["why"] = "no_two_way_h2h"
        elif out["freshest_age_s"] > MAX_ODDS_AGE_S:
            out["why"] = "odds_stale"
        else:
            out["why"] = "ok"
        return out
    except Exception as exc:                             # noqa: BLE001
        out["why"] = "diag_error:%s" % type(exc).__name__
        return out


# ----------------------------------------------------------------- window
def in_window(game_start: Any, now: float) -> bool:
    t = _ts(game_start)
    return t is not None and now + CUTOFF_S <= t <= now + MAX_LEAD_S


# ------------------------------------------------------------------ quote
def _floor(x: D, tick: D) -> D:
    return (x / tick).to_integral_value(rounding=ROUND_FLOOR) * tick


def quote(fair: Any, yes_bid: Any, yes_ask: Any, tick: Any) -> Dict[str, Any]:
    """What to rest, given the sharp fair YES probability and the book.

    Returns {"mode": two_sided|yes_only|no_only|none, "YES": px|None,
    "NO": px|None, "pair": px|None, "why": ...}. All prices are maker bids
    strictly under the opposite touch (post-only)."""
    f, yb, ya, t = (D(str(fair)), D(str(yes_bid)), D(str(yes_ask)),
                    D(str(tick)))
    out: Dict[str, Any] = {"mode": "none", "YES": None, "NO": None,
                           "pair": None, "why": None}
    if not (D(0) < f < ONE) or ya <= yb:
        out["why"] = "bad_inputs"
        return out
    no_fair, no_ask = ONE - f, ONE - yb           # NO is bought at 1 - yes_bid
    yes_cheap = ya <= f - EDGE                    # YES underpriced vs sharp
    no_cheap = no_ask <= no_fair - EDGE           # NO underpriced vs sharp
    yes_px = _floor(f - MARGIN, t)
    no_px = _floor(no_fair - MARGIN, t)
    if yes_cheap and not no_cheap:
        yes_px = min(_floor(f - UNDERPRICED_MARGIN, t), ya - t)
        no_px = None
        out["mode"], out["why"] = "yes_only", "yes_underpriced_vs_sharp"
    elif no_cheap and not yes_cheap:
        no_px = min(_floor(no_fair - UNDERPRICED_MARGIN, t), no_ask - t)
        yes_px = None
        out["mode"], out["why"] = "no_only", "no_underpriced_vs_sharp"
    else:
        yes_px = min(yes_px, ya - t)
        no_px = min(no_px, no_ask - t)
        out["mode"] = "two_sided"
    if yes_px is not None and yes_px < t:
        yes_px = None
    if no_px is not None and no_px < t:
        no_px = None
    if yes_px is None and no_px is None:
        out["mode"], out["why"] = "none", out["why"] or "no_legal_price"
    elif out["mode"] == "two_sided" and (yes_px is None or no_px is None):
        out["mode"] = "yes_only" if yes_px is not None else "no_only"
    out["YES"], out["NO"] = yes_px, no_px
    if yes_px is not None and no_px is not None:
        out["pair"] = yes_px + no_px
    return out


# --------------------------------------------------------------- residual
def residual(lead_px: Any, lead_fair: Any, comp_px: Any) -> Dict[str, Any]:
    """HOLD a stranded leg only while it is still +EV against the sharp fair
    by HOLD_EDGE; otherwise COMPLETE only if the pair <= COMPLETE_MAX; else
    WAIT (rest the completion no higher than COMPLETE_MAX - lead)."""
    lp, lf, cp = D(str(lead_px)), D(str(lead_fair)), D(str(comp_px))
    if lp <= lf - HOLD_EDGE:
        return {"action": "HOLD", "why": "leg_still_plus_ev_vs_sharp",
                "edge": str(lf - lp)}
    if lp + cp <= COMPLETE_MAX:
        return {"action": "COMPLETE", "pair": str(lp + cp)}
    return {"action": "WAIT", "max_comp_px": str(COMPLETE_MAX - lp),
            "why": "pair_would_exceed_cap"}


# ------------------------------------------------------------ odds client
class OddsClient:
    """The Odds API, budget-aware for the free tier. One call per sport per
    poll interval (h2h, eu region, decimal). Stops calling when the remaining
    request count reported by the API falls to `reserve`."""

    def __init__(self, *, key: Optional[str] = None,
                 poll_s: Optional[float] = None, reserve: int = 25,
                 opener=None, clock=time.time):
        self._key = key if key is not None else os.getenv(KEY_ENV, "")
        self.poll_s = float(poll_s if poll_s is not None else
                            os.getenv("PMUS_SHARP_POLL_S", "3600"))
        self.reserve = int(os.getenv("PMUS_SHARP_RESERVE", str(reserve)))
        self.opener = opener or urllib.request.urlopen
        self.clock = clock
        self.cache: Dict[str, Tuple[float, List[Mapping[str, Any]]]] = {}
        self.remaining: Optional[int] = None
        self.used: Optional[int] = None
        self.last_error: Optional[str] = None
        self.calls = 0
        # PMUS_SHARP_REFRESH=on_demand (default "poll" = unchanged): a cached
        # sport is refetched once its odds are older than MAX_ODDS_AGE_S,
        # at most PMUS_SHARP_DAILY_CALLS times per UTC day, so the quota is
        # spent only where a candidate needs fresh odds.
        self.refresh = os.getenv("PMUS_SHARP_REFRESH", "poll").strip()
        self.daily_calls = int(os.getenv("PMUS_SHARP_DAILY_CALLS", "8"))
        self._day: Tuple[str, int] = ("", 0)
        import threading
        self._fetch_lock = threading.RLock()

    @property
    def configured(self) -> bool:
        return bool((self._key or "").strip())

    def fetch(self, sport_key: str) -> List[Mapping[str, Any]]:
        # one caller at a time: the soccer refresher (PMUS_SHARP_SOCCER)
        # shares this cache and quota from a background thread
        lk = getattr(self, "_fetch_lock", None)
        if lk is None:
            return self._fetch(sport_key)
        with lk:
            return self._fetch(sport_key)

    def _fetch(self, sport_key: str) -> List[Mapping[str, Any]]:
        now = self.clock()
        hit = self.cache.get(sport_key)
        # polling is unchanged until provider coverage and quota are
        # reported (issue #251); stale odds are still refused downstream
        if self.refresh == "on_demand":
            day = time.strftime("%Y-%m-%d", time.gmtime(now))
            if self._day[0] != day:
                self._day = (day, 0)
            if hit and now - hit[0] < MAX_ODDS_AGE_S:
                return hit[1]
            if self._day[1] >= self.daily_calls:
                self.last_error = "DAILY_CALL_CAP"
                return hit[1] if hit else []
            self._day = (day, self._day[1] + 1)
        elif hit and now - hit[0] < self.poll_s:
            return hit[1]
        if not self.configured:
            self.last_error = "NO_KEY"
            return hit[1] if hit else []
        if self.remaining is not None and self.remaining <= self.reserve:
            self.last_error = "BUDGET_RESERVE"
            return hit[1] if hit else []
        q = urllib.parse.urlencode({
            "apiKey": self._key.strip(), "regions": "eu",
            # PMUS_SHARP_MARKETS (default "h2h" = unchanged): e.g.
            # "h2h,spreads,totals" -- the provider charges one request per
            # market key per region, so three keys cost 3 per call.
            "markets": os.getenv("PMUS_SHARP_MARKETS", "h2h").strip()
            or "h2h",
            "oddsFormat": "decimal", "dateFormat": "iso"})
        url = "%s/sports/%s/odds?%s" % (ODDS_BASE, sport_key, q)
        try:
            with self.opener(url, timeout=10) as r:            # noqa: S310
                body = json.loads(r.read().decode("utf-8"))
                hdr = getattr(r, "headers", {}) or {}
                rem, used = (hdr.get("x-requests-remaining"),
                             hdr.get("x-requests-used"))
            self.calls += 1
            self.remaining = int(rem) if rem not in (None, "") else None
            self.used = int(used) if used not in (None, "") else None
            self.last_error = None
            evs = body if isinstance(body, list) else []
            self.cache[sport_key] = (now, evs)
            return evs
        except urllib.error.HTTPError as exc:
            # NEVER str(exc): an HTTPError can carry the URL, i.e. the key
            self.last_error = "HTTP_%s" % exc.code
        except Exception as exc:                         # noqa: BLE001
            self.last_error = type(exc).__name__
        self.cache[sport_key] = (now, hit[1] if hit else [])
        return hit[1] if hit else []

    def coverage(self) -> Dict[str, Any]:
        """READ-ONLY provider coverage (28 Nov, issue #251): the provider's
        own sport list (GET /sports, the endpoint that lists keys; its quota
        cost is MEASURED here from the usage headers before and after, not
        assumed), with every key that could serve our allowlist (tennis,
        table tennis) and the configured SPORT_KEYS that are and are not
        offered. Never raises; the key is never logged."""
        out: Dict[str, Any] = {"ok": False, "label": "provider coverage; "
                               "read-only; no odds fetched"}
        if not self.configured:
            out["why"] = "NO_KEY"
            return out
        used_before = self.used
        q = urllib.parse.urlencode({"apiKey": self._key.strip()})
        try:
            with self.opener("%s/sports?%s" % (ODDS_BASE, q),
                             timeout=10) as r:                # noqa: S310
                body = json.loads(r.read().decode("utf-8"))
                hdr = getattr(r, "headers", {}) or {}
                rem, used = (hdr.get("x-requests-remaining"),
                             hdr.get("x-requests-used"))
        except urllib.error.HTTPError as exc:
            out["why"] = "HTTP_%s" % exc.code
            return out
        except Exception as exc:                         # noqa: BLE001
            out["why"] = type(exc).__name__
            return out
        rows = [b for b in (body if isinstance(body, list) else [])
                if isinstance(b, Mapping)]
        keys = {str(b.get("key") or ""): b for b in rows}

        def pick(word: str) -> list:
            return sorted(k for k, b in keys.items()
                          if word in k.lower() or word in str(
                              b.get("group") or "").lower())
        used_after = int(used) if used not in (None, "") else None
        # soccer three-way keys (pmus_sports_soccer_fair.SOCCER_KEYS, 28 Nov)
        # are from provider docs: this read is what verifies them
        try:
            from src.pmus_sports_soccer_fair import SOCCER_KEYS as _SK
            sk = dict(_SK)
        except Exception:                                # noqa: BLE001
            sk = {}
        out.update(soccer_configured_offered=sorted(
            "%s=%s" % (c, k) for c, k in sk.items() if k in keys),
            soccer_configured_missing=sorted(
                "%s=%s" % (c, k) for c, k in sk.items() if k not in keys),
            soccer_offered_unmapped=sorted(
                k for k in keys if k.startswith("soccer_")
                and k not in sk.values())[:60])
        out.update(ok=True, sports=len(keys),
                   tennis=pick("tennis"),
                   table_tennis=pick("table") + [k for k in pick("tt_")
                                                 if k not in pick("table")],
                   configured_offered=sorted(v for v in SPORT_KEYS.values()
                                             if v in keys),
                   configured_missing=sorted(v for v in SPORT_KEYS.values()
                                             if v not in keys),
                   requests_remaining=int(rem) if rem not in (None, "")
                   else None,
                   requests_used=used_after,
                   list_cost=(used_after - used_before) if (
                       used_after is not None and used_before is not None)
                   else None)
        return out

    def cache_age_s(self, sport_key: str) -> Optional[float]:
        hit = self.cache.get(sport_key)
        return None if not hit else round(self.clock() - hit[0], 1)

    def status(self) -> Dict[str, Any]:
        return {"configured": self.configured, "calls": self.calls,
                "refresh": self.refresh, "calls_today": self._day[1],
                "daily_calls": self.daily_calls,
                "remaining": self.remaining, "used": self.used,
                "last_error": self.last_error, "poll_s": self.poll_s,
                "reserve": self.reserve}
