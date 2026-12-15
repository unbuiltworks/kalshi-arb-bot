"""LATE-CYCLE PROFIT GUARD through the end-to-end acceptance harness (SIMULATED; mechanism only).

Every scenario of tests/l5_btc5m_e2e_acceptance_harness.py -- (a)-(h) and the four (i) pre-send variants -- on
the release arm ON, and on ON + L5_BTC5M_CYCLE_PROFIT_GUARD=ON in each mode (SINGLE_LEG, LATE, BOTH; RETAIN 0,
LATE_S 90 defaults). Per run it records completed cycles, the final payoff vector (net of fees, as the harness
computes it), the filled-inventory floor high-water mark and the final floor, total filled quantity, and every
guard refusal. Written to $L5_CPG_OUT (JSON) when set; analysis/l5/btc5m/late_cycle_guard/render.py renders it.

Invariants asserted on every guarded run: the guard only ever refuses MH_INIT (cycle initiation), never a
completion or a light-side order; the harness's release-arm invariants (no early reservation release, R1) hold.
No economic edge is asserted or implied."""
from __future__ import annotations

import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_cycle_profit_guard as CG
from tests import l5_btc5m_e2e_acceptance_harness as E
from tests import test_l5_btc5m_e2e_acceptance as A
from tests import test_l5_btc5m_predecision_account_read as PD

UP, DN = "UP", "DOWN"
GUARD_ARMS = {
    "ON": {},
    "ON+G_SINGLE_LEG": {CG.GUARD_ENV: "ON", CG.MODE_ENV: "SINGLE_LEG"},
    "ON+G_LATE": {CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE"},
    "ON+G_BOTH": {CG.GUARD_ENV: "ON", CG.MODE_ENV: "BOTH"},
    #: LATE_S sensitivity (owner's choice of threshold; 90 is the default)
    "ON+G_LATE_120": {CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE", CG.LATE_ENV: "120"},
    "ON+G_LATE_150": {CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE", CG.LATE_ENV: "150"},
}
PDA_CASES = [("i_presend_pda_off_gap", False, 1.0), ("i_presend_pda_on_gap", True, 1.0),
             ("i_presend_pda_off_before", False, 0.0), ("i_presend_pda_on_before", True, 0.0)]
RESULTS: dict = {}


def _recorder(floors, inner=None):
    """A harness `pace` hook: after every step, the filled-inventory floor min(qty_s - total cost)."""
    def pace(sim):
        if inner is not None:
            inner(sim)
        real = sim.ex.step

        def step(**k):
            rep = real(**k)
            inv = sim.ex.inventory(E.M0)
            tot = D(str(inv[UP]["cost"])) + D(str(inv[DN]["cost"]))
            floors.append({"t": float(k.get("t_in_window_s") or 0),
                           "floor": min(D(str(inv[s]["qty"])) - tot for s in (UP, DN)),
                           "filled": D(str(inv[UP]["qty"])) + D(str(inv[DN]["qty"]))})
            return rep
        sim.ex.step = step
    return pace


def _metrics(res, floors):
    done = [c for c in res["cycles"] if c["status"] == "COMPLETED"]
    pay = {s: D(res["payoff"][s]) for s in (UP, DN)}
    hw = max([f["floor"] for f in floors] + [D(0)])
    hw_t = next((f["t"] for f in floors if f["floor"] == hw), None) if hw > 0 else None
    refusals = []
    for p in res["plans"]:
        for act, why in p["refused"]:
            if why and str(why).startswith("CYCLE_PROFIT_GUARD"):
                refusals.append({"t": p["t"], "action": act, "why": why})
    inv = res["inventory"]
    qu, qd = D(inv[UP]["qty"]), D(inv[DN]["qty"])
    return {"completed_cycles": len(done), "cycles": res["cycles"],
            "payoff": {s: str(pay[s]) for s in (UP, DN)}, "final_floor": str(min(pay.values())),
            "floor_high_water": str(hw), "floor_high_water_t": hw_t,
            "filled_qty": str(qu + qd), "matched_qty": str(min(qu, qd)), "inventory": inv,
            "fees_usd": res["fees_usd"], "guard_refusals": refusals,
            "sends": len([o for o in res["orders"] if o["sent"]])}


def _assert_guard_invariants(arm, res, m):
    if arm == "ON":
        assert not m["guard_refusals"]
    for r in m["guard_refusals"]:
        assert r["action"] == "INIT", r
    #: a guarded run never refuses a completion at _place for the guard (it is plan-level, MH_INIT only)
    for p in res["places"]:
        assert not any("CYCLE_PROFIT_GUARD" in (x or "") for x in p["refused"]), p
    assert not res["resv_violations"]
    assert not res["resv_unset"]


def _dump():
    p = os.environ.get("L5_CPG_OUT")
    if p:
        with open(p, "w") as fh:
            json.dump(RESULTS, fh, default=str, sort_keys=True, indent=1)


def _guard_env(mp, arm):
    for k in CG.ALL_ENVS:
        mp.delenv(k, raising=False)
    return dict(GUARD_ARMS[arm])


@pytest.mark.parametrize("arm", list(GUARD_ARMS))
@pytest.mark.parametrize("name", list(E.SCENARIOS))
def test_scenario(tmp_path, monkeypatch, name, arm):
    env = _guard_env(monkeypatch, arm)
    spec = E.SCENARIOS[name]()
    floors: list = []
    res = E.run(tmp_path, monkeypatch, arm="ON", extra_env=env, pace=_recorder(floors), **spec)
    res["verdicts"] = E.check(res)
    m = _metrics(res, floors)
    m["verdicts"] = {k: v["verdict"] for k, v in res["verdicts"].items()}
    RESULTS.setdefault(name, {})[arm] = m
    _dump()
    _assert_guard_invariants(arm, res, m)
    assert res["verdicts"]["R1"]["verdict"] == "PASS"


@pytest.mark.parametrize("arm", list(GUARD_ARMS))
@pytest.mark.parametrize("name,pda,jump_s", PDA_CASES)
def test_presend_variants(tmp_path, monkeypatch, name, pda, jump_s, arm):
    env = _guard_env(monkeypatch, arm)
    from src.l5_pmus_transport import RateLimiter
    path = PD.Jump(PD.W1405, jump_s)

    def inner(sim):
        PD._pace(sim, RateLimiter(rps=1.5, burst=4.0, now_fn=sim.clock, sleep_fn=sim.clock.sleep))
        sim.reads = []
        real = sim.ex.step

        def step(**k):
            if path.t_dec is None:
                path.t_dec = sim.clock() - E.F.T0.timestamp()
            return real(**k)
        sim.ex.step = step
    floors: list = []
    drop = () if pda else ("L5_BTC5M_PREDECISION_ACCOUNT_READ",)
    res = E.run(tmp_path, monkeypatch, path=path, arm="ON", pace=_recorder(floors, inner), extra_env=env,
                drop_env=drop)
    res["verdicts"] = E.check(res, book_at_open={"bid": PD.W1405[0][0], "ask": PD.W1405[0][1]})
    m = _metrics(res, floors)
    m["verdicts"] = {k: v["verdict"] for k, v in res["verdicts"].items()}
    RESULTS.setdefault(name, {})[arm] = m
    _dump()
    _assert_guard_invariants(arm, res, m)


def test_release_arm_matches_the_acceptance_run(tmp_path, monkeypatch):
    """The ON arm here is exactly the acceptance harness's ON arm (the recorder hook only reads)."""
    for k in CG.ALL_ENVS:
        monkeypatch.delenv(k, raising=False)
    spec = E.SCENARIOS["a_quiet_balanced"]()
    with monkeypatch.context() as mp:
        a = E.run(tmp_path / "a", mp, arm="ON", **spec)
    with monkeypatch.context() as mp:
        b = E.run(tmp_path / "b", mp, arm="ON", pace=_recorder([]), **E.SCENARIOS["a_quiet_balanced"]())
    assert a["orders"] == b["orders"] and a["payoff"] == b["payoff"]
    assert A is not None
