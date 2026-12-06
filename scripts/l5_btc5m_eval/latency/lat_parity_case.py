"""Executor-level parity for the latency flags (copied into a tree's tests/ as test_zz_lat_parity.py by
lat_parity.sh; never committed there). Pattern of completion_gate/exec_parity_case.py.

N simulated windows through the REAL Btc5mExecutor + controller (live straddle lane params) with the scripted test
venue: a random-walk YES book per step, poll/decide/cancel/place, then each live order fills with a seeded
probability. One JSON line per step: sha256 of the canonical (submissions, cancels, full step report), the
submissions, the cancels, refusal reasons and the number of account reads (open_orders/positions/account) made.
env: LATP_OUT (jsonl), LATP_N (windows), LATP_MODE: off | hooks (LOG=YES + latency hook installed) | reuse |
conc (concurrent legs, real thread sender) | reuse_conc.
"""
import datetime as dt
import hashlib
import json
import os
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_execution as T5
from tests.test_l5_btc5m_execution import (   # noqa: F401
    T0, W_1200, W_1205, Rig, armed, authorize_5m, clean_env)
from tests.test_l5_btc5m_one_sided_control import live_params

LANE_ENV = {X.ENTRY_MODE_ENV: "STRADDLE", "L5_BTC5M_STRADDLE_UNIFIED_SIZING": "1",
            "L5_BTC5M_STRADDLE_PAYOFF_SIZING": "ON",
            "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST": "0.96",
            "L5_BTC5M_COMPLETION_PAIR_COST": "0.96",
            "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "0.30",
            "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.10",
            "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": "0.20"}


class CVenue(T5.Venue):
    def __init__(self):
        super().__init__()
        self.acct = 0

    def open_orders(self):
        self.acct += 1
        return super().open_orders()

    def positions(self):
        self.acct += 1
        return super().positions()


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


def test_lat_parity(tmp_path, monkeypatch, armed):
    mode = os.environ.get("LATP_MODE", "off")
    for k, v in LANE_ENV.items():
        monkeypatch.setenv(k, v)
    for k in ("L5_BTC5M_LATENCY_LOG", "L5_BTC5M_WS_WAKE", "L5_BTC5M_PRIVATE_WS", "L5_BTC5M_ACCOUNT_REUSE",
              "L5_BTC5M_CONCURRENT_LEGS"):
        monkeypatch.delenv(k, raising=False)
    if mode == "hooks":
        monkeypatch.setenv("L5_BTC5M_LATENCY_LOG", "YES")
    if "reuse" in mode:
        monkeypatch.setenv("L5_BTC5M_ACCOUNT_REUSE", "YES")
    if "conc" in mode:
        monkeypatch.setenv("L5_BTC5M_CONCURRENT_LEGS", "YES")
    n = int(os.environ.get("LATP_N", "150"))
    out = open(os.environ["LATP_OUT"], "w")
    for w in range(n):
        rng = random.Random(1000 + w)
        d = tmp_path / ("w%d" % w)
        d.mkdir()
        authorize_5m(monkeypatch, d, now_fn=lambda: T0, starts=(W_1200, W_1205))
        monkeypatch.setenv("L5_SHARED_RESERVATION", str(d / "shared_reservation.json"))
        r = Rig(d, venue=CVenue(), params=live_params())
        if mode != "off":
            from src import l5_btc5m_latency as LAT
            if mode == "hooks":
                r.ex.latency_hook = LAT.executor_hook
            if "conc" in mode:
                r.ex.parallel_submit = LAT.parallel_map
                r.ex.limiter_tokens = lambda: 4.0
        r.now = W_1200 + dt.timedelta(seconds=5)
        mid = D(rng.randint(30, 70)) / 100
        for k in range(55):
            t = 5.0 + 5 * k
            mid = min(max(mid + D(rng.choice((-2, -1, -1, 0, 0, 0, 1, 1, 2))) / 100, D("0.04")), D("0.95"))
            spread = D(rng.choice((1, 1, 1, 2))) / 100
            bid, ask = mid - spread / 2, mid + spread / 2
            bid, ask = bid.quantize(D("0.01")), max(ask.quantize(D("0.01")), bid + D("0.01"))
            ns, nc, na = len(r.venue.sent), len(r.venue.cancelled), r.venue.acct
            if mode == "hooks":
                tr = LAT.begin()
            rep = r.step(bid=str(bid), ask=str(ask), t=t, p_up=None)
            if mode == "hooks":
                LAT.end(tr)
            conc = (rep.pop("concurrent_legs", None) or {}).get("sent_together") or 0
            full = canon({"sent": r.venue.sent[ns:], "cancelled": r.venue.cancelled[nc:], "report": rep})
            out.write(canon({"w": w, "k": k, "h": hashlib.sha256(full.encode()).hexdigest(),
                             "sent": [[s["side"], str(s["price"]), str(s["qty"])] for s in r.venue.sent[ns:]],
                             "cancelled": [c[0] for c in r.venue.cancelled[nc:]],
                             "refused": sorted(str(x.get("reason")) for x in rep.get("refused") or ()),
                             "acct_reads": r.venue.acct - na, "sent_together": conc}) + "\n")
            for oid in list(r.venue.by_oid):
                if oid in r.venue.full or oid in r.venue.retired:
                    continue
                if rng.random() < 0.3:
                    r.venue.fill(oid)
            r.tick(5)
    out.close()
