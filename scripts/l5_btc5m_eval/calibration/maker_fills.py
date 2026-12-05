#!/usr/bin/env python3
"""Conditional-on-fill adverse selection of OUR live BTC5m maker fills.

Input: scratchpad/fills131.pkl (1,129 venue-confirmed fills, 130 live PMUS
windows, 2026-11-21 and 2026-12-03..05). Per fill: side, p (fill price),
q (contracts), t (s into window), won (side settled 1), m_place / m_pre /
m_fill / m30 / m60 (that side's PMUS mid at placement / just before fill /
at fill / fill+30 s / fill+60 s), ext / cmp (extension / completion leg).

Markouts are per contract, side-mid minus fill price (positive = good for
the buyer):  mk_fill = m_fill - p, mk30 = m30 - p, mk60 = m60 - p,
mk_settle = won - p. Maker fee assumed 0 and NO rebate counted (none is
source-accounted for our account). LABEL: settled-outcome arithmetic on
real fills, but per-fill markout, not a sequence P&L -- pairs/hedges are
ignored here on purpose (this isolates the price edge of each fill).
CIs: 95% percentile bootstrap resampling whole windows (slug clusters).
"""
from __future__ import annotations

import os
import pickle
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import EVID, SCR, cluster_boot, md_table, taker_fee  # noqa: E402


def load():
    d = pd.DataFrame(pickle.load(open(os.path.join(SCR, "fills131.pkl"), "rb")))
    d["won"] = d["won"].astype(float)
    d["mk_fill"] = d.m_fill - d.p
    d["mk30"] = d.m30 - d.p
    d["mk60"] = d.m60 - d.p
    d["mk_set"] = d.won - d.p
    d["dist"] = (d.m_place - d.p).round(3)
    d["drift"] = (d.m_pre - d.m_place).round(3)
    d["kind"] = np.where(d.cmp, "completion", np.where(d.ext, "extension/open", "other"))
    d["tb"] = pd.cut(d.t, [0, 60, 120, 180, 240, 300], right=False,
                     labels=["0-60", "60-120", "120-180", "180-240", "240-300"])
    d["distb"] = pd.cut(d.dist, [-1, 0.0001, 0.0051, 0.0151, 0.0501, 1],
                        labels=["<=0 (at/above mid)", "0.5c (touch)", "1-1.5c",
                                "2-5c", ">5c"])
    d["driftb"] = pd.cut(d.drift, [-1, -0.0101, 0.0099, 1],
                         labels=["side fell >=1c while resting (deteriorating)",
                                 "|drift|<1c (stable)", "side rose >=1c"])
    d["pb"] = pd.cut(d.p, [0, .2, .4, .6, .8, 1.0])
    return d


def table(d, by, out):
    rows = []
    for key, g in d.groupby(by, observed=True):
        if len(g) < 5:
            continue
        r = {"group": str(key), "fills": len(g), "windows": g.slug.nunique(),
             "mean_p": round(g.p.mean(), 3), "contracts": round(g.q.sum(), 2)}
        for c in ("mk_fill", "mk30", "mk60", "mk_set"):
            pt, lo, hi = cluster_boot(g[c].values, g.slug.values)
            r[c] = "%+.4f [%+.4f,%+.4f]" % (pt, lo, hi)
        pt, lo, hi = cluster_boot(g.mk_set.values, g.slug.values, weights=g.q.values)
        r["mk_set_qw"] = "%+.4f [%+.4f,%+.4f]" % (pt, lo, hi)
        r["settled_usd"] = round(float((g.mk_set * g.q).sum()), 3)
        rows.append(r)
    t = pd.DataFrame(rows)
    out.write("\n### by %s\n\n" % by)
    out.write(md_table(t) + "\n")
    return t


def main():
    d = load()
    os.makedirs(EVID, exist_ok=True)
    with open(os.path.join(EVID, "maker_fills_markout.md"), "w") as out:
        out.write("# Live maker-fill markouts (PMUS BTC5m, %d fills, %d windows)\n\n"
                  % (len(d), d.slug.nunique()))
        out.write("Per-contract markout = side mid (or settlement 0/1) minus fill price. "
                  "95%% CI = window-clustered bootstrap. Maker fee 0, no rebate. "
                  "mk_set_qw = contract-weighted.\n")
        d["all"] = "ALL"
        for by in ("all", "kind", "distb", "tb", "driftb", "pb", "opening_order"):
            table(d, by, out)
        # deterioration within completion vs extension
        out.write("\n### drift x kind\n\n")
        table(d, ["kind", "driftb"], out)
        out.write("\n### distance x time (touch vs deeper)\n\n")
        table(d, ["distb", "tb"], out)
        # what a taker at the same moment would have paid (reference)
        fee = taker_fee(d.m_fill + 0.005)
        out.write("\nreference: buying the same side at ask (m_fill+0.5c) + 0.095 fee at "
                  "the fill moment, settlement markout: %s\n" % (
                      "%+.4f [%+.4f,%+.4f]" % cluster_boot(
                          (d.won - (d.m_fill + 0.005) - fee).values, d.slug.values)))
    d.drop(columns=["all", "oid"], errors="ignore").to_csv(os.path.join(EVID, "maker_fills_rows.csv.gz"),
                                   index=False, compression="gzip")
    print(open(os.path.join(EVID, "maker_fills_markout.md")).read())


if __name__ == "__main__":
    main()
