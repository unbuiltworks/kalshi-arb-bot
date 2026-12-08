"""Evaluate pre-registered opening filters (see PREREGISTRATION.md). Aggregates only."""
import json, math, statistics as st, sys, itertools, random
X = json.load(open(sys.argv[1]))
seen = set(); anchors = []
for x in sorted(X, key=lambda x: (x["window"], x["t_in_window"])):
    if x["filled"] and x["window"] not in seen:
        seen.add(x["window"]); x["anchor"] = True; anchors.append(x)
TRAIN = {"C1630", "C1845"}; TEST = {"C2105"}
NW = {"C1630": 12, "C1845": 12, "C2105": 12}
str_ = [a for a in anchors if not a["completed"]]; comp = [a for a in anchors if a["completed"]]
F = ["t_in_window", "price", "spread", "imb1", "imb4", "tape_age", "lane_quote_age", "depth_bid4", "depth_ask4",
     "dmid_1s", "dmid_5s", "dmid_15s", "dmid_30s", "flow_1s", "flow_5s", "flow_15s", "flow_30s",
     "dA_1s_our", "dA_5s_our", "dA_15s_our", "dA_30s_our", "dist_our", "dist_raw_our", "raw_minus_avg_our",
     "fv_mean_minus_avg_our", "p_fv", "p_now"]


def rank_p(a, b, n=20000, seed=7):
    """two-sided permutation p for difference in means"""
    a = [v for v in a if v is not None]; b = [v for v in b if v is not None]
    if not a or not b: return None
    obs = abs(st.mean(a) - st.mean(b)); pool = a + b; r = random.Random(seed); k = 0
    for _ in range(n):
        r.shuffle(pool)
        if abs(st.mean(pool[:len(a)]) - st.mean(pool[len(a):])) >= obs: k += 1
    return (k + 1) / (n + 1)


print("## 1-2. Stranded (n=%d) vs completed (n=%d) anchors at creation" % (len(str_), len(comp)))
print("| feature | stranded mean | stranded values | completed mean | completed median | perm p |\n|---|---|---|---|---|---|")
for f in F:
    a = [x.get(f) for x in str_]; b = [x.get(f) for x in comp if x.get(f) is not None]
    av = [v for v in a if v is not None]
    print(f"| {f} | {st.mean(av):+.3f} | {', '.join('%.3g' % v if v is not None else '-' for v in a)} | "
          f"{st.mean(b):+.3f} | {st.median(b):+.3f} | {rank_p(av, b):.3f} |")
print("\nStranded detail (no ids): campaign window side price t_in_window min_pair_ask won_side residual")
for x in str_:
    print(f"- {x['campaign']} {x['window']} {x['side']} px {x['price']} t {x['t_in_window']} minpair {x['min_pair_ask']} "
          f"won {x['won_side']} residual {x['residual']:+.4f} p_fv {x['p_fv']:.3f} p_now {x['p_now']:.3f}")
print(f"\nwon_side: stranded {sum(x['won_side'] for x in str_)}/{len(str_)}, completed {sum(x['won_side'] for x in comp)}/{len(comp)}")

# ---- 4. lag test: nowcast already against us while FV not
def lag_against(x, thr):
    return x["p_now"] < x["price"] - thr and x["p_fv"] >= x["price"] - thr
print("\n## 4. FV-lag test: raw nowcast below price while existing FV is not (thr=0)")
for nm, grp in (("stranded", str_), ("completed", comp)):
    print(f"- {nm}: {sum(lag_against(x, 0) for x in grp)}/{len(grp)} ; mean raw_minus_avg_our {st.mean(x['raw_minus_avg_our'] for x in grp):+.2f} USD; "
          f"mean p_now-p_fv {st.mean(x['p_now'] - x['p_fv'] for x in grp):+.4f}")

# ---- 5-6. filters
GRID = {
    "F1_fv": ("p_fv edge >= e", [-0.10, -0.05, 0.0, 0.02, 0.05], lambda x, e: x["p_fv"] - x["price"] >= e),
    "F2_flow": ("flow_5s >= -k", [math.inf, 2000, 1000, 500, 0], lambda x, k: x["flow_5s"] >= -k),
    "F3_fresh": ("quote/tape age <= q", [math.inf, 2, 1, 0.5], lambda x, q: max(x["tape_age"] or 0, x["lane_quote_age"] or 0) <= q),
    "F4_nowcast": ("p_now edge >= e", [-0.10, -0.05, 0.0, 0.02, 0.05], lambda x, e: x["p_now"] - x["price"] >= e),
}


def score(camps, pred):
    A = [a for a in anchors if a["campaign"] in camps]
    keep = [a for a in A if pred(a)]
    nw = sum(NW[c] for c in camps)
    opens_all = [x for x in X if x["campaign"] in camps and not x.get("anchor_dup")]
    return dict(net_pw=sum(a["net"] for a in keep) / nw, matched=sum(a["completed"] for a in keep),
                strands=sum(not a["completed"] for a in keep), fills=len(keep),
                avoided=-sum(a["net"] for a in A if not pred(a) and not a["completed"]),
                sacrificed=sum(a["net"] for a in A if not pred(a) and a["completed"]),
                orders_pw=sum(1 for x in opens_all if pred(x)) / nw)


base_tr = score(TRAIN, lambda x: True); base_te = score(TEST, lambda x: True)
print("\n## 5-6. Filters (threshold chosen on TRAIN; acceptance on TEST)")
print(f"baseline TRAIN {base_tr}\nbaseline TEST  {base_te}")
print("| filter | rule | chosen | TRAIN net/win | TRAIN matched | TEST net/win (base %+.5f) | TEST matched (base %d) | TEST strands (base %d) | avoided | sacrificed | fills/win | orders/win | verdict |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|"
      % (base_te["net_pw"], base_te["matched"], base_te["strands"]))
for name, (rule, grid, fn) in GRID.items():
    best = None
    for g in grid:
        s = score(TRAIN, lambda x: fn(x, g))
        if s["matched"] < base_tr["matched"] - 1: continue
        if best is None or s["net_pw"] > best[1]["net_pw"] + 1e-12: best = (g, s)
    g, s = best; t = score(TEST, lambda x: fn(x, g))
    ok = t["net_pw"] > base_te["net_pw"] + 1e-12 and t["matched"] >= base_te["matched"] - 1
    print(f"| {name} | {rule} | {g} | {s['net_pw']:+.5f} | {s['matched']} | {t['net_pw']:+.5f} | {t['matched']} | {t['strands']} | "
          f"{t['avoided']:+.4f} | {t['sacrificed']:+.4f} | {t['fills']/12:.2f} | {t['orders_pw']:.2f} | {'PASS' if ok else 'REJECT'} |")
print("\n### Full grid, ALL 36 windows (descriptive, not a selection)")
for name, (rule, grid, fn) in GRID.items():
    for g in grid:
        s = score(TRAIN | TEST, lambda x: fn(x, g))
        print(f"- {name} {g}: net/win {s['net_pw']:+.5f} matched {s['matched']} strands {s['strands']} avoided {s['avoided']:+.4f} sacrificed {s['sacrificed']:+.4f}")
