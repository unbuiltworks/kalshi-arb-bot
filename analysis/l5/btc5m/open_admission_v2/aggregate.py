"""Aggregate replay_*.jsonl (replay_recorded.py) into per-arm tables (markdown + JSON). OFFLINE; SIMULATED."""
from __future__ import annotations

import glob
import json
import os
import sys
from decimal import Decimal as D


def load(d):
    rows = []
    for fn in glob.glob(os.path.join(d, "replay_*.jsonl")):
        with open(fn) as fh:
            rows += [json.loads(x) for x in fh if x.strip()]
    return rows


def skew_bucket(r):
    px = r.get("open_px") or {}
    if len(px) != 2:
        return None
    # opening at bid-2 both sides: UP px - DOWN px ~ 2 x (UP mid - 0.5)
    s = abs(D(px["UP"]) - D(px["DOWN"])) / 2
    return "0.00-0.10" if s < D("0.10") else "0.10-0.20" if s < D("0.20") else "0.20-0.30" if s < D(
        "0.30") else ">=0.30"


def summarise(rows):
    by = {}
    for r in rows:
        by.setdefault((r["cfg"], r["model"]), []).append(r)
    out = {}
    for (cfg, model), rs in sorted(by.items()):
        ok = [r for r in rs if not r.get("error")]
        net = [D(r["net"]) for r in ok if r.get("net") is not None]
        op = [r for r in ok if r["opened"]]
        sk = {}
        for r in op:
            b = skew_bucket(r)
            x = sk.setdefault(b, {"n": 0, "complete": 0, "one_leg": 0, "init_pnl": D(0), "net": D(0)})
            x["n"] += 1
            x["complete"] += r["init_complete"]
            x["one_leg"] += r["init_one_leg"]
            x["init_pnl"] += D(r["init_pnl"])
            x["net"] += D(r["net"])
        out["%s|%s" % (cfg, model)] = {
            "windows": len(rs), "errors": len(rs) - len(ok), "opened": len(op),
            "init_complete": sum(r["init_complete"] for r in ok), "init_one_leg": sum(r["init_one_leg"] for r in ok),
            "init_taker": sum(r["init_taker"] for r in ok),
            "init_pnl": sum((D(r["init_pnl"]) for r in ok), D(0)),
            "init_pnl_one_leg_windows": sum((D(r["init_pnl"]) for r in ok if r["init_one_leg"]), D(0)),
            "subsequent_pnl": sum((D(r["subsequent_pnl"]) for r in ok), D(0)),
            "taker_fees": sum((D(r["taker_fees"]) for r in ok), D(0)),
            "unmatched_end_windows": sum(1 for r in ok if D(r["unmatched_qty"]) >= D("0.01")),
            "cycles": sum(r["cycles_completed"] for r in ok),
            "net_total": sum(net, D(0)), "net_per_window": (sum(net, D(0)) / len(net)) if net else None,
            "worst_window": min(net) if net else None, "best_window": max(net) if net else None,
            "resv_violations": sum(r["resv_violations"] for r in ok),
            "by_skew": {k: {kk: str(vv) for kk, vv in v.items()} for k, v in sk.items()},
            "_net_by_slug": {r["slug"]: r["net"] for r in ok}, "_opened": {r["slug"]: r["opened"] for r in ok}}
    # missed opportunities: windows an arm did not open, valued at the widest band arm with the same execution
    for k, v in out.items():
        cfg, model = k.split("|", 1)[0], k.rsplit("|", 1)[1]
        parts = k.split("|")
        wide = "|".join([parts[0], "c20_80", parts[2], model])
        ref = out.get(wide)
        if ref is None:
            continue
        miss = [s for s, o in v["_opened"].items() if not o]
        v["missed_windows"] = len(miss)
        v["missed_counterfactual_net_at_20_80"] = sum((D(ref["_net_by_slug"].get(s) or 0) for s in miss), D(0))
    return out


def table(out, keys):
    h = ("| arm | fill | opened | opening complete (taker) | one-leg | opening P&L | of which one-leg windows | "
         "subsequent P&L | taker fees | unmatched at end | completed cycles | **net total** | net / window | "
         "worst window | missed (cf. net @20/80) |\n|" + "---|" * 15)
    lines = [h]
    for k in keys:
        v = out.get(k)
        if not v:
            continue
        cfg, model = k.rsplit("|", 1)
        lines.append("| %s | %s | %d/%d | %d (%d) | %d | %.3f | %.3f | %.3f | %.3f | %d | %d | **%.3f** | %.4f | %.3f | "
                     "%s |" % (cfg, model, v["opened"], v["windows"], v["init_complete"], v["init_taker"],
                               v["init_one_leg"], v["init_pnl"], v["init_pnl_one_leg_windows"], v["subsequent_pnl"],
                               v["taker_fees"], v["unmatched_end_windows"], v["cycles"], v["net_total"],
                               v["net_per_window"], v["worst_window"],
                               "%s (%.3f)" % (v.get("missed_windows"), v.get("missed_counterfactual_net_at_20_80") or 0)
                               if "missed_windows" in v else "-"))
    return "\n".join(lines)


if __name__ == "__main__":
    rows = load(sys.argv[1])
    out = summarise(rows)
    keys = sorted(out)
    with open(sys.argv[2], "w") as fh:
        json.dump({k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} for k, v in out.items()}, fh,
                  indent=1, default=str, sort_keys=True)
    for model in ("THROUGH", "QUEUE"):
        print("\n#### %s fill model\n" % model)
        print(table(out, [k for k in keys if k.endswith("|" + model)]))
