"""Soccer integration for the PMUS sports trading-first controller (29 Nov).

PURE: no network of its own, no orders. Everything here is reached only
when PMUS_RN1_SOCCER=1 (default OFF); with the flag off no caller imports
this module on a decision path and soccer behaves exactly as before.

What it adds on top of pmus_sports_soccer_fair / pmus_sports_xv:

(a) `three_way_guard`  one decision for the three outcome legs (home, draw,
    away) of a match: every leg present, two-sided, FRESH, not wider than a
    per-leg spread cap, and the three mids summing to 1 within a tolerance.
    Any failure refuses the fair of ALL three legs. `BreakHold` keeps that
    refusal for a hold period after the last failure, so a book that
    flickers around a goal cannot price an order between two bad samples.
    (Recorded 28 Nov: brief breaks of |sum-1| up to 0.27 and 0.48, and a
    frame where three wide legs summed to 0.97 and passed the sum check
    alone.)

(b) `settlement_basis` / `leg_of` / `event_legs`  each US outcome market
    (home / draw / away, each its own YES/NO book) maps to EXACTLY ONE
    three-way leg, and only when the venue's own market record states the
    settlement basis this module has verified:
        US   "settle to the winner at the end of 90 minutes plus stoppage
             time ... If the match is tied ... settle to Tie ... delayed,
             postponed ... not within <48 hours|two days> ... settle to the
             last fair market price"
        intl "refers only to the outcome within the first 90 minutes of
             regular play plus stoppage time"
    i.e. REGULATION TIME ONLY on both venues: extra time and penalties never
    count, a draw settles the draw market YES and both team markets NO
    (settlements of 28 Nov: 16 matches with three settled legs, exactly
    one leg YES in each; in the 4 draws the draw leg settled 1 and both
    team legs 0).
    Anything else (no such text, extra time / penalties / "to advance"
    wording, an unknown market type, outcomes other than ["Yes","No"]) is
    REFUSED. POSTPONEMENT differs between the venues and is recorded, not
    hidden: the US market settles at the last fair price, the international
    one resolves every leg "No". On a postponement the three international
    mids fall together, their sum leaves 1 and the guard above refuses the
    match; no fair is taken from a postponed match.

(c) `resolve_three_way_strict`  league allowlist + verified code tables +
    team-name matching (whole-word matcher, accents folded, one-to-one) +
    start-time agreement. The two venues use different league and team
    CODES for the same match (US epl-ars-mnc = intl epl-ars-mac; US lg1 =
    intl fl1), so the slug is translated through LEAGUE_CODES / TEAM_CODES,
    which were built from the live slates of both venues (28 Nov - 7 Dec
    2026, scripts/pmus_soccer_alias_build.py) by matching kick-off time and
    both team names. A table entry never decides a mapping on its own:
    every resolution re-checks the names and the kick-off against the live
    records, so a wrong entry resolves nothing.

(d) The international book is the only soccer fair this module needs. The
    sportsbook 3-way fair stays optional (PMUS_SHARP_SOCCER, default OFF):
    its provider keys and spellings could not be verified from the sandbox.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime
from decimal import Decimal as D
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, \
    Sequence, Tuple

DRAW = "draw"
US_TYPE = "soccer_team_full_time_winner"
US_TYPE_V2 = "SPORTS_MARKET_TYPE_DRAWABLE_OUTCOME"
US_MARKET_TYPE = "drawable_outcome"
INTL_TYPE = "moneyline"

#: |US kick-off - international kick-off| allowed (identical in all 186
#: matches paired on the 28-30 Nov slates).
START_TOL_S = float(os.getenv("PMUS_RN1_SOCCER_START_TOL_S", "300"))
#: A leg wider than this has no usable mid (ecu1: 10.8% of otherwise
#: granted frames were wider than 5c; epl/sea/lal/bun/ere: none).
MAX_LEG_SPREAD = D(os.getenv("PMUS_RN1_SOCCER_MAX_LEG_SPREAD", "0.05"))
#: After a failed three-way check the match has no fair for this long.
BREAK_HOLD_S = float(os.getenv("PMUS_RN1_SOCCER_BREAK_HOLD_S", "30"))


# ---------------------------------------------------------------- names
def fold(x: Any) -> str:
    """Lower-case whole words, accents folded, punctuation = space."""
    t = "".join(ch for ch in unicodedata.normalize("NFKD", str(x or ""))
                if not unicodedata.combining(ch))
    # letters NFKD does not decompose
    t = t.replace("ø", "o").replace("Ø", "O").replace("ł", "l").replace(
        "Ł", "L").replace("đ", "d").replace("Đ", "D").replace(
        "ß", "ss").replace("ı", "i").replace("æ", "ae").replace("Æ", "AE")
    return " ".join("".join(ch if ch.isalnum() else " "
                            for ch in t.lower()).split())


#: Legal-form / club-type words dropped from the START or END of a name
#: (never the middle, never the last remaining word).
STRIP_WORDS = frozenset((
    "fc", "cf", "ac", "sc", "afc", "cfc", "ss", "us", "sv", "calcio", "cd",
    "ca", "fk", "sk", "if", "bk", "as", "ud", "sd", "rc", "rcd", "ec", "se",
    "fbc", "sfc", "cp", "tc", "jk", "nk", "gd", "kv", "rsc", "krc", "vfl",
    "vfb", "tsg", "bsc", "dsc", "spvgg", "asc", "ad", "cs", "club", "ff",
    "il", "ik", "sl", "sg", "sports", "fbpa"))


def name_key(name: Any) -> str:
    w = fold(name).split()
    changed = True
    while changed and len(w) > 1:
        changed = False
        if w[0] in STRIP_WORDS:
            w, changed = w[1:], True
        elif w[-1] in STRIP_WORDS:
            w, changed = w[:-1], True
    return " ".join(w)


#: Spellings the word matcher cannot join, each seen on BOTH venues' live
#: slates for the same match (same kick-off, other team matched): key ->
#: canonical key. Applied to both sides.
NAME_ALIASES: Dict[str, str] = {
    "kawkab athletic club of marrakech": "kawkab",
    "casa pia lisbon": "casa pia",
    "sport lisboa e benfica": "benfica",
    "1 fc nuremberg": "nurnberg", "1 fc nurnberg": "nurnberg",
    "jef united ichihara chiba": "jef united chiba",
    "nacional da madeira": "nacional",
    # added 29 Nov from the complete (day-by-day) international catalogue
    "mito holly hock": "mito hollyhock",
    "ir tanger": "ittihad tanger",
    "hus agadir": "hassania union sport agadir",
    "wydad sportif temara": "wydad temara",
    "estrela da amadora": "estrela amadora",
    "aris thessalonikis": "aris thessaloniki",
    "mgs panserraikos": "panserraikos",
    "aps atromitos athinon": "atromitos athinon",
    "nestos chrysoupolis": "nestos chrysoupoli",
    "ae kifisias": "ae kifisia",
    "ae larisas 1964": "ae larissa",
    "olympiakos sfp": "olympiacos piraeus",
    "panathinaikos ao": "panathinaikos athens",
    "gs niki volou": "niki volou 1924 pae",
    "ags asteras tripolis": "asteras tripolis",
}


#: Club names too short for the word matcher (no word of three letters),
#: each verified on BOTH venues' live slates as the full official name of
#: one club ("AZ": US ere-zwo-az-2026-11-29 = intl "PEC Zwolle vs. AZ",
#: same kick-off). Only an EXACT whole-word match of a name listed here is
#: accepted; nothing shorter or looser is.
SHORT_NAMES = frozenset(("az",))


def _canon(name: Any) -> str:
    k = name_key(name)
    return NAME_ALIASES.get(k, k)


def _significant(key: str) -> bool:
    return key in SHORT_NAMES or \
        any(len(w) >= 3 and not w.isdigit() for w in key.split())


def names_match(a: Any, b: Any) -> bool:
    """The same club under two spellings: equal canonical keys, or one
    key is a whole-word PREFIX or SUFFIX of the other ("Harrogate Town" ~
    "Harrogate Town AFC", "Energie Cottbus" ~ "FC Energie Cottbus"). A key
    with no word of three letters or more never matches by containment."""
    ka, kb = _canon(a), _canon(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    short, long_ = (ka, kb) if len(ka) <= len(kb) else (kb, ka)
    if not _significant(short) or short in SHORT_NAMES:
        return False                # a short name matches only exactly
    return long_.startswith(short + " ") or long_.endswith(" " + short)


def has_name(text: Any, name: Any) -> bool:
    """`name` (canonical key or folded full name) appears in `text` as
    whole words."""
    t = " %s " % fold(text)
    full, key = fold(name), _canon(name)
    # every listed spelling of the same club (explicit alias table only)
    alts = {full, key, name_key(name)} | {
        k for k, v in NAME_ALIASES.items() if v == key}
    return any(n and _significant(n) and (" %s " % n) in t for n in alts)


def pair_teams(us: Sequence[Any], intl: Sequence[Any]) -> Optional[str]:
    """"same" | "swap" when the two US teams and the two international
    teams pair ONE-TO-ONE under names_match in exactly one way; else None
    (no pairing, or both ways fit: ambiguous)."""
    if len(us) != 2 or len(intl) != 2:
        return None
    if names_match(us[0], us[1]) or names_match(intl[0], intl[1]):
        return None
    same = names_match(us[0], intl[0]) and names_match(us[1], intl[1])
    swap = names_match(us[0], intl[1]) and names_match(us[1], intl[0])
    if same == swap:
        return None
    return "same" if same else "swap"


# ---------------------------------------------------- settlement basis
_US_REG = re.compile(r"settle to the winner at the end of 90 minutes plus "
                     r"stoppage time", re.I)
_US_TIE = re.compile(r"tied following 90 minutes plus stoppage time, the "
                     r"market will settle to Tie", re.I)
_US_POSTPONE = re.compile(
    r"(delayed|postponed).{0,160}not within (48 hours|two days).{0,120}"
    r"settle to the last fair market price", re.I | re.S)
_INTL_REG = re.compile(r"refers only to the outcome within the first 90 "
                       r"minutes of regular play plus stoppage time", re.I)
_NOT_REG = re.compile(r"extra[- ]time|penalt|overtime|shoot-?out|"
                      r"to advance|to qualify|aggregate|golden goal", re.I)

BASIS_REGULATION = "regulation_90_plus_stoppage"


def _json_list(v: Any) -> Optional[list]:
    if isinstance(v, list):
        return v
    try:
        out = json.loads(v or "[]")
    except (TypeError, ValueError):
        return None
    return out if isinstance(out, list) else None


def settlement_basis(market: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    """({basis, draw, postponement}, "ok") when the US market record itself
    states the verified regulation-time rule; else (None, reason). Read from
    the venue's metadata only: nothing is assumed from the league."""
    if not isinstance(market, Mapping):
        return None, "no_market_record"
    if str(market.get("sportsMarketType") or "").strip().lower() != US_TYPE:
        return None, "type_not_full_time_winner"
    v2 = str(market.get("sportsMarketTypeV2") or "").strip().upper()
    if v2 != US_TYPE_V2:
        return None, "type_v2_not_drawable_outcome"
    mt = str(market.get("marketType") or "").strip().lower()
    if mt and mt != US_MARKET_TYPE:
        return None, "market_type_not_drawable_outcome"
    outs = _json_list(market.get("outcomes"))
    if outs is None or sorted(str(o) for o in outs) != ["No", "Yes"]:
        return None, "outcomes_not_yes_no"
    text = str(market.get("description") or "")
    if not text.strip():
        return None, "no_settlement_text"
    if _NOT_REG.search(text):
        return None, "settlement_mentions_extra_time_or_penalties"
    if not _US_REG.search(text):
        return None, "settlement_not_regulation"
    if not _US_TIE.search(text):
        return None, "draw_rule_missing"
    if not _US_POSTPONE.search(text):
        return None, "postponement_rule_unrecognised"
    return {"basis": BASIS_REGULATION,
            "outcomes_reversed": [str(o) for o in outs] == ["No", "Yes"],
            "draw": "draw market YES; both team markets NO",
            "postponement": "moved beyond 48h: settles at last fair price "
                            "(international legs all resolve No: the "
                            "three-way sum leaves 1 and the guard refuses)"
            }, "ok"


def intl_settlement_ok(intl_market: Any) -> Tuple[bool, str]:
    """The international outcome market states the same regulation-time
    basis (and nothing about extra time or penalties)."""
    if not isinstance(intl_market, Mapping):
        return False, "no_intl_market"
    text = str(intl_market.get("description") or "")
    if _NOT_REG.search(text):
        return False, "intl_settlement_mentions_extra_time_or_penalties"
    if not _INTL_REG.search(text):
        return False, "intl_settlement_not_regulation"
    return True, "ok"


# ----------------------------------------------------------- leg mapping
_SLUG = re.compile(r"^atc-([a-z0-9]+)-([a-z0-9]+)-([a-z0-9]+)-"
                   r"(\d{4}-\d{2}-\d{2})-([a-z0-9]+)$")


def parse_slug(slug: Any) -> Optional[Dict[str, str]]:
    m = _SLUG.match(str(slug or ""))
    if not m:
        return None
    lg, h, a, date, o = m.groups()
    if h == a or DRAW in (h, a) or o not in (h, a, DRAW):
        return None
    return {"league": lg, "home": h, "away": a, "date": date, "code": o,
            "leg": "draw" if o == DRAW else ("home" if o == h else "away"),
            "match": "%s-%s-%s-%s" % (lg, h, a, date)}


def _long_team(market: Mapping[str, Any]) -> Tuple[Optional[Mapping], int,
                                                   int]:
    sides = [s for s in market.get("marketSides") or []
             if isinstance(s, Mapping)]
    longs = [s for s in sides if s.get("long") is True]
    teamed = [s for s in sides if isinstance(s.get("team"), Mapping)]
    tm = longs[0].get("team") if len(longs) == 1 else None
    return (tm if isinstance(tm, Mapping) else None), len(longs), len(teamed)


def orientation(market: Mapping[str, Any]) -> str:
    """"ok" when the market's two sides themselves say which instrument
    is YES: exactly two sides, both carrying this market's slug, one
    long=True described "Yes" and one long=False described "No". The
    engine trades the long side as YES, so this (not the order of the
    `outcomes` list, which the venue sometimes prints as ["No","Yes"]:
    atc-epl-ful-bor-2026-11-29-ful, 29 Nov) is the orientation."""
    sides = [s for s in market.get("marketSides") or []
             if isinstance(s, Mapping)]
    if len(sides) != 2:
        return "orientation_unverified:sides"
    slug = str(market.get("slug") or "")
    seen = {}
    for sd in sides:
        ident = sd.get("identifier")
        if ident is not None and str(ident) != slug:
            return "orientation_unverified:identifier"
        lg = sd.get("long")
        if not isinstance(lg, bool):
            return "orientation_unverified:long_flag"
        seen[lg] = str(sd.get("description") or "").strip().lower()
    if seen != {True: "yes", False: "no"}:
        return "orientation_unverified:descriptions"
    return "ok"


def _long_price(market: Mapping[str, Any]) -> Optional[D]:
    for sd in market.get("marketSides") or []:
        if isinstance(sd, Mapping) and sd.get("long") is True:
            return _d(sd.get("price"))
    return None


#: A market whose `outcomes` list is printed reversed is mapped only when
#: its long side's price agrees with the international leg's mid this
#: closely (a flipped instrument would sit at 1 - mid).
REVERSED_PRICE_TOL = D("0.05")


def leg_of(market: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    """The ONE three-way leg this US outcome market is: {"leg": "home" |
    "draw" | "away", "match", "league", "code", "team", "start"} or (None,
    reason). Needs a verified settlement basis; the slug suffix, the long
    side's team abbreviation and the question must all agree."""
    basis, why = settlement_basis(market)
    if basis is None:
        return None, why
    p = parse_slug(market.get("slug"))
    if p is None:
        return None, "slug_unparsed"
    tm, n_long, n_teamed = _long_team(market)
    if n_long != 1:
        return None, "side_unparsed"
    why = orientation(market)
    if why != "ok":
        return None, why
    q = fold(market.get("question"))
    if p["leg"] == "draw":
        if tm is not None or n_teamed:
            return None, "draw_market_has_team"
        if DRAW not in q.split():
            return None, "draw_question_mismatch"
        team = None
    else:
        if tm is None or not str(tm.get("name") or "").strip():
            return None, "team_unreadable"
        if str(tm.get("abbreviation") or "").strip().lower() != p["code"]:
            return None, "team_abbr_mismatch"
        if DRAW in q.split():
            return None, "team_question_says_draw"
        for s in market.get("marketSides") or []:
            ot = s.get("team") if isinstance(s, Mapping) else None
            if isinstance(ot, Mapping) and \
                    fold(ot.get("name")) != fold(tm.get("name")):
                return None, "sides_name_different_teams"
        team = str(tm["name"])
        if not has_name(q, team):
            return None, "team_not_in_question"
    return dict(p, team=team, start=_ts(market.get("gameStartTime")),
                basis=basis["basis"],
                outcomes_reversed=basis["outcomes_reversed"],
                long_price=_long_price(market)), "ok"


def event_legs(markets: Iterable[Any]) -> Tuple[Optional[Dict[str, Any]],
                                                str]:
    """{"home": slug, "draw": slug, "away": slug, "teams": (home, away),
    "start"} for the full-time-winner markets of ONE match: exactly three,
    one per leg, the same match and kick-off on each. Else (None, reason)."""
    legs: Dict[str, Dict[str, Any]] = {}
    n = 0
    for mk in markets or []:
        if not isinstance(mk, Mapping) or str(
                mk.get("sportsMarketType") or "").strip().lower() != US_TYPE:
            continue
        n += 1
        lg, why = leg_of(mk)
        if lg is None:
            return None, "leg_refused:%s" % why
        if lg["leg"] in legs:
            return None, "duplicate_leg:%s" % lg["leg"]
        legs[lg["leg"]] = dict(lg, slug=str(mk.get("slug")))
    if n != 3 or set(legs) != {"home", "draw", "away"}:
        return None, "not_exactly_three_legs"
    if len({v["match"] for v in legs.values()}) != 1:
        return None, "legs_of_different_matches"
    starts = {v["start"] for v in legs.values()}
    if None in starts or len(starts) != 1:
        return None, "legs_start_time_differs"
    if names_match(legs["home"]["team"], legs["away"]["team"]):
        return None, "home_and_away_same_team"
    return {"home": legs["home"]["slug"], "draw": legs["draw"]["slug"],
            "away": legs["away"]["slug"],
            "teams": (legs["home"]["team"], legs["away"]["team"]),
            "match": legs["home"]["match"], "start": starts.pop()}, "ok"


def _ts(x: Any) -> Optional[float]:
    if x in (None, ""):
        return None
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return float(x)
    s = str(x).strip().replace(" ", "T").replace("Z", "+00:00")
    if re.search(r"[+-]\d{2}$", s):
        s += ":00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.timestamp()


# ----------------------------------------------- verified code tables
#: US league code -> international league code. Each entry was observed on
#: the live slates of both venues with at least one match paired by
#: kick-off time and both team names (n in the provenance file
#: analysis/l5/sports/soccer/soccer_alias_table_20261129.json). Built by
#: scripts/pmus_soccer_alias_build.py. A league not listed here is never
#: resolved, whatever the environment says.
LEAGUE_CODES: Dict[str, str] = {
    # BEGIN GENERATED LEAGUE_CODES
    "alsv": "swe", "atbl": "aut", "bel1": "bel1", "bra": "bra",
    "btla": "mar1", "bun": "bun", "bun2": "bl2", "cop": "itc", "ecu1": "ecu1",
    "efl1": "el1", "efl2": "el2", "eflch": "elc", "ekst": "pol", "els": "nor",
    "engnl": "enl", "epl": "epl", "ere": "ere", "flc": "cze1", "grcup": "grc",
    "grsl": "gre1", "hnl": "hr1", "idnsl": "idn1", "j1": "jap", "j2": "ja2",
    "kl1": "kor", "lal": "lal", "lal2": "es2", "lco": "col1", "lexp": "mex2",
    "lg1": "fl1", "ligpor": "por", "lmx": "mex", "lpb": "bol1", "lpc": "fpd",
    "nls": "svk1", "par1": "par1", "pl1": "per1", "pvl": "bul", "rpl": "rus",
    "scp": "scop", "sea": "sea", "serca": "serc", "sercb": "serc",
    "sercc": "serc", "sld": "den", "slr": "rou1", "srb": "itsb",
    "svnp": "slo", "swsl": "sui", "tff1": "tur2", "thai1": "tha1",
    "tsl": "tur", "uaepl": "uae1", "uwwcq": "wwcquefa", "uzb1": "uzb1",
    # END GENERATED LEAGUE_CODES
}
#: US league -> {US team code -> international team code} where the two
#: venues use different codes for the same club (same provenance).
TEAM_CODES: Dict[str, Dict[str, str]] = {
    # BEGIN GENERATED TEAM_CODES
    "bra": {
        "scp": "cor1",
    },
    "btla": {
        "husa": "hua", "itt": "irt", "kam": "kaa", "tou": "uts", "wyt": "wst",
    },
    "bun": {
        "bmg": "moe", "bre": "wer", "bvb": "dor", "fcb": "bay", "fra": "ein",
        "lev": "b04", "rbl": "lei", "scf": "fre", "unb": "uni",
    },
    "bun2": {
        "arm": "bie", "bsc": "ber", "cot": "fce", "ebs": "bra", "hok": "ksv",
        "osn": "vfl", "sgd": "dyn", "sgf": "fur",
    },
    "efl1": {
        "blp": "bla", "dr": "don", "mat": "man", "noc": "not", "oxu": "oxf",
        "pa": "ply", "shw": "swe", "wyw": "wyc",
    },
    "efl2": {
        "acs": "ast", "br": "bri", "che": "ches", "cht": "che", "exc": "exe",
        "nc": "new", "not": "nth", "pva": "pvl",
    },
    "els": {
        "sta": "ik",
    },
    "engnl": {
        "efc": "eas", "hto": "ht",
    },
    "epl": {
        "bha": "bri", "bor": "bou", "cfc": "che", "mnc": "mac", "mnu": "mun",
    },
    "ere": {
        "shc": "her1",
    },
    "flc": {
        "jab": "fkj", "lib": "fsl", "ost": "fbo", "par": "fkp", "plz": "fvp",
        "slp": "ssp", "spp": "asp", "zli": "fcz",
    },
    "grcup": {
        "aris": "ari", "kal": "pk", "nch": "anc", "nvo": "gnv", "paa": "pao",
        "pfa": "mp",
    },
    "idnsl": {
        "per": "ps", "pte": "per",
    },
    "j1": {
        "mac": "zel", "mar": "yom", "mit": "hol", "nge": "ngr", "shi": "ssp",
        "tok": "fct", "urd": "ura", "ver": "fct1", "vvn": "vva",
    },
    "j2": {
        "fjd": "fuj", "hcs": "con", "toc": "tct", "tos": "sag", "vh": "van",
        "vor": "tok",
    },
    "lal": {
        "ath": "bil", "atm": "mad", "fcb": "bar", "rma": "rea",
    },
    "lal2": {
        "rmc": "rm",
    },
    "lco": {
        "ame": "ad1", "atl": "atn", "cal": "adc", "dim": "inm", "mil": "mif",
        "san": "isf",
    },
    "ligpor": {
        "bra": "scb", "cdn": "nac", "esa": "ama", "fcp": "por", "rav": "rio",
        "scl": "cds", "vit": "gui",
    },
    "lmx": {
        "cmf": "mon1",
    },
    "lpc": {
        "ccs": "car",
    },
    "pl1": {
        "hua": "csh", "uni": "cud",
    },
    "pvl": {
        "csk": "pcs", "fcc": "csk",
    },
    "serca": {
        "atc": "tren",
    },
    "sercc": {
        "bca": "bc",
    },
    "slr": {
        "bot": "fcb", "ote": "aog", "rap": "fcr", "ucr": "ucc", "uta": "fua",
    },
    "tsl": {
        "ey": "eyu", "gz": "goz", "or": "cf",
    },
    "uaepl": {
        "alw": "aw", "awfu": "alw",
    },
    "uwwcq": {
        "aut": "aus", "irl": "ire", "isl": "ice", "sui": "swi",
    },
    # END GENERATED TEAM_CODES
}


def intl_event_slug(slug: Any) -> Optional[str]:
    """The international event slug for a US outcome slug, through the
    verified tables; None for a league that is not in LEAGUE_CODES."""
    p = parse_slug(slug)
    if p is None or p["league"] not in LEAGUE_CODES:
        return None
    tc = TEAM_CODES.get(p["league"]) or {}
    return "-".join([LEAGUE_CODES[p["league"]], tc.get(p["home"], p["home"]),
                     tc.get(p["away"], p["away"]), p["date"]])


def resolve_three_way_strict(gamma_get: Callable[[str], Any], slug: Any,
                             pm_market: Any, *,
                             leagues: Iterable[str],
                             start_tol_s: Optional[float] = None
                             ) -> Tuple[Optional[str], str]:
    """(international "Yes" token, "ok") for ONE outcome leg, or (None,
    reason). Every check must hold:

      league   in `leagues` (the owner's allowlist) AND in LEAGUE_CODES;
      US       leg_of: verified settlement basis, exactly one leg;
      intl     the translated event exists, is open, and its moneyline
               markets are EXACTLY home / draw / away, each ["Yes","No"]
               with two tokens, each stating the regulation-time basis;
      time     both kick-off times readable and within START_TOL_S;
      names    team leg: the US long team matches the international team
               in ITS position and not the other one; that team's
               international question names it and does not say "draw";
               the other team's question does not name it.
               draw leg: the US question says "draw" and names BOTH
               international teams; the international question says
               "draw"."""
    tol = START_TOL_S if start_tol_s is None else float(start_tol_s)
    lg, why = leg_of(pm_market)
    if lg is None:
        return None, why
    if str(pm_market.get("slug") or "") != str(slug):
        return None, "slug_mismatch"
    allow = {str(x).strip().lower() for x in leagues or ()}
    if lg["league"] not in allow:
        return None, "league_not_allowlisted"
    ev_slug = intl_event_slug(slug)
    if ev_slug is None:
        return None, "league_not_verified"
    try:
        evs = gamma_get("/events?slug=%s" % ev_slug) or []
    except Exception as exc:                             # noqa: BLE001
        return None, "intl_lookup_error:%s" % type(exc).__name__
    if not isinstance(evs, list) or len(evs) != 1 or \
            not isinstance(evs[0], Mapping):
        return None, "intl_event_missing"
    ev = evs[0]
    if ev.get("slug") != ev_slug or ev.get("closed"):
        return None, "intl_event_closed_or_wrong"
    ih, ia = ev_slug.split("-")[1:3]
    ml = [x for x in ev.get("markets") or [] if isinstance(x, Mapping)
          and str(x.get("sportsMarketType") or "") == INTL_TYPE]
    by = {str(x.get("slug")): x for x in ml}
    want = {"home": "%s-%s" % (ev_slug, ih), "draw": "%s-draw" % ev_slug,
            "away": "%s-%s" % (ev_slug, ia)}
    if len(ml) != 3 or set(by) != set(want.values()):
        return None, "intl_not_exactly_three_legs"
    teams = [t.strip() for t in str(ev.get("title") or "").replace(
        " vs. ", " vs ").split(" vs ")]
    if len(teams) != 2 or not all(fold(t) for t in teams) or \
            names_match(teams[0], teams[1]):
        return None, "intl_title_unparsed"
    for x in ml:
        toks = _json_list(x.get("clobTokenIds"))
        if x.get("closed") or _json_list(x.get("outcomes")) != \
                ["Yes", "No"] or not toks or len(toks) != 2:
            return None, "intl_leg_unusable"
        ok, w = intl_settlement_ok(x)
        if not ok:
            return None, w
    m = by[want[lg["leg"]]]
    i_start = _ts(m.get("gameStartTime"))
    if lg["start"] is None or i_start is None:
        return None, "start_time_unreadable"
    if abs(lg["start"] - i_start) > tol:
        return None, "start_time_mismatch"
    iq, pq = m.get("question"), pm_market.get("question")
    tok = str(_json_list(m.get("clobTokenIds"))[0])
    if lg.get("outcomes_reversed"):
        # explicit orientation check by price: US long side vs intl Yes
        ib, ia = _d(m.get("bestBid")), _d(m.get("bestAsk"))
        lp = lg.get("long_price")
        if ib is None or ia is None or lp is None or ia <= ib or \
                not D(0) < lp < D(1):
            return None, "reversed_outcomes_price_unreadable"
        mid = (ib + ia) / 2
        if abs(lp - mid) > REVERSED_PRICE_TOL or \
                abs(lp - (D(1) - mid)) <= REVERSED_PRICE_TOL:
            # near 0.5 the price cannot tell YES from NO: stay refused
            return None, "reversed_outcomes_orientation_unconfirmed"
    if lg["leg"] == "draw":
        if DRAW not in fold(iq).split():
            return None, "intl_question_not_draw"
        if not all(has_name(pq, t) for t in teams):
            return None, "draw_teams_not_in_us_question"
        return tok, "ok"
    idx = 0 if lg["leg"] == "home" else 1
    mine, other = teams[idx], teams[1 - idx]
    if not names_match(lg["team"], mine) or names_match(lg["team"], other):
        return None, "team_name_mismatch"
    if DRAW in fold(iq).split() or not has_name(iq, mine):
        return None, "intl_question_not_this_team"
    oq = by[want["away" if lg["leg"] == "home" else "home"]].get("question")
    if has_name(oq, mine) or has_name(oq, lg["team"]):
        return None, "other_leg_names_this_team"
    return tok, "ok"


# ------------------------------------------------------ three-way guard
def _d(x: Any) -> Optional[D]:
    if x is None or isinstance(x, bool):
        return None
    try:
        v = D(str(x))
    except Exception:                                    # noqa: BLE001
        return None
    return v if v.is_finite() else None


def three_way_guard(legs: Sequence[Optional[Mapping[str, Any]]], *,
                    now: float, tol: Any = "0.04",
                    max_age_s: float = 20.0,
                    max_spread: Any = None) -> Dict[str, Any]:
    """One verdict for the three legs (home, draw, away) of a match.

    Each leg is {"bid", "ask", "t"} (or {"mid", "t"} when only a mid is
    known; `t` = time of that reading, None = age unknown -> refused unless
    "fresh": True says the source already applied its own age limit).
    ok only when ALL hold; the first failing rule is the reason:
      leg_missing     a leg is absent or has no two-sided book / mid
      leg_stale       a leg's reading is older than max_age_s (or from the
                      future, or of unknown age)
      leg_crossed     ask <= bid
      leg_out_of_range  a mid outside (0, 1)
      leg_wide        ask - bid > max_spread
      sum_inconsistent  |home + draw + away - 1| > tol
    Returns {"ok", "why", "sum", "mids", "dev"}; a refusal applies to every
    leg of the match."""
    out: Dict[str, Any] = {"ok": False, "why": None, "sum": None,
                           "mids": None, "dev": None}
    cap = MAX_LEG_SPREAD if max_spread is None else _d(max_spread)
    tl = _d(tol)
    if tl is None or tl < 0 or cap is None or cap <= 0:
        out["why"] = "guard_misconfigured"
        return out
    if legs is None or len(legs) != 3:
        out["why"] = "leg_missing"
        return out
    mids: List[D] = []
    why = None
    for lg in legs:
        if not isinstance(lg, Mapping):
            why = why or "leg_missing"
            continue
        bid, ask, mid = _d(lg.get("bid")), _d(lg.get("ask")), \
            _d(lg.get("mid"))
        if (bid is None or ask is None) and mid is None:
            why = why or "leg_missing"
            continue
        t = lg.get("t")
        if t is None:
            if lg.get("fresh") is not True:
                why = why or "leg_stale"
                continue
        else:
            try:
                age = float(now) - float(t)
            except (TypeError, ValueError):
                age = float("inf")
            if not -1.0 <= age <= float(max_age_s):
                why = why or "leg_stale"
                continue
        if bid is not None and ask is not None:
            if ask <= bid:
                why = why or "leg_crossed"
                continue
            if ask - bid > cap:
                why = why or "leg_wide"
                continue
            mid = (bid + ask) / 2
        if not D(0) < mid < D(1):
            why = why or "leg_out_of_range"
            continue
        mids.append(mid)
    if why is not None or len(mids) != 3:
        out["why"] = why or "leg_missing"
        return out
    s = sum(mids)
    out.update(sum=s, mids=mids, dev=abs(s - D(1)))
    if out["dev"] > tl:
        out["why"] = "sum_inconsistent"
        return out
    out.update(ok=True, why="ok")
    return out


class BreakHold:
    """Per match: after a failed three-way check, no fair until `hold_s`
    seconds have passed since the LAST failure. A check that has never
    passed since the match was first seen is also held (fail closed)."""

    def __init__(self, hold_s: Optional[float] = None):
        self.hold_s = BREAK_HOLD_S if hold_s is None else float(hold_s)
        self._bad: Dict[str, float] = {}

    def update(self, match: str, ok: bool, now: float) -> bool:
        """Record this check; True = the match may be priced now."""
        if not ok:
            self._bad[match] = float(now)
            return False
        last = self._bad.get(match)
        if last is not None and float(now) - last < self.hold_s:
            return False
        return True

    def held(self, match: str, now: float) -> bool:
        last = self._bad.get(match)
        return last is not None and float(now) - last < self.hold_s


# ------------------------------------------------- opportunistic filter
#: PMUS_RN1_SOCCER_OPPORTUNISTIC=1 (default OFF): an allowlisted soccer
#: market is admitted for opening ONLY while the venue's own spread is at
#: least MIN_US_SPREAD and the three-way guard is clean. Recorded 28-29 Nov:
#: with a 1c US spread the highest bid that still has the 2c edge sits two
#: ticks behind the touch and is reached only by moves the international
#: book has already priced; a spread of 3c or more is the one state in
#: which a 2c-edge maker bid can rest one tick behind (or at) the touch.
#: The filter only ever REMOVES openings; it changes no price, size or cap.
MIN_US_SPREAD = D(os.getenv("PMUS_RN1_SOCCER_MIN_US_SPREAD", "0.03"))
US_BOOK_MAX_AGE_S = float(os.getenv("PMUS_RN1_SOCCER_US_BOOK_MAX_AGE_S",
                                    "30"))


def opportunity(us_bid: Any, us_ask: Any, *, age_s: Optional[float],
                guard_ok: bool, min_spread: Any = None,
                max_age_s: Optional[float] = None) -> Tuple[bool, str]:
    """(admit, reason). Admit only when the three-way guard is clean, the
    US book reading is fresh and two-sided, and ask - bid >= min_spread."""
    ms = MIN_US_SPREAD if min_spread is None else _d(min_spread)
    mx = US_BOOK_MAX_AGE_S if max_age_s is None else float(max_age_s)
    if ms is None or ms <= 0:
        return False, "opportunity_misconfigured"
    if not guard_ok:
        return False, "guard_not_clean"
    b, a = _d(us_bid), _d(us_ask)
    if b is None or a is None or age_s is None:
        return False, "no_us_book"
    if not 0 <= float(age_s) <= mx:
        return False, "us_book_stale"
    if a <= b or not (D(0) < b and a < D(1)):
        return False, "us_book_one_sided"
    if a - b < ms:
        return False, "us_spread_narrow"
    return True, "ok"
