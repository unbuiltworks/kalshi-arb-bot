"""Executor-level parity for the completion gate (copied into a tree's tests/ as test_zz_cgate_exec_parity.py by
exec_parity.sh; never committed there).

N simulated windows through the REAL Btc5mExecutor + controller with the test venue: each step a random-walk
YES book, the executor polls/decides/cancels/places, then every live order fills with a seeded probability.
One JSON line per step: sha256 of the canonical (venue submissions, cancels, full step report with the
`completion_gate` key removed), the submissions, and the gate block (kept separately for the invariant checks).
env: CGATE_PARITY_OUT (jsonl path), CGATE_PARITY_N (windows, default 150), CGATE_MODE / CGATE_ARM (gate env,
'-' = unset).
"""
import datetime as dt
import hashlib
import json
import os
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (   # noqa: F401
    T0, W_1200, W_1205, Rig, armed, authorize_5m, clean_env)
from tests.test_l5_btc5m_one_sided_control import live_params

GATE_ENV = "L5_BTC5M_STRADDLE_COMPLETION_GATE"
GATE_ARM_ENV = "L5_BTC5M_STRADDLE_COMPLETION_GATE_ARM"
LANE_ENV = {X.ENTRY_MODE_ENV: "STRADDLE", "L5_BTC5M_STRADDLE_UNIFIED_SIZING": "1",
            "L5_BTC5M_STRADDLE_PAYOFF_SIZING": "ON",
            "L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD": "0.02",
            "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE": "YES",
            "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD": "0.01",
            "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST": "0.96",
            "L5_BTC5M_COMPLETION_PAIR_COST": "0.96",
            "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "0.30",
            "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.10",
            "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": "0.20"}


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


def test_exec_parity(tmp_path, monkeypatch, armed):
    for k, v in LANE_ENV.items():
        monkeypatch.setenv(k, v)
    for k, v in ((GATE_ENV, os.environ.get("CGATE_MODE", "-")), (GATE_ARM_ENV, os.environ.get("CGATE_ARM", "-"))):
        if v == "-":
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    n = int(os.environ.get("CGATE_PARITY_N", "150"))
    out = open(os.environ["CGATE_PARITY_OUT"], "w")
    for w in range(n):
        rng = random.Random(1000 + w)
        d = tmp_path / ("w%d" % w)
        d.mkdir()
        authorize_5m(monkeypatch, d, now_fn=lambda: T0, starts=(W_1200, W_1205))
        monkeypatch.setenv("L5_SHARED_RESERVATION", str(d / "shared_reservation.json"))
        r = Rig(d, params=live_params())
        r.now = W_1200 + dt.timedelta(seconds=5)
        mid = D(rng.randint(30, 70)) / 100
        for k in range(55):
            t = 5.0 + 5 * k
            mid = min(max(mid + D(rng.choice((-2, -1, -1, 0, 0, 0, 1, 1, 2))) / 100, D("0.04")), D("0.95"))
            spread = D(rng.choice((1, 1, 1, 2))) / 100
            bid, ask = mid - spread / 2, mid + spread / 2
            bid, ask = bid.quantize(D("0.01")), max(ask.quantize(D("0.01")), bid + D("0.01"))
            ns, nc = len(r.venue.sent), len(r.venue.cancelled)
            rep = r.step(bid=str(bid), ask=str(ask), t=t, p_up=None)
            g = rep.pop("completion_gate", None)
            full = canon({"sent": r.venue.sent[ns:], "cancelled": r.venue.cancelled[nc:], "report": rep})
            if g is not None:
                g = {k_: g.get(k_) for k_ in ("mode", "arm", "block", "blocked", "unavailable", "model", "error",
                                              "places_baseline", "places_sent", "baseline_ops")} | {
                    "candidates": [{k_: c.get(k_) for k_ in ("side", "price", "qty", "reason", "p", "would",
                                                             "blocked", "kind", "v")} for c in g.get("candidates") or []]}
            out.write(canon({"w": w, "k": k, "h": hashlib.sha256(full.encode()).hexdigest(),
                             "sent": [[s["side"], str(s["price"]), str(s["qty"])] for s in r.venue.sent[ns:]],
                             "gate": g}) + "\n")
            for oid in list(r.venue.by_oid):
                if oid in r.venue.full or oid in r.venue.retired:
                    continue
                if rng.random() < 0.3:
                    r.venue.fill(oid)
            r.tick(5)
    out.close()
