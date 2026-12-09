"""PMUS_KALSHI_ATP_CHALLENGER (default off): ATP slugs priced against
Kalshi's Challenger match series, full-match-winner rule, fail closed."""
from src import pmus_sports_kalshi as K
from src import pmus_sports_live_fair as LF

RULE = ("If Radu David Turcanu wins the Luis Carlos Alvarez Valdes vs Radu "
        "David Turcanu professional men's tennis match in the 2026 ATP "
        "Challenger ..., then the market resolves to Yes.")
PM = {"marketSides": [
    {"long": True, "description": "Radu David Turcanu", "team": {}},
    {"long": False, "description": "Luis Carlos Alvarez Valdes",
     "team": {}}], "gameStartTime": "2026-12-07T15:00:00Z"}


def km(t, sub, rule=RULE):
    return {"ticker": t, "event_ticker": t.rsplit("-", 1)[0],
            "yes_sub_title": sub, "rules_primary": rule,
            "market_type": "binary", "status": "active"}


KS_ = [km("KXATPCHALLENGERMATCH-26DEC07ALVATUR-TUR", "Radu David Turcanu"),
       km("KXATPCHALLENGERMATCH-26DEC07ALVATUR-ALVA",
          "Luis Carlos Alvarez Valdes")]
SLUG = "aec-atp-radtur-luialv-2026-12-07"


def test_off_keeps_main_tour_series(monkeypatch):
    monkeypatch.delenv("PMUS_KALSHI_ATP_CHALLENGER", raising=False)
    assert K.series_of("atp") == "KXATPMATCH"
    assert K.match(SLUG, PM, KS_) is None


def test_on_maps_and_resolves_match_winner(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_ATP_CHALLENGER", "1")
    assert K.series_of("atp") == "KXATPCHALLENGERMATCH"
    assert K.match(SLUG, PM, KS_) == \
        "KXATPCHALLENGERMATCH-26DEC07ALVATUR-TUR"
    assert LF.kalshi_resolve(SLUG, PM, KS_) == {
        "ticker": "KXATPCHALLENGERMATCH-26DEC07ALVATUR-TUR"}


def test_on_refuses_set_or_non_match_rule(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_ATP_CHALLENGER", "1")
    bad = [dict(k, rules_primary=RULE.replace("match in", "set 1 match in"))
           for k in KS_]
    assert "why" in LF.kalshi_resolve(SLUG, PM, bad)


def test_on_main_tour_match_fails_closed(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_ATP_CHALLENGER", "1")
    other = [km("KXATPCHALLENGERMATCH-26DEC07FOOBAR-FOO", "Foo Bar"),
             km("KXATPCHALLENGERMATCH-26DEC07FOOBAR-BAR", "Baz Qux")]
    assert K.match(SLUG, PM, other) is None
