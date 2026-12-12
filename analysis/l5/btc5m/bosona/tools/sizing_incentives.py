"""Coverage grid, daily/block P&L, chronological holdout, fill clustering and
sizing regressions for PUBLIC third-party wallets (Polymarket international
BTC 5m), plus the same sizing view on OUR logged live fills.  OFFLINE.

usage: sizing_incentives.py RAW_DIR OUT_JSON W0 W1 LABEL [LABEL ...] [--l5 FILE ...]

Re-uses tools/extended.py (ledger: FIFO per lot, merge = cash once, payout from
gamma outcomePrices).  Grid = every 5-minute start W0..W1; an interval with no
BUY row is a no-trade interval.  Incomplete flags: gamma missing/unresolved,
tape last page has_more, REDEEM present and != remaining winners.
Cluster rule: consecutive BUY rows of one wallet in one window with the same
outcome and the same price, each within CLUSTER_GAP_S of the previous row of
the cluster, form one cluster (an order/event proxy; NOT an order id).
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

args = sys.argv[1:]
l5files = []
if "--l5" in args:
    i = args.index("--l5"); l5files = args[i + 1:]; args = args[:i]
RAW, OUT, W0, W1, LABELS = Path(args[0]), Path(args[1]), int(args[2]), int(args[3]), args[4:]
CLUSTER_GAP_S = 3
sys.argv = ["extended.py", str(RAW), "/dev/null", str(W0), str(W1)] + LABELS
sys.path.insert(0, str(Path(__file__).parent))
import extended as E  # noqa: E402

GROK_BINS = [(0, .05), (.05, .10), (.10, .20), (.20, .40), (.40, .60), (.60, 1.01)]
TREM_BINS = [(240, 301), (180, 240), (120, 180), (60, 120), (0, 60)]


def day(t):
    return dt.datetime.fromtimestamp(t, dt.UTC).strftime("%m-%d")


def tape_complete(slug):
    fs = sorted(glob.glob(str(RAW / "aux" / f"tape_{slug}_p*.json")))
    if not fs:
        return False
    return not (json.loads(Path(fs[-1]).read_text()).get("pagination") or {}).get("has_more")


def agg(S):
    n = len(S)
    if not n:
        return {"windows": 0}
    m = E.metrics(S)
    return {k: m[k] for k in ("windows", "net", "net_per_window", "cost", "roi", "matched", "resid", "dual_n", "one_n",
                              "dual_net", "one_net", "matched_per_ct", "matched_cost_mean", "resid_recovery",
                              "excursion", "execution", "p_complement", "t_comp_median")} | {
        "max_window_cost": max(w["cost"] for w in S), "median_window_cost": m["cost_median"]}


def clusters(w):
    out, cur = [], None
    for L in w["lots"]:
        if cur and L["side"] == cur["side"] and abs(L["px"] - cur["px"]) < 1e-9 and L["t"] - cur["t_last"] <= CLUSTER_GAP_S:
            cur["q"] += L["q"]; cur["usd"] += L["usd"]; cur["rows"] += 1; cur["t_last"] = L["t"]
        else:
            cur = {"side": L["side"], "px": L["px"], "q": L["q"], "usd": L["usd"], "rows": 1, "t": L["t"], "t_last": L["t"],
                   "role": L["role"], "imb_before": L["imb_before"], "cum_usd_before": L["cum_usd_before"]}
            out.append(cur)
    return out


def annotate(w):
    q = {"UP": 0.0, "DOWN": 0.0}; cum = 0.0
    for L in w["lots"]:
        o = "DOWN" if L["side"] == "UP" else "UP"
        L["imb_before"] = q[L["side"]] - q[o]  # >0: adding to heavy side
        L["cum_usd_before"] = cum
        q[L["side"]] += L["q"]; cum += L["usd"]


def binstats(items, key_px="px"):
    out = []
    for lo, hi in GROK_BINS:
        I = [c for c in items if lo <= c[key_px] < hi]
        if I:
            out.append({"bin": f"{lo:.2f}-{hi:.2f}", "n": len(I), "mean_sh": sum(c["q"] for c in I) / len(I),
                        "median_sh": float(np.median([c["q"] for c in I])), "mean_usd": sum(c["usd"] for c in I) / len(I),
                        "median_usd": float(np.median([c["usd"] for c in I]))})
    return out


def ols(y, X, names):
    X = np.column_stack([np.ones(len(y))] + X); b, *_ = np.linalg.lstsq(X, y, rcond=None)
    r = y - X @ b; s2 = r @ r / (len(y) - X.shape[1]); se = np.sqrt(np.diag(s2 * np.linalg.inv(X.T @ X)))
    return {"n": len(y), "r2": 1 - (r @ r) / ((y - y.mean()) @ (y - y.mean())),
            "coef": {nm: (float(bb), float(ss)) for nm, bb, ss in zip(["const"] + names, b, se)}}


def sizing(items):
    I = [c for c in items if 0 < c["px"] < 1 and c["q"] > 0]
    ly = np.log([c["q"] for c in I]); lp = np.log([c["px"] for c in I])
    trem = np.array([300 - c["t"] for c in I]) / 60
    role = [c["role"] for c in I]
    ext = np.array([r == "EXTEND" for r in role], float); comp = np.array([r == "COMPLETE" for r in role], float)
    limb = np.array([math.copysign(math.log1p(abs(c["imb_before"])), c["imb_before"]) for c in I])
    lcum = np.log1p([c["cum_usd_before"] for c in I])
    res = {"log_sh_on_log_px": ols(ly, [lp], ["log_px"]),
           "log_sh_full": ols(ly, [lp, trem, ext, comp, limb, lcum],
                              ["log_px", "t_rem_min", "EXTEND", "COMPLETE", "slog_imbalance_before", "log1p_cum_usd_before"])}
    sh = np.array([c["q"] for c in I]); usd = np.array([c["usd"] for c in I])
    res["cv_shares"] = float(sh.std() / sh.mean()); res["cv_usd"] = float(usd.std() / usd.mean())
    res["sd_log_shares"] = float(ly.std()); res["sd_log_usd"] = float(np.log(usd).std())
    # price-dependent: residual sd of log shares after the fitted slope
    res["sd_log_shares_given_px"] = float(math.sqrt(1 - res["log_sh_on_log_px"]["r2"]) * ly.std())
    tb = []
    for lo, hi in TREM_BINS:
        J = [c for c in I if lo <= 300 - c["t"] < hi]
        if J:
            tb.append({"t_rem_s": f"{lo}-{hi}", "n": len(J), "median_sh": float(np.median([c["q"] for c in J])),
                       "median_usd": float(np.median([c["usd"] for c in J])), "median_px": float(np.median([c["px"] for c in J]))})
    res["by_time_remaining"] = tb
    rb = []
    for r in ("OPEN", "EXTEND", "COMPLETE"):
        J = [c for c in I if c["role"] == r]
        if J:
            rb.append({"role": r, "n": len(J), "median_sh": float(np.median([c["q"] for c in J])),
                       "median_usd": float(np.median([c["usd"] for c in J])), "median_px": float(np.median([c["px"] for c in J]))})
    res["by_role"] = rb
    return res


def wallet(lab):
    S, chk = E.wallet_windows(lab)
    by = {w["start"]: w for w in S}
    grid, flags = [], defaultdict(int)
    for t in range(W0, W1 + 1, 300):
        w = by.get(t); slug = f"btc-updown-5m-{t}"
        rec = {"start": t, "traded": w is not None}
        if w is None:
            flags["no_trade"] += 1
        else:
            inc = []
            if w["winner"] is None:
                inc.append("unresolved")
            if not tape_complete(slug):
                inc.append("tape_incomplete")
            rec["incomplete"] = inc
            for f in inc:
                flags[f] += 1
        grid.append(rec)
    R = [w for w in S if w["winner"]]
    for w in R:
        annotate(w)
    days = defaultdict(list); blocks = defaultdict(list)
    for w in R:
        days[day(w["start"])].append(w); blocks[(w["start"] // 21600) * 21600].append(w)
    half = W0 + ((W1 - W0) // 300 + 1) // 2 * 300
    early = [w for w in R if w["start"] < half]; late = [w for w in R if w["start"] >= half]
    rows = [dict(L, start=w["start"]) for w in R for L in w["lots"]]
    cl = [c for w in R for c in clusters(w)]
    sizes = {"rows": len(rows), "clusters": len(cl), "rows_per_cluster_mean": len(rows) / max(1, len(cl)),
             "bins_rows": binstats(rows), "bins_clusters": binstats(cl),
             "bins_rows_last_8392": binstats(rows[-8392:]),
             "sizing_rows": sizing(rows), "sizing_clusters": sizing(cl),
             "sizing_clusters_early": sizing([c for w in early for c in clusters(w)]),
             "sizing_clusters_late": sizing([c for w in late for c in clusters(w)])}
    # gap sensitivity of the cluster rule
    sizes["cluster_gap_sensitivity"] = {}
    global CLUSTER_GAP_S
    g0 = CLUSTER_GAP_S
    for g in (0, 1, 3, 5, 10):
        CLUSTER_GAP_S = g; sizes["cluster_gap_sensitivity"][g] = sum(len(clusters(w)) for w in R)
    CLUSTER_GAP_S = g0
    return {"checks": chk, "grid_n": len(grid), "traded": len(R), "flags": dict(flags),
            "incomplete_windows": [r for r in grid if r.get("incomplete")],
            "all": agg(R), "ci95": {k: E.boot(R)[k] for k in ("net", "roi", "matched", "resid", "excursion", "execution", "matched_per_ct")},
            "matched_dist": E.matched_dist(R), "daily": {d: agg(v) for d, v in sorted(days.items())},
            "block6h": {dt.datetime.fromtimestamp(b, dt.UTC).strftime("%m-%d %H"): agg(v) for b, v in sorted(blocks.items())},
            "holdout_split_start": half,
            "early": agg(early) | {"ci95": {k: v for k, v in E.boot(early).items() if k in ("net", "roi", "excursion", "matched_per_ct")}},
            "late": agg(late) | {"ci95": {k: v for k, v in E.boot(late).items() if k in ("net", "roi", "excursion", "matched_per_ct")}},
            "sizes": sizes}


def main():
    OUT_ = {"W0": W0, "W1": W1, "cluster_gap_s": CLUSTER_GAP_S, "wallets": {}}
    for lab in LABELS:
        OUT_["wallets"][lab] = wallet(lab)
        print(lab, OUT_["wallets"][lab]["traded"], round(OUT_["wallets"][lab]["all"]["net"], 2), flush=True)
    if l5files:
        L = E.l5_windows(l5files)
        for w in L:
            annotate(w)
        cl = [c for w in L for c in clusters(w)]
        rows = [L_ for w in L for L_ in w["lots"]]
        OUT_["l5"] = {"windows": len(L), "rows": len(rows), "clusters": len(cl), "bins_rows": binstats(rows),
                      "bins_clusters": binstats(cl), "sizing_rows": sizing(rows)}
    OUT.write_text(json.dumps(OUT_, indent=1, default=float))


if __name__ == "__main__":
    main()
