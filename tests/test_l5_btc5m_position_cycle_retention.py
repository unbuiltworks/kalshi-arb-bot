"""S01 / S03 / S08 / S09. No transfer of crossing authority to makers."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_first_check_fees import _run

UP, DOWN = "UP", "DOWN"


@pytest.mark.parametrize("heavy", [UP, DOWN])
@pytest.mark.parametrize("ask,net", [(".51", "-.015"), (".48", "0"), (".46", ".01")])
def test_makers_use_confirmed_surplus_after_ioc(tmp_path, heavy, ask, net):
    run, _, orders, crosses = _run(tmp_path, ask=ask, heavy=heavy)
    cross, = crosses
    assert run["recovery_check"]["ok"] and D(cross["qty"]) == D(".50")
    assert D(cross["price"]) == D(ask)
    after = orders[orders.index(cross) + 1:]
    assert D(".50") * (1 - D(".48") - D(ask)) - D(".02") == D(net)
    assert D(run["reconcile"]["fees_usd"]) == D(".02")
    if D(net) <= 0:
        assert not after
        assert all(D(run["reconcile"][f"payoff_if_{s}_usd"]) == D(net) for s in ("up", "down"))
    else:
        assert after and all(o["post_only"] for o in after)
        assert all(D(o["qty"]) * D(o["price"]) <= D(net)/2 for o in after)


def _plan(monkeypatch, *, fills, peak="0", fees=("0", "0", "0"), **extra):
    env = first_check_env()
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    qty = {s: sum((q for side, q, _ in fills if s == side), D(0)) for s in (UP, DOWN)}
    cost = {s: sum((c for side, _, c in fills if s == side), D(0)) for s in (UP, DOWN)}
    params = dict(qty=qty, cost=cost, fills=fills, pending=[], own=[], confirmed=[],
                  book=dict(bid=D(".45"), ask=D(".55")), t=20, cfg=WW.config(env),
                  limits={"exposure_usd": D(1)}, cap=D(1), peak=D(peak),
                  fees=tuple(map(D, fees)), slots=6, unsettled=False,
                  stable=True, recovered=bool(fills))
    return WW.position_cycle(**{**params, **extra})


@pytest.mark.parametrize("heavy,light", [(UP, DOWN), (DOWN, UP)])
def test_partial_ioc_allows_only_actual_gap_with_confirmed_cover(monkeypatch, heavy, light):
    fills = [(heavy, D(".50"), D(".24")), (light, D(".45"), D(".225"))]
    cover = [(light, D(".05"), D(".45"))]
    orders, tr = _plan(monkeypatch, fills=fills, own=cover, confirmed=cover)
    assert tr["why"] == "RECOVERY_REDUCE_ONLY"
    assert D(tr["retained"]) == D(tr["floor"]) == D("-.015")
    assert D(tr["floor_if_hedged"]) > D(tr["floor"])
    order, = orders
    assert order["side"] == light and order["qty"] == D(".05") and order["post_only"]
    assert _plan(monkeypatch, fills=fills, own=cover, confirmed=cover, unsettled=True)[0] == []
    assert _plan(monkeypatch, fills=fills, pending=[(*cover[0], D(0))])[0] == []


def test_high_water_still_binds_and_new_fees_cannot_fund_an_add(monkeypatch):
    fills = [(UP, D(".5"), D(".24")), (DOWN, D(".5"), D(".24"))]
    orders, tr = _plan(monkeypatch, fills=fills)
    assert orders and D(tr["retained"]) == D(".01")
    assert all(o["qty"] * o["price"] <= D(".01") for o in orders)
    assert not _plan(monkeypatch, fills=fills, peak=".04")[0]
    assert not _plan(monkeypatch, fills=fills, fees=("0", ".01", "0"))[0]


@pytest.mark.parametrize("flat,opens", [("0", True), (".0099", True), (".009901", False), (".01", False)])
def test_prior_commission_must_allow_at_least_one_legal_hedge_price(monkeypatch, flat, opens):
    orders, tr = _plan(monkeypatch, fills=[], fees=("0", flat, "0"))
    if opens:
        assert len(orders) == 2 and all(o["post_only"] for o in orders)
    else:
        assert not orders and tr["why"] == "NO_MAKER_COVER_AFTER_FEE"
