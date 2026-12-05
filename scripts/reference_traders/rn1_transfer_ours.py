#!/usr/bin/env python3
"""Do RN1's ex-ante markout separators exist on OUR live sports fills (14-30 Nov)? (live-settled)

For each of our fill parts (labelled as in rn1_vs_ours.py) the bot's own quote event series
(events.jsonl.gz, YES bid/ask on jump/order/selection rows; jump-biased, up to 120 s stale) gives:
  mom300   mid of the bought side at t-1 minus at t-300 (each quote <= 600 s old)
  spread   ask - bid at the fill (quote <= 120 s old)
Settled value per contract at the public settlementPx. 90% CI: market bootstrap. Halves: the
blocker report's split (17 Nov 23:19Z). Fewer than 30 markets in a cell = not evidence.

usage: rn1_transfer_ours.py <fills.json> <settlement.json> <markets.json> <events.jsonl.gz> <out.txt>
"""
import bisect
import datetime as dt
import gzip
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rn1_vs_ours import our_parts  # noqa: E402


def T(s):
    return dt.datetime.fromisoformat(s).timestamp()


def main():
    fills_p, settle_p, markets_p, ev_p, out = sys.argv[1:6]
    parts = our_parts(fills_p, settle_p, markets_p)
    ev = {}
    for ln in gzip.open(ev_p, "rt"):
        d = json.loads(ln)
        q = []
        for e in d["events"]:
            try:
                b, a = float(e["bid"]), float(e["ask"])
            except (KeyError, TypeError, ValueError):
                continue
            if 0 < b < a < 1:
                q.append((T(e["t"]), b, a))
        q.sort()
        ev[d["slug"]] = q

    def quote(slug, t, maxage):
        q = ev.get(slug)
        if not q:
            return None
        j = bisect.bisect_right([x[0] for x in q], t) - 1
        if j < 0 or t - q[j][0] > maxage:
            return None
        return q[j]
    for r in parts:
        t = T(r["t"])
        r["mom"] = np.nan
        r["spread"] = np.nan
        q0 = quote(r["slug"], t, 120)
        if q0:
            r["spread"] = q0[2] - q0[1]
        a, b = quote(r["slug"], t - 1, 600), quote(r["slug"], t - 300, 600)
        if a and b:
            m = (a[1] + a[2]) / 2 - (b[1] + b[2]) / 2
            r["mom"] = m if r["side"] == "YES" else -m
    up = [r for r in parts if r["grp"] == "UP"]
    lines = ["OUR live sports fills (live-settled): RN1's ex-ante separators applied to our IMB_UP fills.",
             f"IMB_UP parts {len(up)}; with momentum {sum(1 for r in up if not np.isnan(r['mom']))}; "
             f"with spread {sum(1 for r in up if not np.isnan(r['spread']))}", ""]
    rng = np.random.default_rng(3)

    def cell(nm, rows):
        if not rows:
            lines.append(f"  {nm:34s} n 0")
            return
        slugs = sorted({r["slug"] for r in rows})
        ix = {s: i for i, s in enumerate(slugs)}
        V = np.zeros(len(slugs))
        S = np.zeros(len(slugs))
        for r in rows:
            V[ix[r["slug"]]] += r["v"]
            S[ix[r["slug"]]] += r["sh"]
        e = 100 * V.sum() / S.sum()
        bs = []
        for _ in range(1000):
            j = rng.integers(0, len(slugs), len(slugs))
            bs.append(100 * V[j].sum() / max(1e-9, S[j].sum()))
        h = {}
        for hh in ("H1", "H2"):
            rr = [r for r in rows if r["half"] == hh]
            h[hh] = 100 * sum(r["v"] for r in rr) / sum(r["sh"] for r in rr) if rr else float("nan")
        lines.append(f"  {nm:34s} contracts {S.sum():7.1f} mkts {len(slugs):4d} c/ct {e:+7.2f} "
                     f"[{np.percentile(bs,5):+7.2f},{np.percentile(bs,95):+7.2f}] H1 {h['H1']:+7.2f} H2 {h['H2']:+7.2f}")
    lines.append("A. momentum of the bought side over the 300 s before the fill")
    for lo, hi, nm in ((-1, -0.02, "fell >= 2c"), (-0.02, -0.005, "fell 0.5-2c"), (-0.005, 0.005, "flat"),
                       (0.005, 0.02, "rose 0.5-2c"), (0.02, 1, "rose >= 2c")):
        cell(nm, [r for r in up if lo < r["mom"] <= hi])
    cell("unknown", [r for r in up if np.isnan(r["mom"])])
    lines.append("")
    lines.append("B. spread at the fill (bot's own quote, <= 120 s old)")
    for lo, hi, nm in ((-1, 0.0151, "<=1c"), (0.0151, 0.0251, "2c"), (0.0251, 0.0451, "3-4c"), (0.0451, 1, ">=5c")):
        cell(nm, [r for r in up if lo < r["spread"] <= hi])
    cell("unknown", [r for r in up if np.isnan(r["spread"])])
    open(out, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
