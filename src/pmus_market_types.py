"""Market-type classification and STRICT cross-venue resolution for PMUS
sports markets beyond the game-winner moneyline (29 Nov, issue #251:
"prioritize live moneylines, then exact-match live spreads/totals and
props").

Three pure layers, no order path, no credentials:

  classify(market)            the venue's OWN structured fields -> Spec
                              (sport, event, kind, period, line, side team,
                              player, stat). Every redundant carrier of the
                              line / period / side (the `line` field, the
                              long side's description, the slug, the
                              question, the settlement text) must AGREE;
                              one disagreement refuses the market.
  resolve(spec, market, ev)   the ONE international market that is the same
                              event, same period, same stat, same line --
                              and which of its two tokens is the US long
                              side. Orientation is verified by labels AND by
                              price. Anything else is a counted refusal.
  settlement_equivalence()    the two venues' settlement texts compared,
                              with the fair-value effect of each difference
                              quantified; a difference that moves the fair
                              in an unbounded or one-sided way refuses.

NOT done here on purpose: no interpolation between adjacent lines (an
alternate line with no exact international twin is `no_exact_line`, counted,
never priced), no venue-own price as a fair. The controller hooks live in
src/pmus_market_hooks.py."""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from decimal import Decimal as D
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, \
    Tuple

KINDS = ("moneyline", "spread", "total", "team_total", "prop")
#: PMUS_RN1_MARKET_TYPES values -> kinds they admit. `total` deliberately
#: does NOT include team totals (a different, thinner book family).
FLAG_KINDS = {"moneyline": ("moneyline",), "spread": ("spread",),
              "total": ("total",), "team_total": ("team_total",),
              "prop": ("prop",)}

_SPORT = {"basketball": "basketball", "football": "football",
          "hockey": "hockey"}
#: (suffix of sportsMarketType after "<sport>_") -> (kind, period)
_PERIOD_WORDS = (
    ("first_half", "1h"), ("second_half", "2h"),
    ("first_quarter", "q1"), ("second_quarter", "q2"),
    ("third_quarter", "q3"), ("fourth_quarter", "q4"),
    ("first_period", "p1"), ("second_period", "p2"),
    ("third_period", "p3"), ("full_game", "fg"))
#: period -> phrase the US settlement text must carry (fg: none of them)
_US_PERIOD_TEXT = {
    "1h": "in the first half of", "2h": "in the second half of",
    "q1": "in the first quarter of", "q2": "in the second quarter of",
    "q3": "in the third quarter of", "q4": "in the fourth quarter of",
    "p1": "in the first period of", "p2": "in the second period of",
    "p3": "in the third period of"}
#: international sportsMarketType per (kind, period)
_INTL_TYPE = {
    ("spread", "fg"): "spreads", ("total", "fg"): "totals",
    ("team_total", "fg"): "team_totals",
    ("spread", "1h"): "first_half_spreads",
    ("total", "1h"): "first_half_totals",
    ("team_total", "1h"): "first_half_team_totals",
    ("spread", "2h"): "second_half_spreads",
    ("total", "2h"): "second_half_totals",
    ("team_total", "2h"): "second_half_team_totals",
    ("spread", "q1"): "q1_spreads", ("total", "q1"): "q1_totals",
    ("spread", "q2"): "q2_spreads", ("total", "q2"): "q2_totals",
    ("spread", "q3"): "q3_spreads", ("total", "q3"): "q3_totals",
    ("spread", "q4"): "q4_spreads", ("total", "q4"): "q4_totals"}
#: US player-stat type -> (stat, international sportsMarketType). Only
#: single-stat counting props with an exact international twin family.
PROP_STATS = {
    "basketball_player_points": ("points", "points"),
    "basketball_player_rebounds": ("rebounds", "rebounds"),
    "basketball_player_assists": ("assists", "assists"),
    "basketball_player_threes": ("threes", "threes"),
    "basketball_player_steals": ("steals", "steals"),
    "basketball_player_blocks": ("blocks", "blocks")}
#: the conservative default set for trading (PMUS_RN1_PROP_STATS): the three
#: deepest families; steals/blocks/threes are low-count, jumpy books.
DEFAULT_PROP_STATS = ("points", "rebounds", "assists")

PRICE_SANITY_TOL = D(os.getenv("PMUS_RN1_MKT_PRICE_TOL", "0.12"))
START_TOL_S = float(os.getenv("PMUS_RN1_MKT_START_TOL_S", "900"))


class Refusal(Exception):
    """A counted reason this market is not classified / resolved."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


# ------------------------------------------------------------ small helpers
def fold(x: Any) -> str:
    """Lower-case alphanumeric words, accents dropped, punctuation never
    joining words ("Dončić" == "Doncic"; "P.J." == "p j")."""
    txt = "".join(ch for ch in unicodedata.normalize("NFKD", str(x or ""))
                  if not unicodedata.combining(ch))
    return " ".join("".join(ch if ch.isalnum() else " "
                            for ch in txt.lower()).split())


_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def player_key(name: Any) -> str:
    """Name key for an exact player match: folded words with single-letter
    initials merged ("P J Washington" == "PJ Washington") and generational
    suffixes dropped ONLY for comparison; ambiguity is handled by requiring
    a unique match inside one event (see resolve)."""
    words = [w for w in fold(name).split() if w not in _SUFFIXES]
    out: List[str] = []
    for w in words:
        if len(w) == 1 and out and len(out[-1]) <= 2 and \
                out[-1].isalpha() and (len(out) == 1):
            out[-1] += w
        else:
            out.append(w)
    return " ".join(out)


def _json_list(v: Any) -> Optional[list]:
    if isinstance(v, list):
        return v
    try:
        out = json.loads(v or "[]")
    except (TypeError, ValueError):
        return None
    return out if isinstance(out, list) else None


def _dec(x: Any) -> Optional[D]:
    try:
        v = D(str(x).strip())
    except Exception:                                    # noqa: BLE001
        return None
    return v if v.is_finite() else None


def _ts(x: Any) -> Optional[float]:
    from datetime import datetime, timezone
    s = str(x or "").strip()
    if not s:
        return None
    s = s.replace("Z", "+00:00").replace(" ", "T", 1)
    if re.search(r"[+-]\d\d$", s):
        s += ":00"
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.timestamp()


_SLUG = re.compile(
    r"^([a-z]+)-([a-z0-9]+)-([a-z0-9]+)-([a-z0-9]+)-(\d{4}-\d{2}-\d{2})"
    r"(?:-(.+))?$")


def _slug_point(suffix: str) -> Optional[D]:
    """The trailing `[neg|pos-]<int>pt<frac>` of a slug as a signed
    Decimal; `pos`/absent is positive."""
    m = re.search(r"(?:^|-)(?:(neg|pos)-)?(\d+)pt(\d+)$", suffix or "")
    if not m:
        return None
    v = D("%s.%s" % (m.group(2), m.group(3)))
    return -v if m.group(1) == "neg" else v


def _half(v: D) -> bool:
    return abs(v) % 1 == D("0.5")


# ---------------------------------------------------------------- classify
def classify(market: Any) -> Dict[str, Any]:
    """Spec of one US market from its structured fields, or raise Refusal.

    Returns {kind, sport, league, event, period, line, team, opp, player,
    stat, slug, start}. `line` is the long (YES) side's own line: signed for
    a spread, the threshold for totals, and for a prop the HALF-POINT
    equivalent of "at least N" (N - 0.5)."""
    if not isinstance(market, Mapping):
        raise Refusal("not_a_market")
    slug = str(market.get("slug") or "")
    t = str(market.get("sportsMarketType") or "").strip().lower()
    v2 = str(market.get("sportsMarketTypeV2") or "").strip().upper()
    sm = _SLUG.match(slug)
    if not sm:
        raise Refusal("slug_unparsed")
    prefix, league, away, home, date, suffix = sm.groups()
    event = "-".join((league, away, home, date))
    base = {"slug": slug, "league": league, "event": event,
            "away": away, "home": home,
            "start": _ts(market.get("gameStartTime"))}
    if v2 == "SPORTS_MARKET_TYPE_MONEYLINE" or (
            not v2 and (t.endswith("_team_full_game_winner") or
                        t.endswith("_match_winner"))):
        if prefix != "aec" or suffix:
            raise Refusal("moneyline_slug_shape")
        return dict(base, kind="moneyline", period="fg", line=None,
                    team=None, opp=None, player=None, stat=None,
                    sport=t.split("_")[0] if t else None)
    sport = t.split("_")[0]
    if sport not in _SPORT:
        raise Refusal("sport_unsupported:%s" % (sport or "none"))
    base["sport"] = sport
    sides = [x for x in market.get("marketSides") or []
             if isinstance(x, Mapping)]
    longs = [x for x in sides if x.get("long") is True]
    shorts = [x for x in sides if x.get("long") is False]
    if len(sides) != 2 or len(longs) != 1 or len(shorts) != 1:
        raise Refusal("sides_unreadable")
    lg, sh = longs[0], shorts[0]
    if any(str(x.get("identifier") or slug) != slug for x in sides):
        raise Refusal("side_identifier_mismatch")
    outs = _json_list(market.get("outcomes"))
    if not outs or len(outs) != 2 or \
            str(outs[0]) != str(lg.get("description")) or \
            str(outs[1]) != str(sh.get("description")):
        raise Refusal("outcomes_vs_sides_mismatch")
    line = _dec(market.get("line"))
    desc = str(market.get("description") or "")
    dlow = " ".join(desc.lower().split())
    if not dlow.startswith("this market will settle to yes if "):
        raise Refusal("settlement_text_unrecognised")

    def team_of(side: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        tm = side.get("team")
        if not isinstance(tm, Mapping) or not tm.get("abbreviation"):
            return None
        return {"abbr": str(tm.get("abbreviation")).lower(),
                "provider_id": tm.get("providerId"),
                "names": [str(tm[k]) for k in
                          ("name", "safeName", "alias") if tm.get(k)]}

    def period_of(type_tail: str) -> str:
        hits = [p for w, p in _PERIOD_WORDS if w in type_tail]
        per = hits[0] if len(hits) == 1 else "fg" if not hits else None
        if per is None:
            raise Refusal("period_ambiguous")
        said = [p for p, phrase in _US_PERIOD_TEXT.items() if phrase in dlow]
        if (per == "fg" and said) or (per != "fg" and said != [per]):
            raise Refusal("period_type_vs_text_mismatch")
        if per == "fg" and "overtime is included if played" not in dlow:
            raise Refusal("overtime_rule_unverified")
        if per != "fg" and "overtime" in dlow:
            raise Refusal("period_overtime_text_unexpected")
        return per

    # ------------------------------------------------------------- spread
    if v2 == "SPORTS_MARKET_TYPE_SPREAD":
        if prefix != "asc" or not t.endswith("_spread") or \
                "_team_" not in t:
            raise Refusal("spread_type_shape")
        per = period_of(t)
        team, opp = team_of(lg), team_of(sh)
        sp, ld, sd = _slug_point(suffix or ""), \
            _dec(lg.get("description")), _dec(sh.get("description"))
        if line is None or team is None or opp is None or \
                team["abbr"] == opp["abbr"]:
            raise Refusal("line_or_side_unparsed")
        if sp is None or ld is None or sd is None or \
                not (line == sp == ld == -sd):
            raise Refusal("line_carriers_disagree")
        if not _half(line):
            raise Refusal("whole_line_push_possible")
        if {team["abbr"], opp["abbr"]} != {away, home}:
            raise Refusal("side_team_not_in_event")
        want = "covers a %s%s " % ("+" if line > 0 else "-",
                                   _fmt(abs(line)))
        if want not in dlow or \
                not any(fold(n) and fold(n) in fold(desc.split(
                    " covers a ")[0]) for n in team["names"]):
            raise Refusal("settlement_text_vs_line_mismatch")
        return dict(base, kind="spread", period=per, line=line, team=team,
                    opp=opp, player=None, stat=None)
    # -------------------------------------------- totals and team totals
    is_tt = t in ("hockey_team_total_goals",) or (
        v2 == "SPORTS_MARKET_TYPE_TOTAL" and isinstance(lg.get("team"),
                                                        Mapping))
    if v2 == "SPORTS_MARKET_TYPE_TOTAL" or is_tt:
        if prefix != "tsc":
            raise Refusal("total_type_shape")
        per = period_of(t)
        sp = _slug_point(suffix or "")
        if line is None or sp is None or line != sp or line <= 0:
            raise Refusal("line_carriers_disagree")
        if not _half(line):
            raise Refusal("whole_line_push_possible")
        labels = [fold(lg.get("description")), fold(sh.get("description"))]
        if labels not in (["over", "under"], ["yes", "no"]):
            raise Refusal("orientation_unverified:labels")
        num = _fmt(line)
        if is_tt:
            team = team_of(lg)
            st = team_of(sh)
            if team is None or st is None or st["abbr"] != team["abbr"] \
                    or team["abbr"] not in (away, home):
                raise Refusal("team_total_side_unparsed")
            if (" scores over %s " % num) not in dlow or \
                    "combine for" in dlow:
                raise Refusal("settlement_text_vs_line_mismatch")
            if ("-tt-%s-" % team["abbr"]) not in ("-%s-" % (suffix or "")) \
                    and not re.search(r"(^|-)tt\w*-%s-" % re.escape(
                        team["abbr"]), suffix or ""):
                raise Refusal("team_total_slug_team_mismatch")
            return dict(base, kind="team_total", period=per, line=line,
                        team=team, opp=None, player=None, stat=None)
        if lg.get("team") or sh.get("team"):
            raise Refusal("total_has_team_side")
        if (" combine for over %s " % num) not in dlow:
            raise Refusal("settlement_text_vs_line_mismatch")
        if labels != ["over", "under"]:
            raise Refusal("orientation_unverified:labels")
        return dict(base, kind="total", period=per, line=line, team=None,
                    opp=None, player=None, stat=None)
    # --------------------------------------------------------------- props
    if v2 == "SPORTS_MARKET_TYPE_PROP":
        if t not in PROP_STATS:
            raise Refusal("prop_type_unsupported:%s" % t)
        stat = PROP_STATS[t][0]
        md = market.get("metadata")
        if prefix != "astatc" or not isinstance(md, Mapping) or \
                not md.get("playerName") or md.get("playerId") is None:
            raise Refusal("prop_player_unreadable")
        if [str(o) for o in outs] != ["Yes", "No"]:
            raise Refusal("orientation_unverified:labels")
        if line is None or line != line.to_integral_value() or line < 1:
            raise Refusal("prop_line_not_integer_threshold")
        n = int(line)
        if not (suffix or "").endswith("-gte%d" % n) or \
                str(md.get("lineLabel") or "") != "%d+" % n:
            raise Refusal("line_carriers_disagree")
        player = str(md["playerName"])
        if (" if %s records %d or more " % (fold(player), n)) not in \
                " " + fold(dlow.replace(player.lower(), fold(player))) + " " \
                and ("%s records %d or more" % (fold(player), n)) not in \
                fold(desc):
            raise Refusal("settlement_text_vs_line_mismatch")
        if "overtime is included if played" not in dlow:
            raise Refusal("overtime_rule_unverified")
        team = team_of(lg)
        return dict(base, kind="prop", period="fg",
                    line=D(n) - D("0.5"), team=team, opp=None,
                    player=player, stat=stat,
                    player_id=md.get("playerId"))
    raise Refusal("type_unsupported:%s" % (t or v2 or "none"))


def _fmt(v: D) -> str:
    """Line as the venues print it: 4.5, 215.5, 40.5 (no trailing zeros)."""
    s = format(v.normalize(), "f")
    return s if "." in s else s + ".0" if False else s


# ----------------------------------------------- settlement equivalence
def us_settlement(market: Mapping[str, Any]) -> Dict[str, Any]:
    """The clauses of the US settlement text that can move a fair."""
    d = " ".join(str(market.get("description") or "").lower().split())
    return {
        "overtime": "overtime is included if played" in d,
        "shootout_one_goal": "shootout will count as one goal" in d,
        "no_result": "last_fair_price" if
        "will settle to the last fair market price" in d else
        "fifty_fifty" if "50-50" in d else "unknown",
        "dnp": "last_fair_price" if (
            "must participate in the game" in d or
            "does not record any time on ice" in d) and
        "otherwise, the market will settle to the last fair market price"
        in d or "does not record any time on ice, the market will settle "
        "to the last fair market price" in d else "none",
    }


def intl_settlement(im: Mapping[str, Any]) -> Dict[str, Any]:
    d = " ".join(str(im.get("description") or "").lower().split())
    return {
        "overtime": "including any overtime" in d or
        "including all overtime periods" in d or
        "overtime is included if played" in d,
        "overtime_silent": "overtime" not in d,
        "shootout_one_goal": "one goal will be added to the winning team" in d,
        "no_result": "fifty_fifty" if "will resolve 50-50" in d else "unknown",
        "dnp": "resolves_no" if 'the market will resolve "no"' in d and
        ("inactive" in d or "does not take the court" in d) else "none",
        "period_only": "at halftime only" in d or
        "overtime is not included" in d,
    }


def settlement_equivalence(spec: Mapping[str, Any],
                           market: Mapping[str, Any],
                           im: Mapping[str, Any]) -> Dict[str, Any]:
    """{ok, why, notes, sides}: whether the international price is a valid
    fair for the US contract, and for which US sides.

    Quantified cases (p = price, q = probability of the contingency):
      no-result (postponed > 48h / cancelled): US settles at the LAST FAIR
        PRICE, international at 0.50. Both are value-neutral voids at
        different levels; the international price carries q*(0.50 - p) that
        the US contract does not. q for a scheduled NBA/NHL/NFL/CBB/CFB game
        is ~1e-3, so the bias is <= 0.05c at any p -- ACCEPTED, noted.
      player did not play: US settles at the last fair price (value kept);
        international resolves NO (value lost). The international YES is
        then q*p_us BELOW the US YES value, and its NO is q*(1-p_us) ABOVE
        the US NO value, with q ~ 3-10% for a listed NBA player. So the
        international price is a conservative (low) fair for US YES and an
        UNSAFE (high) fair for US NO: YES only, and only when the caller
        opts in; otherwise refused.
      overtime / shootout: must match exactly for a full-game line (a tie
        at the end of regulation is where a half-point total or spread is
        most often decided)."""
    us, it = us_settlement(market), intl_settlement(im)
    notes: List[str] = []
    kind, per = spec["kind"], spec["period"]
    if us["no_result"] == "unknown" or it["no_result"] == "unknown":
        return {"ok": False, "why": "settlement_no_result_rule_unverified"}
    if us["no_result"] != it["no_result"]:
        notes.append("no_result:us=%s,intl=%s(bias<=0.05c)" % (
            us["no_result"], it["no_result"]))
    if per == "fg":
        if not us["overtime"]:
            return {"ok": False, "why": "settlement_overtime_us_unverified"}
        if spec.get("sport") == "hockey":
            if not (us["shootout_one_goal"] and it["shootout_one_goal"]
                    and it["overtime"]):
                return {"ok": False,
                        "why": "settlement_shootout_rule_differs"}
        elif not it["overtime"]:
            # NBA spread/total international text is silent on overtime for
            # the full game ("win the game by N", "in this game"): the game
            # result includes overtime by definition, but only an explicit
            # contrary clause would differ. Silent -> accepted and noted;
            # a text that EXCLUDES overtime is refused.
            if not it["overtime_silent"] or it["period_only"]:
                return {"ok": False, "why": "settlement_overtime_differs"}
            notes.append("overtime:intl_text_silent(full game)")
    else:
        if us["overtime"] or it["overtime"]:
            return {"ok": False, "why": "settlement_period_overtime_differs"}
    sides: Tuple[str, ...] = ("YES", "NO")
    if kind == "prop":
        if us["dnp"] != "last_fair_price" or it["dnp"] != "resolves_no":
            return {"ok": False, "why": "settlement_dnp_rule_unverified"}
        notes.append("dnp:us=last_fair_price,intl=resolves_no"
                     "(intl YES is a low fair; intl NO is unsafe)")
        sides = ("YES",)
    elif us["dnp"] != "none" or it["dnp"] != "none":
        return {"ok": False, "why": "settlement_dnp_rule_unexpected"}
    return {"ok": True, "why": "ok", "notes": notes, "sides": sides}


# ----------------------------------------------------------------- resolve
def _intl_team(ev: Mapping[str, Any], us_team: Mapping[str, Any]
               ) -> Optional[Mapping[str, Any]]:
    """The international event team that IS this US team: same abbreviation
    AND (when both venues publish one) same data-provider id."""
    hits = []
    for tm in ev.get("teams") or []:
        if not isinstance(tm, Mapping):
            continue
        if str(tm.get("abbreviation") or "").lower() != us_team["abbr"]:
            continue
        a, b = tm.get("providerId"), us_team.get("provider_id")
        if a is not None and b is not None and str(a) != str(b):
            continue
        hits.append(tm)
    return hits[0] if len(hits) == 1 else None


def _labels(team: Mapping[str, Any]) -> set:
    """The names the international venue prints for a team (outcome label
    is the alias where one exists -- "Raiders" -- else the full name)."""
    return {fold(team.get(k)) for k in ("name", "alias") if team.get(k)}


def _mid(bid: Any, ask: Any) -> Optional[D]:
    b, a = _dec(bid), _dec(ask)
    if b is None or a is None or not (D(0) < b < a < D(1)):
        return None
    return (b + a) / 2


def us_long_mid(market: Mapping[str, Any]) -> Optional[D]:
    return _mid((market.get("bestBidQuote") or {}).get("value"),
                (market.get("bestAskQuote") or {}).get("value"))


def _ceil_words(line: D) -> str:
    return str(int(math.ceil(abs(line))))


def resolve(spec: Mapping[str, Any], market: Mapping[str, Any],
            intl_event: Any, *, periods: Iterable[str] = ("fg",),
            prop_yes_only: bool = False,
            require_price_check: bool = True) -> Dict[str, Any]:
    """Exactly one international token for the US long (YES) side, or raise
    Refusal. Returns {token, token_no, index, intl_slug, intl_type, line,
    sides, notes, price_gap, tick}.

    `intl_event` is the gamma event whose slug equals the US event slug
    (gamma `/events?slug=<league>-<away>-<home>-<date>`)."""
    kind, per = spec["kind"], spec["period"]
    if kind not in ("spread", "total", "team_total", "prop"):
        raise Refusal("kind_not_resolved_here:%s" % kind)
    if per not in tuple(periods):
        raise Refusal("period_not_enabled:%s" % per)
    ev = intl_event[0] if isinstance(intl_event, list) and \
        len(intl_event) == 1 else intl_event
    if not isinstance(ev, Mapping) or not ev.get("markets"):
        raise Refusal("no_intl_event")
    if str(ev.get("slug") or "") != spec["event"] or ev.get("closed"):
        raise Refusal("intl_event_mismatch_or_closed")
    if ev.get("usId") not in (None, "", spec["event"]):
        raise Refusal("intl_event_us_id_mismatch")
    st = _ts(ev.get("startTime"))
    if spec.get("start") is None or st is None or \
            abs(st - spec["start"]) > START_TOL_S:
        raise Refusal("start_time_mismatch")
    teams = [t for t in ev.get("teams") or [] if isinstance(t, Mapping)]
    if len(teams) != 2 or {str(t.get("abbreviation") or "").lower()
                           for t in teams} != {spec["away"], spec["home"]}:
        raise Refusal("intl_event_teams_mismatch")
    itype = PROP_STATS_BY_STAT.get(spec["stat"]) if kind == "prop" \
        else _INTL_TYPE.get((kind, per))
    if not itype:
        raise Refusal("no_intl_family:%s/%s" % (kind, per))
    fam = [m for m in ev["markets"] if isinstance(m, Mapping) and
           str(m.get("sportsMarketType") or "") == itype]
    if not fam:
        raise Refusal("no_intl_family_listed")
    want = abs(spec["line"])
    it_team = None
    if kind in ("spread", "team_total"):
        it_team = _intl_team(ev, spec["team"])
        if it_team is None:
            raise Refusal("team_identity_unverified")
    cands = []
    for m in fam:
        ln = _dec(m.get("line"))
        if ln is None or abs(ln) != want:
            continue
        cands.append(m)
    if kind == "prop":
        pk = player_key(spec["player"])
        same_stat_players = {player_key(str(m.get("question") or "")
                                        .split(":")[0]) for m in fam}
        # ambiguity: two listed players whose keys collide on surname+initial
        sur = pk.split()[-1] if pk else ""
        close = {k for k in same_stat_players if k.split()[-1:] == [sur]
                 and k[:1] == pk[:1]}
        if len(close) > 1:
            raise Refusal("player_name_ambiguous")
        cands = [m for m in cands if player_key(
            str(m.get("question") or "").split(":")[0]) == pk]
    elif kind == "team_total":
        cands = [m for m in cands if re.search(
            r"-team-total-%s-\d+pt\d+$" % re.escape(spec["team"]["abbr"]),
            str(m.get("slug") or ""))]
    elif kind == "spread":
        # the favourite (international outcome[0], negative line) is the US
        # long team when the US line is negative, else the US short team
        fav = spec["team"] if spec["line"] < 0 else spec["opp"]
        fav_it = _intl_team(ev, fav)
        if fav_it is None:
            raise Refusal("team_identity_unverified")
        side_word = str(fav_it.get("ordering") or "").lower()
        if side_word not in ("home", "away") or \
                fav["abbr"] != spec[side_word]:
            raise Refusal("home_away_unverified")
        cands = [m for m in cands if re.search(
            r"-spread-%s-\d+pt\d+$" % side_word, str(m.get("slug") or ""))]
    if not cands:
        raise Refusal("no_exact_line")
    if len(cands) != 1:
        raise Refusal("intl_market_not_unique")
    m = cands[0]
    if m.get("closed") or m.get("acceptingOrders") is False or \
            m.get("enableOrderBook") is False or m.get("active") is False:
        raise Refusal("intl_market_closed")
    outs, toks = _json_list(m.get("outcomes")), \
        _json_list(m.get("clobTokenIds"))
    if not outs or not toks or len(outs) != 2 or len(toks) != 2 or \
            str(toks[0]) == str(toks[1]):
        raise Refusal("intl_tokens_unreadable")
    ms = _ts(m.get("gameStartTime"))
    if ms is None or abs(ms - spec["start"]) > START_TOL_S:
        raise Refusal("start_time_mismatch")
    idesc = " ".join(str(m.get("description") or "").split())
    q = str(m.get("question") or "")
    n = _ceil_words(spec["line"])
    # ---- orientation by labels and by the international settlement text
    if kind == "spread":
        ln = _dec(m.get("line"))
        fav_name = str(outs[0])
        dog = spec["opp"] if spec["line"] < 0 else spec["team"]
        dog_it = _intl_team(ev, dog)
        if ln is None or ln >= 0 or dog_it is None or \
                fold(fav_name) not in _labels(fav_it) or \
                fold(fav_name) in _labels(dog_it):
            raise Refusal("orientation_unverified:favourite")
        if fold(outs[1]) not in _labels(dog_it) or \
                fold(outs[1]) in _labels(fav_it):
            raise Refusal("orientation_unverified:underdog")
        ok_txt = re.search(
            r'resolve to "%s" if (?:the )?%s (?:wins? the game by|'
            r'(?:are|is) winning by|outscores?[^.]*? by) %s or more' % (
                re.escape(fav_name), re.escape(fav_name), n), idesc)
        if not ok_txt or "(-%s)" % _fmt(want) not in q:
            raise Refusal("intl_settlement_text_vs_line_mismatch")
        index = 0 if spec["line"] < 0 else 1
    elif kind in ("total", "team_total"):
        if [str(o) for o in outs] != ["Over", "Under"]:
            raise Refusal("orientation_unverified:labels")
        if ("O/U %s" % _fmt(want)) not in q or \
                not re.search(r'resolve to "Over" if [^.]*? %s or more' % n,
                              idesc):
            raise Refusal("intl_settlement_text_vs_line_mismatch")
        if kind == "team_total":
            tag = {"fg": " Team Total:", "1h": " 1H Team Total:",
                   "2h": " 2H Team Total:"}.get(per)
            nm = q.split(tag)[0] if tag and tag in q else ""
            other = [t for t in teams if t is not it_team]
            if not nm or fold(nm) not in _labels(it_team) or \
                    len(other) != 1 or fold(nm) in _labels(other[0]) or \
                    not re.search(r"if (?:the )?%s scores? %s or more" % (
                        re.escape(nm), n), idesc) \
                    or \
                    "combine" in idesc.split('resolve to "Over"')[1][:120]:
                raise Refusal("orientation_unverified:team")
        elif "combine" not in idesc:
            raise Refusal("intl_settlement_text_vs_line_mismatch")
        index = 0
    else:
        if [str(o) for o in outs] != ["Yes", "No"]:
            raise Refusal("orientation_unverified:labels")
        if ("O/U %s" % _fmt(want)) not in q or not re.search(
                r'resolve to "Yes" if .{1,60}? more than %s ' %
                re.escape(_fmt(want)), idesc):
            raise Refusal("intl_settlement_text_vs_line_mismatch")
        index = 0
    if per != "fg" and not any(w in idesc.lower() for w in
                               _INTL_PERIOD_TEXT[per]):
        raise Refusal("intl_period_text_unverified")
    if per == "fg" and any(w in idesc.lower() for ws in
                           _INTL_PERIOD_TEXT.values() for w in ws):
        raise Refusal("intl_period_text_unexpected")
    eq = settlement_equivalence(spec, market, m)
    if not eq["ok"]:
        raise Refusal(eq["why"])
    sides = tuple(eq["sides"])
    if kind == "prop" and not prop_yes_only:
        raise Refusal("prop_dnp_void_vs_no")
    # ---- orientation by price (both venues' own mids for the US long side)
    um = us_long_mid(market)
    im0 = _mid(m.get("bestBid"), m.get("bestAsk"))
    im = None if im0 is None else (im0 if index == 0 else 1 - im0)
    gap = None if um is None or im is None else abs(um - im)
    if gap is None:
        if require_price_check:
            raise Refusal("orientation_unverified:no_two_sided_price")
    else:
        if gap > PRICE_SANITY_TOL:
            # is it explained by the reversed mapping? then it IS reversed
            rev = abs(um - (1 - im))
            raise Refusal("orientation_price_reversed" if
                          rev <= PRICE_SANITY_TOL else "price_sanity_failed")
    return {"token": str(toks[index]), "token_no": str(toks[1 - index]),
            "index": index, "intl_slug": str(m.get("slug") or ""),
            "intl_type": itype, "line": str(spec["line"]), "sides": sides,
            "notes": eq["notes"], "price_gap": None if gap is None
            else str(gap), "intl_tick": m.get("orderPriceMinTickSize"),
            "line_kind": (m.get("marketMetadata") or {}).get("line_kind")
            if isinstance(m.get("marketMetadata"), Mapping) else None}


_INTL_PERIOD_TEXT = {
    "1h": ("in the first half", "at halftime"),
    "2h": ("in the second half",),
    "q1": ("in the first quarter",), "q2": ("in the second quarter",),
    "q3": ("in the third quarter",), "q4": ("in the fourth quarter",),
    "p1": ("in the first period",), "p2": ("in the second period",),
    "p3": ("in the third period",)}
PROP_STATS_BY_STAT = {v[0]: v[1] for v in PROP_STATS.values()}


def resolve_market(gamma_get: Callable[[str], Any], market: Any, *,
                   periods: Iterable[str] = ("fg",),
                   prop_yes_only: bool = False,
                   require_price_check: bool = True
                   ) -> Tuple[Optional[Dict[str, Any]], str]:
    """(resolution, "ok") or (None, counted reason). Never raises."""
    try:
        spec = classify(market)
        if spec["kind"] == "moneyline":
            return None, "moneyline_uses_existing_resolver"
        ev = gamma_get("/events?slug=%s" % spec["event"])
        res = resolve(spec, market, ev, periods=periods,
                      prop_yes_only=prop_yes_only,
                      require_price_check=require_price_check)
        res["spec"] = {k: (str(v) if isinstance(v, D) else v)
                       for k, v in spec.items()}
        return res, "ok"
    except Refusal as r:
        return None, r.why
    except Exception as exc:                             # noqa: BLE001
        return None, "resolve_error:%s" % type(exc).__name__


def kind_of(market: Any) -> str:
    """'moneyline' | 'spread' | 'total' | 'team_total' | 'prop' | 'other'
    from the venue's type fields only (cheap; no verification)."""
    if not isinstance(market, Mapping):
        return "other"
    v2 = str(market.get("sportsMarketTypeV2") or "").strip().upper()
    t = str(market.get("sportsMarketType") or "").strip().lower()
    if v2 == "SPORTS_MARKET_TYPE_SPREAD":
        return "spread"
    if v2 == "SPORTS_MARKET_TYPE_TOTAL" or t == "hockey_team_total_goals":
        sides = [x for x in market.get("marketSides") or []
                 if isinstance(x, Mapping) and x.get("long") is True]
        return "team_total" if t == "hockey_team_total_goals" or (
            sides and isinstance(sides[0].get("team"), Mapping)) else "total"
    if v2 == "SPORTS_MARKET_TYPE_PROP":
        return "prop" if t in PROP_STATS else "other"
    if v2 == "SPORTS_MARKET_TYPE_MONEYLINE":
        return "moneyline"
    return "other"


def event_key(slug: Any) -> Optional[str]:
    """The game a US market slug belongs to (`nba-bos-sa-2026-11-29`),
    whatever its family prefix; None when the slug has no game shape."""
    m = _SLUG.match(str(slug or ""))
    if not m:
        return None
    return "-".join(m.groups()[1:5])


# ------------------------------------------- RACKET LINES (tennis / TT)
#: dev/sports-candidate-breadth (8 Dec). Real PMUS slug shapes recorded on
#: the 28 Nov rewards page (data/pmus_crypto_rewards_20261129/
#: rewards_page_programmes_20261128.json), counts that day:
#:   tsc-setkameua-chaboh-rodole-2026-11-28-st-3pt5      (208) total sets
#:   tsc-setkameua-melval-rezrom-2026-11-28-dh2-st-4pt5  (4)   same, game 2
#:   astatc-setkamemd-ciumir-melvla-2026-11-28-sw1       (308) set N winner
#: and earlier astatc-atp-alezve-lucdar-2026-09-07-es-3-0 (exact score).
#: No tennis/TT `asc-` (game/set handicap) or total-games slug is recorded
#: anywhere in the repository, so those shapes are refused
#: (racket_shape_unverified) rather than guessed; so is exact score.
RACKET_LEAGUE_RE = re.compile(
    r"^(atp|wta|atpdb|wtadb|utr|wtt|itfme|itfwo|setka[a-z]+)$")
_RACKET_SLUG = re.compile(
    r"^(tsc|asc|astatc)-([a-z0-9]+)-([a-z0-9]+)-([a-z0-9]+)-"
    r"(\d{4}-\d{2}-\d{2})(?:-(dh\d+))?-(.+)$")


def racket_spec(slug: Any) -> Dict[str, Any]:
    """Spec of a tennis / table-tennis line market from its slug, or raise
    Refusal: {kind: total_sets | set_winner, league, sibling (the match's
    aec- moneyline slug, which carries the participants), line (total
    sets: the over/under point) | set (1..)}."""
    m = _RACKET_SLUG.match(str(slug or ""))
    if not m:
        raise Refusal("racket_slug_unparsed")
    prefix, league, away, home, date, dh, suffix = m.groups()
    if not RACKET_LEAGUE_RE.match(league):
        raise Refusal("racket_league_unsupported")
    sib = "-".join(["aec", league, away, home, date] + ([dh] if dh else []))
    base = {"slug": str(slug), "league": league, "sibling": sib}
    st = re.fullmatch(r"st-(\d+)pt5", suffix)
    if prefix == "tsc" and st:
        return dict(base, kind="total_sets",
                    line=D(st.group(1)) + D("0.5"))
    sw = re.fullmatch(r"sw([1-7])", suffix)
    if prefix == "astatc" and sw:
        return dict(base, kind="set_winner", set=int(sw.group(1)))
    raise Refusal("racket_shape_unverified")


def is_racket_line(slug: Any) -> bool:
    try:
        racket_spec(slug)
        return True
    except Refusal:
        return False
