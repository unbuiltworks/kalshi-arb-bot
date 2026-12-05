#!/usr/bin/env python3
"""Pooled hypothesis checks with a date split (first vs second half of windows).

Reads the grid samples written by calibrate.py (samples_<tag>.pkl) and tests
the three hypothesis families on POOLED cells (fewer, larger cells than the
first-hit state grid, so less multiple-testing):
  H1 favourite-longshot: favourite at q in [0.85, 0.96), any t (and by t);
  H2 momentum: side that ROSE >= 10c / >= 20c over the last 30 s / 60 s;
  H3 early favourite: favourite q in [0.80, 0.95) at t < 60 s.
Per cell: residual, taker EV at PMUS ask with 0.095 / 0.11 / zero fee and
+1 tick slip, each with window-clustered 95% CI, for ALL / H1 / H2.
Every grid observation counts (several per window), CI clustered by window.
LABEL: statistical replay on a proxy price path; not fills, not P&L.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from calibrate import ev_cols, side_q_won  # noqa: E402
from common import EVID, HIST, cluster_boot, md_table  # noqa: E402


def cells(d):
    c = {}
    for lo, hi in ((0.85, 0.96), (0.90, 0.96)):
        c["H1 fav q[%.2f,%.2f) all t" % (lo, hi)] = ((d.q >= lo) & (d.q < hi), "fav")
        for t0 in (0, 60, 120, 180, 240):
            c["H1 fav q[%.2f,%.2f) t%d" % (lo, hi, t0)] = (
                (d.q >= lo) & (d.q < hi) & (d.tb == t0), "fav")
    for lb in ("d30", "d60"):
        for thr in (0.10, 0.20):
            c["H2 rose>=%.2f/%s all t" % (thr, lb)] = (d[lb].abs() >= thr, "rose_" + lb)
    c["H3 fav q[0.80,0.95) t<60"] = ((d.q >= .8) & (d.q < .95) & (d.s < 60), "fav")
    return c


def main(tag="intl"):
    d = pd.read_pickle(os.path.join(HIST, "samples_%s.pkl" % tag))
    cut = np.sort(d.ws.unique())[d.ws.nunique() // 2]
    rows = []
    for name, (mask, side) in cells(d).items():
        for part, sel in (("ALL", d.ws > 0), ("H1(first half)", d.ws < cut),
                          ("H2(second half)", d.ws >= cut)):
            g = d[mask & sel]
            if g.i.nunique() < 20:
                continue
            q, w = side_q_won(g, side)
            h = g.h.values
            r = {"cell": name, "part": part, "obs": len(g), "windows": g.i.nunique(),
                 "mean_px": round(float(q.mean()), 4),
                 "resid": "%+.4f [%+.4f,%+.4f]" % cluster_boot(w - q, g.i.values)}
            for lab, kw in (("EV .095", {}), ("EV .11", {"coef": 0.11}),
                            ("EV fee0", {"coef": 0.0}), ("EV .095+1tick", {"slip": 0.01})):
                r[lab] = "%+.4f [%+.4f,%+.4f]" % cluster_boot(ev_cols(w, q, h, **kw),
                                                              g.i.values)
            rows.append(r)
    t = pd.DataFrame(rows)
    txt = ("# Pooled hypothesis cells with date split (%s)\n\n" % tag) + md_table(t)
    open(os.path.join(EVID, "pooled_checks_%s.md" % tag), "w").write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "intl")
