#!/usr/bin/env python3
"""Selection vs execution: RN1's maker fills against OUR live sports fills (14-30 Nov), cell by cell.

OURS (live-settled): the 1,234 FILL rows of pmus-spring-l5-probe (origin/analysis/sports-one-sided-
20261201: fills.json), valued at the venue's public settlementPx (sports_economic_blocker_20261205/
live_public_settlement_px.json). Maker, fee $0. Labelled with seqlib.label_fills (tolerance 0.01
contracts, since our clips are fractional), so OPEN/EXTEND/COMPLETE mean the same as for RN1.
RN1 (OBSERVED, another trader, another venue: Polymarket international): maker parts from
rn1_maker_build.py, MONEYLINE markets only (ours are all moneylines: 1,219 'aec' + 15 'atc').

Decomposition, on imbalance-increasing maker fills (IMB_UP) and on COMPLETE separately:
  cell              = (family, price band)
  RN1_all           = RN1 c/share over all its IMB_UP maker parts (every market type)
  RN1_at_our_mix    = sum over cells of (our contracts share in the cell) x RN1 c/share in the cell
                      (cells without an RN1 counterpart, i.e. table tennis, are dropped from BOTH sides)
  SELECTION gap     = RN1_at_our_mix - RN1_all      (what RN1 would lose by trading our cells)
  EXECUTION gap     = ours - RN1_at_our_mix         (the gap left inside the same cells)
90% CIs: independent cluster bootstraps (our markets; RN1 events), 1000 draws.

usage: rn1_vs_ours.py <rn1_parts.pkl.gz> <fills.json> <settlement.json> <markets.json> <out.txt> [out.json]
"""
import gzip
import json
import os
import pickle
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seqlib as L  # noqa: E402
from rn1_maker_cells import band, derive  # noqa: E402

OURFAM = {}
for k in ("atp", "atpdb", "wta", "wtadb", "itfme", "itfwo", "utr", "atpcq"):
    OURFAM[k] = "tennis"
for k in ("setkameua", "setkamecz", "setkamemd", "setkawoua", "wtt"):
    OURFAM[k] = "table-tennis"
for k in ("cs2", "dota2", "lol", "valorant"):
    OURFAM[k] = "esports"
for k in ("cfb", "nfl"):
    OURFAM[k] = "football"
for k in ("nba", "cbb", "acb", "wnba"):
    OURFAM[k] = "basketball"
OURFAM["nhl"] = "hockey"
for k in ("sea", "engnl", "lal", "ligaf", "epl", "ucl"):
    OURFAM[k] = "soccer/other"
UP = ("OPEN", "REOPEN", "EXTEND", "SWITCH_X")
B = 1000


def our_parts(fills_p, settle_p, markets_p):
    fills = json.load(open(fills_p))
    st = {k: float(v["settlementPx"]) for k, v in json.load(open(settle_p))["markets"].items()}
    tag = {m["slug"]: m["cls"] for m in json.load(open(markets_p))}
    by = defaultdict(list)
    for f in sorted(fills, key=lambda x: x["t"]):
        by[f["slug"]].append(f)
    L.TOL = 0.01
    rows = []
    for slug, fl in by.items():
        S = st[slug]
        recs = [{"tok": f["side"], "px": float(f["px"]), "sh": float(f["qty"]), "fee": 0.0, "taker": False,
                 "t": f["t"]} for f in fl]
        for f, lab, s in L.label_fills(recs):
            pay = S if f["tok"] == "YES" else 1 - S
            rows.append({"slug": slug, "fam": OURFAM.get(slug.split("-")[1], "other"), "band": band(f["px"]),
                         "label": lab, "grp": "UP" if lab in UP else "DOWN", "sh": s, "v": s * (pay - f["px"]),
                         "px": f["px"], "t": f["t"], "side": f["tok"], "phase": tag.get(slug, "untagged"),
                         "half": "H1" if f["t"] < "2026-11-17T23:19" else "H2"})
    L.TOL = 1.0
    return rows


def cell_stats(keys, v, sh, cl):
    """per cell: arrays of per-cluster (v, sh) for bootstrapping."""
    out = {}
    for k in set(keys):
        ii = np.array([i for i, x in enumerate(keys) if x == k])
        u, inv = np.unique(cl[ii], return_inverse=True)
        out[k] = (np.bincount(inv, weights=v[ii]), np.bincount(inv, weights=sh[ii]))
    return out


def main():
    pk, fills_p, settle_p, markets_p, out = sys.argv[1:6]
    with gzip.open(pk, "rb") as fh:
        R = pickle.load(fh)
    c = R["cols"]
    d = derive(c)
    ours = our_parts(fills_p, settle_p, markets_p)
    # tie-out to the blocker report
    tot = sum(r["v"] for r in ours)
    lines = ["Selection vs execution: RN1 maker fills (OBSERVED, Polymarket intl, other trader) against OUR live",
             "sports fills 14-30 Nov (live-settled at public settlementPx). Cents per share/contract. Not P&L of ours",
             "beyond the live fills' settled values.", "",
             f"OURS tie-out: {len(ours)} parts, settled ${tot:+.2f} (blocker report: -$62.34)"]
    for lab in ("OPEN", "EXTEND", "REOPEN", "COMPLETE", "SWITCH_X"):
        rr = [r for r in ours if r["label"] == lab]
        lines.append(f"  {lab:9s} contracts {sum(r['sh'] for r in rr):8.1f} value ${sum(r['v'] for r in rr):+8.2f} "
                     f"c/ct {100*sum(r['v'] for r in rr)/max(1e-9,sum(r['sh'] for r in rr)):+6.2f}")
    lines.append("")
    J = {}
    maker = ~c["taker"]
    ml = d["mtype"] == "moneyline"
    for grp, labs in (("IMB_UP", UP), ("COMPLETE", ("COMPLETE",))):
        rsel = maker & np.isin(c["label"], list(labs))
        rall = rsel.copy()
        rsel = rsel & ml
        o = [r for r in ours if (r["grp"] == ("UP" if grp == "IMB_UP" else "DOWN"))]
        # RN1 cells (moneyline)
        rk = [(d["fam"][i], d["band"][i]) for i in np.where(rsel)[0]]
        ridx = np.where(rsel)[0]
        rcell = cell_stats(rk, c["v"][ridx], c["sh"][ridx], c["event"][ridx])
        ok = [(r["fam"], r["band"]) for r in o]
        ocell = cell_stats(ok, np.array([r["v"] for r in o]), np.array([r["sh"] for r in o]),
                           np.array([r["slug"] for r in o], dtype=object))
        covered = sorted(k for k in ocell if k in rcell and rcell[k][1].sum() > 0)
        lines.append(f"== {grp}: cell table (family x band); RN1 = moneyline maker parts")
        lines.append(f"  {'cell':30s} {'our ct':>8s} {'our mkts':>8s} {'our c':>8s} {'RN1 c':>8s} {'RN1 ev':>7s}  {'gap':>7s}")
        rows = []
        for k in sorted(ocell):
            ov, os_ = ocell[k]
            oc = 100 * ov.sum() / os_.sum()
            if k in rcell:
                rv, rs = rcell[k]
                rc = 100 * rv.sum() / rs.sum()
                ne = len(rv)
            else:
                rc, ne = np.nan, 0
            rows.append({"cell": "|".join(k), "our_ct": float(os_.sum()), "our_mkts": int(len(ov)), "our_c": oc,
                         "rn1_c": rc, "rn1_events": ne})
            lines.append(f"  {'|'.join(k):30s} {os_.sum():8.1f} {len(ov):8d} {oc:+8.2f} {rc:+8.2f} {ne:7d}  "
                         f"{oc - rc:+7.2f}")
        # standardisation with bootstrap
        w = np.array([ocell[k][1].sum() for k in covered])
        w = w / w.sum()

        def point(oc_draw, rc_draw):
            ours_c = sum(oc_draw[k][0].sum() for k in covered) / sum(oc_draw[k][1].sum() for k in covered)
            rmix = sum(wi * rc_draw[k][0].sum() / rc_draw[k][1].sum() for wi, k in zip(w, covered))
            return 100 * ours_c, 100 * rmix
        o_c, r_mix = point(ocell, rcell)
        # RN1 all (all market types) IMB_UP / COMPLETE
        aidx = np.where(rall)[0]
        u, inv = np.unique(c["event"][aidx], return_inverse=True)
        av, ash = np.bincount(inv, weights=c["v"][aidx]), np.bincount(inv, weights=c["sh"][aidx])
        r_all = 100 * av.sum() / ash.sum()
        rng = np.random.default_rng(7)
        # cluster x cell matrices, so a draw resamples whole markets / events across cells
        def mat(keys, v, sh, cl):
            u, inv = np.unique(cl, return_inverse=True)
            ci = {k: j for j, k in enumerate(covered)}
            Mv = np.zeros((len(u), len(covered)))
            Ms = np.zeros((len(u), len(covered)))
            for i, k in enumerate(keys):
                if k in ci:
                    Mv[inv[i], ci[k]] += v[i]
                    Ms[inv[i], ci[k]] += sh[i]
            return Mv, Ms
        oMv, oMs = mat(ok, np.array([r["v"] for r in o]), np.array([r["sh"] for r in o]),
                       np.array([r["slug"] for r in o], dtype=object))
        rMv, rMs = mat(rk, c["v"][ridx], c["sh"][ridx], c["event"][ridx])
        sel_d, exe_d, tot_d, oc_d, rm_d = [], [], [], [], []
        for _ in range(B):
            jo = rng.integers(0, len(oMv), len(oMv))
            jr = rng.integers(0, len(rMv), len(rMv))
            ja = rng.integers(0, len(av), len(av))
            oc_ = 100 * oMv[jo].sum() / oMs[jo].sum()
            rs_v, rs_s = rMv[jr].sum(0), rMs[jr].sum(0)
            rm_ = 100 * float(np.sum(w * rs_v / np.maximum(1e-12, rs_s)))
            ra = 100 * av[ja].sum() / ash[ja].sum()
            sel_d.append(rm_ - ra)
            exe_d.append(oc_ - rm_)
            tot_d.append(oc_ - ra)
            oc_d.append(oc_)
            rm_d.append(rm_)
        q = lambda a: (float(np.percentile(a, 5)), float(np.percentile(a, 95)))  # noqa: E731
        res = {"ours_c": o_c, "ours_ci": q(oc_d), "rn1_at_our_mix": r_mix, "rn1_at_our_mix_ci": q(rm_d),
               "rn1_all": r_all, "selection_gap": r_mix - r_all, "selection_ci": q(sel_d),
               "execution_gap": o_c - r_mix, "execution_ci": q(exe_d), "total_gap": o_c - r_all,
               "total_ci": q(tot_d), "covered_cells": ["|".join(k) for k in covered],
               "our_contracts_covered": float(sum(ocell[k][1].sum() for k in covered)),
               "our_contracts_all": float(sum(v[1].sum() for v in ocell.values())), "rows": rows}
        J[grp] = res
        lines.append("")
        lines.append(f"  covered: {res['our_contracts_covered']:.0f} of {res['our_contracts_all']:.0f} of our contracts "
                     f"(table tennis has no RN1 counterpart)")
        lines.append(f"  OURS (covered cells)        {o_c:+6.2f} c  90% CI [{res['ours_ci'][0]:+.2f}, {res['ours_ci'][1]:+.2f}]")
        lines.append(f"  RN1 all {grp:9s}          {r_all:+6.2f} c")
        lines.append(f"  RN1 at OUR cell mix         {r_mix:+6.2f} c  90% CI [{res['rn1_at_our_mix_ci'][0]:+.2f}, "
                     f"{res['rn1_at_our_mix_ci'][1]:+.2f}]")
        lines.append(f"  SELECTION gap (mix - all)   {r_mix - r_all:+6.2f} c  90% CI [{res['selection_ci'][0]:+.2f}, "
                     f"{res['selection_ci'][1]:+.2f}]")
        lines.append(f"  EXECUTION gap (ours - mix)  {o_c - r_mix:+6.2f} c  90% CI [{res['execution_ci'][0]:+.2f}, "
                     f"{res['execution_ci'][1]:+.2f}]")
        lines.append(f"  TOTAL gap (ours - RN1 all)  {o_c - r_all:+6.2f} c  90% CI [{res['total_ci'][0]:+.2f}, "
                     f"{res['total_ci'][1]:+.2f}]")
        lines.append("")
    # our fills by half and phase (descriptive)
    lines.append("== OURS IMB_UP by half / phase tag / family (descriptive)")
    for key in ("half", "phase", "fam", "band"):
        g = defaultdict(lambda: [0.0, 0.0, set()])
        for r in ours:
            if r["grp"] != "UP":
                continue
            x = g[r[key]]
            x[0] += r["v"]
            x[1] += r["sh"]
            x[2].add(r["slug"])
        for k2 in sorted(g):
            x = g[k2]
            lines.append(f"  {key:6s} {k2:16s} contracts {x[1]:7.1f} mkts {len(x[2]):4d} c/ct {100*x[0]/x[1]:+7.2f}")
    open(out, "w").write("\n".join(lines) + "\n")
    if len(sys.argv) > 6:
        json.dump(J, open(sys.argv[6], "w"), indent=1, default=float)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
