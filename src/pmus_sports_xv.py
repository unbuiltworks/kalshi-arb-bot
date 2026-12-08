"""PAPER-ONLY cross-venue signal: Polymarket international (fair value) vs
Polymarket US (where the bot trades). Places and cancels NOTHING.

EVIDENCE (offline, 2026-11-15 21:05-21:35Z, 2,577 samples, 15 matched
markets, intl from the real CLOB book -- the gamma API's bestBid/bestAsk
proved to be a stale cache and is never used here):
  * the venues agree to ~1c at the median; spreads are 1c on both;
  * intl LEADS: corr(intl move, next PMUS move) 0.28 vs 0.02 the other way,
    and a PMUS-intl gap closes by PMUS moving (corr -0.48);
  * 48 distinct moments where PMUS was through intl's FAR side after the
    taker fee; a 1-contract round trip exiting at the PMUS bid ~40s later
    averaged +3.2c (32/48 won), ~150s later +5.6c (25/36) -- exit fee NOT
    included, 6 markets, one 30-minute window: in-sample, not proof.

So this module measures, OUT OF SAMPLE and in realtime, the two uses:
  TAKE  -- PMUS quote through intl's far side by more than the taker fee
           (would need explicit owner taker authorization to ever trade);
  PULL  -- the same moment seen from a resting PMUS maker quote: it is the
           order an informed taker would pick off.
Every paper entry is marked at fixed horizons at the PMUS bid AFTER an exit
taker fee (round trip fully costed) and logged. Nothing here has a handle to
the order path: it receives only read functions.

Intl data: the official public market WebSocket (book / price_change); the
REST CLOB refuses the default Python client and this module never alters
client identity to get around that. If the socket is unreachable the module
logs that and does nothing.
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import (Any, Callable, Dict, Iterable, List, Mapping, Optional,
                    Tuple)

INTL_WS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
GAMMA = "https://gamma-api.polymarket.com"
# PMUS API taker coefficient in force now (src/pmus_fees.py: flat 0.0695
# for API takers since 2026-11-21; was the 2026-11-14 Tier 1 0.095)
from src import pmus_fees as FEES  # noqa: E402
TAKER_FEE_RATE = float(os.getenv("PMUS_TWO_SIDED_TAKER_FEE_RATE",
                                 str(FEES.taker_theta())))


def taker_fee(px: float, rate: float = TAKER_FEE_RATE) -> float:
    """PMUS taker fee for ONE one-contract fill: the venue's banker's
    rounding to the cent (src/pmus_fees.taker_fee_charge)."""
    from decimal import Decimal as _D
    return float(FEES.taker_fee_charge(_D(str(px)), _D(1),
                                       theta=_D(str(rate))))


def edge(pb: Optional[float], pa: Optional[float], ib: Optional[float],
         ia: Optional[float]) -> Optional[Dict[str, Any]]:
    """Conservative taker edge on PMUS vs intl: buy YES only below intl's
    BID, buy NO only below 1 - intl ASK, each after the PMUS taker fee."""
    if None in (pb, pa, ib, ia) or not (pa > pb and ia > ib):
        return None
    if not 0.03 < (ib + ia) / 2 < 0.97:
        return None
    ey = ib - pa - taker_fee(pa)
    no_cost = 1 - pb
    en = (1 - ia) - no_cost - taker_fee(no_cost)
    if max(ey, en) <= 0:
        return None
    if ey >= en:
        return {"side": "YES", "cost": pa, "edge": round(ey, 4)}
    return {"side": "NO", "cost": round(no_cost, 4), "edge": round(en, 4)}


class IntlBook:
    """Top of book per intl asset id from the public market socket."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.levels: Dict[str, Dict[str, Dict[float, float]]] = {}
        self.top: Dict[str, Dict[str, Any]] = {}

    def _set_top(self, aid: str, bb=None, ba=None) -> None:
        lv = self.levels.get(aid) or {"bids": {}, "asks": {}}
        bid = float(bb) if bb not in (None, "") else (
            max(lv["bids"]) if lv["bids"] else None)
        ask = float(ba) if ba not in (None, "") else (
            min(lv["asks"]) if lv["asks"] else None)
        self.top[aid] = {"bid": bid, "ask": ask, "t": self.clock()}

    def ingest(self, msg: Any) -> int:
        if isinstance(msg, list):
            return sum(self.ingest(m) for m in msg)
        if not isinstance(msg, Mapping):
            return 0
        et = msg.get("event_type")
        if et == "book":
            aid = str(msg.get("asset_id") or "")
            if not aid:
                return 0
            self.levels[aid] = {
                "bids": {float(x["price"]): float(x["size"])
                         for x in msg.get("bids") or [] if float(x["size"])},
                "asks": {float(x["price"]): float(x["size"])
                         for x in msg.get("asks") or [] if float(x["size"])}}
            self._set_top(aid)
            self._stamp(aid, msg)
            return 1
        if et == "price_change":
            n = 0
            changes = msg.get("price_changes") or msg.get("changes") or []
            for c in changes:
                aid = str(c.get("asset_id") or msg.get("asset_id") or "")
                if not aid:
                    continue
                lv = self.levels.setdefault(aid, {"bids": {}, "asks": {}})
                book = lv["bids"] if str(c.get("side")).upper() == "BUY" \
                    else lv["asks"]
                try:
                    px, sz = float(c["price"]), float(c["size"])
                except (KeyError, TypeError, ValueError):
                    continue
                if sz:
                    book[px] = sz
                else:
                    book.pop(px, None)
                self._set_top(aid, c.get("best_bid"), c.get("best_ask"))
                self._stamp(aid, msg)
                n += 1
            return n
        return 0

    def _stamp(self, aid: str, msg: Mapping[str, Any]) -> None:
        """EVIDENCE: the venue's own message time (epoch s) on the top, when
        the frame carries one, so receipt lag can be measured. Never used
        for any decision; never raises."""
        try:
            ts = msg.get("timestamp")
            if isinstance(ts, (int, float, str)) and ts != "":
                ts = float(ts)
                self.top[aid]["xts"] = ts / 1000.0 if ts > 1e11 else ts
        except Exception:                                 # noqa: BLE001
            pass

    def fresh(self, aid: str, max_age_s: float) -> Optional[Dict[str, Any]]:
        t = self.top.get(aid)
        if not t or self.clock() - t["t"] > max_age_s:
            return None
        return t


class PaperBook:
    """One paper position per market; marked at fixed horizons at the PMUS
    exit price AFTER a second taker fee. Pure bookkeeping."""

    def __init__(self, horizons=(40.0, 150.0), cooldown_s: float = 60.0):
        self.horizons = tuple(sorted(horizons))
        self.cooldown = cooldown_s
        self.open: Dict[str, Dict[str, Any]] = {}
        self.last_entry: Dict[str, float] = {}
        self.results: List[Dict[str, Any]] = []

    def maybe_enter(self, slug: str, e: Mapping[str, Any], now: float,
                    meta: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        if slug in self.open or now - self.last_entry.get(slug, -1e18) < \
                self.cooldown:
            return None
        rec = {"slug": slug, "t0": now, "side": e["side"], "cost": e["cost"],
               "edge": e["edge"], "fee_in": taker_fee(e["cost"]),
               "marks": {}, **meta}
        self.open[slug] = rec
        self.last_entry[slug] = now
        return rec

    def mark(self, slug: str, pb: Optional[float], pa: Optional[float],
             now: float) -> List[Dict[str, Any]]:
        rec = self.open.get(slug)
        if not rec or pb is None or pa is None:
            return []
        out = []
        exit_px = pb if rec["side"] == "YES" else 1 - pa
        for h in self.horizons:
            if h in rec["marks"] or now - rec["t0"] < h:
                continue
            pnl = exit_px - rec["cost"] - rec["fee_in"] - taker_fee(exit_px)
            rec["marks"][h] = round(pnl, 4)
            out.append({"slug": slug, "side": rec["side"], "horizon_s": h,
                        "entry": rec["cost"], "exit": round(exit_px, 4),
                        "pnl_after_both_fees": round(pnl, 4),
                        "edge_at_entry": rec["edge"],
                        "late_s": round(now - rec["t0"] - h, 1)})
        if len(rec["marks"]) == len(self.horizons):
            self.results.append(self.open.pop(slug))
        self.results = self.results[-500:]
        return out

    def summary(self) -> Dict[str, Any]:
        s: Dict[str, Any] = {"closed": len(self.results),
                             "open": len(self.open)}
        for h in self.horizons:
            xs = [r["marks"][h] for r in self.results if h in r["marks"]]
            if xs:
                s[f"h{int(h)}"] = {"n": len(xs),
                                   "mean": round(sum(xs) / len(xs), 4),
                                   "win": sum(1 for x in xs if x > 0)}
        return s


def _norm(x: Any) -> str:
    return " ".join(str(x or "").lower().replace(".", " ").split())


def yes_names(pm_market: Mapping[str, Any]) -> List[str]:
    """Every name PMUS gives the YES (long) side: the outcome label plus the
    long side's team name / safeName / alias / abbreviation. LIVE 2026-11-21:
    PMUS labels CFB outcomes by nickname ("Tigers") while intl uses the team
    ("LSU"), so an exact first-outcome match refused every CFB market."""
    names: List[str] = []
    po = pm_market.get("outcomes")
    if isinstance(po, str):
        try:
            po = json.loads(po)
        except ValueError:
            po = None
    if po:
        names.append(str(po[0]))
    for sd in pm_market.get("marketSides") or []:
        if not isinstance(sd, Mapping) or not sd.get("long"):
            continue
        names.append(str(sd.get("description") or ""))
        tm = sd.get("team") or {}
        for k in ("name", "safeName", "alias", "abbreviation",
                  "displayAbbreviation"):
            if tm.get(k):
                names.append(str(tm[k]))
    return [n for n in names if n]


def resolve_token(gamma_get: Callable[[str], Any], slug: str,
                  pm_outcomes: Optional[list],
                  yes_aliases: Optional[Iterable[str]] = None
                  ) -> Optional[str]:
    """PMUS 'aec-X' <-> intl 'X'; the intl token for PMUS YES (outcome[0]),
    refused unless intl's first outcome names the same YES side: the PMUS
    first outcome itself or one of the YES team's published identities
    (yes_aliases). Intl's SECOND outcome matching a YES alias is a
    reversed market and is refused."""
    if not slug.startswith("aec-"):
        return None
    base = slug[4:]
    rows = gamma_get(f"/markets?slug={base}") or []
    if not rows or not isinstance(rows, list):
        # game markets resolve only through their event (live 2026-11-15)
        evs = gamma_get(f"/events?slug={base}") or []
        rows = [x for e in (evs if isinstance(evs, list) else [])
                for x in (e.get("markets") or []) if x.get("slug") == base]
    if not rows:
        tok = resolve_by_names(gamma_get, slug, pm_outcomes)
        if tok is None:
            # PMUS_RN1_REWARD_LED_FAIR (default off: returns None at once):
            # table tennis / ATP doubles, unique name match
            from src import pmus_reward_led as RL
            tok = RL.resolve_intl(gamma_get, slug, pm_outcomes)
        return tok
    m = rows[0]
    try:
        io = json.loads(m.get("outcomes") or "[]")
        toks = json.loads(m.get("clobTokenIds") or "[]")
    except (TypeError, ValueError):
        return None
    if not io or not toks or not pm_outcomes:
        return None
    if io[0] != pm_outcomes[0]:
        al = {_norm(a) for a in (yes_aliases or []) if _norm(a)}
        if _norm(io[0]) not in al or \
                (len(io) > 1 and _norm(io[1]) in al):
            return None
    if m.get("closed"):
        return None
    return str(toks[0])


#: Leagues whose international slug is NOT 'aec-' stripped. LIVE 2026-11-22
#: 04:16Z: 7 ATP matches were live on PMUS and all 7 read "no international
#: market" -- intl lists them under surname slugs (PMUS
#: aec-atp-yukmoc-kosogu-2026-11-21 = intl atp-mochiz-ogura-2026-11-21), so
#: the exact-slug lookup found nothing and the guard excluded all tennis.
NAME_MATCH_LEAGUES = tuple(
    x.strip().lower() for x in os.getenv(
        "PMUS_TWO_SIDED_INTL_NAME_MATCH", "atp,wta").split(",") if x.strip())


def _slug_date(slug: str):
    from datetime import date
    try:
        y, mo, d = slug.rsplit("-", 3)[-3:]
        return date(int(y), int(mo), int(d))
    except (ValueError, TypeError):
        return None


def resolve_by_names(gamma_get: Callable[[str], Any], slug: str,
                     pm_outcomes: Optional[list]) -> Optional[str]:
    """The intl token for PMUS YES when the two venues name the event
    differently (tennis). Deliberately narrow -- a wrong match would anchor
    our bids to another match's price -- so EVERY one of these must hold, and
    exactly one market must satisfy them, or the answer is None (the guard
    then fails closed for that market, as before):

      * league in NAME_MATCH_LEAGUES, and the intl event slug is that
        league's singles slug (never '<league>-doubles-...');
      * both players' full names equal, IN THE SAME ORDER, after _norm;
      * slug dates within one day of each other;
      * the intl market is the event's own slug and its type is 'moneyline'
        (the same event also lists set winners and handicaps with the same
        two outcome names);
      * event and market are open, with exactly two tokens."""
    parts = slug.split("-")
    if len(parts) < 7 or parts[0] != "aec" or \
            parts[1] not in NAME_MATCH_LEAGUES:
        return None
    league, when = parts[1], _slug_date(slug)
    if when is None or not pm_outcomes or len(pm_outcomes) != 2:
        return None
    want = [_norm(pm_outcomes[0]), _norm(pm_outcomes[1])]
    if not want[0] or not want[1] or want[0] == want[1] or \
            len(want[0].split()) < 2:
        return None
    import urllib.parse
    q = urllib.parse.urlencode({"q": want[0].split()[-1],
                                "limit_per_type": 30})
    res = gamma_get("/public-search?" + q) or {}
    hits = set()
    for ev in (res.get("events") or []) if isinstance(res, Mapping) else []:
        if not isinstance(ev, Mapping) or ev.get("closed"):
            continue
        es = str(ev.get("slug") or "")
        if not es.startswith(league + "-") or \
                es.startswith(league + "-doubles-"):
            continue
        d = _slug_date(es)
        if d is None or abs((d - when).days) > 1:
            continue
        for x in ev.get("markets") or []:
            if not isinstance(x, Mapping) or x.get("slug") != es or \
                    x.get("closed") or \
                    str(x.get("sportsMarketType") or "") != "moneyline":
                continue
            try:
                io = json.loads(x.get("outcomes") or "[]")
                toks = json.loads(x.get("clobTokenIds") or "[]")
            except (TypeError, ValueError):
                continue
            if len(io) == 2 and len(toks) == 2 and \
                    [_norm(io[0]), _norm(io[1])] == want:
                hits.add(str(toks[0]))
    return hits.pop() if len(hits) == 1 else None


#: Soccer leagues whose three-outcome markets may be priced internationally.
#: OWNER 2026-11-22: "Start with Serie A and build an exact three-outcome
#: market resolver ... matching home win, draw, and away win individually
#: across venues ... fail closed on ambiguous or missing mappings." Only
#: leagues that use the SAME league code on both venues belong here (Serie A
#: is `sea` on both; thai1/tha1, tff1/tur2, serca/serc differ and are not
#: mapped).
THREE_WAY_LEAGUES = tuple(
    x.strip().lower() for x in os.getenv(
        "PMUS_TWO_SIDED_INTL_THREE_WAY", "sea").split(",") if x.strip())
PM_THREE_WAY_TYPE = "soccer_team_full_time_winner"
#: A league whose code differs between the venues is mapped only when BOTH
#: are set by the owner: the PMUS code listed in PMUS_TWO_SIDED_INTL_THREE_WAY
#: and its international code given here ("lmx=mex": Liga MX is `lmx` on
#: PMUS and `mex` internationally; the team codes and date are the same).
#: Every other check of resolve_three_way still has to hold, the team-name
#: checks included, so a wrong alias resolves nothing. Default: none.


def _aliases(raw: str) -> dict:
    out = {}
    for part in (raw or "").split(","):
        a, _, b = part.strip().lower().partition("=")
        if a and b and "=" not in b:
            out[a] = b
    return out


THREE_WAY_ALIASES = _aliases(os.getenv(
    "PMUS_TWO_SIDED_INTL_THREE_WAY_ALIAS", ""))


def _words(x: Any) -> str:
    """Lower-case words only: punctuation never joins or hides a word
    ("draw?" is the word "draw"; "vs." is "vs"). Accents are dropped, so
    one venue's "Queretaro" is the other's "Querétaro" (seen live
    2026-11-23: the draw of that match would not map)."""
    import unicodedata
    txt = "".join(ch for ch in unicodedata.normalize("NFKD", str(x or ""))
                  if not unicodedata.combining(ch))
    return " ".join("".join(ch if ch.isalnum() else " "
                            for ch in txt.lower()).split())


def _has_name(text: Any, name: Any) -> bool:
    """`name` appears in `text` as whole words."""
    t, n = " %s " % _words(text), _words(name)
    return bool(n) and (" %s " % n) in t


def _json_list(v: Any) -> Optional[list]:
    if isinstance(v, list):
        return v
    try:
        out = json.loads(v or "[]")
    except (TypeError, ValueError):
        return None
    return out if isinstance(out, list) else None


def resolve_three_way(gamma_get: Callable[[str], Any], slug: str,
                      pm_market: Optional[Mapping[str, Any]]
                      ) -> Optional[str]:
    """The intl "Yes" token for ONE outcome of a soccer match:
    PMUS atc-<lg>-<home>-<away>-<y>-<m>-<d>-<home|draw|away>  <->
    intl      <lg>-<home>-<away>-<y>-<m>-<d>-<home|draw|away>.

    Each outcome is its own Yes/No market on both venues; this maps one of
    them and never combines outcomes. Returns None (the guard then fails
    closed) unless EVERY check holds:

      PMUS  league in THREE_WAY_LEAGUES; slug has the 8-part shape and its
            outcome suffix is the home code, the away code or 'draw';
            outcomes are exactly ["Yes","No"]; type is the full-time winner.
      intl  the event <lg>-<home>-<away>-<date> exists, is open, and its
            moneyline markets are EXACTLY the three outcomes (home, draw,
            away) -- no more, no fewer; the wanted one is open, has
            outcomes exactly ["Yes","No"] and two tokens.
      same outcome, by name (not only by slug):
            team market: PMUS's long-side team name is one of the two
              teams in the intl event title, the intl question names that
              team and does not say 'draw', and the OTHER team's intl
              market does not name it;
            draw market: both intl team names appear in the PMUS question,
              which says 'draw', and the intl question says 'draw'."""
    parts = str(slug).split("-")
    if len(parts) != 8 or parts[0] != "atc" or \
            parts[1] not in THREE_WAY_LEAGUES or not pm_market:
        return None
    league, home, away, suffix = parts[1], parts[2], parts[3], parts[7]
    if _slug_date("-".join(parts[:7])) is None or home == away or \
            suffix not in (home, away, "draw") or "draw" in (home, away):
        return None
    if _json_list(pm_market.get("outcomes")) != ["Yes", "No"] or \
            str(pm_market.get("sportsMarketType") or "") != PM_THREE_WAY_TYPE:
        return None
    ev_slug = "-".join([THREE_WAY_ALIASES.get(league, league)] + parts[2:7])
    evs = gamma_get(f"/events?slug={ev_slug}") or []
    if not isinstance(evs, list) or len(evs) != 1 or \
            not isinstance(evs[0], Mapping):
        return None
    ev = evs[0]
    if ev.get("slug") != ev_slug or ev.get("closed"):
        return None
    ml = [x for x in ev.get("markets") or [] if isinstance(x, Mapping)
          and str(x.get("sportsMarketType") or "") == "moneyline"]
    by = {str(x.get("slug")): x for x in ml}
    want3 = {f"{ev_slug}-{home}", f"{ev_slug}-draw", f"{ev_slug}-{away}"}
    if len(ml) != 3 or set(by) != want3:
        return None
    teams = [t.strip() for t in
             str(ev.get("title") or "").replace(" vs. ", " vs ").split(" vs ")]
    if len(teams) != 2 or not all(_norm(t) for t in teams) or \
            _norm(teams[0]) == _norm(teams[1]):
        return None
    m = by[f"{ev_slug}-{suffix}"]
    toks = _json_list(m.get("clobTokenIds"))
    if m.get("closed") or _json_list(m.get("outcomes")) != ["Yes", "No"] or \
            not toks or len(toks) != 2:
        return None
    iq, pq = m.get("question"), pm_market.get("question")
    if suffix == "draw":
        if not (_has_name(pq, "draw") and _has_name(iq, "draw") and
                all(_has_name(pq, t) for t in teams)):
            return None
        return str(toks[0])
    long_team = None
    for sd in pm_market.get("marketSides") or []:
        if isinstance(sd, Mapping) and sd.get("long"):
            long_team = (sd.get("team") or {}).get("name")
    if not long_team or _norm(long_team) not in {_norm(t) for t in teams}:
        return None
    other = by[f"{ev_slug}-{away if suffix == home else home}"]
    if not _has_name(iq, long_team) or _has_name(iq, "draw") or \
            _has_name(other.get("question"), long_team):
        return None
    return str(toks[0])


def resolve_market(gamma_get: Callable[[str], Any], slug: str,
                   pm_market: Optional[Mapping[str, Any]]) -> Optional[str]:
    """One entry for every structure the guard can price: two-outcome match
    winners (aec-) and, for mapped leagues, single soccer outcomes (atc-)."""
    if not isinstance(pm_market, Mapping):
        return None
    if str(slug).startswith("atc-"):
        return resolve_three_way(gamma_get, slug, pm_market)
    po = _json_list(pm_market.get("outcomes"))
    tok = resolve_token(gamma_get, slug, po, yes_names(pm_market))
    if tok is None:
        tok = resolve_two_sided(gamma_get, slug, pm_market)
    if tok is None and participant_match_on():
        tok = resolve_by_participants(gamma_get, slug, pm_market)
    if esports_fair_map_on() and \
            str(slug).split("-")[1:2] and \
            str(slug).split("-")[1].lower() in esports_leagues():
        # PMUS_ESPORTS_FAIR_MAP (mapping + fair logging only): the esports
        # matcher also checks a token the exact-slug path found (some intl
        # esports slugs equal PMUS's); a disagreement maps nothing
        got = resolve_esports(gamma_get, slug, pm_market)
        if tok is None:
            tok = got["token"] if got else None
        elif got is not None and got["token"] != tok:
            ESPORTS_META.pop(str(slug), None)
            tok = None
    return tok


# ------------------------------------------- PMUS_INTL_PARTICIPANT_MATCH
#: LIVE 2026-12-02 (analysis/l5/sports/FAIR_COVERAGE_PIPELINE_20261202.md):
#: the international venue lists table tennis (Setka Cup UA/MD/CZ, WTT),
#: UTR and ATP/WTA doubles, but under its own slugs ("setkameua-bohd-
#: volynet-2026-12-02" for PMUS "aec-setkameua-zaiboh-volole-2026-12-02";
#: "utr-chacon-lacy-2026-12-01" for "aec-utr-chaand-lacisa-2026-12-01")
#: and its own name order ("Andrea Chacon" vs PMUS "Chacon, Andrea"). Only
#: setkamecz/atpdb had a matcher (pmus_reward_led), and that one compares
#: SLUG dates within a day: PMUS slugs carry the LISTING date
#: (aec-atpdb-...-2026-11-29 for a match played 2026-12-02) so a live ATP
#: doubles match with a deep intl book went unmapped. Default OFF.
PARTICIPANT_PREFIX = {"setkamecz": "setkamecz-", "setkameua": "setkameua-",
                      "setkamemd": "setkamemd-", "wtt": "wtt-",
                      "utr": "utr-", "atpdb": "atp-doubles-",
                      "wtadb": "wta-doubles-"}
#: Table tennis plays the same pair repeatedly in a day (PMUS "-dh2"), so
#: its start-time tolerance is tight; tennis order-of-play times slip.
_PARTICIPANT_TOL_DEFAULT = {"setkamecz": 600.0, "setkameua": 600.0,
                            "setkamemd": 600.0, "wtt": 600.0,
                            # doubles follow singles on the order of play:
                            # LIVE 2026-12-02 aec-atpdb-ariascarou-... is
                            # 15:00Z on PMUS, 13:00Z on intl (one pair can
                            # not play twice within 3 h)
                            "atpdb": 10800.0, "wtadb": 10800.0}


def participant_match_on() -> bool:
    return os.getenv("PMUS_INTL_PARTICIPANT_MATCH", "0").strip() == "1"


def participant_leagues() -> Tuple[str, ...]:
    """Leagues the participant matcher may map (env, default every key of
    PARTICIPANT_PREFIX). A league without a prefix is ignored; esports is
    never in PARTICIPANT_PREFIX (it stays fail closed)."""
    raw = os.getenv("PMUS_INTL_PARTICIPANT_LEAGUES", "")
    got = [x.strip().lower() for x in raw.split(",") if x.strip()] or \
        list(PARTICIPANT_PREFIX)
    return tuple(x for x in got if x in PARTICIPANT_PREFIX)


def _participant_tol_s(league: str) -> float:
    try:
        v = float(os.getenv("PMUS_INTL_PARTICIPANT_START_TOL_S", "") or "nan")
    except ValueError:
        v = float("nan")
    if v == v and v >= 0:                                # not NaN
        return v
    return _PARTICIPANT_TOL_DEFAULT.get(league, 3600.0)


def _ts(x: Any) -> Optional[float]:
    """Epoch seconds of '2026-12-02T17:00:00Z' / '2026-12-02 17:00:00+00'."""
    from datetime import datetime
    s = str(x or "").strip().replace(" ", "T")
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    elif len(s) >= 3 and s[-3] in "+-" and s[-3:].lstrip("+-").isdigit():
        s += ":00"                                       # "+00" -> "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.timestamp()


def _strip_paren(x: Any) -> str:
    import re
    return re.sub(r"\([^)]*\)", " ", str(x or ""))


def _person_key(name: Any) -> Optional[Tuple[str, ...]]:
    """A singles player as the SORTED tuple of its name words (accents and
    punctuation dropped, a "(2005)" disambiguator dropped): "Chacon,
    Andrea" == "Andrea Chacon"; "Zaika Bohdan" == "Zaika Bohdan". At least
    two words (a lone surname never identifies a player)."""
    w = _words(_strip_paren(name)).split()
    return tuple(sorted(w)) if len(w) >= 2 else None


def _pair_key(team: Any) -> Optional[Tuple[str, str]]:
    """A doubles team as its two surnames, a multi-word surname joined:
    "Ambrogi L E / Farjat T" -> ("ambrogi","farjat"); "Oliveira B (2002) /
    Rodrigues N" -> ("oliveira","rodrigues"); intl "Ambrogi/Farjat" -> the
    same. (Matching uses _pair_words, which keeps the word boundaries.)"""
    w = _pair_words(team)
    return None if w is None else ("".join(w[0]), "".join(w[1]))


def _pair_words(team: Any
                ) -> Optional[Tuple[Tuple[str, ...], Tuple[str, ...]]]:
    """A doubles team as its two surnames, each a tuple of words: initials
    and disambiguators dropped. "Couto Loureiro J V / Leite W" ->
    (("couto","loureiro"), ("leite",)). An initial is a
    token after the first that is one letter, or written in capitals and
    at most two letters (LIVE 2026-12-02: "Tsitsipas PE"); "Dutra Da Silva"
    keeps "da" (not capitals)."""
    parts = str(team or "").split("/")
    if len(parts) != 2:
        return None
    out = []
    for p in parts:
        toks = _strip_paren(p).split()
        keep = [t for i, t in enumerate(toks)
                if i == 0 or not (len(_words(t)) <= 1 or
                                  (t.isupper() and len(_words(t)) <= 2))]
        w = tuple(x for x in _words(" ".join(keep)).split()
                  if len(x) > 1 and not x.isdigit())
        if not w:
            return None
        out.append(w)
    return (out[0], out[1])


def _edit1(a: str, b: str) -> bool:
    """Levenshtein distance <= 1."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:] if len(a) < len(b) else a[i + 1:] == b[i + 1:]


def _surname_level(a: Any, b: Any) -> int:
    """2: the same surname -- equal; or one a whole-word prefix or suffix
    of the other's compound ("couto" / "couto loureiro", "diez" /
    "mansilla diez", "reyes" / "reyes-varela"); or the joined compound
    ending in the other ('larrayaguidi' / 'guidi'); the shorter at least 4
    letters. 1: one letter apart, both at least 7 letters (transliteration:
    "Belozertsev" / "Bilozertsev", "Uzhylovskyi" / "Uzhylovsky"). 0: not."""
    a = (a,) if isinstance(a, str) else tuple(a)
    b = (b,) if isinstance(b, str) else tuple(b)
    ja, jb = "".join(a), "".join(b)
    if ja == jb:
        return 2
    (s_, js), (l_, jl) = sorted(((a, ja), (b, jb)), key=lambda x: len(x[1]))
    if len(js) >= 4 and (jl.endswith(js) or
                         l_[:len(s_)] == s_ or l_[-len(s_):] == s_):
        return 2
    if len(js) >= 7 and _edit1(ja, jb):
        return 1
    return 0


def _surname_same(a: Any, b: Any) -> bool:
    return _surname_level(a, b) == 2


def _same_side(got: Any, want: Any, doubles: bool) -> bool:
    """Singles: the same name key. Doubles: both partners the same surname
    (any order), at most one of the two by the one-letter rule."""
    if got is None or want is None:
        return False
    if not doubles:
        return got == want
    for x, y in ((got[0], got[1]), (got[1], got[0])):
        la, lb = _surname_level(x, want[0]), _surname_level(y, want[1])
        if la and lb and la + lb >= 3:
            return True
    return False


def resolve_by_participants(gamma_get: Callable[[str], Any], slug: str,
                            pm_market: Optional[Mapping[str, Any]]
                            ) -> Optional[str]:
    """Token for PMUS YES via participant_hits (see there); None unless
    exactly one intl market matches."""
    hits = {str(toks[0] if fwd else toks[1])
            for _ev, _x, toks, fwd in participant_hits(gamma_get, slug,
                                                       pm_market)}
    return hits.pop() if len(hits) == 1 else None


def racket_lines_on() -> bool:
    """PMUS_RACKET_LINES=1 (default off): tennis / table-tennis total-sets
    and set-winner markets get an intl token (resolve_racket_line)."""
    return os.getenv("PMUS_RACKET_LINES", "0").strip() == "1"


#: intl sportsMarketType values accepted per racket kind. READ 2026-12-08
#: (public gamma events, keyless; Next Gen ATP Finals atp-cina-blanc-,
#: atp-landalu-schwaer-2026-12-09): tennis_set_totals (line 2.5, outcomes
#: "Over 2.5"/"Under 2.5"), tennis_first_set_winner (line null),
#: tennis_set_winner (line = set number, 2..), plus tennis_match_totals,
#: tennis_set_handicap, tennis_game_handicap (no PMUS twin recorded).
#: Table tennis (setkameua-ostrovs-shniaha-2026-12-08, wtt-*) lists ONLY a
#: moneyline intl: PMUS table-tennis line markets resolve to nothing.
_RACKET_INTL_DEFAULT = {
    "total_sets": ("tennis_set_totals",),
    "set_winner": ("tennis_first_set_winner", "tennis_set_winner")}


def racket_intl_types() -> Dict[str, Tuple[str, ...]]:
    raw = os.getenv("PMUS_RACKET_INTL_TYPES", "").strip()
    if not raw:
        return dict(_RACKET_INTL_DEFAULT)
    out: Dict[str, Tuple[str, ...]] = {}
    for part in raw.split(","):
        k, _, v = part.partition(":")
        out[k.strip()] = tuple(x.strip() for x in v.split("|") if x.strip())
    return out


def _dec_eq(a: Any, b: Any) -> bool:
    try:
        from decimal import Decimal
        return Decimal(str(a)) == Decimal(str(b))
    except Exception:                                     # noqa: BLE001
        return False


def resolve_racket_line(gamma_get: Callable[[str], Any],
                        pm_get: Callable[[str], Any], slug: str,
                        pm_market: Optional[Mapping[str, Any]]
                        ) -> Optional[str]:
    """The intl token that pays when PMUS YES of a tennis / table-tennis
    line market wins, or None (fail closed). Not gated on the match's
    moneyline being a slate target: the sibling aec- market is READ (one
    PMUS GET) only for its participants and start time, and the intl match
    is found by participant_hits (exactly one intl event). Then exactly one
    open intl market of that event must have an accepted type and:
      total_sets  the same line; outcomes Over/Under; PMUS outcome[0] is
                  Over (-> Over token) or Under (-> Under token)
      set_winner  set 1: tennis_first_set_winner; set N: tennis_set_winner
                  with line N; PMUS outcome[0] matched by name.
    ATP/WTA singles find the intl event by the exact slug (aec- removed),
    other leagues by participants."""
    from src import pmus_market_types as MT
    if not racket_lines_on() or not isinstance(pm_market, Mapping) or \
            pm_market.get("closed"):
        return None
    try:
        spec = MT.racket_spec(slug)
    except MT.Refusal:
        return None
    exact = spec["league"] in ("atp", "wta")     # intl slug = aec- removed
    if not exact and spec["league"] not in participant_leagues():
        return None
    po = _json_list(pm_market.get("outcomes"))
    if not po or len(po) != 2:
        return None
    if spec["kind"] == "total_sets":
        pl = pm_market.get("line")
        if pl is not None and not _dec_eq(pl, spec["line"]):
            return None                       # slug and venue disagree
        want = str(po[0]).strip().lower()
        if want not in ("over", "under") or \
                str(po[1]).strip().lower() != \
                {"over": "under", "under": "over"}[want]:
            return None
    if exact:
        es0 = spec["sibling"][len("aec-"):]
        got0 = gamma_get("/events?slug=%s" % es0) or []
        evs = {str(e.get("slug")): e for e in (
            got0 if isinstance(got0, list) else [got0])
            if isinstance(e, Mapping) and e.get("slug") == es0 and
            not e.get("closed")}
    else:
        sd = pm_get(f"/v1/market/slug/{spec['sibling']}") or {}
        sib = sd.get("market") if isinstance(sd, Mapping) and \
            "market" in sd else sd
        hits = participant_hits(gamma_get, spec["sibling"], sib)
        evs = {str(ev.get("slug")): ev for ev, _x, _t, _f in hits}
    if len(evs) != 1:
        return None
    es, ev = next(iter(evs.items()))
    types = racket_intl_types().get(spec["kind"], ())
    markets = [x for x in ev.get("markets") or [] if isinstance(x, Mapping)
               and str(x.get("sportsMarketType") or "") in types]
    if not markets:
        full = gamma_get("/events?slug=%s" % es) or []
        full = full[0] if isinstance(full, list) and full else full
        markets = [x for x in (full or {}).get("markets") or []
                   if isinstance(x, Mapping) and
                   str(x.get("sportsMarketType") or "") in types]
    lg = spec["league"]
    doubles = lg in ("atpdb", "wtadb")
    key = _pair_words if doubles else _person_key
    got = set()
    for x in markets:
        if x.get("closed"):
            continue
        io, toks = _json_list(x.get("outcomes")), \
            _json_list(x.get("clobTokenIds"))
        if not io or not toks or len(io) != 2 or len(toks) != 2:
            continue
        if spec["kind"] == "total_sets":
            if not _dec_eq(x.get("line"), spec["line"]):
                continue
            # intl writes "Over 2.5" / "Under 2.5": the point must match
            lo = []
            for o in io:
                w_ = str(o).strip().lower().split()
                if len(w_) == 2 and not _dec_eq(w_[1], spec["line"]):
                    w_ = []
                lo.append(w_[0] if w_ and len(w_) <= 2 else "")
            if sorted(lo) != ["over", "under"]:
                continue
            got.add(str(toks[lo.index(want)]))
        else:
            t_ = str(x.get("sportsMarketType") or "")
            if (spec["set"] == 1) != (t_ == "tennis_first_set_winner") or \
                    (spec["set"] > 1 and
                     not _dec_eq(x.get("line"), spec["set"])):
                continue
            w = key(po[0])
            o = key(po[1])
            if w is None or o is None:
                continue
            a, b = key(io[0]), key(io[1])
            fwd = _same_side(a, w, doubles) and _same_side(b, o, doubles)
            rev = _same_side(a, o, doubles) and _same_side(b, w, doubles)
            if fwd == rev:
                continue
            got.add(str(toks[0] if fwd else toks[1]))
    return got.pop() if len(got) == 1 else None


def participant_hits(gamma_get: Callable[[str], Any], slug: str,
                     pm_market: Optional[Mapping[str, Any]]) -> list:
    """PMUS_INTL_PARTICIPANT_MATCH: the intl token for PMUS YES by the two
    PARTICIPANTS and the START TIME, for leagues whose intl slug and name
    order differ. None (fail closed) unless EVERY check holds and exactly
    one intl market (token) satisfies them:

      PMUS  aec- slug, league in participant_leagues(); open; exactly two
            distinct outcomes; marketSides one long + one short labelled
            outcome[0] / outcome[1]; a parseable gameStartTime.
      intl  event slug starts with the league's intl prefix; event and
            market open; the market is the event's own slug, typed
            'moneyline', exactly two outcomes and two tokens; its
            gameStartTime (else the event's startTime) within the league
            tolerance of PMUS's (table tennis 600 s, else 3600 s;
            PMUS_INTL_PARTICIPANT_START_TOL_S overrides).
      names BOTH sides equal (singles: every name word, any order within a
            name; doubles: both surnames of both partners). Intl in the
            same order -> its first token; swapped -> its second token
            (the one that pays when PMUS YES wins). Each intl outcome must
            match exactly one PMUS side."""
    if not str(slug).startswith("aec-") or \
            not isinstance(pm_market, Mapping) or pm_market.get("closed"):
        return []
    parts = str(slug).split("-")
    if len(parts) < 3:
        return []
    lg = parts[1].lower()
    if lg not in participant_leagues():
        return []
    pre = PARTICIPANT_PREFIX[lg]
    doubles = lg in ("atpdb", "wtadb")
    key = _pair_words if doubles else _person_key
    po = _json_list(pm_market.get("outcomes"))
    if not po or len(po) != 2:
        return []
    sides = [s for s in pm_market.get("marketSides") or []
             if isinstance(s, Mapping)]
    longs = [s for s in sides if s.get("long") is True]
    shorts = [s for s in sides if s.get("long") is False]
    if len(sides) != 2 or len(longs) != 1 or len(shorts) != 1 or \
            _words(longs[0].get("description")) != _words(po[0]) or \
            _words(shorts[0].get("description")) != _words(po[1]):
        return []
    want = [key(po[0]), key(po[1])]
    if None in want or _same_side(want[0], want[1], doubles):
        return []
    t0 = _ts(pm_market.get("gameStartTime"))
    if t0 is None:
        return []
    tol = _participant_tol_s(lg)
    # search by the first-named player's SURNAME: doubles "Ambrogi L E /
    # ..." and UTR "Chacon, Andrea" put it first (before '/' or ','), as
    # Setka leagues do ("Zaika Bohdan"); otherwise the longest name word
    first = po[0].split("/")[0] if doubles else po[0].split(",")[0]
    q_words = [w for w in _words(_strip_paren(first)).split() if len(w) > 1]
    if not q_words:
        return []
    import urllib.parse
    q = q_words[0] if (doubles or "," in po[0] or lg.startswith("setka")) \
        else max(q_words, key=len)
    res = gamma_get("/public-search?" + urllib.parse.urlencode(
        {"q": q, "limit_per_type": 40, "events_status": "active"})) or {}
    hits: list = []
    for ev in (res.get("events") or []) if isinstance(res, Mapping) else []:
        if not isinstance(ev, Mapping) or ev.get("closed"):
            continue
        es = str(ev.get("slug") or "")
        if not es.startswith(pre):
            continue
        for x in ev.get("markets") or []:
            if not isinstance(x, Mapping) or x.get("slug") != es or \
                    x.get("closed") or \
                    str(x.get("sportsMarketType") or "") != "moneyline":
                continue
            io, toks = _json_list(x.get("outcomes")), \
                _json_list(x.get("clobTokenIds"))
            if not io or not toks or len(io) != 2 or len(toks) != 2:
                continue
            ti = _ts(x.get("gameStartTime")) or _ts(ev.get("startTime"))
            if ti is None or abs(ti - t0) > tol:
                continue
            got = [key(io[0]), key(io[1])]
            if None in got:
                continue
            fwd = _same_side(got[0], want[0], doubles) and \
                _same_side(got[1], want[1], doubles)
            rev = _same_side(got[0], want[1], doubles) and \
                _same_side(got[1], want[0], doubles)
            if fwd == rev:                     # neither, or ambiguous
                continue
            hits.append((ev, x, toks, fwd))
    return hits


# ------------------------------------------------- PMUS_ESPORTS_FAIR_MAP
#: OWNER 2026-12-02: "development and read-only validation of CS2, Dota 2
#: and Valorant market mapping to international Polymarket and Kalshi. This
#: is not authorization for live esports trading." Default OFF. With it on,
#: PMUS esports MATCH-winner markets are mapped to the international
#: match-winner market and a live fair is computed and LOGGED. Trading
#: stays blocked twice over: (1) the existing esports fail-closed rule
#: (pmus_sports_two_sided.esports_late) is untouched and is never fed the
#: format found here; (2) esports_order_block() refuses every esports
#: order at Engine.place while this flag is on. There is no setting in this
#: module that allows an esports order.
#:
#: LIVE 2026-12-02 (analysis/l5/sports/ESPORTS_DOUBLES_TT_COVERAGE_20261202
#: .md): intl lists each match as an event whose own market (slug == event
#: slug, sportsMarketType 'moneyline', groupItemTitle 'Match Winner') is
#: the series winner; map winners are separate 'child_moneyline' markets
#: (-game1, -game2) and are never used. Intl slugs carry their own team
#: codes ("cs2-envy-nxs1" for PMUS "aec-cs2-envy-nxs"), event dates are not
#: PMUS's ("val-9z-uw1-2026-12-03" for "aec-valorant-9z-uw-2026-12-04") and
#: start times differ by up to ~10 min. Both venues carry the PandaScore
#: team id (PMUS marketSides[].team.providerIds, intl event teams[].
#: providerId): 181 of 182 PMUS sides found their intl team by that id.
ESPORTS_INTL_PREFIX = {"cs2": "cs2-", "dota2": "dota2-", "valorant": "val-"}
#: Leagues refused at order admission while the mapping flag is on: the
#: three mapped ones plus every other esports code (belt and braces; the
#: engine also passes its own is_esports verdict).
ESPORTS_GATE_LEAGUES = frozenset((
    "cs2", "cs", "csgo", "dota2", "dota", "valorant", "val", "lol", "ow",
    "cod", "r6", "rl", "sc2", "mlbb", "kog", "hok", "apex", "pubg", "ff",
    "esports"))
#: The only PMUS market type mapped: the match (series) winner.
ESPORTS_PM_TYPE = "esports_match_winner"
#: Per-slug mapping evidence (intl slug, format, how matched) for logging.
ESPORTS_META: Dict[str, Dict[str, Any]] = {}


def esports_fair_map_on() -> bool:
    return os.getenv("PMUS_ESPORTS_FAIR_MAP", "0").strip() == "1"


def esports_leagues() -> Tuple[str, ...]:
    raw = os.getenv("PMUS_ESPORTS_FAIR_LEAGUES", "")
    got = [x.strip().lower() for x in raw.split(",") if x.strip()] or \
        list(ESPORTS_INTL_PREFIX)
    return tuple(x for x in got if x in ESPORTS_INTL_PREFIX)


def esports_order_block(slug: str, is_esports: bool = False
                        ) -> Optional[str]:
    """Why an order in `slug` must not be admitted, else None. While
    PMUS_ESPORTS_FAIR_MAP is on, EVERY esports order (opening, extend,
    completion) is refused: the flag authorises mapping and fair logging,
    never trading. With the flag off this returns None and the engine is
    exactly as before (esports stays closed by its own fail-closed rule)."""
    if not esports_fair_map_on():
        return None
    parts = str(slug or "").split("-")
    lg = parts[1].lower() if len(parts) > 1 else ""
    if is_esports or lg in ESPORTS_GATE_LEAGUES:
        return "esports_trading_blocked"
    return None


def esports_format(text: Any) -> Optional[int]:
    """Best-of from an intl title/question: "... vs NIP (BO3) - ..." -> 3.
    None unless exactly one "(BOn)" with 1 <= n <= 7."""
    import re
    got = re.findall(r"\(\s*bo\s*(\d+)\s*\)", str(text or ""), re.I)
    if len(set(got)) != 1:
        return None
    n = int(got[0])
    return n if 1 <= n <= 7 else None


def _pandascore_id(side: Mapping[str, Any]) -> Optional[str]:
    tm = side.get("team") if isinstance(side.get("team"), Mapping) else {}
    ids = {str(p.get("providerId")) for p in tm.get("providerIds") or []
           if isinstance(p, Mapping) and
           str(p.get("provider") or "").upper() == "PROVIDER_PANDASCORE" and
           str(p.get("providerId") or "").strip()}
    return ids.pop() if len(ids) == 1 else None


def _intl_team_id(ev: Mapping[str, Any], outcome: Any) -> Optional[str]:
    """PandaScore id of the intl event team NAMED exactly as `outcome`."""
    ids = {str(t.get("providerId")) for t in ev.get("teams") or []
           if isinstance(t, Mapping) and t.get("providerId") not in
           (None, "") and _words(t.get("name")) == _words(outcome)}
    return ids.pop() if len(ids) == 1 else None


def resolve_esports(gamma_get: Callable[[str], Any], slug: str,
                    pm_market: Optional[Mapping[str, Any]]
                    ) -> Optional[Dict[str, Any]]:
    """PMUS_ESPORTS_FAIR_MAP: {'token', 'intl_slug', 'bo', 'how',
    'start_diff_s'} for the intl MATCH-winner token that pays when PMUS YES
    wins, or None (fail closed) unless EVERY check holds and exactly one
    intl market qualifies:

      PMUS  aec-<cs2|dota2|valorant>- slug in esports_leagues(); open;
            sportsMarketType 'esports_match_winner' (map, handicap and
            total markets are never mapped); exactly two distinct outcomes
            labelled by one long + one short side; a gameStartTime.
      intl  event slug with the game's intl prefix (cs2-, dota2-, val-);
            event and market open; the event's OWN market (slug == event
            slug) typed 'moneyline' with two outcomes and two tokens
            (child_moneyline map winners are refused); start within
            PMUS_ESPORTS_START_TOL_S (default 7200 s) of PMUS's.
      teams when PMUS and intl both carry PandaScore ids for both sides,
            the ids decide (a disagreement refuses; names are not tried);
            otherwise the normalised full names must be equal. No
            abbreviation, prefix or subset matching.
      side  intl in PMUS order -> its first token; swapped -> its second."""
    if not str(slug).startswith("aec-") or \
            not isinstance(pm_market, Mapping) or pm_market.get("closed"):
        return None
    parts = str(slug).split("-")
    if len(parts) < 3 or parts[1].lower() not in esports_leagues():
        return None
    pre = ESPORTS_INTL_PREFIX[parts[1].lower()]
    if str(pm_market.get("sportsMarketType") or "") != ESPORTS_PM_TYPE:
        return None
    po = _json_list(pm_market.get("outcomes"))
    if not po or len(po) != 2 or _words(po[0]) == _words(po[1]):
        return None
    sides = [s for s in pm_market.get("marketSides") or []
             if isinstance(s, Mapping)]
    longs = [s for s in sides if s.get("long") is True]
    shorts = [s for s in sides if s.get("long") is False]
    if len(sides) != 2 or len(longs) != 1 or len(shorts) != 1 or \
            _words(longs[0].get("description")) != _words(po[0]) or \
            _words(shorts[0].get("description")) != _words(po[1]):
        return None
    want_ids = [_pandascore_id(longs[0]), _pandascore_id(shorts[0])]
    want_nm = [_words(po[0]), _words(po[1])]
    t0 = _ts(pm_market.get("gameStartTime"))
    if t0 is None:
        return None
    try:
        tol = float(os.getenv("PMUS_ESPORTS_START_TOL_S", "") or 7200.0)
    except ValueError:
        tol = 7200.0
    import urllib.parse
    hits: Dict[str, Dict[str, Any]] = {}
    seen = set()
    for q in (po[0], po[1]):
        res = gamma_get("/public-search?" + urllib.parse.urlencode(
            {"q": str(q).strip(), "limit_per_type": 40,
             "events_status": "active"})) or {}
        for ev in (res.get("events") or []) \
                if isinstance(res, Mapping) else []:
            if not isinstance(ev, Mapping) or ev.get("closed"):
                continue
            es = str(ev.get("slug") or "")
            if not es.startswith(pre) or es in seen:
                continue
            seen.add(es)
            for x in ev.get("markets") or []:
                if not isinstance(x, Mapping) or x.get("slug") != es or \
                        x.get("closed") or \
                        str(x.get("sportsMarketType") or "") != "moneyline":
                    continue
                io, toks = _json_list(x.get("outcomes")), \
                    _json_list(x.get("clobTokenIds"))
                if not io or not toks or len(io) != 2 or len(toks) != 2:
                    continue
                ti = _ts(x.get("gameStartTime")) or _ts(ev.get("startTime"))
                if ti is None or abs(ti - t0) > tol:
                    continue
                got_ids = [_intl_team_id(ev, io[0]), _intl_team_id(ev, io[1])]
                if None not in want_ids and None not in got_ids:
                    how = "pandascore_id"
                    fwd = got_ids == want_ids
                    rev = got_ids == want_ids[::-1]
                else:
                    how = "name"
                    got_nm = [_words(io[0]), _words(io[1])]
                    fwd = got_nm == want_nm
                    rev = got_nm == want_nm[::-1]
                if fwd == rev:                 # neither, or ambiguous
                    continue
                tok = str(toks[0] if fwd else toks[1])
                hits[tok] = {
                    "token": tok, "intl_slug": es, "how": how,
                    "bo": esports_format(ev.get("title")) or
                    esports_format(x.get("question")),
                    "start_diff_s": round(ti - t0),
                    "swapped": bool(rev)}
        if hits:
            break
    if len(hits) != 1:
        return None
    got = next(iter(hits.values()))
    ESPORTS_META[str(slug)] = dict(got)
    return got


#: Words that never identify a school on their own ("Kansas State" and
#: "Kansas" share "kansas", never "state").
_SCHOOL_STOP = frozenset((
    "state", "st", "university", "univ", "u", "college", "of", "the", "at",
    "and", "a", "m", "tech", "saint", "san", "north", "south", "east",
    "west", "northern", "southern", "eastern", "western", "central"))


def _side_ids(sd: Mapping[str, Any], label: Any) -> Optional[Dict[str, Any]]:
    """One PMUS side's identities: nicknames (alias / description / outcome
    label) and school forms (name / safeName / displayAbbreviation /
    abbreviation), all as _words."""
    tm = sd.get("team") if isinstance(sd.get("team"), Mapping) else {}
    nicks = {_words(x) for x in (tm.get("alias"), sd.get("description"),
                                 label)} - {""}
    schools = {_words(tm.get(k)) for k in (
        "name", "safeName", "displayAbbreviation", "abbreviation")} - {""}
    schools -= nicks
    if not nicks or not schools:
        return None
    full = nicks | schools | {"%s %s" % (s, n) for s in schools
                              for n in nicks}
    toks = {t for s in schools for t in s.split()} - _SCHOOL_STOP
    return {"nicks": nicks, "full": full, "toks": toks}


def _names_team(intl: str, me: Mapping[str, Any],
                other: Mapping[str, Any]) -> bool:
    """Intl outcome `intl` (already _words) names team `me`: equal to one of
    its identities or "<school> <nickname>", or "<prefix> <its nickname>"
    whose prefix carries one of ITS distinctive school words and none of
    the other team's."""
    if intl in me["full"]:
        return True
    for n in me["nicks"]:
        if intl.endswith(" " + n):
            pre = set(intl[:-len(n) - 1].split())
            if pre & me["toks"] and not pre & other["toks"]:
                return True
    return False


def resolve_two_sided(gamma_get: Callable[[str], Any], slug: str,
                      pm_market: Optional[Mapping[str, Any]]
                      ) -> Optional[str]:
    """LIVE 2026-12-01 19:37Z: college basketball never got an intl price.
    PMUS names CBB outcomes by nickname (["Spartans","Keydets"], teams
    "UNC Greensboro"/"VMI") while intl uses "School Nickname" (["UNCG
    Spartans","VMI Keydets"]), which neither the exact first-outcome rule
    nor the YES-alias rule of resolve_token accepts. Called only after
    resolve_token refused, so every market it already matched (NBA/NHL
    exact) is unchanged. Returns the intl token for PMUS YES (outcome[0] =
    the long side) only when EVERY check holds:

      * aec- slug; the intl market is the ONE row whose slug is exactly the
        PMUS slug minus 'aec-' (same teams, same date); a moneyline if
        typed; neither venue's market closed;
      * both venues have exactly two distinct outcomes, intl two tokens;
        PMUS has one long and one short side, labelled outcome[0] and
        outcome[1] respectively;
      * intl outcome[0] names the long team and NOT the short team, intl
        outcome[1] names the short team and NOT the long team (so a
        reversed intl market is refused);
      * no shared nickname: the two PMUS teams' nicknames are disjoint,
        and no nickname ends both intl outcomes."""
    if not str(slug).startswith("aec-") or \
            not isinstance(pm_market, Mapping) or pm_market.get("closed"):
        return None
    base = slug[4:]
    po = _json_list(pm_market.get("outcomes"))
    if not po or len(po) != 2 or _words(po[0]) == _words(po[1]):
        return None
    sides = [s for s in pm_market.get("marketSides") or []
             if isinstance(s, Mapping)]
    longs = [s for s in sides if s.get("long") is True]
    shorts = [s for s in sides if s.get("long") is False]
    if len(sides) != 2 or len(longs) != 1 or len(shorts) != 1:
        return None
    if _words(longs[0].get("description")) != _words(po[0]) or \
            _words(shorts[0].get("description")) != _words(po[1]):
        return None
    yes, no = _side_ids(longs[0], po[0]), _side_ids(shorts[0], po[1])
    if yes is None or no is None or yes["nicks"] & no["nicks"]:
        return None
    rows = gamma_get(f"/markets?slug={base}") or []
    if not rows or not isinstance(rows, list):
        evs = gamma_get(f"/events?slug={base}") or []
        rows = [x for e in (evs if isinstance(evs, list) else [])
                if isinstance(e, Mapping)
                for x in (e.get("markets") or [])]
    rows = [r for r in rows if isinstance(r, Mapping)
            and r.get("slug") == base]
    if len(rows) != 1:
        return None
    m = rows[0]
    if m.get("closed") or str(m.get("sportsMarketType") or "moneyline") \
            != "moneyline":
        return None
    io, toks = _json_list(m.get("outcomes")), _json_list(m.get("clobTokenIds"))
    if not io or not toks or len(io) != 2 or len(toks) != 2:
        return None
    i0, i1 = _words(io[0]), _words(io[1])
    if not i0 or not i1 or i0 == i1:
        return None
    for n in yes["nicks"] | no["nicks"]:
        if (i0 == n or i0.endswith(" " + n)) and \
                (i1 == n or i1.endswith(" " + n)):
            return None
    if _names_team(i0, yes, no) and not _names_team(i0, no, yes) and \
            _names_team(i1, no, yes) and not _names_team(i1, yes, no):
        return str(toks[0])
    return None


class _IntlSocket:
    """Shared: the intl public market socket feeding an IntlBook for the
    assets in self.tokens (slug -> token). Subclasses set tokens/_lock."""

    def _notify(self, msg: Any) -> None:
        """Hook for subclasses; called after each ingested message."""

    # ---------------------------------------------------------- intl socket
    def _ws_thread(self) -> None:
        import asyncio
        try:
            asyncio.run(self._ws_run())
        except Exception as exc:                          # noqa: BLE001
            self.ws_state["last_err"] = f"{type(exc).__name__}:{exc}"[:160]

    async def _ws_run(self) -> None:
        import asyncio
        import websockets
        backoff = 2.0
        while not self.stop:
            with self._lock:
                want = sorted(set(self.tokens.values()))
            if not want:
                await asyncio.sleep(5)
                continue
            try:
                async with websockets.connect(INTL_WS, open_timeout=15,
                                              ping_interval=None) as ws:
                    await ws.send(json.dumps({"assets_ids": want,
                                              "type": "market"}))
                    self.ws_state["connected"] = True
                    backoff = 2.0
                    last_ping = time.monotonic()
                    while not self.stop:
                        with self._lock:
                            now_want = sorted(set(self.tokens.values()))
                        if now_want != want:
                            break                     # resubscribe
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 10)
                        except asyncio.TimeoutError:
                            raw = None
                        if time.monotonic() - last_ping > 10:
                            await ws.send("PING")
                            last_ping = time.monotonic()
                        if not raw or raw == "PONG":
                            continue
                        try:
                            msg = json.loads(raw)
                            self.intl.ingest(msg)
                            self.ws_state["msgs"] += 1
                            self._notify(msg)
                        except (TypeError, ValueError):
                            continue
            except Exception as exc:                      # noqa: BLE001
                self.ws_state["errors"] += 1
                self.ws_state["last_err"] = \
                    f"{type(exc).__name__}:{str(exc)[:120]}"
            self.ws_state["connected"] = False
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 120.0)


class XvPaper(_IntlSocket):
    """Runner. READ functions only: targets() -> PMUS sports targets,
    pm_get(path) -> PMUS public gateway JSON, gamma_get(path) -> gamma JSON.
    No order-path handle is ever given to this object."""

    def __init__(self, targets: Callable[[], list], pm_get: Callable,
                 gamma_get: Callable, log: Callable, *, max_markets: int = 20,
                 poll_gap_s: float = 0.35, intl_max_age_s: float = 30.0,
                 refresh_s: float = 300.0, summary_s: float = 600.0,
                 tape_event: Optional[Callable] = None,
                 kalshi: Optional[Any] = None,
                 kalshi_max_age_s: float = 10.0):
        self.targets, self.pm_get, self.gamma_get = targets, pm_get, gamma_get
        self.log, self.tape_event = log, tape_event
        self.max_markets, self.gap = max_markets, poll_gap_s
        self.intl_max_age, self.refresh_s = intl_max_age_s, refresh_s
        self.summary_s = summary_s
        self.intl = IntlBook()
        self.paper = PaperBook()
        # second, independent fair-value source (src/pmus_sports_kalshi.py)
        self.kalshi = kalshi
        self.kalshi_max_age = kalshi_max_age_s
        self.paper_k = PaperBook()
        self.kt: Dict[str, str] = {}
        self._kres: Dict[str, Optional[str]] = {}
        self.tokens: Dict[str, str] = {}
        self._lock = threading.Lock()
        self.stop = False
        self.ws_state = {"connected": False, "msgs": 0, "errors": 0,
                         "last_err": None}
        self.stats = {"polls": 0, "edges": 0, "entries": 0, "no_intl": 0,
                      "k_edges": 0, "k_entries": 0, "no_kalshi": 0}
        # intl vs Kalshi on the same market at the same moment
        self.agree = {"both": 0, "abs_gap_sum": 0.0, "gap_ge_2c": 0}

    def _emit(self, kind: str, **kw: Any) -> None:
        self.log(kind, **kw)
        if self.tape_event is not None:
            try:
                self.tape_event(kind, kw)
            except Exception:                             # noqa: BLE001
                pass

    # ---------------------------------------------------------- discovery
    def refresh(self) -> None:
        found: Dict[str, str] = {}
        kfound: Dict[str, str] = {}
        for tg in self.targets() or []:
            slug = str(tg.get("slug") or "")
            if not slug.startswith("aec-") or "cricket" in slug:
                continue
            need_intl = slug not in self.tokens
            need_k = self.kalshi is not None and slug not in self._kres
            m = None
            if need_intl or need_k:
                try:
                    md = self.pm_get(f"/v1/market/slug/{slug}") or {}
                    m = md.get("market") if isinstance(md, Mapping) and \
                        "market" in md else md
                except Exception:                         # noqa: BLE001
                    m = None
            if not need_intl:
                found[slug] = self.tokens[slug]
            elif isinstance(m, Mapping):
                try:
                    # same matcher as the guard: exact, YES aliases, then
                    # the two-sided school/nickname check (CBB)
                    tok = resolve_market(self.gamma_get, slug, m)
                except Exception:                         # noqa: BLE001
                    tok = None
                if tok:
                    found[slug] = tok
            if need_k and isinstance(m, Mapping):
                try:
                    self._kres[slug] = self.kalshi.resolve(slug, m)
                except Exception:                         # noqa: BLE001
                    pass                                  # retried next time
            if self._kres.get(slug):
                kfound[slug] = self._kres[slug]
            if len(set(found) | set(kfound)) >= self.max_markets:
                break
        with self._lock:
            self.tokens = found
            self.kt = kfound
        if self.kalshi is not None:
            self.kalshi.set_want(kfound.values())
        self._emit("XV_PAPER_MARKETS", n=len(found), slugs=sorted(found),
                   kalshi_n=len(kfound),
                   kalshi_only=sorted(set(kfound) - set(found)))

    # ---------------------------------------------------------- PMUS poll
    def _score(self, source: str, book: "PaperBook", slug: str,
               pb, pa, fv: Optional[Mapping[str, Any]], now: float) -> None:
        if fv is None:
            self.stats["no_intl" if source == "intl" else "no_kalshi"] += 1
            return
        e = edge(pb, pa, fv["bid"], fv["ask"])
        if e is None:
            return
        self.stats["edges" if source == "intl" else "k_edges"] += 1
        rec = book.maybe_enter(slug, e, now, {
            "source": source, "pm_bid": pb, "pm_ask": pa,
            "fv_bid": fv["bid"], "fv_ask": fv["ask"],
            "fv_age_s": round(now - fv["t"], 1)})
        if rec is None:
            return
        self.stats["entries" if source == "intl" else "k_entries"] += 1
        self._emit("XV_PAPER_ENTRY", slug=slug, source=source,
                   side=e["side"], cost=e["cost"], edge=e["edge"],
                   pm_bid=pb, pm_ask=pa, fv_bid=fv["bid"], fv_ask=fv["ask"],
                   fv_age_s=rec["fv_age_s"],
                   pull_signal=("resting PMUS %s ask at %s would be "
                                "picked off" % (e["side"], e["cost"])),
                   label="PAPER ONLY: no order placed")

    def step(self, slug: str, tok: Optional[str], now: float) -> None:
        md = (self.pm_get(f"/v1/markets/{slug}/bbo") or {}).get(
            "marketData") or {}

        def f(v):
            if isinstance(v, Mapping):
                v = v.get("value")
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        pb, pa = f(md.get("bestBid")), f(md.get("bestAsk"))
        self.stats["polls"] += 1
        for src, book in (("intl", self.paper), ("kalshi", self.paper_k)):
            for r in book.mark(slug, pb, pa, now):
                self._emit("XV_PAPER_RESULT", source=src, **r)
        it = self.intl.fresh(tok, self.intl_max_age) if tok else None
        kq = None
        if self.kalshi is not None and self.kt.get(slug):
            kq = self.kalshi.fresh(self.kt[slug], self.kalshi_max_age)
        if it and kq and it["bid"] is not None and it["ask"] is not None:
            gap = abs((it["bid"] + it["ask"]) / 2 - (kq["bid"] + kq["ask"]) / 2)
            self.agree["both"] += 1
            self.agree["abs_gap_sum"] += gap
            self.agree["gap_ge_2c"] += int(gap >= 0.02 - 1e-9)
        if tok:
            self._score("intl", self.paper, slug, pb, pa, it, now)
        if self.kt.get(slug):
            self._score("kalshi", self.paper_k, slug, pb, pa, kq, now)

    def summary(self) -> Dict[str, Any]:
        a = self.agree
        return {"ws": dict(self.ws_state), "stats": dict(self.stats),
                "paper_intl": self.paper.summary(),
                "paper_kalshi": self.paper_k.summary(),
                "kalshi": (dict(self.kalshi.stats) if self.kalshi is not None
                           else None),
                "intl_vs_kalshi": {
                    "both_fresh": a["both"],
                    "mean_abs_mid_gap": (round(a["abs_gap_sum"] / a["both"], 4)
                                         if a["both"] else None),
                    "gap_ge_2c": a["gap_ge_2c"]},
                "label": "PAPER ONLY; theoretical; never P&L"}

    def run(self) -> None:
        threading.Thread(target=self._ws_thread, daemon=True,
                         name="xv-intl-ws").start()
        if self.kalshi is not None:
            self.kalshi.start()
        last_ref = last_sum = 0.0
        while not self.stop:
            now = time.time()
            if now - last_ref > self.refresh_s:
                try:
                    self.refresh()
                except Exception as exc:                  # noqa: BLE001
                    self._emit("XV_PAPER_ERROR", at="refresh",
                               err=f"{type(exc).__name__}:{str(exc)[:120]}")
                last_ref = now
            if now - last_sum > self.summary_s:
                self._emit("XV_PAPER_SUMMARY", **self.summary())
                last_sum = now
            with self._lock:
                slugs = sorted(set(self.tokens) | set(self.kt))
                toks = dict(self.tokens)
            if not slugs:
                time.sleep(5)
                continue
            for slug in slugs:
                if self.stop:
                    break
                try:
                    self.step(slug, toks.get(slug), time.time())
                except Exception as exc:                  # noqa: BLE001
                    self._emit("XV_PAPER_ERROR", at="step", slug=slug,
                               err=f"{type(exc).__name__}:{str(exc)[:120]}")
                time.sleep(self.gap)

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run, daemon=True, name="xv-paper")
        t.start()
        return t


class IntlGuard(_IntlSocket):
    """LIVE-PATH GUARD (default off; PMUS_TWO_SIDED_INTL_GUARD=1).

    The losses were never a lack of fills: 1,004 contracts filled; completed
    pairs made +$8.47, and 37 of 37 markets left with one leg lost ~-$29.
    The lone leg is the fill an informed taker picks off when the price is
    already moving -- and Polymarket intl moves FIRST (offline corr 0.28 vs
    0.02 the other way). So an OPENING bid is posted, and kept, only while
    intl's fair value says it is still cheap:

        YES bid p is unsafe when  p > intl_mid      - margin
        NO  bid q is unsafe when  q > (1 - intl_mid) - margin

    Fails CLOSED for openings: no fresh intl quote -> no opening (require
    mode). Completions are never touched. This object can only answer
    questions and wake the engine; it has no order path."""

    def __init__(self, pm_get: Callable, gamma_get: Callable, *,
                 margin_ticks: int = 1, max_age_s: float = 20.0,
                 require: bool = True, on_change: Optional[Callable] = None,
                 log: Optional[Callable] = None):
        self.pm_get, self.gamma_get = pm_get, gamma_get
        self.margin_ticks, self.max_age = margin_ticks, max_age_s
        self.require = require
        self.on_change = on_change
        self.log = log or (lambda *a, **k: None)
        self.intl = IntlBook()
        self.tokens: Dict[str, str] = {}
        self.resolved: Dict[str, Optional[str]] = {}
        self._pending: List[str] = []
        self._lock = threading.Lock()
        self.stop = False
        self.ws_state = {"connected": False, "msgs": 0, "errors": 0,
                         "last_err": None}
        self._asset_slug: Dict[str, str] = {}
        self.stats = {"blocked": 0, "pulled": 0, "no_intl": 0, "ok": 0}

    # -- matching (background thread: never on the trading loop)
    def prefetch(self, slugs: Iterable[str]) -> None:
        with self._lock:
            for s in slugs:
                if s not in self.resolved and s not in self._pending:
                    self._pending.append(s)

    def token(self, slug: str) -> Optional[str]:
        return self.resolved.get(slug)

    def known(self, slug: str) -> bool:
        return slug in self.resolved

    def track(self, slugs: Iterable[str]) -> None:
        """Subscribe intl for exactly these markets (the engine's active).
        LIVE 2026-11-15 23:43Z: markets selected BEFORE the guard existed
        were never matched (prefetch ran only on new candidates), so the
        guard priced nothing and those markets held every slot. Every
        tracked market is now queued for matching too."""
        slugs = list(slugs)
        self.prefetch(slugs)
        want = {s: self.resolved[s] for s in slugs if self.resolved.get(s)}
        with self._lock:
            self.tokens = want
            self._asset_slug = {t: s for s, t in want.items()}

    #: MARKET-TYPES HOOK (src/pmus_market_hooks.py): slug -> None (resolve
    #: as before) or (True, token | None) for a market only it may resolve.
    resolver_override: Optional[Callable] = None

    def _resolve_one(self, slug: str) -> None:
        tok = None
        ov = self.resolver_override
        if ov is not None:
            try:
                hit = ov(slug)
            except Exception:                             # noqa: BLE001
                hit = (True, None)
            if hit is not None:
                self.resolved[slug] = hit[1]
                return
        try:
            md = self.pm_get(f"/v1/market/slug/{slug}") or {}
            m = md.get("market") if isinstance(md, Mapping) and \
                "market" in md else md
            if racket_lines_on() and \
                    str(slug).startswith(("tsc-", "astatc-", "asc-")):
                tok = resolve_racket_line(self.gamma_get, self.pm_get,
                                          slug, m)
            else:
                tok = resolve_market(self.gamma_get, slug, m)
        except Exception:                                 # noqa: BLE001
            tok = None
        self.resolved[slug] = tok

    def _resolver(self) -> None:
        while not self.stop:
            with self._lock:
                slug = self._pending.pop(0) if self._pending else None
            if slug is None:
                time.sleep(1.0)
                continue
            self._resolve_one(slug)
            time.sleep(0.2)

    # -- the decision (pure given the intl book)
    def verdict(self, slug: str, prices: Mapping[str, Any], tick: Any
                ) -> Dict[str, Any]:
        tok = self.resolved.get(slug)
        it = self.intl.fresh(tok, self.max_age) if tok else None
        if it is None or it["bid"] is None or it["ask"] is None or \
                it["ask"] <= it["bid"]:
            self.stats["no_intl"] += 1
            if self.require and self.alt_fair is not None:
                alt = self._alt_verdict(slug, prices, tick)
                if alt is not None:
                    return alt
            # matched=True while matching is still pending: the engine holds
            # the market; only a market intl CANNOT price is released
            return {"ok": not self.require, "why": "no_fresh_intl",
                    "matched": bool(tok) or slug not in self.resolved}
        mid = (it["bid"] + it["ask"]) / 2
        margin = float(tick) * self.margin_ticks
        fair = {"YES": mid, "NO": 1 - mid}
        bad = {sd: round(fair[sd], 4) for sd, px in prices.items()
               if px is not None and float(px) > fair[sd] - margin + 1e-9}
        if bad:
            return {"ok": False, "why": "intl_says_not_cheap",
                    "intl_mid": round(mid, 4), "unsafe": bad,
                    "intl_age_s": round(self.intl.clock() - it["t"], 1)}
        self.stats["ok"] += 1
        return {"ok": True, "why": "intl_confirms", "intl_mid": round(mid, 4)}

    #: PMUS_INTL_GUARD_SOURCE_AWARE (default off; set by the engine only
    #: with that flag AND PMUS_LIVE_FAIR on): slug -> live_fair.combine()
    #: result, or None. Consulted ONLY when this guard has no fresh intl
    #: book for the market (missing or stale) in require mode.
    alt_fair: Optional[Callable] = None

    def _alt_verdict(self, slug: str, prices: Mapping[str, Any], tick: Any
                     ) -> Optional[Dict[str, Any]]:
        """The verdict from a fresh, independently matched KALSHI fair when
        intl is missing/stale, else None (= the ordinary no_fresh_intl
        refusal). The combined reading must pass live-fair's age, spread
        and disagreement limits (combine()) and come from Kalshi: any other
        source here means a fresh intl reading exists, which the ordinary
        path judges. Same cheapness test and margin as intl. Any error:
        None (fail closed)."""
        try:
            got = self.alt_fair(slug)
            if not got or not got.get("ok") or \
                    got.get("source") != "live:kalshi":
                return None
            mid = float(got["p"])
            if not (0.0 < mid < 1.0):
                return None
        except Exception:                                 # noqa: BLE001
            return None
        margin = float(tick) * self.margin_ticks
        fair = {"YES": mid, "NO": 1 - mid}
        bad = {sd: round(fair[sd], 4) for sd, px in prices.items()
               if px is not None and float(px) > fair[sd] - margin + 1e-9}
        self.stats["kalshi_alt"] = self.stats.get("kalshi_alt", 0) + 1
        if bad:
            return {"ok": False, "why": "kalshi_says_not_cheap",
                    "kalshi_mid": round(mid, 4), "unsafe": bad,
                    "fair_source": "live:kalshi",
                    "kalshi_age_s": got.get("age_s")}
        return {"ok": True, "why": "kalshi_confirms_no_intl",
                "kalshi_mid": round(mid, 4), "fair_source": "live:kalshi",
                "kalshi_age_s": got.get("age_s")}

    # -- PMUS_INTL_SNAPSHOT_REFRESH (default off): bounded book snapshots
    #: snapshot_get(token) -> CLOB /book JSON. Set only by the engine with
    #: the flag on. A quiet intl book sends no ws frames (healthy socket,
    #: nothing changed), so its top ages past max_age; a validated REST
    #: snapshot of the SAME book re-confirms it. A cached price or a ws
    #: heartbeat never refreshes the age; a failed/invalid snapshot leaves
    #: the book stale (fail closed).
    snapshot_get: Optional[Callable] = None
    snap_cfg = {"stale_after_s": 5.0, "every_s": 2.0, "per_cycle": 3,
                "min_gap_s": 6.0, "max_spread": 0.10, "max_jump": 0.15,
                "max_ts_age_s": 15.0, "placeholder_bid": 0.05,
                "placeholder_ask": 0.95, "reject_log_every_s": 60.0,
                # PMUS_INTL_SNAPSHOT_REJECT_BACKOFF_S (default 0 = off):
                # a token whose last snapshot was refused for its CONTENT
                # (one_sided / wide_spread / placeholder / crossed) is not
                # due again for this long. LIVE 2026-12-01: one thin
                # table-tennis book was refused 963 times (wide_spread,
                # then one_sided); a refused book never gets a new top
                # time, so it is always the OLDEST and is fetched first
                # every cycle, ahead of valid quiet books whose fair is
                # about to expire. Reduces requests only; never ages or
                # refreshes any book.
                "reject_backoff_s": float(os.getenv(
                    "PMUS_INTL_SNAPSHOT_REJECT_BACKOFF_S", "0") or 0)}
    _BACKOFF_REASONS = ("one_sided", "wide_spread", "placeholder", "crossed")
    #: snap_priority() -> (slugs with resting orders, slugs with an
    #: actionable want). Set by the engine with the flag on; those markets'
    #: tokens are refreshed first. The per-cycle budget is unchanged.
    snap_priority: Optional[Callable] = None

    def snapshot_check(self, tok: str, bk: Any, observed_ts: float
                       ) -> Tuple[Optional[Dict[str, Any]], str]:
        """(book, "ok") from a CLOB /book snapshot, or (None, reason).

        The /book `timestamp` is the book's LAST-CHANGE time (exchange_ts),
        not server time: a quiet book reads hours old. observed_ts is when
        the fetch completed. Identity: exact asset_id. Integrity: two-sided,
        not crossed, not a placeholder, spread <= max_spread, mid within
        max_jump of the book we hold. Freshness:
          * UNCHANGED (best bid AND best ask exactly equal the book we hold)
            -> the book is verified current at observed_ts;
          * CHANGED -> accepted only if exchange_ts is within max_ts_age_s
            of observed_ts, and dated exchange_ts (never the fetch time)."""
        c = self.snap_cfg
        if not isinstance(bk, Mapping):
            return None, "bad_shape"
        if str(bk.get("asset_id") or "") != str(tok):
            return None, "wrong_asset"
        try:
            bids = [(float(x["price"]), float(x["size"]))
                    for x in bk.get("bids") or [] if float(x["size"]) > 0]
            asks = [(float(x["price"]), float(x["size"]))
                    for x in bk.get("asks") or [] if float(x["size"]) > 0]
        except (KeyError, TypeError, ValueError):
            return None, "bad_levels"
        if not bids or not asks:
            return None, "one_sided"
        bb, ba = max(p for p, _ in bids), min(p for p, _ in asks)
        if not (0.0 < bb < ba < 1.0):
            return None, "crossed"
        if bb <= c["placeholder_bid"] + 1e-9 and \
                ba >= c["placeholder_ask"] - 1e-9:
            return None, "placeholder"
        if ba - bb > c["max_spread"] + 1e-9:
            wmax = float(c.get("wide_book_max_spread") or 0.0)
            if 0.0 < wmax and ba - bb <= wmax + 1e-9:
                # PMUS_FAIR_SPREAD_AWARE: the refusal stands (the top is NOT
                # refreshed, so no mid-of-a-wide-book fair is ever served);
                # the executable bounds alone are kept apart, for the
                # book-bounded band only (Engine.spread_aware_band)
                self.__dict__.setdefault("wide_top", {})[tok] = {
                    "bid": bb, "ask": ba, "t": observed_ts}
            return None, "wide_spread"
        try:
            ts = float(bk.get("timestamp"))
        except (TypeError, ValueError):
            return None, "no_ts"
        if ts > 1e11:
            ts /= 1000.0                                # ms epoch
        if ts - observed_ts > c["max_ts_age_s"]:
            return None, "ts_future"
        prev = self.intl.top.get(tok)
        held = bool(prev) and prev.get("bid") is not None and \
            prev.get("ask") is not None
        if held and abs((bb + ba) / 2 - (prev["bid"] + prev["ask"]) / 2) > \
                c["max_jump"]:
            return None, "conflict"
        same = held and prev["bid"] == bb and prev["ask"] == ba
        if not same and observed_ts - ts > c["max_ts_age_s"]:
            return None, "changed_stale_ts"
        return {"bids": bids, "asks": asks, "bid": bb, "ask": ba,
                "exchange_ts": ts, "observed_ts": observed_ts,
                "same": same}, "ok"

    def snapshot_validate(self, tok: str, bk: Any, now: float
                          ) -> Optional[Dict[str, Any]]:
        """snapshot_check without the reason (None = rejected)."""
        return self.snapshot_check(tok, bk, now)[0]

    def _snap_reject(self, tok: str, why: str, invalid: bool = True
                     ) -> None:
        st = self.stats
        if invalid:
            st["snap_invalid"] = st.get("snap_invalid", 0) + 1
        k = "snap_reject_" + why
        st[k] = st.get(k, 0) + 1
        seen = self.__dict__.setdefault("_snap_rej_log", {})
        now = self.intl.clock()
        if now - seen.get((tok, why), -1e18) < \
                float(self.snap_cfg["reject_log_every_s"]):
            return
        seen[(tok, why)] = now
        try:
            self.log("INTL_SNAPSHOT_REJECT", token=tok,
                     slug=self._asset_slug.get(tok), reason=why,
                     count=st[k], label="intl book snapshot refused; "
                     "the book stays stale (fail closed)")
        except Exception:                                 # noqa: BLE001
            pass

    def _snap_rank(self) -> Dict[str, int]:
        """token -> 0 (resting orders), 1 (actionable want); others absent.
        Any error: no priority (the old age order)."""
        if self.snap_priority is None:
            return {}
        try:
            resting, wants = self.snap_priority()
            out: Dict[str, int] = {}
            for rank, slugs in ((1, wants), (0, resting)):
                for s_ in slugs or ():
                    t_ = self.tokens.get(s_)
                    if t_:
                        out[t_] = rank
            return out
        except Exception:                                 # noqa: BLE001
            return {}

    def snapshot_once(self) -> int:
        """One bounded refresh pass over the tracked tokens whose top is
        older than stale_after_s: markets with resting orders first, then
        those with an actionable want, then the oldest. Returns how many
        books were refreshed."""
        if self.snapshot_get is None:
            return 0
        c = self.snap_cfg
        st = self.stats
        now = self.intl.clock()
        with self._lock:
            toks = sorted(set(self.tokens.values()))
        rank = self._snap_rank()
        last = self.__dict__.setdefault("_snap_last", {})
        rej = self.__dict__.setdefault("_snap_rej_at", {})
        backoff = float(c.get("reject_backoff_s") or 0.0)
        due = []
        for tok in toks:
            t = self.intl.top.get(tok)
            age = (now - t["t"]) if t else 1e9
            if backoff > 0 and now - rej.get(tok, -1e18) < backoff:
                st["snap_backoff_skip"] = st.get("snap_backoff_skip", 0) + 1
                continue
            if age >= c["stale_after_s"] and \
                    now - last.get(tok, -1e9) >= c["min_gap_s"]:
                due.append((rank.get(tok, 2), -age, tok))
        n = 0
        for _r, _a, tok in sorted(due)[:int(c["per_cycle"])]:
            last[tok] = now
            st["snap_req"] = st.get("snap_req", 0) + 1
            if _r < 2:
                st["snap_req_priority"] = st.get("snap_req_priority", 0) + 1
            try:
                bk = self.snapshot_get(tok)
            except Exception as exc:                      # noqa: BLE001
                if isinstance(exc, SnapshotCached):
                    self._snap_reject(tok, "cached")
                    continue
                st["snap_err"] = st.get("snap_err", 0) + 1
                self._snap_reject(tok, "fetch_failed", invalid=False)
                continue
            observed = self.intl.clock()        # the fetch completed
            got, why = self.snapshot_check(tok, bk, observed)
            # RECORD ONLY (read by the engine's PMUS_FAIR_QUARANTINE): the
            # last time this token's snapshot was refused by the validator
            # and why; cleared by the next accepted snapshot. No effect here.
            rl = self.__dict__.setdefault("_snap_rej_last", {})
            if got is None:
                self._snap_reject(tok, why)
                rl[tok] = (observed, why)
                if backoff > 0 and why in self._BACKOFF_REASONS:
                    rej[tok] = observed
                continue
            rl.pop(tok, None)
            rej.pop(tok, None)
            prev = self.intl.top.get(tok) or {}
            self.intl.levels[tok] = {"bids": dict(got["bids"]),
                                     "asks": dict(got["asks"])}
            self.intl._set_top(tok)
            # UNCHANGED book: verified current when the fetch completed.
            # CHANGED book: its own exchange timestamp (<= max_ts_age_s
            # old), never the fetch time. Never older than what we held.
            seen_at = observed if got["same"] else \
                min(observed, got["exchange_ts"])
            top = self.intl.top[tok]
            top["t"] = max(float(prev.get("t") or 0.0), seen_at)
            top["src"] = "snapshot"
            top["exchange_ts"] = got["exchange_ts"]
            top["observed_ts"] = observed
            st["snap_ok"] = st.get("snap_ok", 0) + 1
            if got["same"]:
                st["snap_unchanged"] = st.get("snap_unchanged", 0) + 1
            else:
                st["snap_changed"] = st.get("snap_changed", 0) + 1
            n += 1
        return n

    def _snapshot_loop(self) -> None:
        while not self.stop:
            try:
                self.snapshot_once()
            except Exception:                             # noqa: BLE001
                self.stats["snap_err"] = self.stats.get("snap_err", 0) + 1
            time.sleep(float(self.snap_cfg["every_s"]))

    def _notify(self, msg: Any) -> None:
        if self.on_change is None:
            return
        ids = set()
        for m in (msg if isinstance(msg, list) else [msg]):
            if not isinstance(m, Mapping):
                continue
            if m.get("asset_id"):
                ids.add(str(m["asset_id"]))
            for c in m.get("price_changes") or m.get("changes") or []:
                if isinstance(c, Mapping) and c.get("asset_id"):
                    ids.add(str(c["asset_id"]))
        for a in ids:
            s = self._asset_slug.get(a)
            if s:
                try:
                    self.on_change(s)
                except Exception:                         # noqa: BLE001
                    pass

    def start(self) -> None:
        threading.Thread(target=self._resolver, daemon=True,
                         name="intl-guard-resolve").start()
        threading.Thread(target=self._ws_thread, daemon=True,
                         name="intl-guard-ws").start()
        if self.snapshot_get is not None:
            threading.Thread(target=self._snapshot_loop, daemon=True,
                             name="intl-guard-snapshot").start()

    def status(self) -> Dict[str, Any]:
        return {"ws": dict(self.ws_state), "matched": len(self.tokens),
                "resolved": sum(1 for v in self.resolved.values() if v),
                "unmatched": sum(1 for v in self.resolved.values() if not v),
                **self.stats}


def gamma_get(path: str, timeout: float = 10.0) -> Any:
    import urllib.request
    with urllib.request.urlopen(GAMMA + path, timeout=timeout) as r:  # noqa: S310
        return json.loads(r.read())


CLOB = "https://clob.polymarket.com"


class SnapshotCached(Exception):
    """A CDN/proxy-cached /book response: never a current book."""


#: cf-cache-status values that mean the origin answered (not a cache copy)
_ORIGIN_CACHE_STATUS = ("", "dynamic", "miss", "bypass", "none")


def snapshot_cached(headers: Mapping[str, Any]) -> bool:
    """True when the response headers say it came from a cache: a positive
    Age, or a cf-cache-status other than an origin answer (HIT, STALE,
    UPDATING, REVALIDATED, EXPIRED ...)."""
    h = {str(k).lower(): str(v).strip() for k, v in dict(headers).items()}
    try:
        if float(h.get("age") or 0) > 0:
            return True
    except ValueError:
        return True
    return h.get("cf-cache-status", "").lower() not in _ORIGIN_CACHE_STATUS


def clob_book(token: str, timeout: float = 4.0) -> Any:
    """PMUS_INTL_SNAPSHOT_REFRESH: one public, unauthenticated CLOB book
    snapshot (the same read and client identity src/pmus_sports_discovery
    uses). A cached response is refused (SnapshotCached). The caller
    validates it (IntlGuard.snapshot_check)."""
    import urllib.parse
    import urllib.request
    req = urllib.request.Request(
        CLOB + "/book?token_id=" + urllib.parse.quote(str(token), safe=""),
        headers={"User-Agent": "research-client",
                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        if snapshot_cached(r.headers):
            raise SnapshotCached(str(token))
        return json.loads(r.read())
