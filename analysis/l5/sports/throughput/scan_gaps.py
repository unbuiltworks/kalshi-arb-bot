"""List the holes in two-venue recordings (public market data only).

    python3 analysis/l5/sports/throughput/scan_gaps.py [gap_s] FILE...

GLOBAL hole: no row for ANY market for more than gap_s (the recorder was
down or between slices). PER-MARKET holes: one market's rows stop for more
than gap_s while it is still open before and after (counted, and the
longest listed). The replay voids resting bids at every per-market hole
(pmus_directional_backtest.Market._gap_guard)."""
import datetime as dt
import gzip
import json
import sys
from collections import defaultdict


def z(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime(
        "%m-%d %H:%M:%S")


def scan(paths, gap):
    ts = defaultdict(list)
    for p in paths:
        op = gzip.open if p.endswith(".gz") else open
        with op(p, "rt") as fh:
            for line in fh:
                if not line.startswith("{") or '"games"' in line[:12]:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if "slug" not in r or r.get("ub") is None or \
                        r.get("ua") is None:
                    continue
                ts[r["slug"]].append(float(r.get("tu") or r.get("ti")))
    allt = sorted(t for v in ts.values() for t in v)
    if not allt:
        return None
    glob = [(a, b) for a, b in zip(allt, allt[1:]) if b - a > gap]
    per, n_m = [], 0
    for s, v in ts.items():
        v.sort()
        g = [(a, b) for a, b in zip(v, v[1:]) if b - a > gap]
        own = [x for x in g if not any(a - 5 <= x[0] and x[1] <= b + 5
                                       for a, b in glob)]
        if g:
            n_m += 1
        per += [(b - a, s, a, b) for a, b in own]
    per.sort(reverse=True)
    rec = sum(min(b - a, gap) for a, b in zip(allt, allt[1:])
              if b - a <= gap)
    return {"markets": len(ts), "rows": len(allt),
            "first": z(allt[0]), "last": z(allt[-1]),
            "span_h": round((allt[-1] - allt[0]) / 3600, 2),
            "recorded_h": round(rec / 3600, 2),
            "global_holes": [(z(a), z(b), round((b - a) / 60, 1))
                             for a, b in glob],
            "markets_with_a_hole": n_m,
            "per_market_holes_outside_global": len(per),
            "longest_per_market": [(round(d / 60, 1), s, z(a), z(b))
                                   for d, s, a, b in per[:5]]}


if __name__ == "__main__":
    a = sys.argv[1:]
    gap = 60.0
    try:
        gap = float(a[0])
        a = a[1:]
    except (ValueError, IndexError):
        pass
    print(json.dumps(scan(a, gap), indent=1))
