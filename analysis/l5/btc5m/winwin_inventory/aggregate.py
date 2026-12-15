"""Aggregate replay_*.jsonl (replay_ww.py) -> per-arm tables + JSON. OFFLINE; SIMULATED/REPLAY.

  python analysis/l5/btc5m/winwin_inventory/aggregate.py <replay dir> <out.json>
Halves: windows sorted by slug (time order), first 45 (H1, the only half used to choose a planner setting) / last
46 (H2, held out). `se`: window bootstrap (resample the windows with replacement, 4000 draws, fixed seed) of the
summed net; paired differences are against B_OPENING_ONLY on the same windows, bootstrapped the same way."""
from __future__ import annotations

import glob
import json
import os
import random
import sys
from decimal import Decimal as D

REF = "B_OPENING_ONLY"
DRAWS = 4000


def load(d):
    rows = []
    for fn in glob.glob(os.path.join(d, "replay_*.jsonl")):
        with open(fn) as fh:
            rows += [json.loads(x) for x in fh if x.strip()]
    return rows


def boot_se(xs, seed=20261215):
    """Standard error of sum(xs) under a window bootstrap."""
    n = len(xs)
    if n < 2:
        return 0.0
    rng = random.Random(seed)
    sums = [sum(xs[rng.randrange(n)] for _ in range(n)) for _ in range(DRAWS)]
    mu = sum(sums) / DRAWS
    return (sum((s - mu) ** 2 for s in sums) / (DRAWS - 1)) ** 0.5


def _census(ds):
    out = {}
    for d in ds:
        for k, v in d.items():
            out[k] = out.get(k, 0) + v
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def f(x):
    return float(D(str(x))) if x is not None else 0.0


def summarise(rows):
    by = {}
    for r in rows:
        by.setdefault((r["cfg"], r["model"]), {})[r["slug"]] = r
    slugs = sorted({r["slug"] for r in rows})
    half = {s: (0 if i < len(slugs) // 2 else 1) for i, s in enumerate(slugs)}
    out = {}
    for (cfg, model), rs in sorted(by.items()):
        ok = {s: r for s, r in rs.items() if not r.get("error") and r.get("net") is not None}
        order = sorted(ok)
        net = {s: f(ok[s]["net"]) for s in order}
        ref = by.get((REF, model), {})
        common = [s for s in order if s in ref and not ref[s].get("error") and ref[s].get("net") is not None]
        diff = {s: net[s] - f(ref[s]["net"]) for s in common}
        traded = [s for s in order if ok[s]["opened"]]
        resid = [s for s in order if f(ok[s]["unmatched_qty"]) >= 0.01]
        core_q = sum(f(ok[s]["init_qty"]["UP"]) + f(ok[s]["init_qty"]["DOWN"]) for s in order)
        tot_q = sum(f(ok[s]["filled_qty"]) for s in order)

        def part(h, xs):
            return [xs[s] for s in xs if half[s] == h]
        out["%s|%s" % (cfg, model)] = {
            "windows": len(rs), "errors": len(rs) - len(ok), "traded": len(traded),
            "opening_complete": sum(bool(ok[s]["init_complete"]) for s in order),
            "opening_one_leg": sum(bool(ok[s]["init_one_leg"]) for s in order),
            "adds_sent": sum(ok[s]["adds_sent"] for s in order),
            "adds_filled": sum(ok[s]["adds_filled"] for s in order),
            "adds_filled_qty": sum(f(ok[s]["adds_filled_qty"]) for s in order),
            "windows_with_add_fill": sum(1 for s in order if ok[s]["adds_filled"]),
            "filled_qty": tot_q, "core_qty": core_q, "incremental_qty": tot_q - core_q,
            "matched_qty": sum(f(ok[s]["matched_qty"]) for s in order),
            "residual_windows": len(resid),
            "residual_qty": sum(f(ok[s]["unmatched_qty"]) for s in order),
            "residual_share": (sum(f(ok[s]["unmatched_qty"]) for s in order) / tot_q) if tot_q else 0.0,
            "matched_pnl": sum(f(ok[s]["matched_pnl"]) for s in order),
            "residual_pnl": sum(f(ok[s]["residual_pnl"]) for s in order),
            "init_pnl": sum(f(ok[s]["init_pnl"]) for s in order),
            "subsequent_pnl": sum(f(ok[s]["subsequent_pnl"]) for s in order),
            "taker_fees": sum(f(ok[s]["taker_fees"]) for s in order),
            "net": sum(net.values()), "net_se": boot_se(list(net.values())),
            "net_h1": sum(part(0, net)), "net_h1_se": boot_se(part(0, net)),
            "net_h2": sum(part(1, net)), "net_h2_se": boot_se(part(1, net)),
            "pos": sum(1 for v in net.values() if v > 1e-9), "neg": sum(1 for v in net.values() if v < -1e-9),
            "zero": sum(1 for v in net.values() if abs(v) <= 1e-9),
            "worst": min(net.values()) if net else None, "best": max(net.values()) if net else None,
            "diff_vs_ref": sum(diff.values()), "diff_se": boot_se(list(diff.values())),
            "diff_h1": sum(part(0, diff)), "diff_h1_se": boot_se(part(0, diff)),
            "diff_h2": sum(part(1, diff)), "diff_h2_se": boot_se(part(1, diff)),
            "windows_differing_from_ref": sum(1 for x in diff.values() if abs(x) > 1e-9),
            "resv_violations": sum(ok[s]["resv_violations"] for s in order),
            "census": _census([ok[s].get("census") or {} for s in order])}
    return out


def tables(out):
    lines = []
    for model in ("THROUGH", "QUEUE"):
        ks = [k for k in sorted(out) if k.endswith("|" + model)]
        lines += ["", "#### %s fill model (SIMULATED)" % model, "",
                  "| arm | traded | adds filled (windows) | filled qty | core / incremental qty | >0 | <0 | =0 | "
                  "worst window | residual windows / share of filled qty | matched-pair P&L | residual P&L | "
                  "**net /91 (se)** |", "|" + "---|" * 13]
        for k in ks:
            v = out[k]
            lines.append("| %s | %d | %d (%d) | %.2f | %.2f / %.2f | %d | %d | %d | %.3f | %d / %.1f%% | %+.3f | "
                         "%+.3f | **%+.3f (%.3f)** |" % (
                             k.split("|")[0], v["traded"], v["adds_filled"], v["windows_with_add_fill"],
                             v["filled_qty"], v["core_qty"], v["incremental_qty"], v["pos"], v["neg"], v["zero"],
                             v["worst"], v["residual_windows"], 100 * v["residual_share"], v["matched_pnl"],
                             v["residual_pnl"], v["net"], v["net_se"]))
        lines += ["", "Hold-out, %s (SIMULATED): H1 = first 45 windows (selection), H2 = last 46 (held out); "
                  "differences are paired against B_OPENING_ONLY." % model, "",
                  "| arm | net H1 (se) | net H2 (se) | diff vs opening-only, all (se) | diff H1 (se) | "
                  "diff H2 (se) | windows differing |", "|" + "---|" * 7]
        for k in ks:
            v = out[k]
            lines.append("| %s | %+.3f (%.3f) | %+.3f (%.3f) | %+.3f (%.3f) | %+.3f (%.3f) | %+.3f (%.3f) | %d |" % (
                k.split("|")[0], v["net_h1"], v["net_h1_se"], v["net_h2"], v["net_h2_se"], v["diff_vs_ref"],
                v["diff_se"], v["diff_h1"], v["diff_h1_se"], v["diff_h2"], v["diff_h2_se"],
                v["windows_differing_from_ref"]))
        ww = [k for k in ks if k.startswith("W")]
        if ww:
            best = max(ww, key=lambda k: out[k]["net_h1"])
            v = out[best]
            lines += ["", "Selected on H1 (%s): **%s** (H1 net %+.3f). Held-out H2: net %+.3f, vs opening-only "
                      "%+.3f (se %.3f)." % (model, best.split("|")[0], v["net_h1"], v["net_h2"], v["diff_h2"],
                                            v["diff_h2_se"])]
    return "\n".join(lines)


if __name__ == "__main__":
    o = summarise(load(sys.argv[1]))
    with open(sys.argv[2], "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    print(tables(o))
    print()
    for k in sorted(o):
        print(k, "windows", o[k]["windows"], "errors", o[k]["errors"], "resv", o[k]["resv_violations"],
              "census", json.dumps(o[k]["census"]))
