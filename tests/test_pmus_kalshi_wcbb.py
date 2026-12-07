"""PMUS_KALSHI_WCBB (default off): PMUS wcbb moneylines priced against
Kalshi KXNCAAWBGAME, full-game-winner rule, unique match, fail closed.
Fixtures from the public listing, 2026-12-07."""
from src import pmus_sports_kalshi as K
from src import pmus_sports_live_fair as LF

EV = "KXNCAAWBGAME-26DEC07CHSOGASO"


def rule(w):
    return ("If %s wins the Charleston Southern vs Georgia Southern women's "
            "college basketball game originally scheduled for Dec 7, 2026, "
            "then the market resolves to Yes." % w)


def km(code, sub, r=None):
    return {"ticker": "%s-%s" % (EV, code), "event_ticker": EV,
            "yes_sub_title": sub, "rules_primary": r or rule(sub),
            "market_type": "binary", "status": "active"}


def side(long, desc, name, abbr):
    return {"long": long, "description": desc,
            "team": {"name": name, "alias": desc, "safeName": name,
                     "abbreviation": abbr.lower(),
                     "displayAbbreviation": abbr}}


PM = {"marketSides": [
    side(True, "Buccaneers", "Charleston Southern (W)", "CHSOU"),
    side(False, "Eagles", "Georgia Southern (W)", "GAS")],
    "gameStartTime": "2026-12-07T16:00:00Z"}
SLUG = "aec-wcbb-chsou-gas-2026-12-07"
KS_ = [km("GASO", "Georgia Southern"), km("CHSO", "Charleston Southern")]


def test_off_no_series(monkeypatch):
    monkeypatch.delenv("PMUS_KALSHI_WCBB", raising=False)
    assert K.series_of("wcbb") is None
    assert K.match(SLUG, PM, KS_) is None
    assert LF.kalshi_resolve(SLUG, PM, KS_) == {"why": "no_unique_match"}


def test_on_maps_long_side_and_game_rule(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_WCBB", "1")
    assert K.series_of("wcbb") == "KXNCAAWBGAME"
    assert K.match(SLUG, PM, KS_) == EV + "-CHSO"
    assert LF.kalshi_resolve(SLUG, PM, KS_) == {"ticker": EV + "-CHSO"}


def test_on_refuses_partial_game_rule(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_WCBB", "1")
    bad = [dict(k, rules_primary=k["rules_primary"].replace(
        "basketball game", "basketball game first half")) for k in KS_]
    assert LF.kalshi_resolve(SLUG, PM, bad) == {"why": "rule_not_full_game"}


def test_on_ambiguous_fails_closed(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_WCBB", "1")
    ev2 = "KXNCAAWBGAME-26DEC07CHSOGASO2"
    dup = KS_ + [dict(k, ticker=k["ticker"].replace(EV, ev2),
                      event_ticker=ev2) for k in KS_]
    assert K.match(SLUG, PM, dup) is None


def test_on_other_leagues_unchanged(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_WCBB", "1")
    assert K.series_of("cbb") == "KXNCAAMBGAME"
    assert K.series_of("nba") == "KXNBAGAME"


def test_on_state_abbreviation(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_WCBB", "1")
    ev = "KXNCAAWBGAME-26DEC07KENTMICH"
    ks = [{"ticker": ev + "-MICH", "event_ticker": ev,
           "yes_sub_title": "Michigan", "market_type": "binary"},
          {"ticker": ev + "-KENT", "event_ticker": ev,
           "yes_sub_title": "Kent St.", "market_type": "binary"}]
    pm = {"marketSides": [side(True, "Golden Flashes", "Kent State (W)",
                               "KENTST"),
                          side(False, "Wolverines", "Michigan (W)", "MICH")],
          "gameStartTime": "2026-12-07T17:00:00Z"}
    assert K.match("aec-wcbb-kentst-mich-2026-12-07", pm, ks) == ev + "-KENT"
    monkeypatch.delenv("PMUS_KALSHI_WCBB")
    K.SERIES["wcbb"] = "KXNCAAWBGAME"      # series forced, flag off:
    try:                                   # no State expansion
        assert K.match("aec-wcbb-kentst-mich-2026-12-07", pm, ks) is None
    finally:
        K.SERIES.pop("wcbb")
