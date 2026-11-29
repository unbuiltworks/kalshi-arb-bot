"""Strict tennis resolution and refusals (src/pmus_tennis.py, default OFF)."""
import importlib
import json

import pytest

from src import pmus_tennis as T

US_DESC = ("This market will settle to the winner of the Robert Guna vs Cem "
           "Ilkel ATP match scheduled for November 29, 2026 at 5:50AM ET. If "
           "the match does not begin due to a walkover, withdrawal, or "
           "cancellation, the market will settle to the last fair market "
           "price. If a player retires or is disqualified during the match, "
           "the market will settle to the official winner of the match.")
INTL_DESC = ("This market refers to the tennis match between Robert Guna "
             "and Cem Ilkel in the ATP Challenger Chisinau.\n\n"
             "This market will resolve to 'Robert Guna' if Robert Guna "
             "advances against Cem Ilkel.\n\nIf the match begins but is not "
             "completed, and one player advances due to the opponent's "
             "retirement, default, or disqualification, this market will "
             "resolve to the player who advances.\n\nIf the match ends in a "
             "walkover ... this market will resolve to 50-50.")
SLUG = "aec-atp-robgun-cemilk-2026-11-29"


def pm(yes="Robert Guna", no="Cem Ilkel", desc=US_DESC,
       start="2026-11-29T13:30:00Z", typ="tennis_match_winner"):
    return {"outcomes": json.dumps([yes, no]), "description": desc,
            "gameStartTime": start, "sportsMarketType": typ,
            "marketSides": [
                {"long": True, "team": {"name": yes}},
                {"long": False, "team": {"name": no}}]}


def ev(slug="atp-guna-ilkel-2026-11-29", outcomes=("Robert Guna", "Cem Ilkel"),
       toks=("TY", "TN"), start="2026-11-29 13:00:00+00", desc=INTL_DESC,
       typ="moneyline", closed=False):
    return {"slug": slug, "closed": closed, "description": desc,
            "markets": [{"slug": slug, "closed": False,
                         "sportsMarketType": typ,
                         "outcomes": json.dumps(list(outcomes)),
                         "clobTokenIds": json.dumps(list(toks)),
                         "gameStartTime": start}]}


def gamma(*events):
    return lambda path: {"events": list(events)}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PMUS_RN1_TENNIS", "1")
    monkeypatch.setenv("PMUS_RN1_TENNIS_LEAGUES", "atp,itfme,itfwo,atpdb")


def test_resolves_same_order_and_reversed_order_to_the_yes_player():
    assert T.resolve_strict(gamma(ev()), SLUG, pm()) == "TY"
    rev = ev(outcomes=("Cem Ilkel", "Robert Guna"), toks=("A", "B"))
    assert T.resolve_strict(gamma(rev), SLUG, pm()) == "B"


def test_itf_league_maps_to_the_itf_series_and_folds_accents_and_commas():
    e = ev(slug="itf-orlova-fiadosik-2026-11-29",
           outcomes=("Natalia Orlová", "Karyna Fiadosik"),
           desc=INTL_DESC.replace("ATP Challenger", "ITF Women"))
    m = pm(yes="Orlova, Natalia", no="Karyna Fiadosik",
           desc=US_DESC.replace("ATP match", "ITF match"))
    assert T.resolve_strict(gamma(e), "aec-itfwo-natorl-karfia-2026-11-29",
                            m) == "TY"
    # the same players under the ATP prefix do not serve an ITF market
    assert T.resolve_strict(gamma(ev()), "aec-itfwo-robgun-cemilk-2026-11-29",
                            pm()) is None


def test_league_allowlist_default_is_empty_and_doubles_never_resolve(
        monkeypatch):
    monkeypatch.delenv("PMUS_RN1_TENNIS_LEAGUES")
    info = {}
    assert T.resolve_strict(gamma(ev()), SLUG, pm(), info) is None
    assert info["why"] == "league_not_enabled"
    monkeypatch.setenv("PMUS_RN1_TENNIS_LEAGUES", "atp,atpdb,utr")
    assert T.leagues() == ("atp",)          # no verified mapping for the rest
    d = pm(yes="Ambrogi L E / Gomez J S", no="Alvarez Valdes L C / Flores J")
    assert T.resolve_strict(gamma(ev()), SLUG, d) is None


@pytest.mark.parametrize("event, why", [
    (ev(outcomes=("Robert Guna", "Cem Ilker")),
     "intl_names_ambiguous"),                                      # 1 name
    (ev(outcomes=("R Guna", "Cem Ilkel")),
     "intl_names_ambiguous"),                                 # surname only
    (ev(typ="spreads"), "not_listed"),
    (ev(slug="atp-doubles-guna-ilkel-2026-11-29"), "intl_wrong_competition"),
    (ev(slug="atp-guna-ilkel-2026-12-02"), "not_listed"),            # date
    (ev(start="2026-11-28 00:00:00+00"), "intl_start_mismatch"),   # start
    (ev(closed=True), "not_listed"),
    (ev(toks=("A",)), "intl_market_shape_unverified"),
    (ev(desc="resolves to the winner"), "intl_settlement_text_not_verified"),
    # review 30 Nov: the same players in a WTA event = wrong competition;
    # the same player against another opponent = another match (missing)
    (ev(slug="wta-guna-ilkel-2026-11-29"), "intl_wrong_competition"),
    (ev(outcomes=("Robert Guna", "Pat Other")), "not_listed"),
])
def test_refuses_anything_not_exact(event, why):
    info = {}
    assert T.resolve_strict(gamma(event), SLUG, pm(), info) is None
    assert info["why"] == why


def test_refuses_two_candidates_and_unverified_us_rules():
    info = {}
    two = gamma(ev(), ev(slug="atp-guna-ilkel-2026-11-30"))
    assert T.resolve_strict(two, SLUG, pm(), info) is None
    assert info["why"] == "ambiguous_2"
    for bad in (pm(desc="settles to the winner"), pm(typ="tennis_set_winner"),
                pm(start=None), pm(yes="Guna", no="Cem Ilkel"),
                pm(yes="Cem Ilkel", no="Cem Ilkel")):
        assert T.resolve_strict(gamma(ev()), SLUG, bad) is None
    m = pm()
    m["outcomes"] = json.dumps(["Cem Ilkel", "Robert Guna"])   # sides differ
    assert T.resolve_strict(gamma(ev()), SLUG, m) is None


def st(per, live=True, **kw):
    import time as _t
    return {"type": "tennis", "period": per, "live": live,
            "_pmus_seen": _t.time(), **kw}


def test_open_only_in_play_in_sets_one_and_two_without_tiebreak():
    assert T.open_why(SLUG, st("S1")) is None
    assert T.open_why(SLUG, st("S2")) is None
    assert T.open_why(SLUG, st("S3")) == "tennis_set_S3"
    assert T.open_why(SLUG, st("TB2")) == "tennis_tiebreak"
    assert T.open_why(SLUG, st("TB3")) == "tennis_tiebreak"
    assert T.open_why(SLUG, st("NS", live=False)) == \
        "tennis_prematch_walkover_rule_differs"
    assert T.open_why(SLUG, st("S1", live=False)) == \
        "tennis_prematch_walkover_rule_differs"
    assert T.open_why(SLUG, st("??")) == "tennis_period_unreadable"
    assert T.open_why(SLUG, None) == "tennis_state_unknown"
    assert T.open_why(SLUG, st("S1", ended=True)) == "ended"
    assert T.open_why(SLUG, st("S1", tennisState={
        "tournamentName": "Wimbledon Men Singles"})) == \
        "tennis_best_of_five_unverified"
    assert T.open_why("aec-utr-a-b-2026-11-29", st("S1")) == \
        "tennis_league_not_enabled"


def test_fair_refused_when_wide_one_sided_out_of_band_or_reversed():
    assert T.fair_why(0.56, 0.57, 0.56, 0.57) is None
    assert T.fair_why(0.56, 0.60, 0.56, 0.57) == "tennis_intl_wide"
    assert T.fair_why(None, 0.57, 0.56, 0.57) == "tennis_intl_one_sided"
    assert T.fair_why(0.97, 0.98, 0.97, 0.98) == "tennis_fair_outside_band"
    assert T.fair_why(0.30, 0.31, None, None) == "tennis_us_book_unreadable"
    # a reversed 30/70 mapping shows as a 40c disagreement
    assert T.fair_why(0.30, 0.31, 0.69, 0.70) == "tennis_venues_disagree"


def test_controller_hooks_are_off_by_default_and_fail_closed_when_on(
        monkeypatch):
    import os
    from src import pmus_sports_two_sided as M
    from src import pmus_sports_xv as X
    monkeypatch.setattr(M, "RN1_TENNIS", False)
    assert M.late_for(SLUG, st("NS", live=False)) is None      # as before
    monkeypatch.setattr(M, "RN1_TENNIS", True)
    assert M.late_for(SLUG, st("NS", live=False)) == \
        "tennis_prematch_walkover_rule_differs"
    assert M.late_for(SLUG, st("TB3")) == "tennis_tiebreak"
    assert M.late_for("aec-utr-a-b-2026-11-29", st("S1")) == \
        "tennis_league_not_enabled"
    assert M.late_for(SLUG, st("S1")) is None
    assert M.late_for("aec-nba-a-b-2026-11-29",
                      {"type": "basketball", "period": "Q1"}) is None
    # resolver: flag on -> strict path only; a UTR market resolves nothing
    assert X.resolve_market(gamma(ev()), SLUG, pm()) == "TY"
    assert X.resolve_market(gamma(ev()), "aec-utr-robgun-cemilk-2026-11-29",
                            pm()) is None
    monkeypatch.setenv("PMUS_RN1_TENNIS", "0")
    # flag off -> the previous name-match path (same-order names)
    assert X.resolve_market(gamma(ev()), SLUG, pm()) == "TY"


def test_intl_fair_needs_a_tight_agreeing_book_for_tennis(monkeypatch):
    from decimal import Decimal as D
    from src import pmus_sports_two_sided as M

    class Intl:
        def __init__(self, b, a):
            self.q = {"bid": b, "ask": a, "t": 0}

        def fresh(self, tok, age):
            return self.q

    class G:
        max_age = 20

        def __init__(self, b, a):
            self.intl = Intl(b, a)

        def token(self, slug):
            return "TOK"

    class WS:
        def __init__(self, b, a):
            self.b, self.a = b, a

        def fresh_bbo(self, slug):
            return None if self.b is None else {"bid": D(str(self.b)),
                                                "ask": D(str(self.a))}

    class V:
        ws = None

    class E:
        intl_fair = M.Engine.intl_fair
        _intl_fair_core = M.Engine._intl_fair_core
        _kalshi_tennis_fair = M.Engine._kalshi_tennis_fair
        _intl_quote_present = M.Engine._intl_quote_present

    e = E()
    e.guard, e.v = G(0.56, 0.57), V()
    monkeypatch.setattr(M, "RN1_TENNIS", False)
    assert e.intl_fair(SLUG) == D("0.565")                 # unchanged
    monkeypatch.setattr(M, "RN1_TENNIS", True)
    assert e.intl_fair(SLUG) is None                 # no US socket book
    e.v.ws = WS(0.56, 0.57)
    assert e.intl_fair(SLUG) == D("0.565")
    assert e.intl_fair("aec-nba-a-b-2026-11-29") == D("0.565")
    e.v.ws = WS(0.40, 0.41)
    assert e.intl_fair(SLUG) is None                 # venues disagree
    e.v.ws, e.guard = WS(0.56, 0.57), G(0.54, 0.59)
    assert e.intl_fair(SLUG) is None                 # international wide


def test_state_must_be_freshly_stamped_and_gates_are_tighten_only(
        monkeypatch):
    import time as _t
    assert T.open_why(SLUG, {"type": "tennis", "period": "S1",
                             "live": True}) == "tennis_state_unstamped"
    assert T.open_why(SLUG, st("S1", _pmus_seen=_t.time() - 121)) == \
        "tennis_state_stale"
    monkeypatch.setenv("PMUS_RN1_TENNIS_STATE_MAX_AGE_S", "9999")
    assert T.state_max_age_s() == 120.0
    monkeypatch.setenv("PMUS_RN1_TENNIS_MAX_SPREAD", "0.20")
    monkeypatch.setenv("PMUS_RN1_TENNIS_MAX_GAP", "0.50")
    assert T.max_spread() == 0.03 and T.max_gap() == 0.10
    monkeypatch.setenv("PMUS_RN1_TENNIS_MAX_SPREAD", "0.02")
    assert T.max_spread() == 0.02


def test_live_listing_stamps_tennis_states_only_with_the_flag(monkeypatch):
    from src import pmus_sports_two_sided as M

    class GW:
        def fetch_live_events(self, g):
            return [{"eventState": {"type": "tennis", "period": "S1",
                                    "live": True},
                     "markets": [{"slug": SLUG}]}], {}

        def live_event_targets(self, evs):
            return []

    class V:
        _live_sports = M.Venue._live_sports
        gget = None
        gw = GW()
        states = {}
    v = V()
    monkeypatch.setattr(M, "RN1_TENNIS", False)
    v._live_sports()
    assert "_pmus_seen" not in v.states[SLUG]
    monkeypatch.setattr(M, "RN1_TENNIS", True)
    v._live_sports()
    assert T.open_why(SLUG, v.states[SLUG]) is None
