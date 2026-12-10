"""Completion pair-cap basis (meas12 add audit, 2026-12-10).

At meas12 2345z an accumulation add (UP 0.02 @ 0.74) sat on top of a matched
pair (UP 0.10 @ 0.49 + DOWN 0.10 @ 0.47). The completion cap used the UP
side's BLENDED average (0.5317), so DOWN could be bought up to 0.42 and was
filled at 0.28: a marginal pair of 1.02 and a window pair cost of 0.97 above
the 0.96 cap. L5_BTC5M_PAIR_CAP_BASIS=INVENTORY holds the whole inventory's
pair cost to the cap. Unset keeps the old rule byte-identical.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from tests.test_l5_btc5m_one_sided_control import (     # noqa: F401
    _controller_on, decide, inv, legs)

CAP = dict(straddle_max_completed_pair_cost=D("0.96"))
M2345 = inv("0.12", "0.0638", "0.10", "0.047")
W2 = inv("0.17", "0.0709", "0.24", "0.1424")


def test_helper_at_the_2345z_state():
    i = C._read_inventory(M2345)
    assert C.inventory_pair_cap_price(i, C.UP, D("0.96"), D("0.01")) \
        == D("0.22")
    # the blended rule it tightens: 0.96 - 0.5317 -> 0.42
    assert C._floor_to(D("0.96") - i[C.UP][1] / i[C.UP][0], D("0.01")) \
        == D("0.42")


def test_mode_parsing(monkeypatch):
    monkeypatch.delenv(C.PAIR_CAP_BASIS_ENV, raising=False)
    assert C.pair_cap_basis() == "HELD_AVG"
    monkeypatch.setenv(C.PAIR_CAP_BASIS_ENV, "INVENTORY")
    assert C.pair_cap_basis() == "INVENTORY"
    monkeypatch.setenv(C.PAIR_CAP_BASIS_ENV, "garbage")
    assert C.pair_cap_basis() == "INVENTORY"       # fails to the tighter rule


def _down_px(r):
    got = legs(r, C.DOWN)
    return None if not got else D(str(got[0]["price"]))


def test_unset_is_unchanged(monkeypatch):
    monkeypatch.delenv(C.PAIR_CAP_BASIS_ENV, raising=False)
    r = decide(M2345, "0.70", "0.71", t=185.0, **CAP)
    plan = r["evaluation"]["pair_completion"]
    assert D(plan["cap_price"]) == D("0.42")


def test_inventory_basis_keeps_window_pair_cost_in_cap(monkeypatch):
    monkeypatch.setenv(C.PAIR_CAP_BASIS_ENV, "INVENTORY")
    r = decide(M2345, "0.70", "0.71", t=185.0, **CAP)
    plan = r["evaluation"]["pair_completion"]
    assert D(plan["cap_price"]) == D("0.22")
    p = _down_px(r)
    assert p is None or p <= D("0.22")
    if p is not None:
        assert (D("0.0638") + D("0.047") + p * D("0.02")) / D("0.12") \
            <= D("0.96")


@pytest.mark.parametrize("held,bid,ask,t", [
    (M2345, "0.70", "0.71", 185.0), (M2345, "0.60", "0.61", 120.0),
    (W2, "0.94", "0.95", 85.0), (W2, "0.71", "0.72", 85.0)])
def test_inventory_basis_never_adds_or_raises(monkeypatch, held, bid, ask, t):
    monkeypatch.delenv(C.PAIR_CAP_BASIS_ENV, raising=False)
    off = decide(held, bid, ask, t=t, **CAP)
    monkeypatch.setenv(C.PAIR_CAP_BASIS_ENV, "INVENTORY")
    on = decide(held, bid, ask, t=t, **CAP)
    assert len(legs(on)) <= len(legs(off))
    for o in legs(on):
        same = [x for x in legs(off) if x["side"] == o["side"]]
        assert same and D(str(o["price"])) <= D(str(same[0]["price"]))
