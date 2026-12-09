import sys
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis/l5/crypto_combo"))
import sequential_replay as sr  # noqa: E402


def mkt(slug, start, end, ref, settle, trades, books=None):
    books = books or [[sr.ts(start) + 1, [["0.40", "100"]], [["0.45", "100"]]]]
    return sr.Market(slug, books, trades, ref, settle, start, end)


S, E = "2026-12-09T14:30:00Z", "2026-12-09T14:45:00Z"


def test_maker_fill_requires_trade_through():
    m = mkt("a", S, E, "100", "101", [[0, "2026-12-09T14:31:00.000000001Z", "0.40", "50", "sell"],
                                      [0, "2026-12-09T14:32:00Z", "0.39", "3", "sell"]])
    t0, t1 = sr.ts(S), sr.ts(E)
    assert m.through_volume("YES", F(40, 100), t0, t1) == 3      # print AT our price does not fill
    assert m.through_volume("NO", F(55, 100), t0, t1) == 0       # NO bid .55 = offer .45; no print > .45


def test_settlement_marks_residual_and_tie_goes_up():
    m = mkt("a", S, E, "100", "100", [])
    assert m.pays("YES") == 1 and m.pays("NO") == 0


def test_equivalents_need_published_reference_and_right_order():
    a = mkt("cpc-btc-updown-15m-x", S, E, "100", "101", [])
    b = mkt("cpc-btc-updown-5m-y", "2026-12-09T14:40:00Z", E, "105", "101", [])
    before = sr.equivalents(a, "YES", [a, b], sr.ts("2026-12-09T14:39:00Z"))
    assert [(m.slug, s) for m, s in before] == [(a.slug, "NO")]
    after = sr.equivalents(a, "YES", [a, b], sr.ts("2026-12-09T14:40:10Z"))
    assert (b.slug, "NO") in [(m.slug, s) for m, s in after]     # A<=B: 15m Up + 5m Down covers
    down = sr.equivalents(a, "NO", [a, b], sr.ts("2026-12-09T14:40:10Z"))
    assert (b.slug, "YES") not in [(m.slug, s) for m, s in down]  # A<B: 15m Down + 5m Up leaves a hole
