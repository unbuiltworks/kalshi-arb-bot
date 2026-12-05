#!/usr/bin/env python3
"""Maker-bid value conditional on fill, simulated on the proxy print tape.

PRE-SPECIFIED model (no queue information exists, so two fill rules bound it):
  * placement every 30 s at s = 10, 40, ..., 250 for EACH side (UP, DOWN);
    bid b = (side proxy mid - k) rounded DOWN to the cent (PMUS tick),
    k in {0.5c, 1.5c, 2.5c, 5c}; skip if b < 0.02 or b > 0.97.
  * the bid rests 30 s (s+1 .. s+30).
    THROUGH fill: some print traded the side strictly BELOW b (conservative:
      a queue-front order at b would certainly have filled);
    TOUCH fill: some print at <= b (optimistic: assumes queue priority).
    UP bid is hit by bid-side prints (UP price); DOWN bid by ask-side prints
    (DOWN price = 1 - UP price), the complement-matching CLOB convention.
  * value per contract at fill: settle = won - b (maker fee 0, no rebate);
    m30 = side mid 30 s after fill - b; adverse = side mid at fill - side mid
    at placement.
  * value per PLACEMENT = fill_rate * E[settle | fill].
CIs: window-clustered bootstrap. OOS: first vs second half of windows by date.
LABEL: model on another venue's prints (proxy). Not a fill, not P&L.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import EVID, HIST, cluster_boot, md_table  # noqa: E402

KS = (0.005, 0.015, 0.025, 0.05)


def run():
    z = np.load(os.path.join(HIST, "paths.npz"))
    ws, y, mid, amax, bmin, s0 = (z["ws"], z["up_won"], z["mid"].astype(float),
                                   z["amax"].astype(float), z["bmin"].astype(float),
                                   int(z["s0"]))
    rows = []
    for i in range(len(ws)):
        for s in range(10, 260, 30):
            m = mid[i, s - s0]
            if np.isnan(m):
                continue
            for side in ("UP", "DOWN"):
                sm = m if side == "UP" else 1 - m
                won = y[i] if side == "UP" else 1 - y[i]
                seg = slice(s + 1 - s0, s + 31 - s0)
                # side price of the prints that would hit a resting bid on this side
                pr = bmin[i, seg] if side == "UP" else 1 - amax[i, seg]
                for k in KS:
                    b = np.floor((sm - k) * 100 + 1e-6) / 100
                    if b < 0.02 or b > 0.97:
                        continue
                    for rule, hit in (("through", pr < b - 1e-9), ("touch", pr <= b + 1e-9)):
                        hit = np.nan_to_num(hit, nan=0).astype(bool)
                        if not hit.any():
                            rows.append((i, int(ws[i]), s, side, k, rule, sm, b, 0, np.nan,
                                         np.nan, np.nan, won))
                            continue
                        f = s + 1 + int(np.argmax(hit))
                        mf = mid[i, f - s0]
                        mf = mf if side == "UP" else 1 - mf
                        j = min(f + 30, 300) - s0
                        m30 = mid[i, j] if side == "UP" else 1 - mid[i, j]
                        rows.append((i, int(ws[i]), s, side, k, rule, sm, b, 1, f, mf - sm,
                                     m30 - b, won))
    d = pd.DataFrame(rows, columns=["i", "ws", "s", "side", "k", "rule", "side_mid", "b",
                                    "filled", "t_fill", "adverse", "mk30", "won"])
    d["settle"] = d.won - d.b
    d["tb"] = (d.s // 60) * 60
    d["pb"] = pd.cut(d.side_mid, [0, .2, .4, .6, .8, 1.0])
    return d


def summarize(d, by):
    out = []
    for key, g in d.groupby(by, observed=True):
        f = g[g.filled == 1]
        if f.i.nunique() < 20:
            continue
        fr = g.filled.mean()
        st = cluster_boot(f.settle.values, f.i.values)
        pp = cluster_boot((g.filled * g.settle.where(g.filled == 1, 0)).values, g.i.values)
        out.append({"group": str(key), "placements": len(g), "fill_rate": round(fr, 3),
                    "fills": len(f), "windows": f.i.nunique(),
                    "mean_bid": round(f.b.mean(), 3),
                    "edge at place (mid-b)": round((f.side_mid - f.b).mean(), 4),
                    "adverse (mid move to fill)": round(f.adverse.mean(), 4),
                    "mk30": round(np.nanmean(f.mk30), 4),
                    "E[settle|fill] [95%]": "%+.4f [%+.4f,%+.4f]" % st,
                    "per placement [95%]": "%+.4f [%+.4f,%+.4f]" % pp})
    return pd.DataFrame(out)


def main():
    d = run()
    order = np.sort(d.ws.unique())
    cut = order[len(order) // 2]
    d["half"] = np.where(d.ws < cut, "H1", "H2")
    lines = ["# Proxy maker-bid simulation (model on international prints; NOT fills)\n",
             "windows %d, placements %d" % (d.i.nunique(), len(d))]
    for by in (["rule", "k"], ["rule", "k", "half"], ["rule", "k", "tb"],
               ["rule", "k", "pb"]):
        lines.append("\n## by %s\n" % ", ".join(by))
        lines.append(md_table(summarize(d, by)))
    txt = "\n".join(lines)
    os.makedirs(EVID, exist_ok=True)
    open(os.path.join(EVID, "maker_sim_proxy.md"), "w").write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
