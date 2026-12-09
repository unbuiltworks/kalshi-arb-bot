#!/usr/bin/env python3
"""Recorder ladder-cap check: share of BTC5m ladder emissions at the cap and
estimated ladder rows lost, from saved Railway `get-logs` dumps.

OFFLINE AND READ-ONLY. Input files are the JSON that the read-only
`get-logs` call returns ({"deploy": [{"timestamp", "message"}, ...]}),
filtered on PMUS_LADDER_ROWS. It opens no socket and reads no credential.

Method (the same as the 2026-12-08 measurement, 92% of emissions at cap,
12.8% of rows lost at cap 40):
  * per market, emissions are ordered by their earliest row time `t`;
  * for each consecutive pair (prev, cur): if cur has fewer rows than its
    `cap_per_market`, demand = rows (nothing lost); otherwise demand =
    rows + density * gap, where density = (rows - 1) / (max t - min t) of
    cur and gap = max(0, min t of cur - max t of prev) is the stretch the
    truncation dropped;
  * at cap = fraction of pairs whose emission hit the cap;
    rows lost = sum(max(0, demand - cap)) / sum(demand).
Rows lost is an ESTIMATE (density extrapolation), not a count; it reads
about one row high per capped emission (gap measured endpoint to endpoint),
the same bias as the baseline it is compared with.

Pass: at-cap fraction < --max-at-cap (default 0.01) over at least
--min-pairs pairs. Exit 0 pass, 2 fail, 3 no data.

  python3 tools/check_recorder_ladder_cap.py --before b1.json --after a1.json a2.json
  python3 tools/check_recorder_ladder_cap.py a1.json          # after only
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys


def entries(paths):
    seen = set()
    for p in paths:
        try:
            with open(p) as fh:
                doc = json.load(fh)
        except Exception as e:                            # noqa: BLE001
            print(f"WARN unreadable {p}: {e}", file=sys.stderr)
            continue
        for e in doc.get("deploy", []):
            m = e.get("message", "")
            k = (e.get("timestamp"), hashlib.sha1(m.encode()).hexdigest())
            if k in seen:
                continue
            seen.add(k)
            yield e.get("timestamp"), m


def measure(paths, want=lambda s: "updown-5m" in s, caps=(40, 80, 120, 160)):
    per = collections.defaultdict(list)
    lines = bad = 0
    nbytes = 0
    caps_seen = collections.Counter()
    for _, m in entries(paths):
        if not m.startswith("PMUS_LADDER_ROWS"):
            continue
        lines += 1
        nbytes += len(m)
        try:
            b = json.loads(m[m.index("{"):])
        except Exception:                                 # noqa: BLE001
            bad += 1
            continue
        cap = int(b.get("cap_per_market") or 0)
        for slug, rows in (b.get("markets") or {}).items():
            if not want(slug) or not rows:
                continue
            ts = [float(r["t"]) for r in rows]
            per[slug].append((min(ts), max(ts), len(rows), cap))
            caps_seen[cap] += 1
    demand, pairs, capped = [], 0, 0
    lost = 0.0
    for L in per.values():
        L.sort()
        for a, b in zip(L, L[1:]):
            pairs += 1
            n, cap = b[2], b[3]
            if cap <= 0 or n < cap:
                demand.append(float(n))
                continue
            capped += 1
            span = b[1] - b[0]
            dens = (n - 1) / span if span > 0 else 0.0
            d = n + dens * max(0.0, b[0] - a[1])
            demand.append(d)
            lost += max(0.0, d - cap)
    tot = sum(demand) or 0.0
    s = sorted(demand)
    q = (lambda p: round(s[min(len(s) - 1, int(p * len(s)))], 1)) if s else (lambda p: None)
    return {
        "ladder_lines": lines, "unparseable_lines": bad,
        "bytes_per_line_mean": round(nbytes / lines, 1) if lines else None,
        "markets": len(per), "pairs": pairs, "pairs_at_cap": capped,
        "at_cap_fraction": round(capped / pairs, 5) if pairs else None,
        "rows_lost_fraction_est": round(lost / tot, 5) if tot else None,
        "cap_per_market_seen": dict(caps_seen),
        "demand_est": {"p50": q(.5), "p90": q(.9), "p99": q(.99),
                       "max": round(s[-1], 1) if s else None},
        "what_if_rows_lost_fraction": {
            str(c): (round(sum(max(0.0, x - c) for x in demand) / tot, 5)
                     if tot else None) for c in caps},
        "label": "rows lost is an ESTIMATE by density extrapolation; "
                 "what_if values are lower bounds where the current cap "
                 "already truncated demand",
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("after", nargs="*", help="dumps after the change")
    ap.add_argument("--before", nargs="*", default=[])
    ap.add_argument("--max-at-cap", type=float, default=0.01)
    ap.add_argument("--min-pairs", type=int, default=100)
    ap.add_argument("--all-markets", action="store_true",
                    help="all ladder markets, not only BTC 5m")
    a = ap.parse_args(argv)
    want = (lambda s: True) if a.all_markets else (lambda s: "updown-5m" in s)
    out = {}
    if a.before:
        out["before"] = measure(a.before, want)
    after = measure(a.after, want)
    out["after"] = after
    if not after["pairs"]:
        out["verdict"] = "NO_DATA"
        code = 3
    else:
        ok = (after["pairs"] >= a.min_pairs
              and after["at_cap_fraction"] < a.max_at_cap
              and after["unparseable_lines"] == 0)
        out["verdict"] = "PASS" if ok else "FAIL"
        code = 0 if ok else 2
    out["criteria"] = (f"after: >= {a.min_pairs} emission pairs, at-cap "
                       f"fraction < {a.max_at_cap}, no unparseable line")
    print(json.dumps(out, indent=1))
    return code


if __name__ == "__main__":
    sys.exit(main())
