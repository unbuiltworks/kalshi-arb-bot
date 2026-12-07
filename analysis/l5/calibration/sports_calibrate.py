"""Sports maker fill probability (marginal and joint), post-fill markouts and
verified reward economics, from the sanitized sports evidence dataset
(branch origin/data/l5-sports-evidence, data/sports_evidence/, 22-30 Nov 2026,
service pmus-spring-l5-probe). Read-only; no venue calls.

SPLIT: train = campaigns c02..c09 (22-28 Nov), test = c10..c14 (28-30 Nov).
Intervals: Wilson (proportions), bootstrap over MARKETS (means).

Usage: python analysis/l5/calibration/sports_calibrate.py <path to data/sports_evidence>
"""
from __future__ import annotations

import collections
import csv
import glob
import gzip
import json
import os
import sys

sys.path.insert(0, "analysis/l5/calibration")
import calib_lib as L  # noqa: E402

OUT = "analysis/l5/calibration/sports_calibration_result.json"
TRAIN = {"c02", "c04", "c05", "c06", "c07", "c08", "c09"}
H = ("5s", "30s", "120s", "300s")


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def main(root):
    orders, fills, rewards, progs, markets = [], [], [], {}, []
    for d in sorted(glob.glob(os.path.join(root, "campaigns", "*"))):
        c = os.path.basename(d)[:3]
        orders += [dict(r, c=c) for r in csv.DictReader(open(os.path.join(d, "orders.csv")))]
        fills += [dict(r, c=c) for r in csv.DictReader(open(os.path.join(d, "fills.csv")))]
        rewards += [dict(r, c=c) for r in csv.DictReader(open(os.path.join(d, "rewards.csv")))]
        markets += [dict(r, c=c) for r in csv.DictReader(open(os.path.join(d, "markets.csv")))]
        for l in gzip.open(os.path.join(d, "events.jsonl.gz"), "rt"):
            r = json.loads(l)
            if r.get("kind") == "reward_program":
                progs[r["program_id"]] = {k: r.get(k) for k in ("pool", "period", "period_s", "targetSize",
                                                                 "maxSpread", "pool_rate_usd_s")}
    for o in orders:
        o["_fill"] = 1 if (f(o["filled_qty"]) or 0) > 0 else 0
        t = f(o["time_to_first_fill_s"])
        o["_fill30"] = 1 if o["_fill"] and t is not None and t <= 30 else 0
        o["_rej"] = o["close_kind"] == "PMUS_ORDER_REJECTED"
    res = {"source": root, "orders": len(orders), "filled_orders": sum(o["_fill"] for o in orders),
           "fills_rows": len(fills), "markets": len({o["slug"] for o in orders}),
           "post_only_rejections": sum(o["_rej"] for o in orders),
           "order_post_only_flag": dict(collections.Counter(o["maker_taker"] for o in orders))}

    def tab(key, rows, tgt="_fill"):
        g = collections.defaultdict(lambda: [0, 0])
        for o in rows:
            g[key(o)][0] += o[tgt]
            g[key(o)][1] += 1
        return [{"bucket": k, "n": n, "fills": k_, "p": round(k_ / n, 4),
                 "ci95": [round(x, 4) for x in L.wilson(k_, n)]}
                for k, (k_, n) in sorted(g.items(), key=lambda kv: str(kv[0]))]

    res["fill_by_stage"] = tab(lambda o: o["stage"], orders)
    res["fill_by_phase"] = tab(lambda o: o["phase"] or "unknown", orders)
    res["fill_by_ticks_behind"] = tab(lambda o: o["ticks_behind_best_bid"] or "not_logged", orders)
    res["fill_by_campaign"] = tab(lambda o: o["c"], orders)
    res["fill_by_sport_top"] = [r for r in tab(lambda o: o["sport"], orders) if r["n"] >= 50]
    res["fill_within30s_by_stage"] = tab(lambda o: o["stage"], orders, "_fill30")
    ttf = sorted(f(o["time_to_first_fill_s"]) for o in orders if o["_fill"] and f(o["time_to_first_fill_s"]) is not None)
    res["time_to_first_fill_s"] = {"n": len(ttf), "median": ttf[len(ttf) // 2] if ttf else None,
                                   "p90": ttf[int(.9 * len(ttf))] if ttf else None}

    # out-of-sample: binned (stage, phase, ticks-bucket) fit on train
    def key(o):
        tb = o["ticks_behind_best_bid"]
        tb = "na" if tb == "" else ("0" if f(tb) == 0 else ("1-2" if f(tb) <= 2 else "3+"))
        return (o["stage"], o["phase"] or "na", tb)

    tr = [o for o in orders if o["c"] in TRAIN]
    te = [o for o in orders if o["c"] not in TRAIN]
    base = sum(o["_fill"] for o in tr) / len(tr)
    g = collections.defaultdict(lambda: [0, 0])
    for o in tr:
        g[key(o)][0] += o["_fill"]
        g[key(o)][1] += 1
    pb = [(g[key(o)][0] + 2 * base) / (g[key(o)][1] + 2) for o in te]
    y = [o["_fill"] for o in te]
    res["out_of_sample"] = {
        "train_orders": len(tr), "test_orders": len(te), "train_rate": round(base, 4),
        "test_rate": round(sum(y) / len(y), 4),
        "test_rate_ci95": [round(x, 4) for x in L.wilson(sum(y), len(y))],
        "brier": {"binned_stage_phase_ticks": round(L.brier(pb, y), 5),
                  "train_base_rate": round(L.brier([base] * len(y), y), 5),
                  "hybrid_constant_0.3": round(L.brier([0.3] * len(y), y), 5)},
        "logloss": {"binned_stage_phase_ticks": round(L.logloss(pb, y), 4),
                    "train_base_rate": round(L.logloss([base] * len(y), y), 4),
                    "hybrid_constant_0.3": round(L.logloss([0.3] * len(y), y), 4)},
        "mean_pred_vs_obs_test": [round(sum(pb) / len(pb), 4), round(sum(y) / len(y), 4)]}

    # joint: per (campaign, market) with orders on BOTH sides, did both sides fill?
    m = collections.defaultdict(lambda: {"YES": [0, 0], "NO": [0, 0]})
    for o in orders:
        if o["side"] in ("YES", "NO"):
            m[(o["c"], o["slug"])][o["side"]][0] += 1
            m[(o["c"], o["slug"])][o["side"]][1] += o["_fill"]
    both_q = [v for v in m.values() if v["YES"][0] and v["NO"][0]]
    py = sum(1 for v in both_q if v["YES"][1]) / len(both_q)
    pn = sum(1 for v in both_q if v["NO"][1]) / len(both_q)
    pbo = sum(1 for v in both_q if v["YES"][1] and v["NO"][1]) / len(both_q)
    # conditional completion: two_sided_complete orders placed after a first fill
    comp = [o for o in orders if o["stage"] == "two_sided_complete"]
    res["joint_fill"] = {
        "market_campaigns_quoted_both_sides": len(both_q),
        "p_yes_any": round(py, 4), "p_no_any": round(pn, 4), "p_both": round(pbo, 4),
        "p_both_ci95": [round(x, 4) for x in L.wilson(round(pbo * len(both_q)), len(both_q))],
        "p_both_if_independent": round(py * pn, 4),
        "ratio": round(pbo / (py * pn), 3) if py * pn else None,
        "completion_order_fill_given_first_leg": {
            "n": len(comp), "fills": sum(o["_fill"] for o in comp),
            "p": round(sum(o["_fill"] for o in comp) / len(comp), 4) if comp else None,
            "ci95": [round(x, 4) for x in L.wilson(sum(o["_fill"] for o in comp), len(comp))]}}

    # markouts from fills.csv (columns markout_5s ... in price units of the filled side)
    def mk(rows):
        out = {}
        for h in H:
            g = collections.defaultdict(list)
            for r in rows:
                v = f(r.get("markout_" + h))
                if v is not None:
                    g[r["slug"]].append(v)
            vals = [x for v in g.values() for x in v]
            if not vals:
                out[h] = {"n": 0, "status": "UNSUPPORTED_NO_DATA"}
                continue
            lo, hi = L.cluster_boot(g, L.mean)
            out[h] = {"n": len(vals), "markets": len(g), "mean": round(L.mean(vals), 4),
                      "ci95": [round(lo, 4), round(hi, 4)]}
        return out

    res["markouts"] = {"all": mk(fills),
                       "open": mk([r for r in fills if r["role"] == "open"]),
                       "complete": mk([r for r in fills if r["role"] == "complete"]),
                       "train": mk([r for r in fills if r["c"] in TRAIN]),
                       "test": mk([r for r in fills if r["c"] not in TRAIN]),
                       "fills_without_markout_fields": sum(1 for r in fills if f(r.get("markout_30s")) is None)}

    # rewards: programme parameters seen and PAID dollars on our markets
    paid = collections.defaultdict(float)
    st = collections.Counter()
    for r in rewards:
        st[r["status"]] += 1
        if r["status"] == "PAID":
            paid[r["c"]] += f(r["reward_usd"]) or 0
    fees = collections.defaultdict(float)
    filled_usd = collections.defaultdict(float)
    for r in fills:
        filled_usd[r["c"]] += (f(r["px"]) or 0) * (f(r["qty"]) or 0)
    for r in markets:
        fees[r["c"]] += f(r.get("fees_charged")) or 0
    res["rewards"] = {
        "programmes_seen": progs,
        "reward_rows_by_status": dict(st),
        "paid_usd_by_campaign": {k: round(v, 4) for k, v in sorted(paid.items())},
        "filled_notional_usd_by_campaign": {k: round(v, 4) for k, v in sorted(filled_usd.items())},
        "fees_charged_usd_by_campaign": {k: round(v, 4) for k, v in sorted(fees.items())},
        "paid_per_filled_usd_total": round(sum(paid.values()) / sum(filled_usd.values()), 4) if filled_usd else None,
        "note": "programme fields come from 'reward_program' events (4 programmes, tennis/table "
                "tennis only); maxSpread is null in every one; PAID is the only money"}
    with open(OUT, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True, default=str)
    print(json.dumps(res, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main(sys.argv[1])
