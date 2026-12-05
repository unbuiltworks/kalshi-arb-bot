#!/usr/bin/env python3
"""How well does the international proxy path stand in for OUR PMUS book?

(1) Price: for every step of our live PMUS BTC5m windows
    (scratchpad/opening_study3/steps.csv.gz: slug, t, bid, ask of UP) compare
    PMUS UP mid with the international proxy mid at the same second
    (paths.npz), and the PMUS mid with the proxy mid lagged/led by k seconds.
(2) Outcome: PMUS gateway settlement vs international settlement for every
    window known on both venues (BRTI 60-print average vs Chainlink 60 s TWAP).
(3) A direct (small-n) PMUS calibration check on the live steps with PMUS
    outcomes: favourite residual by time bucket.
LABEL: research comparison; no fills, no P&L.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from calibrate import pmus_outcomes  # noqa: E402
from common import EVID, HIST, SCR, cluster_boot, md_table  # noqa: E402


def ws_of(slug):
    return int(datetime.strptime(slug[-16:-1], "%Y-%m-%d-%H%M")
               .replace(tzinfo=timezone.utc).timestamp())


def main():
    z = np.load(os.path.join(HIST, "paths.npz"))
    ws, mid, s0, yi = z["ws"], z["mid"], int(z["s0"]), z["up_won"]
    pos = {int(w): k for k, w in enumerate(ws)}
    st = pd.read_csv(os.path.join(SCR, "opening_study3", "steps.csv.gz"))
    st = st[st.slug.astype(str).str.startswith("cpc-btc-updown-5m-")]
    st = st[(st.bid > 0) & (st.ask < 1) & st.bid.notna() & st.ask.notna()].copy()
    st["ws"] = st.slug.map(ws_of)
    st["pm"] = (st.bid + st.ask) / 2
    st["s"] = st.t.round().astype(int)
    st = st[st.ws.isin(pos) & (st.s >= 0) & (st.s <= 300)]
    lines = []
    W = lines.append
    W("# PMUS live book vs international proxy path (research comparison)\n")

    def proxy(r, lag=0):
        k = r.s - lag - s0
        if k < 0 or k >= mid.shape[1]:
            return np.nan
        return float(mid[pos[r.ws], k])
    st["im"] = [proxy(r) for r in st.itertuples()]
    ok = st.im.notna()
    d = st[ok]
    diff = d.pm - d.im
    W("steps compared: %d in %d windows (of %d live steps)" % (len(d), d.slug.nunique(), len(st)))
    W("PMUS mid - proxy mid: mean %+.4f, median %+.4f, MAD %.4f, |diff|<=1c %.1f%%, "
      "<=2c %.1f%%, <=5c %.1f%%, corr %.4f" % (
          diff.mean(), diff.median(), diff.abs().mean(), 100 * (diff.abs() <= .0101).mean(),
          100 * (diff.abs() <= .0201).mean(), 100 * (diff.abs() <= .0501).mean(),
          np.corrcoef(d.pm, d.im)[0, 1]))
    tb = pd.cut(d.s, [0, 60, 120, 180, 240, 301], right=False)
    W("\nby time bucket (mean |PMUS - proxy|):")
    W(md_table(d.assign(ad=diff.abs(), df=diff).groupby(tb, observed=True)
               .agg(n=("ad", "size"), mean_abs=("ad", "mean"), mean=("df", "mean"))
               .round(4).reset_index()))
    W("\nlead/lag: mean |PMUS mid(t) - proxy mid(t - k)| (k>0: proxy earlier)")
    for k in (-10, -5, -3, -2, -1, 0, 1, 2, 3, 5, 10):
        im = np.array([proxy(r, k) for r in d.itertuples()])
        g = ~np.isnan(im)
        W("  k=%+3d s: mean|diff| %.4f (n=%d)" % (k, np.mean(np.abs(d.pm.values[g] - im[g])), g.sum()))
    # (2) outcome concordance
    po = pmus_outcomes()
    both = [(po[w], int(yi[pos[w]])) for w in po if w in pos]
    if both:
        a = np.array(both)
        W("\noutcome concordance PMUS (BRTI) vs international (Chainlink): %d / %d = %.4f "
          "(windows known on both)" % (int((a[:, 0] == a[:, 1]).sum()), len(a),
                                       float(np.mean(a[:, 0] == a[:, 1]))))
        W("PMUS UP rate %.4f, intl UP rate %.4f on the overlap" % (a[:, 0].mean(), a[:, 1].mean()))
    # (3) small-n direct PMUS check
    st["y"] = st.ws.map(lambda w: po.get(int(w), np.nan))
    e = st[st.y.notna()].copy()
    e["q"] = np.where(e.pm >= .5, e.pm, 1 - e.pm)
    e["won"] = np.where(e.pm >= .5, e.y, 1 - e.y)
    e["tb"] = pd.cut(e.s, [0, 60, 120, 180, 240, 301], right=False)
    W("\nDIRECT PMUS check on our live steps (PMUS mid, PMUS outcome; %d windows): "
      "favourite residual won - q" % e.slug.nunique())
    rows = []
    for k, g in e.groupby("tb", observed=True):
        rows.append({"t": str(k), "steps": len(g), "windows": g.slug.nunique(),
                     "mean_q": round(g.q.mean(), 3),
                     "resid [95% CI]": "%+.4f [%+.4f,%+.4f]" % cluster_boot(
                         (g.won - g.q).values, g.slug.values)})
    rows.append({"t": "ALL", "steps": len(e), "windows": e.slug.nunique(),
                 "mean_q": round(e.q.mean(), 3),
                 "resid [95% CI]": "%+.4f [%+.4f,%+.4f]" % cluster_boot(
                     (e.won - e.q).values, e.slug.values)})
    W(md_table(pd.DataFrame(rows)))
    txt = "\n".join(lines)
    os.makedirs(EVID, exist_ok=True)
    open(os.path.join(EVID, "venue_comparison.md"), "w").write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
