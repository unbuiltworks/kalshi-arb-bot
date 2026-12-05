#!/usr/bin/env python3
"""Phase 4: replay of the PATCHED whole-position KEEP=1 floor.

Research only: no network, no env reads. Reuses the Phase 3 replay
(reward_maker_sim.RSim: 218 settled tape markets, conservative trade-through
maker fills, 15 s steps, 1 s place / 5 s cancel latency, cancel-pending
orders can still fill) and adds the engine patch's semantics as floor mode
KP:

  KP  floor = the CURRENT lock w whenever the position is locked with
      w > 0 (src/pmus_l5_payoff.whole_floor, KEEP=1); per side s the sum of
      q*px over EVERY fillable order on s (resting + cancel-pending + the
      new one) must be <= O_other(s) - w; a resting order that no longer
      fits is cancelled (newest first; one live order per side here); a NEW
      order that does not fit is REFUSED, not shrunk (the engine's place()
      backstop refuses).
  LG  (Phase 3) floor = w once w >= 0.01; new orders are SHRUNK to the
      budget.

Policies: R1, R1+LG, R1+KP, RC, RC+LG, RC+KP. Placebo: the parent (R1 / RC)
with random fill drops matched per half on contracts, 20 seeds. Settled
P&L is REPLAY; E / E_cal reward is MODELED (phase3 calibration).
"""
import argparse
import collections
import csv
import json
import math
import os
import sys
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import floor_policy_sim as F  # noqa: E402
import reward_maker_sim as RM  # noqa: E402

POLICIES = ["R1", "R1+LG", "R1+KP", "RC", "RC+LG", "RC+KP"]
PARENT = {"R1+LG": "R1", "R1+KP": "R1", "RC+LG": "RC", "RC+KP": "RC"}


class KSim(RM.RSim):
    def floor(self):
        if self.floor_mode == "KP":
            held = self.held()
            w = self.worst() if held else 0.0
            return w if held and w > 1e-12 else None
        return super().floor()

    def want(self, i, T):
        if self.floor_mode != "KP":
            return super().want(i, T)
        # the unconstrained want, then the whole-position budget: refuse
        # (never shrink) an order that does not fit beside every pending
        # order on its side
        fl = self.floor()
        saved, self.floor_mode = self.floor_mode, None
        try:
            out = super().want(i, T)
        finally:
            self.floor_mode = saved
        if fl is None:
            return out
        pend = [o for o in self.orders if o["dead_at"] is not None]
        oy, on = self.py - self.c(), self.pn - self.c()
        for side in list(out):
            px, q = out[side][0], out[side][1]
            o_other = on if side == "YES" else oy
            spent = sum(o["px"] * o["q"] for o in pend if o["side"] == side)
            if spent + q * px > o_other - fl + 1e-9:
                out.pop(side)
                self.acc["withheld_floor"] += 1
        return out


_MK = _PG = None


def _init(mk, pg):
    global _MK, _PG
    _MK, _PG = mk, pg


def _job(a):
    slug, pol, seed, p = a
    s = KSim(_MK[slug], pol, _PG[slug], seed=seed, drop_p=p)
    r = s.run()
    if s.floor_mode == "KP":
        r["acc"]["floor_at_risk_steps"] = s.acc.get("kp_at_risk", 0)
    return slug, pol, seed, p, r


# KP floor audit: after each fill pass, does the floor hold at every fill
# state of what is still out? (orders placed before the lock, cancel-pending
# orders inside the 5 s latency)
_orig_reward_tick = KSim.reward_tick


def _reward_tick(self, i, T, dtw):
    _orig_reward_tick(self, i, T, dtw)
    if self.floor_mode == "KP":
        fl = self.floor()
        if fl is not None:
            fill = [(o["side"], o["px"], o["q"]) for o in self.orders]
            if len(fill) <= 8 and F.worst_vertices(
                    self.py, self.pn, self.c(), fill) < fl - 1e-9:
                self.acc["kp_at_risk"] += 1


KSim.reward_tick = _reward_tick


def calib(out_dir):
    """phase3 per-league calibration (venue computed / MODELED)."""
    c = collections.defaultdict(lambda: [0.0, 0.0])
    for r in csv.DictReader(open(os.path.join(out_dir, "market_join.csv"))):
        if int(r["bot_orders"]) > 0 and r["eligibility_basis"] in (
                "OBSERVED", "PRIOR_INFERRED", "FAMILY_INFERRED"):
            lg = r["family"].split("-")[1]
            c[lg][0] += float(r["modeled_usd_fit1418"])
            c[lg][1] += float(r["paid_usd"]) + float(r["skipped_usd"]) + \
                float(r["pending_usd"])
    pooled = sum(v[1] for v in c.values()) / sum(v[0] for v in c.values())
    return {k: (v[1] / v[0] if v[0] > 0 else pooled) for k, v in c.items()}, \
        pooled


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--rc1", required=True)
    ap.add_argument("--os", dest="osdir", required=True)
    ap.add_argument("--p3", required=True, help="phase3 dir (join inputs)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--procs", type=int, default=2)
    A = ap.parse_args()
    mk = RM.load(A.repo, A.sev, A.rc1, A.osdir)
    pg = RM.programmes(os.path.join(A.p3, "market_join.csv"),
                       os.path.join(A.p3, "catalogue_index.json"))
    ratio, pooled = calib(A.p3)
    slugs = sorted(s for s in mk if s in pg)
    cut = float(np.median([mk[s]["t"][0] for s in slugs]))
    half = {s: "H1" if mk[s]["t"][0] < cut else "H2" for s in slugs}
    jobs = [(s, p, None, 0.0) for s in slugs for p in POLICIES]
    with Pool(A.procs, initializer=_init, initargs=(mk, pg)) as pool:
        res = pool.map(_job, jobs, chunksize=8)
    by = collections.defaultdict(dict)
    for s, p, _sd, _p, r in res:
        by[p][s] = r
    plan = {}
    for p, par in PARENT.items():
        for h in ("H1", "H2"):
            cp = sum(by[par][s]["contracts"] for s in slugs if half[s] == h)
            cx = sum(by[p][s]["contracts"] for s in slugs if half[s] == h)
            plan[(p, h)] = max(0.0, min(0.99, 1 - cx / cp)) \
                if cp > 0 and cx < cp else 0.0
    pj = sorted({(PARENT[p], round(v, 3)) for (p, h), v in plan.items()
                 if v > 0.005})
    jobs = [(s, par, sd, pr) for par, pr in pj for sd in range(RM.SEEDS)
            for s in slugs]
    with Pool(A.procs, initializer=_init, initargs=(mk, pg)) as pool:
        pres = pool.map(_job, jobs, chunksize=16)
    pby = collections.defaultdict(dict)
    for s, par, sd, pr, r in pres:
        pby[(par, round(pr, 3), sd)][s] = r
    elig = RM.TIERS["INFERRED"]
    groups = {"ALL": slugs, "H1": [s for s in slugs if half[s] == "H1"],
              "H2": [s for s in slugs if half[s] == "H2"]}
    grp = {"tennis": ("atp", "itfwo", "itfme", "daviscup"),
           "esports": ("cs2", "dota2", "valorant")}
    for s in slugs:
        lg = pg[s]["league"]
        g = next((k for k, v in grp.items() if lg in v), lg)
        groups.setdefault(g, []).append(s)
    table = {}
    for g, ss in groups.items():
        table[g] = {}
        for p in POLICIES:
            o = collections.Counter()
            for s in ss:
                r = by[p][s]
                a = r["acc"]
                el = pg[s]["basis"] in elig
                o["contracts"] += r["contracts"]
                o["settled"] += r["pnl"]
                o["pair"] += r["pair"]
                o["resid"] += r["resid"]
                o["locks"] += r["survived"]
                o["guar"] += r["final_w"] if r["survived"] else 0
                o["floor_at_risk_steps"] += a.get("floor_at_risk_steps", 0)
                o["withheld_floor"] += a.get("withheld_floor", 0)
                if el:
                    e = a.get("E_usd", 0.0)
                    o["elig_ch_live"] += a.get("ch_live", 0.0)
                    o["E"] += e
                    o["E_cal"] += e * ratio.get(pg[s]["league"], pooled)
            row = {k: round(v, 4) for k, v in o.items()}
            if p in PARENT:
                par = PARENT[p]
                base = sum(by[par][s]["acc"].get("ch_live", 0.0)
                           for s in ss if pg[s]["basis"] in elig)
                row["elig_ch_kept_vs_parent"] = round(
                    o["elig_ch_live"] / base, 3) if base else None
                hs = {half[s] for s in ss}
                if all(plan[(p, h)] <= 0.005 for h in hs):
                    row["placebo"] = "n/a: trades as many contracts as " + par
                else:
                    vals = []
                    for sd in range(RM.SEEDS):
                        tot = 0.0
                        for s in ss:
                            pr = round(plan[(p, half[s])], 3)
                            rr = by[par][s] if pr <= 0.005 else \
                                pby[(par, pr, sd)][s]
                            tot += rr["pnl"]
                        vals.append(tot)
                    row["placebo"] = {
                        "parent": par,
                        "settled_mean": round(float(np.mean(vals)), 3),
                        "p10_p90": [round(float(np.percentile(vals, 10)), 3),
                                    round(float(np.percentile(vals, 90)), 3)],
                        "share_placebo_ge_policy": round(float(np.mean(
                            [v >= row["settled"] for v in vals])), 2)}
            table[g][p] = row
    os.makedirs(A.out, exist_ok=True)
    json.dump({"policies": POLICIES, "parent": PARENT,
               "split_utc": str(F._utc(cut)), "calibration_pooled": pooled,
               "table": table}, open(os.path.join(A.out, "keep1_floor_replay.json"),
                                     "w"), indent=1,
              default=lambda o: o.item() if hasattr(o, "item") else str(o))
    lines = ["| group | policy | contracts | settled REPLAY $ | eligible live c-h "
             "(kept vs parent) | E_cal MODELED $ | locks / guarantee $ | "
             "floor-at-risk steps | placebo mean, P(pl >= pol) |",
             "|---|---|---|---|---|---|---|---|---|"]
    for g in table:
        for p in POLICIES:
            x = table[g][p]
            pl = x.get("placebo")
            pls = "" if pl is None else (pl if isinstance(pl, str) else
                                         "%+.2f, %.2f" % (pl["settled_mean"],
                                                          pl["share_placebo_ge_policy"]))
            kept = x.get("elig_ch_kept_vs_parent")
            lines.append("| %s | %s | %.1f | %+.2f | %.1f%s | %.3f | %d / %.2f | %d | %s |" % (
                g, p, x.get("contracts", 0), x.get("settled", 0),
                x.get("elig_ch_live", 0),
                "" if kept is None else " (%.0f%%)" % (100 * kept),
                x.get("E_cal", 0), x.get("locks", 0), x.get("guar", 0),
                x.get("floor_at_risk_steps", 0), pls))
    open(os.path.join(A.out, "keep1_floor_replay.md"), "w").write(
        "\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
