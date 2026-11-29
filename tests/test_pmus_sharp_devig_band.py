"""PMUS_SHARP_DEVIG_BAND: every sportsbook fair carries the conservative
band across the multiplicative and Shin de-vig rules, and the trading-first
gate reads it (YES against the lower figure, NO against one minus the
higher). Default off = the point fair, unchanged. Shin is checked against
the reference implementation's PUBLISHED examples (mberk/shin README and
test-suite values)."""
from decimal import Decimal as D

import pytest

from src import pmus_devig as DV
from src import pmus_sports_sharp as SH
from src import pmus_sports_soccer_fair as SF
from src import pmus_sports_two_sided as M
from tests.test_l5_soccer_3way_fair import NOW as SNOW, _book, _event
from tests.test_pmus_directional_engine import _fair, _sharp, dr  # noqa: F401
from tests.test_pmus_enabled_mode_safety import en, quotes  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG
from tests.test_pmus_sports_sharp import MARKET, NOW, event


# ---------------------------------------------------- reference examples
def test_shin_matches_the_reference_three_way_example():
    """README: calculate_implied_probabilities([2.6, 2.4, 4.3]) ->
    [0.37299406033208965, 0.4047794109200184, 0.2222265287474275];
    tests: z ~= 0.01694251."""
    got = [float(x) for x in DV.shin([2.6, 2.4, 4.3])]
    assert got == pytest.approx(
        [0.37299406033208965, 0.4047794109200184, 0.2222265287474275],
        abs=1e-9)
    assert DV.shin_z([1 / 2.6, 1 / 2.4, 1 / 4.3]) == pytest.approx(
        0.01694251, abs=1e-7)


def test_shin_matches_the_reference_two_way_example():
    """README: [1.5, 2.74] -> [0.6508515815085157, 0.3491484184914841]."""
    got = [float(x) for x in DV.shin([1.5, 2.74])]
    assert got == pytest.approx([0.6508515815085157, 0.3491484184914841],
                                abs=1e-12)


@pytest.mark.parametrize("odds", [
    [1.91, 1.91], [1.05, 13.0], [1.30, 3.75], [1.62, 2.40],     # two-way
    [1.45, 4.6, 7.5], [2.05, 3.5, 3.8], [1.18, 7.5, 17.0],      # three-way
    [3.1, 3.2, 3.3, 9.0],
])
def test_band_properties_on_synthetic_books(odds):
    m, s, b = DV.multiplicative(odds), DV.shin(odds), DV.band(odds)
    assert abs(sum(m) - 1) < D("1e-12") and abs(sum(s) - 1) < D("1e-9")
    fav = odds.index(min(odds))
    dog = odds.index(max(odds))
    assert s[fav] >= m[fav] - D("1e-12")       # favourite: Shin not lower
    assert s[dog] <= m[dog] + D("1e-12")       # long shot: Shin not higher
    for (lo, hi), mm, ss in zip(b, m, s):
        assert lo == min(mm, ss) and hi == max(mm, ss) and lo <= hi
    # what a buyer may assume never exceeds either rule
    assert all(c <= x for c, x in zip(DV.conservative(odds), m))
    assert sum(DV.conservative(odds)) <= 1


def test_band_width_grows_with_how_lopsided_the_book_is():
    w = [float(DV.band(o)[1][1] - DV.band(o)[1][0])
         for o in ([1.91, 1.91], [1.62, 2.40], [1.30, 3.75], [1.05, 13.0])]
    assert w[0] == pytest.approx(0, abs=1e-12) and w == sorted(w)
    assert 0.01 < w[3] < 0.03           # ~2c on a 1.05 / 13.0 book


# ------------------------------------------------- producers (pure layer)
def test_moneyline_band_from_the_sportsbook_event():
    ev = [event(pin=(1.25, 4.20))]
    p = SH.fair_yes(MARKET, ev, now=NOW)["fair_yes"]
    lo, hi = DV.band_of(SH.fair_yes, MARKET, ev, now=NOW)
    assert lo <= p <= hi and hi - lo > D("0.005")
    assert p in (lo, hi)                 # the old figure is one end
    assert SH.fair_yes(MARKET, ev, now=NOW, devig_fn=DV.shin)["fair_yes"] \
        in (lo, hi)
    # no event / stale odds -> no band
    assert DV.band_of(SH.fair_yes, MARKET, [], now=NOW) is None
    assert DV.band_of(SH.fair_yes, MARKET, ev,
                      now=NOW + SH.MAX_ODDS_AGE_S + 600) is None


def test_soccer_three_way_band():
    ev = _event(_book("pinnacle", (1.45, 4.6, 7.5)))
    a = SF.fair3_from_event(ev, now=SNOW)["probs"]
    b = SF.fair3_from_event(ev, now=SNOW, devig_fn=DV.shin)["probs"]
    assert set(a) == set(b) and abs(sum(b.values()) - 1) < D("1e-9")
    fav = max(a, key=a.get)
    dog = min(a, key=a.get)
    assert b[fav] > a[fav] and b[dog] < a[dog]


def test_band_of_refuses_when_one_rule_cannot_price():
    def fn(devig_fn=None):
        return None if devig_fn is DV.shin else {"fair_yes": D("0.4")}
    assert DV.band_of(fn) is None

    def boom(devig_fn=None):
        raise ValueError("x")
    assert DV.band_of(boom) is None
    assert DV.band_of(lambda devig_fn=None: ({"fair_yes": "0.4"}, "ok")) == (
        D("0.4"), D("0.4"))


# ------------------------------------------------------ controller wiring
def test_flag_off_state_and_consumer_are_unchanged(monkeypatch):
    monkeypatch.setattr(M, "SHARP_DEVIG_BAND", False)
    assert M.sharp_band_keys((D("0.1"), D("0.2"))) == {}
    assert M.sharp_band_of({"fair_yes": "0.5"}) == (None, None, "")
    assert M.Engine._sharp_band(lambda **k: 1 / 0) is None   # never called


def test_flag_on_state_keys(monkeypatch):
    monkeypatch.setattr(M, "SHARP_DEVIG_BAND", True)
    assert M.sharp_band_keys((D("0.1"), D("0.2"))) == {
        "fair_yes_lo": "0.1", "fair_yes_hi": "0.2"}
    assert M.sharp_band_keys(None) == {"fair_yes_lo": None,
                                       "fair_yes_hi": None}
    assert M.sharp_band_of({"fair_yes": "0.5"}) is None
    ev = [event(pin=(1.25, 4.20))]
    lo, hi = M.Engine._sharp_band(SH.fair_yes, MARKET, ev, now=NOW)
    assert lo < hi


def test_consumer_reads_the_band_and_refuses_without_one(
        dr, monkeypatch):                                       # noqa: F811
    e, _v, _ = dr
    _fair(e, monkeypatch, "0.60", settled=False)
    monkeypatch.setattr(M, "RN1_DIR_SHARP", True)
    _sharp(e, "0.60")
    off = e.rn1_directional_prob(SLUG)
    assert off["lo"] == off["hi"] == D("0.60")
    assert off["source"] == "sportsbook:pinnacle"
    monkeypatch.setattr(M, "SHARP_DEVIG_BAND", True)
    assert e.rn1_directional_prob(SLUG) is None       # no band stored
    e.b.d["sharp_shadow"][SLUG].update(fair_yes_lo="0.585",
                                       fair_yes_hi="0.60")
    on = e.rn1_directional_prob(SLUG)
    assert on["source"] == "sportsbook:pinnacle+shin_band"
    assert on["lo"] <= D("0.585") and on["hi"] >= D("0.60")
    assert on["p"] == D("0.60")
    # an inverted / malformed band is refused by DA.probability
    e.b.d["sharp_shadow"][SLUG].update(fair_yes_lo="0.70")
    assert e.rn1_directional_prob(SLUG) is None


# ------------------------------------------- raw odds for offline comparison
def test_raw_books_and_raw_yes_carry_untouched_prices():
    ev = [event(pin=(1.25, 4.20), others=(("dk", (1.28, 3.9)),))]
    r = SH.raw_yes(MARKET, ev, now=NOW)
    assert r["books"][0]["book"] == "pinnacle"
    assert set(r["books"][0]["prices"].values()) == {"1.25", "4.2"}
    assert r["yes"] in r["books"][0]["prices"] and len(r["books"]) == 2
    assert SH.raw_yes(MARKET, [], now=NOW) is None
    assert SH.raw_yes(MARKET, ev, now=NOW + SH.MAX_ODDS_AGE_S + 600) is None
    three = _event(_book("pinnacle", (1.45, 4.6, 7.5)))
    rb = SH.raw_books(three, now=SNOW, outcomes=3)
    assert len(rb) == 1 and len(rb[0]["prices"]) == 3
    assert SH.raw_books(three, now=SNOW, outcomes=2) == []


def test_raw_odds_flag_is_off_by_default():
    assert M.SHARP_LOG_RAW_ODDS is False and M.SHARP_DEVIG_BAND is False


def test_offline_comparison_recomputes_both_rules_from_log_rows(tmp_path):
    import importlib.util
    import json
    import pathlib
    p = pathlib.Path(__file__).parent.parent / "analysis" / "l5" / \
        "sports" / "market_types" / "shin_compare.py"
    spec = importlib.util.spec_from_file_location("shin_compare", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ev = [event(pin=(1.25, 4.20))]
    raw = SH.raw_yes(MARKET, ev, now=NOW)
    yes_price = raw["books"][0]["prices"][raw["yes"]]
    m, s = mod.both(raw["books"][0]["prices"], raw["yes"])
    assert m == SH.fair_yes(MARKET, ev, now=NOW)["fair_yes"] and s != m
    lo = min(m, s)
    px_band = str((lo - D("0.03")).quantize(D("0.01")))
    px_point = str((max(m, s) - D("0.021")).quantize(D("0.001")))
    log = tmp_path / "prod.log"
    lines = ["noise", "PMUS_TWO_SIDED " + json.dumps({
        "kind": "SHARP_SHADOW", "slug": "aec-a", "sport": "nba",
        "bid": px_band, "ask": "0.99", "raw_odds": raw})]
    for px, now_ in ((px_band, str(m)), (px_point, str(m - D("0.05")))):
        lines.append("PMUS_TWO_SIDED " + json.dumps({
            "kind": "SHARP_SHADOW_FILL", "slug": "aec-a", "side": "YES",
            "px": px, "fair_yes_now": now_}))
    log.write_text("\n".join(lines))
    out = mod.analyse([str(log)])["nba"]
    assert out["quotes"] == 1 and out["mean_band_width"] > 0.005
    assert (out["fills_band"], out["fills_point_only"]) == (1, 1)
    assert out["markout_band"] > out["markout_point_only"]
    assert out["verdict"].startswith("leave off (fewer than 200")
    assert yes_price in ("1.25", "4.2")
