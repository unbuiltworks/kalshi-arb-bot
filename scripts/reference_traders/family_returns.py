#!/usr/bin/env python3
"""Per-family return of a trader's markets (net / cost), by half, with cluster bootstrap.

usage: family_returns.py <markets.csv.gz> <out.txt>
"""
import csv
import gzip
import os
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import seqlib as L  # noqa: E402
from favourite_band import fam  # noqa: E402

rows = list(csv.DictReader(gzip.open(sys.argv[1], "rt")))
g = defaultdict(lambda: defaultdict(list))
for r in rows:
    f = fam(r["cat"])
    for h in (r["half"], "ALL"):
        g[f][h].append((float(r["net"]), float(r["cost"]), float(r["matched_pnl"]), float(r["residual_pnl"])))
lines = ["family | markets | cost $ | net $ | return % [95% CI] | H1 % | H2 % | matched $ | residual $"]
for f in sorted(g, key=lambda k: -sum(x[1] for x in g[k]["ALL"])):
    a = np.array(g[f]["ALL"])
    est, lo, hi = L.boot_ratio(a[:, 0], a[:, 1])
    h = {k: (np.array(g[f][k])[:, 0].sum() / np.array(g[f][k])[:, 1].sum() * 100 if g[f][k] else float("nan"))
         for k in ("H1", "H2")}
    lines.append(f"{f} | {len(a):,} | {a[:,1].sum():,.0f} | {a[:,0].sum():+,.0f} | {est*100:+.2f} [{lo*100:+.2f}, {hi*100:+.2f}] | "
                 f"{h['H1']:+.2f} | {h['H2']:+.2f} | {a[:,2].sum():+,.0f} | {a[:,3].sum():+,.0f}")
open(sys.argv[2], "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
