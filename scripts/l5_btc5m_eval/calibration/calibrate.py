#!/usr/bin/env python3
"""Calibration / taker-EV / momentum study on BTC5m price paths.

PRE-SPECIFIED (written before the full dataset was analysed):
  * grid: s = 10, 20, ..., 290 s into the window; one observation per grid
    point with a live mid. Every observation is folded to the FAVOURITE side
    (price q = max(mid, 1 - mid), won = favourite settled 1); the underdog is
    the exact mirror (residual of the dog = - residual of the favourite).
  * residual = won - q.  CI = 95% percentile bootstrap over WINDOWS.
  * taker EV of buying a side at PMUS ask:  won - (q_side + h) - fee(q_side + h)
      h   = PMUS mean half-spread measured on our live steps per time bucket
            (0-60 .006, 60-120 .006, 120-180 .006, 180-240 .0064, 240-300 .0077)
      fee = coef * a * (1 - a), coef 0.095 (controller) and 0.11 (venue object);
      'cent' variant: fee per ORDER rounded up to $0.01 at q = 0.08 contracts;
      'slip' variant: +1 tick (0.01) on the ask;
      'fee0' variant: no fee -- our 0.0x-contract taker orders were charged
      venue_fees = 0 (whole-cent rounding, reports/l5_btc5m_1510z_and_taker_
      audit_20261204.md); NOT extrapolable to larger size.
  * strategy rows ("first hit"): one trade per window, at the FIRST grid
    point where the state holds -> frequency/day and window-level EV.
  * out-of-sample: windows sorted by start; first half selects, second half
    tests. Selection rule: first-hit EV(0.095, no slip) > 0 with >= 30 windows.
  * momentum: d30 = mid(s) - mid(s-30), d60 = mid(s) - mid(s-60); the side
    that FELL by >= 5c / >= 10c / >= 20c; residual of that side vs its new
    price; plus forward drift mid(s+30) - mid(s) of that side.
  * time alignment: proxy prints carry block timestamps ~3 s behind our PMUS
    book (measured on 4,063 live steps BEFORE outcomes were analysed), so
    the default --shift 3 reads the proxy 3 s later; --shift 0 = sensitivity.
Outcome: international settlement (up_won) by default; --pmus-outcome uses
the PMUS gateway outcome where known (concordance printed).
LABEL: statistical replay on a PROXY price path (Polymarket international
prints). Nothing here is a fill, P&L, or realized profit.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import EVID, HIST, cluster_boot, md_table  # noqa: E402

TB = [(0, 60), (60, 120), (120, 180), (180, 240), (240, 300)]
HALF = {0: .006, 60: .006, 120: .006, 180: .0064, 240: .0077}
FB = [.5, .55, .6, .65, .7, .75, .8, .85, .9, .93, .96, .98, 1.0001]
Q_ORDER = 0.08


def tb_of(s):
    return int(s // 60) * 60


def fee(a, coef, cent=False):
    f = coef * a * (1 - a)
    if cent:
        return np.ceil(f * Q_ORDER * 100 - 1e-9) / 100 / Q_ORDER
    return f


def load(pmus_outcome=False, shift=0):
    z = np.load(os.path.join(HIST, "paths.npz"))
    ws, y, mid, s0 = z["ws"], z["up_won"].astype(float), z["mid"].astype(float), int(z["s0"])
    if shift:
        # proxy prints carry on-chain (block) timestamps; our live PMUS book
        # matches the proxy best ~3 s LATER (compare_venues.py lead/lag), so
        # the state at PMUS time s is read from proxy time s + shift.
        m2 = np.full_like(mid, np.nan)
        m2[:, :-shift] = mid[:, shift:]
        mid = m2
    info = {"windows": int(len(ws)), "shift_s": shift}
    if pmus_outcome:
        po = pmus_outcomes()
        keep, yy = [], []
        for i, w in enumerate(ws):
            k = int(w)
            if k in po:
                keep.append(i); yy.append(po[k])
        keep = np.array(keep)
        info["pmus_known"] = int(len(keep))
        info["concordance"] = float(np.mean(np.array(yy) == y[keep])) if len(keep) else None
        ws, mid, y = ws[keep], mid[keep], np.array(yy, dtype=float)
    return ws, y, mid, s0, info


def pmus_outcomes():
    import gzip
    out = {}
    srcs = [os.path.join(os.path.dirname(EVID), "..", "..", "data", "pmus_crypto_hourly",
                         "5m_btc.jsonl.gz"),
            os.path.join(HIST, "pmus", "pmus_5m_btc.jsonl")]
    for p in srcs:
        if not os.path.exists(p):
            continue
        op = gzip.open(p, "rt") if p.endswith(".gz") else open(p)
        for line in op:
            r = json.loads(line)
            o = r.get("outcomePrices")
            if not o:
                continue
            o = json.loads(o) if isinstance(o, str) else o
            if sorted(o) != ["0", "1"]:
                continue
            ws = int(datetime.strptime(r["slug"][-16:-1], "%Y-%m-%d-%H%M")
                     .replace(tzinfo=timezone.utc).timestamp())
            out[ws] = 1 if o[0] == "1" else 0
    cache = os.path.join(HIST, "..", "opening_study3", "gateway_cache.json")
    if os.path.exists(cache):
        for slug, v in json.load(open(cache)).items():
            m = ((v or {}).get("body") or {}).get("market") or {}
            o = m.get("outcomePrices")
            if not o or not slug.startswith("cpc-btc-updown-5m-"):
                continue
            o = json.loads(o) if isinstance(o, str) else o
            if sorted(o) != ["0", "1"]:
                continue
            ws = int(datetime.strptime(slug[-16:-1], "%Y-%m-%d-%H%M")
                     .replace(tzinfo=timezone.utc).timestamp())
            out[ws] = 1 if o[0] == "1" else 0
    return out


def samples(ws, y, mid, s0):
    rows = []
    for i in range(len(ws)):
        for s in range(10, 300, 10):
            m = mid[i, s - s0]
            if np.isnan(m):
                continue
            d30 = m - mid[i, s - 30 - s0] if s - 30 - s0 >= 0 else np.nan
            d60 = m - mid[i, s - 60 - s0] if s - 60 - s0 >= 0 else np.nan
            f30 = mid[i, s + 30 - s0] - m if s + 30 <= 300 else np.nan
            rows.append((i, int(ws[i]), s, float(m), y[i], d30, d60, f30))
    d = pd.DataFrame(rows, columns=["i", "ws", "s", "up", "y", "d30", "d60", "f30"])
    d["fav_up"] = d.up >= 0.5
    d["q"] = np.where(d.fav_up, d.up, 1 - d.up)
    d["won"] = np.where(d.fav_up, d.y, 1 - d.y)
    d["res"] = d.won - d.q
    d["tb"] = d.s.map(tb_of)
    d["h"] = d.tb.map(HALF)
    d["qb"] = pd.cut(d.q, FB, right=False)
    return d


def ev_cols(won, q, h, slip=0.0, coef=0.095, cent=False):
    a = np.clip(q + h + slip, 0.001, 0.999)
    return won - a - fee(a, coef, cent)


def calib_table(d):
    rows = []
    for (t0, t1) in [(0, 300)] + TB:
        for qb, g in d[(d.s >= t0) & (d.s < t1)].groupby("qb", observed=True):
            if g.i.nunique() < 20:
                continue
            res = cluster_boot(g.res.values, g.i.values)
            h = g.h.values
            ev_f = cluster_boot(ev_cols(g.won.values, g.q.values, h), g.i.values)
            ev_d = cluster_boot(ev_cols(1 - g.won.values, 1 - g.q.values, h), g.i.values)
            rows.append({"t": "%d-%d" % (t0, t1), "fav_px": str(qb), "obs": len(g),
                         "windows": g.i.nunique(), "mean_q": round(g.q.mean(), 4),
                         "fav_win": round(g.won.mean(), 4),
                         "resid [95% CI]": "%+.4f [%+.4f,%+.4f]" % res,
                         "EV buy fav @ask .095": "%+.4f [%+.4f,%+.4f]" % ev_f,
                         "EV buy dog @ask .095": "%+.4f [%+.4f,%+.4f]" % ev_d,
                         "_res": res[0], "_lo": res[1], "_hi": res[2],
                         "_evf": ev_f[0], "_evd": ev_d[0], "_evf_lo": ev_f[1],
                         "_evd_lo": ev_d[1]})
    return pd.DataFrame(rows)


def logit_slope(q, y):
    """Calibration slope b in P(win) = sigmoid(a + b * logit(q)), IRLS."""
    q = np.clip(q, 1e-3, 1 - 1e-3)
    x = np.column_stack([np.ones_like(q), np.log(q / (1 - q))])
    beta = np.array([0.0, 1.0])
    for _ in range(50):
        p = 1 / (1 + np.exp(-x @ beta))
        w = p * (1 - p) + 1e-9
        hess = x.T @ (x * w[:, None])
        beta_new = beta + np.linalg.solve(hess, x.T @ (y - p))
        if np.max(np.abs(beta_new - beta)) < 1e-8:
            beta = beta_new
            break
        beta = beta_new
    return beta


def slope_table(d, reps=300):
    rows = []
    rng = np.random.default_rng(3)
    for t0, t1 in TB:
        g = d[d.tb == t0]
        # unfolded UP-side (logit symmetric, folding would bias the intercept)
        b = logit_slope(g.up.values, g.y.values)
        ids = g.i.unique()
        grp = {k: v for k, v in g.groupby("i").indices.items()}
        bs = []
        for _ in range(reps):
            pick = rng.choice(ids, len(ids))
            ix = np.concatenate([grp[k] for k in pick])
            bs.append(logit_slope(g.up.values[ix], g.y.values[ix])[1])
        lo, hi = np.percentile(bs, [2.5, 97.5])
        brier = float(np.mean((g.y - g.up) ** 2))
        rows.append({"t": "%d-%d" % (t0, t1), "obs": len(g), "windows": len(ids),
                     "slope b": "%.3f [%.3f,%.3f]" % (b[1], lo, hi),
                     "intercept a": "%+.3f" % b[0], "Brier": round(brier, 4)})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- strategies
def state_masks(d):
    """Named candidate states, evaluated as 'buy <side> at first hit'.

    side 'fav' buys the favourite at q; 'dog' buys the underdog at 1-q;
    'fell' buys the side that fell over the lookback; 'rose' the riser."""
    m = {}
    for t0, _ in TB:
        for lo, hi in [(.5, .6), (.6, .7), (.7, .8), (.8, .9), (.9, .95), (.95, .98),
                       (.98, 1.0001)]:
            k = (d.tb == t0) & (d.q >= lo) & (d.q < hi)
            m["fav q[%.2f,%.2f) t%d" % (lo, min(hi, 1), t0)] = (k, "fav")
            m["dog q[%.2f,%.2f) t%d" % (lo, min(hi, 1), t0)] = (k, "dog")
    for lb in ("d30", "d60"):
        for thr in (0.05, 0.10, 0.20):
            for t0, _ in TB:
                k = (d[lb].abs() >= thr) & (d.tb == t0)
                m["fell>=%.2f/%s t%d" % (thr, lb, t0)] = (k, "fell_" + lb)
                m["rose>=%.2f/%s t%d" % (thr, lb, t0)] = (k, "rose_" + lb)
    return m


def side_q_won(g, side):
    if side == "fav":
        return g.q.values, g.won.values
    if side == "dog":
        return 1 - g.q.values, 1 - g.won.values
    lb = side.split("_")[1]
    up_fell = (g[lb] < 0).values
    if side.startswith("fell"):
        q = np.where(up_fell, g.up, 1 - g.up)
        w = np.where(up_fell, g.y, 1 - g.y)
    else:
        q = np.where(up_fell, 1 - g.up, g.up)
        w = np.where(up_fell, 1 - g.y, g.y)
    return q, w


def strategy_rows(d, days, idx_subset=None):
    rows = []
    for name, (mask, side) in state_masks(d).items():
        g = d[mask]
        if idx_subset is not None:
            g = g[g.i.isin(idx_subset)]
        if len(g) == 0:
            continue
        g = g.sort_values(["i", "s"]).groupby("i", as_index=False).first()
        if len(g) < 10:
            continue
        q, w = side_q_won(g, side)
        h = g.h.values
        r = {"state": name, "side": side, "windows": len(g),
             "per_day": round(len(g) / days, 1), "mean_px": round(float(q.mean()), 4),
             "win": round(float(w.mean()), 4), "resid": round(float((w - q).mean()), 4)}
        for lab, kw in (("ev095", {}), ("ev110", {"coef": 0.11}),
                        ("ev095_slip", {"slip": 0.01}),
                        ("ev110_cent", {"coef": 0.11, "cent": True}),
                        ("ev_fee0", {"coef": 0.0})):
            e = ev_cols(w, q, h, **kw)
            r[lab] = float(e.mean())
            r[lab + "_se"] = float(e.std(ddof=1) / np.sqrt(len(e)))
        a = np.clip(q + h, 0.001, 0.999)
        r["usd_day_q008"] = r["ev095"] * Q_ORDER * r["per_day"]
        r["ev_per_usd"] = r["ev095"] / float(a.mean())
        rows.append(r)
    return pd.DataFrame(rows)


def momentum_table(d):
    rows = []
    for lb in ("d30", "d60"):
        for lo, hi in ((0.05, 0.10), (0.10, 0.20), (0.20, 1.0)):
            for t0, t1 in [(0, 300)] + TB:
                g = d[(d[lb].abs() >= lo) & (d[lb].abs() < hi) & (d.s >= t0) & (d.s < t1)]
                if g.i.nunique() < 20:
                    continue
                q, w = side_q_won(g, "fell_" + lb)
                res = cluster_boot(w - q, g.i.values)
                fwd = np.where(g[lb] < 0, g.f30, -g.f30)  # forward drift of fallen side
                ok = ~np.isnan(fwd)
                fw = cluster_boot(fwd[ok], g.i.values[ok]) if ok.sum() > 20 else (np.nan,) * 3
                rows.append({"lookback": lb, "fell by": "[%.2f,%.2f)" % (lo, hi),
                             "t": "%d-%d" % (t0, t1), "obs": len(g),
                             "windows": g.i.nunique(), "fallen side px": round(float(q.mean()), 3),
                             "fallen side win": round(float(w.mean()), 3),
                             "resid (win-px) [95%]": "%+.4f [%+.4f,%+.4f]" % res,
                             "next-30s drift of fallen side": "%+.4f [%+.4f,%+.4f]" % fw})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pmus-outcome", action="store_true")
    ap.add_argument("--tag", default="intl")
    ap.add_argument("--shift", type=int, default=3)
    a = ap.parse_args()
    ws, y, mid, s0, info = load(a.pmus_outcome, a.shift)
    d = samples(ws, y, mid, s0)
    days = (ws.max() - ws.min() + 300) / 86400.0
    os.makedirs(EVID, exist_ok=True)
    out = open(os.path.join(EVID, "calibration_%s.md" % a.tag), "w")
    W = lambda s="": (out.write(s + "\n"), print(s))  # noqa: E731
    W("# BTC5m calibration (%s outcome) -- STATISTICAL REPLAY on proxy price path" % a.tag)
    W("windows %d, days %.2f, %s .. %s UTC, grid obs %d, info %s" % (
        len(ws), days, datetime.fromtimestamp(int(ws.min()), timezone.utc).isoformat()[:16],
        datetime.fromtimestamp(int(ws.max()), timezone.utc).isoformat()[:16], len(d), info))
    W("UP base rate %.4f" % y.mean())
    W("\n## Calibration slope (logit(P) = a + b logit(price)); b > 1 = market under-confident\n")
    W(md_table(slope_table(d)))
    ct = calib_table(d)
    ct.to_csv(os.path.join(EVID, "calib_cells_%s.csv" % a.tag), index=False)
    W("\n## Favourite calibration by time bucket x favourite price (folded)\n")
    W(md_table(ct[[c for c in ct.columns if not c.startswith("_")]]))
    mt = momentum_table(d)
    W("\n## Momentum / mean reversion: side that FELL over the lookback\n")
    W(md_table(mt))
    mt.to_csv(os.path.join(EVID, "momentum_%s.csv" % a.tag), index=False)
    # strategies + OOS
    order = np.argsort(ws)
    half = len(order) // 2
    first, second = set(order[:half].tolist()), set(order[half:].tolist())
    d1 = (ws[order[half - 1]] - ws[order[0]] + 300) / 86400.0
    d2 = (ws[order[-1]] - ws[order[half]] + 300) / 86400.0
    sa = strategy_rows(d, days)
    s1 = strategy_rows(d, d1, first).set_index("state")
    s2 = strategy_rows(d, d2, second).set_index("state")
    sa = sa.set_index("state")
    sa["IS_ev095"] = s1.ev095
    sa["OOS_ev095"] = s2.ev095
    sa["OOS_ev095_se"] = s2.ev095_se
    sa["OOS_windows"] = s2.windows
    sa["selected_IS"] = ((s1.ev095 > 0) & (s1.windows >= 30)).reindex(sa.index).fillna(False).astype(bool)
    sa = sa.reset_index()
    sa.to_csv(os.path.join(EVID, "strategies_%s.csv" % a.tag), index=False, float_format="%.5f")
    pos = sa[sa.ev095 > 0].sort_values("ev095", ascending=False)
    W("\n## First-hit taker states with POSITIVE full-sample EV (0.095 fee, PMUS half-spread)\n")
    W("states tested: %d; positive: %d (expected ~half by chance if EV~0; many are"
      " negatively priced by fees)" % (len(sa), len(pos)))
    cols = ["state", "windows", "per_day", "mean_px", "win", "resid", "ev095", "ev095_se",
            "usd_day_q008", "ev_per_usd",
            "ev110", "ev095_slip", "ev110_cent", "ev_fee0", "IS_ev095", "OOS_ev095", "OOS_ev095_se",
            "selected_IS"]
    W(md_table(pos[cols].round(4)))
    sel = sa[sa.selected_IS]
    W("\n## Out-of-sample: states selected on FIRST half (EV>0, >=30 windows), "
      "scored on SECOND half\n")
    W("selected %d; OOS EV>0: %d; OOS EV > 2 SE: %d; mean OOS EV of selected %+.4f" % (
        len(sel), int((sel.OOS_ev095 > 0).sum()),
        int((sel.OOS_ev095 > 2 * sel.OOS_ev095_se).sum()),
        float(sel.OOS_ev095.mean()) if len(sel) else float("nan")))
    W(md_table(sel[["state", "IS_ev095", "OOS_ev095", "OOS_ev095_se", "OOS_windows",
                    "per_day"]].round(4)))
    out.close()
    d.to_pickle(os.path.join(HIST, "samples_%s.pkl" % a.tag))


if __name__ == "__main__":
    main()
