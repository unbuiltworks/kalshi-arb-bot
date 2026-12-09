from fractions import Fraction as F

import pytest

from src import pmus_crypto_combo as cc

DESC = ("in the last minute before 12:00PM ET, 60 BRTI prices are collected. The official and "
        "final value is the simple average of these prices, rounded to the nearest 2 decimal places.")


def mk(slug, mt, end="2026-12-09T17:00:00Z", **terms):
    t = {"marketType": mt, "indexSymbol": "BRTI", "asset": {"symbol": "btc"}, "windowEnd": end}
    t.update(terms)
    return cc.contract_from_market({"slug": slug, "assetPriceTerms": t, "description": DESC,
                                    "feeCoefficient": 0.11, "orderPriceMinTickSize": 0.01})


def strike(slug, k, end="2026-12-09T17:00:00Z"):
    return mk(slug, "ASSET_PRICE_MARKET_TYPE_ABOVE_BELOW", end, strike={"value": str(k)})


def updown(slug, start, end, ref=None):
    kw = {"windowStart": start}
    if ref is not None:
        kw["priceToBeat"] = {"value": str(ref)}
    return mk(slug, "ASSET_PRICE_MARKET_TYPE_UP_DOWN", end, **kw)


def rng(slug, lo=None, hi=None, kind="INTERIOR"):
    kw = {"rangeKind": "ASSET_PRICE_RANGE_KIND_" + kind}
    if lo is not None:
        kw["rangeLower"] = {"value": str(lo)}
    if hi is not None:
        kw["rangeUpper"] = {"value": str(hi)}
    return mk(slug, "ASSET_PRICE_MARKET_TYPE_RANGE", **kw)


def book(bid=None, ask=None, q=100):
    return cc.Book([(F(bid), F(q))] if bid else [], [(F(ask), F(q))] if ask else [])


def leg(c, side, qty, px):
    return cc.Leg(c.slug, side, F(qty), [(F(px), F(qty))], F(0), F(px) * F(qty))


def test_parse_terms_and_tie_rules():
    s = strike("s", 50400)
    assert s.verified and s.var.decimals == 2 and s.lo == 50400 and s.hi is None
    assert s.yes({s.var: F(50400)}) and not s.yes({s.var: F(5039999, 100)})
    r = rng("r", "50700.00", "50799.99")
    assert r.hi == F(50800)                     # inclusive 50799.99 on the cent grid
    assert r.yes({r.var: F(5079999, 100)}) and not r.yes({r.var: F(50800)})
    assert rng("b", hi="44499.99", kind="BELOW").lo is None
    u = updown("u", "2026-12-09T16:45:00Z", "2026-12-09T17:00:00Z", 50702.01)
    assert u.yes({u.var: F(5070201, 100)})      # Up iff end >= start ("greater than or equal")


def test_state_enumeration_single_strike_and_ranges():
    s = strike("s", 100)
    assert len(cc.enumerate_states([s])) == 2
    rs = [rng("a", hi="99.99", kind="BELOW"), rng("b", "100", "100.99"), rng("c", lo="101", kind="ABOVE")]
    st = cc.enumerate_states(rs)
    assert len(st) == 3
    for x in st:                                 # ranges partition: exactly one YES per state
        assert sum(c.yes(x.values) for c in rs) == 1


def test_nested_threshold_guarantee():
    lo, hi = strike("k1", 100), strike("k2", 110)
    cs = {"k1": lo, "k2": hi}
    ev = cc.evaluate(cs, [leg(lo, "YES", 1, "0.60"), leg(hi, "NO", 1, "0.35")])
    pays = sorted(p for _, p in ev.payoff_by_state)
    assert pays == [1, 1, 2]                    # below / between / above
    assert ev.floor_payoff == 1 and ev.guaranteed_net == F(5, 100) and ev.guaranteed
    # reversed nesting (YES high + NO low) has a zero state
    ev2 = cc.evaluate(cs, [leg(hi, "YES", 1, "0.1"), leg(lo, "NO", 1, "0.1")])
    assert ev2.floor_payoff == 0 and not ev2.guaranteed


def test_aligned_updown_known_refs_is_nested_threshold():
    T = "2026-12-09T17:00:00Z"
    u15 = updown("u15", "2026-12-09T16:45:00Z", T, 100)   # A = 100
    u5 = updown("u5", "2026-12-09T16:55:00Z", T, 105)     # B = 105 >= A
    cs = {"u15": u15, "u5": u5}
    ev = cc.evaluate(cs, [leg(u15, "YES", 1, "0.5"), leg(u5, "NO", 1, "0.4")])  # 15m Up + 5m Down
    assert ev.floor_payoff == 1 and ev.guaranteed
    ev2 = cc.evaluate(cs, [leg(u15, "NO", 1, "0.1"), leg(u5, "YES", 1, "0.1")])  # wrong pair: hole [A,B)
    assert ev2.floor_payoff == 0


def test_mismatched_unknown_reference_is_not_guaranteed():
    T = "2026-12-09T17:00:00Z"
    u15 = updown("u15", "2026-12-09T16:45:00Z", T, 100)
    u5 = updown("u5", "2026-12-09T16:55:00Z", T, None)    # B not yet published
    assert isinstance(u5.lo, cc.Var)
    cs = {"u15": u15, "u5": u5}
    for a, b in (("YES", "NO"), ("NO", "YES")):
        ev = cc.evaluate(cs, [leg(u15, a, 1, "0.01"), leg(u5, b, 1, "0.01")])
        assert ev.floor_payoff == 0 and not ev.guaranteed
    st = cc.enumerate_states([u15, u5])
    assert len(st) == 4                          # all four Up/Down combinations reachable


def test_cross_asset_is_independent_not_guaranteed():
    b = strike("b", 100)
    e = cc.Contract("e", "", "eth", "x", cc.Var("X", "ETHUSD_RTI", "simple_avg_60s", 2, b.var.t),
                    F(10), None, F(0), F(1, 100), True)
    ev = cc.evaluate({"b": b, "e": e}, [leg(b, "YES", 1, "0.4"), leg(e, "NO", 1, "0.4")])
    assert ev.floor_payoff == 0


def test_fees_and_rounding():
    th = F(11, 100)
    assert cc.fee_raw(th, F(1), F(1, 2)) == F(11, 400)                    # 0.0275
    assert cc.fee_conservative(th, F(1), F(1, 2)) == F(3, 100)
    assert cc.fee_venue(th, F(1), F(1, 2)) == F(3, 100)                   # 0.0275 -> 0.03 half-even
    assert cc.fee_venue(th, F(10), F(1, 2)) == F(28, 100)                 # 0.275 -> 0.28
    assert cc.fee_venue(F(1, 10), F(1), F(1, 2)) == F(2, 100)             # 0.025 -> 0.02 (half-even)
    assert cc.fee_conservative(th, F(1), F(1, 100)) == F(1, 100)          # 0.001089 -> 0.01
    assert cc.fee_raw(th, F(5), F(1)) == 0


def test_cover_search_finds_strike_pair_and_respects_fees_and_depth():
    lo, hi = strike("k1", 100), strike("k2", 110)
    books = {"k1": book(bid="0.45", ask="0.50", q=7), "k2": book(bid="0.60", ask="0.65", q=100)}
    # YES k1 @0.50 + NO k2 @ (1-0.60)=0.40 -> 0.90 + fees(0.11*.25 + 0.11*.24 = 0.0539) < 1
    ev = cc.scan_group([lo, hi], books, account_theta=F(0))
    assert ev is not None and ev.guaranteed
    q = {l.slug: l.qty for l in ev.legs}
    assert q == {"k1": 7, "k2": 7}               # depth-limited by the thinner leg
    # fees eat it: price the same pair at 0.97 combined
    books2 = {"k1": book(bid="0.50", ask="0.57", q=7), "k2": book(bid="0.60", ask="0.65", q=100)}
    assert cc.scan_group([lo, hi], books2, account_theta=F(0)) is None


def test_cover_with_ranges_and_budget():
    rs = [rng("a", hi="99.99", kind="BELOW"), rng("b", "100", "100.99"), rng("c", lo="101", kind="ABOVE")]
    books = {"a": book(ask="0.20"), "b": book(ask="0.30"), "c": book(ask="0.30")}
    ev = cc.scan_group(rs, books, max_cost=F(5), account_theta=F(0))
    assert ev is not None and ev.floor_payoff > 0 and ev.cost <= 5
    assert {l.slug for l in ev.legs} == {"a", "b", "c"}


def test_rank_actions_with_inventory_prefers_completion():
    lo, hi = strike("k1", 100), strike("k2", 110)
    cs = {"k1": lo, "k2": hi}
    inv = [cc.Holding("k1", "YES", F(1), F(55, 100))]
    books = {"k1": book(bid="0.50", ask="0.56"), "k2": book(bid="0.62", ask="0.66")}
    ranked = cc.rank_actions(cs, books, inv, account_theta=F(0))
    single = [e for e in ranked if e.label == "single:k2:NO"][0]
    assert single.guaranteed and single.delta_guaranteed > 0    # 1 - 0.55 - 0.38 - fee > 0
    assert all(not e.guaranteed for e in ranked if e.label.startswith("single:k1"))


def test_maker_bid_cover_and_near_money():
    lo, hi = strike("k1", 100), strike("k2", 110)
    books = {"k1": book(bid="0.50", ask="0.60"), "k2": book(bid="0.55", ask="0.70")}
    cov = cc.maker_bid_cover([lo, hi], books)
    # YES k1 @0.50 + NO k2 @ (1-0.70)=0.30 -> 0.80; same-market YES+NO k2 = 0.55+0.30 = 0.85
    assert cov[0] == F(80, 100)
    ms = [{"slug": "a", "bestBidQuote": {"value": "0.95"}, "bestAskQuote": {"value": "0.97"}},
          {"slug": "b", "bestBidQuote": {"value": "0.48"}, "bestAskQuote": {"value": "0.52"}},
          {"slug": "c", "bestBidQuote": {"value": "0.20"}, "bestAskQuote": {"value": "0.25"}}]
    assert cc.near_money(ms, 2) == ["b", "c"]
