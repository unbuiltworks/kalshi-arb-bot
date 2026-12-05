#!/usr/bin/env python3
"""VOLUME-CALIBRATED random controls for the open-gate / opening-depth candidates (5 Dec 2026).
Research only, offline.

Why: in the sequential replay a randomly dropped fill is re-quoted on the next step, so a drop
probability p = 1 - cand/parent removes far fewer contracts than the candidate (inventory_skew.py
section B shows the realised control contracts). Here every control is CALIBRATED (bisection on
its single parameter, 6 calibration seeds) so its mean realised contracts per half equal the
candidate's, then run with SEEDS fresh seeds:
  EQVc   every fill dropped with prob p
  PXMc   drop prob lambda * pxm_bucket (the inventory_skew price-matched profile, scaled)
  RGATE  random OPEN gate: at each 15 s step, from a flat position, no bid with prob q
         (same mechanism as the OS gate, random timing)
  RGATEb random OPEN gate in BLOCKS: the gate state is redrawn every B steps (B = the
         candidate's mean gated-run length), matching the persistence of a spread state
"""
import collections, os, pickle, random, sys
from multiprocessing import Pool
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import floor_policy_sim as F  # noqa: E402
import inventory_skew as IS  # noqa: E402
import reward_maker_sim as RM  # noqa: E402


class CSim(IS.OSim):
    def __init__(self, m, policy, prog, seed=None, drop=None, gate=None):
        super().__init__(m, policy, prog, seed=seed, drop=drop)
        self.gate = gate          # None | (q, block_steps)
        self.gstate = False
        self.gstep = 0
        self.grng = random.Random((seed or 0) * 7919 + 17)

    def want(self, i, T):
        if self.gate is not None:
            q, B = self.gate
            if self.gstep % max(1, B) == 0:
                self.gstate = self.grng.random() < q
            self.gstep += 1
            if self.gstate and abs(self.py - self.pn) < F.QSTEP - 1e-9:
                return {}
        out = super().want(i, T)
        if self.osw and abs(self.py - self.pn) < F.QSTEP - 1e-9:
            sp = self.m["a"][i] - self.m["b"][i]
            self.acc["os_gated_step"] += int(sp < self.osw * self.m["tick"] - 1e-9)
            self.acc["os_flat_step"] += 1
        return out


_MK = _PG = None


def _init(mk, pg):
    global _MK, _PG
    _MK, _PG = mk, pg


def _job(a):
    slug, pol, seed, drop, gate = a
    s = CSim(_MK[slug], pol, _PG[slug], seed=seed, drop=drop, gate=gate)
    r = s.run()
    return slug, {k: r[k] for k in ("pnl", "pair", "resid", "contracts", "cost")}, dict(r["acc"]), \
        [(abs(f["py_b"] - f["pn_b"]) < F.QSTEP - 1e-9) for f in r["gfills"]]


def run(pool, slugs, pol, seeds, drop=None, gate=None):
    jobs = [(s, pol, sd, drop, gate) for sd in seeds for s in slugs]
    res = pool.map(_job, jobs, chunksize=16)
    per = collections.defaultdict(dict)
    k = 0
    for sd in seeds:
        for s in slugs:
            per[sd][s] = res[k][1]
            k += 1
    return per, res


def tot(per, key):
    return [sum(r[key] for r in v.values()) for v in per.values()]


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--rc1", required=True)
    ap.add_argument("--os", dest="osdir", required=True)
    ap.add_argument("--p3", required=True)
    ap.add_argument("--isruns", required=True, help="inventory_skew is_runs.pkl with parents + candidates")
    ap.add_argument("--cands", default="RC+OS2,RC+OS3,R1+OS2,R1+OS3")
    ap.add_argument("--seeds", type=int, default=40)
    ap.add_argument("--out", required=True)
    ap.add_argument("--procs", type=int, default=4)
    A = ap.parse_args()
    mk = RM.load(A.repo, A.sev, A.rc1, A.osdir)
    pg = RM.programmes(os.path.join(A.p3, "market_join.csv"), os.path.join(A.p3, "catalogue_index.json"))
    D = pickle.load(open(A.isruns, "rb"))
    by, plans, meta = D["by"], D["plans"], D["meta"]
    slugs = sorted(meta)
    out = {}
    with Pool(A.procs, initializer=_init, initargs=(mk, pg)) as pool:
        for cand in A.cands.split(","):
            par = cand.split("+")[0]
            for h in ("H1", "H2"):
                S = [s for s in slugs if meta[s]["half"] == h]
                target = sum(by[cand][s]["contracts"] for s in S)
                cpnl = sum(by[cand][s]["pnl"] for s in S)
                ppnl = sum(by[par][s]["pnl"] for s in S)
                pct = sum(by[par][s]["contracts"] for s in S)
                # candidate gate statistics (share of flat steps gated, mean gated run)
                g = run(pool, S, cand, [None])[1]
                gated = sum(a.get("os_gated_step", 0) for _, _, a, _ in g)
                flat = sum(a.get("os_flat_step", 0) for _, _, a, _ in g)
                qshare = gated / flat if flat else 0.0
                pxm = plans[(cand, h)]["PXM"]
                row = dict(cand_pnl=cpnl, par_pnl=ppnl, cand_ct=target, par_ct=pct, gate_share=qshare)
                cal_seeds = list(range(1000, 1006))
                for kind in ("EQVc", "PXMc", "RGATE", "RGATEb"):
                    def mk_args(x):
                        if kind == "EQVc":
                            return ("EQV", min(0.99, x)), None
                        if kind == "PXMc":
                            return ("PXM", {b: min(0.99, x * v) for b, v in pxm.items()}), None
                        if kind == "RGATE":
                            return None, (min(1.0, x), 1)
                        return None, (min(1.0, x), 8)
                    lo, hi = 0.0, (1.0 if kind != "PXMc" else 1.0 / max(1e-6, max(pxm.values() or [1e-6])))
                    for _ in range(9):
                        x = (lo + hi) / 2
                        d, gt = mk_args(x)
                        per, _ = run(pool, S, par, cal_seeds, drop=d, gate=gt)
                        ct = float(np.mean(tot(per, "contracts")))
                        if ct > target:
                            lo = x
                        else:
                            hi = x
                    x = (lo + hi) / 2
                    d, gt = mk_args(x)
                    per, _ = run(pool, S, par, list(range(A.seeds)), drop=d, gate=gt)
                    v, c = tot(per, "pnl"), tot(per, "contracts")
                    cost = tot(per, "cost")
                    row[kind] = dict(param=x, pnl_mean=float(np.mean(v)), ct_mean=float(np.mean(c)),
                                     beats=float(np.mean([cpnl > z + 1e-12 for z in v])),
                                     eff_mean=float(np.mean([a / b for a, b in zip(v, cost) if b > 0])),
                                     pnl=v)
                    print(cand, h, kind, "param %.3f ct %.0f/%.0f ctrl %.2f cand %.2f beats %.0f%%" % (
                        x, np.mean(c), target, np.mean(v), cpnl, 100 * row[kind]["beats"]), flush=True)
                out[(cand, h)] = row
    pickle.dump(out, open(A.out, "wb"))


if __name__ == "__main__":
    main()
