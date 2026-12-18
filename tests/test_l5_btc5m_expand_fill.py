"""EXPANSION FILL (L5_BTC5M_EXPAND_FILL, default off). Offline; stage-5 limits. Reproduces the 2026-12-18
05:35Z state (adaptive.expand = {UP: 2.00, DOWN: 2.00} with the cheap ladder on): the ladder dropped the
expansion's dear side and capped rungs at 0.60; a complemented rung latched expansion off. Nothing here is
venue evidence."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_adaptive_open_size as A
from tests import test_l5_btc5m_cheap_ladder as L
from tests.test_l5_btc5m_adaptive_open_size import stage5  # noqa: F401  (fixture)

UP, DOWN = "UP", "DOWN"
XF = WW.EXPAND_FILL_ENV


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in (XF, WW.EXPAND_RESERVE_ENV, WW.LOSS_OPEN_RETAIN_ENV, WW.PROGRESSIVE_OPEN_ENV, WW.SIZE_LOTS_ENV):
        monkeypatch.delenv(k, raising=False)
    WW.adaptive_reset()
    yield
    WW.adaptive_reset()
    WW.SIZE_STATE["open_target"] = None


def _paired(monkeypatch):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    monkeypatch.setenv(WW.PROGRESSIVE_OPEN_ENV, "1,3")
    o, _ = A.step("0.59")
    px = {x["side"]: x["price"] for x in o}
    return ({UP: D("1"), DOWN: D("1")}, {UP: px[UP], DOWN: px[DOWN]},
            [(DOWN, D("1"), px[DOWN]), (UP, D("1"), px[UP])])


#: the 05:35-like expansion proposal: 2.00 per side, cheap side DOWN (UP bid 0.59)
EXP = [{"side": UP, "price": D("0.55"), "qty": D("2.00"), "kind": "ACCUM_2S", "post_only": True, "expand": True},
       {"side": DOWN, "price": D("0.38"), "qty": D("2.00"), "kind": "ACCUM_2S", "post_only": True, "expand": True}]


QTY = {UP: D("1"), DOWN: D("1")}
COST = {UP: D("0.48"), DOWN: D("0.50")}


def lad(**kw):
    #: the paired 1/1 opening of 05:35 (no size-aware threshold here: the ladder rule alone)
    WW.SIZE_STATE["open_target"] = D("1")                    # progressive first stage 1 established
    return L.ladder(qty=dict(QTY), cost=dict(COST), **kw)


def budget(b):
    return lambda orders: sum((o["qty"] * o["price"] for o in orders), D(0)) <= D(b)


def test_flag_off_ladder_unchanged_and_drops_dear_side():
    a = lad(want=[dict(w) for w in EXP], slots=4, fits=budget("2"))
    plain = [{k: v for k, v in w.items() if k != "expand"} for w in EXP]
    b = lad(want=plain, slots=4, fits=budget("2"))
    assert A.strip(a) == A.strip(b)
    out, tr = a
    assert all(o["side"] == DOWN for o in out) and tr["dear_side_not_placed"]
    assert max(o["qty"] for o in out) <= D("0.12") and "expand_fill" not in tr


def test_flag_off_propose_set_byte_identical(monkeypatch):
    qty, cost, fills = _paired(monkeypatch)
    a = A.step("0.59", qty=qty, cost=cost, fills=fills)
    assert not any("expand" in x for x in a[0])
    WW.adaptive_reset(); WW.set_size_arm(None)
    monkeypatch.setenv(XF, "on")                              # only the exact value enables
    _paired(monkeypatch)
    b = A.step("0.59", qty=qty, cost=cost, fills=fills)
    assert A.strip(a) == A.strip(b)


def test_flag_on_marks_expansion_only(monkeypatch):
    monkeypatch.setenv(XF, "ON")
    qty, cost, fills = _paired(monkeypatch)
    o, tr = A.step("0.59", qty=qty, cost=cost, fills=fills)
    assert tr["size_aware"]["adaptive"]["expand"] == {UP: "2.00", DOWN: "2.00"}
    assert o and all(x.get("expand") for x in o)
    WW.adaptive_reset(); WW.set_size_arm(None)
    o0, _ = A.step("0.59")                                    # flat opening: not an expansion
    assert not any("expand" in x for x in o0)


def test_flag_on_keeps_dear_side_and_grows_rungs_within_room(monkeypatch):
    monkeypatch.setenv(XF, "ON")
    fits = budget("1.60")
    out, tr = lad(want=[dict(w) for w in EXP], slots=4, fits=fits)
    assert fits(out)
    dear = [o for o in out if o["side"] == UP]
    assert len(dear) == 1 and dear[0]["post_only"] and D("0.12") < dear[0]["qty"] <= D("2.00")
    rungs = [o for o in out if o["kind"] == "LADDER_RUNG"]
    assert rungs and all(o["post_only"] for o in rungs)
    assert max(o["qty"] for o in rungs) > D("0.12")           # rung grew past the configured size
    assert sum(o["qty"] for o in rungs) <= D("2.00")           # never above the expansion room
    assert len(out) <= 4                                      # live-order bound unchanged
    assert "dear_side_not_placed" not in tr


def test_flag_on_nothing_fits_nothing_placed(monkeypatch):
    monkeypatch.setenv(XF, "ON")
    out, _ = lad(want=[dict(w) for w in EXP], slots=4, fits=budget("0.001"))
    assert out == []


def test_latch_clears_after_complement_only_when_floor_restored(monkeypatch):
    qty, cost, fills = _paired(monkeypatch)
    WW.ADAPTIVE_STATE["stranded"] = True                      # a rung filled before its complement
    q2 = {UP: D("1.6"), DOWN: D("1.6")}
    good = {UP: cost[UP] + D("0.6") * D("0.40"), DOWN: cost[DOWN] + D("0.6") * D("0.30")}
    assert WW.floor(q2, good) >= 0
    f2 = fills + [(DOWN, D("0.6"), D("0.30")), (UP, D("0.6"), D("0.40"))]
    _, tr = A.step("0.59", qty=q2, cost=good, fills=f2)
    assert tr["size_aware"]["adaptive"]["expand"] == "STOPPED_AFTER_STRAND"      # flag off: latched
    monkeypatch.setenv(XF, "ON")
    _, tr = A.step("0.59", qty=q2, cost=good, fills=f2)
    ax = tr["size_aware"]["adaptive"]
    assert ax["strand_cleared"] == "FLOOR_RESTORED" and ax["expand"] != "STOPPED_AFTER_STRAND"
    assert not WW.ADAPTIVE_STATE["stranded"]
    WW.ADAPTIVE_STATE["stranded"] = True                      # still unbalanced -> latched
    _, tr = A.step("0.59", qty={UP: D("1.6"), DOWN: D("1")}, cost=dict(good, DOWN=cost[DOWN]), fills=fills)
    assert tr["size_aware"]["adaptive"]["expand"] == "STOPPED_AFTER_STRAND"
    bad = {UP: D("1.0"), DOWN: D("0.9")}                      # balanced but floor < 0 -> latched
    _, tr = A.step("0.59", qty=q2, cost=bad, fills=f2)
    assert tr["size_aware"]["adaptive"]["expand"] == "STOPPED_AFTER_STRAND"
