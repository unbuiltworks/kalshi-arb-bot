#!/usr/bin/env python3
"""Render the A/B/C whole-position replay JSON(s) into markdown tables.

usage: report.py main.json [--alt alt.json --alt-label "fee 0.07"]
Prints markdown to stdout. Pure formatting: every number comes from the
replay JSON (scripts/l5_btc5m_whole_position_replay.py)."""
from __future__ import annotations

import argparse
import json
from decimal import Decimal as D

VARS = ["A/pessimistic", "B/pessimistic", "B/queue", "B/optimistic",
        "C/pessimistic", "C/queue", "C/optimistic",
        "D/pessimistic", "D/queue", "D/optimistic"]


def d(x):
    try:
        return D(str(x))
    except Exception:
        return None


def agg(r, key):
    rows = [w["variants"][key] for w in r.values() if key in w["variants"]]
    pn = [d(v["pnl"]) for v in rows if d(v["pnl"]) is not None]
    act = [v for v in rows if d(v["cost"]) and d(v["cost"]) > 0]
    est = sum(v["ww_established"] for v in rows)
    ret = sum(v["ww_established"] and v["ww_final"] for v in rows)
    b270 = sum(v.get("ww_by_270", False) for v in rows)
    cf = [d(v["pnl_from_cf_fills"]) or D(0) for v in rows]
    return {
        "windows": len(rows), "traded": len(act),
        "pnl": sum(pn, D(0)),
        "residual_losses": sum((p for p in pn if p < 0), D(0)),
        "worst_window": min(pn) if pn else None,
        "best_window": max(pn) if pn else None,
        "losing_windows": sum(1 for p in pn if p < 0),
        "ww_est": est, "ww_ret": ret, "ww_lost": est - ret, "ww_270": b270,
        "fills": sum(v["fills"] for v in rows),
        "cf_fills": sum(v["cf_fills"] for v in rows),
        "cf_pnl": sum(cf, D(0)),
        "capital": sum(d(v["cost"]) for v in rows),
        "bought": sum(d(v["bought_qty"]) for v in rows),
        "min_worst": min(d(v["min_worst"]) for v in rows) if rows else None,
    }


def q(x, n=4):
    return "-" if x is None else ("%+.*f" % (n, x))


def table(r, title):
    out = ["### " + title, "",
           "| variant | P&L (settle, after modelled fees) | residual losses | "
           "losing win. | worst win. | win/win est/kept/lost (by t<=270) | "
           "fills (cf) | P&L from cf fills | capital $ | qty bought | "
           "worst-case exposure |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    a = agg(r, "A/pessimistic")
    for k in VARS:
        g = agg(r, k)
        flag = ""
        if k != "A/pessimistic" and a["fills"] and g["fills"] < 0.6 * a["fills"]:
            flag = " **UNDER-TRADES**"
        out.append("| %s%s | %s | %s | %d/%d | %s | %d/%d/%d (%d) | %d (%d) | %s | "
                   "%.4f | %s | %s |" % (
                       k, flag, q(g["pnl"]), q(g["residual_losses"]),
                       g["losing_windows"], g["windows"], q(g["worst_window"]),
                       g["ww_est"], g["ww_ret"], g["ww_lost"], g["ww_270"],
                       g["fills"], g["cf_fills"], q(g["cf_pnl"]),
                       g["capital"], g["bought"], q(g["min_worst"])))
    return "\n".join(out) + "\n"


def per_window(r):
    out = ["| window | winner (source) | blocked/unlogged s | A actual P&L | "
           "B pess | B queue | B opt | C pess | C queue | C opt | "
           "D pess | D queue | D opt | "
           "A fills | B fills | C fills | D fills (pess) |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, w in r.items():
        v = w["variants"]
        out.append("| %s | %s (%s) | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %d | %d | %d | %d |" % (
            m[-5:], w["winner"], w["winner_source"],
            w.get("unlogged_or_blocked_s"),
            q(d(v["A/pessimistic"]["pnl"])),
            *[q(d(v[k]["pnl"])) for k in VARS[1:]],
            v["A/pessimistic"]["fills"], v["B/pessimistic"]["fills"],
            v["C/pessimistic"]["fills"], v["D/pessimistic"]["fills"]))
    return "\n".join(out) + "\n"


def fidelity(r):
    out = ["| window | live orders (non-rejected) | post-only rejects | "
           "actually filled | optimistic TP/FP/FN/TN | queue-aware TP/FP/FN/TN |",
           "|---|---|---|---|---|---|"]
    tot = {"optimistic": [0, 0, 0, 0], "queue": [0, 0, 0, 0]}
    for m, w in r.items():
        f = [x for x in w["fidelity"] if not x["rejected"] and x["actual"] is not None]
        rej = sum(x["rejected"] for x in w["fidelity"])
        cells = []
        for reg in ("optimistic", "queue"):
            tp = sum(x[reg] and x["actual"] for x in f)
            fp = sum(x[reg] and not x["actual"] for x in f)
            fn = sum((not x[reg]) and x["actual"] for x in f)
            tn = len(f) - tp - fp - fn
            for i, v in enumerate((tp, fp, fn, tn)):
                tot[reg][i] += v
            cells.append("%d/%d/%d/%d" % (tp, fp, fn, tn))
        out.append("| %s | %d | %d | %d | %s | %s |" % (
            m[-5:], len(f), rej, sum(bool(x["actual"]) for x in f), *cells))
    for reg, (tp, fp, fn, tn) in tot.items():
        n = tp + fp + fn + tn
        out.append("")
        out.append("- %s: match %d/%d = %.0f%%; recall of real fills %d/%d = %.0f%%" % (
            reg, tp + tn, n, 100.0 * (tp + tn) / max(n, 1), tp, tp + fn,
            100.0 * tp / max(tp + fn, 1)))
    return "\n".join(out) + "\n"


def reconcile(r):
    out = ["| window | A replay inventory | venue-reconciled inventory | A replay P&L | venue settlement_pnl | tail fills added |",
           "|---|---|---|---|---|---|"]
    for m, w in r.items():
        a = w["variants"]["A/pessimistic"]
        ri = w.get("report_inventory") or {}
        out.append("| %s | UP %s/%s DN %s/%s | UP %s/%s DN %s/%s | %s | %s | %d |" % (
            m[-5:], *a["inv"]["UP"], *a["inv"]["DOWN"],
            (ri.get("UP") or {}).get("qty"), (ri.get("UP") or {}).get("cost"),
            (ri.get("DOWN") or {}).get("qty"), (ri.get("DOWN") or {}).get("cost"),
            q(d(a["pnl"])), w.get("venue_settlement_pnl"), a.get("tail_fills", 0)))
    return "\n".join(out) + "\n"


def rejections(r):
    out = ["| window | utc | t s | side | exec ask | displayed own depth | qty | fee/sh | payoffs before (UP/DN) | after | legacy why | side refusals | legacy working on that side | legacy crossed | supported by next recorded step |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    n = 0
    for m, w in r.items():
        for e in w["legacy_rejections"]:
            n += 1
            out.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                m[-5:], e["utc"], e["t"], e["side"], e["ask"], e["depth"],
                e["qty"], e["fee_ps"], e["before"],
                "/".join("%.4f" % float(x) for x in e["after"].split("/")),
                e["legacy_why"], json.dumps(e["side_refusals"]).replace("|", "/"),
                ",".join(e.get("legacy_working_on_side") or []) or "-",
                e.get("legacy_cross_this_step"),
                e["executable_next_step"]))
    return "%d steps\n\n" % n + "\n".join(out) + "\n"


def dropped(r):
    out = ["| variant | refusal | count |", "|---|---|---|"]
    for k in ("B/pessimistic", "C/pessimistic", "D/pessimistic"):
        tot = {}
        for w in r.values():
            for why, c in w["variants"][k]["dropped"].items():
                tot[why] = tot.get(why, 0) + c
        for why, c in sorted(tot.items(), key=lambda x: -x[1]):
            out.append("| %s | %s | %d |" % (k[0], why, c))
    return "\n".join(out) + "\n"


def refused(r):
    out = []
    for k in ("C/pessimistic", "D/pessimistic", "B/pessimistic"):
        out += ["", "### %s: live FILLED orders it would refuse" % k[0], "",
                "| window | created | side | px | qty | refusal | settled contribution |",
                "|---|---|---|---|---|---|---|"]
        tot, pos, neg = D(0), D(0), D(0)
        n = 0
        for m, w in r.items():
            for f in w["variants"][k].get("refused_fills", []):
                c = d(f["settled_contribution"]) or D(0)
                tot += c
                pos += c if c > 0 else 0
                neg += c if c < 0 else 0
                n += 1
                out.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                    m[-5:], f["t"], f["side"], f["px"], f["qty"], f["why"], q(c)))
        out.append("")
        out.append("%s refuses %d filled live orders; their settled contribution "
                   "%s (profitable %s, loss-making %s). Note: a single leg's "
                   "contribution depends on the winner; legs are complements, "
                   "so per-leg sums are attribution, not a stand-alone P&L." % (
                       k[0], n, q(tot), q(pos), q(neg)))
    return "\n".join(out) + "\n"


def timeacc(r):
    out = ["| window | late start s | gaps>15s s | after last step s | BOOK_UNUSABLE steps (s) | cancel-pending steps (s) | recoveries at cancel-pending (executable next step) |",
           "|---|---|---|---|---|---|---|"]
    for m, w in r.items():
        a = w.get("time_accounting") or {}
        out.append("| %s | %s | %s | %s | %s (%s) | %s (%s) | %s (%s) |" % (
            m[-5:], a.get("late_start_s"), a.get("gaps_over_15s_s"),
            a.get("after_last_step_s"), a.get("book_unusable_steps"),
            a.get("book_unusable_s"), a.get("cancel_pending_steps"),
            a.get("cancel_pending_s"), a.get("recoveries_at_cancel_pending"),
            a.get("recoveries_at_cancel_pending_executable")))
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("main")
    ap.add_argument("--alt")
    ap.add_argument("--alt-label", default="alt")
    a = ap.parse_args()
    r = json.load(open(a.main))
    print("## Fidelity gate: variant A fill model vs venue order records\n")
    print(fidelity(r))
    print("## Variant A replay vs venue (inventory and settlement)\n")
    print(reconcile(r))
    print(table(r, "Aggregate, taker fee coef 0.095"))
    if a.alt:
        print(table(json.load(open(a.alt)), "Aggregate, " + a.alt_label))
    print("## Per window (P&L after modelled fees)\n")
    print(per_window(r))
    print("## Legacy orders refused by B/C (pessimistic)\n")
    print(dropped(r))
    print("## Time not available to trade (from step log)\n")
    print(timeacc(r))
    print("## Which of A's fills B/C refuse\n")
    print(refused(r))
    print("## Executable whole-position recoveries not taken by legacy (actual inventory)\n")
    print(rejections(r))


if __name__ == "__main__":
    main()
