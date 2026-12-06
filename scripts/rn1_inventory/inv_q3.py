#!/usr/bin/env python3
"""Q3: reward-adjusted maker economics at OUR size (1 share) with SOURCE-CONFIRMED programme
parameters only (keyless GET /v1/incentives rows saved by the caller).

    python3 scripts/rn1_inventory/inv_q3.py TAPE.jsonl INCENTIVES.json Q1_RESULT.json OUT.json [T_CUT]

For every recorded sample of a market whose programme row is 'active' with period 'live':
our score share for a 1-share bid at the touch is bounded ABOVE by 1 / (1 + others' discounted
score in the recorded top-5 levels) -- the recorder keeps 5 levels, so a side that does not reach
targetSize inside them is credited as if it qualified (optimistic). Venue rule as coded in
src/pmus_sports_rewards.walk_side. Reward $/resting-hour (upper bound) =
0.5 x pool / live-period seconds x 3600 x share, live period = recorded span of the market.
MODELED, never credited reward; never used to rescue a negative trade edge.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
from src import pmus_sports_rewards as R  # noqa: E402


def main():
    tape, inc_fn, q1_fn, out_fn = sys.argv[1:5]
    t_cut = float(sys.argv[5]) if len(sys.argv) > 5 else None
    inc = json.load(open(inc_fn))
    prog = {}
    for p in (inc.get("data") or {}).get("programs") or []:
        for tp in p.get("timePeriods") or []:
            if tp.get("status") == "active" and tp.get("period") == "live":
                prog[p["marketSlug"]] = tp
    span, shares = {}, {}
    for line in open(tape):
        d = json.loads(line)
        if "pm" not in d or d["slug"] not in prog:
            continue
        if t_cut is not None and d["t"] >= t_cut:
            continue
        tp = prog[d["slug"]]
        s = span.setdefault(d["slug"], [d["t"], d["t"]])
        s[1] = d["t"]
        for side, lv in (("YES", d["pm"]["b"]), ("NO", [[round(1 - p, 6), q] for p, q in d["pm"]["a"]])):
            if not lv:
                continue
            w = R.walk_side([(float(p), float(q)) for p, q in lv], 0.01, float(tp["discountFactor"]),
                            float(tp["targetSize"]), our_qty=1.0)
            shares.setdefault(d["slug"], []).append(1.0 / (1.0 + w["others_score"]))
    rows = {}
    for slug, sh in shares.items():
        tp = prog[slug]
        per_s = max(1.0, span[slug][1] - span[slug][0])
        mean_share = sum(sh) / len(sh)
        rows[slug] = {"pool": tp["rewardPool"], "df": tp["discountFactor"], "target": tp["targetSize"],
                      "program": tp.get("programId"), "recorded_live_s": round(per_s),
                      "mean_share_ub": mean_share,
                      "usd_per_resting_h_ub": 0.5 * float(tp["rewardPool"]) / per_s * 3600 * mean_share}
    q1 = json.load(open(q1_fn)) if os.path.exists(q1_fn) else {}
    comp = {}
    for k, v in (q1.get("policies") or {}).items():
        if not k.endswith("|BACK"):
            continue
        rest_h = v.get("rest_h") or 0.0
        rew = sum(r["usd_per_resting_h_ub"] for r in rows.values()) / max(1, len(rows)) * rest_h
        trade = (v.get("usd_per_mh") or 0.0) * (q1.get("market_hours") or 0.0)
        comp[k] = {"trading_usd_settled_SIMULATED": round(trade, 4), "resting_h": rest_h,
                   "reward_usd_UB_MODELED": round(rew, 5),
                   "trade_edge_negative": trade < 0,
                   "admissible": trade >= 0}
    out = {"label": "MODELED reward upper bound (1-share touch bid); not credited; never rescues a negative "
                    "trade edge", "programs": rows, "policy_comparison": comp}
    json.dump(out, open(out_fn, "w"), indent=1)
    print(json.dumps(rows, indent=1)[:3000])


if __name__ == "__main__":
    main()
