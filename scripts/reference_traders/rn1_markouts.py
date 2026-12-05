#!/usr/bin/env python3
"""RN1 maker fills against the market's public prints: markouts, spread proxy, depletion, taker clip.

Inputs: rn1_parts.pkl.gz (rn1_maker_build.py) and the print sample of rn1_fetch_market_prints.py
(everyone's taker matches, data-api v2, keyless). Binary markets; prints are mapped to outcome 0:
  taker BUY  outcome 0 at p  -> ask0 = p        taker BUY  outcome 1 at p -> bid0 = 1 - p
  taker SELL outcome 0 at p  -> bid0 = p        taker SELL outcome 1 at p -> ask0 = 1 - p
mid0(t) = mean of the last bid0 and ask0 evidence at or before t, each at most 600 s old (one side if
only one is fresh). Prints sharing RN1's fill transaction are excluded from everything after the fill.

Per RN1 maker fill (outcome k, price px, time t) -- PROXIES, the book itself is NOT observed:
  mo{30,60,300,1800}  mid_k(t+d) - px, only if a non-RN1-tx print falls in (t, t+d]   [markout, not P&L]
  spread_pre          ask_k - bid_k from evidence in the 300 s before t (stale-tolerant proxy)
  at_touch_pre        px >= last bid_k evidence before t (RN1 bid at/above the last traded bid)
  depl60              next bid_k evidence within 60 s (non-RN1 tx): 'SURVIVED' if price >= px, 'DEPLETED' if
                      lower, 'none' if no such print. The tape study's QUEUE/DEPLETE analogue.
  clip_ratio          taker size in RN1's fill transaction (same outcome side) / RN1's fill size
                      (> 1: the taker order also filled other makers or other RN1 levels)
  vol10m, n10m        print $ volume and count in the 10 min before t (ex-ante liquidity)
  mom300              mid_k(t-1) - mid_k(t-300) (ex-ante momentum; negative = RN1 bought into a falling price)

Population estimates use the stratum weights of the sample (TOP 1, MID 11.4, LOW 68.4) and a
stratified market bootstrap (90% CI). Everything is a markout or settled value of ANOTHER trader.

usage: rn1_markouts.py <rn1_parts.pkl.gz> <prints_dir_parent> <out.txt> [out_fills.csv.gz]
"""
import bisect
import csv
import gzip
import json
import os
import pickle
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rn1_maker_cells import derive  # noqa: E402

HOR = (30, 60, 300, 1800)
B = 1000


class Tape:
    def __init__(self, rows):
        self.ts = np.array([r[0] for r in rows], float)
        self.rows = rows
        bt, bp, bx, at, ap, ax = [], [], [], [], [], []
        for r in rows:
            t, s, k, p, sz, tx = r
            if (s == "B" and k == 0) or (s == "S" and k == 1):
                at.append(t)
                ap.append(p if k == 0 else 1 - p)
                ax.append(tx)
            else:
                bt.append(t)
                bp.append(p if k == 0 else 1 - p)
                bx.append(tx)
        self.bt, self.bp, self.bx = np.array(bt, float), np.array(bp), bx
        self.at, self.ap, self.ax = np.array(at, float), np.array(ap), ax

    @staticmethod
    def _last(tt, pp, xx, t, excl, maxage, strict=False):
        j = bisect.bisect_left(tt, t) if strict else bisect.bisect_right(tt, t)
        j -= 1
        while j >= 0 and xx[j] == excl:
            j -= 1
        if j < 0 or t - tt[j] > maxage:
            return None
        return pp[j]

    def mid0(self, t, excl, strict=False, maxage=600):
        b = self._last(self.bt, self.bp, self.bx, t, excl, maxage, strict)
        a = self._last(self.at, self.ap, self.ax, t, excl, maxage, strict)
        if b is None and a is None:
            return None
        if b is None:
            return a
        if a is None:
            return b
        if a < b:  # crossed stale evidence: take the more recent one
            return (a + b) / 2
        return (a + b) / 2

    def any_after(self, t, t2, excl):
        j = bisect.bisect_right(self.ts, t)
        while j < len(self.ts) and self.ts[j] <= t2:
            if self.rows[j][5] != excl:
                return True
            j += 1
        return False


def main():
    pk, base, out = sys.argv[1], sys.argv[2], sys.argv[3]
    out_csv = sys.argv[4] if len(sys.argv) > 4 else None
    with gzip.open(pk, "rb") as fh:
        R = pickle.load(fh)
    c = R["cols"]
    d = derive(c)
    samp = json.load(open(os.path.join(base, "sample.json")))
    W = samp["weight"]
    cs = samp["cid_stratum"]
    maker = ~c["taker"]
    by = defaultdict(list)
    for i in np.where(maker)[0]:
        if c["cid"][i] in cs:
            by[c["cid"][i]].append(i)
    rn1_maker_tx = set(c["tx"][maker])
    recs = []
    have = 0
    for cid, ii in by.items():
        p = os.path.join(base, "prints", cid + ".json.gz")
        if not os.path.exists(p):
            continue
        rows = json.load(gzip.open(p, "rt"))
        if not rows:
            continue
        have += 1
        T = Tape(rows)
        txsize = defaultdict(float)
        for r in rows:
            txsize[(r[5], r[1], r[2])] += r[4]
        for i in ii:
            t, px, k, tx = c["ts"][i], c["px"][i], c["outcome_idx"][i], c["tx"][i]
            if k not in (0, 1):
                continue
            sgn = (lambda m: m) if k == 0 else (lambda m: 1 - m)
            rec = {"i": int(i), "cid": cid, "stratum": cs[cid], "w": W[cs[cid]]}
            for h in HOR:
                m = T.mid0(t + h, tx) if T.any_after(t, t + h, tx) else None
                rec[f"mo{h}"] = (sgn(m) - px) if m is not None else np.nan
            # pre-fill evidence (strictly before t)
            b0 = Tape._last(T.bt, T.bp, T.bx, t, tx, 300, strict=True)
            a0 = Tape._last(T.at, T.ap, T.ax, t, tx, 300, strict=True)
            if k == 0:
                bk, ak = b0, a0
            else:
                bk, ak = (1 - a0 if a0 is not None else None), (1 - b0 if b0 is not None else None)
            rec["spread_pre"] = (ak - bk) if (ak is not None and bk is not None) else np.nan
            rec["at_touch_pre"] = (px >= bk - 1e-9) if bk is not None else None
            # depletion: next bid_k evidence within 60 s, not RN1's tx
            if k == 0:
                tt, pp, xx = T.bt, T.bp, T.bx
                conv = lambda q: q  # noqa: E731
            else:
                tt, pp, xx = T.at, T.ap, T.ax
                conv = lambda q: 1 - q  # noqa: E731
            j = bisect.bisect_right(tt, t)
            dep = "none"
            while j < len(tt) and tt[j] <= t + 60:
                if xx[j] != tx:
                    dep = "SURVIVED" if conv(pp[j]) >= px - 1e-9 else "DEPLETED"
                    rec["surv_by_rn1"] = (dep == "SURVIVED" and xx[j] in rn1_maker_tx)
                    break
                j += 1
            rec["depl60"] = dep
            # taker clip in RN1's transaction: RN1 bid on k was hit by a SELL of k or a BUY of the other outcome
            clip = txsize.get((tx, "S", k), 0.0) + txsize.get((tx, "B", 1 - k), 0.0)
            rec["clip_ratio"] = clip / c["fill_sh"][i] if clip > 0 else np.nan
            j0 = bisect.bisect_left(T.ts, t - 600)
            j1 = bisect.bisect_left(T.ts, t)
            rec["n10m"] = j1 - j0
            rec["vol10m"] = float(sum(r[3] * r[4] for r in rows[j0:j1]))
            m1 = T.mid0(t - 1, tx)
            m5 = T.mid0(t - 300, tx)
            rec["mom300"] = (sgn(m1) - sgn(m5)) if (m1 is not None and m5 is not None) else np.nan
            recs.append(rec)
    print("markets with prints", have, "maker fills", len(recs))
    # ---------------- analysis
    I = np.array([r["i"] for r in recs])
    w = np.array([r["w"] for r in recs])
    strat = np.array([r["stratum"] for r in recs], dtype=object)
    mcid = np.array([r["cid"] for r in recs], dtype=object)
    sh = c["sh"][I]  # part shares (parts of a split fill share markouts; value is per part)
    v = c["v"][I]
    # collapse parts -> a fill appears once per part; markouts are per share, weight by part shares
    up = np.isin(c["label"][I], ["OPEN", "REOPEN", "EXTEND", "SWITCH_X"])
    fam = d["fam"][I]
    ingame = d["ingame"][I]
    half = c["half"][I]
    px = c["px"][I]
    lines = ["RN1 maker fills vs the market's public prints (stratified sample; weights TOP 1 / MID 11.4 / LOW 68.4).",
             "Markouts are NOT P&L. Settled = value at the final price (OBSERVED, another trader). 90% CI: stratified",
             "market bootstrap. Book, quotes, cancels, queue: NOT observed; depletion and spread are print PROXIES.", "",
             f"sample markets with prints: {have}; maker fill parts: {len(recs)}", ""]
    mk_u, mk_inv = np.unique(mcid, return_inverse=True)
    st_of_mk = np.array([cs[x] for x in mk_u], dtype=object)
    rng = np.random.default_rng(5)
    draws = []
    for _ in range(B):
        cnt = np.zeros(len(mk_u))
        for s in ("TOP", "MID", "LOW"):
            js = np.where(st_of_mk == s)[0]
            if len(js):
                np.add.at(cnt, js[rng.integers(0, len(js), len(js))], 1)
        draws.append(cnt)
    draws = np.array(draws)

    def est(mask, val):
        ok = mask & ~np.isnan(val)
        if ok.sum() == 0:
            return None
        num = np.bincount(mk_inv[ok], weights=(w * sh * val)[ok], minlength=len(mk_u))
        den = np.bincount(mk_inv[ok], weights=(w * sh)[ok], minlength=len(mk_u))
        e = 100 * num.sum() / den.sum()
        bs = 100 * (draws @ num) / np.maximum(1e-12, draws @ den)
        h1 = ok & (half == "H1")
        h2 = ok & (half == "H2")
        e1 = 100 * (w * sh * val)[h1].sum() / max(1e-12, (w * sh)[h1].sum())
        e2 = 100 * (w * sh * val)[h2].sum() / max(1e-12, (w * sh)[h2].sum())
        return e, np.percentile(bs, 5), np.percentile(bs, 95), int(ok.sum()), int(len(np.unique(mcid[ok]))), e1, e2

    def row(name, mask):
        out = [f"  {name:44s}"]
        for key in ("mo30", "mo60", "mo300", "mo1800", "settled"):
            val = (v / sh) if key == "settled" else np.array([r[key] for r in recs])
            r_ = est(mask, val)
            out.append("      n/a        " if r_ is None else f"{r_[0]:+6.2f}[{r_[1]:+5.1f},{r_[2]:+5.1f}]")
        r_ = est(mask, v / sh)
        out.append(f" n={mask.sum():6d} mk={len(np.unique(mcid[mask])):4d}" + (f" setH1 {r_[5]:+.2f} H2 {r_[6]:+.2f}"
                                                                             if r_ else ""))
        lines.append(" ".join(out))
    hdr = f"  {'cell':44s} {'mo30':>17s} {'mo60':>17s} {'mo300':>17s} {'mo1800':>17s} {'settled':>17s}"
    cover = {h: float(np.mean(~np.isnan(np.array([r[f'mo{h}'] for r in recs])))) for h in HOR}
    lines.append("coverage of markouts (share of fills with a non-RN1 print inside the horizon): " +
                 ", ".join(f"{h}s {cover[h]:.2f}" for h in HOR))
    lines.append("")
    lines.append("A. maker fills by group (c/share, weighted)")
    lines.append(hdr)
    allm = np.ones(len(recs), bool)
    row("ALL maker", allm)
    row("IMB_UP maker", up)
    row("COMPLETE maker", ~up)
    for f_ in sorted(set(fam)):
        row(f"IMB_UP {f_}", up & (fam == f_))
    row("IMB_UP tennis in-game 0.20-0.92", up & (fam == "tennis") & (ingame == "ingame") & (px >= .2) & (px < .92))
    ours = np.isin(fam, ["tennis", "esports", "football"]) & (ingame == "ingame") & (px >= .2) & (px < .92)
    row("IMB_UP OUR REACH", up & ours)
    row("IMB_UP NOT our reach", up & ~ours)
    lines.append("")
    dep = np.array([r["depl60"] for r in recs], dtype=object)
    lines.append("B. depletion proxy (next bid evidence within 60 s after the fill), IMB_UP maker")
    lines.append(hdr)
    for k in ("SURVIVED", "DEPLETED", "none"):
        row(f"depl60={k}", up & (dep == k))
        row(f"  OUR REACH, depl60={k}", up & ours & (dep == k))
    shares = {k: float((w * sh)[up & (dep == k)].sum() / (w * sh)[up].sum()) for k in ("SURVIVED", "DEPLETED", "none")}
    known = shares["SURVIVED"] + shares["DEPLETED"]
    lines.append("  share of IMB_UP maker shares: " + ", ".join(f"{k} {x:.2f}" for k, x in shares.items()) +
                 f"; SURVIVED among known {shares['SURVIVED']/max(1e-9, known):.2f}")
    lines.append("")
    sp = np.array([r["spread_pre"] for r in recs])
    lines.append("C. spread proxy before the fill (last ask - last bid evidence, <= 300 s old), IMB_UP maker")
    lines.append(hdr)
    for lo, hi, nm in ((-1, 0.0151, "<=1c"), (0.0151, 0.0251, "2c"), (0.0251, 0.0451, "3-4c"), (0.0451, 1, ">=5c")):
        row(f"spread {nm}", up & (sp > lo) & (sp <= hi))
    row("spread unknown", up & np.isnan(sp))
    lines.append("")
    cr = np.array([r["clip_ratio"] for r in recs])
    lines.append("D. taker clip in RN1's fill transaction / RN1 fill size, IMB_UP maker")
    lines.append(hdr)
    for lo, hi, nm in ((0, 1.001, "RN1 took the whole clip (<=1)"), (1.001, 2, "1-2x"), (2, 10, "2-10x"),
                       (10, 1e12, ">=10x (RN1 a small part of a big order)")):
        row(nm, up & (cr > lo) & (cr <= hi))
    row("no tx match", up & np.isnan(cr))
    lines.append("")
    mo = np.array([r["mom300"] for r in recs])
    lines.append("E. ex-ante momentum: mid change over the 300 s before the fill (bought side), IMB_UP maker")
    lines.append(hdr)
    for lo, hi, nm in ((-1, -0.02, "fell >= 2c"), (-0.02, -0.005, "fell 0.5-2c"), (-0.005, 0.005, "flat"),
                       (0.005, 0.02, "rose 0.5-2c"), (0.02, 1, "rose >= 2c")):
        row(nm, up & (mo > lo) & (mo <= hi))
    row("unknown", up & np.isnan(mo))
    lines.append("")
    n10 = np.array([r["n10m"] for r in recs])
    lines.append("F. ex-ante activity: prints in the 10 min before the fill, IMB_UP maker")
    lines.append(hdr)
    for lo, hi, nm in ((-1, 0, "0"), (0, 5, "1-5"), (5, 20, "6-20"), (20, 1e9, ">20")):
        row(nm, up & (n10 > lo) & (n10 <= hi))
        row(f"  OUR REACH {nm}", up & ours & (n10 > lo) & (n10 <= hi))
    lines.append("")
    at = np.array([r["at_touch_pre"] if r["at_touch_pre"] is not None else np.nan for r in recs], float)
    lines.append("G. RN1 price vs the last traded bid before the fill, IMB_UP maker")
    lines.append(hdr)
    row("at/above last bid evidence", up & (at == 1))
    row("below last bid evidence (deeper)", up & (at == 0))
    row("no bid evidence", up & np.isnan(at))
    lines.append("")
    sb = np.array([bool(r.get("surv_by_rn1")) for r in recs])
    lines.append("H. who held the level: the next bid print after a SURVIVED fill was itself an RN1 maker fill")
    lines.append(hdr)
    row("SURVIVED, next bid print = RN1 again", up & (dep == "SURVIVED") & sb)
    row("SURVIVED, next bid print = someone else", up & (dep == "SURVIVED") & ~sb)
    x = (w * sh)[up & (dep == "SURVIVED") & sb].sum() / max(1e-9, (w * sh)[up & (dep == "SURVIVED")].sum())
    lines.append(f"  share of SURVIVED shares where RN1 itself was hit next at the same level: {x:.2f}")
    lines.append("")
    lines.append("I. differences (A - B), 90% stratified bootstrap; halves are A - B within the half")

    def diff(nm, ma, mb, key):
        val = (v / sh) if key == "settled" else np.array([r[key] for r in recs])
        res = []
        for msk in (ma, mb):
            ok = msk & ~np.isnan(val)
            num = np.bincount(mk_inv[ok], weights=(w * sh * val)[ok], minlength=len(mk_u))
            den = np.bincount(mk_inv[ok], weights=(w * sh)[ok], minlength=len(mk_u))
            res.append((num, den))
        e = 100 * (res[0][0].sum() / res[0][1].sum() - res[1][0].sum() / res[1][1].sum())
        bs = 100 * ((draws @ res[0][0]) / np.maximum(1e-12, draws @ res[0][1]) -
                    (draws @ res[1][0]) / np.maximum(1e-12, draws @ res[1][1]))
        hh = []
        for h in ("H1", "H2"):
            a_, b_ = ma & (half == h) & ~np.isnan(val), mb & (half == h) & ~np.isnan(val)
            hh.append(100 * ((w * sh * val)[a_].sum() / max(1e-12, (w * sh)[a_].sum()) -
                             (w * sh * val)[b_].sum() / max(1e-12, (w * sh)[b_].sum())))
        lines.append(f"  {nm:52s} {key:8s} {e:+6.2f} [{np.percentile(bs,5):+6.2f},{np.percentile(bs,95):+6.2f}] "
                     f"H1 {hh[0]:+6.2f} H2 {hh[1]:+6.2f}")
    for key in ("mo60", "mo300", "settled"):
        diff("SURVIVED - DEPLETED (IMB_UP)", up & (dep == "SURVIVED"), up & (dep == "DEPLETED"), key)
        diff("OUR REACH: SURVIVED - DEPLETED", up & ours & (dep == "SURVIVED"), up & ours & (dep == "DEPLETED"), key)
        diff("fell>=2c - rose>=2c in prior 300 s (IMB_UP)", up & (mo <= -0.02), up & (mo > 0.02), key)
        diff("OUR REACH: fell>=2c - rose>=2c", up & ours & (mo <= -0.02), up & ours & (mo > 0.02), key)
        diff("prints 10m >20 - <=20 (IMB_UP)", up & (n10 > 20), up & (n10 <= 20), key)
        diff("OUR REACH: prints 10m >20 - <=20", up & ours & (n10 > 20), up & ours & (n10 <= 20), key)
        diff("IMB_UP: OUR REACH - NOT our reach", up & ours, up & ~ours, key)
    open(out, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    if out_csv:
        keys = ["cid", "stratum", "w", "mo30", "mo60", "mo300", "mo1800", "spread_pre", "at_touch_pre", "depl60",
                "clip_ratio", "n10m", "vol10m", "mom300"]
        with gzip.open(out_csv, "wt", newline="") as fh:
            wr = csv.writer(fh)
            wr.writerow(keys + ["ts", "px", "part_sh", "fill_sh", "label", "fam", "mtype", "half", "value"])
            for r in recs:
                i = r["i"]
                wr.writerow([r[k] if not isinstance(r[k], float) else round(r[k], 5) for k in keys] +
                            [int(c["ts"][i]), c["px"][i], round(float(c["sh"][i]), 4), round(float(c["fill_sh"][i]), 4),
                             c["label"][i], d["fam"][i], d["mtype"][i], c["half"][i], round(float(c["v"][i]), 4)])


if __name__ == "__main__":
    main()
