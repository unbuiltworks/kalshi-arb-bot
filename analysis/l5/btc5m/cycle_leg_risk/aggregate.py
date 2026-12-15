"""Aggregate replay_*.jsonl (replay_cycles.py) -> per-arm tables + JSON. OFFLINE; SIMULATED/REPLAY.

  python analysis/l5/btc5m/cycle_leg_risk/aggregate.py <replay dir> <out.json>
Halves: windows sorted by slug (time order), first 45 / last 46. Paired differences are against 1_BASE_LATE150 on
the same windows; `se` is the standard error of the summed per-window difference (sqrt(n) x sample sd)."""
from __future__ import annotations

import glob
import json
import math
import os
import sys
from decimal import Decimal as D

BASE = "1_BASE_LATE150"


def load(d):
    rows = []
    for fn in glob.glob(os.path.join(d, "replay_*.jsonl")):
        with open(fn) as fh:
            rows += [json.loads(x) for x in fh if x.strip()]
    return rows


def summarise(rows):
    by = {}
    for r in rows:
        by.setdefault((r["cfg"], r["model"]), {})[r["slug"]] = r
    slugs = sorted({r["slug"] for r in rows})
    half = {s: (0 if i < len(slugs) // 2 else 1) for i, s in enumerate(slugs)}
    out = {}
    for (cfg, model), rs in sorted(by.items()):
        ok = {s: r for s, r in rs.items() if not r.get("error")}
        net = {s: float(D(r["net"])) for s, r in ok.items() if r.get("net") is not None}
        base = by.get((BASE, model), {})
        diff = [net[s] - float(D(base[s]["net"])) for s in net if s in base and not base[s].get("error")]
        n = len(diff)
        mean = sum(diff) / n if n else 0.0
        sd = math.sqrt(sum((x - mean) ** 2 for x in diff) / (n - 1)) if n > 1 else 0.0
        g = [x for r in ok.values() for x in r.get("guard") or ()]
        allowed = [x for x in g if x["ok"]]
        out["%s|%s" % (cfg, model)] = {
            "windows": len(rs), "errors": len(rs) - len(ok),
            "traded": sum(1 for r in ok.values() if r["opened"]),
            "opening_complete": sum(r["init_complete"] for r in ok.values()),
            "opening_one_leg": sum(r["init_one_leg"] for r in ok.values()),
            "cycles_started": sum(r["post_cycles_started"] for r in ok.values()),
            "cycles_filled": sum(r["post_cycles_filled"] for r in ok.values()),
            "cycles_completed": sum(r["post_cycles_completed"] for r in ok.values()),
            "cycles_one_leg": sum(r["post_cycles_one_leg"] for r in ok.values()),
            "windows_with_one_leg_cycle": sum(1 for r in ok.values() if r["post_cycles_one_leg"]),
            "init_pnl": sum(float(D(r["init_pnl"])) for r in ok.values()),
            "subsequent_pnl": sum(float(D(r["subsequent_pnl"])) for r in ok.values()),
            "taker_fees": sum(float(D(r["taker_fees"])) for r in ok.values()),
            "net": sum(net.values()),
            "net_h1": sum(v for s, v in net.items() if half[s] == 0),
            "net_h2": sum(v for s, v in net.items() if half[s] == 1),
            "pos": sum(1 for v in net.values() if v > 1e-9), "neg": sum(1 for v in net.values() if v < -1e-9),
            "zero": sum(1 for v in net.values() if abs(v) <= 1e-9),
            "worst": min(net.values()) if net else None, "best": max(net.values()) if net else None,
            "diff_vs_base": sum(diff), "diff_se": sd * math.sqrt(n) if n else 0.0,
            "diff_h1": sum(net[s] - float(D(base[s]["net"])) for s in net if s in base and half[s] == 0),
            "diff_h2": sum(net[s] - float(D(base[s]["net"])) for s in net if s in base and half[s] == 1),
            "windows_differing_from_base": sum(1 for x in diff if abs(x) > 1e-9),
            "guard_calls": len(g), "guard_refused": len(g) - len(allowed),
            "guard_allowed": len(allowed),
            "allowed_where_single_leg_would_refuse": sum(1 for x in allowed if x.get("single_would_refuse")),
            "allowed_locked": sum(1 for x in allowed if x.get("locked")),
            "resv_violations": sum(r["resv_violations"] for r in ok.values())}
    return out


def tables(out):
    lines = []
    for model in ("THROUGH", "QUEUE"):
        lines += ["", "#### %s fill model (SIMULATED)" % model, "",
                  "| arm | traded | opening complete / one-leg | cycles started | any fill | completed | one-legged "
                  "(windows) | opening P&L | post-opening P&L | **net /91** | H1 | H2 | >0 | <0 | =0 | worst | "
                  "diff vs base (se) | diff H1 / H2 | windows differing |",
                  "|" + "---|" * 19]
        for k in sorted(out):
            if not k.endswith("|" + model):
                continue
            v = out[k]
            lines.append("| %s | %d | %d / %d | %d | %d | %d | %d (%d) | %.3f | %.3f | **%.3f** | %.3f | %.3f | %d | "
                         "%d | %d | %.3f | %+.3f (%.3f) | %+.3f / %+.3f | %d |" % (
                             k.split("|")[0], v["traded"], v["opening_complete"], v["opening_one_leg"],
                             v["cycles_started"], v["cycles_filled"], v["cycles_completed"], v["cycles_one_leg"],
                             v["windows_with_one_leg_cycle"], v["init_pnl"], v["subsequent_pnl"], v["net"],
                             v["net_h1"], v["net_h2"], v["pos"], v["neg"], v["zero"], v["worst"], v["diff_vs_base"],
                             v["diff_se"], v["diff_h1"], v["diff_h2"], v["windows_differing_from_base"]))
    return "\n".join(lines)


if __name__ == "__main__":
    o = summarise(load(sys.argv[1]))
    with open(sys.argv[2], "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    print(tables(o))
    print()
    for k in sorted(o):
        v = o[k]
        print(k, "errors", v["errors"], "guard calls/refused/allowed", v["guard_calls"], v["guard_refused"],
              v["guard_allowed"], "allowed&locked", v["allowed_locked"], "allowed where SINGLE_LEG would refuse",
              v["allowed_where_single_leg_would_refuse"], "resv", v["resv_violations"])
