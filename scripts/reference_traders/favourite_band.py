#!/usr/bin/env python3
"""RN1 buys of the favourite (price >= 0.80): is the positive settled value robust?

Breaks RN1's fills priced >= 0.80 down by role, price band, half, sport family and
phase, with a cluster bootstrap over markets, the count of markets where the bought side
lost, and a leave-one-family-out check. Contrast row: all of RN1's fills priced < 0.80.

usage: favourite_band.py <data_dir> <out.txt>
"""
import os
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as A  # noqa: E402
import seqlib as L  # noqa: E402

FAM = {"atp": "tennis", "wta": "tennis", "cs2": "esports", "lol": "esports", "val": "esports", "dota2": "esports",
       "nba": "basketball", "cbb": "basketball", "wnba": "basketball", "nfl": "football", "cfb": "football",
       "nhl": "hockey", "mlb": "baseball"}


def fam(cat):
    return FAM.get(cat, "soccer/other")


def main():
    data_dir, out = sys.argv[1], sys.argv[2]
    fills, markets, cash, inc, meta = A.load_activity_trader(
        os.path.join(data_dir, "rn1_activity_20261022_20261121.jsonl.gz"),
        os.path.join(data_dir, "rn1_gamma.jsonl.gz"), "rn1")
    for fl in fills.values():
        fl.sort(key=lambda f: (f["ts"], f["tx"] or ""))
    keep, _ = A.completeness_filter("rn1", fills, markets, meta)
    split = float(np.median([fl[0]["ts"] for fl in keep.values()]))
    rows = []
    for cid, fl in keep.items():
        m = markets[cid]
        for f, lab, s in L.label_fills(fl):
            x = f["ts"] - m["mstart"] if m["mstart"] else None
            ph = "unknown" if x is None else ("pregame" if x < 0 else "ingame<90m" if x < 5400 else "ingame>90m")
            rows.append({"cid": cid, "px": f["px"], "sh": s, "role": "taker" if f["taker"] else "maker",
                         "imb": "UP" if lab in L.IMB_UP else "DOWN", "fam": fam(m["cat"]), "phase": ph,
                         "half": "H1" if fl[0]["ts"] < split else "H2",
                         "v": s * (m["payout"].get(f["tok"], 0) - f["px"]) - f["fee"] * s / f["sh"],
                         "won": m["payout"].get(f["tok"], 0) > 0.5})
    lines = ["RN1 settled value per share (after its taker fee, before rebates), cluster bootstrap over markets.",
             f"split at {A.ts_iso(split)}; 'lost' = markets in the cell where the bought side lost.", ""]

    def tab(sel, keyf, title):
        g = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0]))
        for r in sel:
            k = keyf(r)
            x = g[k][r["cid"]]
            x[0] += r["v"]
            x[1] += r["sh"]
            x[2] = x[2] or (0 if r["won"] else 1)
        lines.append(title)
        lines.append(f"  {'cell':44s} {'mkts':>6s} {'lost':>5s} {'shares':>11s} {'value$':>10s} {'c/sh':>7s} {'95% CI':>17s}")
        for k in sorted(g):
            arr = np.array(list(g[k].values()), float)
            est, lo, hi = L.boot_ratio(arr[:, 0], arr[:, 1])
            lines.append(f"  {str(k):44s} {len(arr):6d} {int(arr[:, 2].sum()):5d} {arr[:, 1].sum():11,.0f} "
                         f"{arr[:, 0].sum():10,.0f} {est*100:+7.2f} [{lo*100:+6.2f},{hi*100:+6.2f}]")
        lines.append("")

    def band(p):
        return ("<0.80" if p < 0.80 else "0.80-0.85" if p < 0.85 else "0.85-0.90" if p < 0.90 else
                "0.90-0.95" if p < 0.95 else "0.95-0.98" if p < 0.98 else "0.98+")
    tab(rows, lambda r: (r["role"], band(r["px"])), "A. role x price band (all fills)")
    fav = [r for r in rows if r["px"] >= 0.80]
    tab(fav, lambda r: (r["role"], r["half"]), "B. price >= 0.80: role x half")
    tab(fav, lambda r: (r["role"], r["imb"]), "C. price >= 0.80: role x inventory effect (UP adds imbalance)")
    tab(fav, lambda r: (r["fam"],), "D. price >= 0.80: sport family")
    tab(fav, lambda r: (r["phase"],), "E. price >= 0.80: phase of the game")
    tab(fav, lambda r: (r["fam"], r["half"]), "F. price >= 0.80: family x half")
    # leave-one-family-out
    lines.append("G. price >= 0.80, leave one family out (all roles)")
    for fo in sorted({r["fam"] for r in fav}):
        sel = [r for r in fav if r["fam"] != fo]
        d = defaultdict(lambda: [0.0, 0.0])
        for r in sel:
            d[r["cid"]][0] += r["v"]
            d[r["cid"]][1] += r["sh"]
        arr = np.array(list(d.values()))
        est, lo, hi = L.boot_ratio(arr[:, 0], arr[:, 1])
        lines.append(f"  without {fo:14s} mkts {len(arr):6d}  {est*100:+.2f} [{lo*100:+.2f},{hi*100:+.2f}]")
    open(out, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
