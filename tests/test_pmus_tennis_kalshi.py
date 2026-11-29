"""Kalshi tennis fair (src/pmus_tennis_kalshi.py, default OFF)."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_tennis_kalshi as K

US_DESC = ("This market will settle to the winner of the Robert Guna vs Cem "
           "Ilkel ATP match. If the match does not begin due to a walkover, "
           "withdrawal, or cancellation, the market will settle to the last "
           "fair market price. If a player retires or is disqualified during "
           "the match, the market will settle to the official winner of the "
           "match.")
SLUG = "aec-atp-robgun-cemilk-2026-11-29"
PRIM = ("If {y} wins the Guna vs Ilkel professional tennis match in the 2026 "
        "ATP Challenger Chisinau after a ball has been played, then the "
        "market resolves to Yes.")
SEC_FAIR = ("If the match does not occur (signaled by a ball being played) "
            "due to a player injury, walkover, forfeiture, or any other "
            "cancellation (all before the match starts), the market will "
            "resolve to a fair price in accordance with the rules.")
SEC_HALF = ("If the match does not occur (signaled by a ball being played) "
            "due to a player injury, walkover, forfeiture, or any other "
            "cancellation (all before the match starts), all markets will "
            "resolve to $0.50.")


def pm(yes="Robert Guna", no="Cem Ilkel", start="2026-11-29T13:30:00Z",
       desc=US_DESC):
    return {"outcomes": json.dumps([yes, no]), "description": desc,
            "gameStartTime": start, "sportsMarketType": "tennis_match_winner",
            "marketSides": [{"long": True, "team": {"name": yes}},
                            {"long": False, "team": {"name": no}}]}


COMP = {"KXATPCHALLENGERMATCH": "ATP Challenger", "KXATPMATCH": "ATP Paris",
        "KXITFMATCH": "ITF", "KXITFWMATCH": "ITF"}


def kev(names=("Cem Ilkel", "Robert Guna"), ser="KXATPCHALLENGERMATCH",
        day="26NOV29", sec=SEC_FAIR, status="active", prim=None, occ=None,
        comp=None, suffix="GUNILK"):
    evt = f"{ser}-{day}{suffix}"
    if prim is None:
        prim = PRIM if "CHALLENGER" in ser else \
            PRIM.replace("ATP Challenger", "ITF M25")
    if occ is None:
        # the US start (13:30Z) + the verified 3 h Kalshi offset
        occ = "20%s-11-%sT16:30:00Z" % (day[:2], day[5:7])
    comp = COMP.get(ser, "") if comp is None else comp
    return {"event_ticker": evt,
            "product_metadata": {"competition": comp} if comp else {},
            "markets": [
        {"ticker": f"{evt}-{n.split()[-1][:3].upper()}", "yes_sub_title": n,
         "status": status, "rules_primary": prim.format(y=n),
         "rules_secondary": sec, "occurrence_datetime": occ}
        for n in names]}


def test_maps_both_full_names_one_to_one_in_either_order():
    assert K.resolve(SLUG, pm(), [kev()]) == \
        "KXATPCHALLENGERMATCH-26NOV29GUNILK-GUN"
    assert K.resolve(SLUG, pm(), [kev(("Robert Guna", "Cem Ilkel"))]) == \
        "KXATPCHALLENGERMATCH-26NOV29GUNILK-GUN"


@pytest.mark.parametrize("events,why", [
    ([kev(("R. Guna", "Cem Ilkel"))], "kalshi_not_listed"),     # surname only
    ([kev(("Robert Guna", "Other Player"))], "kalshi_not_listed"),
    ([kev(day="26NOV27")], "kalshi_start_drift"),              # date
    ([kev(day="26NOV26")], "kalshi_not_listed"),               # > 2 days
    ([kev(ser="KXITFMATCH")], "kalshi_not_listed"),            # wrong series
    ([kev(), kev(day="26NOV30")], "kalshi_ambiguous_2"),
    ([kev(sec=SEC_HALF)], "kalshi_walkover_pays_otherwise"),
    ([kev(sec="nothing")], "kalshi_walkover_clause_missing"),
    ([kev(status="closed")], "kalshi_not_listed"),
])
def test_refuses_anything_not_exact(events, why):
    info = {}
    assert K.resolve(SLUG, pm(), events, info) is None
    assert info["why"] == why


def test_refuses_unverified_us_text_doubles_and_unmapped_leagues():
    info = {}
    assert K.resolve(SLUG, pm(desc="settles to the winner"), [kev()],
                     info) is None and info["why"] == "us_settlement_unverified"
    assert K.resolve("aec-utr-robgun-cemilk-2026-11-29", pm(), [kev()],
                     info) is None
    assert K.resolve("aec-atpdb-a-b-2026-11-29", pm(), [kev()], info) is None


def test_itf_is_in_play_only(monkeypatch):
    # ITF has no verified start offset (refused live); the in-play-only
    # rule is exercised with one supplied here
    monkeypatch.setitem(K.START_OFFSET, "KXITFMATCH", K.timedelta(hours=3))
    slug = "aec-itfme-robgun-cemilk-2026-11-29"
    info = {}
    assert K.resolve(slug, pm(desc=US_DESC.replace("ATP", "ITF")),
                     [kev(ser="KXITFMATCH", sec=SEC_HALF)],
                     info) and info["in_play_only"] is True
    q = {"bid": .5, "ask": .51, "bid_size": 500, "ask_size": 500, "t": 100}
    assert K.fair(q, 100, .5, .51, live=False, in_play_only=True)[1] == \
        "kalshi_walkover_rule_differs_prematch"
    assert K.fair(q, 100, .5, .51, live=True, in_play_only=True)[0]


def test_fair_gates_and_band_at_least_half_the_spread():
    q = {"bid": .60, "ask": .62, "bid_size": 500, "ask_size": 500, "t": 100}
    f, why = K.fair(q, 101, .60, .62, live=True, in_play_only=False)
    assert why is None and abs(f["lo"] - .60) < 1e-9 and \
        abs(f["hi"] - .62) < 1e-9
    q1 = dict(q, ask=.605)
    f, _ = K.fair(q1, 101, .60, .62, live=True, in_play_only=False)
    assert abs(f["hi"] - f["lo"] - 0.01) < 1e-9          # MIN_BAND floor
    for qq, now, ub, ua, why in [
            (None, 100, .6, .62, "kalshi_no_quote"),
            (q, 106, .6, .62, "kalshi_stale"),
            (dict(q, ask=.64), 100, .6, .62, "kalshi_wide"),
            (dict(q, bid_size=50), 100, .6, .62, "kalshi_thin"),
            (dict(q, bid=.0, ask=.02), 100, .0, .02, "kalshi_one_sided"),
            (dict(q, bid=.96, ask=.97), 100, .96, .97,
             "kalshi_fair_outside_band"),
            (q, 100, None, None, "us_book_unreadable"),
            (q, 100, .37, .39, "kalshi_venues_disagree")]:
        assert K.fair(qq, now, ub, ua, live=True, in_play_only=False) == \
            (None, why)


def test_reader_maps_polls_and_prices_from_public_gets_only():
    calls = []

    def get(path):
        calls.append(path)
        if path.startswith("/events?series_ticker=KXATPCHALLENGERMATCH"):
            return {"events": [kev()]}
        if path.startswith("/events"):
            return {"events": []}
        return {"markets": [{"ticker": "KXATPCHALLENGERMATCH-26NOV29GUNILK-GUN",
                             "status": "active", "yes_bid_dollars": "0.78",
                             "yes_ask_dollars": "0.79",
                             "yes_bid_size_fp": "900",
                             "yes_ask_size_fp": "800"}]}
    r = K.Reader(get, clock=lambda: 50.0)
    r.note(SLUG, pm())
    r.poll_once()
    f, why = r.fair(SLUG, .78, .79, live=True)
    assert why is None and abs(f["mid"] - .785) < 1e-9
    assert all(c.startswith(("/events?", "/markets?tickers=")) for c in calls)
    assert r.fair("aec-atp-x-y-2026-11-29", .5, .51, live=True)[1] == \
        "kalshi_unmapped"


def test_engine_hook_off_by_default_and_only_fills_a_missing_intl_fair(
        monkeypatch):
    from src import pmus_sports_two_sided as M

    class R:
        def fair(self, slug, ub, ua, live):
            if not live:
                return None, "kalshi_walkover_rule_differs_prematch"
            return {"mid": .7, "lo": .69, "hi": .71, "spread": .02}, None

    class WS:
        def fresh_bbo(self, slug):
            return {"bid": D("0.69"), "ask": D("0.71")}

    class V:
        ws = WS()
        states = {SLUG: {"live": True, "period": "S1"}}

    class E:
        intl_fair = M.Engine.intl_fair
        _intl_fair_core = M.Engine._intl_fair_core
        _kalshi_tennis_fair = M.Engine._kalshi_tennis_fair
        _intl_quote_present = M.Engine._intl_quote_present
        _intl_refused_why = M.Engine._intl_refused_why
        v = V()

    class G0:                       # strict resolver: no intl market listed
        def token(self, slug):
            return None

        def known(self, slug):
            return True

    from src import pmus_sports_xv as XV
    monkeypatch.setitem(XV.TENNIS_WHY, SLUG, "not_listed")

    monkeypatch.setattr(K, "reader", lambda: R())
    e = E()
    e.guard = G0()
    monkeypatch.setattr(M, "RN1_TENNIS_KALSHI", False)
    assert e.intl_fair(SLUG) is None
    monkeypatch.setattr(M, "RN1_TENNIS_KALSHI", True)
    assert e.intl_fair(SLUG) == D("0.7")
    assert e._kalshi_band[SLUG] == (D("0.69"), D("0.71"))
    assert e.intl_fair("aec-nba-a-b-2026-11-29") is None   # tennis only
    e.v.states = {SLUG: {"live": True, "period": "NS"}}
    assert e.intl_fair(SLUG) is None                     # not in play
    assert SLUG not in e._kalshi_band


def test_flags_default_off(monkeypatch):
    monkeypatch.delenv("PMUS_RN1_TENNIS", raising=False)
    monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI", "1")
    assert K.enabled() is False
    monkeypatch.setenv("PMUS_RN1_TENNIS", "1")
    assert K.enabled() is True
    monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI_MAX_AGE_S", "30")
    assert K.max_age_s() == 5.0                          # never above 5 s


def test_gates_cannot_be_loosened_by_variables(monkeypatch):
    for k, v in [("MAX_SPREAD", "0.2"), ("MIN_DEPTH", "1"),
                 ("MIN_BAND", "0"), ("MAX_GAP", "0.5")]:
        monkeypatch.setenv("PMUS_RN1_TENNIS_KALSHI_" + k, v)
    assert (K.max_spread(), K.min_depth(), K.min_band(), K.max_gap()) == \
        (0.03, 100.0, 0.005, 0.10)


def test_intl_preferred_kalshi_only_when_intl_price_missing(monkeypatch):
    from src import pmus_sports_two_sided as M

    class R:
        def fair(self, slug, ub, ua, live):
            return {"mid": .7, "lo": .69, "hi": .71, "spread": .02}, None

    class WS:
        def __init__(self, b, a):
            self.b, self.a = b, a

        def fresh_bbo(self, slug):
            return {"bid": D(str(self.b)), "ask": D(str(self.a))}

    class Intl:
        q = None

        def fresh(self, tok, age):
            return self.q

    class G:
        max_age = 20
        intl = Intl()

        def token(self, slug):
            return "TOK"

    class V:
        states = {SLUG: {"live": True, "period": "S1"}}

    class E:
        intl_fair = M.Engine.intl_fair
        _intl_fair_core = M.Engine._intl_fair_core
        _kalshi_tennis_fair = M.Engine._kalshi_tennis_fair
        _intl_quote_present = M.Engine._intl_quote_present
        _intl_refused_why = M.Engine._intl_refused_why

    monkeypatch.setattr(K, "reader", lambda: R())
    monkeypatch.setattr(M, "RN1_TENNIS", True)
    monkeypatch.setattr(M, "RN1_TENNIS_KALSHI", True)
    e = E()
    e.guard, e.v = G(), V()
    e.v.ws = WS(0.69, 0.71)
    G.intl.q = {"bid": 0.69, "ask": 0.70, "t": 0}          # intl good
    assert e.intl_fair(SLUG) == D("0.695")               # intl, not Kalshi
    assert SLUG not in e._kalshi_band
    G.intl.q = {"bid": 0.60, "ask": 0.70, "t": 0}          # intl wide
    assert e.intl_fair(SLUG) is None                     # no Kalshi either
    G.intl.q = {"bid": 0.69, "ask": None, "t": 0}          # intl missing
    assert e.intl_fair(SLUG) == D("0.7")                 # Kalshi fallback
    G.intl.q = None
    assert e.intl_fair(SLUG) == D("0.7")


def test_reader_unreachable_drops_quotes_backs_off_and_retries_mapping():
    state = {"up": True, "t": 50.0}

    def get(path):
        if not state["up"]:
            raise OSError("down")
        if path.startswith("/events?series_ticker=KXATPCHALLENGERMATCH"):
            return {"events": [kev()]}
        if path.startswith("/events"):
            return {"events": []}
        return {"markets": [{"ticker": "KXATPCHALLENGERMATCH-26NOV29GUNILK-GUN",
                             "status": "active", "yes_bid_dollars": "0.78",
                             "yes_ask_dollars": "0.79",
                             "yes_bid_size_fp": "900",
                             "yes_ask_size_fp": "800"}]}
    r = K.Reader(get, clock=lambda: state["t"])
    r.note(SLUG, pm())
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True)[1] is None
    state["up"] = False
    r.poll_once()
    assert r.fair(SLUG, .78, .79, live=True) == (None, "kalshi_no_quote")
    assert r._fail_streak == 1
    # a refused mapping is retried after the listing TTL, not kept forever
    slug2, m2 = "aec-atp-a-b-2026-11-29", pm("Ann Bee", "Cat Dee")
    r.note(slug2, m2)
    r.poll_once()
    assert r.mapped[slug2]["ticker"] is None
    r.note(slug2, m2)
    assert slug2 not in r.pending
    state["t"] += 601
    r.note(slug2, m2)
    assert slug2 in r.pending


def test_strict_scope_still_blocks_tennis_unless_its_token_is_listed(
        monkeypatch):
    from src import pmus_sports_two_sided as M

    class E:
        scope_block = M.Engine.scope_block
    monkeypatch.setattr(M, "STRICT_SPORTS", True)
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS", frozenset({"nba"}))
    for lg in ("atp", "wta", "itfme", "itfwo", "atpdb", "utr"):
        assert E().scope_block(f"aec-{lg}-a-b-2026-11-30") == \
            "competition_not_permitted"
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS",
                        frozenset({"nba", "atp"}))
    assert E().scope_block("aec-atp-a-b-2026-11-30") is None
    for lg in ("wta", "itfme", "itfwo", "atpdb", "utr"):
        assert E().scope_block(f"aec-{lg}-a-b-2026-11-30") == \
            "competition_not_permitted"
