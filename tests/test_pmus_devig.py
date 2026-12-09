"""De-vig rules: multiplicative, Shin (checked against the reference
implementation's closed form and published properties), and the
conservative band used for the sportsbook fair."""
from decimal import Decimal as D

import pytest

from src import pmus_devig as DV
from src import pmus_sports_line_fair as LF
from src import pmus_sports_sharp as SH


def f(xs):
    return [round(float(x), 6) for x in xs]


def test_multiplicative_equals_the_existing_devig():
    for odds in ([1.91, 1.91], [1.10, 7.5], [2.0, 3.4, 3.9]):
        assert f(DV.multiplicative(odds)) == f(SH.devig(odds))


def test_shin_two_outcomes_is_the_additive_rule():
    """For two outcomes Shin's closed form equals removing half the
    overround from each inverse price (a known identity; the reference
    package's two-outcome branch reduces to it)."""
    for a, b in ((1.10, 7.5), (1.25, 4.2), (1.91, 1.91), (1.02, 15.0)):
        over = 1 / a + 1 / b - 1
        want = [1 / a - over / 2, 1 / b - over / 2]
        got = DV.shin([a, b])
        assert f(got) == pytest.approx(f(want), abs=2e-6)
        assert abs(sum(got) - 1) < D("1e-9")


def test_shin_moves_favourites_up_and_longshots_down():
    m, s = DV.multiplicative([1.10, 7.5]), DV.shin([1.10, 7.5])
    assert s[0] > m[0] and s[1] < m[1]
    m3, s3 = DV.multiplicative([2.0, 3.4, 3.9]), DV.shin([2.0, 3.4, 3.9])
    assert s3[0] > m3[0] and s3[2] < m3[2]
    assert abs(sum(s3) - 1) < D("1e-9")


def test_shin_three_way_matches_reference_fixed_point():
    """Same iteration as mberk/shin `_optimise` (z_{k+1} = (sum sqrt(z^2 +
    4(1-z) io^2 / S) - 2) / (n - 2)); the fixed point satisfies it."""
    from math import sqrt
    inv = [1 / 2.0, 1 / 3.4, 1 / 3.9]
    z = DV.shin_z(inv)
    s = sum(inv)
    again = (sum(sqrt(z * z + 4 * (1 - z) * io * io / s) for io in inv)
             - 2) / 1
    assert abs(again - z) < 1e-9 and 0 < z < 0.1


def test_unusable_prices_refuse():
    for bad in ([1.0, 2.0], [0.5, 2.0], ["x", 2.0], [2.0], [],
                [3.0, 3.0]):          # underround: no margin to remove
        assert DV.shin(bad) is None
    assert DV.band([3.0, 3.0]) is None
    assert DV.multiplicative([1.0, 2.0]) is None


def test_band_and_conservative_take_the_lower_probability():
    b = DV.band([1.10, 7.5])
    assert b[0][0] < b[0][1] and b[1][0] < b[1][1]
    c = DV.conservative([1.10, 7.5])
    assert c == [b[0][0], b[1][0]] and sum(c) < 1
    # symmetric book: the rules agree and the band is a point
    b2 = DV.band([1.91, 1.91])
    assert f(b2[0]) == [0.5, 0.5]


def _book(now, price_a, price_b):
    return {"key": "pinnacle", "markets": [{
        "key": "spreads", "last_update": now - 5, "outcomes": [
            {"name": "A", "price": price_a, "point": -9.5},
            {"name": "B", "price": price_b, "point": 9.5}]}]}


def test_line_fair_band_brackets_the_default_fair():
    now = 1_800_000_000.0
    kw = dict(kind="spreads", selection="A", opponent="B", point="-9.5",
              now=now)
    book = _book(now, 4.2, 1.25)
    p = LF.line_fair(book, **kw)
    lo, hi = LF.fair_band(LF.line_fair, book, **kw)
    assert lo < hi and hi == p          # long shot: Shin is the lower one
    assert LF.line_fair(book, devig_fn=DV.shin, **kw) == lo
    assert LF.fair_band(LF.line_fair, _book(now, 3.0, 3.0), **kw) is None
