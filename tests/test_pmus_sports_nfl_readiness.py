"""NFL moneyline readiness (29 Nov 2026): scope token, market-type filter,
international orientation and sportsbook name matching, on the venue's own
record shapes (public gateway / gamma reads of 29 Nov 02:4xZ). No behaviour
is changed by this file; it pins what the controller already does."""
import json

import pytest

from src import pmus_sports_open_gate as G
from src import pmus_sports_sharp as SH
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as XV

NFL = "aec-nfl-atl-min-2026-11-29"


def us_market(slug=NFL, yes=("Atlanta Falcons", "Falcons", "atl"),
              no=("Minnesota Vikings", "Vikings", "min"),
              start="2026-11-29T18:00:00Z", **over):
    m = {"slug": slug, "outcomes": json.dumps([yes[1], no[1]]),
         "sportsMarketType": "football_team_full_game_winner",
         "sportsMarketTypeV2": "SPORTS_MARKET_TYPE_MONEYLINE",
         "marketType": "moneyline", "gameStartTime": start,
         "orderPriceMinTickSize": 0.0025,
         "marketSides": [
             {"long": True, "description": yes[1],
              "team": {"name": yes[0], "alias": yes[1],
                       "abbreviation": yes[2]}},
             {"long": False, "description": no[1],
              "team": {"name": no[0], "alias": no[1],
                       "abbreviation": no[2]}}]}
    m.update(over)
    return m


def intl_market(slug="nfl-atl-min-2026-11-29", outcomes=("Falcons", "Vikings"),
                closed=False):
    return {"slug": slug, "outcomes": json.dumps(list(outcomes)),
            "clobTokenIds": json.dumps(["TOK_FIRST", "TOK_SECOND"]),
            "closed": closed, "sportsMarketType": "moneyline"}


def gamma(rows_by_slug):
    def get(path):
        if path.startswith("/markets?slug="):
            return rows_by_slug.get(path.split("=", 1)[1], [])
        return []
    return get


# ------------------------------------------------------------------ scope
def test_nfl_scope_token_is_nfl():
    assert G.sport_of(NFL) == "nfl"
    assert M.sport_of(NFL) == "nfl"
    assert SH.sport_code(NFL) == "nfl"
    assert SH.SPORT_KEYS["nfl"] == "americanfootball_nfl"


def test_strict_scope_blocks_nfl_until_listed(monkeypatch):
    monkeypatch.setattr(M, "STRICT_SPORTS", True)
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS",
                        frozenset({"nba", "nhl", "cbb", "cfb"}))
    assert M.Engine.scope_block(None, NFL) == "competition_not_permitted"
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS",
                        frozenset({"nba", "nhl", "cbb", "cfb", "nfl"}))
    assert M.Engine.scope_block(None, NFL) is None
    # college football stays its own token: listing nfl does not add it,
    # and listing cfb does not add nfl
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS", frozenset({"nfl"}))
    assert M.Engine.scope_block(None, "aec-cfb-osu-mich-2026-11-28") == \
        "competition_not_permitted"


# ------------------------------------------------------------ market type
def test_is_moneyline_accepts_nfl_game_winner():
    assert SH.is_moneyline(us_market()) is True


@pytest.mark.parametrize("slug,typ,v2", [
    ("tec-nfl-afcchamp-2027-01-31-w-balrav", "futures",
     "SPORTS_MARKET_TYPE_FUTURE"),
    ("astatc-nfl-passtds-2027-01-10-aarrod-16pt5tds", "futures",
     "SPORTS_MARKET_TYPE_FUTURE"),
    ("atc-nfl-sea-sf-series-2026-tie", "futures",
     "SPORTS_MARKET_TYPE_FUTURE"),
    ("aqc-nfl-2027-01-10-playoffq-ari", "futures",
     "SPORTS_MARKET_TYPE_FUTURE"),
    ("asc-nfl-atl-min-2026-11-29-pos-3pt5", "football_spread",
     "SPORTS_MARKET_TYPE_SPREAD"),
    ("tsc-nfl-atl-min-2026-11-29-44pt5", "football_total",
     "SPORTS_MARKET_TYPE_TOTAL"),
    ("aec-nfl-atl-min-2026-11-29-1h", "football_team_first_half_winner",
     "SPORTS_MARKET_TYPE_MONEYLINE"),
])
def test_is_moneyline_refuses_nfl_non_game_winner(slug, typ, v2):
    m = us_market(slug=slug, sportsMarketType=typ, sportsMarketTypeV2=v2)
    assert SH.is_moneyline(m) is False
    assert SH.fair_yes(m, [], now=0.0) is None


def test_pregame_discovery_never_admits_nfl_futures():
    """The venue lists ~3,600 futures/props whose scope token is also `nfl`
    (aachc-, astatc-, atc-, tec-, ...). Their gameStartTime is the season
    start, long past, so the pre-game window never admits them; non-sports
    prefixes are refused outright."""
    now = M.parse_start("2026-11-29T17:30:00Z")
    ev = {"markets": [
        us_market(),
        us_market(slug="atc-nfl-sea-sf-series-2026-tie",
                  sportsMarketType="futures",
                  gameStartTime="2026-09-10T00:00:00Z"),
        us_market(slug="astatc-nfl-passtds-2027-01-10-aarrod-16pt5tds",
                  sportsMarketType="futures",
                  gameStartTime="2026-09-10T00:00:00Z"),
        us_market(slug="tec-nfl-afcchamp-2027-01-31-w-balrav",
                  sportsMarketType="futures",
                  gameStartTime="2026-11-29T18:00:00Z"),
        us_market(slug="aachc-nfl-2027-01-10-1000recyds-abro",
                  sportsMarketType="futures",
                  gameStartTime="2026-11-29T18:00:00Z")]}
    assert [t["slug"] for t in M.pregame_targets([ev], now)] == [NFL]


# ------------------------------------------- international orientation
def test_intl_orientation_same_order_resolves_first_token():
    m = us_market()
    g = gamma({"nfl-atl-min-2026-11-29": [intl_market()]})
    assert XV.resolve_market(g, NFL, m) == "TOK_FIRST"


def test_intl_reversed_outcomes_are_refused_not_flipped():
    """A flipped listing would price YES off the other team: it must
    resolve to nothing (the guard then fails closed), never to a token."""
    m = us_market()
    g = gamma({"nfl-atl-min-2026-11-29": [
        intl_market(outcomes=("Vikings", "Falcons"))]})
    assert XV.resolve_market(g, NFL, m) is None


def test_intl_closed_or_missing_market_is_refused():
    m = us_market()
    assert XV.resolve_market(gamma({"nfl-atl-min-2026-11-29": [
        intl_market(closed=True)]}), NFL, m) is None
    assert XV.resolve_market(gamma({}), NFL, m) is None


def test_intl_slug_dated_differently_fails_closed():
    """LIVE 29 Nov: PMUS aec-nfl-ne-lac-2026-11-29 is international
    nfl-ne-lac-2026-11-30, and PMUS aec-nfl-car-tb-2026-11-30 is
    international nfl-car-tb-2026-12-01. The exact-slug lookup finds
    nothing; `nfl` is not a name-match league, so the market has no
    international fair and is not opened. It is never matched to another
    game."""
    assert "nfl" not in XV.NAME_MATCH_LEAGUES
    m = us_market(slug="aec-nfl-ne-lac-2026-11-29",
                  yes=("New England Patriots", "Patriots", "ne"),
                  no=("Los Angeles Chargers", "Chargers", "lac"))
    g = gamma({"nfl-ne-lac-2026-11-30": [
        intl_market(slug="nfl-ne-lac-2026-11-30",
                    outcomes=("Patriots", "Chargers"))]})
    assert XV.resolve_market(g, "aec-nfl-ne-lac-2026-11-29", m) is None


# ------------------------------------------------- sportsbook matching
def odds_event(home, away, start="2026-11-29T18:00:00Z", eid="e1"):
    return {"id": eid, "home_team": home, "away_team": away,
            "commence_time": start}


def test_sportsbook_names_are_full_names_and_match_exactly():
    m = us_market()
    assert SH.market_teams(m) == ("Atlanta Falcons", "Minnesota Vikings")
    ev = odds_event("Minnesota Vikings", "Atlanta Falcons")
    assert SH.match_event(m, [ev]) is ev


def test_shared_city_teams_are_not_confused():
    """Rams/Chargers share Los Angeles, Giants/Jets share New York."""
    m = us_market(slug="aec-nfl-ne-lac-2026-11-29",
                  yes=("New England Patriots", "Patriots", "ne"),
                  no=("Los Angeles Chargers", "Chargers", "lac"),
                  start="2026-11-29T21:05:00Z")
    rams = odds_event("Los Angeles Rams", "New England Patriots",
                      "2026-11-29T21:05:00Z")
    assert SH.match_event(m, [rams]) is None
    for mode in ("exact", "words"):
        assert SH.teams_match(("New York Giants", "Indianapolis Colts"),
                              "Indianapolis Colts", "New York Jets",
                              mode) is None
        assert SH.teams_match(("Los Angeles Chargers", "Los Angeles Rams"),
                              "Los Angeles Rams", "Los Angeles Chargers",
                              mode) == {
            "Los Angeles Chargers": "Los Angeles Chargers",
            "Los Angeles Rams": "Los Angeles Rams"}
    # nickname-only names (words mode) still pair one-to-one
    assert SH.teams_match(("Giants", "Jets"), "New York Jets",
                          "New York Giants", "words") == {
        "Giants": "New York Giants", "Jets": "New York Jets"}


def test_sportsbook_start_time_must_agree():
    m = us_market()
    late = odds_event("Minnesota Vikings", "Atlanta Falcons",
                      "2026-12-06T18:00:00Z")
    assert SH.match_event(m, [late]) is None
