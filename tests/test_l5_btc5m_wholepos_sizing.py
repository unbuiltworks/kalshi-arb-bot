"""L5_BTC5M_WHOLEPOS_SIZING=ON (default off): whole-position quantity rules on the seed path.

(a) the cheap-side ladder's top rung on the UNDERWEIGHT side is sized to the whole-position gap-closure
quantity (worst case must strictly rise; caller's whole-set check binds; never below the clip);
(b) an add to the OVERWEIGHT side is quoted only if it raises the whole-position worst case or an
INDICATIVE maker completion is provable (other side's bid within the complement ceiling, depth, fresh
book, add + completion pass the whole-set check); never called locked.
No price, cap, ceiling, per-contract gate or limit changes; the opening taker recovery is untouched.
Offline mechanism tests only (never venue or economic evidence)."""
from __future__ import annotations

import os
import tempfile
import threading
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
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
    for v in ("on", "YES", "1", "ON ", "ON_HEAVY"):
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


def _bk(**kw):
    b = {"bid": "0.86", "ask": "0.87", "age_s": "0.5", "bid_shares": "50", "ask_shares": "50"}
    b.update(kw)
    return b


QC = {UP: D("0.5"), DOWN: D("0.62")}, {UP: D("0.31"), DOWN: D("0.12")}


def _ok(px="0.05", q="0.12", book=None, fits=lambda o: True, ceiling=D("0.98"), stale_s=D("3")):
    return WW.wholepos_add_ok(qty=QC[0], cost=QC[1], pending=[], side=DOWN, px=D(px), q=D(q), fee=D("0"),
                              book=_bk() if book is None else book, fits=fits, ceiling=ceiling, stale_s=stale_s)


def test_add_ok_maker_completion_is_indicative_never_locked():
    #: DOWN overweight; a 0.05 add + maker completion at the UP bid 0.86 = 0.91 <= 0.98 ceiling, depth, fresh,
    #: fits -> admitted, labelled INDICATIVE (never EXECUTABLE_LOCK / locked)
    ok, why = _ok()
    assert ok and why == "INDICATIVE_MAKER_COMPLETION" and "LOCK" not in why
    #: the old taker-ask test (0.12 + 0.87 + fee) is gone: at 0.12 the maker pair 0.98 is AT the ceiling
    assert _ok(px="0.12")[0]
    assert _ok(px="0.13") == (False, "NO_MAKER_COMPLETION_WITHIN_CEILING")


@pytest.mark.parametrize("kw,why", [
    ({"book": None}, "BOOK_UNREADABLE"),
    ({"book": _bk(age_s="3.5")}, "BOOK_STALE_OR_AGE_UNKNOWN"),
    ({"book": _bk(age_s=None)}, "BOOK_STALE_OR_AGE_UNKNOWN"),
    ({"stale_s": None}, "BOOK_STALE_OR_AGE_UNKNOWN"),
    ({"ceiling": None}, "NO_COMPLEMENT_CEILING"),
    ({"book": _bk(ask_shares="0.05")}, "DEPTH_SHORT"),
    ({"book": _bk(ask_shares=None)}, "DEPTH_UNKNOWN"),
    ({"fits": None}, "RISK_UNPROVEN"),
    ({"fits": lambda o: False}, "CONDITIONAL_EXPOSURE_DOES_NOT_FIT"),
])
def test_add_ok_refuses_whatever_cannot_be_proven(kw, why):
    if kw.get("book", 1) is None:
        ok, w = WW.wholepos_add_ok(qty=QC[0], cost=QC[1], pending=[], side=DOWN, px=D("0.05"), q=D("0.12"),
                                   fee=D("0"), book=None, fits=lambda o: True, ceiling=D("0.98"), stale_s=D("3"))
    else:
        ok, w = _ok(**kw)
    assert not ok and w == why


def test_add_ok_fits_sees_add_and_completion_together():
    seen = []
    _ok(fits=lambda o: seen.append(o) or True)
    sides = sorted(x["side"] for x in seen[0])
    assert sides == [DOWN, UP] and seen[0][1]["price"] == D("0.86") and seen[0][1]["post_only"]


def test_add_ok_depth_side_is_the_counterparty_of_the_maker_completion():
    #: completing DOWN (overweight UP) rests at the DOWN bid = 1 - UP ask; it fills against UP buyers: bid_shares
    qty, cost = {UP: D("0.62"), DOWN: D("0.5")}, {UP: D("0.12"), DOWN: D("0.31")}
    bk = _bk(bid="0.04", ask="0.05", bid_shares="0.01", ask_shares="99")
    ok, why = WW.wholepos_add_ok(qty=qty, cost=cost, pending=[], side=UP, px=D("0.03"), q=D("0.12"), fee=D("0"),
                                 book=bk, fits=lambda o: True, ceiling=D("0.98"), stale_s=D("3"))
    assert not ok and why == "DEPTH_SHORT"


def test_add_ok_worst_case_rise_needs_no_book():
    #: overweight by TOTAL (a resting UP 0.2 counts) but FILLED-light: the UP outcome (resting order
    #: reserved at its worst = unfilled) is the worse one, so a filled UP add raises it. Without such a
    #: resting order an overweight add can never raise the minimum (it lowers the other outcome).
    qty, cost = {UP: D("0.5"), DOWN: D("0.6")}, {UP: D("0.25"), DOWN: D("0.30")}
    pend = [(UP, D("0.2"), D("0.10"), D("0"))]
    ok, why = WW.wholepos_add_ok(qty=qty, cost=cost, pending=pend, side=UP, px=D("0.10"), q=D("0.05"),
                                 fee=D("0"), book=None)
    assert ok and why == "WORST_CASE_RISES"
    ok2, why2 = WW.wholepos_add_ok(qty={UP: D("0.7"), DOWN: D("0.6")}, cost=dict(cost, UP=D("0.27")), pending=[],
                                   side=UP, px=D("0.10"), q=D("0.05"), fee=D("0"), book=None)
    assert not ok2 and why2 == "BOOK_UNREADABLE"
    return
    assert ok and why == "WORST_CASE_RISES"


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
    #: rungs wholly beyond the unmatched quantity are new exposure: without a provable completion -> refused
    assert all(o["class"] == "COMPLEMENT" or o is r_on[0] for o in r_on)


def test_whole_set_check_binds_the_upsize(monkeypatch):
    lots = {UP: [(D("0.30"), D("0.40"))], DOWN: []}
    #: a caller budget that admits at most 0.20 DOWN in total
    fits = lambda o: sum((x["qty"] for x in o if x["side"] == DOWN), D("0")) <= D("0.20")  # noqa: E731
    on, tr = _lad(monkeypatch, True, qty={UP: D("0.8"), DOWN: D("0.5")}, cost={UP: D("0.36"), DOWN: D("0.25")},
                  lots=lots, fits=fits)
    assert fits(on) and sum(o["qty"] for o in on if o["side"] == DOWN) <= D("0.20")


def test_all_matched_new_exposure_rungs_need_a_lock(monkeypatch):
    #: everything matched: every rung is NEW_EXPOSURE; the deep rungs lock against the UP ask, so they stay
    #: the test book carries no age / depth and no stale threshold is passed: nothing is provable -> refused
    on, tr = _lad(monkeypatch, True)
    assert not [o for o in on if o["kind"] == "LADDER_RUNG"]
    adm = tr["wholepos_sizing"]["admission"]
    assert adm and all(x["why"] == "BOOK_STALE_OR_AGE_UNKNOWN" and x["label"] is None for x in adm)


# ------------------------------------------------------------------ the whole session (simulated venue)
def _opening_run(tmp_path, mp, name, settings, lead, through=False):
    """Hold the arrival schedule fixed across each comparison. Only the
    first simultaneous dispatch is controlled. Keep the actual workers,
    send functions, result indices and exact event assertions.
    """
    real = X.simul_send
    dispatched = False

    def schedule(sends):
        nonlocal dispatched
        if dispatched:
            return real(sends)
        dispatched = True
        assert len(sends) == 2
        done = threading.Event()

        def first():
            try:
                return sends[lead]()
            finally:
                done.set()

        def second():
            assert done.wait(timeout=5), "first simulated opening send stalled"
            return sends[1 - lead]()

        return real([first, second] if lead == 0 else [second, first])

    with mp.context() as scoped:
        scoped.setattr(X, "simul_send", schedule)
        sim = CL.run(tmp_path, scoped, name, settings, through)
    assert dispatched
    assert [e[:3] for e in sim.ev[:2]] == [
        ["SEND", 0.0, side] for side in ((UP, DOWN) if lead == 0 else (DOWN, UP))]
    return sim


@pytest.mark.parametrize("name", sorted(CL.TAKER))
def test_session_switch_off_parity(tmp_path, monkeypatch, name):
    for lead in (0, 1):
        a = _opening_run(tmp_path, monkeypatch, name, CL.ON, lead)
        b = _opening_run(tmp_path, monkeypatch, name, dict(CL.ON, **{WW.WHOLEPOS_SIZING_ENV: ""}), lead)
        assert a.ev == b.ev


@pytest.mark.parametrize("through", [False, True])
@pytest.mark.parametrize("name", sorted(CL.TAKER))
def test_session_opening_recovery_and_limits_unchanged(tmp_path, monkeypatch, name, through):
    for lead in (0, 1):
        a = _opening_run(tmp_path, monkeypatch, name, CL.ON, lead, through)
        b = _opening_run(tmp_path, monkeypatch, name, dict(CL.ON, **ONE_), lead, through)
        _assert_recovery_unchanged(a, b, name)


def _assert_recovery_unchanged(a, b, name):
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


# ------------------------------------------------------------------ review r2: never below the clip
@pytest.mark.parametrize("gq", [None, D("0.05")])
def test_ladder_gap_none_or_below_clip_keeps_the_clip_exactly(monkeypatch, gq):
    #: whatever the gap-closure quantity says below the clip (None / 0.05 < 0.12), the top rung keeps the
    #: switch-off clip and price exactly
    lots = {UP: [(D("0.30"), D("0.40"))], DOWN: []}
    kw = dict(qty={UP: D("0.8"), DOWN: D("0.5")}, cost={UP: D("0.36"), DOWN: D("0.25")}, lots=lots)
    off = [o for o in _lad(monkeypatch, False, **kw)[0] if o["kind"] == "LADDER_RUNG"]
    monkeypatch.setattr(WW, "wholepos_gap_qty", lambda **k: gq)
    r_on = [o for o in _lad(monkeypatch, True, **kw)[0] if o["kind"] == "LADDER_RUNG"]
    assert (r_on[0]["price"], r_on[0]["qty"]) == (off[0]["price"], off[0]["qty"]) == (off[0]["price"], D("0.12"))
    #: the complement rungs inside the unmatched quantity are all kept as in the switch-off ladder
    assert [(o["price"], o["qty"]) for o in r_on if o["class"] == "COMPLEMENT"] == \
        [(o["price"], o["qty"]) for o in off if o["class"] == "COMPLEMENT"]


def test_ladder_gap_smaller_than_clip_keeps_the_clip(monkeypatch):
    #: unmatched 0.05 < clip 0.12: the straddling top rung stays at the full clip (R10b), not cut to 0.05
    lots = {UP: [(D("0.05"), D("0.40"))], DOWN: []}
    kw = dict(qty={UP: D("0.55"), DOWN: D("0.5")}, cost={UP: D("0.26"), DOWN: D("0.25")}, lots=lots)
    off = [o for o in _lad(monkeypatch, False, **kw)[0] if o["kind"] == "LADDER_RUNG"]
    r_on = [o for o in _lad(monkeypatch, True, **kw)[0] if o["kind"] == "LADDER_RUNG"]
    assert off[0]["qty"] == D("0.12") and off[0]["class"] == "NEW_EXPOSURE"
    assert r_on[0]["qty"] == off[0]["qty"] and r_on[0]["price"] == off[0]["price"]


def test_ladder_expand_room_clip_is_kept(monkeypatch):
    #: EXPANSION FILL room raises the switch-off clip search's upper bound; the switch keeps the same bound
    monkeypatch.setenv(WW.EXPAND_FILL_ENV, "ON")
    lots = {UP: [(D("0.30"), D("0.40"))], DOWN: []}
    want = [{"side": DOWN, "price": D("0.38"), "qty": D("0.60"), "expand": True, "kind": "OPEN_2S"}]
    kw = dict(qty={UP: D("0.8"), DOWN: D("0.5")}, cost={UP: D("0.36"), DOWN: D("0.25")}, lots=lots, want=want)
    off = [o for o in _lad(monkeypatch, False, **kw)[0] if o["kind"] == "LADDER_RUNG"]
    r_on = [o for o in _lad(monkeypatch, True, **kw)[0] if o["kind"] == "LADDER_RUNG"]
    assert off and r_on[0]["qty"] >= off[0]["qty"]


# ------------------------------------------------------------------ review r2: the seed heavy path
PCFG = dict(CL.cfg(), phased=D("2"), two_sided_open=D("1"))
LIMS = {"unmatched_usd": D("0.8"), "window_loss_usd": D("0.8")}
FBOOK = {"bid": "0.59", "ask": "0.60", "age_s": "0.5", "bid_shares": "9", "ask_shares": "9"}


def _ps(monkeypatch, on, qty, cost, pend=(), book=None, cfg=None, limits=LIMS):
    monkeypatch.setenv(WW.WHOLEPOS_SIZING_ENV, (on if isinstance(on, str) else "ON") if on else "")
    monkeypatch.setenv(WW.LOT_COMPLEMENT_ENV, "0.98")
    return WW.propose_set(qty=qty, cost=cost, pending=list(pend), fills=[(UP, qty[UP], D("0.45"))],
                          book=dict(book or FBOOK), t_in_window_s=40, cfg=cfg or PCFG, limits=limits, own=[])


CASES = [({UP: D("0.8"), DOWN: D("0.5")}, {UP: D("0.36"), DOWN: D("0.25")}, ()),
         ({UP: D("0.5"), DOWN: D("0.6")}, {UP: D("0.25"), DOWN: D("0.30")}, ((UP, D("0.2"), D("0.10"), D("0")),))]


@pytest.mark.parametrize("qty,cost,pend", CASES)
def test_propose_set_switch_off_identical_and_clip_kept(monkeypatch, qty, cost, pend):
    monkeypatch.delenv(WW.WHOLEPOS_SIZING_ENV, raising=False)
    monkeypatch.setenv(WW.LOT_COMPLEMENT_ENV, "0.98")
    base = WW.propose_set(qty=qty, cost=cost, pending=list(pend), fills=[(UP, qty[UP], D("0.45"))],
                          book=dict(FBOOK), t_in_window_s=40, cfg=PCFG, limits=LIMS, own=[])
    off = _ps(monkeypatch, False, qty, cost, pend)
    assert off == base and "wholepos_sizing" not in off[1]
    on, tr = _ps(monkeypatch, True, qty, cost, pend)
    hv = tr["wholepos_sizing"]["heavy"]
    q_off = [o["qty"] for o in off[0] if o["side"] == hv]
    q_on = [o["qty"] for o in on if o["side"] == hv]
    #: provable maker completion here -> admitted, never below the clip, labelled INDICATIVE
    assert q_on and q_on[0] == q_off[0] and tr["wholepos_sizing"]["label"] == "INDICATIVE"


def test_propose_set_heavy_add_refused_on_stale_book_or_no_limits(monkeypatch):
    qty, cost, pend = CASES[0]
    on, tr = _ps(monkeypatch, True, qty, cost, pend, book=dict(FBOOK, age_s="9"))
    assert tr["wholepos_sizing"]["why"] == "BOOK_STALE_OR_AGE_UNKNOWN" and not [o for o in on if o["side"] == UP]
    on, tr = _ps(monkeypatch, True, qty, cost, pend, limits=None)
    assert tr["wholepos_sizing"]["why"] == "CONDITIONAL_EXPOSURE_DOES_NOT_FIT"      # no limits: unprovable
    #: the light-side complement is never affected
    off = _ps(monkeypatch, False, qty, cost, pend, limits=None)[0]
    assert [o for o in on if o["side"] == DOWN] == [o for o in off if o["side"] == DOWN]


# ------------------------------------------------------------------ review r2: the single-order path
def test_propose_pair_overweight_extend_guarded(monkeypatch):
    cfg = dict(CL.cfg(), phased=D("2"))
    qty, cost = {UP: D("0.8"), DOWN: D("0.5")}, {UP: D("0.36"), DOWN: D("0.25")}
    kw = dict(qty=qty, cost=cost, pending=[], fills=[(UP, D("0.8"), D("0.45"))], book=dict(FBOOK),
              t_in_window_s=40, cfg=cfg)
    monkeypatch.delenv(WW.WHOLEPOS_SIZING_ENV, raising=False)
    off = WW.propose(**kw)
    monkeypatch.setenv(WW.WHOLEPOS_SIZING_ENV, "")
    assert WW.propose(**kw) == off
    monkeypatch.setenv(WW.WHOLEPOS_SIZING_ENV, "ON")
    on, tr = WW.propose(**kw)
    #: no whole-set check on this path -> an overweight UP add can only be RISK_UNPROVEN-refused
    assert on is None or on["side"] != UP or on["kind"] != "EXTEND"
    if (tr.get("refused") or {}).get(UP, "").startswith("WHOLEPOS_"):
        assert tr["refused"][UP] in ("WHOLEPOS_RISK_UNPROVEN", "WHOLEPOS_BOOK_STALE_OR_AGE_UNKNOWN",
                                    "WHOLEPOS_NO_COMPLEMENT_CEILING")
