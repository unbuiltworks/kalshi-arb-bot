"""Repair after a scripted taker fee has been booked. Synthetic fills, no forecast."""
from decimal import Decimal as D

import pytest

from tests.l5_btc5m_research_session import research_session  # noqa: F401

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as W
from src import l5_btc5m_profit_keep as PK
from tests import test_l5_btc5m_repair_balanced as B
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"


def run(tmp_path, mp, fills, *, mode="ON", fee=".02", book=B.BOOK):
    mp.setenv(W.FINISH_GAP_ENV, "REPAIR")
    mp.setenv(W.KEEP_VALID_RESTING_ENV, "1")
    mp.setenv(W.INCREMENTAL_REPAIR_ENV, mode)
    mp.setitem(B.I.PROD, X.WW_OPEN_TAKER_LOSS_ENV, "0.04")
    mp.setenv(PK.ENV, '{"retain":0.60}')

    def setup(sim):
        read = sim.venue.order

        def charged(oid):
            row = read(oid)
            if sim.venue.by_oid[oid]["post_only"] is not True:
                row["commissionNotionalTotalCollected"] = {"value": fee}
            return row

        sim.venue.order = charged

    sim = B.A.run(tmp_path, mp, "BOTH", [(7.4, DOWN)] + fills,
                  rows=book, loop=True, setup=setup)
    B.I.invariants(sim)
    assert len(B.I.W.takers(sim)) == 1
    assert all(ok for _, ok, _, _ in sim.risk)
    state = sim.ex._profit_lock_state(B.I.F.M0)
    assert state["ok"] and not state["pending"]
    return sim, state


CYCLES = [(75., UP), (90., DOWN), (112., UP), (135., DOWN),
          (155., UP), (170., DOWN)]


@pytest.mark.parametrize("mode,n,expected", [
    ("OFF", 6, "-.0250"), ("on", 6, "-.0250"), ("ON", 0, "-.0250"),
    ("ON", 1, "-.0310"), ("ON", 2, "-.0166"), ("ON", 3, "-.0226"),
    ("ON", 4, "-.0082"), ("ON", 5, "-.0142"), ("ON", 6, ".0002")])
def test_fee_once_and_every_truncation(tmp_path, monkeypatch, mode, n, expected):
    sim, st = run(tmp_path, monkeypatch, CYCLES[:n], mode=mode)
    # Verify from the actual fee-carrying ledger rather than the gross test helper.
    assert sum(c for _, _, c in st["fills"][:2]) == D(".525")
    assert len(st["fills"]) == 2 + (n if mode == "ON" else 0)
    assert W.floor(st["qty"], st["cost"]) == D(expected)
    if n == 6 and mode == "ON":
        assert W.payoffs(st["qty"], st["cost"]) == {UP: D(".0002"), DOWN: D(".0002")}
    if n == 1:
        assert not any(s == UP and t > 75 for t, s, p, q in sim.posts)
        assert W.payoffs(st["qty"], st["cost"])[UP] == D(".089")


def test_real_partial_quantity_only(tmp_path, monkeypatch):
    sim, st = run(tmp_path, monkeypatch, [(75., UP, ".04"), (110., DOWN)])
    assert next((s, q) for t, s, p, q in sim.posts if t > 75) == (DOWN, D(".04"))
    assert st["qty"] == {UP: D(".54"), DOWN: D(".54")}
    assert W.floor(st["qty"], st["cost"]) == D("-.0222")


def test_adverse_book_no_automatic_credit(tmp_path, monkeypatch):
    # If the second leg never fills, no profit is booked even if it was quoted.
    sim, st = run(tmp_path, monkeypatch, [(75., UP)],
                  book=B.BOOK + [(77., ".01", ".03")])
    assert W.floor(st["qty"], st["cost"]) == D("-.031")
    assert all(s != UP for t, s, _, _ in sim.posts if t > 75)


def proposal(mp, side=UP, **kw):
    mp.setenv(W.INCREMENTAL_REPAIR_ENV, "ON")
    mp.setenv(W.FINISH_GAP_ENV, "REPAIR")
    options = dict(cost={UP: D(".295"), DOWN: D(".23")},
                   fills=[(DOWN, D(".5"), D(".23")), (UP, D(".5"), D(".295"))],
                   t_in_window_s="55")
    return B.evaluate(mp, side, **dict(options, **kw))


@pytest.mark.parametrize("side", [UP, DOWN])
def test_both_sides_only_one_existing_quote(monkeypatch, side):
    (w,), tr = proposal(monkeypatch, side)
    assert tr["why"] == "CONDITIONAL_REPAIR_STEP"
    assert w["side"] == side and w["post_only"] is True and w["price"] == D(".05")
    assert w["qty"] == D(".12")
    assert D(tr["floor_add_only"]) == D("-.031")
    assert D(tr["if_paired"]) == D("-.0166")
    assert D(tr["stressed_pair_gain"]) == D(".006")


@pytest.mark.parametrize("kw", [
    dict(t_in_window_s=None), dict(t_in_window_s="256"), dict(t_in_window_s="-1"),
    dict(t_in_window_s="NaN"), dict(budget=""), dict(budget="0"),
    dict(pending=[(DOWN, D(".12"), D(".88"), D(0))]),
    dict(ceiling=None), dict(fee=D(".01")), dict(fits=lambda orders: False),
    dict(future_fits=lambda a, b: False), dict(orders=[B.G.bid(UP, ".08", ".05")]),
    dict(orders=[dict(B.G.bid(UP, ".12", ".05"), post_only=False)]),
    dict(book=dict(bid=".1", ask=".12", age_s=".1", bid_shares="1")),
    dict(book=dict(bid=".1", ask=".12", age_s=".1", bid_shares=".01", ask_shares="1")),
    dict(book=dict(bid=".1", ask=".12", age_s=".1", min_trade_qty=".15",
                   bid_shares="1", ask_shares="1")),
    dict(book=dict(bid=".1", ask=".12", age_s="2", bid_shares="1", ask_shares="1")),
    dict(book=dict(bid=".08", ask=".12", age_s=".1", bid_shares="1", ask_shares="1")),
])
def test_refusals(monkeypatch, kw):
    assert proposal(monkeypatch, **kw)[0] == []


def test_original_full_repair_has_priority(monkeypatch):
    monkeypatch.setenv(W.INCREMENTAL_REPAIR_ENV, "ON")
    monkeypatch.setenv(W.FINISH_GAP_ENV, "REPAIR")
    (w,), tr = B.evaluate(monkeypatch, t_in_window_s="100")
    assert w["qty"] == D(".10")
    assert tr["why"] == "CONDITIONAL_REPAIR"


@pytest.mark.parametrize("qty", [{UP: D(".5"), DOWN: D(0)}, {UP: D(".54"), DOWN: D(".5")}])
def test_no_new_repair_from_uneven_holdings(monkeypatch, qty):
    orders, tr = proposal(monkeypatch, qty=qty, orders=[])
    assert not orders and tr["why"] == "OUTSIDE_BALANCED_REPAIR"


def test_spending_bound(monkeypatch):
    (w,), tr = proposal(monkeypatch, orders=[B.G.bid(UP, ".25", ".05")],
                        cost={UP: D(".33"), DOWN: D(".23")},
                        fills=[(DOWN, D(".5"), D(".23")), (UP, D(".5"), D(".33"))],
                        book=dict(bid=".15", ask=".20", age_s=".01", bid_shares=1, ask_shares=1))
    assert w["qty"] <= D(".12")
    assert D(tr["floor_now"]) - D(tr["floor_add_only"]) <= D(".01")
