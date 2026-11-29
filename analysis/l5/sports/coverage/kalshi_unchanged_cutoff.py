#!/usr/bin/env python3
"""READ-ONLY: how often an in-play Kalshi tennis top of book stays unchanged
past a cutoff, and the coverage the cutoff removes (29 Nov 2026 review).

Input: tri-venue sampler frames (rows with slug, tk/kb/ka/kbq/kaq/kv Kalshi,
ub/ua US, ib/ia intl, lv/per state), ~3 s per market.
Each frame is weighted by the seconds to the market's next frame (cap 10 s).
"Fair-available" = the Kalshi gates of src/pmus_tennis_kalshi.fair pass and
the frozen-while-US-moved rule (30 s, 1c) does not refuse. "Edge-passing" =
fair-available and the side's 2c-edge maker limit (YES: lo - 2c, NO:
1 - hi - 2c, floored to the cent) is at or above the US touch.
usage: kalshi_unchanged_cutoff.py FRAMES.jsonl... [--league atp]
"""
import json
import math
import sys
from collections import defaultdict

CUTS = (60, 120, 180, 300)


def gates(r):
    try:
        b, a, bq, aq = r["kb"], r["ka"], r["kbq"], r["kaq"]
        ub, ua = r["ub"], r["ua"]
    except KeyError:
        return None
    if None in (b, a, bq, aq, ub, ua) or not (0 < b < a < 1):
        return None
    sp = a - b
    if sp > 0.03 + 1e-9 or min(bq, aq) < 100:
        return None
    mid = (a + b) / 2
    if not 0.05 <= mid <= 0.95 or not ua > ub:
        return None
    if abs((ub + ua) / 2 - mid) > 0.10 + 1e-9:
        return None
    band = max(sp / 2, 0.005)
    return mid - band, mid + band


def edge_sides(lo, hi, ub, ua):
    out = []
    if math.floor((lo - 0.02) * 100 + 1e-6) / 100 >= ub - 1e-9:
        out.append("YES")
    if math.floor((1 - hi - 0.02) * 100 + 1e-6) / 100 >= round(1 - ua, 4) - 1e-9:
        out.append("NO")
    return out


def main(argv):
    league = "atp"
    files = [a for a in argv if not a.startswith("--")]
    if "--league" in argv:
        league = argv[argv.index("--league") + 1]
        files = [f for f in files if f != league]
    rows = defaultdict(list)
    for f in files:
        for line in open(f):
            r = json.loads(line)
            s = r.get("slug") or ""
            if s.startswith("aec-%s-" % league) and r.get("tk"):
                rows[s].append(r)
    acc = defaultdict(float)
    runs = []                      # completed unchanged-run lengths (in play)
    for s, rs in rows.items():
        rs.sort(key=lambda r: r["tk"])
        sig = chg = None
        ref_um = None
        for i, r in enumerate(rs):
            nxt = rs[i + 1]["tk"] if i + 1 < len(rs) else r["tk"] + 3
            w = max(0.0, min(10.0, nxt - r["tk"]))
            ks = (r.get("kb"), r.get("ka"), r.get("kbq"), r.get("kaq"),
                  r.get("kv"))
            try:
                um = (r["ub"] + r["ua"]) / 2
            except (KeyError, TypeError):
                um = None
            if ks != sig:
                if sig is not None and inplay_prev:
                    runs.append(r["tk"] - chg)
                sig, chg, ref_um = ks, r["tk"], um
            per = str(r.get("per") or "").upper()
            inplay = bool(r.get("lv")) and per not in ("", "NS") and \
                not r.get("en") and r.get("kst") in ("active", "open")
            inplay_prev = inplay
            if not inplay:
                continue
            still = r["tk"] - chg
            acc["inplay_s"] += w
            for c in CUTS:
                if still > c:
                    acc["unch_gt_%d_s" % c] += w
            g = gates(r)
            if g is None:
                continue
            frozen = still > 30 and um is not None and ref_um is not None \
                and abs(um - ref_um) >= 0.01 - 1e-9   # frozen-while-moved
            intl_missing = r.get("ib") is None or r.get("ia") is None or \
                not (r.get("ia") or 0) > (r.get("ib") or 0)
            es = edge_sides(g[0], g[1], r["ub"], r["ua"])
            for scope, ok in (("all", not frozen),
                              ("intl_missing", intl_missing and not frozen),
                              ("without_frozen_rule", True)):
                if not ok:
                    continue
                acc[scope + "_fair_side_s"] += 2 * w
                acc[scope + "_edge_side_s"] += len(es) * w
                for c in CUTS:
                    if still > c:
                        acc[scope + "_fair_side_s_gt_%d" % c] += 2 * w
                        acc[scope + "_edge_side_s_gt_%d" % c] += len(es) * w
    out = {"league": league, "markets": len(rows),
           "inplay_market_hours": round(acc["inplay_s"] / 3600, 2)}
    ip = acc["inplay_s"] or 1
    out["inplay_share_unchanged"] = {
        ">%ds" % c: round(acc["unch_gt_%d_s" % c] / ip, 4) for c in CUTS}
    for scope in ("all", "intl_missing", "without_frozen_rule"):
        f, e = acc[scope + "_fair_side_s"], acc[scope + "_edge_side_s"]
        out[scope] = {
            "fair_side_s": round(f), "edge_side_s": round(e),
            "fair_removed_share": {">%ds" % c: round(
                acc[scope + "_fair_side_s_gt_%d" % c] / (f or 1), 4)
                for c in CUTS},
            "edge_removed_share": {">%ds" % c: round(
                acc[scope + "_edge_side_s_gt_%d" % c] / (e or 1), 4)
                for c in CUTS}}
    runs.sort()
    out["unchanged_runs"] = {
        "n": len(runs),
        "gt_60": sum(1 for x in runs if x > 60),
        "gt_300": sum(1 for x in runs if x > 300),
        "p50_s": runs[len(runs) // 2] if runs else None,
        "p95_s": runs[int(len(runs) * .95)] if runs else None,
        "max_s": round(runs[-1], 1) if runs else None}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
