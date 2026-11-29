"""Strict tennis support for the PMUS sports trading-first controller (29 Nov).

PURE: no network of its own, no orders. Reached only when PMUS_RN1_TENNIS=1
(default OFF); with the flag off no caller imports this module on a decision
path and tennis behaves exactly as before.

WHY (issue #251, analysis/l5/sports/MORNING_COVERAGE_20261129.md). Tennis lost
under the reward-first policy with NO independent fair (atp -$3.97, itfwo
-$7.76, itfme -$1.19, atpdb/wtadb/utr with no fair source at all). On 29 Nov
the international venue listed the SAME matches for ATP Challenger and ITF
singles under different slugs (PMUS aec-atp-robgun-cemilk-2026-11-29 = intl
atp-guna-ilkel-2026-11-29; PMUS itfme/itfwo = intl itf-...), 1c wide in
play. This module is the strict mapping and the tennis-specific refusals
that must hold before that book may price a bid:

(a) `resolve_strict`   exact pairing of BOTH players one-to-one by full name
    (order-free words, accents folded; never surname-only), singles only
    (a doubles league, or a '/' in any name, is refused), league -> the
    international series prefix, the international market is the event's own
    moneyline with two tokens, start times agree, and EXACTLY ONE such
    market exists. The token returned is the one of the PMUS YES player, in
    whichever order the international venue lists the two.

(b) settlement, read from both venues' own rule text and refused unless
    BOTH say what was verified on 29 Nov:
        US    "If a player retires or is disqualified during the match, the
              market will settle to the official winner of the match."
        intl  "...one player advances due to the opponent's retirement,
              default, or disqualification, this market will resolve to the
              player who advances."
    A WALKOVER / match that never starts differs (US: last fair market
    price; intl: 50-50), so the international price is not a fair for the US
    market before the first ball: `open_why` refuses every pre-match
    opening. In play the two markets settle on the same thing.

(c) `open_why`   new exposure only while the venue publishes a live tennis
    state in set 1 or set 2 with no tie-break in progress. Refused: no
    state, not live, ended, a third or later set, ANY tie-break (the venue
    reports the period "TB<n>"; the controller's generic rule reads only
    "S<n>" and would not see a deciding-set tie-break), an unreadable
    period, a best-of-five event, a league not on the tennis allowlist.

(d) `fair_why`   the international quote may be used only when two-sided, no
    wider than PMUS_RN1_TENNIS_MAX_SPREAD (0.03), inside 5c..95c, and the US
    book agrees with it THIS way round: |US mid - intl mid| <=
    PMUS_RN1_TENNIS_MAX_GAP (0.10) -- a reversed mapping of a 30/70 match
    shows as a 40c gap and is refused; an unreadable US book is refused.

Nothing here raises a limit or relaxes the 2c edge rule; every function can
only REFUSE a mapping, a fair or an opening.
"""
from __future__ import annotations

import json
import os
import time
import unicodedata
import urllib.parse
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

#: PMUS league code -> international event-slug prefix. Singles only.
LEAGUE_PREFIX: Dict[str, str] = {"atp": "atp", "wta": "wta",
                                 "itfme": "itf", "itfwo": "itf"}
#: Every tennis league PMUS lists; the ones not in LEAGUE_PREFIX (doubles,
#: UTR, Davis Cup) have no verified mapping and are refused outright.
TENNIS_LEAGUES = ("atp", "wta", "itfme", "itfwo", "atpdb", "wtadb", "utr",
                  "atpcq", "wtacq", "daviscup")
BEST_OF_FIVE_WORDS = ("australian open", "roland garros", "french open",
                      "wimbledon", "us open", "grand slam", "davis cup")
US_RETIRE = ("retires or is disqualified during the match, the market "
             "will settle to the official winner of the match")
INTL_RETIRE = ("advances due to the opponent's retirement, default, or "
               "disqualification, this market will resolve to the player "
               "who advances")


def _csv(name: str, default: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in
                 os.getenv(name, default).split(",") if x.strip())


def _f(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def enabled() -> bool:
    return os.getenv("PMUS_RN1_TENNIS", "0").strip() == "1"


def leagues() -> Tuple[str, ...]:
    """Leagues admitted: PMUS_RN1_TENNIS_LEAGUES (default: none -- the flag
    alone trades nothing), restricted to those with a verified mapping."""
    return tuple(x for x in _csv("PMUS_RN1_TENNIS_LEAGUES", "")
                 if x in LEAGUE_PREFIX)


def max_spread() -> float:
    # review 29 Nov: tighten-only (never wider than 3c)
    return min(0.03, _f("PMUS_RN1_TENNIS_MAX_SPREAD", "0.03"))


def max_gap() -> float:
    # review 29 Nov: tighten-only (never more than 10c)
    return min(0.10, _f("PMUS_RN1_TENNIS_MAX_GAP", "0.10"))


#: key Venue._live_sports stamps on each live state it reads (flag on only)
SEEN_KEY = "_pmus_seen"


def state_max_age_s() -> float:
    """How old the live state may be before openings are refused: it is
    re-read by every live-listing refresh; a failed refresh keeps the old
    dict, which must not let a stale 'S2' admit an opening in a tie-break.
    Tighten-only (<= 120 s)."""
    return min(120.0, _f("PMUS_RN1_TENNIS_STATE_MAX_AGE_S", "120"))


def start_tol_s() -> float:
    return _f("PMUS_RN1_TENNIS_START_TOL_S", "43200")


def start_match_tol_s() -> float:
    """UNIQUE-MATCH GATE (review 30 Nov): the reference venue's scheduled
    start must lie within this of one of the US start fields (the market's
    gameStartTime, or the time its question says the match was scheduled
    for). Default 5400 s (90 min); tighten-only (<= 5400 s). Measured on the
    29 Nov ATP Challenger slate: 19/19 US-Kalshi pairs within 25 min of one
    US field (Kalshi occurrence time minus 3 h, see pmus_tennis_kalshi)."""
    return min(5400.0, _f("PMUS_RN1_TENNIS_START_MATCH_TOL_S", "5400"))


#: candidate window: EVERY same-player match within this many days of the
#: US date is a candidate, and exactly one may exist
CANDIDATE_DAYS = 2

_Q_TIME = __import__("re").compile(
    r"scheduled for ([A-Z][a-z]+ \d{1,2}, \d{4}) at (\d{1,2}):(\d{2}) "
    r"([AP]M) UTC")


def us_times(pm_market: Mapping[str, Any]) -> List[datetime]:
    """US start fields: gameStartTime and the UTC time its question names."""
    out = []
    t = _when(pm_market.get("gameStartTime"))
    if t is not None:
        out.append(t)
    m = _Q_TIME.search(str(pm_market.get("question") or ""))
    if m:
        try:
            h = int(m.group(2)) % 12 + (12 if m.group(4) == "PM" else 0)
            d = datetime.strptime(m.group(1), "%B %d, %Y")
            out.append(d.replace(hour=h, minute=int(m.group(3)),
                                 tzinfo=timezone.utc))
        except ValueError:
            pass
    return out


def start_ok(ref: Optional[datetime], us: List[datetime],
             tol: Optional[float] = None) -> bool:
    tol = start_match_tol_s() if tol is None else min(tol,
                                                       start_match_tol_s())
    return ref is not None and bool(us) and min(
        abs((ref - t).total_seconds()) for t in us) <= tol


#: competition classes
MAIN, CHALLENGER, OTHER = "atp_main", "atp_challenger", "other"


def _text(*vals: Any) -> str:
    return " ".join(" ".join(str(v or "").split()).lower() for v in vals)


def us_class(slug: Any, pm_market: Mapping[str, Any]) -> Optional[str]:
    """Competition class from the US market's OWN fields (slug league,
    title, question, description, eventSubcategory, series/event fields).
    The US venue labels ATP Challenger matches "ATP" like main-tour ones,
    so an `atp` market is CHALLENGER only when its text says "challenger",
    and otherwise None (unknown, never assumed main). Contradictory text
    -> "conflict" (refused)."""
    lg = league_of(slug)
    ev = pm_market.get("event") if isinstance(pm_market.get("event"),
                                              Mapping) else {}
    t = _text(pm_market.get("title"), pm_market.get("question"),
              pm_market.get("description"), pm_market.get("eventSubcategory"),
              pm_market.get("seriesSlug"), pm_market.get("eventTitle"),
              pm_market.get("series") if isinstance(
                  pm_market.get("series"), str) else "",
              ev.get("title"), ev.get("seriesSlug"))
    if lg in ("itfme", "itfwo", "wta"):
        return "conflict" if "challenger" in t or "atp" in t.split() \
            else OTHER
    if lg != "atp":
        return None
    if "itf" in t.split() or "wta" in t.split():
        return "conflict"
    return CHALLENGER if "challenger" in t else None


def intl_class(ev_slug: str, *texts: Any) -> Optional[str]:
    """International class: ITF slugs are OTHER; an ATP slug is CHALLENGER
    only if its text says so, MAIN only if it names a main-tour level, else
    None (the venue lists both under `atp`)."""
    t = _text(*texts)
    if ev_slug.startswith(("itf-", "wta-")):
        return OTHER
    if not ev_slug.startswith("atp-"):
        return None
    ch = "challenger" in t
    # NOT "atp tour": every international ATP text, Challenger included,
    # names "the ATP Tour" as its resolution source
    mn = any(w in t for w in ("atp 250", "atp 500", "masters 1000",
                              "atp finals"))
    return None if ch == mn else (CHALLENGER if ch else MAIN)


def class_why(us: Optional[str], ref: Optional[str]) -> Optional[str]:
    """Refusal unless the two classes establish one competition."""
    if us == "conflict" or ref == "conflict":
        return "class_conflict"
    if ref is None:
        return "class_missing_reference"
    if us is None:
        return None          # reference unambiguous; uniqueness by start
    return None if us == ref else "class_mismatch"


def league_of(slug: Any) -> str:
    parts = str(slug or "").split("-")
    return parts[1] if len(parts) > 2 and parts[0] == "aec" else ""


def is_tennis_slug(slug: Any) -> bool:
    return league_of(slug) in TENNIS_LEAGUES


def words(name: Any) -> frozenset:
    """Order-free identity of a player name: its words, accents folded
    ("Mangat, Dev" == "Dev Mangat"; "Fernández" == "Fernandez")."""
    txt = "".join(c for c in unicodedata.normalize("NFKD", str(name or ""))
                  if not unicodedata.combining(c))
    return frozenset("".join(c if c.isalnum() else " "
                             for c in txt.lower()).split())


def _json_list(v: Any) -> Optional[list]:
    if isinstance(v, list):
        return v
    try:
        out = json.loads(v or "[]")
    except (TypeError, ValueError):
        return None
    return out if isinstance(out, list) else None


def _when(v: Any) -> Optional[datetime]:
    try:
        s = str(v).strip().replace("Z", "+00:00").replace(" ", "T")
        if len(s) > 3 and s[-3] in "+-" and s[-2:].isdigit():
            s += ":00"
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _slug_date(slug: str) -> Optional[date]:
    try:
        y, mo, d = str(slug).rsplit("-", 3)[-3:]
        return date(int(y), int(mo), int(d))
    except (ValueError, TypeError, OverflowError):
        return None


def us_players(pm_market: Mapping[str, Any]) -> Optional[Tuple[str, str]]:
    """(YES player, NO player) from the market's own sides; None unless
    exactly one long and one short side each name a player and the YES
    name equals the first listed outcome."""
    yes = no = None
    sides = pm_market.get("marketSides") or []
    if len(sides) != 2:
        return None
    for s in sides:
        if not isinstance(s, Mapping):
            return None
        nm = str((s.get("team") or {}).get("name") or
                 s.get("description") or "").strip()
        if s.get("long"):
            if yes is not None:
                return None
            yes = nm
        else:
            if no is not None:
                return None
            no = nm
    out = _json_list(pm_market.get("outcomes"))
    if not yes or not no or not out or len(out) != 2 or \
            words(out[0]) != words(yes) or words(out[1]) != words(no):
        return None
    return yes, no


def us_settlement_ok(pm_market: Mapping[str, Any]) -> bool:
    d = " ".join(str(pm_market.get("description") or "").split()).lower()
    return US_RETIRE in d and "doubles" not in d and \
        str(pm_market.get("sportsMarketType") or "") == "tennis_match_winner"


def intl_settlement_ok(text: Any) -> bool:
    d = " ".join(str(text or "").split()).lower().replace("’", "'")
    return INTL_RETIRE in d and "doubles" not in d


def resolve_strict(gamma_get: Callable[[str], Any], slug: str,
                   pm_market: Optional[Mapping[str, Any]],
                   info: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The international token of the PMUS YES player, or None. `info`
    (optional dict) receives the refusal reason or the mapping."""
    info = {} if info is None else info

    def no(why: str) -> None:
        info["why"] = why
        return None
    lg = league_of(slug)
    if lg not in leagues():
        return no("league_not_enabled")
    if not isinstance(pm_market, Mapping):
        return no("no_market_record")
    when = _slug_date(slug)
    pl = us_players(pm_market)
    if when is None or pl is None:
        return no("us_players_unreadable")
    yes, other = pl
    if "/" in yes or "/" in other:
        return no("doubles_refused")
    ky, kn = words(yes), words(other)
    if len(ky) < 2 or len(kn) < 2 or ky == kn:
        return no("us_names_ambiguous")
    if not us_settlement_ok(pm_market):
        return no("us_settlement_text_not_verified")
    us_start = _when(pm_market.get("gameStartTime"))
    if us_start is None:
        return no("us_start_unknown")
    prefix = LEAGUE_PREFIX[lg] + "-"
    hits: List[Tuple[str, str]] = []
    cands: List[Dict[str, Any]] = []
    seen = set()
    # search by each surname-like word; a market must be found identically
    # Review 30 Nov: a refusal that is NOT "no international market for
    # this match" is recorded in info["near"] so that the Kalshi fallback
    # fails closed (the international mapping was refused, not missing).
    near: List[str] = []
    ours = ky | kn
    for q in sorted({sorted(ky, key=len)[-1], sorted(kn, key=len)[-1]}):
        res = gamma_get("/public-search?" + urllib.parse.urlencode(
            {"q": q, "limit_per_type": 30}))
        if not isinstance(res, Mapping):
            near.append("intl_search_failed")
            continue
        for ev in res.get("events") or []:
            if not isinstance(ev, Mapping) or ev.get("closed"):
                continue
            es = str(ev.get("slug") or "")
            d = _slug_date(es)
            if d is None or abs((d - when).days) > CANDIDATE_DAYS:
                continue
            for x in ev.get("markets") or []:
                if not isinstance(x, Mapping) or x.get("slug") != es or \
                        x.get("closed") or \
                        str(x.get("sportsMarketType") or "") != "moneyline":
                    continue
                io = _json_list(x.get("outcomes"))
                toks = _json_list(x.get("clobTokenIds"))
                names = [words(n) for n in io or []]
                both = len(names) == 2 and {names[0], names[1]} == {ky, kn}
                if not es.startswith(prefix) or "doubles" in es:
                    if both:
                        near.append("intl_wrong_competition")
                    continue
                if not io or not toks or len(io) != 2 or len(toks) != 2:
                    if any(n & ours for n in names):
                        near.append("intl_market_shape_unverified")
                    continue
                k0, k1 = names
                if (k0, k1) == (ky, kn):
                    idx = 0
                elif (k0, k1) == (kn, ky):
                    idx = 1
                else:
                    # the same player against a DIFFERENT opponent is
                    # another match (ignored); a name form that only
                    # overlaps ours (initial, extra word) is ambiguous
                    if any(n not in (ky, kn) and n & ours
                           for n in (k0, k1)):
                        near.append("intl_names_ambiguous")
                    continue
                st = _when(x.get("gameStartTime")) or \
                    _when(ev.get("startTime"))
                if es not in seen:
                    # UNIQUE-MATCH GATE: every same-player match in the
                    # +/- CANDIDATE_DAYS window is a candidate; the gates
                    # below run on the single candidate only
                    seen.add(es)
                    cands.append({
                        "slug": es, "tok": str(toks[idx]), "st": st,
                        "cls": intl_class(es, ev.get("title"),
                                          ev.get("description"),
                                          x.get("question"),
                                          ev.get("seriesSlug")),
                        "settle": intl_settlement_ok(
                            ev.get("description") or x.get("description"))})
    if len(cands) > 1:
        return no("ambiguous_%d" % len(cands))
    if len(cands) == 1:
        c = cands[0]
        if not start_ok(c["st"], us_times(pm_market),
                        min(start_tol_s(), start_match_tol_s())):
            return no("intl_start_mismatch")
        if not c["settle"]:
            return no("intl_settlement_text_not_verified")
        cw = class_why(us_class(slug, pm_market), c["cls"])
        if cw:
            return no("intl_" + cw)
        hits.append((c["slug"], c["tok"]))
    if len(hits) != 1:
        if len(hits) > 1:
            return no("ambiguous_%d" % len(hits))
        if not info.get("why") and near:
            info["near"] = sorted(set(near))
            return no(sorted(set(near))[0])
        return no(info.get("why") or "not_listed")
    info.pop("why", None)
    info.pop("near", None)
    info.update(intl_slug=hits[0][0], token=hits[0][1])
    return hits[0][1]


def open_why(slug: str, state: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Why NEW exposure is refused in this tennis market, else None."""
    if league_of(slug) not in leagues():
        return "tennis_league_not_enabled"
    if not state or str(state.get("type") or "").lower() != "tennis":
        return "tennis_state_unknown"
    if state.get("ended"):
        return "ended"
    try:
        age = time.time() - float(state.get(SEEN_KEY))
    except (TypeError, ValueError):
        return "tennis_state_unstamped"
    if age > state_max_age_s() or age < -5.0:
        return "tennis_state_stale"
    tour = str((state.get("tennisState") or {}).get("tournamentName")
               or "").lower()
    if any(w in tour for w in BEST_OF_FIVE_WORDS):
        return "tennis_best_of_five_unverified"
    per = str(state.get("period") or "").upper()
    if not state.get("live") or per in ("", "NS"):
        return "tennis_prematch_walkover_rule_differs"
    if per.startswith("TB"):
        return "tennis_tiebreak"
    if per not in ("S1", "S2"):
        return "tennis_set_" + per if per.startswith("S") \
            else "tennis_period_unreadable"
    return None


def fair_why(ib: Any, ia: Any, us_bid: Any, us_ask: Any) -> Optional[str]:
    """Why the international quote may NOT price this tennis market now,
    else None. Pure; prices are YES-side on both venues."""
    try:
        ib, ia = float(ib), float(ia)
    except (TypeError, ValueError):
        return "tennis_intl_one_sided"
    if not ia > ib:
        return "tennis_intl_crossed"
    if ia - ib > max_spread() + 1e-9:
        return "tennis_intl_wide"
    im = (ib + ia) / 2
    if not 0.05 <= im <= 0.95:
        return "tennis_fair_outside_band"
    try:
        ub, ua = float(us_bid), float(us_ask)
    except (TypeError, ValueError):
        return "tennis_us_book_unreadable"
    if not ua > ub:
        return "tennis_us_book_unreadable"
    if abs((ub + ua) / 2 - im) > max_gap() + 1e-9:
        return "tennis_venues_disagree"
    return None
