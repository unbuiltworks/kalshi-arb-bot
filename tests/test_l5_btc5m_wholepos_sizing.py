"""L5_BTC5M_WHOLEPOS_SIZING=ON (default off): whole-position quantity rules on the seed path.

(a) the cheap-side ladder's top rung on the UNDERWEIGHT side is sized to the whole-position gap-closure
quantity (worst case must strictly rise; caller's whole-set check binds; never below the clip);
(b) an add to the OVERWEIGHT side is quoted only if it raises the whole-position worst case or an
executable matched lock (other side's ask + worst taker fee) exists below $1 all-in now.
No price, cap, ceiling, per-contract gate or limit changes; the opening taker recovery is untouched.
Offline mechanism tests only (never venue or economic evidence)."""
from __future__ import annotations

import os
import tempfile
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_cheap_ladder as CL
from tests import test_l5_btc5m_ww_open_taker as T

UP, DOWN = "UP", "DOWN"
ONE_ = {WW.WHOLEPOS_SIZING_ENV: "ON"}
HERE = os.path.dirname(os.path.abspath(__file__))
LANE = A.proposed(A.load_lane(os.path.join(HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json")),
                  "0.5", scaled=True)


def test_switch_exact_on_only(monkeypatch):
    assert not WW.wholepos_sizing_on({})
    for v in ("on", "YES", "1", "ON "):
        assert WW.wholepos_sizing_on({WW.WHOLEPOS_SIZING_ENV: v}) is (v.strip() == "ON")


# ------------------------------------------------------------------ pure quantity rules
def test_gap_qty_closes_the_share_gap_and_counts_fees():
    qty, cost = {UP: D("1.0"), DOWN: D("0.5")}, {UP: D("0.60"), DOWN: D("0.20")}
    #: any price < 1: worst case rises up to the share gap -> q = 0.50 (k = 1)
    assert WW.wholepos_gap_qty(qty=qty, cost=cost, pending=[], side=DOWN, px=D("0.30"), fee=D("0.01"),
                               qty_max=D("0.5"), min_qty=D("0.01")) == D("0.50")
    #: price + fee >= 1: no lot improves -> None
    assert WW.wholepos_gap_qty(qty=qty, cost=cost, pending=[], side=DOWN, px=D("0.99"), fee=D("0.01"),
                               qty_max=D("0.5"), min_qty=D("0.01")) is None


def test_gap_qty_counts_resting_orders_at_their_worst():
    qty, cost = {UP: D("1.0"), DOWN: D("0.5")}, {UP: D("0.60"), DOWN: D("0.20")}
    #: a resting DOWN bid of 0.3 already covers part of the gap at its worst: the worst outcome is UP
    #: winning; extra DOWN only costs there once DOWN >= UP, so the improving interval shrinks
    pend = [(DOWN, D("0.30"), D("0.20"), D("0"))]
    q = WW.wholepos_gap_qty(qty=qty, cost=cost, pending=pend, side=DOWN, px=D("0.30"), fee=D("0"),
                            qty_max=D("0.5"), min_qty=D("0.01"))
    assert q is not None and q <= D("0.50")
    w0 = WW.wpr_worst(qty, cost, pend)
    w1 = WW.wpr_worst(dict(qty, DOWN=qty[DOWN] + q), dict(cost, DOWN=cost[DOWN] + q * D("0.30")), pend)
    assert w1 > w0


def test_add_ok_requires_improvement_or_executable_lock():
    qty, cost = {UP: D("0.5"), DOWN: D("0.62")}, {UP: D("0.31"), DOWN: D("0.12")}
    #: DOWN overweight; DOWN bid 0.12, UP ask 0.87 (+ taker fee ~0.012): 0.12 + 0.87 + 0.012 > 1 - refused
    ok, why = WW.wholepos_add_ok(qty=qty, cost=cost, pending=[], side=DOWN, px=D("0.12"), q=D("0.12"),
                                 fee=D("0"), book={"bid": "0.86", "ask": "0.87"})
    assert not ok and why == "NO_LOCK_NO_IMPROVEMENT"
    #: a deep rung: 0.05 + 0.87 + 0.0124 < 1 -> executable matched lock
    ok, why = WW.wholepos_add_ok(qty=qty, cost=cost, pending=[], side=DOWN, px=D("0.05"), q=D("0.12"),
                                 fee=D("0"), book={"bid": "0.86", "ask": "0.87"})
    assert ok and why == "EXECUTABLE_LOCK"
    #: stale / unreadable book: refused (fail closed), never admitted on a guess
    ok, why = WW.wholepos_add_ok(qty=qty, cost=cost, pending=[], side=DOWN, px=D("0.12"), q=D("0.12"),
                                 fee=D("0"), book=None)
    assert not ok and why == "BOOK_UNREADABLE"


# ------------------------------------------------------------------ the ladder (pure)
def _lad(monkeypatch, on, **kw):
    monkeypatch.setenv(WW.WHOLEPOS_SIZING_ENV, "ON" if on else "")
    return CL.ladder(**kw)


def test_ladder_switch_off_is_identical(monkeypatch):
    lots = {UP: [(D("0.30"), D("0.40"))], DOWN: []}
    kw = dict(qty={UP: D("0.8"), DOWN: D("0.5")}, cost={UP: D("0.36"), DOWN: D("0.25")}, lots=lots)
    monkeypatch.delenv(WW.WHOLEPOS_SIZING_ENV, raising=False)
    a = CL.ladder(**kw)
    b = _lad(monkeypatch, False, **kw)
    assert a == b and "wholepos_sizing" not in b[1]


def test_top_rung_takes_the_whole_position_gap(monkeypatch):
    #: UP 0.8 vs DOWN 0.5: 0.30 UP unmatched at 0.40; DOWN is the cheap AND underweight side
    lots = {UP: [(D("0.30"), D("0.40"))], DOWN: []}
    kw = dict(qty={UP: D("0.8"), DOWN: D("0.5")}, cost={UP: D("0.36"), DOWN: D("0.25")}, lots=lots)
    off = _lad(monkeypatch, False, **kw)[0]
    on, tr = _lad(monkeypatch, True, **kw)
    r_off = [o for o in off if o["kind"] == "LADDER_RUNG"]
    r_on = [o for o in on if o["kind"] == "LADDER_RUNG"]
    assert r_off[0]["qty"] == D("0.12") and r_on[0]["qty"] == D("0.30")
    assert r_on[0]["price"] == r_off[0]["price"]                     # price unchanged
    assert tr["wholepos_sizing"]["gap_qty"] == "0.30"
    #: rungs beyond the unmatched quantity are new exposure: kept only with an executable lock
    for o in r_on[1:]:
        assert WW.wholepos_add_ok(qty=kw["qty"], cost=kw["cost"], pending=[], side=DOWN, px=o["price"],
                                  q=o["qty"], fee=D("0"), book=CL.book("0.59"))[0]


def test_whole_set_check_binds_the_upsize(monkeypatch):
    lots = {UP: [(D("0.30"), D("0.40"))], DOWN: []}
    #: a caller budget that admits at most 0.20 DOWN in total
    fits = lambda o: sum((x["qty"] for x in o if x["side"] == DOWN), D("0")) <= D("0.20")  # noqa: E731
    on, tr = _lad(monkeypatch, True, qty={UP: D("0.8"), DOWN: D("0.5")}, cost={UP: D("0.36"), DOWN: D("0.25")},
                  lots=lots, fits=fits)
    assert fits(on) and sum(o["qty"] for o in on if o["side"] == DOWN) <= D("0.20")


def test_all_matched_new_exposure_rungs_need_a_lock(monkeypatch):
    #: everything matched: every rung is NEW_EXPOSURE; the deep rungs lock against the UP ask, so they stay
    on, tr = _lad(monkeypatch, True)
    for o in on:
        assert o["class"] == "NEW_EXPOSURE" and o["qty"] == D("0.12")
    #: near the touch (UP 0.13/0.14 -> DOWN bid 0.86): a rung at 0.35 would not lock -> not quoted
    on2, tr2 = _lad(monkeypatch, True, up_bid="0.13", cost={UP: D("0.24"), DOWN: D("0.25")})
    assert all(o["price"] + D("0.14") + D("0.11") * D("0.14") * D("0.86") < 1 for o in on2
               if o["kind"] == "LADDER_RUNG")


# ------------------------------------------------------------------ the whole session (simulated venue)
@pytest.mark.parametrize("name", sorted(CL.TAKER))
def test_session_switch_off_parity(tmp_path, monkeypatch, name):
    a = CL.run(tmp_path, monkeypatch, name, CL.ON)
    b = CL.run(tmp_path, monkeypatch, name, dict(CL.ON, **{WW.WHOLEPOS_SIZING_ENV: ""}))
    assert a.ev == b.ev


@pytest.mark.parametrize("through", [False, True])
@pytest.mark.parametrize("name", sorted(CL.TAKER))
def test_session_opening_recovery_and_limits_unchanged(tmp_path, monkeypatch, name, through):
    a = CL.run(tmp_path, monkeypatch, name, CL.ON, through)
    b = CL.run(tmp_path, monkeypatch, name, dict(CL.ON, **ONE_), through)
    i = a.ev.index(CL.TAKER[name])
    #: everything through the one opening taker order (its 0.08/ct, 1.15 terms) is identical
    assert b.ev[:i + 1] == a.ev[:i + 1] and len(T.takers(b)) == len(T.takers(a)) == 1
    assert a.limits == b.limits and a.ex.max_live_orders == b.ex.max_live_orders
    #: maker-only afterwards, never beyond the live-order bound
    after = [e for e in b.ev[i + 1:] if e[0] == "SEND"]
    assert all(e[5] is True for e in after) and CL.never_slot_bound(b)
    #: no add to the overweight side without improvement / lock: the dear side never exceeds the cheap
    #: side's new contracts (complements only pair what is held)
    c, d = CL.CHEAP[name], (UP if CL.CHEAP[name] == DOWN else DOWN)
    assert b.inv[d]["qty"] <= max(b.inv[c]["qty"], D("0.5"))


def test_limits_not_raised_by_the_switch():
    assert A.limits_not_raised(LANE, dict(LANE, **ONE_)) == []


def test_recalculated_after_partial_fill_and_reversal(monkeypatch):
    #: partial fill: 0.10 of the 0.30 gap filled -> next step sizes the REMAINING 0.20
    lots = {UP: [(D("0.20"), D("0.40"))], DOWN: []}
    on, tr = _lad(monkeypatch, True, qty={UP: D("0.8"), DOWN: D("0.6")}, cost={UP: D("0.36"), DOWN: D("0.28")},
                  lots=lots)
    assert [o for o in on if o["kind"] == "LADDER_RUNG"][0]["qty"] == D("0.20")
    #: reversal: UP becomes the cheap underweight side (UP 0.30/0.31), DOWN holds 0.25 unmatched
    lots = {UP: [], DOWN: [(D("0.25"), D("0.30"))]}
    on, tr = _lad(monkeypatch, True, up_bid="0.30", qty={UP: D("0.5"), DOWN: D("0.75")},
                  cost={UP: D("0.24"), DOWN: D("0.325")}, lots=lots)
    assert tr["side"] == UP and [o for o in on if o["kind"] == "LADDER_RUNG"][0]["qty"] == D("0.25")


@pytest.mark.parametrize("name", sorted(CL.TAKER))
def test_session_switch_is_exercised(tmp_path, monkeypatch, name):
    b = CL.run(tmp_path, monkeypatch, name, dict(CL.ON, **ONE_), True)
    docs = [((s.get("winwin_dyn") or {}).get("cheap_ladder") or {}).get("wholepos_sizing") for s in b.steps()]
    assert any(d is not None for d in docs)
