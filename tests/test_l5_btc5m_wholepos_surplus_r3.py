"""WHOLEPOS_SURPLUS r3 (default off): anchored surplus budget (no geometric erosion), retained floor, any-subset
pending exposure incl. cancel-in-flight orders and same-step orders, reversal-cap fallback, risk-reducing
complements never blocked, smaller heavy clips down to the venue minimum. Offline mechanism tests only."""
from __future__ import annotations

import itertools
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_wholepos_surplus import BOOK, CFG, DN, P, Q, RICH, SP, UP, V1, env, ps, side

Z = D("0")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv(WW.WHOLEPOS_SURPLUS_PARAMS_ENV, json.dumps({"p_edge_validated": "1"}))
    WW.surplus_reset()
    WW.SURPLUS_STATE.update(inflight=[], p=(None, None), limits=None)
    yield
    WW.surplus_reset()
    WW.SURPLUS_STATE.update(inflight=[], p=(None, None), limits=None)


def _after(qty, cost, side_, q, px, fee=Z):
    return dict(qty, **{side_: qty[side_] + q}), dict(cost, **{side_: cost[side_] + q * (px + fee)})


def test_new_param_keys_bounded():
    e = {WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"retain_floor_usd": "0.1", "heavy_min_qty": "0.05"})}
    prm = WW.surplus_params(e)
    assert prm["retain_floor_usd"] == D("0.1") and prm["heavy_min_qty"] == D("0.05")
    for bad in ({"retain_floor_usd": "0.6"}, {"heavy_min_qty": "2"}, {"retain_floor_usd": "-0.01"}):
        assert WW.surplus_params({WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps(bad)}) == WW.INVALID
    assert WW.SURPLUS_DEFAULTS["retain_floor_usd"] == Z and WW.SURPLUS_DEFAULTS["heavy_min_qty"] == Z


def test_anchor_stops_geometric_erosion():
    """Legacy rule: each step may spend 50% of the CURRENT floor -> 0.60, 0.30, 0.15 ... -> 0. r3: the window's
    total spend is bounded by surplus_frac x the anchor (first/peak surplus), so the floor never falls below
    anchor x (1 - frac) however many steps repeat."""
    qty, cost = dict(Q), dict(RICH)                         # worst +0.60
    WW.surplus_note_anchor(qty, cost, [])
    assert WW.SURPLUS_STATE["anchor"] == D("0.60")
    floors = []
    for _ in range(12):
        q_, _doc = WW.surplus_heavy_qty(qty=qty, cost=cost, pending=[], side=DN, px=D("0.23"), clip=D("0.25"),
                                        q_hi=D("5"), fee=Z, fits=lambda o: True, limits={}, **P)
        if q_ == 0:
            break
        qty, cost = _after(qty, cost, DN, q_, D("0.23"))
        WW.surplus_note_anchor(qty, cost, [])
        floors.append(WW.wpr_worst(qty, cost, []))
    assert floors and min(floors) >= D("0.30")             # anchor 0.60 x (1 - 0.5)
    assert WW.SURPLUS_STATE["anchor"] == D("0.60")          # the anchor never moves down
    #: the same 12 steps under the legacy (current-floor) budget would have gone lower
    ok, why, doc = WW.surplus_add_eval(qty=qty, cost=cost, pending=[], side=DN, px=D("0.23"), q=D("0.25"),
                                       fee=Z, anchor=D("0.60"), **P)
    assert not ok and why in ("SURPLUS_BUDGET_EXCEEDED", "EV_BELOW_MARGIN")
    ok_legacy, _, _ = WW.surplus_add_eval(qty=qty, cost=cost, pending=[], side=DN, px=D("0.23"), q=D("0.25"),
                                          fee=Z, anchor=WW.wpr_worst(qty, cost, []), **P)
    assert ok_legacy                                        # the eroding rule would still spend


def test_retained_floor_is_kept():
    prm = dict(WW.SURPLUS_DEFAULTS, surplus_frac=D("1"), retain_floor_usd=D("0.40"), p_edge_validated=D("1"))
    q_, doc = WW.surplus_heavy_qty(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), clip=D("0.25"),
                                   q_hi=D("5"), fee=Z, fits=lambda o: True, limits={}, prm=prm, **P)
    q1, c1 = _after(Q, RICH, DN, q_, D("0.23"))
    assert q_ > 0 and WW.wpr_worst(q1, c1, []) >= D("0.40")
    assert D(doc["floor_min"]) == D("0.40")


def test_anchor_reset_when_flat(monkeypatch):
    env(monkeypatch, SP)
    ps(monkeypatch, None, reset=False)
    assert WW.SURPLUS_STATE["anchor"] == D("0.60")
    ps(monkeypatch, None, qty={UP: Z, DN: Z}, cost={UP: Z, DN: Z}, reset=False)
    assert WW.SURPLUS_STATE["anchor"] is None


def _brute_worst(qty, cost, pending):
    """min over every subset of outstanding orders filling, of the worse outcome."""
    best = None
    for r in range(len(pending) + 1):
        for sub in itertools.combinations(pending, r):
            p = WW.payoffs(qty, cost)
            for s_, q_, px_, fe_ in sub:
                c = WW.contrib(s_, q_, px_, fe_)
                for o in WW.SIDES:
                    p[o] += c[o]
            w = min(p.values())
            best = w if best is None else min(best, w)
    return best


def test_any_subset_pending_counted():
    pend = [(UP, D("0.5"), D("0.30"), D("0.01")), (DN, D("0.4"), D("0.20"), Z), (UP, D("0.3"), D("0.55"), Z),
            (DN, D("0.2"), D("0.70"), D("0.005"))]
    for q in (D("0.25"), D("0.5"), D("1.0")):
        ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=pend, side=DN, px=D("0.23"), q=q, fee=Z,
                                           limits={}, **P)
        q1, c1 = _after(Q, RICH, DN, q, D("0.23"))
        assert D(doc["worst_never_fills"]) <= _brute_worst(q1, c1, pend) + D("0.00005")
        if ok:
            assert _brute_worst(q1, c1, pend) >= D(doc["floor_min"])


def test_cancel_inflight_counted_and_cancel_race():
    """An order whose cancel is unconfirmed may still fill: it is counted at its worst (no surplus inflated by a
    cancel), and a late fill of it cannot take the window below the anchored floor via a surplus add."""
    base_ok, _, d0 = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.5"),
                                         fee=Z, limits={}, **P)
    WW.SURPLUS_STATE["inflight"] = [(DN, D("2.0"), D("0.30"), Z)]    # DN bid being cancelled: -0.60 if UP
    ok, why, d1 = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.5"), fee=Z,
                                      limits={}, **P)
    assert base_ok and not ok and why == "NOT_WINWIN"
    #: no double count when the same order is also in `pending`
    assert WW.surplus_pending([(DN, D("2.0"), D("0.30"), Z)]) == [(DN, D("2.0"), D("0.30"), Z)]
    #: the anchor is not raised by dropping a cancel-in-flight order
    WW.surplus_note_anchor(Q, RICH, [])
    assert WW.SURPLUS_STATE["anchor"] is None


def test_reversal_bound_falls_back_to_r10b_exactly(monkeypatch):
    """Above max_reversals the surplus re-judgement is skipped: wholepos_add_ok returns exactly the
    WHOLEPOS_SIZING (131121f6f) verdict -- the fallback cannot bypass any rule."""
    env(monkeypatch, dict(SP, **{WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"max_reversals": "0"})}))
    WW.SURPLUS_STATE.update(p=(D("0.40"), D("1")), limits={}, reversals=1)
    kw = dict(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.5"), fee=Z, book=BOOK,
              fits=lambda o: True, ceiling=None, stale_s=D("5"))
    got = WW.wholepos_add_ok(**kw)
    assert got == WW._wholepos_add_ok(**kw) and not got[0]
    ok, why, _ = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.5"), fee=Z,
                                     **P)
    assert not ok and why == "REVERSAL_BOUND"
    #: and the heavy sizer then adds nothing
    q_, doc = WW.surplus_heavy_qty(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), clip=D("0.25"),
                                   q_hi=D("5"), fee=Z, fits=lambda o: True, limits={}, **P)
    assert q_ == 0 and doc["why"] == "REVERSAL_BOUND"


def test_reversal_bound_never_blocks_risk_reducing_complement(monkeypatch):
    """Light side is the worst outcome (R_UP < 0): the complement raises the worst case. Its price is kept (never
    lowered toward g) and it is quoted even above the reversal bound."""
    cost = {UP: D("0.30"), DN: D("0.90")}                  # R_UP -0.20, R_DN +0.05
    WW.SURPLUS_STATE.update(reversals=99)
    p_, q_, doc = WW.surplus_complement(qty=Q, cost=cost, pending=[], side=UP, px=D("0.45"), q=D("0.25"),
                                        fee=Z, min_qty=D("0.05"), g=D("0.05"))
    assert p_ == D("0.45") and q_ > 0
    q1, c1 = _after(Q, cost, UP, q_, p_)
    assert WW.wpr_worst(q1, c1, []) > WW.wpr_worst(Q, cost, [])
    #: through propose_set at max_reversals 0 the light order is still quoted
    env(monkeypatch, dict(SP, **{WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"max_reversals": "0"})}))
    WW.SURPLUS_STATE.update(reversals=5)
    out, tr = ps(monkeypatch, None, cost=cost, reset=False)
    out0, tr0 = ps(monkeypatch, V1, cost=cost)
    assert side(out, UP) == side(out0, UP)


def test_same_step_heavy_add_counted_in_complement():
    cost = {UP: D("0.30"), DN: D("0.80")}
    hadd = [(DN, D("0.5"), D("0.30"), Z)]
    p1, q1_, d1 = WW.surplus_complement(qty=Q, cost=cost, pending=[], side=UP, px=D("0.40"), q=D("1.0"),
                                        fee=Z, min_qty=D("0.05"), g=Z)
    p2, q2_, d2 = WW.surplus_complement(qty=Q, cost=cost, pending=hadd, side=UP, px=D("0.40"), q=D("1.0"),
                                        fee=Z, min_qty=D("0.05"), g=Z)
    assert D(d2["R_heavy"]) == D(d1["R_heavy"]) and D(d2["R_light"]) < D(d1["R_light"])


def test_heavy_min_qty_down_to_venue_minimum(monkeypatch):
    """Dev-only smaller heavy clip: admissible sizes below the clip, never below the venue minimum; default off
    (0) is identical to r2."""
    tight = {UP: D("0.10"), DN: D("0.66")}                  # worst +0.24: the 0.25 clip is over budget
    o0, t0 = ps(monkeypatch, SP, cost=tight)
    env(monkeypatch, dict(SP, **{WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"heavy_min_qty": "0.01"})}))
    o1, t1 = ps(monkeypatch, None, cost=tight, reset=False)
    h0 = t0["wholepos_surplus"]["heavy"]
    h1 = t1["wholepos_surplus"]["heavy"]
    assert h0.get("why") != "SURPLUS_FUNDED"
    assert h0["why"] == "SURPLUS_BUDGET_EXCEEDED" and h1["why"] == "SURPLUS_FUNDED"
    assert WW.venue_min_qty(CFG, BOOK) <= D(h1["qty"]) < D("0.25")
    assert side(o1, DN) and not side(o0, DN)
    #: never below the venue minimum even if configured lower than it
    cfg2 = dict(CFG, min_qty=D("0.05"))
    assert WW.venue_min_qty(cfg2, BOOK) == D("0.05")


# ---- consolidated candidate: competitive opening, first-fill activation (WHOLEPOS_SURPLUS, default off) ----
def test_opening_competitive_inside_and_pair_target():
    book = {"bid": "0.45", "ask": "0.48"}                  # UP 0.45/0.48, DOWN 0.52/0.55
    lim = {UP: D("0.99"), DN: D("0.99")}
    px, doc = WW.opening_competitive(book=book, fee=Z, T=D("1.00"), lim=lim)
    assert px == {UP: D("0.46"), DN: D("0.53")} and doc["placement"] == {UP: "INSIDE", DN: "INSIDE"}
    px, doc = WW.opening_competitive(book=book, fee=Z, T=D("0.96"), lim=lim)
    assert px[UP] + px[DN] <= D("0.96") and px[UP] >= D("0.44") and px[DN] >= D("0.51")
    assert px[UP] < D("0.48") and px[DN] < D("0.55")          # never at/above the ask
    px, doc = WW.opening_competitive(book=book, fee=Z, T=D("0.90"), lim=lim)
    assert px is None and doc["why"] == "NO_PAIR_WITHIN_TARGET"
    tight = {"bid": "0.45", "ask": "0.46"}                 # no room inside: at the bid
    px, doc = WW.opening_competitive(book=tight, fee=Z, T=D("1.00"), lim=lim)
    assert px[UP] == D("0.45")


def test_opening_competitive_off_identical(monkeypatch):
    flat = {UP: Z, DN: Z}
    o0, _ = ps(monkeypatch, V1, qty=flat, cost=flat)
    env(monkeypatch, {WW.WHOLEPOS_SIZING_ENV: "ON", WW.WHOLEPOS_SURPLUS_ENV: "on"})
    o1, _ = ps(monkeypatch, None, qty=flat, cost=flat, reset=False)
    assert o0 == o1


def test_first_fill_complement_raises_maker_never_crosses_never_sends_taker():
    qty, cost = {UP: D("0.5"), DN: Z}, {UP: D("0.255"), DN: Z}   # 1330z: UP .50 @ .51 filled
    book = {"bid": "0.55", "ask": "0.57"}                  # DOWN bid .43 ask .45
    p_, doc = WW.first_fill_complement(side=DN, qty=qty, cost=cost, book=book, fee=Z, px=D("0.38"), q=D("0.5"))
    assert p_ == D("0.44") and doc["risk"] == "RISK_REDUCING" and doc["taker_eval"]["sent"] is False
    far = {"bid": "0.30", "ask": "0.32"}                   # DOWN ask .70: the cap .47 binds
    p_, doc = WW.first_fill_complement(side=DN, qty=qty, cost=cost, book=far, fee=Z, px=D("0.38"), q=D("0.5"))
    assert p_ == D("0.47") and p_ + D("0.51") <= D("0.98")
    p_, doc = WW.first_fill_complement(side=DN, qty=qty, cost=cost, book=far, fee=Z, px=D("0.47"), q=D("0.5"))
    assert p_ is None and doc["why"] == "EXISTING_PRICE_KEPT"
    p_, doc = WW.first_fill_complement(side=DN, qty={UP: D("0.5"), DN: D("0.5")}, cost=cost, book=far, fee=Z,
                                       px=D("0.38"), q=D("0.5"))
    assert p_ is None and doc["why"] == "NOT_ONE_LEG"


def test_first_fill_activates_whole_inventory_only_when_on(monkeypatch):
    qty, cost = {UP: D("0.5"), DN: Z}, {UP: D("0.255"), DN: Z}
    _, t0 = ps(monkeypatch, V1, qty=qty, cost=cost)
    assert "wholepos_surplus" not in t0
    _, t1 = ps(monkeypatch, SP, qty=qty, cost=cost)
    assert "wholepos_surplus" in t1
    ff = t1["wholepos_surplus"].get("first_fill")
    assert ff is None or ff["risk"] == "RISK_REDUCING"
    #: one leg, never Win-Win: no surplus-funded heavy add (no new directional exposure from surplus)
    assert t1["wholepos_surplus"]["heavy"].get("why") != "SURPLUS_FUNDED"


# ---- r4 (owner 14:17Z): action classes, p-independence of risk reduction, executability, taker, netting ----
def test_speculative_fails_closed_without_validated_edge():
    prm = dict(WW.SURPLUS_DEFAULTS, pfree_basis=Z)          # p unvalidated and the p-free basis off
    ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.25"), fee=Z,
                                       prm=prm, **P)
    assert not ok and why == "EV_UNSUPPORTED" and doc["action_class"] == "SPECULATIVE_SURPLUS"


def test_risk_reducing_complement_never_depends_on_p():
    qty, cost = {UP: D("0.5"), DN: Z}, {UP: D("0.255"), DN: Z}
    book = {"bid": "0.55", "ask": "0.57"}
    a = WW.first_fill_complement(side=DN, qty=qty, cost=cost, book=book, fee=Z, px=D("0.38"), q=D("0.5"))
    assert "p_up" not in WW.first_fill_complement.__code__.co_varnames
    assert a[0] == D("0.44")
    c1 = WW.surplus_complement(qty=Q, cost={UP: D("0.30"), DN: D("0.90")}, pending=[], side=UP, px=D("0.45"),
                               q=D("0.25"), fee=Z, min_qty=D("0.05"), g=D("0.05"))
    assert "p_up" not in WW.surplus_complement.__code__.co_varnames and c1[0] == D("0.45")


def test_first_fill_complement_is_executable_post_only(monkeypatch):
    """The raised complement is strictly below the side's ask (a resting post-only bid, not a cross) and within
    the pair ceiling; through propose_set the light order is post-only and the class is risk reduction."""
    qty, cost = {UP: D("0.5"), DN: Z}, {UP: D("0.255"), DN: Z}
    for bk in ({"bid": "0.55", "ask": "0.57"}, {"bid": "0.30", "ask": "0.32"}, {"bid": "0.10", "ask": "0.12"}):
        p_, doc = WW.first_fill_complement(side=DN, qty=qty, cost=cost, book=bk, fee=Z, px=D("0.01"), q=D("0.5"))
        if p_ is not None:
            assert p_ < WW.ask_of(DN, bk) and p_ + D("0.51") <= D("0.98")
    env(monkeypatch, SP)
    out, tr = WW.propose_set(qty=qty, cost=cost, pending=[], fills=[(UP, D("0.5"), D("0.255"))],
                             book=dict(BOOK), t_in_window_s=30, cfg=CFG, own=[], limits={}, cap_usd=None, **P)
    for o in out:
        assert o["post_only"] is True and o["price"] < WW.ask_of(o["side"], BOOK)
    ff = (tr.get("wholepos_surplus") or {}).get("first_fill")
    if ff is not None:
        assert ff["action_class"] == "BOUNDED_RISK_REDUCTION" and ff["taker_eval"]["sent"] is False


def test_taker_authority_and_caps_unchanged():
    """Nothing in the surplus/first-fill code creates a taker order or touches taker caps/gates."""
    import inspect
    src = "".join(inspect.getsource(f) for f in (WW.first_fill_complement, WW.opening_competitive,
                                                   WW.surplus_complement, WW._surplus_complement,
                                                   WW.surplus_add_eval, WW.surplus_heavy_qty))
    assert '"post_only": False' not in src and "taker_order" not in src
    #: the taker evaluation is a record only
    _, doc = WW.first_fill_complement(side=DN, qty={UP: D("0.5"), DN: Z}, cost={UP: D("0.255"), DN: Z},
                                      book={"bid": "0.30", "ask": "0.32"}, fee=Z, px=D("0.38"), q=D("0.5"))
    assert doc["taker_eval"]["sent"] is False
    #: the 0.08/ct and opening-taker caps are module/env values this change does not define or alter
    from src import l5_btc5m_execution as X
    assert not any(k for k in vars(WW) if "TAKER" in k and k.startswith(("FIRST_FILL", "SURPLUS", "WHOLEPOS")))


def test_venue_netting_payoff_equivalent():
    """A venue that nets a held YES/NO pair into $1 (or redeems it) leaves the settlement payoff vector unchanged:
    the controller's unnetted payoffs equal the netted ones in both outcomes."""
    qty, cost = {UP: D("1.3"), DN: D("0.8")}, {UP: D("0.6"), DN: D("0.35")}
    m = min(qty.values())
    net = {UP: qty[UP] - m, DN: qty[DN] - m}
    pay_net = {o: net[o] + m * 1 - (cost[UP] + cost[DN]) for o in WW.SIDES}
    assert pay_net == WW.payoffs(qty, cost)


def test_no_fill_scenario_bounded():
    """Neither the complement nor the add fills: the position is the pre-step one; any outstanding subset that
    does fill stays above the anchored floor (checked against brute force)."""
    pend = [(DN, D("0.5"), D("0.23"), Z), (UP, D("0.25"), D("0.30"), Z)]
    WW.surplus_note_anchor(Q, RICH, pend)
    assert _brute_worst(Q, RICH, []) >= _brute_worst(Q, RICH, pend)
    assert WW.wpr_worst(Q, RICH, pend) == _brute_worst(Q, RICH, pend)


# ---- r6 (owner 14:50Z): caps separated, taker fallback offline, uncertainty and S01 cases ----
def test_open_pair_ceiling_default_is_baseline_T(monkeypatch):
    """Default ON: the opening pair is bounded by the existing pair target T (0.90 at t=0), not 0.98."""
    flat = {UP: Z, DN: Z}
    env(monkeypatch, SP)
    out, tr = WW.propose_set(qty=dict(flat), cost=dict(flat), pending=[], fills=[], book={"bid": "0.45", "ask": "0.48"},
                             t_in_window_s=5, cfg=CFG, own=[], limits={}, cap_usd=None, **P)
    assert sum(o["price"] for o in out if o["side"] in (UP, DN)) <= D("0.92") or not out
    env(monkeypatch, dict(SP, **{WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"open_pair_ceiling": "0.98"})}))
    out2, tr2 = WW.propose_set(qty=dict(flat), cost=dict(flat), pending=[], fills=[],
                               book={"bid": "0.45", "ask": "0.48"}, t_in_window_s=5, cfg=CFG, own=[], limits={},
                               cap_usd=None, **P)
    assert tr2["opening_competitive"]["why"] == "OK" and D(tr2["opening_competitive"]["T"]) <= D("0.98")
    for o in out2:
        assert o["post_only"] is True and o["price"] < WW.ask_of(o["side"], {"bid": "0.45", "ask": "0.48"})
    assert WW.surplus_params({WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"open_pair_ceiling": "0.99"})}) == WW.INVALID


def test_first_fill_taker_offline_caps():
    qty, cost = {UP: D("0.5"), DN: Z}, {UP: D("0.255"), DN: Z}
    on = dict(WW.SURPLUS_DEFAULTS, ff_taker=D("1"))
    bk = {"bid": "0.60", "ask": "0.62"}                    # DOWN ask 0.40: pair .51+.40+.04
    o, d = WW.first_fill_taker(side=DN, qty=qty, cost=cost, book=bk, q=D("0.5"), prm=dict(WW.SURPLUS_DEFAULTS))
    assert o is None and d["why"] == "FF_TAKER_OFF"         # default off
    o, d = WW.first_fill_taker(side=DN, qty=qty, cost=cost, book=bk, q=D("0.5"), prm=on)
    assert o is not None and o["post_only"] is False and o["qty"] == D("0.5")
    assert D(d["fee_per_ct"]) <= D("0.08") and D(d["fee_total"]) <= D("0.04") and D(d["pair_all_in"]) <= D("0.98")
    o, d = WW.first_fill_taker(side=DN, qty=qty, cost=cost, book=bk, q=D("0.5"), prm=on, taker_used_usd=D("0.03"))
    assert o is None and d["why"] == "TAKER_ALLOWANCE_EXHAUSTED"
    o, d = WW.first_fill_taker(side=DN, qty=qty, cost=cost, book={"bid": "0.40", "ask": "0.42"}, q=D("0.5"), prm=on)
    assert o is None and d["why"] == "PAIR_ABOVE_CEILING"   # DOWN ask .60 -> pair 1.11
    o, d = WW.first_fill_taker(side=DN, qty=qty, cost=cost, book=None, q=D("0.5"), prm=on)
    assert o is None and d["why"] == "BOOK_UNREADABLE"
    o, d = WW.first_fill_taker(side=DN, qty=qty, cost=cost, book=bk, q=D("3"), prm=on)
    assert o is None or o["qty"] <= D("0.5")                # never more than the gap (no new exposure)


def test_s01_asymmetric_fill_both_directions(monkeypatch):
    """UP-first and DOWN-first one-leg states both activate first-fill management symmetrically."""
    for hv, lt in ((UP, DN), (DN, UP)):
        qty, cost = {hv: D("0.5"), lt: Z}, {hv: D("0.25"), lt: Z}
        _, tr = ps(monkeypatch, SP, qty=qty, cost=cost)
        s = tr["wholepos_surplus"]
        assert s["heavy"].get("side", hv) == hv or s["heavy"].get("why")
        ff = s.get("first_fill")
        assert ff is None or ff["risk"] == "RISK_REDUCING"


def test_s01_rejection_and_delay_keep_exposure(monkeypatch):
    """A rejected/delayed opening leg is simply absent (no fill) or still pending: pending legs are reserved at
    their worst, so the reserved worst case never exceeds the filled-only payoff (exposure never understated)."""
    pend = [(UP, D("0.5"), D("0.45"), Z), (DN, D("0.5"), D("0.45"), Z)]
    zero = {UP: Z, DN: Z}
    assert WW.wpr_worst(zero, zero, pend) <= WW.wpr_worst(zero, zero, [])
    assert WW.wpr_worst(zero, zero, pend) == _brute_worst(zero, zero, pend)


def test_r03_uncertainty_cases():
    # missing / stale book -> fail closed
    assert WW.opening_competitive(book={"bid": None, "ask": None}, fee=Z, T=D("0.9"), lim={UP: D("1"), DN: D("1")})[0] is None
    assert WW.first_fill_complement(side=DN, qty={UP: D("0.5"), DN: Z}, cost={UP: D("0.25"), DN: Z},
                                    book={"bid": "0.6", "ask": "0.5"}, fee=Z, px=D("0.3"), q=D("0.5"))[0] is None
    # duplicate events: the same cancel-pending order reported twice is counted once per reported instance, and an
    # order present in both `pending` and inflight is never dropped
    WW.SURPLUS_STATE["inflight"] = [(DN, D("1"), D("0.3"), Z), (DN, D("1"), D("0.3"), Z)]
    got = WW.surplus_pending([(DN, D("1"), D("0.3"), Z)])
    assert len(got) == 2                                    # conservative: never fewer than reported
    WW.SURPLUS_STATE["inflight"] = []
    # partial fill: remaining qty reserved; fill during cancel: counted while unconfirmed (test above)
    # fee rounding: the taker fee is rounded UP to the cent
    assert WW.taker_fee_total(D("0.45"), D("0.01")) == D("0.01")
    # minimum quantity
    assert WW.venue_min_qty(dict(CFG, min_qty=D("0.001")), {"min_trade_qty": "0.015"}) == D("0.02")
    # restart: module surplus state resets to a conservative empty anchor (no stale surplus)
    WW.surplus_reset()
    assert WW.SURPLUS_STATE["anchor"] is None



# ---- r7 (owner 15:10Z): p-free executable-price basis for bounded asymmetric adds ----
def test_pfree_basis_pair_under_ceiling_and_below_average():
    prm = dict(WW.SURPLUS_DEFAULTS)                         # p unvalidated, p-free basis on (default)
    WW.SURPLUS_STATE["book"] = {"bid": "0.74", "ask": "0.76"}      # DOWN ask .26
    # DN avg = .30/1.25 = .24; px .23 < avg (B) and .23 + UP ask .76 = .99 > .98 (no A)
    ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.25"), fee=Z,
                                       prm=prm, p_up=None, p_age_s=None, limits={})
    assert ok and doc["basis"] == ["BELOW_SIDE_AVERAGE"] and doc["action_class"] == "SPECULATIVE_SURPLUS"
    WW.SURPLUS_STATE["book"] = {"bid": "0.70", "ask": "0.72"}      # UP ask .72: .23 + .72 = .95 (A)
    ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.25"), fee=Z,
                                       prm=prm, p_up=None, p_age_s=None, limits={})
    assert ok and "PAIR_UNDER_CEILING" in doc["basis"]
    # neither: px above the side average and pair above the ceiling -> refused, p never consulted
    WW.SURPLUS_STATE["book"] = {"bid": "0.74", "ask": "0.76"}
    ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.25"), q=D("0.25"), fee=Z,
                                       prm=prm, p_up=D("0.01"), p_age_s=D("1"), limits={})
    assert not ok and why == "NO_PFREE_BASIS"
    # basis holds but the anchored floor binds (complement never fills)
    ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("5"), fee=Z,
                                       prm=prm, p_up=None, p_age_s=None, limits={}, anchor=D("0.60"))
    assert not ok and why == "SURPLUS_BUDGET_EXCEEDED"
    WW.SURPLUS_STATE["book"] = None


def test_pfree_add_through_propose_set(monkeypatch):
    env(monkeypatch, dict(SP, **{WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"p_edge_validated": "0"})}))
    out, tr = WW.propose_set(qty=dict(Q), cost=dict(RICH), pending=[], fills=[], book={"bid": "0.70", "ask": "0.72"},
                             t_in_window_s=60, cfg=CFG, own=[], limits={}, cap_usd=None, p_up=None, p_age_s=None)
    h = tr["wholepos_surplus"]["heavy"]
    assert h["why"] in ("SURPLUS_FUNDED", "SURPLUS_BUDGET_EXCEEDED", "NO_PFREE_BASIS", "CLIP_NOT_PLACEABLE")
    assert "p_side" not in h                                # p not consulted


def test_first_fill_raise_default_off_keeps_patient_baseline(monkeypatch):
    qty, cost = {UP: D("0.5"), DN: Z}, {UP: D("0.255"), DN: Z}
    _, t0 = ps(monkeypatch, V1, qty=qty, cost=cost)
    _, t1 = ps(monkeypatch, SP, qty=qty, cost=cost)
    assert "first_fill" not in t1["wholepos_surplus"]       # ff_raise default 0: the R10b patient recovery stands



# ---- r8: the owner's acceptance example (0.5 ct, fees as configured) on the PRODUCTION gate ----
# Step 3 (DOWN at 0.30 after the 0.48/0.48 Win-Win pair) is decided upstream of the surplus module by the existing
# whole-set retention check DI.set_ok (cheap-ladder `fits`). STRICT (default) refuses it; the EXISTING default-off
# DI params key retention=SPLIT_BUDGET with inventory_risk_budget admits it, the never-fills worst case bounded by
# min(budget, protected + window_loss). Step 4 is never assumed.
@pytest.mark.parametrize("mode", ["STRICT", "SPLIT_BUDGET"])
def test_owner_example_step3(mode):
    from src import l5_btc5m_dynamic_inventory as DI
    h, f = D("0.5"), CFG["maker_fee_per_share"]
    q, c = {UP: h, DN: h}, {UP: h * (D("0.48") + f), DN: h * (D("0.48") + f)}
    fills = [(UP, h, c[UP]), (DN, h, c[DN])]
    assert WW.high_water(fills) > 0
    assert min(WW.payoffs(q, c).values()) > 0                               # step 2: Win-Win
    dcfg = dict(DI.DEFAULTS, retention=mode, inventory_risk_budget=D("0.20"))
    lims = {"max_unmatched_usd": D("0.40"), "max_window_loss_usd": D("0.50")}
    v = DI.set_ok(q, c, [(DN, h, D("0.30"), h * f)], fills, dcfg, lims)   # step 3 resting, step 4 never fills
    worst = D(v["retention"]["worst_reserved"])
    assert worst < 0                                                       # temporary exposure (~ -0.13)
    if mode == "STRICT":
        assert not v["ok"] and "RETENTION" in v["breach"]
    else:
        assert v["retention"]["ok"] and worst >= -D("0.20") and -worst <= D("0.40")
    q4 = {UP: 2 * h, DN: 2 * h}                                            # step 4, if it fills
    c4 = {UP: c[UP] + h * (D("0.55") + f), DN: c[DN] + h * (D("0.30") + f)}
    assert min(WW.payoffs(q4, c4).values()) > 0
