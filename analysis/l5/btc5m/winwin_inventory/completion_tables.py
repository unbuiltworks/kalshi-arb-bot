"""COMPLETION_TARGET.md from completion_target.py (census) and completion_replay.py (controller replay).

  python analysis/l5/btc5m/winwin_inventory/completion_tables.py aggregate <completion dir> <scaling dir>
"""
from __future__ import annotations

import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rules_tables as RT  # noqa: E402

CENSUS = os.path.join(HERE, "completion_target_results.json")
REPLAY = os.path.join(HERE, "completion_replay_results.json")
CONCLUSION = os.path.join(HERE, "completion_target_conclusion.md")
XS = (96, 97, 98, 99, 100)
SCHEDULES = ("S_30_60", "S_CLOSE", "S_10")
MODETXT = {"MAKER": "MAKER (traded strictly through)", "MAKER_TOUCH": "MAKER, optimistic (fills on a print at the price)",
           "TAKER_0.25": "TAKER 0.25 shares", "TAKER_0.50": "TAKER 0.50 shares",
           "TAKER_LAT_0.25": "TAKER 0.25, 1 s latency, 1 tick slip", "TAKER_LAT_0.50": "TAKER 0.50, 1 s latency, 1 tick slip"}
SCHTXT = {"S_30_60": "schedule: 0.96 for 30 s, 0.98 to 60 s, then 1.00", "S_CLOSE": "schedule: 0.96 until 120 s left, "
          "0.98 until 60 s left, then 1.00", "S_10": "schedule: 0.96 for 10 s, then 1.00"}
f = RT.f


def aggregate(cdir, sdir):
    rows = []
    for fn in glob.glob(os.path.join(sdir, "scaling_*.jsonl")):
        with open(fn) as fh:
            rows += [r for r in (json.loads(x) for x in fh) if r["arm"] == "OPEN_ONLY"]
    for fn in glob.glob(os.path.join(cdir, "completion_*.jsonl")):
        with open(fn) as fh:
            rows += [json.loads(x) for x in fh if x.strip()]
    out = {"rows": len(rows), "errors": sum(1 for r in rows if r.get("error"))}
    slugs = sorted({r["slug"] for r in rows})
    h1, h2 = slugs[:len(slugs) // 2], slugs[len(slugs) // 2:]
    for model in ("THROUGH", "QUEUE"):
        by = {}
        for r in rows:
            if r["model"] == model and not r.get("error"):
                by.setdefault(r["arm"], {})[r["slug"]] = r
        for arm in ("CC96", "CC97", "CC98"):
            rs = by[arm]
            for tag, order in (("ALL", slugs), ("H1", h1), ("H2", h2)):
                v = RT._one(rs, order, by["CC98"], by["OPEN_ONLY"])
                m = [min(f(rs[s]["gross_payout"]["UP"]), f(rs[s]["gross_payout"]["DOWN"])) for s in order]
                v["matched_qty"] = sum(m)
                v["avg_pair_cost"] = 1 - v["matched_pnl"] / sum(m) if sum(m) else None
                v["taker_orders"] = sum(rs[s]["taker_orders"] for s in order)
                v["taker_filled_qty"] = sum(f(rs[s]["taker_filled_qty"]) for s in order)
                v["rung_filled_qty"] = sum(f(rs[s]["rung_filled_qty"]) for s in order)
                v["fees_usd"] = sum(f(rs[s]["fees_usd"]) for s in order)
                out["%s|%s|%s" % (arm, model, tag)] = v
    return out


def _row(name, v):
    if not v["n"]:
        return "| %s | 0 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |" % name
    return ("| %s | %d | %d = %.0f%% | %s | %s | %d (%d) | %.2f | %d (%d) / %+.2f | **%+.2f (%.2f)** | **%+.2f (%.2f)** |" % (
        name, v["n"], v["completed"], 100.0 * v["completed"] / v["n"],
        "n/a" if v["mean_s"] is None else "%.0f" % v["mean_s"],
        "n/a" if v["margin"] is None else "%.1f" % v["margin"], v["extra_vs_base"], v["extra_would_have_lost"],
        v["loss_avoided_per_share"], v["uncompleted"], v["uncompleted_lost"], v["residual_per_share"], v["ev"],
        v["ev_se"], v["diff"], v["diff_se"]))


HEAD = ["| completion rule | acquisitions | completed | mean seconds to completion | margin per completed share | extra "
        "completions vs 0.96 (of which would have lost at settlement) | residual loss avoided per acquired share | "
        "uncompleted (of which lost) / their settlement P&L per acquired share | **EV per acquired share (se)** | "
        "**difference vs 0.96 (se)** |", "|" + "---|" * 10]


def render():
    with open(CENSUS) as fh:
        C = json.load(fh)
    with open(REPLAY) as fh:
        R = json.load(fh)
    cc = C["cells"]
    L = ["# What is the 0.96 completion target worth? (DESCRIPTIVE / SIMULATED; one night; no live parity; analysis "
         "only)", "",
         "No controller code, default, limit or configuration changed. Part A is a census of the recorded book and "
         "tape (%d windows, %d acquisitions; cents per share). Part B is the real controller on the same windows "
         "with the existing parameter `completion_ceiling` varied (%d replay rows, %d errors). Rules, targets, "
         "schedules and variants were fixed in the docstrings of `completion_target.py` and `completion_replay.py` "
         "before any result was produced. Pinned by `tests/test_l5_btc5m_ww_inventory_completion.py`. **Nothing "
         "here is a fill or realized P&L.**" % (C["windows"], C["acquisitions"], R["rows"], R["errors"]), "",
         "## A. Census: every unmatched acquisition, completion at each target", "",
         "An acquisition is a maker fill D cents under the side's opening bid (D = 5-30: falling-side; D = 0: an "
         "opening-price fill, a census proxy for an opening first leg, not the controller's one-legged openings). "
         "Taker cost includes the fee 0.11 x q x p x (1 - p) rounded up to the cent per order, which is 4c a share "
         "on a 0.25-share order near 50c, and requires displayed size at the ask >= the quantity. se is a bootstrap "
         "over windows.", ""]
    for g, title in (("FALLS", "Falling-side acquisitions, D = 5-30 pooled"), ("D0", "Opening-price fills, D = 0")):
        h = cc["%s|HOLD" % g]
        L += ["#### %s (hold to settlement with no completion: %+.2f (%.2f))" % (title, h["ev"], h["ev_se"]), ""]
        L += HEAD
        for mode in ("MAKER", "MAKER_TOUCH", "TAKER_0.25", "TAKER_0.50", "TAKER_LAT_0.25", "TAKER_LAT_0.50"):
            for X in XS:
                L.append(_row("%s, target %.2f" % (MODETXT[mode], X / 100.0), cc["%s|%s|%d" % (g, mode, X)]))
            if mode in ("MAKER", "TAKER_0.25"):
                for sc in SCHEDULES:
                    L.append(_row("%s, %s" % (MODETXT[mode], SCHTXT[sc]), cc["%s|%s|%s" % (g, mode, sc)]))
        L.append("")
    L += ["#### By fall depth, MAKER completion: EV per acquired share (se) and difference vs 0.96 (se)", "",
          "| D | acquisitions | 0.96: completed / EV | 0.97 | 0.98 | 0.99 | 1.00 |", "|---|---|---|---|---|---|---|"]
    for d in (0, 5, 10, 15, 20, 30):
        v = [cc["D%d|MAKER|%d" % (d, X)] for X in XS]
        L.append("| %d | %d | %.0f%% / %+.2f (%.2f) | %s |" % (
            d, v[0]["n"], 100.0 * v[0]["completed"] / v[0]["n"], v[0]["ev"], v[0]["ev_se"],
            " | ".join("%.0f%% / %+.2f (%.2f); diff %+.2f (%.2f)" % (
                100.0 * x["completed"] / x["n"], x["ev"], x["ev_se"], x["diff"], x["diff_se"]) for x in v[1:])))
    L += ["", "## B. Inventory level: the real controller, `completion_ceiling` 0.96 / 0.97 / 0.98", "",
          "Parameter names (`L5_BTC5M_MAKER_HYBRID_PARAMS`): `pair_ceiling` (0.96; the code admits 0.80-0.96) prices "
          "every maker bid; `completion_ceiling` (configured 0.98; the code admits 0.80-0.98 and not below "
          "`pair_ceiling`) is the exposure-reducing relief on the top completion rung and the cap of the cycle "
          "taker, which also has a hard code ceiling of 0.98 (`CYCLE_TAKER_HARD_CEILING`). **0.99 and 1.00 cannot be "
          "run without changing code bounds and were not.** Setting: planner `{\"risk_budget_usd\": \"0.05\"}`, core "
          "0.50, approved limits, cycle taker as configured (45 s dwell, 0.50 qty, $0.03 an order, 1 a window). "
          "0.98 is the configured value and the base.", ""]
    for model in ("THROUGH", "QUEUE"):
        L += ["#### Replay, 91 windows, %s fill model (SIMULATED)" % model, "",
              "| completion_ceiling | matched qty | average completed-pair cost (all-in) | matched P&L | residual P&L | "
              "**NET /91 (se)** | **vs 0.98, paired (se)** | H1 (45) | H2 (46) | add orders filled | reversal "
              "purchases filled (qty) | taker orders (all kinds) / qty / fees | adds left unmatched at settlement: "
              "qty (windows) | losing windows | worst window | worst step after core balanced | max per-side / "
              "exposure / unmatched (limits 1.20 / 2.00 / 0.40) | worst step incl. opening (limit 0.50) |",
              "|" + "---|" * 18]
        for arm, name in (("CC96", "0.96 (no relief)"), ("CC97", "0.97"), ("CC98", "0.98 (configured, base)")):
            v, a, b = (R["%s|%s|%s" % (arm, model, t)] for t in ("ALL", "H1", "H2"))
            L.append("| %s | %.2f | %.4f | %+.3f | %+.3f | **%+.3f (%.3f)** | **%+.3f (%.3f)** | %+.3f | %+.3f | %d | "
                     "%.2f | %d / %.2f / $%.4f | %.2f (%d) | %d | %+.3f | %+.3f | %.2f / %.2f / %.2f | %+.3f |" % (
                         name, v["matched_qty"], v["avg_pair_cost"], v["matched_pnl"], v["residual_pnl"], v["net"],
                         v["net_se"], v["diff_base"], v["diff_base_se"], a["diff_base"], b["diff_base"],
                         v["add_orders_filled"], v["completion_qty"], v["taker_orders"], v["taker_filled_qty"],
                         v["fees_usd"], v["unmatched_qty_balanced"], v["unmatched_windows_balanced"],
                         v["losing_windows"], v["worst_window"], v["min_worst_after_core"], v["max_side_cost"],
                         v["max_cost_outstanding"], v["max_unmatched_cost"], v["min_worst"]))
        L.append("")
    with open(CONCLUSION) as fh:
        L += [fh.read().rstrip()]
    return "\n".join(L) + "\n"


if __name__ == "__main__" and len(sys.argv) > 3 and sys.argv[1] == "aggregate":
    o = aggregate(sys.argv[2], sys.argv[3])
    with open(REPLAY, "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    print("rows", o["rows"], "errors", o["errors"])
