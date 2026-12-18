"""EXPANSION RESERVE (L5_BTC5M_PROGRESSIVE_EXPAND_RESERVE, default off). Offline; stage-5 limits.
Reproduces the live 2026-12-18 02:30Z campaign blocker: with REAL fill history the 50% retention floor cut every
1 -> 3 expansion to a sliver. Nothing here is venue evidence."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_adaptive_open_size as A
from tests.test_l5_btc5m_adaptive_open_size import stage5  # noqa: F401  (fixture)

UP, DOWN = "UP", "DOWN"
XR, BUD = WW.EXPAND_RESERVE_ENV, WW.LOSS_OPEN_RETAIN_ENV


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in (XR, BUD, WW.PROGRESSIVE_OPEN_ENV):
        monkeypatch.delenv(k, raising=False)
    yield


def _open(monkeypatch):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    monkeypatch.setenv(WW.PROGRESSIVE_OPEN_ENV, "1,3")
    o, tr = A.step("0.59")
    assert A.qtys(o) == {UP: D("1.00"), DOWN: D("1.00")}
    px = {x["side"]: x["price"] for x in o}
    qty = {UP: D("1"), DOWN: D("1")}
    cost = {UP: px[UP], DOWN: px[DOWN]}
    fills = [(DOWN, D("1"), px[DOWN]), (UP, D("1"), px[UP])]       # real fill history (live order)
    return qty, cost, fills


def _expand(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    qty, cost, fills = _open(monkeypatch)
    return A.step("0.59", qty=qty, cost=cost, fills=fills) + (qty, cost, fills)


def test_unset_reproduces_live_sliver(monkeypatch):
    o, tr, *_ = _expand(monkeypatch, **{BUD: "0.40"})
    assert tr["size_aware"]["adaptive"]["expand"] == {UP: "2.00", DOWN: "2.00"}
    assert "reserve" not in tr["size_aware"]["adaptive"]
    q = A.qtys(o)
    assert q[UP] == q[DOWN] and q[UP] < D("0.25")            # the live 0.08-class cut
    assert any(t.get("why") == "RESERVE" for t in tr["tries"])


def test_retain_budget_lets_expansion_grow_within_budget(monkeypatch):
    o, tr, qty, cost, fills = _expand(monkeypatch, **{BUD: "0.40", XR: "RETAIN_BUDGET"})
    assert tr["size_aware"]["adaptive"]["reserve"] == "RETAIN_BUDGET"
    q = A.qtys(o)
    assert q[UP] == q[DOWN] and D("0.25") < q[UP] <= D("2.00")
    assert tr["subset_risk"]["ok"]
    allo = [(x["side"], x["qty"], x["price"], D(0)) for x in o]
    hw = WW.high_water(fills)
    #: every fill subset keeps the floor at or above high water - 0.40
    assert min(WW.reserved(qty, cost, allo).values()) >= min(hw - D("0.40"), WW.floor(qty, cost))
    #: and the next cent up would breach it (largest admissible, not an arbitrary size)
    up1 = [(s, qq + D("0.01"), p, f) for s, qq, p, f in allo]
    assert min(WW.reserved(qty, cost, up1).values()) < min(hw - D("0.40"), WW.floor(qty, cost))


@pytest.mark.parametrize("bud", [None, "", "x", "0.41", "0.005"])
def test_no_readable_budget_is_fail_closed(monkeypatch, bud):
    env = {XR: "RETAIN_BUDGET"}
    if bud is not None:
        env[BUD] = bud
    o, tr, *_ = _expand(monkeypatch, **env)
    q = A.qtys(o)
    assert q.get(UP, D(0)) < D("0.25")                        # never larger than the existing rule (0 = none)


@pytest.mark.parametrize("val", ["on", "RETAIN", "1", " RETAIN_BUDGET_X"])
def test_only_exact_value_enables(monkeypatch, val):
    a, ta, *_ = _expand(monkeypatch, **{BUD: "0.40"})
    WW.adaptive_reset(); WW.set_size_arm(None)
    b, tb, *_ = _expand(monkeypatch, **{BUD: "0.40", XR: val})
    assert A.strip(a) == A.strip(b) and A.strip(ta) == A.strip(tb)


def test_does_not_touch_non_expansion_sets(monkeypatch):
    """opening and one-leg states are byte-identical with the switch on."""
    monkeypatch.setenv(BUD, "0.40")
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    monkeypatch.setenv(WW.PROGRESSIVE_OPEN_ENV, "1,3")
    states = [dict(), dict(qty={UP: D("1"), DOWN: D("0")}, cost={UP: D("0.55"), DOWN: D("0")},
                           fills=[(UP, D("1"), D("0.55"))], own=[(DOWN, D("1"), D("0.35"))])]
    for st in states:
        WW.adaptive_reset(); WW.set_size_arm(None)
        monkeypatch.delenv(XR, raising=False)
        a = A.step("0.59", **st)
        WW.adaptive_reset(); WW.set_size_arm(None)
        monkeypatch.setenv(XR, "RETAIN_BUDGET")
        b = A.step("0.59", **st)
        assert A.strip(a[0]) == A.strip(b[0]) and A.strip(a[1]) == A.strip(b[1])


def test_hard_limits_still_bind(monkeypatch):
    """the budget relaxes only the retention floor; subset risk (window loss / unmatched / per side) and cap
    room are re-checked on every size the search admits."""
    o, tr, qty, cost, fills = _expand(monkeypatch, **{BUD: "0.40", XR: "RETAIN_BUDGET"})
    for x in o:
        assert x["qty"] * x["price"] + cost[x["side"]] <= A.LIM.get("per_side_usd", D("4"))
    assert tr["subset_risk"]["ok"]
