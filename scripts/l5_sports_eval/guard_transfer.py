#!/usr/bin/env python3
"""BTC5m last-fill guard -> sports transfer, and event-driven whole-floor replay (5 Dec 2026).

Research only: no network, no env reads, no src/ change.

Reuses the Phase 3/4 sports replay (reward_maker_sim.RSim / keep1_floor_replay.KSim: 218 settled tape
markets, conservative trade-through maker fills, 15 s steps, 1 s place / 5 s cancel latency,
cancel-pending orders can still fill) and adds:

  +G0 / +G2  the BTC5m no-averaging-down guard, as a CONTROLLER rule (sequential): a BUY priced below
             (our last fill on that side - tol) may only complete the side's deficit (other side qty -
             this side qty, net of this side's other outstanding (cancel-pending) orders), never extend.
             tol 0 (G0) and 0.02 (G2, sensitivity). A resting order over the budget is cancelled by the
             existing reconcile (step() keeps an order only if it is still wanted at that size).
  +EV        the KP whole-position floor evaluated additionally on EVERY fill event (inside the fill
             pass), not only on the 15 s decision: orders over the per-side budget are cancelled
             newest first at the fill time; the cancel takes the usual 5 s, during which the order
             can still fill.

and, on the identity fill streams of the parents (R1, RC, R1+KP), the BTC5m SUBSET replay
(scripts/l5_btc5m_eval/residual_paths/replay.py) with equal-volume and 10c price-bucket-matched
random controls (200 seeds).
"""
import argparse
import collections
import json
import math
import os
import pickle
import random
import sys
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "l5_btc5m_eval", "residual_paths"))
import floor_policy_sim as F  # noqa: E402
import keep1_floor_replay as KF  # noqa: E402
import reward_maker_sim as RM  # noqa: E402

GTOL = {"G0": 0.0, "G2": 0.02}


class GSim(KF.KSim):
    def __init__(self, m, policy, prog, seed=None, drop_p=0.0):
        parts = policy.split("+")
        g = [x for x in parts if x in GTOL]
        self.gtol = GTOL[g[0]] if g else None
        self.ev = "EV" in parts or "EV5" in parts
        # EV: the fill is seen at the venue fill instant (optimistic bound);
        # EV5: seen 5 s later (the engine learns fills on its next order
        # refresh, PMUS_TWO_SIDED_LOOP_S = 5 s)
        self.ev_seen = 5.0 if "EV5" in parts else 0.0
        base = "+".join(x for x in parts if x not in GTOL and x not in ("EV", "EV5"))
        super().__init__(m, base, prog, seed=seed, drop_p=drop_p)
        self.rpol = policy
        self.last = {"YES": None, "NO": None}
        self.gfills = []

    # -- guard as a controller rule on the wanted orders
    def want(self, i, T):
        out = super().want(i, T)
        if self.gtol is None:
            return out
        pend = [o for o in self.orders if o["dead_at"] is not None]
        for side in list(out):
            L = self.last[side]
            px, q = out[side][0], out[side][1]
            if L is None or px >= L - self.gtol - 1e-9:
                continue
            ps = self.py if side == "YES" else self.pn
            po = self.pn if side == "YES" else self.py
            ahead = sum(o["q"] for o in pend if o["side"] == side)
            budget = max(0.0, po - ps - ahead)
            q2 = math.floor(min(q, budget) / F.QSTEP + 1e-9) * F.QSTEP
            if q2 < F.QSTEP:
                out.pop(side)
                self.acc["guard_withheld"] += 1
            else:
                if q2 < q - 1e-9:
                    self.acc["guard_trimmed"] += 1
                out[side] = (px, round(q2, 2)) + tuple(out[side][2:])
        return out

    def step(self, i, T):
        n0 = len(self.orders)
        super().step(i, T)
        for o in self.orders[n0:]:
            o.setdefault("placed_T", T)
            o.setdefault("last_at_place", self.last[o["side"]])
            o.setdefault("inv_at_place", (self.py, self.pn))

    # -- event-driven whole floor (KP semantics) on each fill
    def _ev_guard(self, tfill):
        fl = self.floor()
        if fl is None:
            return
        oy, on = self.py - self.c(), self.pn - self.c()
        for side in ("YES", "NO"):
            o_other = on if side == "YES" else oy
            fillable = [o for o in self.orders if o["side"] == side and
                        (o["dead_at"] is None or o["dead_at"] > tfill)]
            used = sum(o["px"] * o["q"] for o in fillable)
            if used <= o_other - fl + 1e-9:
                continue
            for o in sorted([o for o in fillable if o["dead_at"] is None],
                            key=lambda o: -o["id"]):
                if used <= o_other - fl + 1e-9:
                    break
                o["dead_at"] = tfill + self.ev_seen + F.CANCEL_LAT_S
                used -= o["px"] * o["q"]
                self.acc["ev_cancels"] += 1
                self.log["cancels"] += 1

    def fill_pass(self, i0, i1):
        m = self.m
        tick = m["tick"]
        t, b, a = m["t"], m["b"], m["a"]
        events = []
        for o in self.orders:
            lo = max(i0, int(np.searchsorted(t, o["live_at"], "left")))
            hi = i1 if o["dead_at"] is None else \
                min(i1, int(np.searchsorted(t, o["dead_at"], "right")))
            if hi <= lo:
                continue
            if o["side"] == "YES":
                hit = a[lo:hi] <= o["px"] - tick + 1e-9
            else:
                hit = b[lo:hi] >= 1 - o["px"] + tick - 1e-9
            if hit.any():
                events.append((lo + int(np.argmax(hit)), o))
        for idx, o in sorted(events, key=lambda x: (x[0], x[1]["id"])):
            if o not in self.orders:
                continue
            if o["dead_at"] is not None and float(t[idx]) > o["dead_at"] + 1e-9:
                continue          # cancelled by an earlier fill event and dead before this hit
            self.orders.remove(o)
            if self.drop_p and self.rng.random() < self.drop_p:
                self.log["placebo_dropped"] += 1
                continue
            wb = self.worst() if self.held() else None
            lockb = self.locked_w()
            pyb, pnb = self.py, self.pn
            if o["side"] == "YES":
                self.py += o["q"]
                self.cy += o["px"] * o["q"]
            else:
                self.pn += o["q"]
                self.cn += o["px"] * o["q"]
            wa = self.worst()
            if lockb is not None and wa < wb - 1e-12:
                k = "placed_locked" if o["placed_locked"] else "placed_before"
                self.floor_lower[k] += 1
                self.floor_lower["usd_" + k.split("_")[1]] += wb - wa
            if lockb is not None:
                self.acc_after_lock += o["q"]
            self.fills.append((float(t[idx]), o["side"], o["px"], o["q"], idx,
                               o.get("e", 0.0) + self.AS))
            self.gfills.append(dict(t=float(t[idx]), side=o["side"], px=o["px"], q=o["q"],
                                    py_b=pyb, pn_b=pnb, last_fill=self.last[o["side"]],
                                    last_place=o.get("last_at_place"),
                                    placed_T=o.get("placed_T"),
                                    inv_place=o.get("inv_at_place")))
            self.last[o["side"]] = o["px"]
            self.log["fills"] += 1
            lw = self.locked_w()
            if lw is not None:
                if self.first_lock_t is None:
                    self.first_lock_t = float(t[idx])
                self.peak_w = max(self.peak_w, lw)
            if self.ev:
                self._ev_guard(float(t[idx]))

    def run(self):
        self.fills = []
        r = super().run()
        r["gfills"] = self.gfills
        return r


_MK = _PG = None


def _init(mk, pg):
    global _MK, _PG
    _MK, _PG = mk, pg


def _job(a):
    slug, pol, seed, p = a
    s = GSim(_MK[slug], pol, _PG[slug], seed=seed, drop_p=p)
    r = s.run()
    r["acc"]["floor_at_risk_steps"] = s.acc.get("kp_at_risk", 0)
    if seed is not None:
        r.pop("gfills")
    return slug, pol, seed, p, r


POLICIES = ["R1", "R1+G0", "R1+G2", "RC", "RC+G0", "RC+G2",
            "R1+KP", "R1+KP+G0", "R1+KP+G2", "R1+KP+EV", "RC+KP", "RC+KP+EV"]
if os.environ.get("GT_POLICIES"):
    POLICIES = os.environ["GT_POLICIES"].split(",")
PARENT = {"R1+G0": "R1", "R1+G2": "R1", "RC+G0": "RC", "RC+G2": "RC",
          "R1+KP+G0": "R1+KP", "R1+KP+G2": "R1+KP", "R1+KP+EV": "R1+KP",
          "RC+KP+EV": "RC+KP", "R1+KP+EV5": "R1+KP", "RC+KP+EV5": "RC+KP"}
PLACEBO_FOR = tuple(p for p in ("R1+G0", "RC+G0", "R1+KP+G0", "R1+KP+EV", "R1+KP+EV5")
                    if p in POLICIES)
SEEDS = int(os.environ.get("SIM_SEEDS", "40"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--rc1", required=True)
    ap.add_argument("--os", dest="osdir", required=True)
    ap.add_argument("--p3", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--procs", type=int, default=3)
    A = ap.parse_args()
    mk = RM.load(A.repo, A.sev, A.rc1, A.osdir)
    pg = RM.programmes(os.path.join(A.p3, "market_join.csv"),
                       os.path.join(A.p3, "catalogue_index.json"))
    ratio, pooled = KF.calib(A.p3)
    slugs = sorted(s for s in mk if s in pg)
    cut = float(np.median([mk[s]["t"][0] for s in slugs]))
    half = {s: "H1" if mk[s]["t"][0] < cut else "H2" for s in slugs}
    print("markets", len(slugs), "split", F._utc(cut), flush=True)
    jobs = [(s, p, None, 0.0) for s in slugs for p in POLICIES]
    with Pool(A.procs, initializer=_init, initargs=(mk, pg)) as pool:
        res = pool.map(_job, jobs, chunksize=8)
    by = collections.defaultdict(dict)
    for s, p, _sd, _p, r in res:
        by[p][s] = r
    plan = {}
    for p in PLACEBO_FOR:
        par = PARENT[p]
        for h in ("H1", "H2"):
            cp = sum(by[par][s]["contracts"] for s in slugs if half[s] == h)
            cx = sum(by[p][s]["contracts"] for s in slugs if half[s] == h)
            plan[(p, h)] = max(0.0, min(0.99, 1 - cx / cp)) if cp > 0 and cx < cp else 0.0
    pj = sorted({(PARENT[p], round(v, 3)) for (p, h), v in plan.items() if v > 0.005})
    print("placebo plans", pj, flush=True)
    jobs = [(s, par, sd, pr) for par, pr in pj for sd in range(SEEDS) for s in slugs]
    with Pool(A.procs, initializer=_init, initargs=(mk, pg)) as pool:
        pres = pool.map(_job, jobs, chunksize=16)
    pby = collections.defaultdict(dict)
    for s, par, sd, pr, r in pres:
        pby[(par, round(pr, 3), sd)][s] = {k: r[k] for k in ("pnl", "contracts")}
    meta = {s: dict(half=half[s], league=pg[s]["league"], basis=pg[s]["basis"],
                    settle=mk[s]["settle"], sport=mk[s]["sport"],
                    cal=ratio.get(pg[s]["league"], pooled)) for s in slugs}
    os.makedirs(A.out, exist_ok=True)
    pickle.dump(dict(by={p: dict(v) for p, v in by.items()}, pby=dict(pby), plan=plan,
                     meta=meta, seeds=SEEDS, cut=cut),
                open(os.path.join(A.out, "sim_runs.pkl"), "wb"))
    print("saved", flush=True)


if __name__ == "__main__":
    main()
