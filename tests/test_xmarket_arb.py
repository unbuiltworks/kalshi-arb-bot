"""Outcome enumeration and LP of analysis/l5/sports/cross_market_arb/xarb.py."""
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       "analysis/l5/sports/cross_market_arb"))
import xarb  # noqa: E402
from xarb import Leg  # noqa: E402


def _legs():
    return [Leg("ml", "moneyline", "home"),
            Leg("sp", "spread", "home", line=-5.5),
            Leg("tot", "total", line=210.5),
            Leg("tt", "team_total", "away", line=101.5),
            Leg("wm", "margin", "home", lo=1, hi=5),
            Leg("wm21", "margin", "away", lo=21)]


def test_grid_bound_is_complete():
    legs = _legs()
    Y, _, _ = xarb.enumerate_states(legs, allow_ties=False)
    n = xarb.grid_bound(legs)
    h, a = np.meshgrid(np.arange(2 * n), np.arange(2 * n), indexing="ij")
    h, a = h.ravel(), a.ravel()
    k = h != a
    big = np.unique(np.stack([lg.yes_payoff(h[k], a[k]) for lg in legs], 1),
                    axis=0)
    assert {tuple(r) for r in big} == {tuple(r) for r in Y}


def test_signatures_are_consistent():
    Y, reps, _ = xarb.enumerate_states(_legs(), allow_ties=False)
    for (h, a), row in zip(reps, Y):
        m = h - a
        assert row[0] == (m > 0)
        assert row[1] == (m > 5)          # home -5.5 covers
        assert row[2] == (h + a > 210)
        assert row[3] == (a > 101)
        assert row[4] == (1 <= m <= 5)
        assert row[5] == (-m >= 21)
        # exact logical identity: ML = (-5.5 covers) OR (wins by 1-5)
        assert row[0] == max(row[1], row[4])


def test_ties_only_when_defined():
    legs = [Leg("ml", "moneyline", "home", tie_value=0.5)]
    Y, reps, _ = xarb.enumerate_states(legs, allow_ties=True)
    assert sorted(Y[:, 0].tolist()) == [0.0, 0.5, 1.0]
    Y2, _, _ = xarb.enumerate_states(legs, allow_ties=False)
    assert sorted(Y2[:, 0].tolist()) == [0.0, 1.0]


def test_owner_example_payoff():
    # YES "A wins" @0.55 + NO "A wins by > 5.5" @0.40 (bid 0.60)
    legs = [Leg("ml", "moneyline", "home"), Leg("sp", "spread", "home",
                                                 line=-5.5)]
    pos = [("ml", "yes", 0.55, 1.0), ("sp", "no", 0.60, 1.0)]
    v, reps = xarb.payoff_by_state(legs, pos, allow_ties=False)
    m = reps[:, 0] - reps[:, 1]
    assert v.min() == 1.0
    assert set(v[(m >= 1) & (m <= 5)]) == {2.0}
    assert set(v[(m > 5) | (m < 0)]) == {1.0}


def test_touch_lp_finds_the_owner_example():
    legs = [Leg("ml", "moneyline", "home", bid=0.54, ask=0.55),
            Leg("sp", "spread", "home", line=-5.5, bid=0.60, ask=0.61)]
    r = xarb.touch_arb(legs, allow_ties=False, theta=0.0)
    assert r.value == pytest.approx(1 / 0.95 - 1, abs=1e-6)
    sides = {(p[0], p[1]) for p in r.positions}
    assert sides == {("ml", "yes"), ("sp", "no")}
    # with fees: cost 0.95 + 0.0695*(0.55*0.45 + 0.6*0.4) < 1 still
    rf = xarb.touch_arb(legs, allow_ties=False)
    fee = 0.0695 * (0.55 * 0.45 + 0.60 * 0.40)
    assert rf.value == pytest.approx(1 / (0.95 + fee) - 1, abs=1e-6)


def test_touch_lp_no_arb_on_coherent_prices():
    # prices = probabilities of one distribution, one-cent spread each side
    rng = np.random.default_rng(1)
    legs = _legs()
    h = rng.normal(110, 12, 20000).round().clip(0)
    a = rng.normal(104, 12, 20000).round().clip(0)
    k = h != a
    for lg in legs:
        p = float(lg.yes_payoff(h[k], a[k]).mean())
        lg.bid, lg.ask = max(0.01, p - 0.01), min(0.99, p + 0.01)
    r = xarb.touch_arb(legs, allow_ties=False)
    assert r.value < 0


def test_depth_lp_respects_displayed_quantity():
    legs = [Leg("ml", "moneyline", "home"),
            Leg("sp", "spread", "home", line=-5.5)]
    books = {"ml": {"offers": [(0.55, 10.0), (0.58, 100.0)], "bids": []},
             "sp": {"bids": [(0.60, 4.0), (0.50, 100.0)], "offers": []}}
    r = xarb.depth_arb(legs, books, allow_ties=False, theta=0.0)
    # only 4 pairs at 0.55 + 0.40 are profitable (0.05 each); next level
    # 0.55 + 0.50 = 1.05 and 0.58 + 0.40 = 0.98 but sp@0.60 is exhausted
    assert r.value == pytest.approx(0.20, abs=1e-6)
    q = {(s, side): qty for s, side, _px, qty in r.positions}
    assert q[("sp", "no")] == pytest.approx(4.0)


def test_leg_risk_reports_single_leg_loss():
    legs = [Leg("ml", "moneyline", "home"),
            Leg("sp", "spread", "home", line=-5.5)]
    pos = [("ml", "yes", 0.55, 1.0), ("sp", "no", 0.60, 1.0)]
    lr = xarb.leg_risk(legs, pos, allow_ties=False, theta=0.0)
    assert lr["only:ml"] == pytest.approx(-0.55)
    assert lr["only:sp"] == pytest.approx(-0.40)


def test_crossed_books_is_rebalancing():
    assert xarb.crossed_books([Leg("x", "total", line=1.5, bid=0.5,
                                   ask=0.51)]) == 0
    assert xarb.crossed_books([Leg("x", "total", line=1.5, bid=0.6,
                                   ask=0.5)]) == 1


def _mk(slug, t, desc, team_long=None, team_short=None, outs=("Yes", "No"),
        line=None):
    sides = [{"long": True, "description": outs[0], "identifier": slug,
              "team": {"abbreviation": team_long} if team_long else None},
             {"long": False, "description": outs[1], "identifier": slug,
              "team": {"abbreviation": team_short} if team_short else None}]
    return {"slug": slug, "sportsMarketType": t, "description": desc,
            "marketSides": sides, "outcomes": '["%s","%s"]' % outs,
            "line": line, "status": "MARKET_STATUS_OPEN",
            "bestBidQuote": {"value": "0.40"},
            "bestAskQuote": {"value": "0.42"}}


def test_leg_from_market_margin_and_moneyline():
    wm = _mk("astatc-nba-sa-mem-2026-12-08-wm-sa-11-15",
             "basketball_game_winning_margin",
             "This market will settle to Yes if SA Spurs wins by a margin "
             "of 11-15 points in the game. Overtime is included if played.")
    lg = xarb.leg_from_market(wm, "sa", "mem")
    assert (lg.kind, lg.team, lg.lo, lg.hi) == ("margin", "away", 11, 15)
    assert (lg.bid, lg.ask) == (0.40, 0.42)
    ml = _mk("aec-nfl-min-ne-2026-12-10", "football_team_full_game_winner",
             "This market will settle to the winner of the game. Overtime is "
             "included if played. If the game ends in a tie, the market will "
             "settle to $0.50.", "min", "ne", ("Vikings", "Patriots"))
    lg = xarb.leg_from_market(ml, "min", "ne")
    assert (lg.kind, lg.team, lg.tie_value) == ("moneyline", "away", 0.5)
    bad = dict(wm, description="wins by a margin of 11-15 points.")
    with pytest.raises(xarb.Refusal):
        xarb.leg_from_market(bad, "sa", "mem")
