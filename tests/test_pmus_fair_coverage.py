"""Fair coverage for table tennis / UTR / doubles (2 Dec 2026).

Fixtures: tests/fixtures/fair_coverage_20261202.json (read-only public
GETs on 2026-12-02, trimmed). Every new path is default OFF:
  PMUS_INTL_PARTICIPANT_MATCH       intl mapping by participants + start
  PMUS_INTL_SNAPSHOT_REJECT_BACKOFF_S  snapshot budget not spent on books
                                    refused for their content
  PMUS_KALSHI_DOUBLES               atpdb -> Kalshi ATP Challenger doubles
"""
import copy
import json
import os

import pytest

from src import pmus_sports_kalshi as K
from src import pmus_sports_live_fair as LF
from src import pmus_sports_xv as XV

FX = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures",
                                 "fair_coverage_20261202.json")))
TT = "aec-setkameua-zaiboh-volole-2026-12-02"
UTR = "aec-utr-chaand-lacisa-2026-12-01"
DB = "aec-atpdb-ambrogfarjat-oli200rodrig-2026-11-29"


def _gamma(by_q):
    """gamma_get over the recorded search results; /markets and /events by
    slug return nothing (the real answer for these PMUS slugs)."""
    calls = []

    def get(path):
        calls.append(path)
        if path.startswith("/public-search?"):
            import urllib.parse
            q = urllib.parse.parse_qs(path.split("?", 1)[1])["q"][0]
            return {"events": copy.deepcopy(by_q.get(q.lower(), []))}
        return []
    get.calls = calls
    return get


GAMMA = {"zaika": FX["intl_search"]["Zaika"],
         "volynets": FX["intl_search"]["Zaika"],
         "chacon": FX["intl_search"]["Chacon"],
         "ambrogi": FX["intl_search"]["Ambrogi"]}


def _tok(ev_slug, i):
    for evs in FX["intl_search"].values():
        for e in evs:
            if e["slug"] == ev_slug:
                return json.loads(e["markets"][0]["clobTokenIds"])[i]
    raise KeyError(ev_slug)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("PMUS_INTL_PARTICIPANT_MATCH", "1")
    monkeypatch.delenv("PMUS_INTL_PARTICIPANT_LEAGUES", raising=False)
    monkeypatch.delenv("PMUS_INTL_PARTICIPANT_START_TOL_S", raising=False)
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "0")


# ------------------------------------------------ participant matching
def test_flag_off_live_markets_stay_unmapped(monkeypatch):
    monkeypatch.delenv("PMUS_INTL_PARTICIPANT_MATCH", raising=False)
    for s in (TT, UTR, DB):
        assert XV.resolve_market(_gamma(GAMMA), s, FX["pmus"][s]) is None


def test_table_tennis_maps_the_one_match_at_that_start(on):
    g = _gamma(GAMMA)
    # Zaika plays four intl matches that day; only the 17:00 one is
    # Zaika v Volynets
    assert XV.resolve_market(g, TT, FX["pmus"][TT]) == \
        _tok("setkameua-bohd-volynet-2026-12-02", 0)


def test_utr_maps_despite_reversed_name_order(on):
    # PMUS "Chacon, Andrea" == intl "Andrea Chacon"; same start 17:00
    assert XV.resolve_market(_gamma(GAMMA), UTR, FX["pmus"][UTR]) == \
        _tok("utr-chacon-lacy-2026-12-01", 0)


def test_atp_doubles_listing_date_and_disambiguator(on):
    # PMUS slug date 11-29 (listing) vs intl 12-01; start 16:00 vs 16:20;
    # "Oliveira B (2002)" vs "Oliveira"
    assert XV.resolve_market(_gamma(GAMMA), DB, FX["pmus"][DB]) == \
        _tok("atp-doubles-ambrfar-olivrod-2026-12-01", 0)


def test_swapped_intl_order_takes_the_second_token(on):
    pm = copy.deepcopy(FX["pmus"][TT])
    pm["outcomes"] = json.dumps(["Volynets Oleh", "Zaika Bohdan"])
    a, b = pm["marketSides"]
    a["long"], b["long"] = False, True
    pm["marketSides"] = [b, a]
    assert XV.resolve_market(_gamma(GAMMA), TT, pm) == \
        _tok("setkameua-bohd-volynet-2026-12-02", 1)


def test_start_time_outside_tolerance_fails_closed(on):
    pm = copy.deepcopy(FX["pmus"][TT])
    pm["gameStartTime"] = "2026-12-02T17:15:00Z"     # > 600 s for TT
    assert XV.resolve_market(_gamma(GAMMA), TT, pm) is None
    pm["gameStartTime"] = None
    assert XV.resolve_market(_gamma(GAMMA), TT, pm) is None


def test_two_candidates_is_ambiguous(on):
    evs = copy.deepcopy(GAMMA["zaika"])
    twin = copy.deepcopy([e for e in evs if
                          e["slug"] == "setkameua-bohd-volynet-2026-12-02"][0])
    twin["slug"] = twin["markets"][0]["slug"] = \
        "setkameua-bohd-volynet-2026-12-02-g2"
    twin["markets"][0]["clobTokenIds"] = json.dumps(["9", "8"])
    evs.append(twin)
    assert XV.resolve_market(_gamma({"zaika": evs}), TT,
                             FX["pmus"][TT]) is None


def test_wrong_opponent_prefix_closed_and_type_refused(on):
    pm = copy.deepcopy(FX["pmus"][TT])
    pm["outcomes"] = json.dumps(["Zaika Bohdan", "Volynets Ivan"])
    pm["marketSides"][1]["description"] = "Volynets Ivan"
    assert XV.resolve_market(_gamma(GAMMA), TT, pm) is None
    evs = copy.deepcopy(GAMMA["zaika"])
    for e in evs:
        e["slug"] = "x" + e["slug"]
        e["markets"][0]["slug"] = e["slug"]
    assert XV.resolve_market(_gamma({"zaika": evs}), TT,
                             FX["pmus"][TT]) is None
    evs = copy.deepcopy(GAMMA["zaika"])
    for e in evs:
        e["markets"][0]["sportsMarketType"] = "set_winner"
    assert XV.resolve_market(_gamma({"zaika": evs}), TT,
                             FX["pmus"][TT]) is None
    evs = copy.deepcopy(GAMMA["zaika"])
    for e in evs:
        e["markets"][0]["closed"] = True
    assert XV.resolve_market(_gamma({"zaika": evs}), TT,
                             FX["pmus"][TT]) is None


def test_league_allowlist_and_esports_never_mapped(on, monkeypatch):
    monkeypatch.setenv("PMUS_INTL_PARTICIPANT_LEAGUES", "utr,cs2")
    assert XV.participant_leagues() == ("utr",)
    assert XV.resolve_market(_gamma(GAMMA), TT, FX["pmus"][TT]) is None
    assert XV.resolve_market(_gamma(GAMMA), UTR, FX["pmus"][UTR])
    assert "cs2" not in XV.PARTICIPANT_PREFIX


def test_name_keys():
    assert XV._person_key("Chacon, Andrea") == XV._person_key("Andrea Chacon")
    assert XV._person_key("Daeun (2005) Lee") == ("daeun", "lee")
    assert XV._person_key("Lee") is None
    assert XV._pair_key("Oliveira B (2002) / Rodrigues N") == \
        ("oliveira", "rodrigues")
    assert XV._pair_key("Ayala L / Larraya Guidi S A") == \
        ("ayala", "larrayaguidi")
    assert XV._same_side(("ayala", "larrayaguidi"), ("ayala", "guidi"), True)
    assert not XV._same_side(("ayala", "x"), ("ayala", "guidi"), True)


# --------------------------------------------- snapshot reject backoff
T0 = 1.8e9


class Clock:
    t = T0

    def __call__(self):
        return self.t


def _guard(n_bad, backoff):
    ck = Clock()
    g = XV.IntlGuard(lambda p: {}, lambda p: {}, max_age_s=20.0)
    g.intl = XV.IntlBook(clock=ck)
    g.snap_cfg = dict(g.snap_cfg, reject_backoff_s=backoff)
    for i in range(n_bad):
        g.resolved["bad%d" % i] = "B%d" % i
    g.resolved["good"] = "G"
    g.track(list(g.resolved))
    calls = []

    def get(tok):
        calls.append(tok)
        if tok == "G":
            return {"asset_id": "G", "timestamp": str(int(ck.t * 1000)),
                    "bids": [{"price": "0.52", "size": "10"}],
                    "asks": [{"price": "0.54", "size": "10"}]}
        return {"asset_id": tok, "timestamp": str(int(ck.t * 1000)),
                "bids": [{"price": "0.30", "size": "10"}],
                "asks": [{"price": "0.57", "size": "10"}]}   # wide
    g.snapshot_get = get
    # the good book was seen once on the socket, then went quiet
    g.intl.ingest({"event_type": "book", "asset_id": "G",
                   "bids": [{"price": "0.52", "size": "10"}],
                   "asks": [{"price": "0.54", "size": "10"}]})
    return g, ck, calls


def _run(g, ck, seconds):
    for _ in range(int(seconds / 2)):
        ck.t += 2
        g.snapshot_once()


def test_refused_books_starve_a_valid_quiet_book_without_backoff():
    g, ck, calls = _guard(n_bad=9, backoff=0.0)
    _run(g, ck, 120)
    assert "G" not in calls                    # the pre-existing defect
    assert g.intl.fresh("G", 20.0) is None


def test_backoff_lets_the_valid_book_be_reconfirmed():
    g, ck, calls = _guard(n_bad=9, backoff=60.0)
    _run(g, ck, 120)
    assert "G" in calls
    assert g.intl.fresh("G", 20.0) is not None
    assert g.stats.get("snap_backoff_skip", 0) > 0
    # each refused book is fetched at most once per backoff window
    assert max(calls.count("B%d" % i) for i in range(9)) <= 3


def test_backoff_default_is_off():
    assert float(XV.IntlGuard.snap_cfg["reject_backoff_s"]) == 0.0


# ---------------------------------------------------- Kalshi doubles
def test_kalshi_doubles_flag_off_unmapped(monkeypatch):
    monkeypatch.delenv("PMUS_KALSHI_DOUBLES", raising=False)
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "0")
    assert K.series_of("atpdb") is None
    assert K.match(DB, FX["pmus"][DB], FX["kalshi_atpchdb"]) is None


def test_kalshi_doubles_maps_the_long_side(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_DOUBLES", "1")
    monkeypatch.setenv("PMUS_RN1_REWARD_LED_FAIR", "0")
    assert K.series_of("atpdb") == "KXATPCHALLENGERDOUBLES"
    assert K.series_of("nba") == "KXNBAGAME"
    tk = K.match(DB, FX["pmus"][DB], FX["kalshi_atpchdb"])
    assert tk == "KXATPCHALLENGERDOUBLES-26DEC02AMBFAROLIROD-AMBFAR"
    got = LF.kalshi_resolve(DB, FX["pmus"][DB], FX["kalshi_atpchdb"])
    assert got == {"ticker": tk}               # full-match rule accepted


def test_kalshi_doubles_refuses_a_wrong_partner(monkeypatch):
    monkeypatch.setenv("PMUS_KALSHI_DOUBLES", "1")
    rows = copy.deepcopy(FX["kalshi_atpchdb"])
    for r in rows:
        r["yes_sub_title"] = r["yes_sub_title"].replace("Farjat", "Farah")
    assert K.match(DB, FX["pmus"][DB], rows) is None
