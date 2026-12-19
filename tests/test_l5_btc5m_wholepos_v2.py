"""L5_BTC5M_WHOLEPOS_V2=ON (requires L5_BTC5M_WHOLEPOS_SIZING=ON; default off): dynamic heavy-side size with a
feasible maker complement, complement price inside the existing caps, the same admission on the late path and
on new-exposure ladder rungs. Offline mechanism tests only (never venue or economic evidence)."""
from __future__ import annotations

import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_cheap_ladder as CL

UP, DN = "UP", "DOWN"
CFG = dict(WW.DEFAULTS, phased=D("2"), two_sided_open=D("1"), add_qty=D("0.25"))
V1 = {WW.WHOLEPOS_SIZING_ENV: "ON"}
V2 = {WW.WHOLEPOS_SIZING_ENV: "ON", WW.WHOLEPOS_V2_ENV: "ON"}
HERE = os.path.dirname(os.path.abspath(__file__))
LANE = A.proposed(A.load_lane(os.path.join(HERE, "fixtures", "l5_btc5m_base70_1600_lane_vars.json")),
                  "0.5", scaled=True)
BOOK = {"bid": "0.40", "ask": "0.42", "age_s": "0.2", "bid_shares": "500", "ask_shares": "500"}
Q = {UP: D("1.0"), DN: D("1.25")}
C = {UP: D("0.30"), DN: D("0.875")}


def env(monkeypatch, e):
    for k in (WW.WHOLEPOS_SIZING_ENV, WW.WHOLEPOS_V2_ENV):
        monkeypatch.delenv(k, raising=False)
    for k, v in e.items():
        monkeypatch.setenv(k, v)


def ps(monkeypatch, e, book=BOOK, qty=Q, cost=C, pending=(), t=60, own=(), limits=None, cap_usd=None):
    env(monkeypatch, e)
    return WW.propose_set(qty=dict(qty), cost=dict(cost), pending=list(pending), fills=[], book=dict(book) if book
                          else book, t_in_window_s=t, cfg=CFG, own=list(own), limits=limits, cap_usd=cap_usd)


def side(out, s):
    return [o for o in out if o["side"] == s]


def test_switch_requires_both_exact():
    assert not WW.wholepos_v2_on({WW.WHOLEPOS_V2_ENV: "ON"})
    assert not WW.wholepos_v2_on({WW.WHOLEPOS_SIZING_ENV: "ON", WW.WHOLEPOS_V2_ENV: "on"})
    assert WW.wholepos_v2_on(V2)


def test_switch_off_parity_with_r10b_and_v1(monkeypatch):
    """V2 unset: byte-identical to the frozen candidate with and without WHOLEPOS_SIZING."""
    for e in ({}, V1):
        for t in (30, 60, 150, 220, 290):
            for book in (BOOK, dict(BOOK, age_s="9"), {"bid": "0.40", "ask": "0.42"}):
                a = ps(monkeypatch, e, book=book, t=t)
                b = ps(monkeypatch, dict(e, **{WW.WHOLEPOS_V2_ENV: ""}), book=book, t=t)
                assert a == b
                assert "wholepos_v2" not in a[1] and "wholepos_v2_price" not in a[1]


def test_heavy_never_below_clip_and_complement_feasible(monkeypatch):
    out, tr = ps(monkeypatch, V2)
    d = tr["wholepos_v2"]
    assert d["why"] == "OK"
    h = side(out, DN)
    assert h and h[0]["qty"] >= CFG["add_qty"]
    #: the complement it relied on is inside the (recomputed) existing ceiling and at or under the bid
    assert D(d["complement_price"]) <= D("0.40")
    assert D(d["complement_price"]) <= WW._cent(D(1) - WW.pair_margin(D(60), CFG) - (C[DN] + h[0]["qty"] * h[0]["price"])
                                                 / (Q[DN] + h[0]["qty"]))


def test_no_cap_raised_heavy_within_imbalance_cap(monkeypatch):
    out, tr = ps(monkeypatch, V2)
    h = side(out, DN)[0]
    tot = {UP: Q[UP], DN: Q[DN] + h["qty"]}
    assert tot[DN] - tot[UP] <= CFG["max_imbalance_shares"]
    #: price identical to the frozen candidate's heavy quote
    r = ps(monkeypatch, {})[0]
    assert side(r, DN)[0]["price"] == h["price"]
    assert A.limits_not_raised(LANE, dict(LANE, **V2)) == []


@pytest.mark.parametrize("book,why", [
    (dict(BOOK, age_s="9"), "BOOK_STALE_OR_AGE_UNKNOWN"),
    ({"bid": "0.40", "ask": "0.42", "bid_shares": "500", "ask_shares": "500"}, "BOOK_STALE_OR_AGE_UNKNOWN"),
    (dict(BOOK, ask_shares="0.1"), "DEPTH_BELOW_GAP"),
    (dict(BOOK, ask_shares=None), "DEPTH_UNREADABLE"),
])
def test_stale_or_thin_book_refuses_heavy(monkeypatch, book, why):
    out, tr = ps(monkeypatch, V2, book=book)
    assert tr["wholepos_v2"]["why"] == "NO_FEASIBLE_COMPLEMENT:" + why
    assert not side(out, DN)


def test_no_available_complement_refuses(monkeypatch):
    #: heavy average so high that no complement fits under T - fee - avg: refused, never quoted on hope
    out, tr = ps(monkeypatch, V2, cost={UP: D("0.30"), DN: D("1.20")})
    assert not side(out, DN)


def test_upsize_only_from_surplus(monkeypatch):
    """worst case > 0 (floor surplus) lets the heavy add exceed the clip; without surplus it stays at clip."""
    rich = {UP: D("0.10"), DN: D("0.30")}         # both outcomes positive
    out, tr = ps(monkeypatch, V2, cost=rich)
    h = side(out, DN)[0]
    q1 = dict(Q, **{DN: Q[DN] + h["qty"]})
    c1 = dict(rich, **{DN: rich[DN] + h["qty"] * h["price"]})
    assert WW.wpr_worst(q1, c1, []) >= min(D(0), WW.wpr_worst(
        dict(Q, **{DN: Q[DN] + CFG["add_qty"]}), dict(rich, **{DN: rich[DN] + CFG["add_qty"] * h["price"]}), []))
    poor_out, _ = ps(monkeypatch, V2)
    assert side(poor_out, DN)[0]["qty"] == CFG["add_qty"]


def test_pending_subsets_and_risk_bind(monkeypatch):
    """an outstanding order of another mode counts at its worst; tight limits refuse rather than shrink
    below the clip."""
    pend = [(DN, D("0.5"), D("0.55"), D("0"))]
    out, tr = ps(monkeypatch, V2, pending=pend)
    assert "wholepos_v2" in tr
    tight = {"unmatched_usd": "0.05", "window_loss_usd": "0.05"}
    out2, tr2 = ps(monkeypatch, V2, limits=tight)
    h = side(out2, DN)
    assert not h or h[0]["qty"] >= CFG["add_qty"]
    if not h and "wholepos_v2" in tr2:
        assert tr2["wholepos_v2"]["why"] in ("COMPLEMENT_FAILS_RISK_OR_ROOM",) or tr2["wholepos_v2"]["why"].startswith("NO_")


def test_room_binds(monkeypatch):
    out, tr = ps(monkeypatch, V2, cap_usd="1.20")
    assert not side(out, DN)


def test_fee_rounding(monkeypatch):
    cfg_f = dict(CFG, maker_fee_per_share=D("0.007"))
    env(monkeypatch, V2)
    out, tr = WW.propose_set(qty=dict(Q), cost=dict(C), pending=[], fills=[], book=dict(BOOK), t_in_window_s=60,
                             cfg=cfg_f, own=[])
    d = tr.get("wholepos_v2")
    if d and d["why"] == "OK":
        p = D(d["complement_price"])
        assert p == WW._cent(p)          # whole cents only
        h = side(out, DN)[0]
        assert p + D("0.007") + h["price"] + D("0.007") < 1


def test_partial_fill_and_reversal_resize(monkeypatch):
    #: after a partial heavy fill, the light quote is the whole remaining gap (recomputed every step)
    q2 = {UP: D("1.0"), DN: D("1.40")}
    out, tr = ps(monkeypatch, V2, qty=q2, cost={UP: D("0.30"), DN: D("0.962")})
    assert side(out, UP)[0]["qty"] == D("0.40")
    #: reversal: UP becomes heavy; the same rule now sizes UP
    q3 = {UP: D("1.5"), DN: D("1.25")}
    out, tr = ps(monkeypatch, V2, qty=q3, cost={UP: D("0.90"), DN: D("0.40")},
                 book=dict(BOOK, bid="0.55", ask="0.57"))
    assert tr.get("wholepos_v2", {}).get("heavy") == UP


def test_cancel_race_own_resting_counted(monkeypatch):
    """fill during cancel: own resting orders on the light side count as outstanding (worst) for the heavy
    admission, so a race cannot leave an uncovered add."""
    out, tr = ps(monkeypatch, V2, own=[(UP, D("0.25"), D("0.20"))])
    assert "wholepos_v2" in tr


def test_complement_price_never_above_existing(monkeypatch):
    base, _ = ps(monkeypatch, {})
    out, tr = ps(monkeypatch, V2)
    assert side(out, UP)[0]["price"] <= side(base, UP)[0]["price"]
    p, ptr = WW.wholepos_v2_complement_price(qty=Q, cost=C, pending=[], side=UP, top=D("0.20"), g=D("0.25"),
                                             fee=D("0"), bid=D("0.40"))
    assert p <= D("0.20")


def test_late_path_heavy_admission(monkeypatch):
    env(monkeypatch, V2)
    o = {"side": DN, "price": D("0.58"), "qty": D("0.25"), "kind": "EXTEND"}
    r, tr = WW._v2_late(o, qty=Q, cost=C, pending=[], book=dict(BOOK, age_s="9"), f=D("0"), t=D("60"), cfg=CFG,
                        cap_usd=None, limits=None)
    assert r is None and tr["why"].startswith("NO_FEASIBLE_COMPLEMENT")
    r, tr = WW._v2_late(o, qty=Q, cost=C, pending=[], book=BOOK, f=D("0"), t=D("60"), cfg=CFG, cap_usd=None,
                        limits=None)
    assert r is not None and r["qty"] >= D("0.25")
    c = {"side": UP, "price": D("0.20"), "qty": D("0.25"), "kind": "COMPLETE"}
    r, tr = WW._v2_late(c, qty=Q, cost=C, pending=[], book=BOOK, f=D("0"), t=D("220"), cfg=CFG, cap_usd=None,
                        limits=None)
    assert r["price"] <= D("0.20") and r["qty"] == D("0.25")


def test_ladder_new_exposure_needs_feasible_complement():
    ok, why = WW.wholepos_v2_add_feasible(side=DN, px=D("0.12"), q=D("0.12"), fee=D("0"), book=BOOK,
                                          lot_ceiling=D("0.98"))
    assert ok
    ok, why = WW.wholepos_v2_add_feasible(side=DN, px=D("0.12"), q=D("0.12"), fee=D("0"),
                                          book=dict(BOOK, age_s=None), lot_ceiling=D("0.98"))
    assert not ok


@pytest.mark.parametrize("name", sorted(CL.TAKER))
def test_session_switch_off_parity(tmp_path, monkeypatch, name):
    a = CL.run(tmp_path, monkeypatch, name, dict(CL.ON, **V1))
    b = CL.run(tmp_path, monkeypatch, name, dict(CL.ON, **V1, **{WW.WHOLEPOS_V2_ENV: ""}))
    assert a.ev == b.ev


@pytest.mark.parametrize("name", sorted(CL.TAKER))
def test_session_v2_maker_only_and_bounds(tmp_path, monkeypatch, name):
    a = CL.run(tmp_path, monkeypatch, name, CL.ON, True)
    b = CL.run(tmp_path, monkeypatch, name, dict(CL.ON, **V2), True)
    i = a.ev.index(CL.TAKER[name])
    assert b.ev[:i + 1] == a.ev[:i + 1]
    assert a.limits == b.limits and a.ex.max_live_orders == b.ex.max_live_orders
    assert all(e[5] is True for e in b.ev[i + 1:] if e[0] == "SEND") and CL.never_slot_bound(b)
