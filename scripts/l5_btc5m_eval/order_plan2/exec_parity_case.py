"""Executor-level parity for the order-plan integration (copied into a tree's tests/ as test_zz_oplan_exec_parity.py
by exec_parity.sh; never committed there). Adapted from completion_gate/exec_parity_case.py.

N simulated windows through the REAL Btc5mExecutor + controller with the test venue: each step a random-walk
YES book, the executor polls/decides/cancels/places, then every live order fills with a seeded probability.
One JSON line per step: `h` = sha256 of the canonical (venue submissions, cancels, full step report with the
`action_eval` key removed), `hf` = the same WITH action_eval (full byte parity), `ha` = sha256 of action_eval alone.
env: OPLAN_PARITY_OUT (jsonl path), OPLAN_PARITY_N (windows, default 150), OPLAN_ACTION_EVAL (value of
L5_BTC5M_ACTION_EVAL, '-' = unset).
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

AE_ENV = "L5_BTC5M_ACTION_EVAL"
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
    v = os.environ.get("OPLAN_ACTION_EVAL", "-")
    if v == "-":
        monkeypatch.delenv(AE_ENV, raising=False)
    else:
        monkeypatch.setenv(AE_ENV, v)
    n = int(os.environ.get("OPLAN_PARITY_N", "150"))
    out = open(os.environ["OPLAN_PARITY_OUT"], "w")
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
            sent = {"sent": r.venue.sent[ns:], "cancelled": r.venue.cancelled[nc:]}
            hf = hashlib.sha256(canon(dict(sent, report=rep)).encode()).hexdigest()
            ae = rep.pop("action_eval", None)
            full = canon(dict(sent, report=rep))
            out.write(canon({"w": w, "k": k, "h": hashlib.sha256(full.encode()).hexdigest(), "hf": hf,
                             "ha": None if ae is None else hashlib.sha256(canon(ae).encode()).hexdigest(),
                             "sent": [[s["side"], str(s["price"]), str(s["qty"])] for s in r.venue.sent[ns:]],
                             "ae_best": None if not isinstance(ae, dict) else canon(ae.get("best")),
                             "ae_lock": None if not isinstance(ae, dict) else canon(ae.get("lock_growing")),
                             "ae_why": None if not isinstance(ae, dict) else ae.get("why") or ae.get("error")})
                      + "\n")
            for oid in list(r.venue.by_oid):
                if oid in r.venue.full or oid in r.venue.retired:
                    continue
                if rng.random() < 0.3:
                    r.venue.fill(oid)
            r.tick(5)
    out.close()
