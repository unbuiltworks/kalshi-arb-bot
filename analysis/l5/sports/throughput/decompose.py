"""Task 1: where opportunity is lost under the live trading-first policy
(release 010af772) on the recorded two-venue tapes. Time-weighted market- and
side-seconds (frame gaps capped at 5 s). THEORETICAL / diagnostic only."""
import statistics, sys
from collections import defaultdict
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C

KEYS = ["open", "fair_any", "fair_settled", "paused", "mkt_pass"]
SIDE = ["side_pass", "side_pass_paused", "side_pass_noslot", "side_bid_wanted",
        "side_resting"]
LOC = ["loc_cross", "loc_inside", "loc_at", "loc_behind_le1c",
       "loc_behind_le2c", "loc_behind_le3c", "loc_behind_gt3c"]


def report(name, data, sim_extra, label):
    r = C.run(data, C.LIVE_POL, dict(C.LIVE_SIM, decompose=True, **sim_extra), "touch")
    agg = defaultdict(lambda: defaultdict(float))
    ords = defaultdict(list)
    for slug, m in r["markets_obj"].items():
        sp = C.sport(slug)
        for k, v in m.dec_t.items():
            agg[sp][k] += v
            agg["ALL"][k] += v
        for o in m.order_log:
            if o["role"] == "complete":
                continue
            end = o.get("dies_t") or data[0][slug][-1]["t"]
            rest = max(0.0, end - o["active_t"])
            rec = (rest, bool(o.get("filled")))
            ords[sp].append(rec); ords["ALL"].append(rec)
    print(f"\n### {name} — {label}")
    print(f"orders {sum(int(x['decisions'].get('placed',0)) for x in r['rows'])}, fills {r['fills']}, "
          f"stale(latency) fills {sum(x['stale_fills'] for x in r['rows'])}, slot occupancy {r['capital']['slot_occupancy']}")
    print("| sport | market-h open | fair any | fair settled (valid) | paused (of valid) | mkt with a side passing 2c (of valid) | side-h passing | of which paused | of which no slot | side-h bid wanted | side-h resting |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for sp in ["cfb", "cbb", "nba", "nhl", "ALL"]:
        a = agg.get(sp)
        if not a:
            continue
        h = lambda k: a.get(k, 0.0) / 3600
        val = a.get("fair_settled", 0) or 1
        sp_ = a.get("side_pass", 0) or 1
        print(f"| {sp} | {h('open'):.1f} | {h('fair_any')/max(h('open'),1e-9)*100:.0f}% | {h('fair_settled')/max(h('open'),1e-9)*100:.0f}% "
              f"| {a.get('paused',0)/val*100:.0f}% | {a.get('mkt_pass',0)/val*100:.2f}% | {h('side_quoted'):.1f} | {h('side_pass'):.2f} "
              f"| {a.get('side_pass_paused',0)/sp_*100:.0f}% | {a.get('side_pass_noslot',0)/sp_*100:.0f}% | {h('side_bid_wanted'):.2f} | {h('side_resting'):.2f} |")
    print("\nWhere a bid AT floor(conservative fair - 2c) would sit vs the venue touch (share of side-seconds with a valid fair):")
    print("| sport | crosses ask | inside spread | at touch | <=1c behind | 1-2c behind | 2-3c behind | >3c behind | live quote: mean gap behind touch |")
    print("|---|---|---|---|---|---|---|---|---|")
    for sp in ["cfb", "cbb", "nba", "nhl", "ALL"]:
        a = agg.get(sp)
        if not a:
            continue
        tot = sum(a.get(k, 0) for k in LOC) or 1
        print(f"| {sp} | " + " | ".join(f"{a.get(k,0)/tot*100:.1f}%" for k in LOC) +
              f" | {a.get('qgap_sum',0)/max(a.get('side_quoted',0),1e-9)*100:.2f}c |")
    print("\nOpening/extension orders: count, filled share, median rest (s), resting hours of never-filled orders")
    for sp in ["cfb", "cbb", "nba", "nhl", "ALL"]:
        o = ords.get(sp)
        if not o:
            continue
        fl = sum(1 for _r, f in o if f)
        print(f"  {sp}: {len(o)} orders, filled {fl} ({fl/len(o)*100:.1f}%), median rest {statistics.median(r_ for r_, _ in o):.0f} s, "
              f"never-filled resting {sum(r_ for r_, f in o if not f)/3600:.2f} h")
    return r


if __name__ == "__main__":
    print(__doc__)
    for n in C.SETS:
        d = C.load(n)
        report(n, d, {}, "live policy, 2 market slots (as deployed)")
        report(n, d, {"max_markets": None}, "live policy, every market may quote (opportunity universe)")
