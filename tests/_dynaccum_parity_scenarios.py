"""Parity scenarios for tests/test_l5_btc5m_dynamic_accum.py (not collected
by default; run explicitly in both the baseline tree and this tree). Writes
a {scenario: sha256} map to $DYNACC_PARITY_OUT. Covers the controller
`decide` (with and without the accumulation arm) and the executor/runner
step path (default, and accumulation arm on through the real campaign arm)."""
from __future__ import annotations

import hashlib
import json
import os

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_controller as C
from tests import fixtures_btc5m_accum_golden_gen as G
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, Rig, armed, clean_env)
from tests.test_l5_btc5m_accumulation import (
    _accum_env, _probe_ok, _rig_scenario)
from tests.test_l5_btc5m_meas13_basis_and_parity import FIXTURES, _dec

ON = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True}


def _h(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str)
                          .encode()).hexdigest()


def _clean(x):
    drop = ("client_order_id", "created_at", "claim_sid", "utc", "step_id")
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items() if k not in drop}
    if isinstance(x, list):
        return [_clean(v) for v in x]
    return x


def test_emit(tmp_path, armed, monkeypatch):
    for k in list(os.environ):
        if k in (C.WINWIN_ENV, PROBE.ACCUMULATION_ENV):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    out = {"decide_no_arm": _h(G.run()), "decide_arm_on": _h(G.run(ON))}
    out["decide_meas13_fixtures"] = _h([
        _dec(C, i, b, a, t, **kw) for i, b, a, t, kw in FIXTURES])
    out["executor_default"] = _rig_scenario(tmp_path / "d")
    _accum_env(monkeypatch)
    r = Rig(tmp_path / "acc", ev_waiver_fn=_probe_ok,
            accum_arm_fn=PROBE.accumulation_arm)
    reps = [r.step()]
    for p in ("0.80", "0.85", "0.30", "0.90"):
        for o in list(r.venue.sent):
            try:
                r.venue.fill(o.get("id") if isinstance(o, dict) else o)
            except Exception:                              # noqa: BLE001
                pass
        reps.append(r.tick(5).step(p_up=p))
    out["executor_accum_arm_on"] = _h(_clean(json.loads(json.dumps(
        [reps, r.venue.sent, list(r.ex.orders().values())],
        sort_keys=True, default=str))))
    with open(os.environ["DYNACC_PARITY_OUT"], "w") as f:
        json.dump(out, f, sort_keys=True)
