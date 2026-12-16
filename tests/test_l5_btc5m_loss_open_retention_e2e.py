"""Both candidate switches ON together, through the whole session.

Offline, SIMULATED venue: the recorded 2026-12-16 one-legged openings
(01:15Z, 01:40Z) and the profitable two-maker opening (00:50Z) replayed
through the real session with the opening taker recovery at its approved
terms (pair cap 1.15, allowance 0.08), the maker payoff completion ON, and

* L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING=VENUE
* L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD=<B>

Fills are only the recorded live fills, so what this shows is which ORDERS
the controller sends -- never a result.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_ww_open_taker as T

UP, DOWN = "UP", "DOWN"
FEE = {X.WW_OPEN_TAKER_FEE_ROUNDING_ENV: "VENUE"}
#: name -> (the taker order, the cheap side after the opening)
CASES = {"0115z": (["SEND", 10.0, UP, "0.58", "0.50", False], DOWN),
         "0140z": (["SEND", 5.0, DOWN, "0.74", "0.50", False], UP)}


def run(tmp_path, mp, name, extra=None):
    env = T.terms("1.15", "0.08", **{P.KEY: "ON"})
    env.update(extra or {})
    return T.run(tmp_path, mp, name, env)


def after(sim, taker):
    return [e for e in sim.ev[sim.ev.index(taker) + 1:] if e[0] == "SEND"]


@pytest.mark.parametrize("name", sorted(CASES))
def test_fee_switch_alone_changes_the_fee_and_no_order(tmp_path, monkeypatch,
                                                       name):
    a, b = run(tmp_path, monkeypatch, name), run(tmp_path, monkeypatch, name,
                                                 FEE)
    assert a.ev == b.ev and a.inv == b.inv
    pa, pb = T.crossed(a)[0]["plan"], T.crossed(b)[0]["plan"]
    assert (pa["fee"], pb["fee"]) == ("0.02", "0.01")
    assert pb["fee_rounding"] == "VENUE" and "fee_rounding" not in pa
    assert D(pb["projected_loss_usd"]) == D(pa["projected_loss_usd"]) - D(
        "0.01") <= D("0.08")


@pytest.mark.parametrize("name", sorted(CASES))
def test_unset_budget_keeps_the_full_lot_sets_after_a_loss_opening(
        tmp_path, monkeypatch, name):
    taker, cheap = CASES[name]
    sim = run(tmp_path, monkeypatch, name, FEE)
    dear = UP if cheap == DOWN else DOWN
    #: the behaviour of the live 05:25Z / 05:35Z / 06:05Z / 06:15Z losses:
    #: a full 0.5 on the DEAR side straight after the taker
    assert [e for e in after(sim, taker)
            if e[2] == dear and e[4] == "0.50" and e[1] == taker[1]]


@pytest.mark.parametrize("name", sorted(CASES))
def test_budget_zero_sends_nothing_after_a_loss_opening(tmp_path, monkeypatch,
                                                        name):
    taker, _ = CASES[name]
    sim = run(tmp_path, monkeypatch, name,
              dict(FEE, **{WW.LOSS_OPEN_RETAIN_ENV: "0"}))
    assert T.takers(sim) and len(T.takers(sim)) == 1
    assert after(sim, taker) == []
    assert sim.inv[UP]["qty"] == sim.inv[DOWN]["qty"] == D("0.5")


@pytest.mark.parametrize("name", sorted(CASES))
def test_budget_005_rests_only_cheap_side_orders_inside_the_budget(
        tmp_path, monkeypatch, name):
    taker, cheap = CASES[name]
    sim = run(tmp_path, monkeypatch, name,
              dict(FEE, **{WW.LOSS_OPEN_RETAIN_ENV: "0.05"}))
    sends = after(sim, taker)
    assert sends
    #: never the dear side, never a taker, one order at a time
    assert {e[2] for e in sends} == {cheap}
    assert all(e[5] is True for e in sends)
    #: each order alone can lower the floor by at most the budget
    assert all(D(e[3]) * D(e[4]) <= D("0.05") for e in sends)
    #: the first one is the small clip, not a full lot
    assert sends[0][4] == "0.12"
    #: a full 0.5 is only ever posted at 0.10 or under
    assert all(D(e[3]) <= D("0.10") for e in sends if e[4] == "0.50")
    live = set()
    for e in sim.ev[sim.ev.index(taker) + 1:]:
        key = (e[2], e[3], e[4])
        if e[0] == "SEND":
            live.add(key)
            assert len(live) == 1
        else:
            live.discard(key)


@pytest.mark.parametrize("budget", [None, "0", "0.05"])
def test_profitable_opening_is_unchanged_by_both_switches(tmp_path,
                                                          monkeypatch, budget):
    extra = dict(FEE)
    if budget is not None:
        extra[WW.LOSS_OPEN_RETAIN_ENV] = budget
    sim = run(tmp_path, monkeypatch, "0050z", extra)
    assert T.takers(sim) == []
    assert sim.ev == run(tmp_path, monkeypatch, "0050z").ev


def test_limits_are_unchanged_by_both_switches(tmp_path, monkeypatch):
    a = run(tmp_path, monkeypatch, "0140z")
    b = run(tmp_path, monkeypatch, "0140z",
            dict(FEE, **{WW.LOSS_OPEN_RETAIN_ENV: "0.05"}))
    assert a.limits == b.limits and a.ex.max_live_orders == b.ex.max_live_orders
