#!/usr/bin/env python3
"""Sports economic blocker: inventory-skewed quoting replay (5 Dec 2026). Research only.

No network, no env reads, no src/ change. Reuses the Phase 3/4 sequential replay
(reward_maker_sim.RSim via guard_transfer.GSim: 218 settled tape markets, conservative
trade-through maker fills, 15 s steps, 1 s place / 5 s cancel latency, a cancel-pending
order can still fill; fills are recorded with the inventory before each fill).

Candidate controller rules (pre-specified family; selection on H1, verdict on H2):
  ODk  OPEN depth: while the position is flat (|YES - NO| < 0.01 contracts, incl. 0/0),
       both bids rest k ticks BELOW the touch instead of at it. Once imbalanced the
       parent rule applies unchanged (completion and extension at the touch).
  OSk  open-spread gate: from a flat position (incl. 0/0) no bid is placed unless the touch
       spread is >= k ticks (hypothesis from the recorder tape, 5 Dec: maker fills at spreads
       >= 3 ticks mark out positive, 1-2 tick spreads negative); once imbalanced the parent
       rule applies unchanged. k in {2, 3}.
  XDk  inventory skew: every bid that would NOT reduce the imbalance (open, re-open,
       extend) rests k ticks below the touch; the completing side stays at the touch.
k in {1, 2}. Nothing else changes (caps, admission e = fair - px - AS >= 0, clip).

Controls (sequential, the PARENT with fills dropped at random; 'drop' = the order is
treated as gone, exactly the guard_transfer placebo), each matched PER HALF:
  EQV  equal volume: every fill dropped with prob p (contracts matched).
  PXM  price matched: drop prob per 10 c fill-price bucket so that the parent's contracts
       per bucket fall to the candidate's (buckets where the candidate has more: 0).
  OPM  open matched: only fills made from a FLAT position are dropped, prob set so the
       contracts filled from flat match the candidate's.
"""
import argparse, collections, math, os, pickle, random, sys
from multiprocessing import Pool
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import floor_policy_sim as F  # noqa: E402
import guard_transfer as GT  # noqa: E402
import keep1_floor_replay as KF  # noqa: E402
import reward_maker_sim as RM  # noqa: E402


def bucket(p):
    return min(9, int(p * 10 + 1e-9))


class OSim(GT.GSim):
    """GSim (no guard) + opening depth / inventory skew + structured placebo drops."""

    def __init__(self, m, policy, prog, seed=None, drop=None):
        parts = policy.split("+")
        self.od = self.xd = self.osw = 0
        for x in parts:
            if x.startswith("OS"):
                self.osw = int(x[2:])
            if x.startswith("OD"):
                self.od = int(x[2:])
            if x.startswith("XD"):
                self.xd = int(x[2:])
        base = "+".join(x for x in parts if not (x[:2] in ("OD", "XD", "OS")))
        super().__init__(m, base, prog, seed=seed, drop_p=0.0)
        self.rpol = policy
        self.drop = drop          # None | ("EQV", p) | ("PXM", {bucket: p}) | ("OPM", p)
        self.dropped = 0.0

    def want(self, i, T):
        out = super().want(i, T)
        if self.osw:
            # OSk: no new exposure from a flat position unless the touch spread is >= k ticks
            flat = abs(self.py - self.pn) < F.QSTEP - 1e-9
            sp = self.m["a"][i] - self.m["b"][i]
            if flat and sp < self.osw * self.m["tick"] - 1e-9:
                if out:
                    self.acc["os_withheld"] += 1
                return {}
            return out
        k_all = self.od or self.xd
        if not k_all:
            return out
        tick = self.m["tick"]
        flat = abs(self.py - self.pn) < F.QSTEP - 1e-9
        for side in list(out):
            ps = self.py if side == "YES" else self.pn
            po = self.pn if side == "YES" else self.py
            reduces = ps < po - 1e-9
            if self.od and not flat:
                continue
            if self.xd and reduces:
                continue
            k = self.od or self.xd
            px, q = out[side][0], out[side][1]
            npx = round(px - k * tick, 6)
            if npx < tick - 1e-9:
                out.pop(side)
                continue
            # caps re-checked at the lower price can only allow more; keep the parent's q
            out[side] = (npx, q) + tuple(out[side][2:])
            self.acc["skewed"] += 1
        return out

    def _drop_now(self, o):
        if self.drop is None:
            return False
        kind, arg = self.drop
        if kind == "EQV":
            p = arg
        elif kind == "PXM":
            p = arg.get(bucket(o["px"]), 0.0)
        else:  # OPM
            p = arg if abs(self.py - self.pn) < F.QSTEP - 1e-9 else 0.0
        if p > 0 and self.rng.random() < p:
            self.dropped += o["q"]
            return True
        return False

    def fill_pass(self, i0, i1):
        m = self.m
        tick = m["tick"]
        t, b, a = m["t"], m["b"], m["a"]
        events = []
        for o in self.orders:
            lo = max(i0, int(np.searchsorted(t, o["live_at"], "left")))
            hi = i1 if o["dead_at"] is None else min(i1, int(np.searchsorted(t, o["dead_at"], "right")))
            if hi <= lo:
                continue
            hit = (a[lo:hi] <= o["px"] - tick + 1e-9) if o["side"] == "YES" else \
                  (b[lo:hi] >= 1 - o["px"] + tick - 1e-9)
            if hit.any():
                events.append((lo + int(np.argmax(hit)), o))
        for idx, o in sorted(events, key=lambda x: (x[0], x[1]["id"])):
            if o not in self.orders:
                continue
            self.orders.remove(o)
            if self._drop_now(o):
                self.log["placebo_dropped"] += 1
                continue
            pyb, pnb = self.py, self.pn
            if o["side"] == "YES":
                self.py += o["q"]; self.cy += o["px"] * o["q"]
            else:
                self.pn += o["q"]; self.cn += o["px"] * o["q"]
            self.fills.append((float(t[idx]), o["side"], o["px"], o["q"], idx, o.get("e", 0.0) + self.AS))
            self.gfills.append(dict(t=float(t[idx]), side=o["side"], px=o["px"], q=o["q"],
                                    py_b=pyb, pn_b=pnb, placed_T=o.get("placed_T"),
                                    mid=float((b[idx] + a[idx]) / 2)))
            self.last[o["side"]] = o["px"]
            self.log["fills"] += 1
            lw = self.locked_w()
            if lw is not None:
                if self.first_lock_t is None:
                    self.first_lock_t = float(t[idx])
                self.peak_w = max(self.peak_w, lw)


_MK = _PG = None


def _init(mk, pg):
    global _MK, _PG
    _MK, _PG = mk, pg


def _job(a):
    slug, pol, seed, drop, tag = a
    s = OSim(_MK[slug], pol, _PG[slug], seed=seed, drop=drop)
    r = s.run()
    keep = {k: r[k] for k in ("pnl", "pair", "resid", "contracts", "cost", "py", "pn")}
    keep["gfills"] = r["gfills"]
    keep["acc"] = r["acc"]
    if seed is not None:
        keep.pop("gfills")
        keep["flat_ct"] = sum(f["q"] for f in r["gfills"] if abs(f["py_b"] - f["pn_b"]) < F.QSTEP - 1e-9)
        keep["bk"] = collections.Counter()
        for f in r["gfills"]:
            keep["bk"][bucket(f["px"])] += f["q"]
    return slug, pol, seed, tag, keep


POLICIES = os.environ.get("IS_POLICIES", "R1,R1+OD1,R1+OD2,R1+XD1,R1+XD2,RC,RC+OD1,RC+OD2,RC+XD1,RC+XD2").split(",")
SEEDS = int(os.environ.get("SIM_SEEDS", "40"))


def flat_ct(r):
    return sum(f["q"] for f in r["gfills"] if abs(f["py_b"] - f["pn_b"]) < F.QSTEP - 1e-9)


def bk_ct(r):
    c = collections.Counter()
    for f in r["gfills"]:
        c[bucket(f["px"])] += f["q"]
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--rc1", required=True)
    ap.add_argument("--os", dest="osdir", required=True)
    ap.add_argument("--p3", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--procs", type=int, default=4)
    A = ap.parse_args()
    mk = RM.load(A.repo, A.sev, A.rc1, A.osdir)
    pg = RM.programmes(os.path.join(A.p3, "market_join.csv"), os.path.join(A.p3, "catalogue_index.json"))
    slugs = sorted(s for s in mk if s in pg)
    cut = float(np.median([mk[s]["t"][0] for s in slugs]))
    half = {s: "H1" if mk[s]["t"][0] < cut else "H2" for s in slugs}
    print("markets", len(slugs), "split", F._utc(cut), flush=True)
    jobs = [(s, p, None, None, None) for s in slugs for p in POLICIES]
    with Pool(A.procs, initializer=_init, initargs=(mk, pg)) as pool:
        res = pool.map(_job, jobs, chunksize=8)
    by = collections.defaultdict(dict)
    for s, p, _sd, _d, r in res:
        by[p][s] = r
    # control plans per candidate and half
    plans = {}
    for p in POLICIES:
        par = p.split("+")[0]
        if p == par:
            continue
        for h in ("H1", "H2"):
            S = [s for s in slugs if half[s] == h]
            cp = sum(by[par][s]["contracts"] for s in S)
            cx = sum(by[p][s]["contracts"] for s in S)
            eq = max(0.0, min(0.99, 1 - cx / cp)) if cp > 0 else 0.0
            bp, bx = collections.Counter(), collections.Counter()
            for s in S:
                bp.update(bk_ct(by[par][s])); bx.update(bk_ct(by[p][s]))
            pxm = {k: max(0.0, min(0.99, 1 - bx[k] / bp[k])) for k in bp if bp[k] > 0}
            fp = sum(flat_ct(by[par][s]) for s in S)
            fx = sum(flat_ct(by[p][s]) for s in S)
            opm = max(0.0, min(0.99, 1 - fx / fp)) if fp > 0 else 0.0
            plans[(p, h)] = {"EQV": eq, "PXM": pxm, "OPM": opm}
    print("plans", {k: (round(v["EQV"], 3), round(v["OPM"], 3)) for k, v in plans.items()}, flush=True)
    jobs = []
    for (p, h), pl in plans.items():
        par = p.split("+")[0]
        S = [s for s in slugs if half[s] == h]
        for kind in ("EQV", "PXM", "OPM"):
            arg = pl[kind]
            for sd in range(SEEDS):
                for s in S:
                    jobs.append((s, par, sd, (kind, arg), (p, h, kind)))
    with Pool(A.procs, initializer=_init, initargs=(mk, pg)) as pool:
        pres = pool.map(_job, jobs, chunksize=32)
    pby = collections.defaultdict(lambda: collections.defaultdict(dict))
    for s, par, sd, tag, r in pres:
        pby[tag][sd][s] = r
    meta = {s: dict(half=half[s], settle=mk[s]["settle"], sport=mk[s]["sport"],
                    league=pg[s]["league"]) for s in slugs}
    os.makedirs(A.out, exist_ok=True)
    pickle.dump(dict(by={p: dict(v) for p, v in by.items()},
                     pby={k: {sd: dict(v2) for sd, v2 in v.items()} for k, v in pby.items()},
                     plans=plans, meta=meta, seeds=SEEDS, cut=cut),
                open(os.path.join(A.out, "is_runs.pkl"), "wb"))
    print("saved", flush=True)


if __name__ == "__main__":
    main()
