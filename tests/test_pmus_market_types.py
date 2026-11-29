"""Strict classification + cross-venue resolution of spreads, totals, team
totals and player props (src/pmus_market_types.py), on payloads CAPTURED
from both venues' public endpoints on 29 Nov 2026
(tests/fixtures/market_types_20261129.json: US `/v1/events/slug/<event>`
markets and the international gamma `/events?slug=<event>` event, trimmed
to the fields the module reads). Every refusal is a mutation of a payload
that resolves."""
import copy
import json
import pathlib
from decimal import Decimal as D

import pytest

from src import pmus_market_types as MT

FX = json.loads((pathlib.Path(__file__).parent / "fixtures" /
                 "market_types_20261129.json").read_text())
NBA, NFL, NHL, CBB = ("nba-lal-mem-2026-11-29", "nfl-nyg-ind-2026-11-29",
                      "nhl-sj-col-2026-11-28", "cbb-loymry-ucsd-2026-11-28")
ALL = ("fg", "1h")


def us(ev, slug):
    return copy.deepcopy(next(m for m in FX[ev]["us"] if m["slug"] == slug))


def intl(ev):
    return copy.deepcopy(FX[ev]["intl"])


def imkt(ie, slug):
    return next(m for m in ie[0]["markets"] if m["slug"] == slug)


def res(ev, slug, m=None, ie=None, **kw):
    kw.setdefault("periods", ALL)
    kw.setdefault("prop_yes_only", True)
    m = us(ev, slug) if m is None else m
    return MT.resolve_market(lambda path: intl(ev) if ie is None else ie,
                             m, **kw)


# ------------------------------------------------------------- classify
def test_classify_reads_structured_fields():
    s = MT.classify(us(NBA, "asc-nba-lal-mem-2026-11-29-pos-3pt5"))
    assert (s["kind"], s["period"], s["line"], s["event"]) == (
        "spread", "fg", D("3.5"), NBA)
    assert s["team"]["abbr"] == "lal" and s["opp"]["abbr"] == "mem"
    t = MT.classify(us(NBA, "tsc-nba-lal-mem-2026-11-29-201pt5"))
    assert (t["kind"], t["line"], t["team"]) == ("total", D("201.5"), None)
    tt = MT.classify(us(NFL, "tsc-nfl-nyg-ind-2026-11-29-tt-nyg-13pt5"))
    assert (tt["kind"], tt["team"]["abbr"]) == ("team_total", "nyg")
    p = MT.classify(us(NBA, "astatc-nba-lal-mem-2026-11-29-pts-ausrea-gte20"))
    assert (p["kind"], p["stat"], p["player"], p["line"]) == (
        "prop", "points", "Austin Reaves", D("19.5"))
    h = MT.classify(us(NFL, "asc-nfl-nyg-ind-2026-11-29-1h-neg-1pt5"))
    assert (h["kind"], h["period"]) == ("spread", "1h")
    assert MT.classify(us(NBA, "aec-nba-lal-mem-2026-11-29"))["kind"] == \
        "moneyline"


def test_kind_is_structural_not_the_type_name():
    """`football_team_full_game_total` is a GAME total (no team on its
    sides); `football_team_points_full_game_total` is a TEAM total."""
    assert MT.kind_of(us(NFL, "tsc-nfl-nyg-ind-2026-11-29-total-26pt5")) == \
        "total"
    assert MT.kind_of(us(NFL, "tsc-nfl-nyg-ind-2026-11-29-tt-nyg-13pt5")) == \
        "team_total"
    assert MT.kind_of(us(NHL, "tsc-nhl-sj-col-2026-11-28-tt-col-2pt5")) == \
        "team_total"            # venue labels it PROP; structure decides


@pytest.mark.parametrize("mutate,why", [
    (lambda m: m.update(line=4.5), "line_carriers_disagree"),
    (lambda m: m["marketSides"][0].update(description="+4.50"),
     "outcomes_vs_sides_mismatch"),
    (lambda m: m.update(line=3.0, slug="asc-nba-lal-mem-2026-11-29-pos-3pt0",
                        outcomes='["+3.00","-3.00"]'),
     "side_identifier_mismatch"),
    (lambda m: m.update(description=m["description"].replace(
        "Overtime is included if played. ", "")), "overtime_rule_unverified"),
    (lambda m: m.update(description=m["description"].replace(
        "+3.5 point", "+4.5 point")), "settlement_text_vs_line_mismatch"),
    (lambda m: m.update(description="Resolves per venue discretion."),
     "settlement_text_unrecognised"),
    (lambda m: m["marketSides"][0].update(long=False), "sides_unreadable"),
])
def test_classify_refuses_any_disagreement(mutate, why):
    m = us(NBA, "asc-nba-lal-mem-2026-11-29-pos-3pt5")
    mutate(m)
    with pytest.raises(MT.Refusal) as e:
        MT.classify(m)
    assert e.value.why == why


def test_whole_number_line_is_refused_push_possible():
    m = us(NBA, "tsc-nba-lal-mem-2026-11-29-201pt5")
    m.update(line=201, slug="tsc-nba-lal-mem-2026-11-29-201pt0",
             description=m["description"].replace("201.5", "201"))
    for sd in m["marketSides"]:
        sd["identifier"] = m["slug"]
    with pytest.raises(MT.Refusal) as e:
        MT.classify(m)
    assert e.value.why == "whole_line_push_possible"


# -------------------------------------------------------------- resolve
@pytest.mark.parametrize("ev,slug,want,index", [
    (NBA, "asc-nba-lal-mem-2026-11-29-pos-3pt5",
     "nba-lal-mem-2026-11-29-spread-home-3pt5", 1),
    (NBA, "asc-nba-lal-mem-2026-11-29-neg-1pt5",
     "nba-lal-mem-2026-11-29-spread-away-1pt5", 0),
    (NBA, "tsc-nba-lal-mem-2026-11-29-201pt5",
     "nba-lal-mem-2026-11-29-total-201pt5", 0),
    (NBA, "astatc-nba-lal-mem-2026-11-29-pts-ausrea-gte20",
     "nba-lal-mem-2026-11-29-points-austin-reaves-19pt5", 0),
    (NBA, "astatc-nba-lal-mem-2026-11-29-ast-lukdon-gte10",
     "nba-lal-mem-2026-11-29-assists-luka-doncic-9pt5", 0),
    (NFL, "asc-nfl-nyg-ind-2026-11-29-pos-16pt5",
     "nfl-nyg-ind-2026-11-29-spread-home-16pt5", 1),
    (NFL, "tsc-nfl-nyg-ind-2026-11-29-total-26pt5",
     "nfl-nyg-ind-2026-11-29-total-26pt5", 0),
    (NFL, "tsc-nfl-nyg-ind-2026-11-29-tt-nyg-13pt5",
     "nfl-nyg-ind-2026-11-29-team-total-nyg-13pt5", 0),
    (NFL, "asc-nfl-nyg-ind-2026-11-29-1h-pos-10pt5",
     "nfl-nyg-ind-2026-11-29-1h-spread-home-10pt5", 1),
    (NFL, "tsc-nfl-nyg-ind-2026-11-29-1h-16pt5",
     "nfl-nyg-ind-2026-11-29-1h-total-16pt5", 0),
    (NHL, "asc-nhl-sj-col-2026-11-28-pos-3pt5",
     "nhl-sj-col-2026-11-28-spread-home-3pt5", 1),
    (NHL, "tsc-nhl-sj-col-2026-11-28-5pt5",
     "nhl-sj-col-2026-11-28-total-5pt5", 0),
    (CBB, "asc-cbb-loymry-ucsd-2026-11-28-pos-9pt5",
     "cbb-loymry-ucsd-2026-11-28-spread-home-9pt5", 1),
    (CBB, "tsc-cbb-loymry-ucsd-2026-11-28-133pt5",
     "cbb-loymry-ucsd-2026-11-28-total-133pt5", 0),
])
def test_exact_match_resolves_to_one_token_with_orientation(ev, slug, want,
                                                            index):
    r, why = res(ev, slug)
    assert why == "ok", why
    im = imkt(intl(ev), want)
    toks = json.loads(im["clobTokenIds"])
    assert (r["intl_slug"], r["index"]) == (want, index)
    assert r["token"] == toks[index] and r["token_no"] == toks[1 - index]
    assert D(r["price_gap"]) <= MT.PRICE_SANITY_TOL


def test_underdog_side_maps_to_the_second_token_not_the_first():
    """US long = LAL +3.5; international outcome[0] = Grizzlies (-3.5).
    The US YES token is the international SECOND token (Lakers)."""
    r, _ = res(NBA, "asc-nba-lal-mem-2026-11-29-pos-3pt5")
    im = imkt(intl(NBA), r["intl_slug"])
    assert json.loads(im["outcomes"])[r["index"]] == "Lakers"


def test_default_periods_are_full_game_only():
    r, why = res(NFL, "asc-nfl-nyg-ind-2026-11-29-1h-pos-10pt5",
                 periods=("fg",))
    assert r is None and why == "period_not_enabled:1h"


def test_no_exact_line_is_refused_never_interpolated():
    """US +20.5 exists; internationally only neighbours do."""
    r, why = res(NBA, "asc-nba-lal-mem-2026-11-29-pos-20pt5")
    assert r is None and why == "no_exact_line"
    # move the international twin half a point away: refused, not shifted
    ie = intl(NBA)
    m = imkt(ie, "nba-lal-mem-2026-11-29-total-201pt5")
    m["line"] = 202.5
    r, why = res(NBA, "tsc-nba-lal-mem-2026-11-29-201pt5", ie=ie)
    assert r is None and why == "no_exact_line"


def _mut(ev, islug, fn):
    ie = intl(ev)
    fn(imkt(ie, islug), ie[0])
    return ie


SP_US, SP_IN = ("asc-nba-lal-mem-2026-11-29-neg-1pt5",
                "nba-lal-mem-2026-11-29-spread-away-1pt5")
TO_US, TO_IN = ("tsc-nba-lal-mem-2026-11-29-201pt5",
                "nba-lal-mem-2026-11-29-total-201pt5")
PR_US, PR_IN = ("astatc-nba-lal-mem-2026-11-29-pts-ausrea-gte20",
                "nba-lal-mem-2026-11-29-points-austin-reaves-19pt5")


@pytest.mark.parametrize("us_slug,in_slug,fn,why", [
    # reversed outcome list: labels no longer name the favourite first
    (SP_US, SP_IN, lambda m, e: m.update(outcomes=json.dumps(
        list(reversed(json.loads(m["outcomes"]))))),
     "orientation_unverified:favourite"),
    # labels right, prices say the mapping is reversed
    (SP_US, SP_IN, lambda m, e: m.update(
        bestBid=round(1 - m["bestAsk"], 3), bestAsk=round(1 - m["bestBid"], 3))
     if abs(m["bestBid"] + m["bestAsk"] - 1) > 0.3 else m.update(
        bestBid=0.05, bestAsk=0.07), None),
    (SP_US, SP_IN, lambda m, e: m.update(bestBid=None),
     "orientation_unverified:no_two_sided_price"),
    (SP_US, SP_IN, lambda m, e: m.update(closed=True), "intl_market_closed"),
    (SP_US, SP_IN, lambda m, e: m.update(acceptingOrders=False),
     "intl_market_closed"),
    (SP_US, SP_IN, lambda m, e: m.update(description=m["description"].replace(
        "by 2 or more", "by 3 or more")),
     "intl_settlement_text_vs_line_mismatch"),
    (SP_US, SP_IN, lambda m, e: m.update(
        gameStartTime="2026-11-30 20:30:00+00"), "start_time_mismatch"),
    (SP_US, SP_IN, lambda m, e: e.update(usId="nba-lal-mem-2026-11-30"),
     "intl_event_us_id_mismatch"),
    (SP_US, SP_IN, lambda m, e: e["teams"][0].update(providerId=999999),
     "team_identity_unverified"),
    (SP_US, SP_IN, lambda m, e: e.update(closed=True),
     "intl_event_mismatch_or_closed"),
    (TO_US, TO_IN, lambda m, e: m.update(outcomes='["Under", "Over"]'),
     "orientation_unverified:labels"),
    (TO_US, TO_IN, lambda m, e: m.update(description=m["description"].replace(
        "will resolve 50-50", "will be cancelled")),
     "settlement_no_result_rule_unverified"),
    (TO_US, TO_IN, lambda m, e: m.update(description=m["description"] +
     " Only points scored in regulation count; overtime is not included."),
     "settlement_overtime_differs"),
    (TO_US, TO_IN, lambda m, e: m.update(sportsMarketType="first_half_totals"),
     "no_exact_line"),
    (PR_US, PR_IN, lambda m, e: m.update(question="Austin Reeves: Points "
                                         "O/U 19.5"), "no_exact_line"),
    (PR_US, PR_IN, lambda m, e: m.update(description=m["description"].replace(
        'the market will resolve "No"', "the market will resolve 50-50")),
     "settlement_dnp_rule_unverified"),
])
def test_resolution_refuses_on_any_mismatch(us_slug, in_slug, fn, why):
    ie = _mut(NBA, in_slug, fn)
    r, got = res(NBA, us_slug, ie=ie)
    assert r is None
    if why is None:
        assert got in ("orientation_price_reversed", "price_sanity_failed")
    else:
        assert got == why


def test_price_reversed_mapping_is_named():
    ie = intl(NFL)
    m = imkt(ie, "nfl-nyg-ind-2026-11-29-spread-home-16pt5")
    b, a = m["bestBid"], m["bestAsk"]
    assert abs((a + b) / 2 - 0.5) > 0.2          # a lopsided line
    m.update(bestBid=round(1 - a, 3), bestAsk=round(1 - b, 3))
    r, why = res(NFL, "asc-nfl-nyg-ind-2026-11-29-pos-16pt5", ie=ie)
    assert r is None and why == "orientation_price_reversed"


def test_duplicate_international_twin_is_not_unique():
    ie = intl(NBA)
    ie[0]["markets"].append(copy.deepcopy(imkt(ie, TO_IN)))
    r, why = res(NBA, TO_US, ie=ie)
    assert r is None and why == "intl_market_not_unique"


def test_player_name_ambiguity_refuses():
    """A second listed player with the same surname and initial (Jalen /
    Jaylin Williams): nobody of that surname+initial is resolved."""
    ie = intl(NBA)
    twin = copy.deepcopy(imkt(ie, PR_IN))
    twin.update(question="Alex Reaves: Points O/U 12.5", line=12.5,
                slug="nba-lal-mem-2026-11-29-points-alex-reaves-12pt5")
    ie[0]["markets"].append(twin)
    r, why = res(NBA, PR_US, ie=ie)
    assert r is None and why == "player_name_ambiguous"


def test_player_key_normalises_accents_initials_and_suffixes():
    assert MT.player_key("Luka Dončić") == MT.player_key("Luka Doncic")
    assert MT.player_key("P.J. Washington") == MT.player_key("PJ Washington")
    assert MT.player_key("Jaren Jackson Jr.") == MT.player_key(
        "Jaren Jackson")
    assert MT.player_key("Jalen Williams") != MT.player_key("Jaylin Williams")


# ------------------------------------------------- settlement equivalence
def test_props_are_refused_by_default_void_vs_no():
    """US: player does not play -> settles at the last fair price.
    International: -> resolves No. Refused unless the caller opts into the
    YES side only."""
    r, why = res(NBA, PR_US, prop_yes_only=False)
    assert r is None and why == "prop_dnp_void_vs_no"
    r, why = res(NBA, PR_US, prop_yes_only=True)
    assert why == "ok" and r["sides"] == ("YES",)
    assert any(n.startswith("dnp:") for n in r["notes"])


def test_spreads_and_totals_price_both_sides_and_note_the_no_result_rule():
    r, _ = res(NBA, TO_US)
    assert r["sides"] == ("YES", "NO")
    assert any(n.startswith("no_result:us=last_fair_price,intl=fifty_fifty")
               for n in r["notes"])


def test_hockey_needs_the_shootout_rule_on_both_venues():
    r, why = res(NHL, "tsc-nhl-sj-col-2026-11-28-5pt5")
    assert why == "ok"
    ie = _mut(NHL, "nhl-sj-col-2026-11-28-total-5pt5",
              lambda m, e: m.update(description=m["description"].replace(
                  "one goal will be added to the winning team", "x")))
    r, why = res(NHL, "tsc-nhl-sj-col-2026-11-28-5pt5", ie=ie)
    assert r is None and why == "settlement_shootout_rule_differs"


def test_unsupported_families_are_counted_refusals():
    r, why = res(NFL, "asc-nfl-nyg-ind-2026-11-29-2h-pos-14pt5")
    assert r is None and why == "period_overtime_text_unexpected"
    r, why = res(NHL, "tsc-nhl-sj-col-2026-11-28-tt-col-2pt5")
    assert r is None and why == "no_intl_family_listed"
    r, why = res(NBA, "aec-nba-lal-mem-2026-11-29")
    assert r is None and why == "moneyline_uses_existing_resolver"
    assert res(NBA, "x", m={"slug": "junk"})[1] == "slug_unparsed"
    assert res(NBA, "x", m=None if False else 7)[1] == "not_a_market"


def test_resolver_never_raises_and_no_event_refuses():
    m = us(NBA, TO_US)
    assert MT.resolve_market(lambda p: [], m)[1] == "no_intl_event"

    def boom(path):
        raise OSError("down")
    assert MT.resolve_market(boom, m)[1] == "resolve_error:OSError"


def test_event_key():
    assert MT.event_key("asc-nba-lal-mem-2026-11-29-pos-3pt5") == NBA
    assert MT.event_key("aec-nba-lal-mem-2026-11-29") == NBA
    assert MT.event_key("aec-x") is None
