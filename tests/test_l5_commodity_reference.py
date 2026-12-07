"""Commodity 15m reference: venue 1 s series, first fresh print rule."""
import json
import os

import pytest

from src import l5_asset_spec as A
from src import l5_commodity_reference as C

WS = 1796400000 - (1796400000 % 900)
WE = WS + 900
SLUG = A.slug_for(A.GOLD15M, WS)


def _market(ptb="3800.00", slug=SLUG, ws=WS, we=WE, idx=""):
    import datetime as dt

    def iso(t):
        return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    return {"market": {"slug": slug, "assetPriceTerms": {
        "indexSymbol": idx, "marketType": "ASSET_PRICE_MARKET_TYPE_UP_DOWN",
        "asset": {"assetClass": "ASSET_CLASS_COMMODITY", "symbol": "gold"},
        "windowStart": iso(ws), "windowEnd": iso(we),
        "priceToBeat": {"value": ptb, "currency": "USD"}}}}


def _candles(t0, t1, f, carry=()):
    return {"series": [{"asset": {"symbol": "gold"}, "currency": "USD",
                        "candles": [{"timestamp": t, "close": "%.2f" % f(t),
                                     "tickCount": 0 if t in carry else 1}
                                    for t in range(t0, t1)]}]}


class Feed:
    def __init__(self, now, f, ptb="3800.00", carry=()):
        self.now, self.f, self.ptb, self.carry = now, f, ptb, carry

    def fetch(self, url):
        if "/v1/market/slug/" in url:
            return _market(self.ptb)
        q = dict(p.split("=") for p in url.split("?")[1].split("&"))
        return _candles(int(q["from"]), min(int(q["to"]), int(self.now)),
                        self.f, self.carry)


def _ref(feed):
    r = C.CommoditySpotReference(A.GOLD15M, fetch=feed.fetch,
                                 clock=lambda: feed.now)
    r.want(SLUG, WS)
    r.poll_once()
    return r


def wiggle(base):
    return lambda t: base + (0.3 if t % 2 else -0.3)


def test_at_the_money_is_about_half_and_ties_lean_up():
    feed = Feed(WS + 300, lambda t: 3800.00 if t >= WS else 3799.0 +
                (0.3 if t % 2 else 0))
    feed.f = lambda t: 3800.0 + (0.3 if (t % 2 and t != WS + 299) else 0.0)
    r = _ref(feed)
    out = r.estimate(SLUG, WS, now=WS + 300)
    assert out["ok"], out
    assert 0.5 < out["p_up"] < 0.6
    assert out["source"] == C.SOURCE


def test_far_above_strike_is_near_one_and_below_near_zero():
    for base, lo, hi in ((3810.0, 0.9, 1.0), (3790.0, 0.0, 0.1)):
        f = (lambda b: lambda t: b + (0.05 if t % 2 else -0.05))(base)
        feed = Feed(WS + 800, lambda t, f=f: 3800.0 if t == WS else f(t))
        out = _ref(feed).estimate(SLUG, WS, now=WS + 800)
        assert out["ok"], out
        assert lo <= out["p_up"] <= hi


def test_stale_series_refuses_closed_market():
    feed = Feed(WS + 300, wiggle(3800.0))
    r = _ref(feed)
    out = r.estimate(SLUG, WS, now=WS + 300 + 30)
    assert out["ok"] is False and out["reason"] == "INDEX_STALE"


def test_strike_must_match_series_open():
    feed = Feed(WS + 300, lambda t: 3801.0 if t == WS else 3800.0,
                ptb="3800.00")
    out = _ref(feed).estimate(SLUG, WS, now=WS + 300)
    assert out["reason"] == "STRIKE_SERIES_DISAGREE"


def test_carry_candles_are_not_prints():
    """A tickCount-0 candle at the boundary is skipped; the open is the
    next fresh print -- the rule that matched 546/546 settlements."""
    f = lambda t: 3800.0 if t == WS + 1 else (3799.0 if t == WS else
                                             3800.0 + (0.3 if t % 2 else 0))
    feed = Feed(WS + 300, f, ptb="3800.00", carry=(WS,))
    r = _ref(feed)
    assert all(t != WS for t, _ in r.series())
    out = r.estimate(SLUG, WS, now=WS + 300)
    assert out["ok"], out


def test_index_symbol_must_be_empty_for_commodity():
    feed = Feed(WS + 300, wiggle(3800.0))
    feed.fetch_market = feed.fetch
    r = C.CommoditySpotReference(
        A.GOLD15M, clock=lambda: feed.now,
        fetch=lambda u: _market(idx="XAUUSD_RTI") if "/slug/" in u
        else feed.fetch(u))
    r.want(SLUG, WS)
    r.poll_once()
    assert r.estimate(SLUG, WS, now=WS + 300)["reason"] == "UNEXPECTED_INDEX"


def test_window_bounds():
    feed = Feed(WS + 300, wiggle(3800.0))
    r = _ref(feed)
    assert r.estimate(SLUG, WS, now=WS - 5)["ok"] is False


def test_saved_dataset_supports_the_rule():
    p = os.path.join(os.path.dirname(__file__), "..", "analysis", "l5",
                     "commodity", "summary.json")
    if not os.path.exists(p):
        pytest.skip("dataset not present")
    d = json.load(open(p))
    for a in ("gold", "silver"):
        r = d["assets"][a]["rules"]["first_fresh"]
        assert r["n"] >= 100 and r["both_exact"] == r["n"]
        assert r["max_abs_err"] == "0"


def test_every_image_with_asset_spec_ships_the_commodity_reference():
    """l5_asset_spec imports l5_commodity_reference at module level, and
    that lazily imports l5_btc_reference (strike parser, HTTP getter)."""
    import glob
    root = os.path.join(os.path.dirname(__file__), "..")
    seen = 0
    for p in glob.glob(os.path.join(root, "deploy", "*", "Dockerfile*")):
        txt = open(p).read()
        if "src/l5_asset_spec.py" not in txt:
            continue
        seen += 1
        for mod in ("l5_commodity_reference", "l5_btc_reference"):
            assert "COPY src/%s.py src/%s.py" % (mod, mod) in txt, (p, mod)
    assert seen >= 4


def test_commodity_reference_imports_only_stdlib_and_src():
    import ast
    p = os.path.join(os.path.dirname(__file__), "..", "src",
                     "l5_commodity_reference.py")
    tree = ast.parse(open(p).read())
    import sys
    for n in ast.walk(tree):
        names = []
        if isinstance(n, ast.Import):
            names = [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            names = [n.module or ""]
        for m in names:
            top = m.split(".")[0]
            assert top in ("src", "__future__") or \
                top in sys.stdlib_module_names, m
