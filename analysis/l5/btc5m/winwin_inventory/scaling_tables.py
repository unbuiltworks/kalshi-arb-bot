"""Aggregate scaling_replay.py output -> scaling_results.json, and render SCALING.md (replay part from the committed
JSON, path part by running C1, C2, D through the real controller). OFFLINE; SIMULATED / MODELED; no live parity.

  python analysis/l5/btc5m/winwin_inventory/scaling_tables.py aggregate <replay dir>      # writes scaling_results.json
  L5_WWS_WRITE=1 python -m pytest -q tests/test_l5_btc5m_ww_inventory_scaling.py          # writes SCALING.md
"""
from __future__ import annotations

import glob
import json
import os
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aggregate as AG  # noqa: E402

RESULTS = os.path.join(HERE, "scaling_results.json")
ARMS = ("OPEN_ONLY", "B0_DEFAULT", "B0_WIDE", "B05", "B15", "B40")
LABEL = {"OPEN_ONLY": "opening only (no accumulation)", "B0_DEFAULT": "budget 0, default (clip 0.25, 6 adds)",
         "B0_WIDE": "budget 0, clip 0.50, 20 adds", "B05": "budget 0.05, clip 0.50, 20 adds",
         "B15": "budget 0.15, clip 0.50, 20 adds", "B40": "budget 0.40, clip 0.50, 20 adds"}
BUDGET = {"OPEN_ONLY": D(0), "B0_DEFAULT": D(0), "B0_WIDE": D(0), "B05": D("0.05"), "B15": D("0.15"), "B40": D("0.40")}
SHORT = {"OPEN_ONLY": "opening only", "B0_DEFAULT": "budget 0 (default clip 0.25, 6 adds)",
         "B0_WIDE": "budget 0 (clip 0.50, 20 adds)", "B05": "budget 0.05", "B15": "budget 0.15", "B40": "budget 0.40"}
CORES = (D("0.5"), D("1"), D("2"), D("5"))
#: approved limits (per window, dollars) and controller parameter bounds, at the 0.50 core
APPROVED = {"per_side": D("1.20"), "exposure": D("2.00"), "unmatched": D("0.40"), "window_loss": D("0.50")}
CLASS_TEXT = {
    "a_capital_limits": "(a) capital limits: per-side 1.20, exposure 2.00, window / daily / campaign loss",
    "b_unmatched_limit": "(b) unmatched exposure limit 0.40",
    "c_locked_profit": "(c) locked-profit restrictions: FLOOR on the matched lock (retain, budget), EXTEND_PROFIT_GUARD",
    "d_price_admission": "(d) price admission: NOT_FALLEN (max_depth_ticks 4, ladder_step 3, pair ceiling 0.96), PRICE_INVALID",
    "e_execution_rules": "(e) execution rules: min_remaining_s 150 / cutoff, 2 live-order slots, max_adds, core not yet balanced, one-sided book"}
TIME_RULES = ("CUTOFF_OR_REMAINING_TIME", "CORE_NOT_BALANCED", "BOOK_UNREADABLE", "WW_NEEDS_OPEN_STATES")


def klass(rule):
    r = str(rule)
    if r.startswith("LIMIT:"):
        return "b_unmatched_limit" if "UNMATCH" in r.upper() else "a_capital_limits"
    if r in ("FLOOR", "EXTEND_PROFIT_GUARD"):
        return "c_locked_profit"
    if r in ("NOT_FALLEN", "PRICE_INVALID", "NO_INVENTORY_ON_SIDE"):
        return "d_price_admission"
    return "e_execution_rules"


def f(x):
    return 0.0 if x is None else float(D(str(x)))


def attribution(recs):
    rules, intended, admitted = {}, 0.0, 0.0
    for r in recs:
        intended += f(r.get("intended"))
        admitted += f(r.get("admitted"))
        for k, (n, q) in (r.get("rules") or {}).items():
            x = rules.setdefault(k, [0, 0.0])
            x[0] += n
            x[1] += f(q)
    return {"rules": rules, "intended": intended, "admitted": admitted}


def summarise(rows, slugs=None):
    out = {}
    all_slugs = sorted({r["slug"] for r in rows})
    half = set(all_slugs[len(all_slugs) // 2:])
    for model in ("THROUGH", "QUEUE"):
        by = {}
        for r in rows:
            if r["model"] == model and not r.get("error"):
                by.setdefault(r["arm"], {})[r["slug"]] = r
        ref = by.get("OPEN_ONLY", {})
        for arm, rs in by.items():
            order = sorted(rs)
            net = [f(rs[s]["net"]) for s in order]
            diff = [f(rs[s]["net"]) - f(ref[s]["net"]) for s in order if s in ref]
            bal = [s for s in order if rs[s]["core_balanced"]]
            ratio = sorted(f(rs[s]["incremental_qty"]) / f(rs[s]["core_qty"]) for s in bal if f(rs[s]["core_qty"]) > 0)
            depth = [d for s in order for d in rs[s].get("depth") or ()]
            out["%s|%s" % (arm, model)] = {
                "windows": len(order), "opened": sum(1 for s in order if f(rs[s]["core_qty"]) > 0),
                "core_balanced": len(bal), "core_qty": sum(f(rs[s]["core_qty"]) for s in order),
                "incremental_qty": sum(f(rs[s]["incremental_qty"]) for s in order),
                "add_orders_sent": sum(rs[s]["add_orders_sent"] for s in order),
                "add_orders_filled": sum(rs[s]["add_orders_filled"] for s in order),
                "add_qty_filled": sum(f(rs[s]["add_qty_filled"]) for s in order),
                "median_ratio_balanced": ratio[len(ratio) // 2] if ratio else 0.0,
                "windows_ratio_ge_025": sum(1 for x in ratio if x >= 0.25),
                "windows_ratio_ge_1": sum(1 for x in ratio if x >= 1.0), "max_ratio": max(ratio or [0.0]),
                "max_cost_outstanding": max(f(rs[s]["max_cost_outstanding"]) for s in order),
                "max_side_cost": max(f(rs[s]["max_side_cost"]) for s in order),
                "max_unmatched_cost": max(f(rs[s]["max_unmatched_cost"]) for s in order),
                "min_worst": min(f(rs[s]["min_worst"]) for s in order),
                "min_worst_after_core": min([f(rs[s]["min_worst_after_core"]) for s in bal] or [0.0]),
                "net": sum(net), "net_se": AG.boot_se(net), "worst_window": min(net), "best_window": max(net),
                "losing_windows": sum(1 for x in net if x < -1e-9),
                "net_h2": sum(f(rs[s]["net"]) for s in order if s in half),
                "diff_vs_open_only": sum(diff), "diff_se": AG.boot_se(diff),
                "diff_h2": sum(f(rs[s]["net"]) - f(ref[s]["net"]) for s in order if s in ref and s in half),
                "matched_pnl": sum(f(rs[s]["matched_pnl"]) for s in order),
                "residual_pnl": sum(f(rs[s]["residual_pnl"]) for s in order),
                "gross_payout_up": sum(f(rs[s]["gross_payout"]["UP"]) for s in order),
                "gross_payout_down": sum(f(rs[s]["gross_payout"]["DOWN"]) for s in order),
                "gross_payout_realised": sum(f(rs[s]["gross_payout"][rs[s]["outcome"]]) for s in order),
                "total_cost": sum(f(rs[s]["total_cost"]) for s in order),
                "max_add_qty": max(f(rs[s]["max_add_qty"]) for s in order),
                "resv_violations": sum(rs[s]["resv_violations"] for s in order),
                "attribution": attribution([rs[s] for s in order]),
                "attribution_h2": attribution([rs[s] for s in order if s in half]),
                "depth": {"orders": len(depth),
                          "over_touch": {str(k): sum(1 for d in depth if f(d[1]) * k > d[2]) for k in (1, 2, 4, 10)},
                          "over_5lvl": {str(k): sum(1 for d in depth if f(d[1]) * k > d[3]) for k in (1, 2, 4, 10)},
                          "over_10pct_5lvl": {str(k): sum(1 for d in depth if f(d[1]) * k > 0.1 * d[3])
                                              for k in (1, 2, 4, 10)}}}
    return out


# ---------------------------------------------------------------------------------------------------- rendering

def attr_table(a, title):
    tot = a["intended"] - a["admitted"]
    act = sum(q for k, (n, q) in a["rules"].items() if k not in TIME_RULES)
    L = ["", title, "",
         "| rule | class | candidate-steps | quantity not bought (shares) | share of all not bought | share while the "
         "planner was free to act (core balanced, before the 150 s cutoff, two-sided book) |", "|" + "---|" * 6]
    for k, (n, q) in sorted(a["rules"].items(), key=lambda kv: -kv[1][1]):
        L.append("| %s | %s | %d | %.2f | %.1f%% | %s |" % (
            k, klass(k)[0], n, q, 100 * q / tot if tot else 0,
            "-" if k in TIME_RULES else "%.1f%%" % (100 * q / act if act else 0)))
    L += ["", "| class | share of all quantity not bought | share while the planner was free to act |", "|---|---|---|"]
    for c in sorted(CLASS_TEXT):
        qa = sum(q for k, (n, q) in a["rules"].items() if klass(k) == c)
        qf = sum(q for k, (n, q) in a["rules"].items() if klass(k) == c and k not in TIME_RULES)
        L.append("| %s | %.1f%% | %.1f%% |" % (CLASS_TEXT[c], 100 * qa / tot if tot else 0,
                                               100 * qf / act if act else 0))
    L += ["", "Intended %.2f shares (candidate-steps x clip_max_qty), admitted into an order %.2f (%.1f%%)." % (
        a["intended"], a["admitted"], 100 * a["admitted"] / a["intended"] if a["intended"] else 0)]
    return L


def limits_needed(v, k):
    """HYPOTHETICAL limits: the smallest values (rounded up to 0.05) that cover what the run used, x k."""
    def up(x):
        return float((D(str(x)) * k / D("0.05")).to_integral_value(rounding="ROUND_CEILING") * D("0.05"))
    return {"per_side": up(v["max_side_cost"]), "exposure": up(v["max_cost_outstanding"]),
            "unmatched": up(max(v["max_unmatched_cost"], -v["min_worst"])), "window_loss": up(-v["min_worst"])}


def render(paths):
    """`paths`: {(path name, arm): measurement} from scaling_replay.run_path."""
    R = json.load(open(RESULTS))
    L = ["# Why is accumulation small, and does scale fix it? (SIMULATED / MODELED; no live parity; analysis only)", "",
         "Existing controller at `70146865`, no code, default or limit changed. Replay: the 91 recorded windows, "
         "full controller, approved core 0.50 a side and approved limits. Paths: C1, C2, D of `WALKTHROUGH.md` "
         "(49/51 start). Scripts `scaling_replay.py`, `scaling_tables.py`; pinned by "
         "`tests/test_l5_btc5m_ww_inventory_scaling.py`. **Nothing here is a fill or realized P&L.**", "",
         "## 1. Which constraints prevent purchases", "",
         "Method: on every step the planner evaluates one falling-side candidate per side. Intended quantity = "
         "`clip_max_qty` per candidate-step; not bought = intended minus the quantity admitted into an order, "
         "attributed to the rule that refused or reduced it. This counts opportunities per 5 s step, so the same "
         "missing purchase is counted on every step it stays refused; read the shares, not the absolute shares."]
    a = R["B0_DEFAULT|THROUGH"]
    L += attr_table(a["attribution"], "#### Replay, all 91 windows, default setting (budget 0), THROUGH (SIMULATED)")
    L += attr_table(a["attribution_h2"], "#### Replay, held-out half (last 46 windows), default setting, THROUGH")
    for name in ("C1", "C2", "D"):
        m = paths[(name, "B0_DEFAULT")]
        L += attr_table({"rules": {k: [v[0], f(v[1])] for k, v in m["rules"].items()}, "intended": f(m["intended"]),
                         "admitted": f(m["admitted"])}, "#### Path %s, default setting (MODELED)" % name)
    L += ["", "Window level (replay, 91 windows, THROUGH): opened %d; core balanced (planner can act) %d; never "
          "opened %d (band / no opening fill); one-legged core %d. `LIMIT:*` (capital or unmatched) refusals at the "
          "default setting: %d." % (a["opened"], a["core_balanced"], a["windows"] - a["opened"],
                                    a["opened"] - a["core_balanced"],
                                    sum(n for k, (n, q) in a["attribution"]["rules"].items() if k.startswith("LIMIT"))),
          "", "## 2. Risk budgets at the approved core 0.50 (real controller, approved limits)", "",
          "Budgets are dollars per window the planner may give back below the matched lock. All three are inside "
          "the planner's bound (0.40 = the unmatched limit). The approved limits are unchanged and still enforced."]
    for model in ("THROUGH", "QUEUE"):
        L += ["", "#### Replay, 91 windows, %s fill model (SIMULATED)" % model, "",
              "| setting | incremental qty / core qty (all windows) | median window ratio (balanced cores) | windows "
              ">= 0.25x / >= 1.00x (of balanced) | add orders sent / filled | max cost outstanding (limit 2.00) | "
              "max per-side cost (1.20) | max unmatched cost (0.40) | worst case at any step after the core balanced "
              "| worst settled window | losing windows | matched P&L | residual P&L | GROSS payout received | total "
              "cost | **NET /91 (se)** | NET vs opening-only (se) | same, held-out half |", "|" + "---|" * 18]
        for arm in ARMS:
            v = R["%s|%s" % (arm, model)]
            L.append("| %s | %.2f / %.2f = %.3fx | %.2fx | %d / %d (of %d) | %d / %d | %.2f | %.2f | %.2f | %+.3f | "
                     "%+.3f | %d | %+.3f | %+.3f | $%.2f | $%.2f | **%+.3f (%.3f)** | %+.3f (%.3f) | %+.3f |" % (
                         LABEL[arm], v["incremental_qty"], v["core_qty"],
                         v["incremental_qty"] / v["core_qty"] if v["core_qty"] else 0, v["median_ratio_balanced"],
                         v["windows_ratio_ge_025"], v["windows_ratio_ge_1"], v["core_balanced"],
                         v["add_orders_sent"], v["add_orders_filled"], v["max_cost_outstanding"], v["max_side_cost"],
                         v["max_unmatched_cost"], v["min_worst_after_core"], v["worst_window"], v["losing_windows"],
                         v["matched_pnl"], v["residual_pnl"], v["gross_payout_realised"], v["total_cost"], v["net"],
                         v["net_se"], v["diff_vs_open_only"], v["diff_se"], v["diff_h2"]))
    L += ["", "#### Paths C1 (one reversal), C2 (no reversal), D (three reversals), approved core 0.50 (MODELED)", "",
          "| path | setting | incremental / core | milestone 1.00x | rule that stops further adds (largest quantity not "
          "bought while free to act) | max cost outstanding | max per-side cost | max unmatched cost | worst case "
          "after the core balanced | GROSS payout if UP / if DOWN | total cost | NET if UP / if DOWN | settles | "
          "**NET result** |", "|" + "---|" * 14]
    import walkthrough as W
    for name in ("C1", "C2", "D"):
        for arm in ARMS:
            m = paths[(name, arm)]
            ratio = f(m["incremental_qty"]) / f(m["core_qty"])
            free = {k: f(v[1]) for k, v in m["rules"].items() if k not in TIME_RULES}
            stop = max(free, key=free.get) if free else "-"
            L.append("| %s | %s | %.2f / %.2f = %.2fx | %s | %s | %.2f | %.2f | %.2f | %+.4f | $%.2f / $%.2f | $%.4f | "
                     "%+.4f / %+.4f | %s | **%+.4f** |" % (
                         name, LABEL[arm], f(m["incremental_qty"]), f(m["core_qty"]), ratio,
                         "no" if ratio < 1 else ("reached" if ratio < 1.005 else "reached and passed"),
                         "n/a (no planner)" if arm == "OPEN_ONLY" else "%s (class %s)" % (stop, klass(stop)[0]),
                         f(m["max_cost_outstanding"]), f(m["max_side_cost"]), f(m["max_unmatched_cost"]),
                         f(m["min_worst_after_core"]), f(m["gross_payout"]["UP"]), f(m["gross_payout"]["DOWN"]),
                         f(m["total_cost"]), f(m["payoff"]["UP"]), f(m["payoff"]["DOWN"]), W.SETTLES[name],
                         f(m["payoff"][W.SETTLES[name]])))
    # ---- scaling
    L += ["", "## 3. Core 0.5, 1, 2 and 5 contracts a side (HYPOTHETICAL limits, NOT APPROVED; MODELED by scaling)", "",
          "**How the larger cores are modeled.** They are not run through the executor: the approved limit package "
          "and the parameter bounds (`open_qty` <= 2.00, `clip_max_qty` <= 0.50, `risk_budget_usd` <= 0.40) do not "
          "admit them without code or limit changes, which are out of scope. The controller is homogeneous in "
          "quantity: multiply the core, the clip, the risk budget and every dollar limit by k and every order "
          "quantity, cost and payoff is multiplied by k; prices, timing and refusals are unchanged. The pinned test "
          "verifies this on the planner (`WWI.plan`) for k = 2, 4, 10 on a grid of states. Three things do NOT scale "
          "and are stated instead: the 0.01 venue minimum / cent quantity grid (helps slightly at larger size), "
          "recorded book depth and queue position (hurts at larger size; flagged below), and taker-fee cent "
          "rounding. So each row below is the core-0.50 result times k.", "",
          "The hypothetical limits are the smallest values (rounded up to 0.05) that cover what that run actually "
          "used: per-side = max per-side cost, exposure = max cost outstanding, unmatched and window loss = the "
          "largest unmatched cost / worst-case loss at any step (opening one-leg included).", ""]
    for model in ("THROUGH",):
        L += ["#### Replay x k, %s (SIMULATED x scale; se scales with k)" % model, "",
              "| core a side | setting (budget in $ per window, HYPOTHETICAL) | incremental / core | median window "
              "ratio | windows >= 1.00x | HYPOTHETICAL per-side limit (approved 1.20) | HYPOTHETICAL exposure limit "
              "(2.00) | HYPOTHETICAL unmatched limit (0.40) | HYPOTHETICAL window-loss limit (0.50) | worst case "
              "after the core balanced | worst settled window | GROSS payout received | total cost | **NET /91 "
              "(se)** | NET vs opening-only at the same core (se) |", "|" + "---|" * 15]
        for core in CORES:
            k = core / D("0.5")
            for arm in ARMS:
                v = R["%s|%s" % (arm, model)]
                lim = limits_needed(v, k)
                kk = float(k)
                L.append("| %s | %s%s | %.3fx | %.2fx | %d | %.2f%s | %.2f%s | %.2f%s | %.2f%s | %+.3f | %+.3f | "
                         "$%.2f | $%.2f | **%+.3f (%.3f)** | %+.3f (%.3f) |" % (
                             core, SHORT[arm],
                             "" if BUDGET[arm] == 0 else " -> $%.2f" % (float(BUDGET[arm]) * kk),
                             v["incremental_qty"] / v["core_qty"], v["median_ratio_balanced"],
                             v["windows_ratio_ge_1"],
                             lim["per_side"], " EXCEEDS" if lim["per_side"] > 1.20 else "",
                             lim["exposure"], " EXCEEDS" if lim["exposure"] > 2.00 else "",
                             lim["unmatched"], " EXCEEDS" if lim["unmatched"] > 0.40 else "",
                             lim["window_loss"], " EXCEEDS" if lim["window_loss"] > 0.50 else "",
                             v["min_worst_after_core"] * kk, v["worst_window"] * kk,
                             v["gross_payout_realised"] * kk, v["total_cost"] * kk, v["net"] * kk, v["net_se"] * kk,
                             v["diff_vs_open_only"] * kk, v["diff_se"] * kk))
        L.append("")
    L += ["#### Path D x k (MODELED x scale): does it reach the milestone and continue?", "",
          "| core a side | setting | budget $ (HYPOTHETICAL) | incremental / core | milestone 1.00x | max cost "
          "outstanding = exposure needed | max per-side cost | worst case after the core balanced | NET if the "
          "window settles UP / DOWN | same path with no reversal (C2): NET |", "|" + "---|" * 10]
    for core in CORES:
        kk = float(core / D("0.5"))
        for arm in ARMS[1:]:
            m, c2 = paths[("D", arm)], paths[("C2", arm)]
            ratio = f(m["incremental_qty"]) / f(m["core_qty"])
            L.append("| %s | %s | %.2f | %.2fx | %s | %.2f%s | %.2f%s | %+.3f | %+.3f / %+.3f | %+.4f |" % (
                core, SHORT[arm], float(BUDGET[arm]) * kk, ratio,
                "no" if ratio < 1 else "reached and passed",
                f(m["max_cost_outstanding"]) * kk, " EXCEEDS 2.00" if f(m["max_cost_outstanding"]) * kk > 2 else "",
                f(m["max_side_cost"]) * kk, " EXCEEDS 1.20" if f(m["max_side_cost"]) * kk > 1.2 else "",
                f(m["min_worst_after_core"]) * kk, f(m["payoff"]["UP"]) * kk, f(m["payoff"]["DOWN"]) * kk,
                f(c2["payoff"]["DOWN"]) * kk))
    v = R["B40|THROUGH"]
    L += ["", "#### Book-depth realism (recorded UP book at placement; all orders of the budget-0.40 replay arm, "
          "THROUGH)", "",
          "| core a side | orders | order larger than the smaller top-of-book size | order larger than 10% of the "
          "smaller 5-level depth | order larger than the smaller 5-level depth |", "|---|---|---|---|---|"]
    for core in CORES:
        k = str(int(core / D("0.5")))
        d = v["depth"]
        L.append("| %s | %d | %d (%.1f%%) | %d (%.1f%%) | %d (%.1f%%) |" % (
            core, d["orders"], d["over_touch"][k], 100 * d["over_touch"][k] / d["orders"],
            d["over_10pct_5lvl"][k], 100 * d["over_10pct_5lvl"][k] / d["orders"], d["over_5lvl"][k],
            100 * d["over_5lvl"][k] / d["orders"]))
    L += ["", "These are resting maker bids, so depth does not block placement; a larger order needs more volume to "
          "trade through its price to fill completely, which the fill models (full fill on a trade-through) do not "
          "capture. The larger the core, the more optimistic the replay."]
    L += conclusion(R, paths)
    return "\n".join(L) + "\n"


def conclusion(R, paths):
    """Section 4: requirements for 'meaningful accumulation' and the direct answer."""
    def cls(a, key):
        tot = sum(q for r, (n, q) in a["rules"].items())
        free = sum(q for r, (n, q) in a["rules"].items() if r not in TIME_RULES)
        x = sum(q for r, (n, q) in a["rules"].items() if klass(r) == key)
        xf = sum(q for r, (n, q) in a["rules"].items() if klass(r) == key and r not in TIME_RULES)
        return 100 * x / tot, (100 * xf / free if free else 0.0)
    a0 = R["B0_DEFAULT|THROUGH"]["attribution"]
    lim_rows = sum(n for arm in ARMS for m in ("THROUGH", "QUEUE")
                   for r, (n, q) in R["%s|%s" % (arm, m)]["attribution"]["rules"].items() if r.startswith("LIMIT"))
    # definition A: smallest budget arm with path D >= 1.00x; definition B: replay median balanced window >= 0.25x
    def ratio(m):
        return f(m["incremental_qty"]) / f(m["core_qty"])
    arm_a = next(a for a in ARMS[1:] if ratio(paths[("D", a)]) >= 1)
    arm_b = next(a for a in ARMS[1:] if R["%s|THROUGH" % a]["median_ratio_balanced"] >= 0.25)
    L = ["", "## 4. Conclusion: what 'meaningful accumulation' needs (MODELED; HYPOTHETICAL limits, NOT APPROVED)", "",
         "Definitions. **A (path):** incremental quantity >= 1.00x the core on the three-reversal path D. "
         "**B (replay):** the median balanced-core window buys incremental quantity >= 25%% of its core. "
         "Smallest tested setting that meets A: `%s`. Smallest that meets B: `%s`. Budget 0 meets neither at any "
         "core size." % (SHORT[arm_a], SHORT[arm_b]), "",
         "| core a side | definition | risk budget needed ($/window) | exposure needed (approved 2.00) | per-side "
         "needed (1.20) | unmatched needed (0.40) | window-loss needed (0.50) | worst case at any step after the core "
         "balanced | worst settled window (replay) | path D NET (settles UP) | no-reversal path C2 NET | replay NET "
         "/91 (se) | opening-only at the same core | difference (se), THROUGH | difference (se), QUEUE |",
         "|" + "---|" * 15]
    for core in CORES:
        kk = float(core / D("0.5"))
        for tag, arm in (("A: path D >= 1.00x", arm_a), ("B: replay median >= 0.25x", arm_b)):
            v, q, o = R["%s|THROUGH" % arm], R["%s|QUEUE" % arm], R["OPEN_ONLY|THROUGH"]
            d, c2 = paths[("D", arm)], paths[("C2", arm)]
            need = {"exposure": max(v["max_cost_outstanding"], f(d["max_cost_outstanding"])) * kk,
                    "per_side": max(v["max_side_cost"], f(d["max_side_cost"])) * kk,
                    "unmatched": max(v["max_unmatched_cost"], f(d["max_unmatched_cost"])) * kk,
                    "window_loss": max(-v["min_worst"], -v["worst_window"], float(BUDGET[arm])) * kk}
            def cell(key):
                return "%.2f%s" % (need[key], " EXCEEDS" if need[key] > float(APPROVED[key]) + 1e-9 else "")
            L.append("| %s | %s | %.2f | %s | %s | %s | %s | %+.3f | %+.3f | %+.4f | %+.4f | %+.3f (%.3f) | %+.3f | "
                     "%+.3f (%.3f) | %+.3f (%.3f) |" % (
                         core, tag, float(BUDGET[arm]) * kk, cell("exposure"), cell("per_side"), cell("unmatched"),
                         cell("window_loss"), min(v["min_worst_after_core"], f(d["min_worst_after_core"])) * kk,
                         v["worst_window"] * kk, f(d["payoff"]["UP"]) * kk, f(c2["payoff"]["DOWN"]) * kk,
                         v["net"] * kk, v["net_se"] * kk, o["net"] * kk, v["diff_vs_open_only"] * kk,
                         v["diff_se"] * kk, q["diff_vs_open_only"] * kk, q["diff_se"] * kk))
    c, cf = cls(a0, "c_locked_profit")
    d_, df = cls(a0, "d_price_admission")
    e, ef = cls(a0, "e_execution_rules")
    b0, b5 = R["B0_DEFAULT|THROUGH"], R["B05|THROUGH"]
    L += ["", "Needed limits are the larger of the replay maximum and the path-D maximum at that setting, times "
          "core/0.50, unrounded. Window-loss needed = the larger of the worst step, the worst settled window and the "
          "budget.", "",
          "**Direct answers (all MODELED / SIMULATED, no live parity):**", "",
          "1. **Which class binds.** Not the testing budget. Capital limits (a) and the unmatched limit (b) refused or "
          "reduced **%d** candidate-steps across all 6 settings x 2 fill models x 91 windows, budget 0.40 included. "
          "At the default setting, by step count most missing quantity is execution/time rules (e) %.1f%% (inside "
          "the last 150 s, core not yet balanced, one-sided book); while the planner is free to act it is price "
          "admission (d) %.1f%% (price has not fallen 3 ticks below the last fill / within 4 ticks) then the "
          "locked-profit FLOOR (c) %.1f%%, slots (e) %.1f%%. When the price has fallen and time remains, the FLOOR "
          "is what sizes the add down to 0.03-0.10 shares: that is the controller's own logic (worst case never below "
          "the matched lock at budget 0)." % (lim_rows, e, df, cf, ef),
          "2. **Does scale alone fix it? No.** At budget 0 the room for an add is the matched lock, which is "
          "proportional to the core, so add quantity / core is the same at every core size (pinned test: 0.185 per "
          "add at k = 1, 2, 4, 10; replay %.3fx and path D %.2fx at every core). A 5-contract core buys 10x the "
          "shares and 10x the dollars of the same 7%% ratio, and needs limits the approved package does not have "
          "(section 3)." % (b0["incremental_qty"] / b0["core_qty"], ratio(paths[("D", "B0_DEFAULT")])),
          "3. **Only a risk budget changes the ratio.** Budget 0.05 per 0.50 core lifts the replay ratio from %.3fx "
          "to %.3fx and path D from %.2fx to %.2fx, inside every approved limit at the 0.50 core. Definition B "
          "needs budget 0.40 per 0.50 core." % (
              b0["incremental_qty"] / b0["core_qty"], b5["incremental_qty"] / b5["core_qty"],
              ratio(paths[("D", "B0_DEFAULT")]), ratio(paths[("D", "B05")])),
          "4. **What the budget costs with no reversal.** Path C2 (no reversal): budget 0 %+.4f, budget 0.05 %+.4f, "
          "budget 0.15 %+.4f, budget 0.40 %+.4f per 0.50 core, against opening-only %+.4f. The budget is spent "
          "in full at 0.05 whenever the falling side keeps falling; at larger budgets this path stops at -0.11 on "
          "slots and time, not on the budget; losing windows in the replay rise from %d "
          "(opening only) to %d / %d / %d." % (
              f(paths[("C2", "B0_DEFAULT")]["payoff"]["DOWN"]), f(paths[("C2", "B05")]["payoff"]["DOWN"]),
              f(paths[("C2", "B15")]["payoff"]["DOWN"]), f(paths[("C2", "B40")]["payoff"]["DOWN"]),
              f(paths[("C2", "OPEN_ONLY")]["payoff"]["DOWN"]), R["OPEN_ONLY|THROUGH"]["losing_windows"],
              R["B05|THROUGH"]["losing_windows"], R["B15|THROUGH"]["losing_windows"],
              R["B40|THROUGH"]["losing_windows"]),
          "5. **Profitability.** No setting is distinguishable from opening-only: every difference above is within "
          "about 1.6 standard errors (best: budget 0.05), budget 0.15 is negative in both fill models, budget 0.40 "
          "changes sign between them, and every arm "
          "including opening-only is net negative over the 91 windows (the loss is one-legged cores, which the "
          "planner does not touch). More accumulation here buys more gross payout and more variance, not "
          "demonstrated net profit.",
          "6. **Not verified.** Cores above 0.50 were not executed by the controller (scaled results only); fill "
          "models have no live parity and overstate fills more as size grows; no live or venue data beyond the 91 "
          "recorded windows was used."]
    return L


if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "aggregate":
    rows = []
    for fn in glob.glob(os.path.join(sys.argv[2], "scaling_*.jsonl")):
        with open(fn) as fh:
            rows += [json.loads(x) for x in fh if x.strip()]
    o = summarise(rows)
    with open(RESULTS, "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    for k in sorted(o):
        print(k, o[k]["windows"], "resv", o[k]["resv_violations"], "net %.3f" % o[k]["net"])
    print("errors", sum(1 for r in rows if r.get("error")), "rows", len(rows))
