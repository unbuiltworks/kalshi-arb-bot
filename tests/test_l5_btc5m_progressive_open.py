"""PROGRESSIVE OPENING (L5_BTC5M_PROGRESSIVE_OPEN, default off) and OPENING ROOM SHRINK
(L5_BTC5M_OPEN_ROOM_SHRINK, default off). Offline; stage-5 limits as configured live.
Nothing here is venue evidence."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_adaptive_open_size as A
from tests.test_l5_btc5m_adaptive_open_size import stage5  # noqa: F401  (fixture)

UP, DOWN = "UP", "DOWN"
PG = WW.PROGRESSIVE_OPEN_ENV


@pytest.fixture(autouse=True)
def _pg_clean(monkeypatch):
    monkeypatch.delenv(PG, raising=False)
    yield


def on(monkeypatch, stages="1,3"):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    monkeypatch.setenv(PG, stages)


# ------------------------------------------------------------------ parsing
def test_stages_parse_and_fail_closed(monkeypatch):
    env = {WW.OPEN_QTY_ENV: "5", WW.OPEN_QTY_STRICT_ENV: "ON", WW.ADAPTIVE_OPEN_ENV: "ON"}
    assert WW.progressive_stages(env) is None
    assert WW.progressive_stages(dict(env, **{PG: "1,3"})) == (D("1"), D("3"))
    assert WW.progressive_stages(dict(env, **{PG: "0.5"})) == (D("0.5"),)
    for bad in ("3,1", "1,1", "5", "6", "0", "1.005", "x", "1,2,3,4,4.5", "1,,3"):
        assert WW.progressive_stages(dict(env, **{PG: bad})) == WW.INVALID, bad
    #: preconditions: adaptive ON and strict size-aware opening
    assert WW.progressive_stages({WW.OPEN_QTY_ENV: "5", WW.OPEN_QTY_STRICT_ENV: "ON", PG: "1,3"}) == WW.INVALID
    assert WW.progressive_stages({WW.OPEN_QTY_ENV: "5", WW.ADAPTIVE_OPEN_ENV: "ON", PG: "1,3"}) == WW.INVALID


def test_next_stage():
    env = {WW.OPEN_QTY_ENV: "5", WW.OPEN_QTY_STRICT_ENV: "ON", WW.ADAPTIVE_OPEN_ENV: "ON", PG: "1,3"}
    assert [WW.progressive_next(D(h), env) for h in ("0", "1", "2.5", "3", "4")] == [
        D("1"), D("3"), D("3"), D("5"), D("5")]


# ------------------------------------------------------------------ unset / invalid
@pytest.mark.parametrize("bid", ["0.59", "0.73"])
def test_unset_is_byte_identical(monkeypatch, bid):
    monkeypatch.setenv(WW.ADAPTIVE_OPEN_ENV, "ON")
    o1, t1 = A.step(bid)
    WW.adaptive_reset()
    WW.set_size_arm(None)
    monkeypatch.setenv(PG, "")
    o2, t2 = A.step(bid)
    assert A.strip(o1) == A.strip(o2) and A.strip(t1) == A.strip(t2)


def test_invalid_refuses_the_flat_opening(monkeypatch):
    on(monkeypatch, "3,1")
    o, tr = A.step("0.59")
    assert o == [] and tr["why"] == "PROGRESSIVE_OPEN_INVALID"


# ------------------------------------------------------------------ stages
def _fill(q, px):
    return {UP: q, DOWN: q}, {s: q * px[s] for s in (UP, DOWN)}


def test_opens_one_then_expands_to_three_then_five(monkeypatch):
    on(monkeypatch)
    o, tr = A.step("0.59")
    assert tr["why"] == "OK" and A.qtys(o) == {UP: D("1.00"), DOWN: D("1.00")}
    assert all(x["kind"] == "OPEN_2S" and x["post_only"] for x in o)
    assert tr["size_aware"]["progressive"] == {"stages": ["1", "3"], "opened_qty": "1.00"}
    px = {x["side"]: x["price"] for x in o}
    #: same proposer maker prices as the full five-lot opening
    assert {s: str(p) for s, p in px.items()} == {UP: "0.55", DOWN: "0.35"}
    assert WW.SIZE_STATE["open_target"] == D("1.00")
    #: one leg filled, other resting: no expansion, the heavy side is held
    o, tr = A.step("0.59", qty={UP: D("1"), DOWN: D("0")}, cost={UP: px[UP], DOWN: D("0")},
                   own=[(DOWN, D("1"), px[DOWN])])
    assert tr["size_aware"]["adaptive"].get("expand") is None
    assert all(x["side"] == DOWN for x in o)
    #: paired at 1 -> expansion to the NEXT stage (3), not straight to 5
    q, c = _fill(D("1"), px)
    o, tr = A.step("0.59", qty=q, cost=c)
    assert tr["size_aware"]["adaptive"]["expand"] == {UP: "2.00", DOWN: "2.00"}
    assert A.qtys(o) == {UP: D("2.00"), DOWN: D("2.00")} and tr["subset_risk"]["ok"]
    #: paired at 3 -> expansion to the request (5)
    q, c = _fill(D("3"), px)
    o, tr = A.step("0.59", qty=q, cost=c)
    assert tr["size_aware"]["adaptive"]["expand"] == {UP: "2.00", DOWN: "2.00"}
    assert A.qtys(o) == {UP: D("2.00"), DOWN: D("2.00")}
    #: at 5: no further expansion
    q, c = _fill(D("5"), px)
    o, tr = A.step("0.59", qty=q, cost=c)
    assert "expand" not in tr["size_aware"]["adaptive"]


def test_strand_during_expansion_stops_further_expansion(monkeypatch):
    on(monkeypatch)
    o, _ = A.step("0.59")
    px = {x["side"]: x["price"] for x in o}
    q, c = _fill(D("1"), px)
    A.step("0.59", qty=q, cost=c)
    #: only UP of the 1->3 expansion filled
    o, tr = A.step("0.59", qty={UP: D("3"), DOWN: D("1")},
                   cost={UP: c[UP] + 2 * px[UP], DOWN: c[DOWN]})
    assert tr["size_aware"]["adaptive"]["expand"] == "STOPPED_AFTER_STRAND"
    #: the existing established-inventory Win-Win step continues: the light side completes the exact
    #: gap; any add passes the same whole-set limits
    assert {x["side"]: x["qty"] for x in o}[DOWN] == D("2.00")
    allo = [(x["side"], x["qty"], x["price"], x["qty"] * A.cfg()["maker_fee_per_share"]) for x in o]
    assert WW.subset_risk({UP: D("3"), DOWN: D("1")}, {UP: c[UP] + 2 * px[UP], DOWN: c[DOWN]},
                          allo, A.LIM)["ok"]


def test_lots_scale_from_five(monkeypatch):
    on(monkeypatch)
    A.step("0.59")
    assert WW.scaling_target(A.cfg()) == D("5")


@pytest.mark.parametrize("bid", ["0.29", "0.59", "0.73", "0.85"])
def test_every_stage_is_within_the_limits(monkeypatch, bid):
    on(monkeypatch)
    o, tr = A.step(bid)
    if o:
        allo = [(x["side"], x["qty"], x["price"], x["qty"] * A.cfg()["maker_fee_per_share"]) for x in o]
        assert WW.subset_risk(A.Z, A.Z, allo, A.LIM)["ok"]
        assert max(x["qty"] for x in o) <= D("1")


# ------------------------------------------------------------------ room shrink (executor, pure)
def _legs(q="5", pu="0.82", pd="0.11"):
    return [{"side": UP, "qty": D(q), "price": D(pu)}, {"side": DOWN, "qty": D(q), "price": D(pd)}]


def test_room_shrink_switch():
    assert X.open_room_shrink_on({}) is False
    for v in ("on", "1", " ON"):
        assert X.open_room_shrink_on({X.OPEN_ROOM_SHRINK_ENV: v}) is False
    assert X.open_room_shrink_on({X.OPEN_ROOM_SHRINK_ENV: "ON"}) is True


def test_room_shrink_23_35z_case():
    """23:35Z: 5-lot worst case 4.10 (5 x 0.82) against 1.3134 room."""
    got = X.open_room_shrink_legs(_legs(), {"worst_case_loss_usd": "4.10", "loss_room_usd": "1.3134"})
    assert [w["qty"] for w in got] == [D("1.56"), D("1.56")]
    assert D("1.56") * D("0.82") <= D("1.3134")
    assert all(w["room_shrink"] and w["price"] in (D("0.82"), D("0.11")) for w in got)


@pytest.mark.parametrize("detail", [None, {}, {"worst_case_loss_usd": "x", "loss_room_usd": "1"},
                                    {"worst_case_loss_usd": "0", "loss_room_usd": "1"},
                                    {"worst_case_loss_usd": "4", "loss_room_usd": "0"},
                                    {"worst_case_loss_usd": "4", "loss_room_usd": "0.001"},
                                    {"worst_case_loss_usd": "1", "loss_room_usd": "5"}])
def test_room_shrink_refuses_unreadable_or_useless(detail):
    assert X.open_room_shrink_legs(_legs(), detail) is None


def test_room_shrink_needs_two_equal_legs():
    d = {"worst_case_loss_usd": "4.10", "loss_room_usd": "1.3"}
    assert X.open_room_shrink_legs(_legs()[:1], d) is None
    l2 = _legs()
    l2[1]["qty"] = D("4")
    assert X.open_room_shrink_legs(l2, d) is None
