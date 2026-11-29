"""BOTTLENECK LEDGER, MEASURED (OFFLINE / THEORETICAL / PRE-REWARD).

For each of market coverage, slot occupancy, queue position, quote depth,
pauses, replenishment latency and order sizing: the edge-time or fills lost
on the two recorded slates under the live trading-first policy. Request
limits come from capacity_matrix.py; lever deltas from levers_scale.py.

    python3 analysis/l5/sports/throughput/bottleneck_ledger.py

Writes bottleneck_ledger_result.json."""
import json
import statistics
import sys
from collections import defaultdict
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402

OUT = "analysis/l5/sports/throughput/bottleneck_ledger_result.json"


def dec(data, sim, fill="queue", pol=None):
    r = SCM.run(data, pol or SCM.LIVE_POL,
                dict(sim, decompose=True, keep_fills=True), fill)
    mk = r.pop("markets_obj")
    T = defaultdict(float)
    for m in mk.values():
        for k, v in m.dec_t.items():
            T[k] += v
    fronts, lives, same_px = [], [], 0
    same_why = defaultdict(int)
    n_orders = 0
    for m in mk.values():
        last = {}
        for od in m.order_log:
            if od.get("role") == "complete":
                continue
            n_orders += 1
            if od.get("front0") is not None:
                fronts.append(float(od["front0"]))
            e_ = od.get("end_t") or od.get("dies_t") or m.last_t
            lives.append(max(0.0, e_ - od["placed_t"]))
            k = od["side"]
            if k in last and last[k][0] == od["px"] and \
                    od["placed_t"] - last[k][1] <= 30.0:
                same_px += 1         # re-placed at the same price <= 30 s
                same_why[str(last[k][2])] += 1
            last[k] = (od["px"], e_, od.get("cancel_why"))
    return r, T, {"orders": n_orders, "same_px_replace_30s": same_px,
                  "same_px_replace_cause": dict(sorted(
                      same_why.items(), key=lambda x: -x[1])),
                  "queue_ahead_when_joined_median":
                      round(statistics.median(fronts)) if fronts else None,
                  "share_joined_with_nothing_ahead":
                      round(sum(1 for x in fronts if x == 0) /
                            len(fronts), 3) if fronts else None,
                  "order_life_median_s":
                      round(statistics.median(lives), 1) if lives else None}


def volume(data):
    """Recorded traded shares per market-hour, in play vs before, and the
    displayed size at the touch (contracts)."""
    fr, meta = data
    out = {}
    for ph in ("live", "pre"):
        rates, sizes = [], []
        for s, f in fr.items():
            st = meta.get(s, {}).get("start_t")
            seg = [x for x in f if x.get("vol") is not None and
                   (st is None or (x["t"] >= st) == (ph == "live"))]
            if len(seg) > 10 and seg[-1]["t"] - seg[0]["t"] > 600:
                rates.append((seg[-1]["vol"] - seg[0]["vol"]) /
                             ((seg[-1]["t"] - seg[0]["t"]) / 3600.0))
            sizes += [x["bid_q"] for x in seg[::20]
                      if x.get("bid_q") is not None]
        if rates:
            out[ph] = {"markets": len(rates),
                       "shares_per_market_hour_median":
                           round(statistics.median(rates)),
                       "shares_per_market_hour_p25":
                           round(statistics.quantiles(rates, n=4)[0])
                           if len(rates) > 3 else None,
                       "touch_size_median": round(statistics.median(sizes))
                       if sizes else None}
    return out


def main():
    doc = {}
    for name in SCM.SETS:
        d = SCM.load(name)
        h = SCM.hours(d)
        r2, T2, o2 = dec(d, SCM.LIVE_SIM)
        ru, Tu, ou = dec(d, SCM.UNL)
        s2, su = SCM.summary(r2), SCM.summary(ru)
        fills = {}
        for fill in SCM.FILLS:
            a = SCM.summary(SCM.run(d, SCM.LIVE_POL, SCM.LIVE_SIM, fill))
            b = SCM.summary(SCM.run(d, SCM.LIVE_POL, SCM.UNL, fill))
            fills[fill] = {"2_slots": a["fills"], "unlimited": b["fills"],
                           "pnl_2_slots": a["pnl"],
                           "pnl_unlimited": b["pnl"],
                           "orders_2_slots": a["orders"],
                           "orders_unlimited": b["orders"]}
        rest2 = sum(T2[k] for k in T2 if k.startswith("rest_")) or 1.0
        restu = sum(Tu[k] for k in Tu if k.startswith("rest_")) or 1.0
        doc[name] = {
            "hours": round(h, 2), "markets": len(d[0]),
            "fills": fills,
            "coverage": {
                "edge_passing_side_h": round(Tu["side_pass"] / 3600, 1),
                "share_in_markets_without_a_slot_at_2":
                    round(T2["side_pass_noslot"] / T2["side_pass"], 3)
                    if T2["side_pass"] else None},
            "slot_occupancy": {
                "slot_h_2_slots": round(s2["slots"] * h, 1),
                "opening_bid_resting_side_h_2_slots":
                    round(T2["side_resting"] / 3600, 1),
                "resting_time_by_gap_behind_touch_2_slots": {
                    k[5:]: round(T2[k] / rest2, 3) for k in sorted(T2)
                    if k.startswith("rest_")},
                "resting_time_by_gap_behind_touch_unlimited": {
                    k[5:]: round(Tu[k] / restu, 3) for k in sorted(Tu)
                    if k.startswith("rest_")}},
            "quote_depth": {
                "share_of_side_time_fair_minus_2c_at_or_inside_touch":
                    round((Tu["loc_at"] + Tu["loc_inside"] +
                           Tu["loc_cross"]) /
                          max(1.0, sum(v for k, v in Tu.items()
                                       if k.startswith("loc_") and
                                       "@" not in k)), 4)},
            "pauses": {
                "share_of_edge_passing_time_paused":
                    round(Tu["side_pass_paused"] / Tu["side_pass"], 3)
                    if Tu["side_pass"] else None},
            "orders": {"2_slots": o2, "unlimited": ou},
            "volume": volume(d)}
        print(name, json.dumps(doc[name])[:400], flush=True)
    json.dump(doc, open(OUT, "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
