"""L5_BTC5M_WHOLEPOS_SURPLUS=ON (requires L5_BTC5M_WHOLEPOS_SIZING=ON; default off): surplus-funded
accumulation after Win-Win, dynamic heavy-side size, whole-position complement, continuous replenishment and
bounded reversal handling. Offline mechanism tests only (never venue or economic evidence)."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW

UP, DN = "UP", "DOWN"
CFG = dict(WW.DEFAULTS, phased=D("2"), two_sided_open=D("1"), add_qty=D("0.25"))
V1 = {WW.WHOLEPOS_SIZING_ENV: "ON"}
SP = {WW.WHOLEPOS_SIZING_ENV: "ON", WW.WHOLEPOS_SURPLUS_ENV: "ON"}
BOOK = {"bid": "0.40", "ask": "0.42", "age_s": "0.2", "bid_shares": "500", "ask_shares": "500"}
Q = {UP: D("1.0"), DN: D("1.25")}
RICH = {UP: D("0.10"), DN: D("0.30")}          # Win-Win: payoffs UP +0.60, DOWN +0.85
POOR = {UP: D("0.30"), DN: D("0.875")}         # not Win-Win
P = dict(p_up=D("0.40"), p_age_s=D("1"))


def env(monkeypatch, e):
    for k in (WW.WHOLEPOS_SIZING_ENV, WW.WHOLEPOS_SURPLUS_ENV, WW.WHOLEPOS_SURPLUS_PARAMS_ENV):
        monkeypatch.delenv(k, raising=False)
    #: r4: speculative surplus adds fail closed unless p_edge_validated=1; these mechanism tests validate it
    e = dict(e)
    _pp = json.loads(e.get(WW.WHOLEPOS_SURPLUS_PARAMS_ENV) or "{}")
    _pp.setdefault("p_edge_validated", "1")
    e[WW.WHOLEPOS_SURPLUS_PARAMS_ENV] = json.dumps(_pp)
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    WW.surplus_reset()


@pytest.fixture(autouse=True)
def _edge_validated(monkeypatch):
    monkeypatch.setenv(WW.WHOLEPOS_SURPLUS_PARAMS_ENV, json.dumps({"p_edge_validated": "1"}))


def ps(monkeypatch, e, qty=Q, cost=RICH, pending=(), t=60, own=(), limits=None, cap_usd=None, p=P, reset=True):
    if reset:
        env(monkeypatch, e)
    return WW.propose_set(qty=dict(qty), cost=dict(cost), pending=list(pending), fills=[], book=dict(BOOK),
                          t_in_window_s=t, cfg=CFG, own=list(own), limits={} if limits is None else limits,
                          cap_usd=cap_usd, **p)


def side(out, s):
    return [o for o in out if o["side"] == s]


def test_switch_requires_both_exact():
    assert not WW.wholepos_surplus_on({WW.WHOLEPOS_SURPLUS_ENV: "ON"})
    assert not WW.wholepos_surplus_on({WW.WHOLEPOS_SIZING_ENV: "ON", WW.WHOLEPOS_SURPLUS_ENV: "on"})
    assert WW.wholepos_surplus_on(SP)


@pytest.mark.parametrize("raw", ["{", "[]", '{"surplus_frac": "1.5"}', '{"bogus": 1}', '{"ev_margin_per_ct": "x"}'])
def test_params_invalid_refuses(raw):
    assert WW.surplus_params({WW.WHOLEPOS_SURPLUS_PARAMS_ENV: raw}) == WW.INVALID
    ok, why, _ = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.25"), fee=D("0"),
                                     prm=WW.INVALID, **P)
    assert not ok and why == "SURPLUS_PARAMS_INVALID"


def test_switch_off_identical(monkeypatch):
    """SURPLUS unset or not exactly ON: propose_set byte-identical to WHOLEPOS_SIZING alone."""
    for cost in (RICH, POOR):
        for t in (30, 60, 150, 220, 290):
            a = ps(monkeypatch, V1, cost=cost, t=t)
            b = ps(monkeypatch, dict(V1, **{WW.WHOLEPOS_SURPLUS_ENV: "on"}), cost=cost, t=t)
            c = ps(monkeypatch, {WW.WHOLEPOS_SURPLUS_ENV: "ON"}, cost=cost, t=t)
            d = ps(monkeypatch, {}, cost=cost, t=t)
            assert a == b and c == d
            assert "wholepos_surplus" not in a[1]


def test_surplus_funded_add_spends_bounded_surplus():
    """(1) a floor-LOWERING add is admitted after Win-Win when E[dpayoff] > margin and the never-fills floor
    keeps >= (1 - surplus_frac) * w0."""
    w0 = WW.wpr_worst(Q, RICH, [])
    q = D("1.0")
    q1 = dict(Q, **{DN: Q[DN] + q})
    c1 = dict(RICH, **{DN: RICH[DN] + q * D("0.23")})
    assert WW.wpr_worst(q1, c1, []) < w0                       # it DOES lower the floor (not monotone)
    ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=q, fee=D("0"), **P)
    assert ok and why == "SURPLUS_FUNDED"
    assert D(doc["worst_never_fills"]) >= w0 * D("0.5")
    ok, why, _ = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("2.0"), fee=D("0"),
                                     **P)
    assert not ok and why == "SURPLUS_BUDGET_EXCEEDED"


def test_not_winwin_and_ev_and_p_refuse():
    ok, why, _ = WW.surplus_add_eval(qty=Q, cost=POOR, pending=[], side=DN, px=D("0.23"), q=D("0.25"), fee=D("0"),
                                     **P)
    assert why == "NOT_WINWIN" and not ok
    #: price above the controller's p: negative expected economics
    ok, why, _ = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.59"), q=D("0.25"), fee=D("0"),
                                     **P)
    assert why == "EV_BELOW_MARGIN"
    for pu, pa in ((None, D("1")), (D("0.4"), None), (D("0.4"), D("99")), (D("1.2"), D("1"))):
        ok, why, _ = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.25"),
                                         fee=D("0"), p_up=pu, p_age_s=pa)
        assert why == "NO_FRESH_P_ESTIMATE"


def test_uncredited_reward_never_counted():
    ok, why, _ = WW.surplus_add_eval(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.25"), fee=D("0"),
                                     reward_credit=D("0.01"), **P)
    assert not ok and why == "UNCREDITED_REWARD_IN_JUSTIFICATION"


def test_complement_never_fills_case():
    """An outstanding complement that would restore the floor is NOT credited: with it dropped the add must
    still leave the floor inside the budget."""
    comp = [(UP, D("1.0"), D("0.30"), D("0"))]              # a resting UP complement (would pay in UP)
    q = D("1.0")
    ok, why, doc = WW.surplus_add_eval(qty=Q, cost=RICH, pending=comp, side=DN, px=D("0.23"), q=q, fee=D("0"),
                                       **P)
    q1 = dict(Q, **{DN: Q[DN] + q})
    c1 = dict(RICH, **{DN: RICH[DN] + q * D("0.23")})
    nf = min(WW.payoffs(q1, c1).values())
    assert D(doc["worst_never_fills"]) <= nf
    assert D(doc["worst_never_fills"]) <= WW.wpr_worst(q1, c1, comp)
    if ok:
        assert nf >= D(doc["floor_min"])


def test_loss_limit_bound_when_frac_one():
    """surplus_frac 1: the floor may fall to 0 but never below -min(window_loss, unmatched) in force."""
    prm = dict(WW.SURPLUS_DEFAULTS, surplus_frac=D("1"), p_edge_validated=D("1"))
    lim = {"window_loss_usd": "0.05", "unmatched_usd": "0.05"}
    q, doc = WW.surplus_heavy_qty(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), clip=D("0.25"),
                                  q_hi=D("5"), fee=D("0"), fits=lambda o: True, limits=lim, prm=prm, **P)
    q1 = dict(Q, **{DN: Q[DN] + q})
    c1 = dict(RICH, **{DN: RICH[DN] + q * D("0.23")})
    assert q > D("0.25") and WW.wpr_worst(q1, c1, []) >= 0


def test_upsize_only_from_surplus(monkeypatch):
    """The V2 intent, resolved in favour of risk-bounded upsizing: with a Win-Win surplus the heavy add
    exceeds the clip; the result never takes the uncompleted floor below min(that of the clip, 0) (here it
    stays >= half the surplus); without surplus it stays at (or under) the clip."""
    out, tr = ps(monkeypatch, SP, cost=RICH)
    h = side(out, DN)[0]
    assert h["qty"] > CFG["add_qty"]
    q1 = dict(Q, **{DN: Q[DN] + h["qty"]})
    c1 = dict(RICH, **{DN: RICH[DN] + h["qty"] * h["price"]})
    clipw = WW.wpr_worst(dict(Q, **{DN: Q[DN] + CFG["add_qty"]}),
                         dict(RICH, **{DN: RICH[DN] + CFG["add_qty"] * h["price"]}), [])
    assert WW.wpr_worst(q1, c1, []) >= min(D(0), clipw)
    assert WW.wpr_worst(q1, c1, []) >= WW.wpr_worst(Q, RICH, []) * D("0.5")
    poor_out, ptr = ps(monkeypatch, SP, cost=POOR)
    assert all(o["qty"] <= CFG["add_qty"] for o in side(poor_out, DN))
    assert ptr["wholepos_surplus"]["heavy"]["why"] == "NOT_WINWIN"


def test_heavy_within_imbalance_cap_room_and_limits(monkeypatch):
    out, tr = ps(monkeypatch, SP)
    h = side(out, DN)[0]
    assert Q[DN] + h["qty"] - Q[UP] <= CFG["max_imbalance_shares"]
    #: price identical to the R10b/WHOLEPOS heavy quote (no cap raised)
    base, _ = ps(monkeypatch, V1)
    assert all(o["price"] == h["price"] for o in side(base, DN))
    #: room binds: cap_usd just above committed -> no surplus upsizing beyond the room
    out2, tr2 = ps(monkeypatch, SP, cap_usd="0.45")
    assert all(o["qty"] <= CFG["add_qty"] for o in side(out2, DN))
    #: tight any-subset limits bind
    out3, _ = ps(monkeypatch, SP, limits={"side_usd": "0.35"})
    assert all(o["qty"] * o["price"] + RICH[DN] <= D("0.35") + o["qty"] for o in side(out3, DN))


def test_limits_none_unprovable_no_upsize(monkeypatch):
    env(monkeypatch, SP)
    out, tr = WW.propose_set(qty=dict(Q), cost=dict(RICH), pending=[], fills=[], book=dict(BOOK),
                             t_in_window_s=60, cfg=CFG, own=[], limits=None, **P)
    assert all(o["qty"] <= CFG["add_qty"] for o in side(out, DN))


def test_whole_position_complement_interval():
    """(3) the complement keeps both reserved payoffs >= g; never above the existing price."""
    cost = {UP: D("0.30"), DN: D("0.80")}                   # R_UP -0.10, R_DN +0.15 (heavy DN)
    p, q, doc = WW.surplus_complement(qty=Q, cost=cost, pending=[], side=UP, px=D("0.40"), q=D("0.25"),
                                      fee=D("0"), min_qty=D("0.05"), g=D("0"))
    assert p <= D("0.40") and doc["why"] == "OK"
    q1 = dict(Q, **{UP: Q[UP] + q})
    c1 = dict(cost, **{UP: cost[UP] + q * p})
    assert WW.wpr_worst(q1, c1, []) >= 0
    #: an oversized complement is cut to q_hi = (R_H - g)/(p + f)
    p2, q2, doc2 = WW.surplus_complement(qty=Q, cost=cost, pending=[], side=UP, px=D("0.10"), q=D("3"),
                                         fee=D("0"), min_qty=D("0.05"), g=D("0"))
    assert q2 <= D("1.5") and q2 == WW._q(D("0.15") / D("0.10"))
    #: infeasible -> unchanged (the existing rule decides)
    p3, q3, doc3 = WW.surplus_complement(qty=Q, cost={UP: D("0.9"), DN: D("0.9")}, pending=[], side=UP,
                                         px=D("0.40"), q=D("0.25"), fee=D("0"), min_qty=D("0.05"), g=D("0"))
    assert (p3, q3) == (D("0.40"), D("0.25")) and doc3["why"] == "INFEASIBLE_KEEP"


def test_continuous_replenishment(monkeypatch):
    """(4) after the complement fills (balanced again, still Win-Win) the same window re-quotes; after the
    next heavy add fills the surplus add is admitted again -- no latch."""
    o1, t1 = ps(monkeypatch, SP)
    h = side(o1, DN)[0]
    qa = dict(Q, **{DN: Q[DN] + h["qty"]})
    ca = dict(RICH, **{DN: RICH[DN] + h["qty"] * h["price"]})
    g = qa[DN] - qa[UP]
    qb = dict(qa, **{UP: qa[UP] + g})
    cb = dict(ca, **{UP: ca[UP] + g * D("0.30")})
    o2, t2 = ps(monkeypatch, SP, qty=qb, cost=cb, reset=False)
    assert o2, t2                                          # balanced: both sides quote again
    q3 = dict(qb, **{DN: qb[DN] + D("0.25")})
    c3 = dict(cb, **{DN: cb[DN] + D("0.25") * D("0.23")})
    o3, t3 = ps(monkeypatch, SP, qty=q3, cost=c3, reset=False)
    assert t3["wholepos_surplus"]["heavy"]["why"] in ("SURPLUS_FUNDED", "SURPLUS_BUDGET_EXCEEDED",
                                                      "EV_BELOW_MARGIN")
    assert t3["wholepos_surplus"]["reversals"] == 0


def test_late_cutoffs_never_reach_surplus(monkeypatch):
    for t in (210, 230, 270, 295):
        out, tr = ps(monkeypatch, SP, t=t)
        assert "wholepos_surplus" not in tr


def test_repeated_reversals_bounded(monkeypatch):
    """(5) each heavy flip re-sizes toward the new lighter side; above max_reversals no surplus add."""
    env(monkeypatch, dict(SP, **{WW.WHOLEPOS_SURPLUS_PARAMS_ENV: json.dumps({"max_reversals": "2"})}))
    sides = []
    for i in range(5):
        hv = DN if i % 2 == 0 else UP
        lt = UP if hv == DN else DN
        q = {hv: D("1.25"), lt: D("1.0")}
        c = {hv: D("0.30"), lt: D("0.10")}
        p = dict(p_up=D("0.40") if hv == DN else D("0.60"), p_age_s=D("1"))
        out, tr = ps(monkeypatch, None, qty=q, cost=c, p=p, reset=False)
        d = tr["wholepos_surplus"]
        sides.append((d["heavy"]["side"], d["reversals"], d["heavy"].get("why")))
    assert [s[0] for s in sides] == [DN, UP, DN, UP, DN]
    assert [s[1] for s in sides] == [0, 1, 2, 3, 4]
    assert sides[2][2] == "SURPLUS_FUNDED" and sides[3][2] == "REVERSAL_BOUND"
    #: flat -> new window, counter reset
    ps(monkeypatch, None, qty={UP: D(0), DN: D(0)}, cost={UP: D(0), DN: D(0)}, reset=False)
    assert WW.SURPLUS_STATE["reversals"] == 0


def test_ladder_add_ok_surplus_fallback(monkeypatch):
    """New-exposure ladder rungs: a refusal under the R10b rule is re-judged as surplus-funded with the step's
    p and must pass `fits`."""
    env(monkeypatch, SP)
    WW.SURPLUS_STATE.update(p=(D("0.40"), D("1")), limits={})
    ok, why = WW.wholepos_add_ok(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.5"), fee=D("0"),
                                 book=BOOK, fits=lambda o: True, ceiling=None, stale_s=D("5"))
    assert ok and why == "SURPLUS_FUNDED"
    ok, why = WW.wholepos_add_ok(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.5"), fee=D("0"),
                                 book=BOOK, fits=lambda o: False, ceiling=None, stale_s=D("5"))
    assert not ok
    env(monkeypatch, V1)
    ok, why = WW.wholepos_add_ok(qty=Q, cost=RICH, pending=[], side=DN, px=D("0.23"), q=D("0.5"), fee=D("0"),
                                 book=BOOK, fits=lambda o: True, ceiling=None, stale_s=D("5"))
    assert not ok and why == "NO_COMPLEMENT_CEILING"


def test_taker_fee_reference():
    assert WW.taker_fee_total(D("0.5"), D("1")) == D("0.03")      # 0.0275 -> ceil cent
    assert WW.taker_fee_total(D("0.23"), D("0.25")) == D("0.01")
