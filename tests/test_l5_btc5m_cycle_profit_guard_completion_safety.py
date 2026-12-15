"""COMPLETION IS NEVER BLOCKED by the LATE-CYCLE PROFIT GUARD (owner requirement; SIMULATED, mechanism only).

Stopping new cycles must never prevent an economically beneficial completion of existing inventory: maker
completion, completion rungs, the light side, the opening recovery and the approved cycle-taker fallback.

How it is checked. Each scenario of the e2e acceptance harness (tests/l5_btc5m_e2e_acceptance_harness.py,
(a)-(h)) plus the two re-price scenarios of this branch (e1: the (e) leg fills before the cutoff; e2: it fills
in the race with the re-price cancel) is run as a trajectory on the release arm ON (guard OFF) and on ON + guard in every mode
(SINGLE_LEG, LATE, BOTH, ADAPTIVE) at every cutoff (LATE_S 60/90/120/150 for LATE and BOTH; SINGLE_LEG and
ADAPTIVE do not read LATE_S, which `test_cutoff_is_inert_outside_late_and_both` pins). On EVERY step of every trajectory the
maker-hybrid proposal (`Btc5mExecutor._mh_propose`) is evaluated again on the identical state with the guard OFF
and with the most refusing setting of each test (SINGLE_LEG RETAIN 1, LATE LATE_S 300, ADAPTIVE P = 0; BOTH
refuses exactly when one of the first two does), and:

  * a state with unmatched filled inventory (either side >= 0.01 more than the other) emits EXACTLY the same
    wanted set (kinds, sides, prices, quantities, order) as the guard OFF -- completion rungs, light-side bids,
    ladder-down adds, kept opening legs, recovery-filtered sets;
  * on any state, every leg that is not MH_INIT is the same, in the same order, as with the guard OFF;
  * the guard is only ever consulted on a BALANCED state (it cannot see a completion);
  * the fallback / cycle-taker / init-recovery outcomes of the guarded trajectory equal the OFF trajectory's on
    every step up to the first guard refusal, and no guard refusal is ever attached to a `_place` call.

The re-evaluation is a pure read (asserted: the OFF trajectory with the re-evaluation equals the plain OFF run).
Offline; nothing here is a fill or P&L."""
from __future__ import annotations

import json
import os
import re
from decimal import Decimal as D

import pytest

from src import l5_btc5m_cycle_profit_guard as CG
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from tests import l5_btc5m_e2e_acceptance_harness as E

UP, DN = "UP", "DOWN"
MIN_Q = D("0.01")
CUTOFFS = ("60", "90", "120", "150")
P_ONE = json.dumps([[0, 1]])
P_ZERO = json.dumps([[0, 0]])


def _cfg(mode, late="90", retain="0", pc=None):
    env = {CG.GUARD_ENV: "ON", CG.MODE_ENV: mode, CG.LATE_ENV: late, CG.RETAIN_ENV: retain}
    if pc is not None:
        env[CG.PCOMPLETE_ENV] = pc
    return env


#: the trajectories: OFF, and every mode at every cutoff. LATE_S is a parameter of LATE and BOTH only:
#: SINGLE_LEG and ADAPTIVE (default table) ignore it, so one trajectory each covers every cutoff (asserted below)
TRAJ = {"OFF": {}, "SINGLE_LEG": _cfg("SINGLE_LEG"), "ADAPTIVE": _cfg("ADAPTIVE")}
for _m in ("LATE", "BOTH"):
    for _c in CUTOFFS:
        TRAJ["%s_%s" % (_m, _c)] = _cfg(_m, _c)
#: every state is ALSO re-evaluated under the most refusing setting of each mode (the guard only ever removes
#: MH_INIT legs, so a completion that survives these survives every less refusing setting) and ADAPTIVE P = 1
GRID = {"SINGLE_LEG_R1": _cfg("SINGLE_LEG", retain="1"), "LATE_300": _cfg("LATE", "300"),
        "ADAPTIVE_P0": _cfg("ADAPTIVE", pc=P_ZERO)}


# ------------------------------------------------------------------ the re-price scenarios (task 2)
def fill_init(side, at_least_t=None):
    """Fill this side's resting, unfilled MH_INIT (the newest one)."""
    def fn(sim):
        best = None
        for oid, i in sim.venue.by_oid.items():
            row = E._row_for(sim, i["client_order_id"])
            if i["side"] == side and row and row.get("mh_kind") == MH.KIND_INIT \
                    and oid not in sim.venue.full and (oid not in sim.venue.retired or sim.venue.lag.get(oid, 0) > 0):
                best = oid
        if best is not None:
            sim.venue.fill(best)
    return fn


def sc_e1():
    """(e1) as (e), but the t=175 s DOWN initiation (0.44) fills at t=177 s: before the t=180 s re-price and
    before any cutoff >= 120 s could refuse the re-priced pair."""
    return dict(path=E.H.ONE_REVERSAL, hooks=[(177, fill_init(DN))])


def sc_e2():
    """(e2) as (e), but the t=175 s DOWN initiation (0.44) FILLS IN THE RACE with the t=180 s re-price cancel:
    the venue fills it just before the cancel reaches it (the cancel then finds a filled order)."""
    st = {"done": False}

    def pace(sim):
        real = sim.venue.cancel

        def cancel(order_id, market_slug=None):
            i = sim.venue.by_oid.get(order_id) or {}
            row = E._row_for(sim, i.get("client_order_id"))
            if not st["done"] and i.get("side") == DN and row and row.get("mh_kind") == MH.KIND_INIT \
                    and order_id not in sim.venue.full:
                st["done"] = True
                sim.venue.fill(order_id)
            return real(order_id, market_slug)
        sim.venue.cancel = cancel
    return dict(path=E.H.ONE_REVERSAL, pace=pace)


SCEN = dict(E.SCENARIOS)
SCEN["e1_leg_fills_before_cutoff"] = sc_e1
SCEN["e2_leg_fills_in_cancel_race"] = sc_e2


# ------------------------------------------------------------------ the shadow re-evaluation
def _legs(want):
    return [(w.get("kind"), w.get("side"), str(w.get("price")), str(w.get("qty"))) for w in want]


def _set_env(mp, env):
    for k in CG.ALL_ENVS:
        mp.delenv(k, raising=False)
    for k, v in env.items():
        mp.setenv(k, v)


def _shadow(mp, own_env, log):
    """Wrap `_mh_propose`: on every call, evaluate it on the same state under GUARD OFF and every GRID
    setting; return the result under the trajectory's own setting."""
    real = X.Btc5mExecutor._mh_propose
    calls = []
    real_g = X.Btc5mExecutor._cycle_profit_guard

    def guard(self, st_, pend, keep, new, f, t, ctr, tr):
        calls.append({"qty": {s: D(str(st_["qty"][s])) for s in (UP, DN)}})
        return real_g(self, st_, pend, keep, new, f, t, ctr, tr)

    def propose(self, market, now, t_in_window_s, st_, pend, mine, lims, f, cfg, dcfg):
        outs = {}
        for name, env in [("__OFF__", {}), ("__OWN__", own_env)] + list(GRID.items()):
            _set_env(mp, env)
            w, _tr = real(self, market, now, t_in_window_s, st_, pend, mine, lims, f, cfg, dcfg)
            outs[name] = _legs(w)
        _set_env(mp, own_env)
        want, tr = real(self, market, now, t_in_window_s, st_, pend, mine, lims, f, cfg, dcfg)
        pl = MH.pair_ledger(self._mh_lots(market))
        unmatched = any(D(str(pl["unmatched"][s]["qty"])) >= MIN_Q for s in (UP, DN))
        qty = {s: D(str(st_["qty"][s])) for s in (UP, DN)}
        log.append({"t": float(t_in_window_s or 0), "unmatched": unmatched or abs(qty[UP] - qty[DN]) >= MIN_Q,
                    "outs": outs, "own": _legs(want)})
        return want, tr
    mp.setattr(X.Btc5mExecutor, "_mh_propose", propose)
    mp.setattr(X.Btc5mExecutor, "_cycle_profit_guard", guard)
    return calls


def _check(log, calls):
    n_unmatched = 0
    for row in log:
        off = row["outs"]["__OFF__"]
        for name, got in row["outs"].items():
            non_init = [g for g in got if g[0] != MH.KIND_INIT]
            assert non_init == [o for o in off if o[0] != MH.KIND_INIT], (row["t"], name, got, off)
            if row["unmatched"]:
                assert got == off, (row["t"], name, got, off)
        if row["unmatched"]:
            n_unmatched += 1
    for c in calls:
        assert abs(c["qty"][UP] - c["qty"][DN]) < MIN_Q, c
    return n_unmatched


#: scenarios that pass through unmatched states on the OFF trajectory (the test insists they are exercised)
MUST_SEE_UNMATCHED = ("b_one_sided_open", "c_partial_open", "d_one_way", "e_reversal", "g_late_completion",
                      "a_quiet_balanced", "f_falling_complement", "h_1425z_cap", "e1_leg_fills_before_cutoff",
                      "e2_leg_fills_in_cancel_race")
OUT = {}


@pytest.mark.parametrize("traj", list(TRAJ))
@pytest.mark.parametrize("name", list(SCEN))
def test_unmatched_states_emit_the_same_completion_orders(tmp_path, monkeypatch, name, traj):
    log: list = []
    calls = _shadow(monkeypatch, TRAJ[traj], log)
    res = E.run(tmp_path, monkeypatch, arm="ON", extra_env=TRAJ[traj], **SCEN[name]())
    n = _check(log, calls)
    if traj == "OFF" and name in MUST_SEE_UNMATCHED:
        assert n > 0, name
    #: no guard refusal ever reaches `_place` (it is plan-level, MH_INIT only)
    for p in res["places"]:
        assert not any("CYCLE_PROFIT_GUARD" in (x or "") for x in p["refused"]), p
    assert not res["resv_violations"]
    OUT.setdefault(name, {})[traj] = {"unmatched_states_checked": n, "states": len(log),
                                      "grid_settings": len(GRID) + 1, "guard_calls": len(calls),
                                      "payoff": res["payoff"]}
    p = os.environ.get("L5_CPG_SAFETY_OUT")
    if p:
        with open(p, "w") as fh:
            json.dump(OUT, fh, indent=1, sort_keys=True)


@pytest.mark.parametrize("traj", [t for t in TRAJ if t != "OFF"])
@pytest.mark.parametrize("name", list(SCEN))
def test_guarded_trajectory_equals_off_until_its_first_refusal(tmp_path, monkeypatch, name, traj):
    """Fallback, cycle-taker and init-recovery outcomes, orders and steps are those of the OFF run on every
    step before the guard's first refusal; after it, every refusal is INIT only."""
    for k in CG.ALL_ENVS:
        monkeypatch.delenv(k, raising=False)
    with monkeypatch.context() as mp:
        off = E.run(tmp_path / "off", mp, arm="ON", **SCEN[name]())
    with monkeypatch.context() as mp:
        on = E.run(tmp_path / "on", mp, arm="ON", extra_env=TRAJ[traj], **SCEN[name]())
    ref = [(p["t"], a, w) for p in on["plans"] for a, w in p["refused"] if str(w).startswith("CYCLE_PROFIT_GUARD")]
    assert all(a == "INIT" for _t, a, _w in ref), ref
    t1 = min([t for t, _a, _w in ref] + [1e9])
    key = ("t", "why", "action", "ct", "fb", "init_recovery")
    assert [{k: p[k] for k in key} for p in off["plans"] if p["t"] < t1] == \
        [{k: p[k] for k in key} for p in on["plans"] if p["t"] < t1]
    assert [s for s in off["steps"] if s["t"] < t1] == [s for s in on["steps"] if s["t"] < t1]
    if not ref:
        assert off["orders"] == on["orders"] and off["payoff"] == on["payoff"]


def test_shadow_reevaluation_is_a_pure_read(tmp_path, monkeypatch):
    for k in CG.ALL_ENVS:
        monkeypatch.delenv(k, raising=False)
    for name in ("e_reversal", "a_quiet_balanced"):
        with monkeypatch.context() as mp:
            a = E.run(tmp_path / ("a" + name), mp, arm="ON", **SCEN[name]())
        with monkeypatch.context() as mp:
            _shadow(mp, {}, [])
            b = E.run(tmp_path / ("b" + name), mp, arm="ON", **SCEN[name]())
        assert a["orders"] == b["orders"] and a["payoff"] == b["payoff"] and a["steps"] == b["steps"]


def test_the_guard_is_wired_only_into_the_cycle_initiation_branch():
    """Structural: the guard module is consulted at exactly one place (the CYCLE branch of `_mh_propose`,
    after `MH.cycle_plan`, only when the plan holds MH_INIT legs); the fallback, cycle-taker, init-recovery,
    light-side and `_place` paths never reference it."""
    src = open(X.__file__).read()
    def span(fn):
        i = src.index("def %s(" % fn)
        return i, src.index("\ndef " if fn == "_CYG" else "\n    def ", i + 10)
    outside = [m.start() for m in re.finditer(r"_CYG\(\)", src)
               if not any(a <= m.start() < b for a, b in (span("_CYG"), span("_cycle_profit_guard")))]
    p0, p1 = span("_mh_propose")
    assert len(outside) == 1 and p0 <= outside[0] < p1, outside
    body = src[src.index("    def _mh_propose("):src.index("    def _mh_propose(") + 12000]
    assert body.count("_CYG().on()") == 1
    assert "self._cycle_profit_guard(" in body
    assert "any(w[\"kind\"] == MH.KIND_INIT" in body
    for fn in ("_mh_fallback_step", "_mh_cycle_taker_step", "_place", "_mh_recovery_filter"):
        i = src.index("    def %s(" % fn)
        j = src.index("\n    def ", i + 10)
        assert "_CYG" not in src[i:j] and "cycle_profit_guard" not in src[i:j], fn


@pytest.mark.parametrize("mode", ["SINGLE_LEG", "ADAPTIVE"])
def test_cutoff_is_inert_outside_late_and_both(mode):
    """SINGLE_LEG and ADAPTIVE verdicts do not depend on LATE_S (so one trajectory covers every cutoff)."""
    qty, cost = {UP: D("1.50"), DN: D("1.50")}, {UP: D("0.745"), DN: D("0.705")}
    legs = [(UP, D("0.50"), D("0.52"), D("0")), (DN, D("0.50"), D("0.42"), D("0"))]
    for rem in ("30", "100", "200"):
        got = set()
        for c in CUTOFFS + ("0", "300"):
            v = CG.verdict(qty=qty, cost=cost, pending=[], legs=legs, remaining_s=D(rem),
                           cfg=CG.settings(_cfg(mode, c)))
            got.add((v["ok"], v["reason"]))
        assert len(got) == 1, (mode, rem, got)
