"""Accumulation side selection (L5_BTC5M_ACCUM_SELECTION, default off) and
its integration with the hybrid execution ladder (L5_BTC5M_HYBRID_EXEC).

Diagnosis: analysis/l5/btc5m/accum_selection/README.md.
"""
from __future__ import annotations

import itertools
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_hybrid_exec as HX
from tests import fixtures_btc5m_accum_golden_gen as G

P = C.Params(**G.STRADDLE)
ROOMY = C.Params(**dict(G.STRADDLE, straddle_max_unmatched_usd=D("0.30"),
                        straddle_max_window_loss_usd=D("0.30")))
ON = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True}
SEL = C.ACCUM_SELECTION_VALUE


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    for k in (C.WINWIN_ENV, C.ACCUM_SELECTION_ENV, HX.FLAG_ENV,
              "L5_BTC5M_DYNAMIC_SIZING"):
        monkeypatch.delenv(k, raising=False)
    yield


def acc(inv, book, p, rest=(), params=ROOMY, t=60.0):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
           "evaluation": {}}
    return C.accumulate(res, book=book, t_in_window_s=t, inventory=dict(inv),
                        resting=list(rest), params=params, p_up=p,
                        p_age_s=1.0, loss_room_usd="0.50")


def places(r):
    return [o for o in r["orders"] if o["op"] == "PLACE"]


def cands(r):
    return {c["side"]: c["why"]
            for c in r["evaluation"]["accumulation"]["candidates"]}


#: the campaign's failure state: we hold the UNDERDOG UP (bid 0.20) and the
#: model, under-confident in the tails, says q_up 0.35 -> "edge" ~0.12
UNDERDOG_BOOK = {"bid": "0.20", "ask": "0.22", "age_s": 0.1}
HOLD_UD = {"UP": {"qty": "0.30", "cost": "0.09"},
           "DOWN": {"qty": "0.10", "cost": "0.075"}}


def test_off_still_buys_the_deep_underdog():
    """Reproduces the campaign's add: off, the model edge picks UP at 0.20."""
    (o,) = places(acc(HOLD_UD, UNDERDOG_BOOK, "0.35"))
    assert o["side"] == C.UP and o["price"] == D("0.20")


def test_on_refuses_the_deep_underdog(monkeypatch):
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    r = acc(HOLD_UD, UNDERDOG_BOOK, "0.35")
    assert places(r) == []
    assert cands(r)["UP"] == "ACCUM_SEL_DEEP_UNDERDOG"


def test_on_refuses_an_underdog_add_that_keeps_it_heavy(monkeypatch):
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    book = {"bid": "0.40", "ask": "0.42", "age_s": 0.1}    # UP mid 0.41
    r = acc(HOLD_UD, book, "0.55")
    assert places(r) == []
    assert cands(r)["UP"] == "ACCUM_SEL_UNDERDOG_WOULD_BE_HEAVY"


def test_on_underdog_add_may_only_bring_it_level(monkeypatch):
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    book = {"bid": "0.40", "ask": "0.42", "age_s": 0.1}
    inv = {"UP": {"qty": "0.05", "cost": "0.02"},
           "DOWN": {"qty": "0.30", "cost": "0.17"}}
    off = acc(inv, book, "0.60")
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    for o in places(off):
        if o["side"] == C.UP:
            assert o["qty"] > 0
    r = acc(inv, book, "0.60")
    for o in places(r):
        if o["side"] == C.UP:
            assert D("0.05") + o["qty"] <= D("0.30")


def test_resting_underdog_order_counts_against_heaviness(monkeypatch):
    """Our own resting order may fill, so it counts toward heaviness, but it
    is never counted as owned on the other side."""
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    book = {"bid": "0.40", "ask": "0.42", "age_s": 0.1}
    inv = {"UP": {"qty": "0.10", "cost": "0.04"},
           "DOWN": {"qty": "0.12", "cost": "0.07"}}
    rest = [{"id": "r1", "side": "UP", "price": "0.39", "qty": "0.05",
             "age_s": 1, "reason": "STRADDLE_ENTRY"}]
    r = acc(inv, book, "0.60", rest=rest)
    assert all(o["side"] != C.UP for o in places(r))
    # a resting DOWN order does not make DOWN "heavy" for this test
    rest2 = [{"id": "r2", "side": "DOWN", "price": "0.57", "qty": "0.50",
              "age_s": 1, "reason": "STRADDLE_ENTRY"}]
    inv2 = {"UP": {"qty": "0.10", "cost": "0.04"},
            "DOWN": {"qty": "0.05", "cost": "0.03"}}
    r2 = acc(inv2, book, "0.60", rest=rest2)
    assert cands(r2)["UP"] == "ACCUM_SEL_UNDERDOG_WOULD_BE_HEAVY"


def test_on_still_extends_the_leader(monkeypatch):
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    book = {"bid": "0.60", "ask": "0.62", "age_s": 0.1}
    inv = {"UP": {"qty": "0.08", "cost": "0.048"}}
    (o,) = places(acc(inv, book, "0.80", params=P))
    assert o["side"] == C.UP and o["reason"] == C.ACCUM_REASON


def test_invalid_flag_fails_closed(monkeypatch):
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, "on")
    book = {"bid": "0.60", "ask": "0.62", "age_s": 0.1}
    r = acc({"UP": {"qty": "0.08", "cost": "0.048"}}, book, "0.80", params=P)
    assert places(r) == []
    assert cands(r)["UP"] == "ACCUM_SEL_FLAG_INVALID"


def test_flag_off_is_identical_over_a_grid(monkeypatch):
    """Regression: unset flag == the code path before the change (the ON
    path only ever removes or shrinks a PLACE)."""
    grid = list(itertools.product(
        ("0.10", "0.20", "0.40", "0.60", "0.85"),
        ("0.15", "0.35", "0.55", "0.80"),
        ({"UP": {"qty": "0.30", "cost": "0.09"},
          "DOWN": {"qty": "0.10", "cost": "0.05"}},
         {"UP": {"qty": "0.08", "cost": "0.048"}})))
    for bid, p, inv in grid:
        book = {"bid": bid, "ask": str(D(bid) + D("0.02")), "age_s": 0.1}
        monkeypatch.delenv(C.ACCUM_SELECTION_ENV, raising=False)
        off = acc(inv, book, p)
        monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
        on = acc(inv, book, p)
        po, pn = places(off), places(on)
        assert len(pn) <= len(po)
        for a, b in zip(pn, po):
            assert a["side"] == b["side"] and a["price"] == b["price"]
            assert a["qty"] <= b["qty"]


# ------------------------------------------------------- ladder integration

def _ladder_rest(price):
    return [{"id": "acc1", "side": "UP", "price": price, "qty": "0.05",
             "age_s": 2, "reason": C.ACCUM_REASON}]


@pytest.mark.parametrize("hx", ["A", "B", "C"])
def test_ladder_rung_is_not_requoted_every_step(monkeypatch, hx):
    book = {"bid": "0.60", "ask": "0.63", "age_s": 0.1}
    inv = {"UP": {"qty": "0.08", "cost": "0.048"}}
    monkeypatch.setenv(HX.FLAG_ENV, hx)
    # off: an IMPROVE rung (bid + 1 tick) is cancelled as off-bid
    r0 = acc(inv, book, "0.80", rest=_ladder_rest("0.61"), params=P)
    assert any(o["op"] == "CANCEL" for o in r0["orders"])
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    r1 = acc(inv, book, "0.80", rest=_ladder_rest("0.61"), params=P)
    assert not any(o["op"] == "CANCEL" for o in r1["orders"])
    assert cands(r1)["UP"] == "ACCUM_RESTING"
    # two ticks off the bid is still requoted
    r2 = acc(inv, book, "0.80", rest=_ladder_rest("0.58"), params=P)
    assert any(o["op"] == "CANCEL" for o in r2["orders"])


@pytest.mark.parametrize("hx", ["A", "C"])
def test_extend_routes_through_the_ladder_post_only(monkeypatch, hx):
    monkeypatch.setenv(HX.FLAG_ENV, hx)
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    book = {"bid": "0.60", "ask": "0.63", "age_s": 0.1}
    inv = {"UP": {"qty": "0.08", "cost": "0.048"}}
    r = C.decide(book=book, t_in_window_s=60.0, inventory=inv, resting=[],
                 params=P, p_up="0.80", p_source="TEST", p_age_s=1.0,
                 loss_room_usd="0.50", accumulation=ON)
    acc_pl = [o for o in places(r) if o.get("reason") == C.ACCUM_REASON]
    (o,) = acc_pl
    assert o["post_only"] is True and D(str(o["price"])) < D("0.63")
    assert r["hybrid_exec"]["on"] is True
    assert any(t.get("reason") == C.ACCUM_REASON
               for t in r["hybrid_exec"]["orders"])
    # next step: the ladder's own rung is kept, not cancelled
    rest = [{"id": "a1", "side": "UP", "price": str(o["price"]),
             "qty": str(o["qty"]), "age_s": 2, "reason": C.ACCUM_REASON}]
    r2 = acc(inv, book, "0.80", rest=rest, params=P)
    assert not any(x["op"] == "CANCEL" for x in r2["orders"])


def test_resting_is_never_owned_for_deep_underdog_decision(monkeypatch):
    """The floor uses the book, not inventory: resting orders cannot unlock a
    deep-underdog add."""
    monkeypatch.setenv(C.ACCUM_SELECTION_ENV, SEL)
    rest = [{"id": "x", "side": "DOWN", "price": "0.78", "qty": "1.0",
             "age_s": 1, "reason": "STRADDLE_ENTRY"}]
    r = acc(HOLD_UD, UNDERDOG_BOOK, "0.35", rest=rest)
    assert all(o["side"] != C.UP for o in places(r))
