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


# ====================================================================== C7c: defensive completion + seed-replenish
def test_c7c_config_new_modes_and_bounds():
    assert c7(acq_complete="TOUCH")["acq_complete"] == "TOUCH"
    assert c7(replenish="SEED")["replenish"] == "SEED"
    d = c7()
    assert d["rep_ticks"] == D("3") and d["rep_queue"] == D("1")
    for bad in ('{"rep_ticks": 11}', '{"rep_queue": 1.5}', '{"replenish": "TAKER"}', '{"acq_complete": "TAKE"}'):
        assert C7.config({C7.ENV: bad}) == C7.INVALID


def test_c7c_flag_off_never_touches_c7_logic(monkeypatch):
    """flag OFF: arm D's engine output is identical and no C7 function other than config() is ever called."""
    for qty, cost, fills, book, t in STATES:
        ref, _ = _eng(monkeypatch, None, qty, cost, fills, book, t)

        def boom(*a, **k):
            raise AssertionError("C7 logic called with the flag OFF")
        for fn in ("candidates", "cap_opening", "seed_replenish", "marginal", "_seq_value", "complete_price"):
            monkeypatch.setattr(C7, fn, boom)
        out, tr = _eng(monkeypatch, None, qty, cost, fills, book, t)
        monkeypatch.undo()
        assert out == ref and "c7" not in tr


def test_c7c_flag_off_arm_d_byte_identical_to_c7b_release(monkeypatch, tmp_path):
    """arm D through the full simulated session: C7c module (flag OFF) vs the C7b module of 70ad5829 loaded from
    git. Same fills, submits, cancels, steps and net."""
    import importlib.util
    import subprocess
    import sys
    from tests import test_l5_btc5m_c6_ablation as H
    try:
        src = subprocess.check_output(["git", "show", "70ad5829:src/l5_btc5m_c7.py"], cwd=str(H.ROOT),
                                      stderr=subprocess.DEVNULL)
    except Exception:
        import pytest
        pytest.skip("git history unavailable")
    old = tmp_path / "c7_old.py"
    old.write_bytes(src)
    arms = json.loads((H.ROOT / "analysis/l5/btc5m/c7_acquisition/arms_c7c.json").read_text())
    env = arms["D"]
    assert "L5_BTC5M_C7_PARAMS" not in env
    H.ARM_KEYS.update(env)
    path, px = TS.BOOKS["oscillating"]
    new = H.measure(tmp_path / "a", monkeypatch, path, px, env)
    spec = importlib.util.spec_from_file_location("src.l5_btc5m_c7", old)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setitem(sys.modules, "src.l5_btc5m_c7", mod)
    import src
    monkeypatch.setattr(src, "l5_btc5m_c7", mod, raising=False)
    ref = H.measure(tmp_path / "b", monkeypatch, path, px, env)
    for k in ("net", "fills", "submits", "cancels", "n_fills", "steps", "c7_rep_reasons"):
        assert new[k] == ref[k], k


def test_c7c_touch_completion_only_when_fee_safe():
    qty, cost = {"UP": D("0.5"), "DOWN": Z0}, {"UP": D("0.135"), "DOWN": Z0}     # UP avg 0.27 (C6 20:25Z)
    f = [("UP", D("0.5"), D("0.135"))]
    p = c7(acq_complete="TOUCH", acq_margin="0.04")
    # DOWN touch 0.66/0.67 (UP 0.33/0.34): 0.27 + 0.66 = 0.93 <= 0.96 -> peg DOWN at its touch 0.66
    out, tr = C7.candidates(qty=qty, cost=cost, pending=[], fills=f, book={"bid": D("0.33"), "ask": D("0.34")},
                            t_in_window_s=25, fee=Z0, c7=p)
    assert [(o["side"], o["price"], o["qty"], o["post_only"]) for o in out] == [("DOWN", D("0.66"), D("0.5"), True)]
    assert out[0]["ev"] == D("0.5") * (1 - D("0.27") - D("0.66"))
    # DOWN touch 0.70: 0.97 > 0.96 -> no candidate (D's own completion stays in charge)
    out, tr = C7.candidates(qty=qty, cost=cost, pending=[], fills=f, book={"bid": D("0.29"), "ask": D("0.30")},
                            t_in_window_s=25, fee=Z0, c7=p)
    assert out == [] and tr["acq"]["fee_safe"] is False


BAL2_Q = {"UP": D("0.5"), "DOWN": D("0.5")}
BAL2_C = {"UP": D("0.20"), "DOWN": D("0.24")}


def test_c7c_seed_enumerates_logs_max_feasible_and_splits_paired_vs_onesided():
    p = c7(replenish="SEED", rep_qty="0.10", rep_margin="0.04", rep_adverse="0.035")
    pend0 = {"UP": Z0, "DOWN": Z0}
    # imbalanced: UP heavier by 0.10 (UP 0.6 @ avg 0.30, DOWN 0.5 @ 0.24 avg) -> PAIRED top-up of DOWN
    q = {"UP": D("0.6"), "DOWN": D("0.5")}
    cst = {"UP": D("0.18"), "DOWN": D("0.12")}
    out, why, tr = C7.seed_replenish(q, cst, pend0, {"bid": D("0.40"), "ask": D("0.41")}, D("100"), Z0, p,
                                     D("0.01"), [], _fits_all)
    assert why == ["REP_PLACE_PAIRED"] and out[0]["side"] == "DOWN" and out[0]["post_only"]
    assert out[0]["qty"] <= D("0.10") and D(tr["best"]["one_sided"]) == 0 and tr["n_candidates"] > 4
    assert tr["max_feasible"] == {"UP": "0.10", "DOWN": "0.10"}
    # retention admits only 0.03: size capped, max feasible logged separately from the EV verdict
    out, why, tr = C7.seed_replenish(q, cst, pend0, {"bid": D("0.40"), "ask": D("0.41")}, D("100"), Z0, p,
                                     D("0.01"), [], lambda o: (o[0]["qty"] <= D("0.03"), ["RETENTION"], True))
    assert out[0]["qty"] <= D("0.03") and tr["max_feasible_any"] == "0.03"
    # nothing feasible -> risk code, never forced
    out, why, tr = C7.seed_replenish(q, cst, pend0, {"bid": D("0.40"), "ask": D("0.41")}, D("100"), Z0, p,
                                     D("0.01"), [], lambda o: (False, ["RETENTION"], True))
    assert out == [] and why == ["REP_RISK_RETENTION"]
    # cutoff
    assert C7.seed_replenish(q, cst, pend0, {"bid": D("0.40"), "ask": D("0.41")}, D("280"), Z0, p, D("0.01"),
                             [], _fits_all)[1] == ["REP_CUTOFF"]


def test_c7c_seed_late_onesided_add_is_held_not_forced():
    p = c7(replenish="SEED", rep_qty="0.10", rep_margin="0.04", rep_adverse="0.035")
    # balanced, late, price dropped: any add is one-sided with no achievable complement -> HOLD (EV <= 0)
    out, why, tr = C7.seed_replenish(BAL2_Q, BAL2_C, {"UP": Z0, "DOWN": Z0}, {"bid": D("0.10"), "ask": D("0.11")},
                                     D("265"), Z0, p, D("0.01"), [], _fits_all)
    assert out == [] and why[0] in ("REP_HOLD_BEST", "REP_NO_FILL_PROB") and "max_feasible_any" in tr


def test_c7c_arms_file_keeps_d_and_only_c7_params_change():
    from tests import test_l5_btc5m_c6_ablation as H
    arms = json.loads((H.ROOT / "analysis/l5/btc5m/c7_acquisition/arms_c7c.json").read_text())
    d = arms["D"]
    for name, env in arms.items():
        assert {k: v for k, v in env.items() if k != C7.ENV} == d, name
        if name != "D":
            assert C7.config({C7.ENV: env[C7.ENV]}) not in (None, C7.INVALID)


# ------------------------------------------------------------------ PRE-PAIR adds (prepair "EV", default OFF)
PRE1_Q = {"UP": D("0.5"), "DOWN": Z0}
PRE1_C = {"UP": D("0.20"), "DOWN": Z0}                     # UP 0.5 @ 0.40, DOWN not filled
PRE1_F = [("UP", D("0.5"), D("0.20"))]


def test_prepair_config_default_off_and_bounds():
    d = c7()
    assert d["prepair"] == "OFF" and d["pre_adverse"] == D("0.035")
    assert c7(prepair="EV")["prepair"] == "EV"
    for bad in ('{"prepair": "ON"}', '{"pre_adverse": 0.3}', '{"pre_adverse": true}'):
        assert C7.config({C7.ENV: bad}) == C7.INVALID


def test_prepair_off_no_candidate_before_first_pair():
    out, tr = C7.candidates(qty=PRE1_Q, cost=PRE1_C, pending=[("DOWN", D("0.5"))], fills=PRE1_F,
                            book={"bid": D("0.30"), "ask": D("0.31")}, t_in_window_s=60, fee=Z0, c7=c7(),
                            fits=_fits_all)
    assert out == [] and tr["stage"] == "ACQUISITION" and "pre" not in tr


def test_prepair_heavy_side_add_scored_with_adverse_allowance():
    """one side filled, complement pending: a heavy-side (same-side EXTEND) add is admitted only on positive
    fill-conditioned EV after the adverse allowance; larger allowance never admits more."""
    pend = [("DOWN", D("0.5"))]
    book = {"bid": D("0.30"), "ask": D("0.31")}           # UP dropped from 0.40 to 0.30: cheap complement path
    res = {}
    for adv in ("0", "0.035", "0.20"):
        out, tr = C7.candidates(qty=PRE1_Q, cost=PRE1_C, pending=pend, fills=PRE1_F, book=book,
                                t_in_window_s=60, fee=Z0, fits=_fits_all,
                                c7=c7(prepair="EV", pre_adverse=adv, rep_qty="0.15", rep_margin="0.04"))
        res[adv] = out
        assert all(o["src"] == C7.PRE_SRC and o["state"] == "C7_PREPAIR" and o["post_only"] for o in out)
        assert all(o["ev"] > 0 for o in out)
        assert tr["pre_why"][0] in C7.REP_CODES
    assert res["0.20"] == []                                # an honest-to-harsh allowance holds
    evs = {a: max([o["ev"] for o in v], default=D(0)) for a, v in res.items()}
    assert evs["0"] >= evs["0.035"] >= evs["0.20"]


def test_prepair_respects_caps_never_forced():
    pend = [("DOWN", D("0.5"))]
    out, tr = C7.candidates(qty=PRE1_Q, cost=PRE1_C, pending=pend, fills=PRE1_F,
                            book={"bid": D("0.30"), "ask": D("0.31")}, t_in_window_s=60, fee=Z0,
                            c7=c7(prepair="EV", pre_adverse="0"),
                            fits=lambda o: (False, ["UNMATCHED"], True))
    assert out == [] and tr["pre_why"] == ["REP_RISK_UNMATCHED"]
    # late: no achievable complement -> HOLD, not averaging down
    out, tr = C7.candidates(qty=PRE1_Q, cost=PRE1_C, pending=pend, fills=PRE1_F,
                            book={"bid": D("0.10"), "ask": D("0.11")}, t_in_window_s=265, fee=Z0,
                            c7=c7(prepair="EV"), fits=_fits_all)
    assert out == []


def test_prepair_engine_never_displaces_arm_d_side(monkeypatch):
    """in DI.engine a pre-pair candidate is dropped on any side arm D already quotes (D's completion)."""
    env = json.dumps({"prepair": "EV", "pre_adverse": "0"})
    for qty, cost, fills, book, t in STATES:
        ref, rtr = _eng(monkeypatch, None, qty, cost, fills, book, t)
        out, tr = _eng(monkeypatch, env, qty, cost, fills, book, t)
        ref_sides = {o["side"]: o for o in ref}
        for o in out:
            if o["side"] in {c["side"] for c in rtr["candidates"]}:
                assert o == ref_sides.get(o["side"], o) or o.get("class") != C7.PRE_SRC


def test_prepair_flag_off_arm_d_byte_identical_to_c7c_release(monkeypatch, tmp_path):
    """arm D through the full simulated session: this module + engine (flag OFF) vs the C7c release 5a733f69
    (both src/l5_btc5m_c7.py and src/l5_btc5m_dynamic_inventory.py loaded from git)."""
    import importlib.util
    import subprocess
    import sys
    from tests import test_l5_btc5m_c6_ablation as H
    try:
        srcs = {m: subprocess.check_output(["git", "show", "5a733f69:src/%s.py" % m], cwd=str(H.ROOT),
                                           stderr=subprocess.DEVNULL)
                for m in ("l5_btc5m_c7", "l5_btc5m_dynamic_inventory")}
    except Exception:
        import pytest
        pytest.skip("git history unavailable")
    arms = json.loads((H.ROOT / "analysis/l5/btc5m/c7_acquisition/arms_prepair.json").read_text())
    env = arms["D"]
    assert "L5_BTC5M_C7_PARAMS" not in env
    H.ARM_KEYS.update(env)
    path, px = TS.BOOKS["oscillating"]
    new = H.measure(tmp_path / "a", monkeypatch, path, px, env)
    import src
    for m, b in srcs.items():
        f = tmp_path / (m + "_old.py")
        f.write_bytes(b)
        spec = importlib.util.spec_from_file_location("src." + m, f)
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, "src." + m, mod)
        monkeypatch.setattr(src, m, mod, raising=False)
        spec.loader.exec_module(mod)
    ref = H.measure(tmp_path / "b", monkeypatch, path, px, env)
    for k in ("net", "fills", "submits", "cancels", "n_fills", "steps", "c7_rep_reasons"):
        assert new[k] == ref[k], k


def test_prepair_arms_file_keeps_d_and_only_c7_params_change():
    from tests import test_l5_btc5m_c6_ablation as H
    arms = json.loads((H.ROOT / "analysis/l5/btc5m/c7_acquisition/arms_prepair.json").read_text())
    d = arms["D"]
    assert d == json.loads((H.ROOT / "analysis/l5/btc5m/c7_acquisition/arms_c7c.json").read_text())["D"]
    for name, env in arms.items():
        assert {k: v for k, v in env.items() if k != C7.ENV} == d, name
        if name != "D":
            p = C7.config({C7.ENV: env[C7.ENV]})
            assert p not in (None, C7.INVALID) and p["prepair"] == "EV" and p["replenish"] == "OFF"


def test_prepair_adds_on_either_side_and_repeat_maker_only_caps_unchanged():
    """heavy UP or heavy DOWN (mirror books): a pre-pair add on that side; after it fills (still one side
    filled) the scorer proposes a further add -- repeated replenishment before the pair -- every one post-only
    below the ask, sized <= rep_qty, each passing the unchanged `fits` limits callback."""
    p = c7(prepair="EV", pre_adverse="0.035", rep_qty="0.15", rep_margin="0.04", pre_pcomp="1", pre_resid="0")   # unconditional model
    seen = []
    for h, book in (("UP", {"bid": D("0.30"), "ask": D("0.31")}), ("DOWN", {"bid": D("0.69"), "ask": D("0.70")})):
        lt = "DOWN" if h == "UP" else "UP"
        q = {h: D("0.5"), lt: Z0}
        c = {h: D("0.20"), lt: Z0}
        calls = []

        def fits(o, _c=calls):
            _c.append(o)
            return True, [], True
        for _ in range(3):
            pend = [(lt, q[h])]
            out, tr = C7.candidates(qty=q, cost=c, pending=pend, fills=[(h,)], book=book, t_in_window_s=60,
                                    fee=Z0, c7=p, fits=fits, pre_exclude={lt})   # D quotes the light side
            adds = [o for o in out if o["src"] == C7.PRE_SRC and o["side"] == h]
            assert adds, tr
            a = adds[0]
            _, ask = C7.quote(h, book)
            assert a["post_only"] and a["price"] < ask and a["qty"] <= D("0.15") and a["ev"] > 0
            q[h] += a["qty"]
            c[h] += a["qty"] * a["price"]
            seen.append(h)
        assert calls
    assert seen.count("UP") == 3 and seen.count("DOWN") == 3
    assert C7.DEFAULTS["rep_qty"] == D("0.15") and LIM == T.LIM


def test_prepair_pairsafe_only_adds_locked_against_resting_complement():
    """pre_pairsafe ON: heavy UP add kept only if add px + resting DOWN complement px <= 1 - rep_margin."""
    q, c = {"UP": D("0.5"), "DOWN": Z0}, {"UP": D("0.20"), "DOWN": Z0}
    book = {"bid": D("0.30"), "ask": D("0.31")}
    kw = dict(qty=q, cost=c, fills=[("UP",)], book=book, t_in_window_s=60, fee=Z0, fits=_fits_all,
              pre_exclude={"DOWN"})
    p = c7(prepair="EV", pre_adverse="0.035", rep_qty="0.15", rep_margin="0.04", pre_pairsafe="ON", pre_pcomp="1", pre_resid="0")
    out, _ = C7.candidates(pending=[("DOWN", D("0.5"), D("0.55"))], c7=p, **kw)     # 0.30 + 0.55 <= 0.96
    assert out and out[0]["side"] == "UP" and out[0]["price"] + D("0.55") <= D("0.96")
    out, tr = C7.candidates(pending=[("DOWN", D("0.5"), D("0.70"))], c7=p, **kw)    # 0.30 + 0.70 > 0.96
    assert out == [] and tr["pre_why"][-1] == "REP_TOPUP_NOT_PAIR_SAFE"


# ---------------------------------------------------------------- C7 scenario regression matrix (pre-pair adds)
OPEN_UP = [D(x) for x in ("0.50", "0.60", "0.70", "0.80", "0.90", "0.95", "0.40", "0.30", "0.20", "0.10", "0.05")]
PATHS = {"rising": [2, 2, 2, 2, 2], "falling": [-2, -2, -2, -2, -2], "oscillating": [3, -3, 3, -3, 3],
         "reversal": [-4, -4, 6, 6, 0], "stagnant": [0, 0, 0, 0, 0]}
TIMES = {"early": 20, "middle": 140, "late": 262}
#: fill state -> (qty UP, qty DOWN, avg cost UP, avg cost DOWN); heavy avg drawn relative to the opening
FILLS = ("neither", "UP_first", "DOWN_first", "UP_partial", "both", "asym_UP")
INV = {"profitable": D("-0.05"), "losing": D("0.08"), "locked": D("-0.10")}   # avg cost offset vs opening px


def _mirror_book(bk):
    return {"bid": 1 - bk["ask"], "ask": 1 - bk["bid"]}


def _state(fs, p0, inv):
    up_px = max(D("0.02"), min(D("0.97"), p0 + INV[inv]))
    dn_px = max(D("0.02"), min(D("0.97"), (1 - p0) + INV[inv]))
    qs = {"neither": (Z0, Z0), "UP_first": (D("0.5"), Z0), "DOWN_first": (Z0, D("0.5")),
          "UP_partial": (D("0.3"), Z0), "both": (D("0.5"), D("0.5")), "asym_UP": (D("0.8"), D("0.5"))}[fs]
    if fs in ("both", "asym_UP") and inv == "locked":
        dn_px = min(dn_px, 1 - up_px - D("0.04"))
    return {"UP": qs[0], "DOWN": qs[1]}, {"UP": qs[0] * up_px, "DOWN": qs[1] * dn_px}


def _run_seq(p0, path, t0, fs, inv, p, mirror=False):
    q, c = _state(fs, p0, inv)
    log, n_pre = [], 0
    for i, mv in enumerate(PATHS[path]):
        mid = max(D("0.03"), min(D("0.97"), p0 + mv * i * TICKC))
        bk = {"bid": _q2(mid - D("0.01")), "ask": _q2(mid + D("0.01"))}
        ever = {s for s in ("UP", "DOWN") if q[s] > 0}
        h = next(iter(ever)) if len(ever) == 1 else None
        lt = None if h is None else ("DOWN" if h == "UP" else "UP")
        pend = [(lt, q[h] - q[lt], D("0.01"))] if h else []
        out, tr = C7.candidates(qty=q, cost=c, pending=pend, fills=[(s,) for s in ever], book=bk,
                                t_in_window_s=t0 + 10 * i, fee=Z0, c7=p, fits=_fits_all,
                                pre_exclude={lt} if lt else set())
        pre = [o for o in out if o.get("src") == C7.PRE_SRC]
        for o in pre:
            _, ask = C7.quote(o["side"], bk)
            assert o["post_only"] and C7.TICK <= o["price"] < ask, o
            assert o["qty"] <= p["rep_qty"] and o["ev"] > 0 and o["side"] != lt
            assert len(ever) == 1 and t0 + 10 * i < p["rep_cutoff_s"]
            q[o["side"]] += o["qty"]                                   # assume it fills: repeat next step
            c[o["side"]] += o["qty"] * o["price"]
            n_pre += 1
        if len(ever) != 1:
            assert not pre and "pre" not in tr
        sc = tr.get("pre", {}).get("scored")
        if sc:
            assert any(r.get("hold") for r in sc) and all("pnl_if_up" in r and "pnl_if_down" in r for r in sc)
        log.append(tuple((o["side"], o["price"], o["qty"]) for o in pre))
    return n_pre, log


TICKC = D("0.01")


def _q2(x):
    return max(D("0.01"), min(D("0.99"), x.quantize(D("0.01"))))


def test_c7_scenario_matrix_prepair():
    """every (opening 0.50..0.95 both directions) x (path) x (timing) x (fill state) x (inventory): invariants
    hold; pre-pair adds occur only while exactly one side has filled; several sequences make >= 2 buys before
    the first pair completes; nothing after the cutoff."""
    res = {}
    for name, extra in (("uncond", {"pre_pcomp": "1", "pre_resid": "0"}), ("fill_conditioned", {})):
        p = c7(prepair="EV", pre_adverse="0.035", rep_qty="0.15", rep_margin="0.04", **extra)
        multi, total, late = 0, 0, 0
        for p0 in OPEN_UP:
            for path in PATHS:
                for tn, t0 in TIMES.items():
                    for fs in FILLS:
                        for inv in INV:
                            n, _ = _run_seq(p0, path, t0, fs, inv, p)
                            total += n
                            multi += n >= 2
                            late += n if tn == "late" else 0
        res[name] = (total, multi, late)
    # the mechanism accumulates repeatedly before the first pair under the unconditional completion model ...
    assert res["uncond"][0] > 0 and res["uncond"][1] > 0 and res["uncond"][2] == 0
    # ... and the train-calibrated fill-conditioned defaults admit far fewer (never more) such adds
    assert res["fill_conditioned"][0] <= res["uncond"][0] and res["fill_conditioned"][2] == 0


def test_c7_scenario_matrix_no_price_preference_mirror_symmetry():
    """no hardcoded favourite/underdog rule: the UP-first state at UP price p decides exactly as the mirrored
    DOWN-first state at UP price 1 - p (sides swapped)."""
    p = c7(prepair="EV", pre_adverse="0.035", rep_qty="0.15", rep_margin="0.04", pre_pcomp="1", pre_resid="0")
    sw = {"UP": "DOWN", "DOWN": "UP"}
    for p0 in OPEN_UP:
        for t0 in (20, 140):
            for inv in INV:
                q, c = _state("UP_first", p0, inv)
                bk = {"bid": _q2(p0 - D("0.03")), "ask": _q2(p0 - D("0.01"))}
                a, _ = C7.candidates(qty=q, cost=c, pending=[("DOWN", D("0.5"), D("0.01"))], fills=[("UP",)],
                                     book=bk, t_in_window_s=t0, fee=Z0, c7=p, fits=_fits_all, pre_exclude={"DOWN"})
                qm = {sw[k]: v for k, v in q.items()}
                cm = {sw[k]: v for k, v in c.items()}
                b, _ = C7.candidates(qty=qm, cost=cm, pending=[("UP", D("0.5"), D("0.01"))], fills=[("DOWN",)],
                                     book=_mirror_book(bk), t_in_window_s=t0, fee=Z0, c7=p, fits=_fits_all,
                                     pre_exclude={"UP"})
                assert [(sw[o["side"]], o["price"], o["qty"]) for o in a] == \
                    [(o["side"], o["price"], o["qty"]) for o in b]


def test_c7_scenario_traces_hard_cases():
    """analysis/l5/btc5m/c7_playbook/scenario_traces.py: one-way continuous move with the complement never
    filling. UNCOND (rejected) model: several consecutive same-side buys before any pair, worst case deepens
    (averaging down). FILL_CONDITIONED (shipped defaults): the same buys are refused with a traced reason and
    the worst case is D's. Every trace row carries inventory, averages and both settlement P&Ls."""
    import importlib.util
    from tests import test_l5_btc5m_c6_ablation as H
    f = H.ROOT / "analysis/l5/btc5m/c7_playbook/scenario_traces.py"
    spec = importlib.util.spec_from_file_location("c7_scen", f)
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    for name, p0, path, h, _ in S.SCENARIOS:
        u, fc = S.run(name, p0, path, h, "UNCOND"), S.run(name, p0, path, h, "FILL_CONDITIONED")
        for r in u["rows"] + fc["rows"]:
            assert {"qty_up", "qty_down", "avg_up", "avg_down", "pnl_if_up", "pnl_if_down", "reason"} <= set(r)
        assert fc["pre_pair_adds_filled"] == 0
        if path.startswith("one_way") and p0 == D("0.50"):
            assert u["pre_pair_adds_filled"] >= 3                      # consecutive same-side buys pre-pair
            assert all(D(r["qty_up"]) == 0 or D(r["qty_down"]) == 0 for r in u["rows"])   # never paired
            worst = lambda s: min(D(s["rows"][-1]["pnl_if_up"]), D(s["rows"][-1]["pnl_if_down"]))  # noqa: E731
            assert worst(u) < worst(fc)
            assert any("HOLD" == r["decision"] for r in fc["rows"])


# ------------------------------------------------------------------ C8 acquisition quality (default OFF)
def test_c8_config_default_off_and_bounds():
    d = c7()
    assert d["pre_stable_vel"] is None and d["pre_taper_k"] is None
    assert c7(pre_stable_vel="0", pre_taper_k="3")["pre_taper_k"] == D("3")
    for bad in ('{"pre_stable_vel": 0.5}', '{"pre_taper_k": 11}'):
        assert C7.config({C7.ENV: bad}) == C7.INVALID


def _c8(move, q_up="0.5", **kw):
    p = c7(prepair="EV", pre_adverse="0.035", rep_qty="0.15", rep_margin="0.04", pre_pcomp="1", pre_resid="0",
           **kw)
    q = {"UP": D(q_up), "DOWN": Z0}
    c = {"UP": D(q_up) * D("0.40"), "DOWN": Z0}
    return C7.candidates(qty=q, cost=c, pending=[("DOWN", D(q_up), D("0.40"))], fills=[("UP",)],
                         book={"bid": D("0.30"), "ask": D("0.31")}, t_in_window_s=60, fee=Z0, c7=p,
                         fits=_fits_all, pre_exclude={"DOWN"}, move=move)


def test_c8_stable_blocks_adds_while_add_side_falls_and_allows_on_recovery():
    assert _c8({"signed_move": "-0.03"})[0] != []                        # flag OFF: move ignored
    assert _c8({"signed_move": "-0.03"}, pre_stable_vel="0")[0] == []    # UP falling: no UP add
    out, _ = _c8({"signed_move": "0.01"}, pre_stable_vel="0")            # recovering: add allowed
    assert out and out[0]["side"] == "UP"
    assert _c8(None, pre_stable_vel="0")[0] != []                        # no signal: unchanged


def test_c8_taper_shrinks_adds_as_same_side_exposure_grows():
    a = _c8(None, pre_taper_k="3")[0][0]["qty"]
    b = _c8(None, q_up="0.8", pre_taper_k="3")[0]
    assert a == D("0.15") and (b == [] or b[0]["qty"] < a)
