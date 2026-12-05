#!/usr/bin/env python3
"""Does RN1 size up where its edge is better, and could that be known ex ante? (OBSERVED)

Population: RN1 maker IMB_UP parts (rn1_maker_build.py), plus market-level commitment.

Tests (each in H1 and H2 separately; H = the reference report's split by first-fill time):
  S1 within-market size allocation. sizing gain = actual c/share - c/share with the same set of part
     sizes permuted among the parts of the same market (the control keeps the market mix exactly).
     Positive = bigger fills sit on better-priced fills of the same market. EX POST: a maker fill's
     size is set by the incoming taker (up to RN1's unobserved resting size).
  S2 across-market commitment. gain = $-weighted market return - return with market costs permuted
     among markets of the same stratum (league x market type x half).
  S3 ex ante. In H1 fit log(market cost) on features known at the market's first fill (league,
     market type, phase, price band, first-fill $, first fill maker/taker) by least squares; in H2
     weight markets by the predicted cost and compare with equal-cost and with permuted predictions
     inside the strata.
  S4 fill level ex ante. Within market, the predicted size of the NEXT fill from the state before it
     (inventory, gap, band, previous fill size) is not identifiable for makers; reported only as the
     correlation of previous fill size with this fill's edge.

usage: rn1_sizing.py <rn1_parts.pkl.gz> <out.txt> [out.json]
"""
import gzip
import json
import pickle
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from rn1_maker_cells import derive  # noqa: E402

NP = 400


def main():
    pk, out = sys.argv[1], sys.argv[2]
    with gzip.open(pk, "rb") as fh:
        R = pickle.load(fh)
    c = R["cols"]
    d = derive(c)
    maker = ~c["taker"]
    up = np.isin(c["label"], ["OPEN", "REOPEN", "EXTEND", "SWITCH_X"])
    lines = ["RN1 sizing tests (OBSERVED, another trader; not our P&L). c = cents/share after fees.", ""]
    J = {}
    rng = np.random.default_rng(11)

    # ---- S1 within-market permutation of part sizes
    for pop_name, pop in (("MAKER_IMB_UP", maker & up), ("MAKER_ALL", maker)):
        for half in ("H1", "H2", "ALL"):
            sel = pop & ((c["half"] == half) if half != "ALL" else True)
            ii = np.where(sel)[0]
            e = (c["v"][ii] / c["sh"][ii])
            sh = c["sh"][ii]
            cid = c["cid"][ii]
            actual = 100 * (sh * e).sum() / sh.sum()
            eqw = 100 * e.mean()
            u, inv = np.unique(cid, return_inverse=True)
            order = np.argsort(inv, kind="stable")
            bounds = np.searchsorted(inv[order], np.arange(len(u) + 1))
            null = []
            for _ in range(NP):
                shp = sh.copy()
                perm = order.copy()
                for a, b in zip(bounds[:-1], bounds[1:]):
                    if b - a > 1:
                        perm[a:b] = order[a:b][rng.permutation(b - a)]
                shp[order] = sh[perm]
                null.append(100 * (shp * e).sum() / shp.sum())
            null = np.array(null)
            gain = actual - null.mean()
            p = (np.sum(np.abs(null - null.mean()) >= abs(gain)) + 1) / (NP + 1)
            J[f"S1_{pop_name}_{half}"] = {"actual": actual, "equal_weight_per_part": eqw, "null_mean": float(null.mean()),
                                          "null_90": [float(np.percentile(null, 5)), float(np.percentile(null, 95))],
                                          "gain": gain, "p": float(p), "parts": int(len(ii))}
            lines.append(f"S1 {pop_name:12s} {half:3s} actual {actual:+.3f}  within-market size-permuted {null.mean():+.3f} "
                         f"[{np.percentile(null,5):+.3f},{np.percentile(null,95):+.3f}]  gain {gain:+.3f} p {p:.3f}  "
                         f"(equal weight per part {eqw:+.3f})")
    lines.append("")

    # ---- market table (maker IMB_UP value / shares per market, total market cost)
    mk = defaultdict(lambda: {"v": 0.0, "sh": 0.0, "usd": 0.0})
    first = {}
    sel = maker & up
    for i in np.where(sel)[0]:
        m = mk[c["cid"][i]]
        m["v"] += c["v"][i]
        m["sh"] += c["sh"][i]
        m["usd"] += c["sh"][i] * c["px"][i]
    for i in range(len(c["cid"])):
        k = c["cid"][i]
        if k not in first or c["ts"][i] < c["ts"][first[k]]:
            first[k] = i
    cids = sorted(mk)
    V = np.array([mk[k]["v"] for k in cids])
    SH = np.array([mk[k]["sh"] for k in cids])
    USD = np.array([mk[k]["usd"] for k in cids])
    H = np.array([c["half"][first[k]] for k in cids], dtype=object)
    strat = np.array([f"{c['league'][first[k]]}|{d['mtype'][first[k]]}|{c['half'][first[k]]}" for k in cids], dtype=object)
    ret = V / np.maximum(1e-9, USD)  # per $ of IMB_UP maker cost

    # ---- S2 across-market: $-weighted return vs permuted costs within stratum
    groups = defaultdict(list)
    for j, s in enumerate(strat):
        groups[s].append(j)
    groups = [np.array(g) for g in groups.values() if len(g) > 1]
    for half in ("H1", "H2", "ALL"):
        mask = (H == half) if half != "ALL" else np.ones(len(H), bool)
        act = 100 * (USD[mask] * ret[mask]).sum() / USD[mask].sum()
        null = []
        for _ in range(NP):
            Up = USD.copy()
            for g in groups:
                Up[g] = USD[g][rng.permutation(len(g))]
            null.append(100 * (Up[mask] * ret[mask]).sum() / Up[mask].sum())
        null = np.array(null)
        eq = 100 * ret[mask].mean()
        gain = act - null.mean()
        p = (np.sum(np.abs(null - null.mean()) >= abs(gain)) + 1) / (NP + 1)
        J[f"S2_{half}"] = {"actual_pct": act, "null_mean_pct": float(null.mean()), "gain_pct": gain, "p": float(p),
                           "equal_weight_market_pct": eq, "markets": int(mask.sum())}
        lines.append(f"S2 across-market {half:3s}: $-weighted return {act:+.3f}%  cost-permuted within league x type "
                     f"{null.mean():+.3f}% [{np.percentile(null,5):+.3f},{np.percentile(null,95):+.3f}]  gain {gain:+.3f}% "
                     f"p {p:.3f}  (equal weight per market {eq:+.3f}%)")
    lines.append("")

    # ---- S3 ex ante predicted commitment, fit H1 -> apply H2
    def feats(k):
        i = first[k]
        return [c["league"][i], d["mtype"][i], d["phase"][i], d["band"][i], "T" if c["taker"][i] else "M",
                np.log1p(c["fill_usd"][i])]
    F = [feats(k) for k in cids]
    cats = [sorted({f[j] for f in F}) for j in range(5)]
    idx = [{v: n for n, v in enumerate(cs)} for cs in cats]
    ncol = 1 + sum(len(cs) for cs in cats) + 1
    X = np.zeros((len(cids), ncol))
    X[:, 0] = 1
    off = 1
    for j in range(5):
        for r, f in enumerate(F):
            X[r, off + idx[j][f[j]]] = 1
        off += len(cats[j])
    X[:, -1] = [f[5] for f in F]
    y = np.log1p(USD)
    tr, te = H == "H1", H == "H2"
    beta, *_ = np.linalg.lstsq(X[tr], y[tr], rcond=None)
    pred = np.expm1(X @ beta)
    r2 = 1 - np.sum((y[te] - X[te] @ beta) ** 2) / np.sum((y[te] - y[te].mean()) ** 2)
    act_pred = 100 * (pred[te] * ret[te]).sum() / pred[te].sum()
    act_real = 100 * (USD[te] * ret[te]).sum() / USD[te].sum()
    eq = 100 * ret[te].mean()
    null = []
    gte = [g for g in groups if te[g].all()]
    for _ in range(NP):
        P = pred.copy()
        for g in gte:
            P[g] = pred[g][rng.permutation(len(g))]
        null.append(100 * (P[te] * ret[te]).sum() / P[te].sum())
    null = np.array(null)
    # does the predicted size rank markets by return? Spearman-like: top vs bottom tercile of prediction
    q1, q2 = np.percentile(pred[te], [33.3, 66.7])
    lo_m, hi_m = te & (pred <= q1), te & (pred >= q2)
    r_lo = 100 * V[lo_m].sum() / USD[lo_m].sum()
    r_hi = 100 * V[hi_m].sum() / USD[hi_m].sum()
    J["S3"] = {"oos_r2_log_cost": float(r2), "H2_return_weighted_by_prediction_pct": act_pred,
               "H2_return_weighted_by_actual_pct": act_real, "H2_equal_weight_pct": eq,
               "H2_null_mean_pct": float(null.mean()), "H2_null_90": [float(np.percentile(null, 5)),
                                                                      float(np.percentile(null, 95))],
               "H2_top_tercile_pred_return_pct": r_hi, "H2_bottom_tercile_pred_return_pct": r_lo}
    lines.append(f"S3 ex ante commitment model (fit H1, test H2): out-of-sample R2 of log cost {r2:.3f}")
    lines.append(f"   H2 return weighted by predicted size {act_pred:+.3f}%  | by actual size {act_real:+.3f}%  | equal "
                 f"{eq:+.3f}%  | predictions permuted within league x type {null.mean():+.3f}% "
                 f"[{np.percentile(null,5):+.3f},{np.percentile(null,95):+.3f}]")
    lines.append(f"   H2 return, top tercile of predicted size {r_hi:+.3f}%  vs bottom tercile {r_lo:+.3f}%")
    lines.append("")

    # ---- S4 fill-size bands by half (fill level, EX POST size) and previous-fill-size -> this edge
    lines.append("S4 fill-level: c/share by fill $ band and half (maker IMB_UP); size is EX POST for a maker")
    sel = maker & up
    for lo_, hi_ in ((0, 5), (5, 50), (50, 500), (500, 2000), (2000, 1e12)):
        row = []
        for half in ("H1", "H2"):
            m = sel & (c["half"] == half) & (c["fill_usd"] >= lo_) & (c["fill_usd"] < hi_)
            row.append(100 * c["v"][m].sum() / max(1e-9, c["sh"][m].sum()))
        m = sel & (c["fill_usd"] >= lo_) & (c["fill_usd"] < hi_)
        J[f"S4_{lo_}_{hi_}"] = {"H1": row[0], "H2": row[1], "usd_share": float((c['sh'][m]*c['px'][m]).sum()
                                                                              / (c['sh'][sel]*c['px'][sel]).sum())}
        lines.append(f"   fill ${lo_:>6.0f}-{hi_:<8.0f} H1 {row[0]:+.2f} H2 {row[1]:+.2f}  share of $ "
                     f"{J[f'S4_{lo_}_{hi_}']['usd_share']:.2f}")
    open(out, "w").write("\n".join(lines) + "\n")
    if len(sys.argv) > 3:
        json.dump(J, open(sys.argv[3], "w"), indent=1, default=float)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
