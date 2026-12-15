"""Render study_results.json (and replay_results.json when present) as markdown tables. OFFLINE."""
from __future__ import annotations

import json
import sys


def arms_table(d, model, ex, holdout=False):
    out = ["| arm | deadline | opened | completed (taker) | one-leg | mean all-in pair | median t-complete s | "
           "completed P&L | one-leg P&L | net total | net / window | worst window |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name in ("a_band_40_60", "b_band_30_70", "c_band_20_80", "d_pair_cost"):
        for dl in (60, 120, 180):
            k = "%s|%s|%s|%ds" % (name, model, ex, dl) + ("|HOLDOUT_2nd_half" if holdout else "")
            v = d["arms"].get(k)
            if not v:
                continue
            out.append("| %s | %d | %d/%d | %d (%d) | %d | %s | %s | %.3f | %.3f | **%.3f** | %.4f | %.3f |" % (
                name, dl, v["opened"], v["windows"], v["completed"], v["completed_taker"], v["one_leg"],
                v["mean_pair_cost"], v["median_t_complete_s"], v["complete_pnl"], v["one_leg_pnl"],
                v["net_total"], v["net_per_window"], v["worst_window"]))
    return "\n".join(out)


def cell_table(d, key):
    out = ["| opening skew | time remaining s | filled openings | P(complete) | one-leg | mean one-leg settled P&L | "
           "mean P&L / filled opening | instant 1st fill (<=3 s) | instant then light side ran >=5 ticks, never "
           "filled | adverse rate |", "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in d["tables"][key].items():
        sk, tr = k.split(" | ")
        out.append("| %s | %s | %d | %.3f | %d | %.4f | %.4f | %d | %d | %s |" % (
            sk, tr.replace("t_rem ", ""), v["n_filled_openings"], v["p_complete"], v["one_leg"],
            v["mean_one_leg_pnl"], v["mean_pnl"], v["instant_first_fill"], v["instant_then_runaway"],
            v["adverse_rate"]))
    return "\n".join(out)


def skew_table(d, k):
    v = d["arms"][k]
    out = ["| skew bucket | filled | completed | one-leg | P&L | one-leg P&L |", "|---|---|---|---|---|---|"]
    for b, x in v["by_skew"].items():
        out.append("| %s | %d | %d | %d | %.3f | %.3f |" % (b, x["n"], x["complete"], x["one_leg"], x["pnl"],
                                                          x["one_leg_pnl"]))
    return "\n".join(out)


if __name__ == "__main__":
    d = json.load(open(sys.argv[1]))
    for model in ("THROUGH", "QUEUE"):
        for ex in ("MM", "MT"):
            print("\n#### %s fill model, %s execution (all %d windows)\n" % (model, ex, d["windows"]))
            print(arms_table(d, model, ex))
    print("\n#### Holdout (second half of the windows; PAIR_COST table fitted on the first half)\n")
    for model in ("THROUGH", "QUEUE"):
        print("\n%s / MM\n" % model)
        print(arms_table(d, model, "MM", True))
    for key in ("THROUGH/MM", "QUEUE/MM", "THROUGH/MT"):
        print("\n#### Completion table %s\n" % key)
        print(cell_table(d, key))
    for k in ("a_band_40_60|THROUGH|MM|120s", "c_band_20_80|THROUGH|MM|120s"):
        print("\n#### By opening skew: %s\n" % k)
        print(skew_table(d, k))
