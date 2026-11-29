#!/usr/bin/env python3
"""READ-ONLY live discovery funnel for Polymarket US (PMUS) sports markets.

Owner (#251): "enumerate live events by family, reward eligibility, exact
market mapping, independent fair availability/freshness, settlement
compatibility, late cutoff, executable edge, and exclusion reason."

Public keyless GETs only (PMUS gateway, Polymarket international gamma + CLOB,
Kalshi market data). Places and cancels nothing; has no credentials.

For every LIVE or next-6h PMUS market the stages are, in order (a market stops
at its first failing stage; the reward stage is information only):

  type        two-outcome match-winner moneyline (soccer three-way, cricket,
              crypto and other types are counted and set aside)
  reward      a liquidity programme is LISTED (payout never assumed)
  mapped      the same match found on an independent venue, one-to-one, by
              BOTH competitors' names and the date:
                intl   Polymarket international catalogue (per-series listing)
                kalshi Kalshi open events
  oriented    PMUS YES competitor <-> that venue's outcome by NAME, and the
              two prices agree better this way round than reversed
  settlement  both venues' rule texts agree for the state the match is in
              (tennis: retirement -> advancing player on all three venues;
              walkover / not started differs, so pre-match is NOT compatible)
  fair        that venue's book is two-sided, spread <= 3c, inside 3c..97c
  late        PMUS publishes the state the controller's late cutoff needs and
              the match is not in its deciding stretch
  edge        fair - 2c (conservative: the fair venue's BID for YES, 1 - ASK
              for NO) is at or inside the PMUS touch on either side

usage: funnel.py <out_dir> [--hours 6]
"""
from __future__ import annotations

import collections
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

US = "https://gateway.polymarket.us"
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
UA = {"User-Agent": "research-client", "Accept": "application/json"}
EDGE = 0.02
MAX_SPREAD = 0.03
STAGES = ("type", "mapped", "oriented", "settlement", "fair", "late", "edge")

TENNIS = {"atp", "wta", "atpdb", "wtadb", "itfme", "itfwo", "utr",
          "daviscup", "atpcq", "wtacq"}
ESPORTS = {"cs2", "csgo", "dota2", "lol", "valorant", "val", "r6", "ow",
           "cod", "mlbb", "rl"}
AMERICAN = {"nfl", "cfb", "nba", "cbb", "wcbb", "nhl", "ahl", "mlb"}
CRYPTO = {"btc", "eth", "sol", "xrp"}
#: PMUS league code -> international `sport` codes whose series are searched
INTL_SPORTS = {
    "atp": ["atp"], "wta": ["wta"], "atpdb": ["atp-doubles"],
    "wtadb": ["wta-doubles"], "itfme": ["itf"], "itfwo": ["itf"],
    "utr": ["utr"], "daviscup": ["daviscup"],
    "setkameua": ["setkameua"], "setkamecz": ["setkamecz"],
    "setkamemd": ["setkamemd"], "setkawoua": ["setkawoua"],
    "wtt": ["wtt", "wttmen", "wttwom"], "czechliga": ["czechligapro"],
    "cs2": ["cs2"], "dota2": ["dota2"], "lol": ["lol"],
    "valorant": ["val"], "r6": ["r6siege"], "ow": ["ow"],
}
#: PMUS league code -> Kalshi series (match winner, two-way unless soccer)
KALSHI_SERIES = {
    "atp": ["KXATPMATCH", "KXATPCHALLENGERMATCH", "KXCHALLENGERMATCH"],
    "wta": ["KXWTAMATCH", "KXWTACHALLENGERMATCH"],
    "atpdb": ["KXATPDOUBLES", "KXATPCHALLENGERDOUBLES"],
    "wtadb": ["KXWTADOUBLES"],
    "itfme": ["KXITFMATCH"], "itfwo": ["KXITFWMATCH"],
    "daviscup": ["KXDAVISCUPMATCH"],
    "cs2": ["KXCS2GAME", "KXCSGOGAME"], "dota2": ["KXDOTA2GAME"],
    "lol": ["KXLOLGAME"], "valorant": ["KXVALORANTGAME"],
    "ow": ["KXOWGAME"], "r6": ["KXR6GAME"], "cod": ["KXCODGAME"],
    "nba": ["KXNBAGAME"], "nhl": ["KXNHLGAME"], "nfl": ["KXNFLGAME"],
    "cfb": ["KXNCAAFGAME"], "cbb": ["KXNCAAMBGAME"],
    "wcbb": ["KXNCAAWBGAME"], "ahl": ["KXAHLGAME"],
}


def get(url, tries=5, timeout=25):
    for i in range(tries):
        try:
            with urllib.request.urlopen(
                    urllib.request.Request(url, headers=UA),
                    timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503) and i < tries - 1:
                time.sleep(1.5 * (i + 1))
                continue
            raise
        except Exception:                                 # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(1.0)


def fold(x):
    t = "".join(c for c in unicodedata.normalize("NFKD", str(x or ""))
                if not unicodedata.combining(c))
    return "".join(c if c.isalnum() else " " for c in t.lower()).split()


TEAM_NOISE = {"fc", "cf", "sc", "afc", "ac", "cd", "ud", "sv", "fk", "bk",
              "if", "esports", "esport", "team", "gaming", "club", "de",
              "the", "as", "ss", "us", "ca", "1"}


def pkey(name):
    """Order-free identity of one competitor name: the set of its words
    ("Mangat, Dev" == "Dev Mangat")."""
    return frozenset(fold(name))


def tkey(name):
    w = [x for x in fold(name) if x not in TEAM_NOISE]
    return frozenset(w or fold(name))


def same_team(a, b):
    ka, kb = tkey(a), tkey(b)
    return bool(ka) and bool(kb) and (ka == kb or ka <= kb or kb <= ka)


def iso(s):
    try:
        s = str(s).replace("Z", "+00:00").replace(" ", "T")
        if re.search(r"[+-]\d\d$", s):
            s += ":00"
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:                                     # noqa: BLE001
        return None


def family_of(ev):
    lg = str(ev.get("slug") or "").split("-")[0]
    typ = str((ev.get("eventState") or {}).get("type") or "").lower()
    tour = ((ev.get("eventState") or {}).get("tennisState") or {}).get(
        "tournamentName") or ""
    if not typ:
        # pre-game events often carry no state type: use the market type
        smt = " ".join(str(m.get("sportsMarketType") or "")
                       for m in ev.get("markets") or [])
        typ = "table-tennis" if "table_tennis" in smt else \
            "tennis" if "tennis" in smt else \
            "soccer" if "soccer" in smt else \
            "esports" if "esports" in smt else \
            "cricket" if "cricket" in smt else ""
    if typ == "cricket" or lg.startswith("cric") or lg in (
            "testcr", "plunket", "bbl", "ipl", "t20", "odi"):
        return "cricket", lg
    if lg in CRYPTO or ev.get("category") == "crypto":
        return "crypto", lg
    if lg in TENNIS or typ == "tennis":
        if lg in ("atp", "wta"):
            low = tour.lower()
            if "challenger" in low or "125" in low:
                return "tennis", lg + "_challenger"
            return "tennis", lg + "_tour"
        return "tennis", lg
    if typ == "table-tennis" or lg.startswith("setka") or lg == "wtt":
        return "table_tennis", lg
    if typ == "esports" or lg in ESPORTS:
        return "esports", lg
    if typ == "soccer":
        return "soccer", lg
    if lg in AMERICAN:
        return "american", lg
    return "other", lg


# ---------------------------------------------------------------- catalogues
def us_events():
    out = []
    for off in range(0, 30000, 100):
        e = (get("%s/v1/events?limit=100&offset=%d&active=true&closed=false"
                 % (US, off)) or {}).get("events") or []
        out += e
        if len(e) < 100:
            break
    return out


def intl_catalogue(codes):
    sports = {s["sport"]: s for s in get(GAMMA + "/sports")}
    cat = {}

    def one(code):
        sid = (sports.get(code) or {}).get("series")
        evs = []
        if not sid:
            return code, evs
        for off in range(0, 4000, 25):
            # larger pages are refused (HTTP 406) for these series
            e = get("%s/events?series_id=%s&closed=false&limit=25&offset=%d"
                    % (GAMMA, sid, off)) or []
            evs += e
            if len(e) < 25:
                break
        return code, evs
    with ThreadPoolExecutor(6) as p:
        for code, evs in p.map(one, sorted(codes)):
            cat[code] = evs
    return cat


def kalshi_events():
    ser = {}
    for cat in ("Sports",):
        for s in get("%s/series?category=%s" % (KALSHI, cat), timeout=60)[
                "series"]:
            ser[s["ticker"]] = s.get("tags") or []
    evs, cur, n = [], "", 0
    while True:
        d = get("%s/events?status=open&limit=200&with_nested_markets=true%s"
                % (KALSHI, "&cursor=" + cur if cur else ""), timeout=60)
        n += 1
        evs += [e for e in d.get("events") or []
                if e.get("series_ticker") in ser]
        cur = d.get("cursor")
        if not cur or not d.get("events") or n > 300:
            break
        time.sleep(0.08)
    return evs, ser


def kalshi_date(ticker):
    m = re.search(r"-(\d\d)([A-Z]{3})(\d\d)", ticker or "")
    if not m:
        return None
    mon = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP",
           "OCT", "NOV", "DEC")
    try:
        return datetime(2000 + int(m.group(1)), mon.index(m.group(2)) + 1,
                        int(m.group(3)), tzinfo=timezone.utc).date()
    except ValueError:
        return None


# ------------------------------------------------------------------ mapping
def us_names(m):
    """(yes_name, no_name) from marketSides (long = YES)."""
    yes = no = None
    for s in m.get("marketSides") or []:
        nm = (s.get("team") or {}).get("name") or s.get("description")
        if s.get("long"):
            yes = nm
        else:
            no = nm
    return yes, no


def doubles_key(name):
    """A doubles team as the set of its two surnames-ish word groups.
    PMUS: "Ambrogi L E / Gomez J S"; intl: "Ambrogi/Farjat". Initials
    (single letters) are dropped; a team that does not split in two is
    refused."""
    parts = [p for p in re.split(r"\s*/\s*", str(name or "")) if p.strip()]
    if len(parts) != 2:
        return None
    ks = []
    for p in parts:
        w = [x for x in fold(p) if len(x) > 1]
        if not w:
            return None
        ks.append(frozenset(w))
    return frozenset(ks)


def map_intl(fam, lg, m, start, cat):
    yes, no = us_names(m)
    if not yes or not no:
        return None, "us_names_missing"
    dbl = lg in ("atpdb", "wtadb")
    keyf = doubles_key if dbl else (pkey if fam != "esports" else tkey)
    ky, kn = keyf(yes), keyf(no)
    if not ky or not kn or ky == kn:
        return None, "doubles_pair_unreadable" if dbl else "us_names_ambiguous"
    hits, partial = [], 0
    for code in INTL_SPORTS.get(lg, []):
        for ev in cat.get(code) or []:
            if ev.get("closed"):
                continue
            for x in ev.get("markets") or []:
                if x.get("slug") != ev.get("slug") or x.get("closed") or \
                        str(x.get("sportsMarketType") or "") != "moneyline":
                    continue
                try:
                    io = json.loads(x.get("outcomes") or "[]")
                    tk = json.loads(x.get("clobTokenIds") or "[]")
                except ValueError:
                    continue
                if len(io) != 2 or len(tk) != 2:
                    continue
                k0, k1 = keyf(io[0]), keyf(io[1])
                st = iso(x.get("gameStartTime")) or iso(ev.get("startTime"))
                if {k0, k1} == {ky, kn}:
                    if st and start and abs(
                            (st - start).total_seconds()) > 18 * 3600:
                        continue
                    hits.append({
                        "slug": x["slug"], "yes_index": 0 if k0 == ky else 1,
                        "token": tk[0 if k0 == ky else 1], "outcomes": io,
                        "start": x.get("gameStartTime"),
                        "accepting": x.get("acceptingOrders"),
                        "rules": ev.get("description") or
                        x.get("description") or "",
                        "title": ev.get("title") or x.get("question")})
                elif ky in (k0, k1) or kn in (k0, k1):
                    partial += 1
    if len(hits) == 1:
        return hits[0], None
    if len(hits) > 1:
        return None, "intl_ambiguous_%d" % len(hits)
    if not INTL_SPORTS.get(lg):
        return None, "intl_no_series_for_league"
    return None, "intl_one_name_only" if partial else "intl_not_listed"


def map_intl_same_slug(m):
    """The guard's default path: PMUS 'aec-X' == intl 'X'."""
    slug = str(m.get("slug") or "")
    if not slug.startswith("aec-"):
        return None, "intl_not_listed"
    try:
        rows = get("%s/markets?slug=%s" % (GAMMA, slug[4:])) or []
    except Exception:                                     # noqa: BLE001
        return None, "intl_lookup_error"
    if not rows:
        return None, "intl_not_listed"
    x = rows[0]
    try:
        io = json.loads(x.get("outcomes") or "[]")
        tk = json.loads(x.get("clobTokenIds") or "[]")
    except ValueError:
        return None, "intl_unreadable"
    yes, no = us_names(m)
    if len(io) != 2 or len(tk) != 2 or x.get("closed"):
        return None, "intl_closed_or_not_two_way"
    names = [yes] + [str((s.get("team") or {}).get(k) or "")
                     for s in m.get("marketSides") or [] if s.get("long")
                     for k in ("safeName", "alias", "abbreviation")]
    if any(n and same_team(io[0], n) for n in names):
        yi = 0
    elif any(n and same_team(io[1], n) for n in names):
        yi = 1
    else:
        return None, "intl_names_differ"
    return {"slug": x["slug"], "yes_index": yi, "token": tk[yi],
            "outcomes": io, "start": x.get("gameStartTime"),
            "accepting": x.get("acceptingOrders"),
            "rules": x.get("description") or "",
            "title": x.get("question")}, None


def map_kalshi(fam, lg, m, start, kidx, title=None):
    """Kalshi event whose markets name BOTH competitors, one-to-one, dated
    within a day of the PMUS start. Tennis/esports: one market per side.
    Soccer: three markets (home, away, tie); `m` is one PMUS outcome."""
    series = KALSHI_SERIES.get(lg) if fam != "soccer" else None
    yes, no = us_names(m)
    if fam == "soccer":
        # PMUS soccer: one Yes/No market per outcome; team from long side
        teams = [t.strip() for t in re.split(
            r"\s+vs\.?\s+", str(title or "")) if t.strip()]
        if len(teams) != 2:
            return None, "us_title_unreadable"
        suffix = str(m.get("slug") or "").rsplit("-", 1)[-1]
        yes_team = (next((s for s in m.get("marketSides") or []
                          if s.get("long")), {}).get("team") or {}).get("name")
        want = "tie" if suffix == "draw" else yes_team
        if not want:
            return None, "us_names_missing"
        pool = kidx["soccer"]
    else:
        if not yes or not no:
            return None, "us_names_missing"
        if not series:
            return None, "kalshi_no_series_for_league"
        pool = [e for s in series for e in kidx["by_series"].get(s, [])]
    d0 = start.date() if start else None
    hits, partial = [], 0
    dbl = lg in ("atpdb", "wtadb")
    for ev in pool:
        kd = kalshi_date(ev.get("event_ticker"))
        if d0 and kd and abs((kd - d0).days) > 1:
            continue
        ms = [x for x in ev.get("markets") or []
              if x.get("status") == "active"]
        if fam == "soccer":
            tt = [t.strip() for t in re.split(
                r"\s+vs\.?\s+", str(ev.get("title") or "")) if t.strip()]
            if len(tt) != 2 or len(ms) != 3:
                continue
            fwd = same_team(tt[0], teams[0]) and same_team(tt[1], teams[1])
            rev = same_team(tt[0], teams[1]) and same_team(tt[1], teams[0])
            if not (fwd or rev):
                partial += any(same_team(a, b) for a in tt for b in teams)
                continue
            pick = [x for x in ms if (
                str(x.get("yes_sub_title") or "").lower() in ("tie", "draw")
                if want == "tie" else same_team(x.get("yes_sub_title"), want))]
            if len(pick) == 1:
                hits.append((ev, pick[0]))
            continue
        if len(ms) != 2:
            continue
        a, b = ms
        na, nb = a.get("yes_sub_title"), b.get("yes_sub_title")
        if fam == "esports":
            ok_ab = same_team(na, yes) and same_team(nb, no)
            ok_ba = same_team(nb, yes) and same_team(na, no)
            if ok_ab and ok_ba:
                continue
        elif dbl:
            ky, kn = doubles_key(yes), doubles_key(no)
            ka, kb = doubles_key(na), doubles_key(nb)
            if not (ky and kn and ka and kb):
                continue

            def dsame(u, k):
                # every Kalshi surname group inside a PMUS partner's words
                return all(any(g <= w or w <= g for w in u) for g in k)
            ok_ab, ok_ba = dsame(ky, ka) and dsame(kn, kb), \
                dsame(ky, kb) and dsame(kn, ka)
            if ok_ab and ok_ba:
                continue
        else:
            ky, kn, ka, kb = pkey(yes), pkey(no), pkey(na), pkey(nb)
            ok_ab, ok_ba = (ky == ka and kn == kb), (ky == kb and kn == ka)
            if not (ok_ab or ok_ba) and (ky in (ka, kb) or kn in (ka, kb)):
                partial += 1
        if ok_ab or ok_ba:
            hits.append((ev, a if ok_ab else b))
    if len(hits) == 1:
        ev, km = hits[0]
        return {"ticker": km["ticker"], "event": ev["event_ticker"],
                "yes_name": km.get("yes_sub_title"),
                "rules": "%s %s" % (km.get("rules_primary") or "",
                                    km.get("rules_secondary") or ""),
                "title": ev.get("title")}, None
    if len(hits) > 1:
        return None, "kalshi_ambiguous_%d" % len(hits)
    return None, "kalshi_one_name_only" if partial else "kalshi_not_listed"


# ------------------------------------------------------------------- books
def us_book(slug):
    try:
        d = get("%s/v1/markets/%s/book" % (US, slug))["marketData"]
    except Exception as e:                                # noqa: BLE001
        return {"err": type(e).__name__}
    b = sorted(((float(x["px"]["value"]), float(x["qty"]))
                for x in d.get("bids") or []), reverse=True)
    a = sorted((float(x["px"]["value"]), float(x["qty"]))
               for x in d.get("offers") or [])
    return {"bid": b[0][0] if b else None, "ask": a[0][0] if a else None,
            "bq": b[0][1] if b else 0, "aq": a[0][1] if a else 0,
            "state": d.get("state"), "t": time.time()}


def intl_book(token):
    try:
        t0 = time.time()
        d = get("%s/book?token_id=%s" % (CLOB, token))
    except Exception as e:                                # noqa: BLE001
        return {"err": type(e).__name__}
    b = sorted(((float(x["price"]), float(x["size"]))
                for x in d.get("bids") or []), reverse=True)
    a = sorted((float(x["price"]), float(x["size"]))
               for x in d.get("asks") or [])
    try:
        age = round(t0 - float(d.get("timestamp")) / 1000.0, 1)
    except (TypeError, ValueError):
        age = None
    return {"bid": b[0][0] if b else None, "ask": a[0][0] if a else None,
            "bq": b[0][1] if b else 0, "aq": a[0][1] if a else 0,
            "book_age_s": age, "t": t0}


def kalshi_quotes(tickers):
    out = {}
    tickers = sorted(set(tickers))
    for i in range(0, len(tickers), 40):
        try:
            d = get("%s/markets?limit=1000&tickers=%s"
                    % (KALSHI, ",".join(tickers[i:i + 40])))
        except Exception:                                 # noqa: BLE001
            continue
        t = time.time()
        for m in d.get("markets") or []:
            def f(k):
                try:
                    v = float(m.get(k))
                except (TypeError, ValueError):
                    return None
                return v
            bid, ask = f("yes_bid_dollars"), f("yes_ask_dollars")
            out[m["ticker"]] = {
                "bid": bid if bid and bid > 0 else None,
                "ask": ask if ask and 0 < ask < 1 else None,
                "bq": f("yes_bid_size_fp") or 0, "aq": f("yes_ask_size_fp") or 0,
                "status": m.get("status"), "t": t,
                "vol": f("volume_fp"), "oi": f("open_interest_fp")}
        time.sleep(0.1)
    return out


# -------------------------------------------------------------- settlement
def rule_flags(text):
    """What a rule text says. ret: mid-match retirement/forfeit goes to the
    winner/advancer; wo: what a walkover / never-started match pays."""
    t = " ".join(str(text or "").lower().split())
    ret = None
    if re.search(r"retire[sd]?[^.]*official winner|retirement[^.]*"
                 r"(resolve to the (player|team) who advances)|"
                 r"withdraws or forfeits after a match has started|"
                 r"after a ball has been played|"
                 r"begins and is subsequently forfeited[^.]*official result|"
                 r"wins due to the opponent's forfeiture", t):
        ret = "winner"
    wo = None
    if re.search(r"walkover[^.]*(50-50)|walkover[^.]*\$0\.50|"
                 r"cancellation[^.]*\$0\.50|canceled[^.]*50-50", t):
        wo = "0.50"
    if re.search(r"(walkover|forfeit|cancel)[^.]*(last fair market price|"
                 r"fair market price|fair price)", t):
        wo = "fair_price" if wo is None else wo + "|fair_price"
    tie = "0.50" if re.search(r"tie[^.]*(\$0\.50|50-50)", t) else None
    soc = "90min" if re.search(r"90 minutes", t) else None
    return {"ret": ret, "wo": wo, "tie": tie, "soccer": soc}


def settlement(fam, us_rules, other_rules, live):
    u, o = rule_flags(us_rules), rule_flags(other_rules)
    if fam == "soccer":
        if u["soccer"] == "90min" and o["soccer"] == "90min":
            return True, "compatible_90min", u, o
        return False, "settlement_soccer_basis_unverified", u, o
    if fam in ("american", "other"):
        return True, "team_sport_rules_not_reviewed_here", u, o
    if u["ret"] != "winner":
        return False, "settlement_us_silent_on_midmatch_retirement", u, o
    if o["ret"] != "winner":
        return False, "settlement_other_silent_on_midmatch_retirement", u, o
    if not live:
        if u["wo"] and o["wo"] and u["wo"] == o["wo"]:
            return True, "compatible", u, o
        return False, "settlement_walkover_differs_prematch", u, o
    return True, "compatible_in_play", u, o


# -------------------------------------------------------------- late state
def late_state(fam, st):
    """(ok, reason). Mirrors the controller's is_late()/esports_late()."""
    typ = str((st or {}).get("type") or "").lower()
    per = str((st or {}).get("period") or "").upper()
    if not st or not typ:
        return False, "late_state_not_published"
    if st.get("ended"):
        return False, "late:ended"
    if fam == "tennis":
        if per in ("NS", ""):
            return True, "prematch"
        m = re.fullmatch(r"(?:S|TB)(\d)", per)   # TB2 = tie-break of set 2
        if not m:
            return False, "late_state_unreadable:" + per
        return (False, "late:set_" + per) if int(m.group(1)) >= 3 \
            else (True, per)
    if fam == "table_tennis":
        m = re.fullmatch(r"S(\d)", per)
        if per in ("NS", ""):
            return True, "prematch"
        if not m:
            return False, "late_state_unreadable:" + per
        return (False, "late:set_" + per) if int(m.group(1)) >= 4 \
            else (True, per)
    if fam == "esports":
        bo = None
        for src in (st, st.get("esportsState") or {}):
            for k in ("bestOf", "best_of", "seriesLength", "numberOfMaps"):
                if src.get(k) not in (None, ""):
                    bo = src.get(k)
        if bo is None:
            return False, "late:esports_format_unknown"
        return True, "bo%s" % bo
    return True, per or "state"


# ------------------------------------------------------------------- edge
def edge_state(fb, fa, ub, ua):
    """Where fair-2c sits against the PMUS touch, per side. YES bid limit =
    fair bid - 2c; NO bid limit = (1 - fair ask) - 2c."""
    if None in (fb, fa, ub, ua):
        return None
    out = {}
    for side, lim, touch, far in (
            ("yes", math.floor((fb - EDGE) * 100 + 1e-6) / 100, ub, ua),
            ("no", math.floor((1 - fa - EDGE) * 100 + 1e-6) / 100,
             round(1 - ua, 4), round(1 - ub, 4))):
        ticks = round((lim - touch) * 100)
        where = "cross" if lim >= far else "inside" if ticks > 0 else \
            "at" if ticks == 0 else "behind"
        out[side] = {"limit": round(lim, 2), "ticks_vs_touch": ticks,
                     "where": where}
    return out


def run(out_dir, hours=6.0):
    now = datetime.now(timezone.utc)
    t_run = time.time()
    evs = us_events()
    sel = []
    for e in evs:
        st = iso(e.get("startTime") or e.get("startDate"))
        fam, sub = family_of(e)
        live = bool(e.get("live"))
        soon = st is not None and 0 <= (st - now).total_seconds() <= \
            hours * 3600
        if e.get("ended") or not (live or soon):
            continue
        if not live and e.get("category") != "sports" and fam != "crypto":
            continue
        sel.append((e, fam, sub, live, st))
    codes = {c for _, _, sub, _, _ in sel
             for c in INTL_SPORTS.get(sub.split("_")[0], [])}
    cat = intl_catalogue(codes)
    try:
        kev, kser = kalshi_events()
        kerr = None
    except Exception as exc:                              # noqa: BLE001
        kev, kser, kerr = [], {}, "%s: %s" % (type(exc).__name__, exc)
    kidx = {"by_series": collections.defaultdict(list), "soccer": []}
    for e in kev:
        kidx["by_series"][e["series_ticker"]].append(e)
        if "Soccer" in (kser.get(e["series_ticker"]) or []) and \
                e["series_ticker"].endswith("GAME"):
            kidx["soccer"].append(e)

    rows = []
    for e, fam, sub, live, st in sel:
        lg = sub.split("_")[0]
        for m in e.get("markets") or []:
            if m.get("closed") or not m.get("active"):
                continue
            r = {"slug": m.get("slug"), "event": e.get("slug"),
                 "title": e.get("title"), "family": fam, "sub": sub,
                 "live": live, "start": e.get("startTime"),
                 "period": e.get("period"), "score": e.get("score"),
                 "tournament": ((e.get("eventState") or {}).get(
                     "tennisState") or {}).get("tournamentName"),
                 "type": m.get("sportsMarketType") or m.get("marketType")}
            mt, smt = m.get("marketType"), str(m.get("sportsMarketType") or "")
            if fam == "cricket":
                r["type_fail"] = "excluded_cricket_owner"
            elif fam == "crypto":
                r["type_fail"] = "crypto_issue_250_not_this_funnel"
            elif fam == "soccer":
                if smt != "soccer_team_full_time_winner":
                    r["type_fail"] = "soccer_non_full_time_winner"
            elif mt != "moneyline" or len(m.get("marketSides") or []) != 2:
                r["type_fail"] = "not_two_way_moneyline:%s" % (smt or mt)
            r["_m"], r["_e"], r["_st"] = m, e, st
            rows.append(r)

    # reward programmes: information only
    slugs = [r["slug"] for r in rows]
    prog = {}

    def inc(chunk):
        try:
            d = get("%s/v1/incentives?%s" % (US, "&".join(
                "symbols=" + s for s in chunk)))
            return d.get("programs") or []
        except Exception:                                 # noqa: BLE001
            return []
    with ThreadPoolExecutor(4) as p:
        for res in p.map(inc, [slugs[i:i + 30]
                               for i in range(0, len(slugs), 30)]):
            for pr in res:
                act = [t for t in pr.get("timePeriods") or []
                       if t.get("status") == "active"]
                prog[pr.get("marketSlug")] = {
                    "programs": [t.get("programId") for t in act],
                    "pool": sum(float(t.get("rewardPool") or 0) for t in act)}
    for r in rows:
        pr = prog.get(r["slug"])
        r["reward_listed"] = bool(pr and pr["programs"])
        r["reward"] = pr

    # mapping
    def do_map(r):
        if r.get("type_fail"):
            return
        m, e, st, fam = r["_m"], r["_e"], r["_st"], r["family"]
        lg = r["sub"].split("_")[0]
        if fam in ("tennis", "table_tennis", "esports"):
            hit, why = map_intl(fam, lg, m, st, cat)
            if hit is None and fam == "esports":
                h2, w2 = map_intl_same_slug(m)
                hit, why = (h2, None) if h2 else (None, why)
        elif fam == "soccer":
            hit, why = None, "intl_soccer_other_workstream"
        else:
            hit, why = map_intl_same_slug(m)
        r["intl"], r["intl_why"] = hit, why
        if kerr:
            r["kalshi"], r["kalshi_why"] = None, "kalshi_unreachable"
        else:
            r["kalshi"], r["kalshi_why"] = map_kalshi(
                fam, lg, m, st, kidx, title=e.get("title"))
    with ThreadPoolExecutor(8) as p:
        list(p.map(do_map, rows))

    mapped = [r for r in rows if r.get("intl") or r.get("kalshi")]
    with ThreadPoolExecutor(8) as p:
        for r, b in zip(mapped, p.map(lambda r: us_book(r["slug"]), mapped)):
            r["us_book"] = b
        im = [r for r in mapped if r.get("intl")]
        for r, b in zip(im, p.map(lambda r: intl_book(r["intl"]["token"]),
                                  im)):
            r["intl_book"] = b
    kq = kalshi_quotes([r["kalshi"]["ticker"] for r in mapped
                        if r.get("kalshi")])
    for r in mapped:
        if r.get("kalshi"):
            r["kalshi_book"] = kq.get(r["kalshi"]["ticker"]) or \
                {"err": "no_quote"}

    # stages per source
    for r in rows:
        m, e = r.pop("_m"), r.pop("_e")
        r.pop("_st")
        r["us_rules"] = None
        if r.get("type_fail"):
            r["first_fail"] = {"stage": "type", "reason": r["type_fail"]}
            r["reached"] = "none"
            continue
        ub = r.get("us_book") or {}
        best = None
        for src in ("intl", "kalshi"):
            res = {"stage_passed": ["type"], "fail": None}
            r["f_" + src] = res
            hit = r.get(src)
            if not hit:
                res["fail"] = ("mapped", r.get(src + "_why"))
                continue
            res["stage_passed"].append("mapped")
            fb_ = r.get(src + "_book") or {}
            fbid, fask = fb_.get("bid"), fb_.get("ask")
            ubid, uask = ub.get("bid"), ub.get("ask")
            if None in (fbid, fask, ubid, uask):
                res["fail"] = ("oriented", "price_check_impossible_%s_one_sided"
                               % ("us" if None in (ubid, uask) else src))
            else:
                um, fm = (ubid + uask) / 2, (fbid + fask) / 2
                res["mid_gap"] = round(um - fm, 4)
                res["spreads"] = {"us": round(uask - ubid, 4),
                                  src: round(fask - fbid, 4)}
                if fask - fbid > 0.10 + 1e-9:
                    res["fail"] = ("oriented",
                                   "price_check_unreliable_%s_spread_over_10c"
                                   % src)
                elif uask - ubid > 0.10 + 1e-9:
                    res["fail"] = ("oriented",
                                   "price_check_unreliable_us_spread_over_10c")
                elif abs(um - fm) > 0.10 and \
                        abs(um - (1 - fm)) + 0.05 < abs(um - fm):
                    res["fail"] = ("oriented", "price_says_reversed")
                elif abs(um - fm) > 0.10:
                    res["fail"] = ("oriented", "price_gap_over_10c")
            if res["fail"]:
                continue
            res["stage_passed"].append("oriented")
            ok, why, uf, of = settlement(r["family"], m.get("description"),
                                         hit.get("rules"), r["live"])
            res["settlement"] = why
            res["rule_flags"] = {"us": uf, src: of}
            if not ok:
                res["fail"] = ("settlement", why)
                continue
            res["stage_passed"].append("settlement")
            sp = round(fask - fbid, 4)
            res["fair"] = {"bid": fbid, "ask": fask, "spread": sp,
                           "bq": fb_.get("bq"), "aq": fb_.get("aq"),
                           "book_age_s": fb_.get("book_age_s")}
            if sp > MAX_SPREAD + 1e-9:
                res["fail"] = ("fair", "fair_spread_%dc" % round(sp * 100)
                               if sp <= 0.10 else "fair_spread_over_10c")
            elif not 0.03 < (fbid + fask) / 2 < 0.97:
                res["fail"] = ("fair", "fair_outside_3_97")
            if res["fail"]:
                continue
            res["stage_passed"].append("fair")
            ok, why = late_state(r["family"], e.get("eventState") or
                                 {"type": None})
            res["late"] = why
            if not ok:
                res["fail"] = ("late", why)
                continue
            res["stage_passed"].append("late")
            es = edge_state(fbid, fask, ubid, uask)
            res["edge"] = es
            res["us_touch"] = {"bid": ubid, "ask": uask, "bq": ub.get("bq"),
                               "aq": ub.get("aq")}
            if not es or all(v["where"] == "behind" for v in es.values()):
                res["fail"] = ("edge", "fair_minus_2c_behind_us_touch")
                continue
            res["stage_passed"].append("edge")
        for src in ("intl", "kalshi"):
            n = len(r["f_" + src]["stage_passed"])
            if best is None or n > best[0]:
                best = (n, src)
        r["best_source"] = best[1]
        f = r["f_" + best[1]]["fail"]
        r["reached"] = r["f_" + best[1]]["stage_passed"][-1]
        r["first_fail"] = None if f is None else {
            "stage": f[0], "reason": f[1], "source": best[1]}
        for src in ("intl", "kalshi"):
            h = r.get(src)
            if h:
                h.pop("rules", None)

    # tables
    def table(src):
        t = collections.OrderedDict()
        for r in rows:
            k = (r["family"], r["sub"], "live" if r["live"] else "next")
            a = t.setdefault(k, collections.Counter())
            a["markets"] += 1
            a["reward"] += bool(r.get("reward_listed"))
            if r.get("type_fail"):
                a["fail|type|" + r["type_fail"]] += 1
                continue
            f = r["f_" + src]
            for s in f["stage_passed"]:
                a[s] += 1
            if f["fail"]:
                a["fail|%s|%s" % f["fail"]] += 1
        return t

    summary = {"ts": now.isoformat(), "hours": hours,
               "us_events_total": len(evs),
               "us_events_live": sum(1 for e in evs if e.get("live")),
               "selected_events": len(sel), "markets": len(rows),
               "kalshi_error": kerr, "kalshi_open_sports_events": len(kev),
               "intl_catalogue": {k: len(v) for k, v in cat.items()},
               "run_s": round(time.time() - t_run, 1)}
    stamp = now.strftime("%Y%m%dT%H%MZ")
    os.makedirs(out_dir, exist_ok=True)
    lines = ["# Funnel snapshot %s" % now.strftime("%Y-%m-%d %H:%MZ"), "",
             "PMUS events %d (live %d); selected live or next %gh: %d events, "
             "%d markets. Kalshi open sports events %d%s." % (
                 len(evs), summary["us_events_live"], hours, len(sel),
                 len(rows), len(kev), " (ERROR %s)" % kerr if kerr else ""),
             ""]
    tabs = {}
    for src in ("intl", "kalshi"):
        t = table(src)
        tabs[src] = {"|".join(k): dict(v) for k, v in t.items()}
        lines += ["## Fair source: %s" % src, "",
                  "| family | league | when | markets | reward listed | "
                  + " | ".join(STAGES) + " | first failing reasons |",
                  "|---|---|---|---|---|" + "---|" * (len(STAGES) + 1)]
        for (fam, sub, when), a in sorted(t.items()):
            fails = sorted(((k.split("|", 1)[1], v) for k, v in a.items()
                            if k.startswith("fail|")), key=lambda x: -x[1])
            lines.append("| %s | %s | %s | %d | %d | %s | %s |" % (
                fam, sub, when, a["markets"], a["reward"],
                " | ".join(str(a.get(s, 0)) for s in STAGES),
                "; ".join("%s %d" % (k.replace("|", ": "), v)
                          for k, v in fails)))
        lines.append("")
    with open(os.path.join(out_dir, "funnel_%s.json" % stamp), "w") as fh:
        json.dump({"summary": summary, "tables": tabs, "rows": rows}, fh,
                  separators=(",", ":"), default=str)
    with open(os.path.join(out_dir, "funnel_%s.md" % stamp), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(json.dumps(summary))
    return rows


if __name__ == "__main__":
    hrs = 6.0
    if "--hours" in sys.argv:
        hrs = float(sys.argv[sys.argv.index("--hours") + 1])
    run(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--")
        else "snapshots", hrs)
