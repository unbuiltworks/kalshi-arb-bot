"""Soccer integration (pmus_soccer_integration; engine + guard wiring under
PMUS_RN1_SOCCER, default off): three-way guard, settlement basis, one leg
per market, verified code tables, name / kick-off matching."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_soccer_integration as SI
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as XV

NOW = 1_000_000.0


def leg(bid, ask, age=1.0):
    return {"bid": bid, "ask": ask, "t": NOW - age}


def g3(legs, **kw):
    return SI.three_way_guard(legs, now=NOW, **kw)


# ------------------------------------------------------- three-way guard
def test_guard_passes_a_tight_fresh_consistent_match():
    v = g3([leg("0.49", "0.50"), leg("0.26", "0.27"), leg("0.24", "0.25")])
    assert v["ok"] and v["why"] == "ok" and v["sum"] == D("1.005")


@pytest.mark.parametrize("mids", [
    # recorded 28 Nov: swe2-nor-lbk |sum-1| 0.48, ecu1-uni-ind 0.27
    ("0.705", "0.26", "0.515"), ("0.545", "0.255", "0.47"),
    ("0.40", "0.30", "0.25"),          # 0.95: outside 0.04
])
def test_guard_refuses_every_recorded_sum_break(mids):
    legs = [{"mid": m, "t": NOW - 1} for m in mids]
    v = g3(legs)
    assert not v["ok"] and v["why"] == "sum_inconsistent"
    assert v["dev"] > D("0.04")


def test_guard_boundary_is_inclusive_at_tolerance():
    ok = g3([{"mid": "0.50", "t": NOW}, {"mid": "0.27", "t": NOW},
             {"mid": "0.27", "t": NOW}])
    assert ok["ok"] and ok["dev"] == D("0.04")
    bad = g3([{"mid": "0.50", "t": NOW}, {"mid": "0.27", "t": NOW},
              {"mid": "0.275", "t": NOW}])
    assert not bad["ok"]


def test_guard_refuses_a_stale_leg_even_when_the_sum_is_fine():
    legs = [leg("0.49", "0.50"), leg("0.26", "0.27", age=21.0),
            leg("0.24", "0.25")]
    assert g3(legs)["why"] == "leg_stale"
    assert g3(legs, max_age_s=30.0)["ok"]
    # unknown age and a reading from the future are stale too
    assert g3([leg("0.49", "0.50"), {"bid": "0.26", "ask": "0.27"},
               leg("0.24", "0.25")])["why"] == "leg_stale"
    assert g3([leg("0.49", "0.50"), leg("0.26", "0.27", age=-5.0),
               leg("0.24", "0.25")])["why"] == "leg_stale"


def test_guard_refuses_wide_legs_whose_errors_cancel():
    # as recorded 28 Nov 18:29:35Z on bel1-cer-yrm (cer 0.55/0.72, draw
    # 0.20/0.38, third leg from an older sample): wide books whose mids
    # sum to 0.975 and pass the sum check alone
    legs = [leg("0.55", "0.72"), leg("0.20", "0.38"), leg("0.01", "0.09")]
    v = g3(legs)
    assert not v["ok"] and v["why"] == "leg_wide"
    assert g3(legs, max_spread="0.20")["ok"]      # only the cap refuses it


def test_guard_refuses_missing_crossed_and_out_of_range_legs():
    good = [leg("0.49", "0.50"), leg("0.26", "0.27"), leg("0.24", "0.25")]
    assert g3(good[:2])["why"] == "leg_missing"
    assert g3([good[0], None, good[2]])["why"] == "leg_missing"
    assert g3([good[0], {"bid": None, "ask": "0.3", "t": NOW},
               good[2]])["why"] == "leg_missing"
    assert g3([good[0], leg("0.27", "0.27"), good[2]])["why"] == \
        "leg_crossed"
    assert g3([good[0], {"mid": "1.0", "t": NOW}, good[2]])["why"] == \
        "leg_out_of_range"
    assert g3([good[0], {"mid": "nan", "t": NOW}, good[2]])["why"] == \
        "leg_missing"
    assert g3(good, tol="-1")["why"] == "guard_misconfigured"
    assert g3(good, max_spread="0")["why"] == "guard_misconfigured"


def test_break_hold_keeps_the_refusal_after_the_last_failure():
    h = SI.BreakHold(hold_s=30)
    assert h.update("m", True, 0.0)               # never failed
    assert not h.update("m", False, 10.0)
    assert not h.update("m", True, 20.0)          # 10 s after the break
    assert not h.update("m", False, 25.0)         # a second break restarts
    assert not h.update("m", True, 54.9)
    assert h.update("m", True, 55.0)
    assert h.update("other", True, 26.0)          # per match
    assert h.held("m", 30.0) and not h.held("m", 60.0)


# ------------------------------------------------------ settlement basis
US_TEXT = (
    "This market will settle to the winner at the end of 90 minutes plus "
    "stoppage time in the Arsenal FC vs Manchester City FC Premier League "
    "match scheduled for November 29, 2026 at 11:30AM ET (as of the listing "
    "of the event's first instrument). If the match is tied following 90 "
    "minutes plus stoppage time, the market will settle to Tie. If the "
    "match is delayed, postponed, suspended or otherwise rescheduled to a "
    "date and time not within 48 hours of the originally scheduled date and "
    "time, the market will settle to the last fair market price. Outcome "
    "sourced from Premier League.")
INTL_TEXT = (
    "If Arsenal FC wins, this market will resolve to \"Yes\". Otherwise, "
    "this market will resolve to \"No\". If the game is canceled this "
    "market will resolve to \"No\". This market refers only to the outcome "
    "within the first 90 minutes of regular play plus stoppage time.")
EVS = "epl-ars-mnc-2026-11-29"
START = "2026-11-29T16:30:00Z"
NAMES = {"ars": "Arsenal FC", "mnc": "Manchester City FC"}


def us(code, **over):
    team = NAMES.get(code)
    tm = None if team is None else {"name": team, "abbreviation": code}
    q = ("Will the Premier League match Arsenal FC vs Manchester City FC "
         "scheduled for Nov 29, 2026 end in a draw?" if code == "draw" else
         "Will %s win against %s in the Premier League match scheduled for "
         "Nov 29, 2026?" % (team, NAMES["mnc" if code == "ars" else "ars"]))
    m = {"slug": "atc-%s-%s" % (EVS, code), "question": q,
         "description": US_TEXT, "marketType": "drawable_outcome",
         "sportsMarketType": "soccer_team_full_time_winner",
         "sportsMarketTypeV2": "SPORTS_MARKET_TYPE_DRAWABLE_OUTCOME",
         "outcomes": '["Yes","No"]', "gameStartTime": START,
         "marketSides": [{"long": True, "description": "Yes", "team": tm,
                          "price": "0.3300"},
                         {"long": False, "description": "No", "team": tm,
                          "price": "0.68"}]}
    m.update(over)
    return m


def test_settlement_basis_verified_from_the_market_record():
    b, why = SI.settlement_basis(us("ars"))
    assert why == "ok" and b["basis"] == "regulation_90_plus_stoppage"
    two_days = US_TEXT.replace("48 hours", "two days")
    assert SI.settlement_basis(us("ars", description=two_days))[1] == "ok"


@pytest.mark.parametrize("over,why", [
    ({"description": ""}, "no_settlement_text"),
    ({"description": "Settles to the team that advances."},
     "settlement_not_regulation"),
    ({"description": US_TEXT + " Extra time counts."},
     "settlement_mentions_extra_time_or_penalties"),
    ({"description": US_TEXT + " Decided by penalty shoot-out if level."},
     "settlement_mentions_extra_time_or_penalties"),
    ({"description": US_TEXT.replace("settle to Tie", "be void")},
     "draw_rule_missing"),
    ({"description": US_TEXT.split(" If the match is delayed")[0]},
     "postponement_rule_unrecognised"),
    ({"outcomes": '["Yes","Maybe"]'}, "outcomes_not_yes_no"),
    ({"outcomes": '["Yes","No","Yes"]'}, "outcomes_not_yes_no"),
    ({"sportsMarketType": "moneyline"}, "type_not_full_time_winner"),
    ({"sportsMarketTypeV2": "SPORTS_MARKET_TYPE_MONEYLINE"},
     "type_v2_not_drawable_outcome"),
    ({"marketType": "binary"}, "market_type_not_drawable_outcome"),
])
def test_settlement_basis_refuses_anything_unverified(over, why):
    assert SI.settlement_basis(us("ars", **over)) == (None, why)
    assert SI.leg_of(us("ars", **over)) == (None, why)


def test_settlement_basis_needs_a_record():
    assert SI.settlement_basis(None) == (None, "no_market_record")
    assert SI.intl_settlement_ok({"description": INTL_TEXT}) == (True, "ok")
    assert not SI.intl_settlement_ok({"description": "Will X win?"})[0]
    assert not SI.intl_settlement_ok(
        {"description": INTL_TEXT + " including extra time"})[0]


# --------------------------------------------------- one leg per market
def test_each_market_is_exactly_one_leg():
    assert SI.leg_of(us("ars"))[0]["leg"] == "home"
    assert SI.leg_of(us("draw"))[0]["leg"] == "draw"
    assert SI.leg_of(us("mnc"))[0]["leg"] == "away"
    ev, why = SI.event_legs([us("ars"), us("draw"), us("mnc")])
    assert why == "ok" and ev["teams"] == ("Arsenal FC",
                                           "Manchester City FC")
    assert ev["home"].endswith("-ars") and ev["away"].endswith("-mnc")


def test_leg_mapping_refusals():
    tm = {"name": "Arsenal FC", "abbreviation": "ars"}
    bad_draw = us("draw")
    bad_draw["marketSides"][0]["team"] = tm
    assert SI.leg_of(bad_draw) == (None, "draw_market_has_team")
    assert SI.leg_of(us("draw", question="Will Arsenal FC win?")) == \
        (None, "draw_question_mismatch")
    wrong = us("ars")
    wrong["marketSides"][0]["team"] = {"name": "Arsenal FC",
                                       "abbreviation": "mnc"}
    assert SI.leg_of(wrong) == (None, "team_abbr_mismatch")
    assert SI.leg_of(us("ars", slug="atc-epl-ars-mnc-2026-11-29-liv")) == \
        (None, "slug_unparsed")
    assert SI.leg_of(us("ars", question="Will the match end in a draw?"
                        )) == (None, "team_question_says_draw")
    assert SI.leg_of(us("ars", question="Will Chelsea FC win?")) == \
        (None, "team_not_in_question")
    two = us("ars")
    two["marketSides"][1]["team"] = {"name": "Chelsea FC",
                                     "abbreviation": "ars"}
    assert SI.leg_of(two) == (None, "sides_name_different_teams")


def test_event_legs_must_be_exactly_three_distinct_legs():
    assert SI.event_legs([us("ars"), us("draw")])[1] == \
        "not_exactly_three_legs"
    assert SI.event_legs([us("ars"), us("ars"), us("mnc")])[1] == \
        "duplicate_leg:home"
    late = us("mnc", gameStartTime="2026-11-29T18:30:00Z")
    assert SI.event_legs([us("ars"), us("draw"), late])[1] == \
        "legs_start_time_differs"
    bad = us("mnc", outcomes='["Yes","Tie"]')
    assert SI.event_legs([us("ars"), us("draw"), bad])[1] == \
        "leg_refused:outcomes_not_yes_no"


# ----------------------------------------------------------------- names
def test_fold_and_name_matching():
    assert SI.fold("Hokkaidō Consadole Sapporo") == \
        "hokkaido consadole sapporo"
    assert SI.fold("Yokohama F·Marinos") == "yokohama f marinos"
    assert SI.fold("Vålerenga / Bodø") == "valerenga bodo"
    for a, b in [("Júbilo Iwata", "Jubilo Iwata"),
                 ("Harrogate Town", "Harrogate Town AFC"),
                 ("Energie Cottbus", "FC Energie Cottbus"),
                 ("Greuther Furth", "SpVgg Greuther Fürth"),
                 ("VFL Wolfsburg", "VfL Wolfsburg"),
                 ("Casa Pia Lisbon", "Casa Pia AC"),
                 ("Machida Zelvia", "FC Machida Zelvia"),
                 ("Tokyo Verdy", "Tōkyō Verdy")]:
        assert SI.names_match(a, b), (a, b)
    for a, b in [("Manchester City FC", "Manchester United FC"),
                 ("Real Madrid CF", "Real Betis Balompié"),
                 ("AC Milan", "FC Internazionale Milano"),
                 ("Arsenal FC", ""), ("AZ", "AZ Alkmaar")]:
        assert not SI.names_match(a, b), (a, b)


def test_pair_teams_is_one_to_one():
    assert SI.pair_teams(["Arsenal FC", "Manchester City FC"],
                         ["Arsenal FC", "Manchester City FC"]) == "same"
    assert SI.pair_teams(["Arsenal FC", "Manchester City FC"],
                         ["Manchester City FC", "Arsenal FC"]) == "swap"
    assert SI.pair_teams(["Arsenal FC", "Manchester City FC"],
                         ["Arsenal FC", "Manchester United FC"]) is None
    # both names the same club, or both assignments fit: refused
    assert SI.pair_teams(["Inter", "Inter Milano"],
                         ["Inter", "Inter Milano"]) is None
    assert SI.pair_teams(["Arsenal FC"], ["Arsenal FC", "x"]) is None


# ------------------------------------------------------ verified tables
def test_tables_translate_league_and_team_codes():
    for lg in ("epl", "sea", "lal", "bun", "ere", "bel1"):
        assert SI.LEAGUE_CODES[lg] == lg
    assert SI.LEAGUE_CODES["lg1"] == "fl1"
    assert SI.LEAGUE_CODES["ligpor"] == "por"
    assert SI.LEAGUE_CODES["lmx"] == "mex"
    assert SI.TEAM_CODES["epl"]["mnc"] == "mac"
    assert SI.intl_event_slug("atc-epl-ars-mnc-2026-11-29-draw") == \
        "epl-ars-mac-2026-11-29"
    assert SI.intl_event_slug("atc-lg1-psg-olm-2026-12-05-psg").startswith(
        "fl1-")
    assert SI.intl_event_slug("atc-zzz-aaa-bbb-2026-11-29-aaa") is None
    assert SI.intl_event_slug("aec-nba-bos-nyk-2026-11-28") is None


def test_alias_provenance_file_matches_the_module():
    p = json.load(open("analysis/l5/sports/soccer/"
                       "soccer_alias_table_20261129.json"))
    assert {k: v["intl"] for k, v in p["leagues"].items()} == \
        SI.LEAGUE_CODES
    assert p["team_codes"] == SI.TEAM_CODES
    assert p["conflicts"] == [] and p["paired"] >= 250


# -------------------------------------------------------- strict resolver
IEV = "epl-ars-mac-2026-11-29"


def imk(code, q, toks, **over):
    m = {"slug": "%s-%s" % (IEV, code), "question": q,
         "outcomes": '["Yes", "No"]', "closed": False,
         "clobTokenIds": json.dumps(list(toks)),
         "sportsMarketType": "moneyline", "description": INTL_TEXT,
         "gameStartTime": "2026-11-29 16:30:00+00"}
    m.update(over)
    return m


def intl(**over):
    mk = {"ars": imk("ars", "Will Arsenal FC win on 2026-11-29?",
                     ("A1", "A2")),
          "draw": imk("draw", "Will Arsenal FC vs. Manchester City FC end "
                              "in a draw?", ("D1", "D2")),
          "mac": imk("mac", "Will Manchester City FC win on 2026-11-29?",
                     ("M1", "M2"))}
    title = over.pop("title", "Arsenal FC vs. Manchester City FC")
    extra = over.pop("extra", [])
    closed = over.pop("closed", False)
    mk.update(over)
    return {"slug": IEV, "title": title, "closed": closed,
            "markets": [m for m in mk.values() if m is not None] + [
                imk("btts", "Both teams to score?", ("B1", "B2"),
                    sportsMarketType="both_teams_to_score")] + extra}


def rs(code, ev=None, leagues=("epl",), **over):
    seen = []

    def gamma(path):
        seen.append(path)
        return [ev or intl()] if path == "/events?slug=%s" % IEV else []
    m = us(code, **over)
    return SI.resolve_three_way_strict(gamma, m["slug"], m, leagues=leagues)


def test_strict_resolver_maps_each_leg_through_the_code_tables():
    assert rs("ars") == ("A1", "ok")
    assert rs("draw") == ("D1", "ok")
    assert rs("mnc") == ("M1", "ok")       # US mnc = international mac


def test_strict_resolver_refusals():
    assert rs("ars", leagues=("sea",)) == (None, "league_not_allowlisted")
    assert rs("ars", leagues=()) == (None, "league_not_allowlisted")
    assert rs("ars", gameStartTime="2026-11-29T18:30:00Z") == \
        (None, "start_time_mismatch")
    assert rs("ars", gameStartTime=None) == (None, "start_time_unreadable")
    assert rs("ars", description="") == (None, "no_settlement_text")
    assert rs("ars", ev=intl(closed=True))[1] == "intl_event_closed_or_wrong"
    assert rs("ars", ev=intl(mac=None))[1] == "intl_not_exactly_three_legs"
    assert rs("ars", ev=intl(extra=[imk("x", "?", ("X1", "X2"))]))[1] == \
        "intl_not_exactly_three_legs"
    assert rs("ars", ev=intl(mac=imk("mac", "Will Manchester City FC win?",
                                     ("M1", "M2"), closed=True)))[1] == \
        "intl_leg_unusable"
    assert rs("ars", ev=intl(draw=imk(
        "draw", "Will it end in a draw?", ("D1", "D2"),
        description="Resolves on the team that advances.")))[1] == \
        "intl_settlement_not_regulation"
    assert rs("ars", ev=intl(title="Chelsea FC vs. Manchester City FC"))[
        1] == "team_name_mismatch"
    assert rs("mnc", ev=intl(title="Manchester City FC vs. Arsenal FC"))[
        1] == "team_name_mismatch"          # positions swapped
    assert rs("ars", ev=intl(ars=imk(
        "ars", "Will Manchester City FC win on 2026-11-29?",
        ("A1", "A2"))))[1] == "intl_question_not_this_team"
    assert rs("ars", ev=intl(mac=imk(
        "mac", "Will Arsenal FC win on 2026-11-29?", ("M1", "M2"))))[
        1] == "other_leg_names_this_team"
    assert rs("draw", ev=intl(draw=imk(
        "draw", "Will Arsenal FC win?", ("D1", "D2"))))[1] == \
        "intl_question_not_draw"
    assert rs("draw", ev=intl(title="Arsenal FC vs. Chelsea FC"))[1] == \
        "draw_teams_not_in_us_question"
    m = us("ars")
    assert SI.resolve_three_way_strict(
        lambda p: [], m["slug"], m, leagues=("epl",)) == \
        (None, "intl_event_missing")
    assert SI.resolve_three_way_strict(
        lambda p: [intl()], "atc-%s-mnc" % EVS, m, leagues=("epl",)) == \
        (None, "slug_mismatch")

    def boom(_p):
        raise OSError("down")
    assert SI.resolve_three_way_strict(boom, m["slug"], m,
                                       leagues=("epl",))[1] == \
        "intl_lookup_error:OSError"


def test_strict_resolver_refuses_a_league_outside_the_verified_table(
        monkeypatch):
    monkeypatch.delitem(SI.LEAGUE_CODES, "epl")
    assert rs("ars") == (None, "league_not_verified")


# ---------------------------------------------------------- XV wiring
def test_default_off_and_strict_routing(monkeypatch):
    import importlib
    import os
    for k in ("PMUS_RN1_SOCCER", "PMUS_SHARP_SOCCER",
              "PMUS_RN1_SOCCER_LEAGUES"):
        assert os.getenv(k) in (None, "", "0")
    assert XV.SOCCER_STRICT is False and XV.SOCCER_LEAGUES == ()
    assert M.RN1_SOCCER is False and M.SHARP_SOCCER is False
    assert importlib.import_module("src.pmus_soccer_integration") is SI
    # strict: the owner's soccer allowlist is enough to map the league,
    # and the legacy slug-identity path is not used
    monkeypatch.setattr(XV, "SOCCER_STRICT", True)
    monkeypatch.setattr(XV, "THREE_WAY_LEAGUES", ("sea",))
    monkeypatch.setattr(XV, "SOCCER_LEAGUES", ("epl",))
    m = us("mnc")
    g = lambda p: [intl()] if p.endswith(IEV) else []      # noqa: E731
    assert XV.resolve_market(g, m["slug"], m) == "M1"
    assert XV.THREE_WAY_WHY[m["slug"]] == "ok"
    bad = us("mnc", description="")
    assert XV.resolve_market(g, bad["slug"], bad) is None
    assert XV.THREE_WAY_WHY[bad["slug"]] == "no_settlement_text"
    monkeypatch.setattr(XV, "SOCCER_LEAGUES", ())
    assert XV.resolve_market(g, m["slug"], m) is None


def _guard():
    g = XV.IntlGuard(lambda p: {}, lambda p: [], require=True)
    g.intl.clock = lambda: NOW
    return g


def test_guard_verdict_hook_refuses_and_is_inert_by_default():
    g = _guard()
    g.resolved["s"] = "T"
    g.intl.top["T"] = {"bid": 0.50, "ask": 0.51, "t": NOW}
    assert g.three_way_check is None
    assert g.verdict("s", {"YES": D("0.40")}, D("0.01"))["ok"]
    g.three_way_check = lambda s: "soccer_three_way:sum_inconsistent"
    v = g.verdict("s", {"YES": D("0.40")}, D("0.01"))
    assert v == {"ok": False, "why": "soccer_three_way:sum_inconsistent",
                 "matched": True}
    assert g.stats["three_way_refused"] == 1
    g.resolved["u"] = None                      # could not be mapped
    assert g.verdict("u", {"YES": D("0.40")}, D("0.01"))["matched"] is False
    g.three_way_check = lambda s: None
    assert g.verdict("s", {"YES": D("0.40")}, D("0.01"))["ok"]

    def boom(_s):
        raise RuntimeError("x")
    g.three_way_check = boom
    assert g.verdict("s", {"YES": D("0.40")}, D("0.01"))["ok"] is False


# ------------------------------------------------------- engine wiring
H = "atc-epl-ars-mnc-2026-11-29-ars"
DR = "atc-epl-ars-mnc-2026-11-29-draw"
A = "atc-epl-ars-mnc-2026-11-29-mnc"


class _Book:
    def __init__(self):
        self.d = {"markets": {}}


def _engine(tops=None):
    e = object.__new__(M.Engine)
    e.b = _Book()
    e.since = None
    e.guard = None
    if tops is not None:
        g = _guard()
        for s_, (b, a, age) in tops.items():
            g.resolved[s_] = "tok-" + s_
            g.intl.top["tok-" + s_] = {"bid": b, "ask": a, "t": NOW - age}
        e.guard = g
    return e


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(M, "RN1_SOCCER", True)
    monkeypatch.setattr(M, "RN1_SOCCER_LEAGUES", ("epl",))
    monkeypatch.setattr(M, "RN1_FAIR_STABLE_S", 0.0)


GOOD = {H: (0.49, 0.50, 1), DR: (0.26, 0.27, 1), A: (0.24, 0.25, 1)}


def test_engine_three_way_passes_and_prices_from_the_intl_book(on):
    e = _engine(GOOD)
    assert e.rn1_soccer_three_way(H)["ok"]
    assert e.rn1_soccer_guard_why(H) is None
    p = e.rn1_soccer_prob(DR)
    assert p and p["source"] == "intl3" and p["p"] == D("0.265")


@pytest.mark.parametrize("change,why", [
    ({A: (0.50, 0.51, 1)}, "sum_inconsistent"),     # |sum-1| = 0.27
    ({A: (0.24, 0.25, 25)}, "leg_stale"),
    ({DR: (0.20, 0.38, 1)}, "leg_wide"),
    ({DR: (None, 0.27, 1)}, "leg_missing"),
])
def test_engine_refuses_all_three_legs(on, change, why):
    e = _engine(dict(GOOD, **change))
    for s_ in (H, DR, A):
        assert e.rn1_soccer_guard_why(s_) == "soccer_three_way:" + why
        assert e.rn1_soccer_prob(s_) is None
        assert e.rn1_directional_prob(s_) is None


def test_engine_unmapped_leg_refuses_the_match(on):
    e = _engine(GOOD)
    e.guard.resolved[A] = None                # settlement basis unverified
    assert e.rn1_soccer_guard_why(H) == "soccer_three_way:leg_missing"
    assert e.rn1_soccer_prob(H) is None       # no sportsbook state either


def test_engine_break_hold_outlasts_the_break(on):
    e = _engine(dict(GOOD, **{A: (0.50, 0.51, 1)}))
    assert e.rn1_soccer_prob(H) is None
    e.guard.intl.top["tok-" + A] = {"bid": 0.24, "ask": 0.25, "t": NOW}
    assert e.rn1_soccer_guard_why(H) == "soccer_three_way:break_hold"
    assert e.rn1_soccer_prob(DR) is None
    e.guard.intl.clock = lambda: NOW + SI.BREAK_HOLD_S + 1
    for tok in list(e.guard.intl.top):
        e.guard.intl.top[tok]["t"] = NOW + SI.BREAK_HOLD_S
    assert e.rn1_soccer_guard_why(H) is None
    assert e.rn1_soccer_prob(DR)["source"] == "intl3"


def test_engine_hook_is_none_for_other_markets_and_when_off(monkeypatch):
    e = _engine(GOOD)
    assert e.rn1_soccer_three_way(H) is None          # flag off
    assert e.rn1_soccer_guard_why(H) is None
    monkeypatch.setattr(M, "RN1_SOCCER", True)
    monkeypatch.setattr(M, "RN1_SOCCER_LEAGUES", ("sea",))
    assert e.rn1_soccer_guard_why(H) is None          # not allowlisted
    assert e.rn1_soccer_guard_why("aec-nba-bos-nyk-2026-11-28") is None


def test_guard_tracked_installs_the_hook_only_with_the_flag(monkeypatch):
    e = _engine(GOOD)
    e.sports_active = lambda: [H]
    assert e.guard_tracked() == [H]
    assert e.guard.three_way_check is None
    monkeypatch.setattr(M, "RN1_SOCCER", True)
    monkeypatch.setattr(M, "RN1_SOCCER_LEAGUES", ("epl",))
    assert set(e.guard_tracked()) == {H, DR, A}
    assert e.guard.three_way_check == e.rn1_soccer_guard_why
    e.guard.intl.top["tok-" + A] = {"bid": 0.50, "ask": 0.51, "t": NOW}
    v = e.guard.verdict(H, {"YES": D("0.40")}, D("0.01"))
    assert v["ok"] is False and v["why"] == \
        "soccer_three_way:sum_inconsistent"


def test_packaging_lists_the_new_module():
    df = open("deploy/pmus_spring_l5/Dockerfile").read()
    rj = json.load(open("deploy/pmus_spring_l5/railway.json"))
    assert "COPY src/pmus_soccer_integration.py " \
           "src/pmus_soccer_integration.py" in df
    assert "src/pmus_soccer_integration.py" in rj["build"]["watchPatterns"]
    assert time.time() > 0


# ------------------------------- 29 Nov follow-up: orientation, short names
def test_reversed_outcome_list_is_mapped_only_when_orientation_is_verified():
    # live 29 Nov: atc-epl-ful-bor-2026-11-29-ful prints ["No","Yes"]; its
    # sides still say long = "Yes" at 0.33, the international Yes leg is
    # 0.33/0.34
    rev = {"outcomes": '["No","Yes"]'}
    lg, why = SI.leg_of(us("ars", **rev))
    assert why == "ok" and lg["outcomes_reversed"] and \
        lg["long_price"] == D("0.3300")
    good = intl(ars=imk("ars", "Will Arsenal FC win on 2026-11-29?",
                        ("A1", "A2"), bestBid=0.33, bestAsk=0.34))
    assert rs("ars", ev=good, **rev) == ("A1", "ok")
    # no international quote to compare with: refused
    assert rs("ars", **rev) == (None, "reversed_outcomes_price_unreadable")
    # the long side priced like the international NO (flipped instrument)
    flipped = intl(ars=imk("ars", "Will Arsenal FC win on 2026-11-29?",
                           ("A1", "A2"), bestBid=0.66, bestAsk=0.67))
    assert rs("ars", ev=flipped, **rev)[1] == \
        "reversed_outcomes_orientation_unconfirmed"
    # near 0.5 the price cannot tell YES from NO
    coin = intl(ars=imk("ars", "Will Arsenal FC win on 2026-11-29?",
                        ("A1", "A2"), bestBid=0.50, bestAsk=0.51))
    m = us("ars", **rev)
    m["marketSides"][0]["price"] = "0.50"
    assert SI.resolve_three_way_strict(
        lambda p: [coin], m["slug"], m, leagues=("epl",))[1] == \
        "reversed_outcomes_orientation_unconfirmed"
    # the normal order needs no price
    assert rs("ars") == ("A1", "ok")


@pytest.mark.parametrize("edit,why", [
    (lambda m: m["marketSides"].pop(), "side_unparsed"),
    (lambda m: m["marketSides"][0].update(description="No"),
     "orientation_unverified:descriptions"),
    (lambda m: m["marketSides"][1].update(description="Yes"),
     "orientation_unverified:descriptions"),
    (lambda m: m["marketSides"][1].update(long=None),
     "orientation_unverified:long_flag"),
    (lambda m: m["marketSides"][1].update(identifier="atc-other"),
     "orientation_unverified:identifier"),
    (lambda m: m["marketSides"].append(dict(m["marketSides"][1])),
     "orientation_unverified:sides"),
])
def test_orientation_is_read_from_the_sides_or_refused(edit, why):
    m = us("ars")
    edit(m)
    got = SI.leg_of(m)[1]
    assert got == why or (why == "side_unparsed" and
                          got.startswith("orientation_unverified"))


def test_short_club_names_match_only_exactly_and_only_when_listed():
    assert "az" in SI.SHORT_NAMES
    assert SI.names_match("AZ", "AZ")
    assert not SI.names_match("AZ", "AZ Alkmaar")       # no containment
    assert not SI.names_match("AZ", "AZ Picerno")
    assert SI.has_name("Will AZ win against PEC Zwolle in the Eredivisie "
                       "match?", "AZ")
    assert not SI.has_name("Will Jazz win?", "AZ")      # whole words only
    assert not SI.has_name("Will FC X win against FC Y?", "FC")
    assert SI.pair_teams(["PEC Zwolle", "AZ"], ["PEC Zwolle", "AZ"]) == \
        "same"


def test_aliases_added_from_the_complete_catalogue():
    for a, b in [("Mito Hollyhock", "FC Mito Holly Hock"),
                 ("Estrela Amadora", "CF Estrela da Amadora"),
                 ("Olympiacos Piraeus", "Olympiakós SFP"),
                 ("Asteras Tripolis", "AGS Astéras Trípolis"),
                 ("SL Benfica", "Sport Lisboa e Benfica"),
                 ("Dynamo Dresden", "SG Dynamo Dresden")]:
        assert SI.names_match(a, b), (a, b)
    assert SI.has_name("Will the match SL Benfica vs FC Famalicao end in "
                       "a draw?", "Sport Lisboa e Benfica")


# --------------------------------------- opportunistic filter (default off)
def test_opportunity_admits_only_wide_fresh_books_with_a_clean_guard():
    op = SI.opportunity
    assert op("0.40", "0.43", age_s=1, guard_ok=True) == (True, "ok")
    assert op("0.40", "0.42", age_s=1, guard_ok=True) == \
        (False, "us_spread_narrow")
    assert op("0.40", "0.41", age_s=1, guard_ok=True)[1] == \
        "us_spread_narrow"
    assert op("0.40", "0.43", age_s=1, guard_ok=False)[1] == \
        "guard_not_clean"
    assert op("0.40", "0.43", age_s=31, guard_ok=True)[1] == "us_book_stale"
    assert op("0.40", "0.43", age_s=None, guard_ok=True)[1] == "no_us_book"
    assert op(None, "0.43", age_s=1, guard_ok=True)[1] == "no_us_book"
    assert op("0.43", "0.40", age_s=1, guard_ok=True)[1] == \
        "us_book_one_sided"
    assert op("0", "0.43", age_s=1, guard_ok=True)[1] == "us_book_one_sided"
    assert op("0.40", "0.43", age_s=1, guard_ok=True, min_spread="0")[1] \
        == "opportunity_misconfigured"
    assert op("0.40", "0.44", age_s=1, guard_ok=True, min_spread="0.05")[
        1] == "us_spread_narrow"


def test_engine_opportunistic_filter_is_off_by_default_and_fails_closed(
        on, monkeypatch):
    assert M.RN1_SOCCER_OPPORTUNISTIC is False
    e = _engine(GOOD)
    e.soccer_note_book(H, {"bid": D("0.40"), "ask": D("0.41")})
    assert getattr(e, "_soccer_us_book", None) is None   # off: no memo
    assert e.rn1_soccer_guard_why(H) is None             # off: unchanged
    monkeypatch.setattr(M, "RN1_SOCCER_OPPORTUNISTIC", True)
    assert e.rn1_soccer_guard_why(H) == "soccer_opportunity:no_us_book"
    e.soccer_note_book(H, {"bid": D("0.40"), "ask": D("0.41")})
    assert e.rn1_soccer_guard_why(H) == \
        "soccer_opportunity:us_spread_narrow"
    e.soccer_note_book(H, {"bid": D("0.40"), "ask": D("0.43")})
    assert e.rn1_soccer_guard_why(H) is None
    v = e.guard
    v.three_way_check = e.rn1_soccer_guard_why
    assert v.verdict(H, {"YES": D("0.39")}, D("0.01"))["ok"]
    # the guard breaking wins over a wide spread
    e.guard.intl.top["tok-" + A] = {"bid": 0.50, "ask": 0.51, "t": NOW}
    assert e.rn1_soccer_guard_why(H) == \
        "soccer_three_way:sum_inconsistent"
    # a non-soccer market is never noted or filtered
    e.soccer_note_book("aec-nba-bos-nyk-2026-11-28",
                       {"bid": D("0.4"), "ask": D("0.41")})
    assert "aec-nba-bos-nyk-2026-11-28" not in e._soccer_us_book
    assert e._soccer_opp_stats["us_spread_narrow"] == 1


def test_recorded_mapping_coverage_and_causes():
    r = json.load(open("analysis/l5/sports/soccer/"
                       "soccer_strict_resolution_20261129.json"))
    t = r["totals"]
    assert t["mapped"] >= 370 and r["legs_mapped"] == r["distinct_tokens"]
    for lg in ("epl", "sea", "lal", "bun", "ere", "bel1", "lg1", "ligpor"):
        assert r["by_league"][lg]["mapped"] == r["by_league"][lg]["matches"]
    # every unmapped match has exactly one named cause
    assert sum(v for k, v in t.items() if k not in ("matches", "mapped")) \
        == t["matches"] - t["mapped"] == len(r["unmapped"])
    assert t.get("code_unknown", 0) == 0 and t.get("name_mismatch", 0) == 0


def test_probe_bound_limits_the_number_of_soccer_matches(on, monkeypatch):
    assert M.RN1_SOCCER_MAX_MATCHES == 0                 # default: no bound
    other = "atc-epl-eve-liv-2026-11-29-eve"
    e = _engine(GOOD)
    e.b.d["markets"][other] = {
        "pos": {"YES": "2", "NO": "0"}, "cost": {"YES": "1", "NO": "0"},
        "orders": {}, "done": False}
    assert e.rn1_soccer_guard_why(H) is None
    monkeypatch.setattr(M, "RN1_SOCCER_MAX_MATCHES", 1)
    assert e.rn1_soccer_guard_why(H) == "soccer_probe_bound:1_matches"
    # the match already held is not blocked by its own holding
    e.b.d["markets"][DR] = {
        "pos": {"YES": "0", "NO": "0"}, "cost": {"YES": "0", "NO": "0"},
        "orders": {"o": {"open": True}}, "done": False}
    monkeypatch.setattr(M, "RN1_SOCCER_MAX_MATCHES", 2)
    assert e.rn1_soccer_guard_why(H) is None
    e.b.d["markets"][other]["done"] = True     # released but still held
    monkeypatch.setattr(M, "RN1_SOCCER_MAX_MATCHES", 1)
    del e.b.d["markets"][DR]
    assert e.rn1_soccer_guard_why(H) == "soccer_probe_bound:1_matches"
    e.b.d["markets"][other]["settle_px"] = "1"           # settled: frees it
    assert e.rn1_soccer_guard_why(H) is None


def test_probe_bound_counts_reserved_and_binds_selection_and_final_gate(
        on, monkeypatch):
    # review 29 Nov: an in-flight submission on another match counts; the
    # bound is applied at selection and at the final pre-submission gate,
    # not only at the per-market guard
    monkeypatch.setattr(M, "RN1_SOCCER_MAX_MATCHES", 1)
    other = "atc-epl-eve-liv-2026-11-29-eve"
    e = _engine(GOOD)
    assert e.rn1_soccer_probe_bound_why(H) is None
    e.reserved_orders = lambda slug=None: [
        {"slug": other, "side": "YES", "px": "0.4", "qty": "2"}]
    assert e.rn1_soccer_probe_bound_why(H) == "soccer_probe_bound:1_matches"
    assert e.rn1_soccer_probe_bound_why(other) is None
    assert e.rn1_soccer_probe_bound_why("aec-nba-bos-nyk-2026-11-29") \
        is None                                      # not soccer: unbound
    import inspect
    for fn in (M.Engine._try_select, M.Engine._lf_could_select):
        assert "rn1_soccer_probe_bound_why" in inspect.getsource(fn)
    src = inspect.getsource(M.Engine)
    i = src.index('gw = ("soccer_no_intl_guard" if self.guard is None')
    assert "self.rn1_soccer_probe_bound_why(slug) or" in src[i:i + 400]
    assert "self.rn1_soccer_group_why(slug, sd, p, q)" in src[i:i + 400]


def test_soccer_in_play_state_unknown_refuses_new_exposure(monkeypatch):
    st2 = {"type": "soccer", "period": "2H", "elapsed": "74'"}
    assert M.late_for(H, {}) is None                 # flag off: unchanged
    monkeypatch.setattr(M, "RN1_SOCCER", True)
    assert M.late_for(H, None) is None               # pre-game: no listing
    assert M.late_for(H, {}) == "soccer_state_unknown"
    assert M.late_for(H, {"type": "basketball"}) == "soccer_state_unknown"
    assert M.late_for(H, {"type": "soccer", "period": "ET1"}) == \
        "soccer_period:ET1"
    assert M.late_for(H, {"type": "soccer", "period": "1H",
                          "elapsed": "10'"}) is None
    assert M.late_for(H, st2) == "2H_70+"
    assert M.late_for(H, {"type": "soccer", "period": "2H"}) == \
        "2H_minute_unknown"
    assert M.late_for("aec-nba-bos-nyk-2026-11-29", {}) is None
