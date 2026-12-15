"""Aggregate replay_core.py output (OFFLINE; SIMULATED). python aggregate_core.py <dir> [out.json]"""
from __future__ import annotations

import glob
import json
import math
import os
import random
import sys

WAITS = ("W0", "W5", "W10")
CAPS = ("0.98", "1.00", "1.02", "1.05", "1.10", "1.20", "1.31")


def load(d):
    rows = {}
    for fn in glob.glob(os.path.join(d, "replay_*.jsonl")):
        for line in open(fn):
            r = json.loads(line)
            rows[(r["cfg"], r["model"], r["slug"])] = r
    return rows


def boot(vals, n=2000, seed=7):
    """Window-bootstrap se of the SUM over the windows given."""
    rnd = random.Random(seed)
    k = len(vals)
    sums = [sum(vals[rnd.randrange(k)] for _ in range(k)) for _ in range(n)]
    m = sum(sums) / n
    return math.sqrt(sum((x - m) ** 2 for x in sums) / (n - 1))


def summary(rows, cfg, model, base="BASE"):
    rs = [r for (c, m, _s), r in sorted(rows.items()) if c == cfg and m == model]
    err = [r for r in rs if r.get("error")]
    rs = [r for r in rs if not r.get("error")]
    if not rs:
        return None
    net = [float(r["net_up"] or 0) for r in rs]
    b = {s: r for (c, m, s), r in rows.items() if c == base and m == model and not r.get("error")}
    diff = [float(r["net_up"] or 0) - float(b[r["slug"]]["net_up"] or 0) for r in rs if r["slug"] in b]
    base1 = [s for s, r in b.items() if r["init_one_leg"]]
    by = {r["slug"]: r for r in rs}
    res = [float(r["residual_pnl"]) for r in rs]
    one = [r for r in rs if r["init_one_leg"]]
    return {"windows": len(rs), "errors": len(err), "opened": sum(1 for r in rs if r["opened"]),
            "two_sided": sum(1 for r in rs if r["init_complete"]), "one_legged": len(one),
            "neither_filled": sum(1 for r in rs if r["opened"] and not r["init_complete"] and not r["init_one_leg"]),
            "base_one_legged": len(base1),
            "base_one_legged_now_two_sided": sum(1 for s in base1 if s in by and by[s]["init_complete"]),
            "taker_orders": sum(len(r["taker_orders"]) for r in rs),
            "taker_windows": sum(1 for r in rs if r["taker_orders"]),
            "fees_up": round(sum(r["fees_up"] for r in rs), 2),
            "fees_nearest": round(sum(float(r["fees_model"]) for r in rs), 4),
            "matched_pnl": round(sum(float(r["matched_pnl"]) for r in rs), 4),
            "residual_pnl": round(sum(res), 4),
            "residual_losses": round(sum(x for x in res if x < 0), 4),
            "one_legged_net": round(sum(float(r["net_up"] or 0) for r in one), 4),
            "net": round(sum(net), 4), "se": round(boot(net), 3),
            "diff": round(sum(diff), 4), "diff_se": round(boot(diff), 3) if diff else None,
            "worst": round(min(net), 4), "wins": sum(1 for x in net if x > 0), "losses": sum(1 for x in net if x < 0),
            "max_unmatched_qty": max(float(r["unmatched_qty"]) for r in rs),
            "max_side_usd": max(float(r["held"]["side_usd"]) for r in rs),
            "max_exposure_usd": max(float(r["held"]["exposure_usd"]) for r in rs),
            "max_taker_px": max((float(o[2]) for r in rs for o in r["taker_orders"]), default=None),
            "recovery_steps": sum(r.get("recovery_steps") or 0 for r in rs),
            "light_absent_steps": sum(r.get("light_absent_steps") or 0 for r in rs),
            "resv_violations": sum(r["resv_violations"] for r in rs)}


def main(d, out=None):
    rows = load(d)
    cfgs = ["BASE"] + ["%s|%s" % (w, c) for w in WAITS for c in CAPS] + ["CORE|%s" % c for c in CAPS] + ["CORE60|%s" % c for c in CAPS] + ["CORE_LR|%s" % c for c in CAPS]
    models = sorted({m for _c, m, _s in rows})
    res = {}
    for m in models:
        print("\n== %s  (SIMULATED; net and fees with the taker fee rounded up per order)" % m)
        print("%-13s %4s %4s %4s %4s %6s %5s %6s %8s %8s %8s %6s %8s %6s %7s %s" % (
            "arm", "open", "2sd", "1leg", "none", "cover", "tk", "fees", "matched", "resid", "resLoss", "net", "se",
            "diff", "se", "absent/recov"))
        for c in cfgs:
            s = summary(rows, c, m)
            if s is None:
                continue
            res["%s/%s" % (m, c)] = s
            print("%-13s %4d %4d %4d %4d %3d/%-2d %5d %6.2f %8.3f %8.3f %8.3f %6.3f %8.3f %6.3f %7.3f %4d/%-4d%s" % (
                c, s["opened"], s["two_sided"], s["one_legged"], s["neither_filled"],
                s["base_one_legged_now_two_sided"], s["base_one_legged"], s["taker_orders"], s["fees_up"],
                s["matched_pnl"], s["residual_pnl"], s["residual_losses"], s["net"], s["se"], s["diff"],
                s["diff_se"] or 0, s["light_absent_steps"], s["recovery_steps"], "  ERR %d" % s["errors"] if s["errors"] else ""))
    if out:
        with open(out, "w") as fh:
            json.dump(res, fh, indent=1, sort_keys=True)
    return res


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
