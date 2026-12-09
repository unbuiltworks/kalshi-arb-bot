"""Kalshi as a free, independent fair-value source for PMUS sports markets.

OWNER 2026-11-16: "build the Kalshi one" -- a second fair price beside
Polymarket intl, from Kalshi's FREE public market-data API (no key, no
account, read-only GETs). Kalshi lists NBA, NHL, NFL, college football and
basketball, and ATP tennis game-winner markets -- including tennis, which
intl mostly does not, and where many of our stranded legs came from.

MATCHING (from data, never from position in a list):
  PMUS  aec-<league>-<a>-<b>-<YYYY-MM-DD>, marketSides[] each with
        long (True = the PMUS YES side) and a team/player object
        (name "New York Knicks", abbreviation "ny", logo ".../NYK_light...").
  Kalshi <SERIES>-<YYMONDD><CODES>-<CODE>, one market per side, with
        yes_sub_title "New York" / "Carlos Alcaraz".
A Kalshi event matches a PMUS market only when BOTH PMUS sides map to its
two markets one-to-one (by team code, logo code or name) and exactly one
Kalshi event on that date does. PMUS YES = the Kalshi market of the PMUS
long side. Anything ambiguous is left unmatched.

PRICES: one batched GET /markets?tickers=... per poll; a quote is used only
while fresh. Nothing here can place or cancel anything.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = {"nba": "KXNBAGAME", "nhl": "KXNHLGAME", "nfl": "KXNFLGAME",
          "cfb": "KXNCAAFGAME", "cbb": "KXNCAAMBGAME", "atp": "KXATPMATCH"}
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP",
          "OCT", "NOV", "DEC")


#: PMUS_KALSHI_ATP_CHALLENGER (default off; fair mapping only, never an
#: order): PMUS `atp` slugs are priced against KXATPCHALLENGERMATCH
#: instead of KXATPMATCH. LIVE 2026-12-07: KXATPMATCH has 0 open markets
#: (tour off-season) while KXATPCHALLENGERMATCH lists open matches, and
#: the RC4 watch tier was 8 ATP slugs with no_independent_fair. A main-tour
#: match finds no unique Challenger event (match() fails closed).
ATP_CHALLENGER_SERIES = "KXATPCHALLENGERMATCH"


def atp_challenger_on() -> bool:
    import os
    return os.getenv("PMUS_KALSHI_ATP_CHALLENGER", "0").strip() == "1"


#: PMUS_KALSHI_WCBB (default off; fair mapping only, never an order): PMUS
#: `wcbb` (women's college basketball) moneylines are priced against
#: KXNCAAWBGAME. LIVE 2026-12-07: the only active PMUS reward programmes
#: are wcbb_moneyline_day_of / _live (100 markets each) and the engine had
#: no Kalshi series for wcbb; KXNCAAWBGAME lists 192 open markets, e.g.
#: KXNCAAWBGAME-26DEC07CHSOGASO = aec-wcbb-chsou-gas-2026-12-07, rule "If
#: Washington wins the Southern University vs Washington women's college
#: basketball game ...". Same unique-match matcher; the full-GAME winner
#: settlement rule (live_fair.settlement_why) applies; ambiguity -> None.
WCBB_SERIES = "KXNCAAWBGAME"


def wcbb_on() -> bool:
    import os
    return os.getenv("PMUS_KALSHI_WCBB", "0").strip() == "1"


def series_of(league: str) -> Optional[str]:
    """The Kalshi series for a PMUS league: SERIES, then (only with
    PMUS_RN1_REWARD_LED_FAIR=1) the reward-led ITF series."""
    if league == "atp" and atp_challenger_on():
        return ATP_CHALLENGER_SERIES
    if league == "wcbb" and wcbb_on():
        return WCBB_SERIES
    if league in SERIES:
        return SERIES[league]
    from src import pmus_reward_led as RL
    got = RL.kalshi_series(league)
    if got is None and doubles_on():
        got = DOUBLES_SERIES.get(league)
    if got is None and esports_on():
        got = ESPORTS_SERIES.get(league)
    return got


#: PMUS_ESPORTS_FAIR_MAP (default off; mapping + fair logging only, never
#: trading): PMUS esports match winners against Kalshi's match series.
#: LIVE 2026-12-02: KXCS2GAME 128 open, KXDOTA2GAME 14, KXVALORANTGAME 50;
#: event KXCS2GAME-26DEC030630NIPAUR (06:30 US Eastern) = PMUS
#: aec-cs2-aur-nip-2026-12-03 (11:30Z); rule "If NIP wins the PGL Major
#: Singapore 2026: NIP vs. Aurora Gaming CS2 match originally scheduled for
#: Dec 3, 2026 at 6:30 AM EST ...". Map series (KXCS2MAP, KXDOTA2MAP,
#: KXVALORANTMAP) and three-way series are never used.
ESPORTS_SERIES = {"cs2": "KXCS2GAME", "dota2": "KXDOTA2GAME",
                  "valorant": "KXVALORANTGAME"}
ESPORTS_GAME_WORD = {"cs2": "cs2", "dota2": "dota 2", "valorant": "valorant"}


def esports_on() -> bool:
    import os
    return os.getenv("PMUS_ESPORTS_FAIR_MAP", "0").strip() == "1"


def _kalshi_event_utc(event_ticker: str) -> Optional[float]:
    """Start (epoch s) from an esports event ticker's YYMONDDHHMM, which
    is US Eastern time: KXCS2GAME-26DEC030630NIPAUR -> 2026-12-03 11:30Z."""
    m = re.match(r"^[A-Z0-9]+-(\d{2})([A-Z]{3})(\d{2})(\d{2})(\d{2})",
                 str(event_ticker or ""))
    if not m or m.group(2) not in MONTHS:
        return None
    try:
        from zoneinfo import ZoneInfo
        dt = datetime(2000 + int(m.group(1)), MONTHS.index(m.group(2)) + 1,
                      int(m.group(3)), int(m.group(4)), int(m.group(5)),
                      tzinfo=ZoneInfo("America/New_York"))
    except Exception:                                     # noqa: BLE001
        return None
    return dt.timestamp()


def esports_settlement_why(km: Mapping[str, Any], league: str
                           ) -> Optional[str]:
    """None when the Kalshi market is a binary MATCH-winner contract for
    this game (not a map, not a total/spread), else why not."""
    if str(km.get("market_type") or "binary") != "binary":
        return "not_binary"
    rule = " ".join(str(km.get("rules_primary") or "").lower().split())
    if not rule.startswith("if ") or " wins the " not in rule or \
            " match " not in rule + " ":
        return "rule_not_match_winner"
    if ESPORTS_GAME_WORD.get(league, "\x00") not in rule:
        return "rule_other_game"
    if any(w in rule for w in (" map ", " map:", " game 1", " game 2",
                               " game 3", "total", "spread", "handicap",
                               "rounds")):
        return "rule_not_full_match"
    return None


def _fold(s: Any) -> str:
    """_norm after dropping accents: PMUS "Grêmio Esports" == Kalshi
    "Gremio Esports" (LIVE 2026-12-02)."""
    import unicodedata
    return _norm("".join(ch for ch in unicodedata.normalize(
        "NFKD", str(s or "")) if not unicodedata.combining(ch)))


def esports_match(slug: str, pm_market: Mapping[str, Any],
                  kalshi_markets: Iterable[Mapping[str, Any]]
                  ) -> Optional[str]:
    """Kalshi ticker for PMUS YES of an esports match winner, or None.
    A Kalshi event qualifies only when it has exactly two markets, its
    ticker time is within PMUS_ESPORTS_START_TOL_S (default 7200 s) of
    PMUS's gameStartTime, and each PMUS side names exactly one of its
    markets one-to-one: the full normalised team name equals Kalshi's
    yes_sub_title, or PMUS's team abbreviation equals the ticker's side
    code. Exactly one event may qualify. Nothing is matched by prefix."""
    import os
    p = slug_parts(slug)
    if not p or p["league"] not in ESPORTS_SERIES:
        return None
    if str(pm_market.get("sportsMarketType") or "") != \
            "esports_match_winner":
        return None
    try:
        t0 = datetime.fromisoformat(str(pm_market.get("gameStartTime") or "")
                                    .replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    try:
        tol = float(os.getenv("PMUS_ESPORTS_START_TOL_S", "") or 7200.0)
    except ValueError:
        tol = 7200.0
    sides = []
    raw = pm_market.get("marketSides")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = []
    for sd in raw or []:
        if not isinstance(sd, Mapping):
            continue
        tm = sd.get("team") if isinstance(sd.get("team"), Mapping) else {}
        sides.append({"long": sd.get("long") is True,
                      "names": {_fold(x) for x in (tm.get("name"),
                                                   sd.get("description"))
                                if _fold(x)},
                      "codes": {str(x).upper() for x in (
                          tm.get("abbreviation"),
                          tm.get("displayAbbreviation")) if x}})
    if len(sides) != 2 or sum(s["long"] for s in sides) != 1:
        return None

    def names(side: Mapping[str, Any], km: Mapping[str, Any]) -> bool:
        code = str(km.get("ticker") or "").rsplit("-", 1)[-1].upper()
        return _fold(km.get("yes_sub_title")) in side["names"] or \
            (bool(code) and code in side["codes"])
    pre = ESPORTS_SERIES[p["league"]] + "-"
    events: Dict[str, List[Mapping[str, Any]]] = {}
    for km in kalshi_markets:
        ev = str(km.get("event_ticker") or "")
        if ev.startswith(pre):
            events.setdefault(ev, []).append(km)
    hits = set()
    for ev, kms in events.items():
        if len(kms) != 2:
            continue
        te = _kalshi_event_utc(ev)
        if te is None or abs(te - t0) > tol:
            continue
        a, b = kms
        fwd = names(sides[0], a) and names(sides[1], b) and \
            not names(sides[0], b) and not names(sides[1], a)
        rev = names(sides[0], b) and names(sides[1], a) and \
            not names(sides[0], a) and not names(sides[1], b)
        if fwd == rev:
            continue
        s0_km = a if fwd else b
        long_km = s0_km if sides[0]["long"] else (b if fwd else a)
        hits.add(str(long_km["ticker"]))
    return hits.pop() if len(hits) == 1 else None


#: PMUS_KALSHI_DOUBLES (default off): PMUS ATP doubles (atpdb) against
#: Kalshi's ATP Challenger doubles series. LIVE 2026-12-02: PMUS
#: aec-atpdb-ambrogfarjat-oli200rodrig-2026-11-29 = Kalshi
#: KXATPCHALLENGERDOUBLES-26DEC02AMBFAROLIROD, whose rule names the match
#: exactly as PMUS does ("... wins the Ambrogi L / Farjat vs Oliveira B
#: (2002) / Rodrigues professional tennis match ..."). Sides are matched by
#: BOTH partners' surnames (doubles_side_matches). Kalshi's WTA doubles
#: series had no open market that day, so wtadb is not mapped.
DOUBLES_SERIES = {"atpdb": "KXATPCHALLENGERDOUBLES"}


def doubles_on() -> bool:
    import os
    return os.getenv("PMUS_KALSHI_DOUBLES", "0").strip() == "1"


def _pair(team: Any) -> Optional[List[List[str]]]:
    """A doubles side as two partners' name-word lists, initials (one
    letter) and "(2002)"-style disambiguators dropped."""
    parts = str(team or "").split("/")
    if len(parts) != 2:
        return None
    out = []
    for p in parts:
        w = [x for x in _norm(re.sub(r"\([^)]*\)", " ", p)).split()
             if len(x) > 1 and not x.isdigit()]
        if not w:
            return None
        out.append(w)
    return out


def doubles_side_matches(side: Mapping[str, Any], km: Mapping[str, Any]
                         ) -> bool:
    """A PMUS doubles side ("Ambrogi L E / Farjat T") names the Kalshi side
    ("Luciano Emanuel Ambrogi / Tomas Farjat") when each PMUS partner's
    surname words END the matching Kalshi partner's name, as a one-to-one
    pairing of the two partners."""
    k = _pair(km.get("yes_sub_title"))
    if k is None:
        return False
    for nm in side.get("raw_names") or ():
        p = _pair(nm)
        if p is None:
            continue

        def ends(a: List[str], b: List[str]) -> bool:
            return len(b) >= len(a) and b[-len(a):] == a
        if (ends(p[0], k[0]) and ends(p[1], k[1])) or \
                (ends(p[0], k[1]) and ends(p[1], k[0])):
            return True
    return False


def kalshi_get(path: str, timeout: float = 10.0) -> Any:
    with urllib.request.urlopen(KALSHI + path, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read())


def kalshi_date(iso: str) -> Optional[str]:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    if not m:
        return None
    y, mo, d = m.groups()
    return f"{y[2:]}{MONTHS[int(mo) - 1]}{d}"


def slug_parts(slug: str) -> Optional[Dict[str, str]]:
    m = re.fullmatch(r"aec-([a-z0-9]+)-(.+)-(\d{4}-\d{2}-\d{2})", slug or "")
    if not m:
        return None
    return {"league": m.group(1), "date": m.group(3)}


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9 ]", "", str(s or "").lower()).strip()


def pm_sides(market: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Each PMUS side: long flag, names and codes it can be matched by."""
    out = []
    sides = market.get("marketSides")
    if isinstance(sides, str):
        try:
            sides = json.loads(sides)
        except ValueError:
            sides = []
    for s in sides or []:
        if not isinstance(s, Mapping):
            continue
        t = s.get("team") if isinstance(s.get("team"), Mapping) else {}
        names = {_norm(x) for x in (t.get("name"), t.get("alias"),
                                    t.get("safeName"), s.get("description"))
                 if x}
        codes = {str(x).upper() for x in (t.get("abbreviation"),
                                          t.get("displayAbbreviation")) if x}
        logo = str(t.get("logo") or "")
        lm = re.search(r"/([A-Z0-9]{2,5})_(?:light|dark)", logo)
        if lm:
            codes.add(lm.group(1))
        row = {"long": bool(s.get("long")), "names": names,
               "codes": codes}
        if doubles_on():
            row["raw_names"] = [str(x) for x in (
                t.get("name"), s.get("description")) if x and "/" in str(x)]
        out.append(row)
    return out


def side_matches(side: Mapping[str, Any], km: Mapping[str, Any]) -> bool:
    if side.get("raw_names") and "/" in str(km.get("yes_sub_title") or ""):
        # PMUS_KALSHI_DOUBLES only (raw_names is set only with the flag on)
        return doubles_side_matches(side, km)
    code = str(km.get("ticker") or "").rsplit("-", 1)[-1].upper()
    if code and (code in side["codes"] or any(
            len(c) >= 2 and code.startswith(c) for c in side["codes"])):
        return True
    kn = _norm(km.get("yes_sub_title"))
    if not kn:
        return False
    if wcbb_on() and str(km.get("ticker") or "").startswith(WCBB_SERIES):
        # PMUS_KALSHI_WCBB only: Kalshi abbreviates "State" ("Kent St.",
        # "Delaware St.") where PMUS spells it ("Kent State (W)"); live
        # 2026-12-07 this alone left 13 of 35 slate games unmapped. The
        # unique-match and both-sides rules still apply.
        kn = re.sub(r"\bst$", "state", kn)
    for n in side["names"]:
        if n == kn or n.startswith(kn + " "):
            return True                       # "new york knicks" / "new york"
        kt, nt = kn.split(), n.split()
        if len(kt) >= 2 and len(nt) >= 2 and kt[-1] == nt[-1] and \
                kt[0][0] == nt[0][0]:
            return True                       # player: same surname+initial
    return False


def match(slug: str, pm_market: Mapping[str, Any],
          kalshi_markets: Iterable[Mapping[str, Any]]) -> Optional[str]:
    """Kalshi ticker that prices PMUS YES for `slug`, or None."""
    p = slug_parts(slug)
    if not p or not series_of(p["league"]):
        return None
    if p["league"] in ESPORTS_SERIES:
        # reached only with PMUS_ESPORTS_FAIR_MAP on (series_of is None
        # for esports otherwise)
        return esports_match(slug, pm_market, kalshi_markets)
    # the slug carries the LISTING date; the game can be the next day (live
    # 2026-11-16: aec-atp-caralc-fratia-2026-11-15 starts 11-16T13:00Z and
    # Kalshi files it under 26NOV16). Try slug date and the start date in
    # UTC and US Eastern; a match must still be unique across all of them.
    dates = {p["date"]}
    st = str(pm_market.get("gameStartTime") or "")
    try:
        t0 = datetime.fromisoformat(st.replace("Z", "+00:00"))
        dates.add(t0.strftime("%Y-%m-%d"))
        dates.add((t0 - timedelta(hours=5)).strftime("%Y-%m-%d"))
        if p["league"] in DOUBLES_SERIES:
            # PMUS_KALSHI_DOUBLES only (series_of is None otherwise). LIVE
            # 2026-12-02: Kalshi keeps a match postponed to the next day
            # under its ORIGINAL date (KXATPCHALLENGERDOUBLES-26DEC02
            # KAJMASJONJON for PMUS aec-atpdb-kajinmashta-jonesjones-...
            # starting 2026-12-03T10:20Z). Both sides must still match.
            dates.add((t0 - timedelta(days=1)).strftime("%Y-%m-%d"))
    except ValueError:
        pass
    prefixes = tuple(f"{series_of(p['league'])}-{kalshi_date(d)}" for d in dates)
    sides = pm_sides(pm_market)
    if len(sides) != 2 or sum(s["long"] for s in sides) != 1:
        return None
    events: Dict[str, List[Mapping[str, Any]]] = {}
    for km in kalshi_markets:
        ev = str(km.get("event_ticker") or "")
        if ev.startswith(prefixes):
            events.setdefault(ev, []).append(km)
    hits = []
    for ev, kms in events.items():
        if len(kms) != 2:
            continue
        for a, b in ((kms[0], kms[1]), (kms[1], kms[0])):
            if side_matches(sides[0], a) and side_matches(sides[1], b) \
                    and not side_matches(sides[0], b):
                long_km = a if sides[0]["long"] else b
                hits.append(str(long_km["ticker"]))
                break
    return hits[0] if len(set(hits)) == 1 else None


class KalshiFair:
    """Background reader: series listings (slow) and batched prices (fast)
    for the tickers in `self.want`. Read functions only."""

    def __init__(self, get_json: Callable[[str], Any] = kalshi_get, *,
                 clock: Callable[[], float] = time.time,
                 list_ttl_s: float = 600.0, poll_s: float = 2.0,
                 batch: int = 50):
        self.get, self.clock = get_json, clock
        self.list_ttl, self.poll_s, self.batch = list_ttl_s, poll_s, batch
        self._lists: Dict[str, Any] = {}
        self.top: Dict[str, Dict[str, Any]] = {}
        #: ticker -> clock time its (bid, ask) last CHANGED (first seen
        #: counts as a change). top[...]["t"] is the time of our last poll.
        self.chg: Dict[str, float] = {}
        self.want: set = set()
        self.stop = False
        self.stats = {"polls": 0, "errors": 0, "last_err": None}
        self._lock = threading.Lock()

    def listing(self, series: str) -> List[Mapping[str, Any]]:
        hit = self._lists.get(series)
        if hit and self.clock() - hit[0] < self.list_ttl:
            return hit[1]
        rows: List[Mapping[str, Any]] = []
        cursor = ""
        for _ in range(10):
            d = self.get(f"/markets?series_ticker={series}&status=open"
                         f"&limit=1000" + (f"&cursor={cursor}" if cursor
                                           else "")) or {}
            rows.extend(d.get("markets") or [])
            cursor = d.get("cursor") or ""
            if not cursor:
                break
        self._lists[series] = (self.clock(), rows)
        return rows

    def resolve(self, slug: str, pm_market: Mapping[str, Any]
                ) -> Optional[str]:
        p = slug_parts(slug)
        if not p or not series_of(p["league"]):
            return None
        return match(slug, pm_market, self.listing(series_of(p["league"])))

    def ingest(self, markets: Iterable[Mapping[str, Any]],
               now: Optional[float] = None) -> None:
        now = self.clock() if now is None else now
        for km in markets:
            try:
                b = float(km.get("yes_bid_dollars"))
                a = float(km.get("yes_ask_dollars"))
            except (TypeError, ValueError):
                continue
            if km.get("status") not in (None, "active", "open"):
                continue
            tk = str(km["ticker"])
            prev = self.top.get(tk)
            if not prev or prev["bid"] != b or prev["ask"] != a or \
                    tk not in self.chg:
                self.chg[tk] = now
            self.top[tk] = {"bid": b, "ask": a, "t": now}

    def poll_once(self) -> None:
        with self._lock:
            want = sorted(self.want)
        for i in range(0, len(want), self.batch):
            chunk = want[i:i + self.batch]
            try:
                d = self.get("/markets?tickers=" + ",".join(chunk)) or {}
                self.ingest(d.get("markets") or [])
                self.stats["polls"] += 1
            except Exception as exc:                      # noqa: BLE001
                self.stats["errors"] += 1
                self.stats["last_err"] = f"{type(exc).__name__}:{exc}"[:120]

    def fresh(self, ticker: Optional[str], max_age_s: float
              ) -> Optional[Dict[str, Any]]:
        t = self.top.get(ticker or "")
        if not t or self.clock() - t["t"] > max_age_s or t["ask"] <= t["bid"]:
            return None
        return t

    def set_want(self, tickers: Iterable[str]) -> None:
        with self._lock:
            self.want = {t for t in tickers if t}

    def run(self) -> None:
        while not self.stop:
            self.poll_once()
            time.sleep(self.poll_s)

    def start(self) -> threading.Thread:
        th = threading.Thread(target=self.run, daemon=True, name="kalshi")
        th.start()
        return th
