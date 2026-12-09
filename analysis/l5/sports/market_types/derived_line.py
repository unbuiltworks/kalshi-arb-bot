"""THEORETICAL validation of a derived fair for a line the international venue does not list:
leave-one-out probit interpolation between the two ADJACENT listed lines of the same family
(normal margin / total model, mu and sigma solved from the neighbours), compared with the
held-out line's own international mid. Snapshot data (public gamma), two-sided books <= 4c wide,
mids within 0.08..0.92. usage: derived_line.py intl_events.json"""
import json, sys, collections
from statistics import NormalDist
N = NormalDist()
d = json.load(open(sys.argv[1])); res = collections.defaultdict(list)
for ev, v in d.items():
    if not isinstance(v, list) or not v: continue
    fam = collections.defaultdict(list)
    for m in v[0].get("markets") or []:
        t = m.get("sportsMarketType")
        if t not in ("spreads", "totals") or m.get("closed") or m.get("line") is None: continue
        b, a = m.get("bestBid"), m.get("bestAsk")
        if b is None or a is None or not (0 < b < a < 1) or a - b > 0.04: continue
        mid = (a + b) / 2
        if not 0.08 <= mid <= 0.92: continue
        x = float(m["line"]); key = t
        if t == "spreads":   # express every spread as P(home margin > x)
            home = "-spread-home-" in m["slug"]
            x, mid = (abs(x), mid) if home else (-abs(x), 1 - mid)
        fam[key].append((x, mid, a - b))
    for key, rows in fam.items():
        rows.sort()
        for i in range(1, len(rows) - 1):
            (x0, p0, _), (x1, p1, w1), (x2, p2, _) = rows[i - 1], rows[i], rows[i + 1]
            if x2 - x0 > (4 if ev.startswith("nhl") else 14) or x0 == x1 or x1 == x2: continue
            z0, z2 = N.inv_cdf(p0), N.inv_cdf(p2)
            z1 = z0 + (z2 - z0) * (x1 - x0) / (x2 - x0)
            res[(ev.split("-")[0], key)].append((abs(N.cdf(z1) - p1), x2 - x0, w1))
print("sport kind      n   gap(pts) median   p75    p90    p95    max   share<=0.5c  share<=1c")
for k in sorted(res):
    e = sorted(x[0] for x in res[k]); n = len(e); q = lambda f: e[min(n - 1, int(f * n))]
    g = sorted(x[1] for x in res[k])[n // 2]
    print("%-5s %-8s %4d  %6.1f  %.4f %.4f %.4f %.4f %.4f   %.2f        %.2f" % (k[0], k[1], n, g, q(.5), q(.75), q(.9), q(.95), e[-1],
          sum(1 for x in e if x <= .005) / n, sum(1 for x in e if x <= .01) / n))
