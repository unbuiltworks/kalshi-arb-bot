#!/usr/bin/env python3
"""S5: does the markout of RN1's FIRST imbalance-increasing maker fill in a market predict the value of
its LATER imbalance-increasing maker fills there? (OBSERVED; a "stop adding after an adverse first fill"
rule would be ex ante at the time of each later fill.)

Input: the per-fill CSV of rn1_markouts.py. For each sampled market with a first IMB_UP maker fill
that has a 300 s markout, the later IMB_UP maker parts placed more than 300 s after it are valued
(settled c/share and their own 300 s markout). Markets are split by the sign of the first fill's
mo300 (adverse: <= -1c; favourable: >= +1c; else flat). Control: the same split with the first-fill
signal permuted among markets of the same family x half (keeps the market mix). 90% CI: stratified
market bootstrap with the sample weights.

usage: rn1_first_fill_signal.py <rn1_maker_fills.csv.gz> <out.txt>
"""
import csv
import gzip
import sys
from collections import defaultdict

import numpy as np

UP = {"OPEN", "REOPEN", "EXTEND", "SWITCH_X"}


def main():
    rows = [r for r in csv.DictReader(gzip.open(sys.argv[1], "rt")) if r["label"] in UP]
    by = defaultdict(list)
    for r in rows:
        by[r["cid"]].append(r)
    M = []
    for cid, rr in by.items():
        rr.sort(key=lambda r: int(r["ts"]))
        f0 = rr[0]
        if f0["mo300"] in ("", "nan"):
            continue
        s0 = float(f0["mo300"])
        t0 = int(f0["ts"])
        later = [r for r in rr if int(r["ts"]) > t0 + 300]
        if not later:
            continue
        v = sum(float(r["value"]) for r in later)
        sh = sum(float(r["part_sh"]) for r in later)
        mo = [(float(r["mo300"]), float(r["part_sh"])) for r in later if r["mo300"] not in ("", "nan")]
        M.append({"cid": cid, "w": float(f0["w"]), "stratum": f0["stratum"], "fam": f0["fam"], "half": f0["half"],
                  "sig": s0, "v": v, "sh": sh, "mo_num": sum(a * b for a, b in mo), "mo_den": sum(b for _, b in mo)})
    lines = ["S5. First IMB_UP maker fill's 300 s markout -> value of RN1's later IMB_UP maker fills in the market",
             f"markets with a first-fill markout and later adds: {len(M)}", ""]
    w = np.array([m["w"] for m in M])
    v = np.array([m["v"] for m in M])
    sh = np.array([m["sh"] for m in M])
    mn = np.array([m["mo_num"] for m in M])
    md = np.array([m["mo_den"] for m in M])
    sig = np.array([m["sig"] for m in M])
    half = np.array([m["half"] for m in M], dtype=object)
    strat = np.array([m["stratum"] for m in M], dtype=object)
    grp = np.array([f"{m['fam']}|{m['half']}" for m in M], dtype=object)
    rng = np.random.default_rng(13)
    draws = []
    for _ in range(1000):
        cnt = np.zeros(len(M))
        for s in ("TOP", "MID", "LOW"):
            js = np.where(strat == s)[0]
            if len(js):
                np.add.at(cnt, js[rng.integers(0, len(js), len(js))], 1)
        draws.append(cnt)
    draws = np.array(draws)

    def r(mask, num, den):
        n_, d_ = (w * num)[mask], (w * den)[mask]
        e = 100 * n_.sum() / max(1e-12, d_.sum())
        bs = 100 * (draws[:, mask] @ n_) / np.maximum(1e-12, draws[:, mask] @ d_)
        return e, np.percentile(bs, 5), np.percentile(bs, 95)
    cls = np.where(sig <= -0.01, "adverse", np.where(sig >= 0.01, "favourable", "flat"))
    for k in ("adverse", "flat", "favourable"):
        m = cls == k
        e, lo, hi = r(m, v, sh)
        e2, lo2, hi2 = r(m, mn, md)
        h = [100 * (w * v)[m & (half == x)].sum() / max(1e-12, (w * sh)[m & (half == x)].sum()) for x in ("H1", "H2")]
        lines.append(f"  first fill {k:10s} markets {m.sum():5d}  later adds settled {e:+6.2f} [{lo:+6.2f},{hi:+6.2f}] "
                     f"H1 {h[0]:+6.2f} H2 {h[1]:+6.2f} | later adds mo300 {e2:+6.2f} [{lo2:+6.2f},{hi2:+6.2f}]")
    # difference favourable - adverse, with within-family x half permutation control
    def d_stat(c_):
        a, b = c_ == "favourable", c_ == "adverse"
        return 100 * ((w * v)[a].sum() / (w * sh)[a].sum() - (w * v)[b].sum() / (w * sh)[b].sum())
    dobs = d_stat(cls)
    null = []
    for _ in range(1000):
        c2 = cls.copy()
        for g in np.unique(grp):
            j = np.where(grp == g)[0]
            c2[j] = cls[j][rng.permutation(len(j))]
        null.append(d_stat(c2))
    null = np.array(null)
    p = (np.sum(np.abs(null) >= abs(dobs)) + 1) / 1001
    hh = []
    for x in ("H1", "H2"):
        a, b = (cls == "favourable") & (half == x), (cls == "adverse") & (half == x)
        hh.append(100 * ((w * v)[a].sum() / (w * sh)[a].sum() - (w * v)[b].sum() / (w * sh)[b].sum()))
    lines.append("")
    lines.append(f"  favourable - adverse (later adds, settled): {dobs:+.2f} c; permutation null within family x half "
                 f"[{np.percentile(null,5):+.2f},{np.percentile(null,95):+.2f}] p {p:.3f}; H1 {hh[0]:+.2f} H2 {hh[1]:+.2f}")
    open(sys.argv[2], "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
