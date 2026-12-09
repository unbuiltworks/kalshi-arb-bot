"""Hourly books: how close is third-party depth inside Max Spread to Target Size, by asset and minute of the hour?
Looks for moments when a few of our contracts would tip a book into qualifying. BOOK STATE ONLY.
usage: an_hourly_near_target.py <out.json> <books.jsonl[,more]>"""
import sys, json, gzip, collections, statistics as st, datetime as dt
PROG = {"btc": (5000, 0.03, 25), "eth": (1000, 0.05, 8), "sol": (1000, 0.05, 8), "xrp": (1000, 0.05, 8)}
def opn(p): return gzip.open(p, "rt") if p.endswith(".gz") else open(p)
rows = collections.defaultdict(list)
for path in sys.argv[2].split(","):
    for l in opn(path):
        r = json.loads(l)
        if r.get("err") or "-updown-1h-" not in r["slug"] or not r.get("bids") or not r.get("offers"): continue
        a = {"cpc-btc": "btc", "cpceth-eth": "eth", "cpcsol-sol": "sol", "cpcxrp-xrp": "xrp"}[r["slug"].split("-updown-")[0]]
        tgt, ms, pool = PROG[a]
        bb = max(x[0] for x in r["bids"]); ba = min(x[0] for x in r["offers"])
        if bb >= ba: continue
        # best case for qualification: the widest pair of price levels 2 x maxSpread apart that holds the most on the THINNER side
        best = (0.0, 0.0, 0.0)
        lo = round(bb - 2 * ms, 2)
        k = 0
        while True:
            pb = round(bb - 0.01 * k, 2)
            if pb < lo - 1e-9 or pb <= 0: break
            pa = round(pb + 2 * ms, 2)
            db = sum(q for p, q in r["bids"] if p >= pb - 1e-9); da = sum(q for p, q in r["offers"] if p <= pa + 1e-9)
            if min(db, da) > best[0]: best = (min(db, da), db, da)
            k += 1
        minute = dt.datetime.fromtimestamp(r["t"], dt.timezone.utc).minute
        mid = (bb + ba) / 2
        rows[a].append((minute, best[0] / tgt, best[1] / tgt, best[2] / tgt, max(0, tgt - best[1]) + max(0, tgt - best[2]), abs(mid - 0.5), r["slug"]))
out = {}
for a, xs in sorted(rows.items()):
    n = len(xs); f = [x[1] for x in xs]
    d = {"samples": n, "windows": len({x[6] for x in xs}), "target": PROG[a][0],
         "thinner_side_frac_of_target": {"median": round(st.median(f), 3), "p90": round(sorted(f)[int(0.9 * n)], 3), "max": round(max(f), 3)},
         "share_of_samples_at_or_above": {str(t): round(sum(1 for v in f if v >= t) / n, 4) for t in (0.5, 0.7, 0.9, 1.0)},
         "one_side_at_or_above_0.9": {"bid": round(sum(1 for x in xs if x[2] >= 0.9) / n, 4), "ask": round(sum(1 for x in xs if x[3] >= 0.9) / n, 4)},
         "contracts_to_add_both_sides_median": round(st.median(x[4] for x in xs)), "contracts_to_add_min": round(min(x[4] for x in xs)),
         "by_minute": {}}
    for lo_, hi_ in ((0, 10), (10, 20), (20, 30), (30, 46), (46, 59), (59, 60)):
        b = [x for x in xs if lo_ <= x[0] < hi_]
        if b: d["by_minute"]["%02d-%02d" % (lo_, hi_)] = {"n": len(b), "thinner_frac_median": round(st.median(x[1] for x in b), 3), "max": round(max(x[1] for x in b), 3),
                                                              "ge_0.5": round(sum(1 for x in b if x[1] >= 0.5) / len(b), 3), "abs_mid_minus_half_median": round(st.median(x[5] for x in b), 3),
                                                              "to_add_median": round(st.median(x[4] for x in b))}
    out[a] = d
json.dump(out, open(sys.argv[1], "w"), indent=1)
for a, d in out.items():
    print(a, "n", d["samples"], "win", d["windows"], d["thinner_side_frac_of_target"], d["share_of_samples_at_or_above"], "1side>=.9", d["one_side_at_or_above_0.9"], "add med/min", d["contracts_to_add_both_sides_median"], d["contracts_to_add_min"])
    for k, v in d["by_minute"].items(): print("    ", k, v)
