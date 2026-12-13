"""C7 initial acquisition + continuous replenishment (L5_BTC5M_C7_PARAMS, default OFF). Offline only."""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_btc5m_c7 as C7
from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_dyninv as T
from tests import test_l5_btc5m_winwin_twosided as TS

LIM = T.LIM
CFG = dict(WW.config({WW.PARAMS_ENV: TS.TWO}))
Z0 = D("0")


def c7(**kw):
    return C7.config({C7.ENV: json.dumps(kw)})


def test_default_off_and_invalid():
    assert C7.config({}) is None and C7.config({C7.ENV: "  "}) is None
    d = c7()
    assert d["acq_complete"] == "OFF" and d["replenish"] == "OFF" and d["acq_first_leg_max"] is None
    for bad in ('{"acq_complete": "YES"}', '{"rep_margin": 0.5}', '{"nope": 1}', "[1]", "{", '{"rep_qty": true}'):
        assert C7.config({C7.ENV: bad}) == C7.INVALID


STATES = [
    ({"UP": Z0, "DOWN": Z0}, {"UP": Z0, "DOWN": Z0}, [], {"bid": D("0.48"), "ask": D("0.50")}, 10),
    ({"UP": D("0.5"), "DOWN": Z0}, {"UP": D("0.2"), "DOWN": Z0}, [("UP", D("0.5"), D("0.2"))],
     {"bid": D("0.30"), "ask": D("0.32")}, 60),
    ({"UP": D("0.5"), "DOWN": D("0.5")}, {"UP": D("0.2"), "DOWN": D("0.29")},
     [("UP", D("0.5"), D("0.2")), ("DOWN", D("0.5"), D("0.29"))], {"bid": D("0.40"), "ask": D("0.42")}, 100),
]


def _eng(monkeypatch, env, qty, cost, fills, book, t, dcfg=None):
    if env is None:
        monkeypatch.delenv(C7.ENV, raising=False)
    else:
        monkeypatch.setenv(C7.ENV, env)
    return DI.engine(qty=qty, cost=cost, pending=[], fills=fills, book=book, t_in_window_s=t, cfg=CFG,
                     dcfg=dcfg or DI.engine_config({}), limits=LIM)


def test_all_features_off_is_identical_to_c6(monkeypatch):
    for qty, cost, fills, book, t in STATES:
        a, _ = _eng(monkeypatch, None, qty, cost, fills, book, t)
        b, _ = _eng(monkeypatch, "{}", qty, cost, fills, book, t)
        c, _ = _eng(monkeypatch, '{"acq_complete": "MAYBE"}', qty, cost, fills, book, t)   # INVALID -> OFF
        assert a == b == c


def test_c6_replenish_gate_never_passes_at_the_bid():
    """DIAGNOSIS of E_D_rep == D: a REPLENISH candidate at the side's bid has edge_if_filled =
    mid - haircut(0.02) - 1 tick - bid - fee < 0 on any 1-2 tick book, so choose() (EV > ev_margin*q) rejects it."""
    d = DI.engine_config({})
    for bid, ask in ((D("0.40"), D("0.41")), (D("0.40"), D("0.42")), (D("0.10"), D("0.12"))):
        for side in ("UP", "DOWN"):
            px = WW.bid_of(side, {"bid": bid, "ask": ask})
            ev, det = DI.action_ev(side, px, D("0.15"), {"bid": bid, "ask": ask}, D("100"), Z0, d)
            assert D(det["edge_if_filled"]) < 0 and not ev > d["ev_margin"] * D("0.15")


def test_acquisition_break_even_completion():
    qty, cost = {"UP": D("0.5"), "DOWN": Z0}, {"UP": D("0.125"), "DOWN": Z0}     # UP avg 0.25
    book = {"bid": D("0.22"), "ask": D("0.24")}                                   # DOWN bid 0.76 ask 0.78
    out, tr = C7.candidates(qty=qty, cost=cost, pending=[], fills=[("UP", D("0.5"), D("0.125"))], book=book,
                            t_in_window_s=60, fee=Z0, c7=c7(acq_complete="BE", acq_margin="0.01"))
    assert tr["stage"] == "ACQUISITION" and len(out) == 1
    o = out[0]
    assert o["side"] == "DOWN" and o["price"] == D("0.74") and o["qty"] == D("0.5") and o["ev"] >= 0
    # joins / improves up to ask - 1 tick when BE is above the touch, never crosses
    out, _ = C7.candidates(qty=qty, cost=cost, pending=[], fills=[("UP", D("0.5"), D("0.125"))],
                           book={"bid": D("0.30"), "ask": D("0.32")}, t_in_window_s=60, fee=Z0,
                           c7=c7(acq_complete="BE", acq_margin="0.01"))
    assert out[0]["price"] == D("0.69") < D("0.70")
    # OFF -> nothing
    out, _ = C7.candidates(qty=qty, cost=cost, pending=[], fills=[], book=book, t_in_window_s=60, fee=Z0, c7=c7())
    assert out == []


def test_engine_places_acquisition_completion_without_directional_edge(monkeypatch):
    qty, cost = {"UP": D("0.5"), "DOWN": Z0}, {"UP": D("0.125"), "DOWN": Z0}
    out, tr = _eng(monkeypatch, json.dumps({"acq_complete": "BE", "acq_margin": "0.01"}), qty, cost,
                   [("UP", D("0.5"), D("0.125"))], {"bid": D("0.22"), "ask": D("0.24")}, 150)
    assert [(o["side"], o["price"], o["state"]) for o in out] == [("DOWN", D("0.74"), "C7_ACQ_COMPLETE")]


def test_replenish_pair_only_when_fee_safe_and_atomic():
    qty, cost = {"UP": D("0.5"), "DOWN": D("0.5")}, {"UP": D("0.2"), "DOWN": D("0.28")}
    fills = [("UP", D("0.5"), D("0.2")), ("DOWN", D("0.5"), D("0.28"))]
    p = c7(replenish="PAIR", rep_margin="0.02")
    out, tr = C7.candidates(qty=qty, cost=cost, pending=[], fills=fills, book={"bid": D("0.40"), "ask": D("0.42")},
                            t_in_window_s=100, fee=Z0, c7=p)
    assert tr["stage"] == "REPLENISHMENT" and {o["side"] for o in out} == {"UP", "DOWN"}
    assert all(o["atomic"] and o["qty"] == D("0.15") for o in out)
    out, _ = C7.candidates(qty=qty, cost=cost, pending=[], fills=fills, book={"bid": D("0.40"), "ask": D("0.41")},
                           t_in_window_s=100, fee=Z0, c7=p)               # pair 0.99 > 0.98
    assert out == []
    out, _ = C7.candidates(qty=qty, cost=cost, pending=[], fills=fills, book={"bid": D("0.40"), "ask": D("0.42")},
                           t_in_window_s=280, fee=Z0, c7=p)               # past rep_cutoff_s
    assert out == []
    # imbalanced: light-side top-up at the pair-safe cap, gap capped at rep_qty
    q2 = {"UP": D("0.8"), "DOWN": D("0.5")}
    c2 = {"UP": D("0.32"), "DOWN": D("0.28")}
    out, tr = C7.candidates(qty=q2, cost=c2, pending=[], fills=fills, book={"bid": D("0.40"), "ask": D("0.42")},
                            t_in_window_s=100, fee=Z0, c7=p)
    assert tr["rep"]["mode"] == "TOP_UP" and out[0]["side"] == "DOWN" and out[0]["qty"] == D("0.15")
    assert out[0]["price"] == D("0.58")                                   # min(1-0.40-0.02, 0.60-0.01)


def test_replenish_refused_by_strict_retention_falls_back(monkeypatch):
    """the second blocker: with a small profitable pair, STRICT retention (keep 50% of high water) forbids the
    legging risk of a pair add; C7 then leaves the C6 decision unchanged and traces the breach."""
    qty, cost = {"UP": D("0.5"), "DOWN": D("0.5")}, {"UP": D("0.34"), "DOWN": D("0.14")}
    fills = [("UP", D("0.5"), D("0.34")), ("DOWN", D("0.5"), D("0.14"))]
    book = {"bid": D("0.70"), "ask": D("0.72")}
    base, _ = _eng(monkeypatch, None, qty, cost, fills, book, 200)
    out, tr = _eng(monkeypatch, json.dumps({"replenish": "PAIR"}), qty, cost, fills, book, 200)
    assert "RETENTION" in tr["c7"]["refused"]["breach"] and tr["c7"]["refused"]["subset_risk_ok"]
    assert out == base


def test_atomic_legs_never_single_fallback():
    c = DI.engine_config({})
    a = {"side": "UP", "price": D("0.4"), "qty": D("0.15"), "kind": "C7_REPLENISH_PAIR", "src": "C7_REP",
         "ev": D("0.001"), "atomic": True}
    b = dict(a, side="DOWN", price=D("0.58"))
    picks, tr = DI.choose([a, b, {"side": "UP", "price": D("0.39"), "qty": D("0.5"), "kind": "X", "src": "BASE",
                                  "ev": D("0.05")}], {}, c)
    assert picks["UP"]["src"] == "C7_REP" and picks["DOWN"]["src"] == "C7_REP"


def test_cap_opening_bounds_first_leg_until_a_fill():
    p = c7(acq_first_leg_max="0.30")
    o = [{"side": "UP", "qty": D("0.5")}, {"side": "DOWN", "qty": D("0.2")}]
    assert [x["qty"] for x in C7.cap_opening(o, [], p)] == [D("0.30"), D("0.2")]
    assert C7.cap_opening(o, [("UP", D("0.5"), D("0.2"))], p) == o
    assert C7.cap_opening(o, [], c7()) == o


def test_arms_file_has_reference_d_and_only_c7_flags_added():
    arms = json.load(open("analysis/l5/btc5m/c7_acquisition/arms_c7.json"))
    ref = json.load(open("analysis/l5/btc5m/c6_integrated/arms_c2_restore.json"))["D"]
    assert arms["D"] == ref
    for name, a in arms.items():
        extra = {k: v for k, v in a.items() if ref.get(k) != v}
        allowed = {C7.ENV} | ({"L5_BTC5M_DYNAMIC_INVENTORY_PARAMS"} if name.endswith("_owner") else set())
        assert set(extra) <= allowed, name
        if C7.ENV in a:
            assert C7.config({C7.ENV: a[C7.ENV]}) not in (None, C7.INVALID)


# ====================================================================== MARGINAL replenishment (C7b)
BAL_Q, BAL_C = {"UP": D("0.5"), "DOWN": D("0.5")}, {"UP": D("0.2"), "DOWN": D("0.24")}   # pair 0.88, hw 0.06
BAL_F = [("UP", D("0.5"), D("0.2")), ("DOWN", D("0.5"), D("0.24"))]


def _fits_all(orders):
    return True, [], True


def test_marginal_sequential_leg_when_simultaneous_pair_not_fee_safe():
    p = c7(replenish="MARGINAL")
    out, why, tr = C7.marginal(BAL_Q, BAL_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                               D("60"), Z0, p, D("0.01"), [], _fits_all)
    assert why == ["REP_PLACE"] and tr["kind"] == "SEQ_LEG" and len(out) == 1
    assert out[0]["qty"] == D("0.15") and out[0]["ev"] > 0 and D(tr["marginal_per_share"]) > 0
    # late in the window the complement is not achievable: refused with a code, never forced
    out, why, _ = C7.marginal(BAL_Q, BAL_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                              D("260"), Z0, p, D("0.01"), [], _fits_all)
    assert out == [] and why[0] in C7.REP_CODES and why[0] != "REP_PLACE"
    out, why, _ = C7.marginal(BAL_Q, BAL_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                              D("280"), Z0, p, D("0.01"), [], _fits_all)
    assert why == ["REP_CUTOFF"]


def test_marginal_sized_by_limits_and_retention_and_refusal_code():
    p = c7(replenish="MARGINAL", rep_min_qty="0.05")

    def fits(orders):                       # retention admits at most 0.03 shares
        return orders[0]["qty"] <= D("0.03"), ["RETENTION"], True
    out, why, _ = C7.marginal(BAL_Q, BAL_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                              D("60"), Z0, p, D("0.01"), [], fits)
    assert out == [] and why == ["REP_RISK_RETENTION"]
    out, why, _ = C7.marginal(BAL_Q, BAL_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                              D("60"), Z0, c7(replenish="MARGINAL"), D("0.01"), [], fits)
    assert why == ["REP_PLACE"] and out[0]["qty"] == D("0.03")      # economically sized, not forced


def test_marginal_keeps_valuable_resting_queue():
    p = c7(replenish="MARGINAL")
    out, why, tr = C7.marginal(BAL_Q, BAL_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                               D("60"), Z0, p, D("0.01"), [], _fits_all)
    s, px = out[0]["side"], out[0]["price"]
    out2, why2, _ = C7.marginal(BAL_Q, BAL_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                                D("62"), Z0, p, D("0.01"), [(s, D("0.15"), px)], _fits_all)
    assert why2 == ["REP_KEEP_RESTING"] and out2[0]["price"] == px and out2[0]["kept"]


def test_marginal_topup_requires_positive_value_after_adverse_allowance():
    q2, c2 = {"UP": D("0.65"), "DOWN": D("0.5")}, {"UP": D("0.29"), "DOWN": D("0.24")}   # UP avg 0.446
    p = c7(replenish="MARGINAL")
    out, why, tr = C7.marginal(q2, c2, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.50"), "ask": D("0.51")},
                               D("60"), Z0, p, D("0.01"), [], _fits_all)
    assert tr["kind"] == "TOP_UP" and why == ["REP_PLACE"] and out[0]["side"] == "DOWN"
    assert out[0]["price"] <= D("1") - D("0.446") - D("0.02")


def test_engine_marginal_counts_uncertain_resting_orders(monkeypatch):
    """the engine's `fits` puts an own resting order on a side being replaced into the subset check."""
    seen = []
    orig = WW.subset_risk

    def spy(qty, cost, allo, limits):
        seen.append(list(allo))
        return orig(qty, cost, allo, limits)
    monkeypatch.setattr(WW, "subset_risk", spy)
    monkeypatch.setenv(C7.ENV, json.dumps({"replenish": "MARGINAL"}))
    out, tr = DI.engine(qty=BAL_Q, cost=BAL_C, pending=[], fills=BAL_F, book={"bid": D("0.50"), "ask": D("0.51")},
                        t_in_window_s=60, cfg=CFG, dcfg=DI.engine_config({}), limits=LIM,
                        own=[("UP", D("0.10"), D("0.40"))])
    assert tr["c7"]["rep_why"] and all(c in C7.REP_CODES for c in tr["c7"]["rep_why"])
    assert any(("UP", D("0.10"), D("0.40"), Z0) in a for a in seen)


def test_replenish_arms_file_keeps_d_and_no_policy_relaxation_outside_owner_arms():
    arms = json.load(open("analysis/l5/btc5m/c7_acquisition/arms_c7_replenish.json"))
    ref = json.load(open("analysis/l5/btc5m/c6_integrated/arms_c2_restore.json"))["D"]
    assert arms["D"] == ref
    for name, a in arms.items():
        extra = {k for k, v in a.items() if ref.get(k) != v}
        allowed = {C7.ENV, "L5_BTC5M_OWN_FILL_WAKE", "L5_BTC5M_OWN_FILL_WAKE_REPAY"}
        if name.endswith("_owner"):
            allowed.add("L5_BTC5M_DYNAMIC_INVENTORY_PARAMS")
        assert extra <= allowed, name
        if C7.ENV in a:
            d = C7.config({C7.ENV: a[C7.ENV]})
            assert d not in (None, C7.INVALID) and d["acq_complete"] == "OFF"     # acquisition exactly as D
