"""ATP/WTA doubles mapping defects found in the 2 Dec 2026 live validation
(analysis/l5/sports/ESPORTS_DOUBLES_TT_COVERAGE_20261202.md). Each case is
a real PMUS / intl / Kalshi naming seen live that day; flags default OFF:
  PMUS_INTL_PARTICIPANT_MATCH  intl matching by participants + start
  PMUS_KALSHI_DOUBLES          atpdb -> KXATPCHALLENGERDOUBLES
"""
import copy
import json

import pytest

from src import pmus_sports_kalshi as K
from src import pmus_sports_xv as XV


def pm(slug, a, b, start):
    return {"slug": slug, "outcomes": json.dumps([a, b]),
            "marketSides": [{"description": a, "long": True,
                             "team": {"name": a}},
                            {"description": b, "long": False,
                             "team": {"name": b}}],
            "gameStartTime": start, "closed": False,
            "sportsMarketType": "tennis_match_winner"}


def ev(slug, a, b, start, toks=("T0", "T1")):
    return {"slug": slug, "closed": False, "startTime": start,
            "markets": [{"slug": slug, "sportsMarketType": "moneyline",
                         "outcomes": json.dumps([a, b]),
                         "clobTokenIds": json.dumps(list(toks)),
                         "gameStartTime": start, "closed": False}]}


def gamma(events):
    def g(path):
        if path.startswith("/public-search?"):
            return {"events": copy.deepcopy(events)}
        return []
    return g


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("PMUS_INTL_PARTICIPANT_MATCH", "1")
    monkeypatch.delenv("PMUS_INTL_PARTICIPANT_LEAGUES", raising=False)
    monkeypatch.delenv("PMUS_INTL_PARTICIPANT_START_TOL_S", raising=False)
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "0")


S = "aec-atpdb-x-y-2026-12-03"


@pytest.mark.parametrize("pa,pb,ia,ib,istart", [
    # compound surname, intl keeps the FIRST word; order of play 2 h apart
    ("Arias B / Carou I", "Couto Loureiro J V / Leite W",
     "Arias/Carou", "Leite/Couto", "2026-12-03 13:00:00+00"),
    # compound surname, intl keeps the LAST word
    ("Maxted L / Wiskandt M", "Forcano Aparicio I / Mansilla Diez M",
     "Maxted/Wiskandt", "Forcano/Diez", "2026-12-03 15:30:00+00"),
    # hyphenated surname
    ("Barrientos N / Reyes-Varela M", "Gomez J S / Urrea A",
     "Barrientos/Reyes", "Gomez/Urrea", "2026-12-03 15:15:00+00"),
    # two-letter initials in capitals ("PE")
    ("Tsitsipas P / Tsitsipas PE", "Haddorff T / Maes S",
     "Tsitsipas/Tsitsipas", "Haddorff/Maes", "2026-12-03 16:00:00+00"),
    # transliteration, one letter apart
    ("Belozertsev N / Melnic V", "Bianchi J J / Sheehy J",
     "Bilozertsev/Melnic", "Bianchi/Sheehy", "2026-12-03 15:20:00+00"),
    ("Uzhylovskyi V / Volpi G", "Giovannini F / Giovannini U M",
     "Uzhylovsky/Volpi", "Giovannini/Giovannini", "2026-12-03 15:40:00+00"),
])
def test_live_doubles_names_map(on, pa, pb, ia, ib, istart):
    m = pm(S, pa, pb, "2026-12-03T15:00:00Z")
    e = ev("atp-doubles-a-b-2026-12-01", ia, ib, istart)
    assert XV.resolve_market(gamma([e]), S, m) == "T0"
    # swapped intl order -> the token that pays PMUS YES
    e2 = ev("atp-doubles-a-b-2026-12-01", ib, ia, istart, ("U0", "U1"))
    assert XV.resolve_market(gamma([e2]), S, m) == "U1"


@pytest.mark.parametrize("pa,ia", [
    # both partners only "one letter apart": refused
    ("Belozertsev N / Melnikov V", "Bilozertsev/Melnikow"),
    # short surname: no one-letter rule below 7 letters
    ("Smith N / Melnic V", "Smyth/Melnic"),
    # a different first word is not a compound of the other
    ("Arias B / Carou I", "Arias/Carvalho"),
])
def test_doubles_near_misses_refused(on, pa, ia):
    m = pm(S, pa, "Gomez J S / Urrea A", "2026-12-03T15:00:00Z")
    e = ev("atp-doubles-a-b-2026-12-01", ia, "Gomez/Urrea",
           "2026-12-03 15:00:00+00")
    assert XV.resolve_market(gamma([e]), S, m) is None


def test_doubles_start_tolerance_is_three_hours(on):
    m = pm(S, "Arias B / Carou I", "Couto Loureiro J V / Leite W",
           "2026-12-03T15:00:00Z")
    e = ev("atp-doubles-a-b-2026-12-01", "Arias/Carou", "Leite/Couto",
           "2026-12-03 11:30:00+00")                 # 3.5 h earlier
    assert XV.resolve_market(gamma([e]), S, m) is None


def test_doubles_flag_off_unmapped(monkeypatch):
    monkeypatch.delenv("PMUS_INTL_PARTICIPANT_MATCH", raising=False)
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "0")
    m = pm(S, "Arias B / Carou I", "Couto Loureiro J V / Leite W",
           "2026-12-03T15:00:00Z")
    e = ev("atp-doubles-a-b-2026-12-01", "Arias/Carou", "Leite/Couto",
           "2026-12-03 13:00:00+00")
    assert XV.resolve_market(gamma([e]), S, m) is None


def test_pair_key_keeps_old_shape():
    assert XV._pair_key("Tsitsipas P / Tsitsipas PE") == \
        ("tsitsipas", "tsitsipas")
    assert XV._pair_key("Alves M / Andrade Da Silva L") == \
        ("alves", "andradedasilva")
    assert XV._pair_words("Couto Loureiro J V / Leite W") == \
        (("couto", "loureiro"), ("leite",))


# ----------------------------------------------- Kalshi postponed match
KROWS = [
    {"ticker": "KXATPCHALLENGERDOUBLES-26DEC02KAJMASJONJON-KAJMAS",
     "event_ticker": "KXATPCHALLENGERDOUBLES-26DEC02KAJMASJONJON",
     "yes_sub_title": "Karlo Kajin / Nikita Mashtakov",
     "market_type": "binary",
     "rules_primary": "If Karlo Kajin / Nikita Mashtakov wins the Kajin / "
     "Mashtakov vs Jones / Jones professional tennis match in the 2026 ATP "
     "Challenger Hersonissos Round Of 16 after a ball has been played, "
     "then the market resolves to Yes."},
    {"ticker": "KXATPCHALLENGERDOUBLES-26DEC02KAJMASJONJON-JONJON",
     "event_ticker": "KXATPCHALLENGERDOUBLES-26DEC02KAJMASJONJON",
     "yes_sub_title": "Alex Jones / Miles Jones",
     "market_type": "binary",
     "rules_primary": "If Alex Jones / Miles Jones wins the Kajin / "
     "Mashtakov vs Jones / Jones professional tennis match ..."}]
KS_SLUG = "aec-atpdb-kajinmashta-jonesjones-2026-11-29"


def test_kalshi_keeps_a_postponed_match_under_its_original_date(monkeypatch):
    """LIVE 2026-12-02: PMUS starts it 2026-12-03T10:20Z; Kalshi files it
    under 26DEC02 (originally scheduled)."""
    m = pm(KS_SLUG, "Kajin K / Mashtakov N", "Jones A / Jones M",
           "2026-12-03T10:20:00Z")
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "0")
    monkeypatch.delenv("PMUS_KALSHI_DOUBLES", raising=False)
    assert K.match(KS_SLUG, m, KROWS) is None
    monkeypatch.setenv("PMUS_KALSHI_DOUBLES", "1")
    assert K.match(KS_SLUG, m, KROWS) == \
        "KXATPCHALLENGERDOUBLES-26DEC02KAJMASJONJON-KAJMAS"


def test_kalshi_previous_day_is_doubles_only(monkeypatch):
    """The extra date is never added for other leagues."""
    monkeypatch.setenv("PMUS_KALSHI_DOUBLES", "1")
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "0")
    rows = [dict(r, event_ticker=r["event_ticker"].replace(
        "KXATPCHALLENGERDOUBLES", "KXNBAGAME"),
        ticker=r["ticker"].replace("KXATPCHALLENGERDOUBLES", "KXNBAGAME"))
        for r in KROWS]
    m = pm("aec-nba-kaj-jon-2026-12-03", "Kajin", "Jones",
           "2026-12-03T10:20:00Z")
    assert K.match("aec-nba-kaj-jon-2026-12-03", m, rows) is None
