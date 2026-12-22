"""Balanced-loss repair. Historical accounting, pure sizing and scripted venue behavior kept separate."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as W
from tests import test_l5_btc5m_accum_e2e as A
from tests import test_l5_btc5m_finish_gap as G
from tests import test_l5_btc5m_integrated_prod as I
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"


# Dec 16 Patient. Initial paired cost includes fees. Later filled quantities
# and prices only. No claim that other sizes, prices or orders were available.
@pytest.mark.parametrize("window,paid,up,down,result", [
    ("1915", ".520", [(".08", ".31"), (".12", ".11"), (".12", ".17"), (".12", ".12")],
     [(".20", ".79"), (".24", ".83")], "-.010"),
    ("1925", ".545", [(".12", ".66")], [(".12", ".14")], "-.021"),
    ("2005", ".505", [(".25", ".11")], [], "-.0325"),
    ("2040", ".510", [(".25", ".20")], [(".25", ".78")], "-.005"),
])
def test_actual_losing_windows_are_never_classified_win_win(window, paid, up, down, result):
    q, c = {UP: D(".5"), DOWN: D(".5")}, {UP: D(paid), DOWN: D(0)}
    for s, rows in [(UP, up), (DOWN, down)]:
        for size, price in rows:
            q[s] += D(size)
            c[s] += D(size) * D(price)
    assert W.floor(q, c) == D(result)
    if window == "2005":
        # Arithmetic only. No such fill is assumed to have existed.
        assert min(W.all_fill(q, c, [(DOWN, D(".25"), D(".87"), D(0))]).values()) == 0
        assert min(W.all_fill(q, c, [(DOWN, D(".25"), D(".86"), D(0))]).values()) > 0
    else:
        assert q[UP] == q[DOWN] and W.floor(q, c) > D(".5") - D(paid)


def evaluate(mp, side=UP, budget=".05", **changes):
    mp.setenv(W.LOSS_OPEN_RETAIN_ENV, budget)
    d = dict(orders=[G.bid(side, ".12", ".10"), G.bid(side, ".12", ".05")],
             qty={UP: D(".50"), DOWN: D(".50")}, cost={UP: D(".275"), DOWN: D(".23")},
             fills=[(DOWN, D(".50"), D(".23")), (UP, D(".50"), D(".275"))],
             pending=[], cfg=dict(W.DEFAULTS, add_qty=D(".50")), fee=D(0),
             fits=bool, future_fits=lambda a, b: True, stale_s="1", ceiling=D(".98"),
             book={"bid": ".10" if side == UP else ".88", "ask": ".12" if side == UP else ".90",
                   "bid_shares": "1", "ask_shares": "1", "age_s": ".05"})
    return W.repair_balanced(**dict(d, **changes))


@pytest.mark.parametrize("side", [UP, DOWN])
def test_smallest_qualifying_lot_targets_both_outcomes(monkeypatch, side):
    (w,), tr = evaluate(monkeypatch, side)
    assert (w["side"], w["price"], w["qty"]) == (side, D(".05"), D(".10"))
    assert D(tr["floor_add_only"]) == D("-.01")
    assert D(tr["if_paired"]) == W.PAYOFF_MIN_IMPROVE
    assert D("-.005") + D(".09") * D(".07") < W.PAYOFF_MIN_IMPROVE
    assert evaluate(monkeypatch, side, fee=D(".005"))[0][0]["qty"] == D(".12")


@pytest.mark.parametrize("changes", [
    {"budget": ""}, {"budget": "0"}, {"budget": ".00x"}, {"fee": D(".01")},
    {"fits": lambda orders: False}, {"future_fits": lambda a, b: False},
    {"pending": [(UP, D(".01"), D(".05"), D("0"))]}, {"ceiling": None},
    {"book": {"bid": ".10", "ask": ".12", "age_s": "3", "bid_shares": "10"}},
    {"book": {"bid": ".10", "ask": ".12", "age_s": ".1", "bid_shares": ".09"}},
    {"book": {"bid": ".10", "ask": ".12", "age_s": ".1"}},
    {"orders": [G.bid(UP, ".09", ".05")]},
    {"orders": [dict(G.bid(UP, ".12", ".05"), post_only=False)]},
])
def test_never_invent_size_room_or_liquidity(monkeypatch, changes):
    assert evaluate(monkeypatch, **changes)[0] == []


# Synthetic orders and scheduled fills, no inferred queue or venue economics.
BOOK = [(0., ".48", ".50"), (7.4, ".52", ".54"), (55., ".10", ".12")]


def test_same_opening_debt_and_fill_schedule_can_finish_positive(tmp_path, monkeypatch):
    fills = [(7.4, DOWN), (75., UP), (150., DOWN)]
    old = G.run(tmp_path, monkeypatch, fills, BOOK)
    new = G.run(tmp_path, monkeypatch, fills, BOOK, switch="REPAIR")
    assert old.posts[2] == new.posts[2] and len(I.W.takers(new)) == 1
    assert A.payoff(old) == {s: D("-.0026") for s in W.SIDES}
    assert [(s, p, q) for t, s, p, q in new.posts if 55 < t < 150] == [
        (UP, D(".05"), D(".10")), (DOWN, D(".88"), D(".10"))]
    assert A.payoff(new) == {s: D(".0020") for s in W.SIDES}
    assert I.qty(new, UP) == I.qty(new, DOWN) == D(".60")


@pytest.mark.parametrize("completion,expected", [
    ([], "-.010"), ([(150., DOWN, ".05")], "-.004"),
    ([(150., DOWN, ".05"), (175., DOWN)], ".002"),
])
def test_only_booked_fills_move_the_floor(tmp_path, monkeypatch, completion, expected):
    sim = G.run(tmp_path, monkeypatch, [(7.4, DOWN), (75., UP)] + completion, BOOK, switch="REPAIR")
    assert min(A.payoff(sim).values()) == D(expected)
    assert not any(s == UP for t, s, p, q in sim.posts if 75 < t < 150)
    assert any(r.get("repair", {}).get("why") == "CONDITIONAL_REPAIR" for _, r in A.ps_traces(sim))


def test_profitable_opening_and_reversals_unchanged(tmp_path, monkeypatch):
    rows = A.REVERSAL + [(180., ".30", ".32")]
    fills = A.TWO_RUNGS + [(150., DOWN), (165., DOWN), (205., UP)]
    sims = [G.run(tmp_path, monkeypatch, fills, rows, switch=m) for m in ("ON", "REPAIR")]
    assert sims[0].posts[2:] == sims[1].posts[2:]
    assert A.payoff(sims[0]) == A.payoff(sims[1])


def test_partial_add_pairs_only_real_quantity_and_recomputes_residual_debt(tmp_path, monkeypatch):
    sim = G.run(tmp_path, monkeypatch, [(7.4, DOWN), (75., UP, ".04"), (90., DOWN),
                                        (112., UP), (135., DOWN)], BOOK, switch="REPAIR")
    assert [(s, q) for t, s, p, q in sim.posts if t > 75] == [
        (DOWN, D(".04")), (UP, D(".06")), (DOWN, D(".06"))]
    assert A.payoff(sim) == {s: D(".0020") for s in W.SIDES}


@pytest.mark.parametrize("second_chance", [False, True])
def test_costlier_completion_still_leaves_debt_until_another_cycle_fills(
        tmp_path, monkeypatch, second_chance):
    fills = [(7.4, DOWN), (75., UP), (135., DOWN)]
    rows = BOOK + [(80., ".05", ".07")]
    if second_chance:
        rows += [(145., ".10", ".12")]
        fills += [(165., UP), (185., DOWN)]
    sim = G.run(tmp_path, monkeypatch, fills, rows, switch="REPAIR")
    assert (135., DOWN, "0.93") == sim.filled[2][:3]
    if second_chance:
        assert [(s, p, q) for t, s, p, q in sim.posts if t > 145] == [
            (UP, D(".05"), D(".08")), (DOWN, D(".88"), D(".08"))]
        assert A.payoff(sim) == {s: D(".0026") for s in W.SIDES}
    else:
        assert A.payoff(sim) == {s: D("-.0030") for s in W.SIDES}


@pytest.mark.parametrize("side", [UP, DOWN])
@pytest.mark.parametrize("bid_size,ask_size,expected", [
    (".09", "1", False), ("1", ".09", False), (".10", "1", True),
    ("1", ".10", True), (None, "1", False), ("1", None, False),
])
def test_repair_requires_both_touches(monkeypatch, side, bid_size, ask_size, expected):
    book = dict(bid=".10" if side == UP else ".88", ask=".12" if side == UP else ".90",
                bid_shares=bid_size, ask_shares=ask_size, age_s=".05")
    orders, _ = evaluate(monkeypatch, side, book=book)
    assert bool(orders) == expected
