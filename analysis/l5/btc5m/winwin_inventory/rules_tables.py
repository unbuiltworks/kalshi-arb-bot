"""Tables for rules_replay.py -> RULES.md (SIMULATED / MODELED; no live parity).

  python analysis/l5/btc5m/winwin_inventory/rules_tables.py aggregate <rules dir> <scaling dir>   -> rules_results.json
"""
from __future__ import annotations

import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import aggregate as AG  # noqa: E402

RESULTS = os.path.join(HERE, "rules_results.json")
CONCLUSION = os.path.join(HERE, "rules_conclusion.md")
VARIANTS = ("LS2", "LS1", "MD8", "MD16", "MD30", "MR90", "MR60", "MR30", "ALL")
VTEXT = {"": "base (ladder_step 3, max_depth_ticks 4, min_remaining_s 150)", "LS2": "ladder_step 2",
         "LS1": "ladder_step 1", "MD8": "max_depth_ticks 8", "MD16": "max_depth_ticks 16",
         "MD30": "max_depth_ticks 30 (parameter maximum)", "MR90": "min_remaining_s 90", "MR60": "min_remaining_s 60",
         "MR30": "min_remaining_s 30", "ALL": "all three: ladder_step 1, max_depth_ticks 30, min_remaining_s 30"}
BASE_TEXT = {"D": "default (budget 0)", "C": "candidate (budget 0.05)"}
LIMITS = {"max_side_cost": 1.20, "max_cost_outstanding": 2.00, "max_unmatched_cost": 0.40, "window_loss": 0.50}
#: scaling-study arms reused unchanged (same controller, same recordings, deterministic)
REUSE = {"OPEN_ONLY": "OPEN_ONLY", "B0_DEFAULT": "D", "B05": "C50"}


def f(x):
    return float(x) if x is not None else 0.0


def load(rules_dir, scaling_dir):
    rows = []
    for fn in glob.glob(os.path.join(scaling_dir, "scaling_*.jsonl")):
        with open(fn) as fh:
            for x in fh:
                r = json.loads(x)
                if r["arm"] in REUSE:
                    r["arm"] = REUSE[r["arm"]]
                    r.pop("depth", None)
                    rows.append(r)
    for fn in glob.glob(os.path.join(rules_dir, "rules_*.jsonl")):
        with open(fn) as fh:
            rows += [json.loads(x) for x in fh if x.strip()]
    return rows


def _one(rs, order, base, ref):
    """Totals over the windows `order` of one arm; `base` is the paired comparison arm, `ref` opening-only."""
    net = [f(rs[s]["net"]) for s in order]
    bal = [s for s in order if rs[s]["core_balanced"]]
    core = sum(f(rs[s]["core_qty"]) for s in order)
    inc = sum(f(rs[s]["incremental_qty"]) for s in order)
    addq = sum(f(rs[s]["add_qty_filled"]) for s in order)
    gap = [abs(f(rs[s]["gross_payout"]["UP"]) - f(rs[s]["gross_payout"]["DOWN"])) for s in bal]
    dbase = [f(rs[s]["net"]) - f(base[s]["net"]) for s in order]
    dref = [f(rs[s]["net"]) - f(ref[s]["net"]) for s in order]
    #: worst sum of the paired difference over any 24 consecutive windows (a campaign's worth)
    run24 = min([sum(dbase[i:i + 24]) for i in range(max(1, len(dbase) - 23))] or [0.0])
    nf = sum(rs[s]["rules"].get("NOT_FALLEN", [0, 0])[0] for s in order)
    return {
        "windows": len(order), "core_balanced": len(bal), "core_qty": core, "incremental_qty": inc,
        "ratio": inc / core if core else 0.0,
        "add_orders_sent": sum(rs[s]["add_orders_sent"] for s in order),
        "add_orders_filled": sum(rs[s]["add_orders_filled"] for s in order), "add_qty_filled": addq,
        "completion_qty": inc - addq, "unmatched_qty_balanced": sum(gap),
        "unmatched_windows_balanced": sum(1 for g in gap if g > 1e-9),
        "add_completion_rate": (1 - sum(gap) / addq) if addq > 1e-9 else None,
        "residual_pnl_balanced": sum(f(rs[s]["residual_pnl"]) for s in bal),
        "matched_pnl": sum(f(rs[s]["matched_pnl"]) for s in order),
        "residual_pnl": sum(f(rs[s]["residual_pnl"]) for s in order),
        "net": sum(net), "net_se": AG.boot_se(net), "losing_windows": sum(1 for x in net if x < -1e-9),
        "worst_window": min(net), "diff_base": sum(dbase), "diff_base_se": AG.boot_se(dbase),
        "diff_open": sum(dref), "diff_open_se": AG.boot_se(dref),
        "worst_window_diff_base": min(dbase), "worst_24_window_diff_base": run24,
        "min_worst_after_core": min([f(rs[s]["min_worst_after_core"]) for s in bal] or [0.0]),
        "min_worst": min(f(rs[s]["min_worst"]) for s in order),
        "max_cost_outstanding": max(f(rs[s]["max_cost_outstanding"]) for s in order),
        "max_side_cost": max(f(rs[s]["max_side_cost"]) for s in order),
        "max_unmatched_cost": max(f(rs[s]["max_unmatched_cost"]) for s in order),
        "not_fallen_steps": nf, "resv_violations": sum(rs[s]["resv_violations"] for s in order)}


def summarise(rows):
    out = {"errors": sum(1 for r in rows if r.get("error")), "rows": len(rows)}
    slugs = sorted({r["slug"] for r in rows})
    h1, h2 = slugs[:len(slugs) // 2], slugs[len(slugs) // 2:]
    for model in ("THROUGH", "QUEUE"):
        by = {}
        for r in rows:
            if r["model"] == model and not r.get("error"):
                by.setdefault(r["arm"], {})[r["slug"]] = r
        for arm, rs in by.items():
            base = by["C"] if arm.startswith("C_") else by["D"]
            if set(rs) != set(slugs):
                continue
            for tag, order in (("ALL", slugs), ("H1", h1), ("H2", h2)):
                out["%s|%s|%s" % (arm, model, tag)] = _one(rs, order, base, by["OPEN_ONLY"])
    return out


def _r():
    with open(RESULTS) as fh:
        return json.load(fh)


def _side(R, model, tag):
    L = ["| setting | add orders sent / filled | add qty filled | reversal purchases filled (qty) | incremental / "
         "core | adds left unmatched at settlement: qty (windows) | add completion rate | residual P&L of balanced "
         "cores | matched P&L | residual P&L (all) | **NET (se)** | vs default, paired (se) | vs opening-only (se) | "
         "losing windows | worst window | worst window vs default | worst step after core balanced |",
         "|" + "---|" * 17]
    for arm, name in (("OPEN_ONLY", "opening only"), ("D", "(i) default `{}`"),
                      ("C", "(ii) candidate, budget 0.05, clip 0.25, 6 adds"),
                      ("C50", "budget 0.05, clip 0.50, 20 adds")):
        v = R["%s|%s|%s" % (arm, model, tag)]
        L.append("| %s | %d / %d | %.2f | %.2f | %.2f / %.2f = %.3fx | %.2f (%d) | %s | %+.3f | %+.3f | %+.3f | "
                 "**%+.3f (%.3f)** | %+.3f (%.3f) | %+.3f (%.3f) | %d | %+.3f | %+.3f | %+.3f |" % (
                     name, v["add_orders_sent"], v["add_orders_filled"], v["add_qty_filled"], v["completion_qty"],
                     v["incremental_qty"], v["core_qty"], v["ratio"], v["unmatched_qty_balanced"],
                     v["unmatched_windows_balanced"],
                     "n/a" if v["add_completion_rate"] is None else "%.0f%%" % (100 * v["add_completion_rate"]),
                     v["residual_pnl_balanced"], v["matched_pnl"], v["residual_pnl"], v["net"], v["net_se"],
                     v["diff_base"], v["diff_base_se"], v["diff_open"], v["diff_open_se"], v["losing_windows"],
                     v["worst_window"], v["worst_window_diff_base"], v["min_worst_after_core"]))
    return L


def _abl(R, base, model):
    L = ["| variant (one change from the base) | add orders sent / filled | incremental / core | add completion "
         "rate | adds left unmatched at settlement: qty (windows) | residual P&L of balanced cores | **NET /91** | "
         "**vs base, paired (se)** | H1 (45) | H2 (46) | losing windows | worst window | worst window vs base | "
         "worst step after core balanced | NOT_FALLEN candidate-steps |", "|" + "---|" * 15]
    for v_ in ("",) + VARIANTS:
        arm = base if not v_ else "%s_%s" % (base, v_)
        v, a, b = (R["%s|%s|%s" % (arm, model, t)] for t in ("ALL", "H1", "H2"))
        L.append("| %s | %d / %d | %.3fx | %s | %.2f (%d) | %+.3f | %+.3f | **%+.3f (%.3f)** | %+.3f | %+.3f | %d | "
                 "%+.3f | %+.3f | %+.3f | %d |" % (
                     VTEXT[v_] + (" -- this row is vs the DEFAULT" if base == "C" and not v_ else ""),
                     v["add_orders_sent"], v["add_orders_filled"], v["ratio"],
                     "n/a" if v["add_completion_rate"] is None else "%.0f%%" % (100 * v["add_completion_rate"]),
                     v["unmatched_qty_balanced"], v["unmatched_windows_balanced"], v["residual_pnl_balanced"],
                     v["net"], v["diff_base"], v["diff_base_se"], a["diff_base"], b["diff_base"],
                     v["losing_windows"], v["worst_window"], v["worst_window_diff_base"],
                     v["min_worst_after_core"], v["not_fallen_steps"]))
    return L


def render(paths, stage_tables):
    R = _r()
    L = ["# The 0.05 candidate, and what the three add rules are worth (SIMULATED / MODELED; no live parity; "
         "analysis only)", "",
         "Existing controller, no code, default or limit changed; every variant is an existing "
         "`L5_BTC5M_WW_INVENTORY_PARAMS` key. Core 0.50 a side, approved limits (per-side 1.20, exposure 2.00, "
         "unmatched 0.40, window loss 0.50). Replay: the 91 recorded windows, two fill models; held-out = last 46. "
         "Paths: C1, C2, D of `WALKTHROUGH.md`. se = window bootstrap of the paired per-window difference. Scripts "
         "`rules_replay.py`, `rules_tables.py`; pinned by `tests/test_l5_btc5m_ww_inventory_rules.py`. Replay rows: "
         "%d, errors %d. **Nothing here is a fill or realized P&L.**" % (R["rows"], R["errors"]), "",
         "**Pre-registration.** The bases, the variants (ladder_step 2, 1; max_depth_ticks 8, 16, 30; "
         "min_remaining_s 90, 60, 30; all three together) and the primary measure (paired net vs the base, H1/H2 "
         "split) were fixed in the docstring of `rules_replay.py` before any result was produced. No variant was "
         "added or dropped afterwards.", "",
         "## A. Bounded validation candidate", "",
         "(i) default: `L5_BTC5M_WW_INVENTORY=ON`, `L5_BTC5M_WW_INVENTORY_PARAMS={}`", "",
         "(ii) candidate: `L5_BTC5M_WW_INVENTORY=ON`, `L5_BTC5M_WW_INVENTORY_PARAMS={\"risk_budget_usd\": \"0.05\"}`",
         "", "Also run: `{\"risk_budget_usd\": \"0.05\", \"clip_max_qty\": \"0.50\", \"max_adds\": 20}` (the "
         "scaling-study arm).", ""]
    for model in ("THROUGH", "QUEUE"):
        for tag, txt in (("ALL", "all 91 windows"), ("H2", "held-out last 46 windows")):
            L += ["#### Replay, %s, %s fill model (SIMULATED)" % (txt, model), ""] + _side(R, model, tag) + [""]
    L += ["#### Limits at every step and the loss the candidate can add (replay, both fill models, 91 windows; "
          "filled inventory plus every resting order filled adversely)", "",
          "| setting | fill model | max per-side cost (limit 1.20) | max cost outstanding (2.00) | max unmatched cost "
          "(0.40) | worst case at any step incl. the opening (window loss 0.50) | worst case at any step after the "
          "core balanced | all four limits hold | worst single window vs default (settled) | worst 24 consecutive "
          "windows vs default (settled) | reservation violations |", "|" + "---|" * 11]
    for arm, name in (("D", "default"), ("C", "candidate 0.05 (clip 0.25, 6 adds)"),
                      ("C50", "0.05, clip 0.50, 20 adds")):
        for model in ("THROUGH", "QUEUE"):
            v = R["%s|%s|ALL" % (arm, model)]
            ok = (v["max_side_cost"] <= 1.20 and v["max_cost_outstanding"] <= 2.00
                  and v["max_unmatched_cost"] <= 0.40 and v["min_worst"] >= -0.50)
            L.append("| %s | %s | %.2f | %.2f | %.2f | %+.3f | %+.3f | %s | %+.3f | %+.3f | %d |" % (
                name, model, v["max_side_cost"], v["max_cost_outstanding"], v["max_unmatched_cost"], v["min_worst"],
                v["min_worst_after_core"], "yes" if ok else "NO", v["worst_window_diff_base"],
                v["worst_24_window_diff_base"], v["resv_violations"]))
    L += ["", "#### Paths at the candidate setting (MODELED), stage by stage", ""]
    for name in ("C1", "C2", "D"):
        L += ["##### Path %s, candidate `{\"risk_budget_usd\": \"0.05\"}`" % name, "", stage_tables[name], ""]
    L += ["## B. The three rules: ablation", "",
          "#### Paths (MODELED): incremental / core and NET at settlement, per variant", "",
          "| base | variant | C1 incr/core | C1 NET | C2 (no reversal) incr/core | C2 NET | D incr/core | D NET | "
          "worst case after core balanced (min of the three) |", "|" + "---|" * 9]
    for base in ("D", "C"):
        for v_ in ("",) + VARIANTS:
            arm = base if not v_ else "%s_%s" % (base, v_)
            cells = []
            for name, out in (("C1", "UP"), ("C2", "DOWN"), ("D", "UP")):
                m = paths[(name, arm)]
                cells += ["%.2fx" % (f(m["incremental_qty"]) / f(m["core_qty"])), "%+.4f" % f(m["payoff"][out])]
            L.append("| %s | %s | %s | %+.4f |" % (
                BASE_TEXT[base], VTEXT[v_], " | ".join(cells),
                min(f(paths[(n, arm)]["min_worst_after_core"]) for n in ("C1", "C2", "D"))))
    for base in ("D", "C"):
        for model in ("THROUGH", "QUEUE"):
            L += ["", "#### Replay, 91 windows, base = %s, %s fill model (SIMULATED)" % (BASE_TEXT[base], model), ""]
            L += _abl(R, base, model)
    with open(CONCLUSION) as fh:
        L += ["", fh.read().rstrip()]
    return "\n".join(L) + "\n"


if __name__ == "__main__" and len(sys.argv) > 3 and sys.argv[1] == "aggregate":
    o = summarise(load(sys.argv[2], sys.argv[3]))
    with open(RESULTS, "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    print("rows", o["rows"], "errors", o["errors"], "keys", len(o) - 2)
    for k in sorted(o):
        if k.endswith("|ALL"):
            print("%-22s net %+.3f  vs base %+.3f (%.3f)  ratio %.3f" % (
                k, o[k]["net"], o[k]["diff_base"], o[k]["diff_base_se"], o[k]["ratio"]))
