#!/usr/bin/env python3
"""Bonereaper's maker buys of the favourite at 0.90+ (BTC/ETH up/down), by sample and time to expiry.

Question: are his resting bids on a late favourite (heavy side, maker) positive after
selection, and does that hold across samples? Settled value per share, maker fee 0.

usage: late_favourite_maker.py <data_dir> <out.txt>
"""
import os
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as A  # noqa: E402
import seqlib as L  # noqa: E402


def collect(kind, data_dir):
    if kind == "br_nov":
        fills, markets, cash, inc, meta = A.load_activity_trader(
            os.path.join(data_dir, "br_activity_20261117_20261120.jsonl.gz"),
            os.path.join(data_dir, "br_gamma.jsonl.gz"), "br")
    else:
        fills, markets, cash, inc, meta = A.load_br_aug("aug")
        meta["stretches"] = A.stretches([f["ts"] for fl in fills.values() for f in fl])
    for fl in fills.values():
        fl.sort(key=lambda f: (f["ts"], f["tx"] or ""))
    keep, _ = A.completeness_filter(kind, fills, markets, meta)
    out = []
    for cid, fl in keep.items():
        m = markets[cid]
        if kind == "br_aug" and m["sub"] not in ("5m", "15m"):
            continue
        dur = (m["mend"] - m["mstart"]) if m["mstart"] and m["mend"] else None
        for f, lab, s in L.label_fills(fl):
            if f["px"] < 0.90:
                continue
            left = m["mend"] - f["ts"] if m["mend"] else None
            out.append({"cid": cid, "sample": kind, "dur": dur, "left": left, "px": f["px"], "sh": s,
                        "maker": f["taker"] is False, "lab": lab, "imb": "UP" if lab in L.IMB_UP else "DOWN",
                        "v": s * (m["payout"].get(f["tok"], 0) - f["px"]) - f["fee"] * s / f["sh"],
                        "won": m["payout"].get(f["tok"], 0) > 0.5, "half_ts": f["ts"]})
    return out


def table(rows, keyf, title, lines):
    g = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0, 0]))
    for r in rows:
        k = keyf(r)
        if k is None:
            continue
        x = g[k][r["cid"]]
        x[0] += r["v"]
        x[1] += r["sh"]
        x[2] += 1
        x[3] = x[3] or (0 if r["won"] else 1)
    lines.append(title)
    lines.append(f"  {'cell':46s} {'mkts':>5s} {'lost':>5s} {'shares':>10s} {'value$':>9s} {'c/sh':>7s} {'95% CI':>17s}")
    for k in sorted(g):
        arr = np.array(list(g[k].values()), float)
        est, lo, hi = L.boot_ratio(arr[:, 0], arr[:, 1])
        lines.append(f"  {str(k):46s} {len(arr):5d} {int(arr[:, 3].sum()):5d} {arr[:, 1].sum():10,.0f} {arr[:, 0].sum():9,.0f} "
                     f"{est*100:+7.2f} [{lo*100:+6.2f},{hi*100:+6.2f}]")


def main():
    data_dir, out = sys.argv[1], sys.argv[2]
    rows = collect("br_nov", data_dir) + collect("br_aug", data_dir)
    lines = ["Bonereaper buys priced 0.90+ (settled value per share, after fee; cluster bootstrap over markets).",
             "lost = markets in the cell where the bought side lost. Labels by inventory before the fill.", ""]
    def bucket(left):
        if left is None:
            return None
        for b in (30, 60, 120, 180, 300, 900):
            if left <= b:
                return f"<= {b:3d}s left"
        return "> 900s left"
    table(rows, lambda r: (r["sample"], "maker" if r["maker"] else "taker", r["imb"]), "A. by sample, role, imbalance", lines)
    lines.append("")
    table([r for r in rows if r["maker"] and r["imb"] == "UP"],
          lambda r: (r["sample"], f"{int(r['dur']//60)}m" if r["dur"] else "?", bucket(r["left"])),
          "B. MAKER, imbalance-increasing (heavy-side add), by sample, window length, time left", lines)
    lines.append("")
    table([r for r in rows if r["maker"] and r["imb"] == "UP"],
          lambda r: (r["sample"], "0.90-0.95" if r["px"] < 0.95 else ("0.95-0.98" if r["px"] < 0.98 else "0.98+")),
          "C. MAKER, imbalance-increasing, by price", lines)
    lines.append("")
    table([r for r in rows if not r["maker"] and r["imb"] == "UP"],
          lambda r: (r["sample"], f"{int(r['dur']//60)}m" if r["dur"] else "?", bucket(r["left"])),
          "D. TAKER, imbalance-increasing, by sample, window length, time left (contrast)", lines)
    open(out, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
