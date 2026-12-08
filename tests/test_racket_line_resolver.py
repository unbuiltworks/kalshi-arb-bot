"""PMUS_RACKET_LINES: tennis / table-tennis line markets (total sets, set
winner) resolved to an intl token without the moneyline being a target.
Slug shapes are the real ones recorded on the 28 Nov rewards page
(data/pmus_crypto_rewards_20261129/rewards_page_programmes_20261128.json).
The intl side is a FAKE event: its type names are unverified (see
racket_intl_types). Nothing here reaches a venue."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_market_types as MT
from src import pmus_sports_xv as XV

TS = "tsc-setkameua-chaboh-rodole-2026-11-28-st-3pt5"
TS_DH = "tsc-setkameua-melval-rezrom-2026-11-28-dh2-st-4pt5"
SW1 = "astatc-setkameua-chaboh-rodole-2026-11-28-sw1"
SW2 = "astatc-setkamemd-ciumir-melvla-2026-11-28-sw2"
ES = "astatc-atp-alezve-lucdar-2026-09-07-es-3-0"
SIB = "aec-setkameua-chaboh-rodole-2026-11-28"
START = "2026-11-28T10:00:00Z"


def test_racket_spec_real_shapes():
    s = MT.racket_spec(TS)
    assert s["kind"] == "total_sets" and s["line"] == D("3.5")
    assert s["sibling"] == SIB
    d = MT.racket_spec(TS_DH)
    assert d["line"] == D("4.5") and \
        d["sibling"] == "aec-setkameua-melval-rezrom-2026-11-28-dh2"
    assert MT.racket_spec(SW2)["set"] == 2
    for bad, why in ((ES, "racket_shape_unverified"),
                     ("asc-nfl-atl-min-2026-11-29-neg-10pt5",
                      "racket_league_unsupported"),
                     (SIB, "racket_slug_unparsed")):
        with pytest.raises(MT.Refusal) as e:
            MT.racket_spec(bad)
        assert e.value.why == why


def pm_sibling():
    return {"slug": SIB, "closed": False, "gameStartTime": START,
            "outcomes": json.dumps(["Chabanov Bohdan", "Rodin Oleh"]),
            "marketSides": [{"long": True, "description": "Chabanov Bohdan"},
                            {"long": False, "description": "Rodin Oleh"}]}


def intl_event(ts_type="tennis_set_totals", line="3.5",
               swap_set=False):
    es = "setkameua-bohd-oleh-2026-11-28"
    names = ["Oleh Rodin", "Bohdan Chabanov"] if swap_set else \
        ["Bohdan Chabanov", "Oleh Rodin"]
    return {"slug": es, "closed": False, "startTime": START, "markets": [
        {"slug": es, "sportsMarketType": "moneyline", "closed": False,
         "gameStartTime": START,
         "outcomes": json.dumps(["Bohdan Chabanov", "Oleh Rodin"]),
         "clobTokenIds": json.dumps(["ml-a", "ml-b"])},
        {"slug": es + "-total", "sportsMarketType": ts_type, "line": line,
         "closed": False,
         "outcomes": json.dumps(["Over %s" % line, "Under %s" % line]),
         "clobTokenIds": json.dumps(["over-tok", "under-tok"])},
        {"slug": es + "-set1", "closed": False,
         "sportsMarketType": "tennis_first_set_winner",
         "outcomes": json.dumps(names),
         "clobTokenIds": json.dumps(["s1-x", "s1-y"])},
        {"slug": es + "-set2", "closed": False, "line": 2,
         "sportsMarketType": "tennis_set_winner",
         "outcomes": json.dumps(names),
         "clobTokenIds": json.dumps(["s2-x", "s2-y"])}]}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("PMUS_RACKET_LINES", "1")
    monkeypatch.setenv("PMUS_INTL_PARTICIPANT_MATCH", "1")


def run(slug, pm, ev, calls=None):
    def gamma(path):
        if calls is not None:
            calls.append(path)
        return {"events": [ev]} if path.startswith("/public-search") else []

    def pmg(path):
        assert path == "/v1/market/slug/" + SIB
        return {"market": pm_sibling()}
    return XV.resolve_racket_line(gamma, pmg, slug, pm)


def line_mkt(o0="Over", o1="Under", line="3.5"):
    return {"closed": False, "line": line, "outcomes": json.dumps([o0, o1])}


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("PMUS_RACKET_LINES", raising=False)
    assert run(TS, line_mkt(), intl_event()) is None


def test_total_sets_over_and_under(on):
    assert run(TS, line_mkt(), intl_event()) == "over-tok"
    assert run(TS, line_mkt("Under", "Over"), intl_event()) == "under-tok"


@pytest.mark.parametrize("pm, ev", [
    (line_mkt(line="4.5"), intl_event()),          # PMUS line != slug
    (line_mkt(), intl_event(line="4.5")),          # intl line differs
    (line_mkt(), intl_event(ts_type="spreads")),   # unaccepted intl type
    (line_mkt("Yes", "No"), intl_event()),         # unreadable PMUS side
])
def test_total_sets_fail_closed(on, pm, ev):
    assert run(TS, pm, ev) is None


def test_set_winner_by_names_either_order(on):
    pm = {"closed": False,
          "outcomes": json.dumps(["Chabanov Bohdan", "Rodin Oleh"])}
    assert run(SW1, pm, intl_event()) == "s1-x"
    assert run(SW1, pm, intl_event(swap_set=True)) == "s1-y"
    # set 2: tennis_set_winner with line 2 (never the set-1 market)
    assert run(SW1.replace("sw1", "sw2"), pm, intl_event()) == "s2-x"
    assert run(SW1.replace("sw1", "sw3"), pm, intl_event()) is None


def test_moneyline_need_not_be_a_target(on):
    """Only the line slug is given; the sibling is read, not required as a
    slate target, and its own token is never returned."""
    calls = []
    assert run(TS, line_mkt(), intl_event(), calls) == "over-tok"
    assert any(c.startswith("/public-search") for c in calls)


def test_guard_uses_racket_resolver(on):
    g = XV.IntlGuard(lambda p: {"market": line_mkt()} if TS in p else
                     {"market": pm_sibling()},
                     lambda p: {"events": [intl_event()]}
                     if p.startswith("/public-search") else [],
                     max_age_s=20.0)
    g._resolve_one(TS)
    assert g.token(TS) == "over-tok"


def test_atp_singles_exact_slug_real_intl_shape(on):
    """Intl market as read 2026-12-08 (public gamma, keyless):
    atp-cina-blanc-2026-12-09-set-totals-2pt5, tennis_set_totals, line 2.5,
    outcomes "Over 2.5"/"Under 2.5". The PMUS slug follows the recorded
    tsc-...-st-NptN shape."""
    es = "atp-cina-blanc-2026-12-09"
    ev = {"slug": es, "closed": False, "markets": [
        {"slug": es + "-set-totals-2pt5", "sportsMarketType":
         "tennis_set_totals", "line": 2.5, "closed": False,
         "outcomes": json.dumps(["Over 2.5", "Under 2.5"]),
         "clobTokenIds": json.dumps(["o25", "u25"])},
        {"slug": es + "-match-total-21pt5", "sportsMarketType":
         "tennis_match_totals", "line": 21.5, "closed": False,
         "outcomes": json.dumps(["Over", "Under"]),
         "clobTokenIds": json.dumps(["g-o", "g-u"])}]}

    def gamma(path):
        assert path == "/events?slug=" + es
        return [ev]
    pm = {"closed": False, "line": "2.5",
          "outcomes": json.dumps(["Under", "Over"])}
    assert XV.resolve_racket_line(
        gamma, lambda p: None, "tsc-atp-cina-blanc-2026-12-09-st-2pt5",
        pm) == "u25"
    # a 3.5 PMUS line finds no intl twin
    assert XV.resolve_racket_line(
        gamma, lambda p: None, "tsc-atp-cina-blanc-2026-12-09-st-3pt5",
        dict(pm, line="3.5")) is None
