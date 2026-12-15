"""WHAT IS THE 0.96 COMPLETION TARGET WORTH? Census level (DESCRIPTIVE / SIMULATED; one night; no live parity).

Book and public tape of the 91 recorded windows only; no controller. Cents per share.

PRE-REGISTERED before any result was looked at (2026-12-15):
  acquisitions  a maker bid on a side at P = (the side's opening bid at 20..40 s) - D, resting from that second,
                filled when the tape trades strictly through P or the side's ask <= P (THROUGH). D in 5, 10, 15, 20,
                30 (falling-side acquisitions) and D = 0 (an opening-price fill: a census proxy for an opening first
                leg; it is NOT the controller's one-legged openings, which the open-reliability study covers).
  targets       X in 0.96, 0.97, 0.98, 0.99, 1.00 all-in.
  completion    MAKER     a bid rests on the other side at X - P from the fill; completes when traded strictly
                          through, or that side's ask <= X - P; cost exactly X (maker fee 0).
                MAKER_TOUCH   also completes on a print AT X - P (no queue ahead; optimistic bound).
                TAKER q   at the first later second the other side's displayed ask a has displayed size >= q and
                          P + a + fee / q <= X, fee = 0.11 x q x a x (1 - a) rounded UP to the cent per order;
                          cost = P + a + fee / q. q = 0.25 and 0.50 shares.
                TAKER_LAT q   the same decision, executed one second later at a limit of a + 1 tick against the
                          book of that second (displayed size >= q); cost at that second's ask; retried later
                          if it does not fill.
  schedules     S_30_60    0.96 for the first 30 s after the acquisition, 0.98 until 60 s, then 1.00
                S_CLOSE    0.96 while more than 120 s remain, 0.98 from 120 to 60 s, 1.00 in the last 60 s
                S_10       0.96 for the first 10 s, then 1.00
                (MAKER: the bid is re-priced to X(t) - P when the target steps. TAKER 0.25: the first second the
                all-in is <= X(t).) "Complete at any all-in <= 1.00 as soon as available" is the X = 1.00 row.
  EV per acquired share = (100 - cost) when completed, else settlement (100 if the side wins, else 0) - P.
  difference vs 0.96: paired per acquisition; se by bootstrap over windows (2000 draws).
"""
from __future__ import annotations

import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "open_admission_v2"))
sys.path.insert(0, HERE)
import reversals as V  # noqa: E402

RESULTS = os.path.join(HERE, "completion_target_results.json")
CONCLUSION = os.path.join(HERE, "completion_target_conclusion.md")
DEPTHS = (0, 5, 10, 15, 20, 30)
XS = (96, 97, 98, 99, 100)
SCHEDULES = ("S_30_60", "S_CLOSE", "S_10")
MODES = ("MAKER", "MAKER_TOUCH", "TAKER_0.25", "TAKER_0.50", "TAKER_LAT_0.25", "TAKER_LAT_0.50")
UP, DN = "UP", "DOWN"
DRAWS = 2000


def sizes(w):
    """Per second: {side: (ask cents, displayed ask size)} or None."""
    out = []
    for bk in w["book"]:
        if bk is None or not 0 < bk[0] < bk[1] < 1:
            out.append(None)
        else:
            out.append({UP: (V.c(bk[1]), float(bk[3])), DN: (100 - V.c(bk[0]), float(bk[2]))})
    return out


def fee_per_share(a, q):
    """Taker fee in cents per share: 0.11 x q x p x (1 - p) dollars, rounded UP to the cent per order."""
    cents = 11.0 * q * a * (100 - a) / 10000.0
    return math.ceil(cents - 1e-9) / q


def target(sched, X, t, tf):
    if sched is None:
        return X
    if sched == "S_30_60":
        return 96 if t < tf + 30 else (98 if t < tf + 60 else 100)
    if sched == "S_CLOSE":
        return 96 if t < 180 else (98 if t < 240 else 100)
    return 96 if t < tf + 10 else 100


def steps(sched, X, tf):
    """[(t_from, t_to, X)] segments after the fill."""
    if sched is None:
        return [(tf, 300.0, X)]
    cuts = {"S_30_60": [(tf + 30, 98), (tf + 60, 100)], "S_CLOSE": [(180.0, 98), (240.0, 100)],
            "S_10": [(tf + 10, 100)]}[sched]
    out, a, x = [], tf, 96
    for t, nx in cuts:
        if t > a:
            out.append((a, min(t, 300.0), x))
            a = t
        x = nx
    if a < 300.0:
        out.append((a, 300.0, x))
    return out


def maker(q, tr, o, P, tf, X, sched, at):
    for a, b, x in steps(sched, X, tf):
        if x - P < 1:
            continue
        t = V.first_fill(q, tr, o, x - P, a, at)
        if t is not None and t <= b:
            return t, float(x)
    return None


def taker(q, sz, o, P, tf, X, sched, qty, lat):
    for s in range(int(tf) + 1, 300 - (1 if lat else 0)):
        if sz[s] is None:
            continue
        a, n = sz[s][o]
        if n < qty or P + a + fee_per_share(a, qty) > target(sched, X, s, tf):
            continue
        if not lat:
            return float(s), P + a + fee_per_share(a, qty)
        nx = sz[s + 1]
        if nx is not None and nx[o][0] <= a + 1 and nx[o][1] >= qty:
            return float(s + 1), P + nx[o][0] + fee_per_share(nx[o][0], qty)
    return None


def complete(mode, q, sz, tr, o, P, tf, X, sched):
    if mode.startswith("MAKER"):
        return maker(q, tr, o, P, tf, X, sched, mode == "MAKER_TOUCH")
    return taker(q, sz, o, P, tf, X, sched, float(mode.rsplit("_", 1)[1]), "LAT" in mode)


def census(ws):
    rows = []
    for w in ws:
        q, tr = V.series(w)
        sz = sizes(w)
        ref = V.refs(q).get("OPEN")
        if ref is None:
            continue
        t0, px = ref
        for side in (UP, DN):
            o = DN if side == UP else UP
            for d in DEPTHS:
                P = px[side] - d
                if P < 1:
                    continue
                tf = V.first_fill(q, tr, side, P, t0)
                if tf is None or tf >= 300:
                    continue
                hold = (100 if w["outcome"] == side else 0) - P
                e = {"slug": w["slug"], "side": side, "d": d, "P": P, "tf": tf, "hold": hold, "r": {}}
                for mode in MODES:
                    for X in XS:
                        e["r"]["%s|%d" % (mode, X)] = complete(mode, q, sz, tr, o, P, tf, X, None)
                for mode in ("MAKER", "TAKER_0.25"):
                    for sc in SCHEDULES:
                        e["r"]["%s|%s" % (mode, sc)] = complete(mode, q, sz, tr, o, P, tf, 96, sc)
                rows.append(e)
    return rows


def boot_mean_se(by_window):
    """se of sum(values) / sum(counts) under a bootstrap over windows; by_window: [(sum, n)]."""
    rng = random.Random(20261215)
    n = len(by_window)
    if n < 2:
        return 0.0
    ms = []
    for _ in range(DRAWS):
        s = c = 0.0
        for _i in range(n):
            a, b = by_window[rng.randrange(n)]
            s += a
            c += b
        ms.append(s / c if c else 0.0)
    mu = sum(ms) / DRAWS
    return math.sqrt(sum((m - mu) ** 2 for m in ms) / (DRAWS - 1))


def cell(ev, key, base_key):
    n = len(ev)
    if not n:
        return {"n": 0}
    val = lambda e, k: (100 - e["r"][k][1]) if e["r"][k] is not None else e["hold"]   # noqa: E731
    done = [e for e in ev if e["r"][key] is not None]
    extra = [e for e in ev if e["r"][key] is not None and e["r"][base_key] is None]
    by, byd = {}, {}
    for e in ev:
        a = by.setdefault(e["slug"], [0.0, 0])
        a[0] += val(e, key)
        a[1] += 1
        b = byd.setdefault(e["slug"], [0.0, 0])
        b[0] += val(e, key) - val(e, base_key)
        b[1] += 1
    und = [e for e in ev if e["r"][key] is None]
    return {"n": n, "completed": len(done),
            "mean_s": sum(e["r"][key][0] - e["tf"] for e in done) / len(done) if done else None,
            "margin": sum(100 - e["r"][key][1] for e in done) / len(done) if done else None,
            "pair_cost": sum(e["r"][key][1] for e in done) / len(done) if done else None,
            "extra_vs_base": len(extra), "extra_would_have_lost": sum(1 for e in extra if e["hold"] < 0),
            "loss_avoided_per_share": sum(-e["hold"] for e in extra if e["hold"] < 0) / n,
            "gain_forgone_per_share": sum(e["hold"] for e in extra if e["hold"] > 0) / n,
            "uncompleted": len(und), "uncompleted_lost": sum(1 for e in und if e["hold"] < 0),
            "residual_per_share": sum(e["hold"] for e in und) / n,
            "ev": sum(val(e, key) for e in ev) / n, "ev_se": boot_mean_se([tuple(x) for x in by.values()]),
            "diff": sum(val(e, key) - val(e, base_key) for e in ev) / n,
            "diff_se": boot_mean_se([tuple(x) for x in byd.values()])}


def summarise(ws):
    rows = census(ws)
    out = {"windows": len(ws), "acquisitions": len(rows), "cells": {}}
    groups = {"FALLS": [e for e in rows if e["d"] > 0]}
    for d in DEPTHS:
        groups["D%d" % d] = [e for e in rows if e["d"] == d]
    for g, ev in groups.items():
        for mode in MODES:
            for X in XS:
                out["cells"]["%s|%s|%d" % (g, mode, X)] = cell(ev, "%s|%d" % (mode, X), "%s|96" % mode)
        for mode in ("MAKER", "TAKER_0.25"):
            for sc in SCHEDULES:
                out["cells"]["%s|%s|%s" % (g, mode, sc)] = cell(ev, "%s|%s" % (mode, sc), "%s|96" % mode)
        hold = {}
        for e in ev:
            a = hold.setdefault(e["slug"], [0.0, 0])
            a[0] += e["hold"]
            a[1] += 1
        out["cells"]["%s|HOLD" % g] = {"n": len(ev), "ev": sum(e["hold"] for e in ev) / len(ev) if ev else None,
                                       "ev_se": boot_mean_se([tuple(x) for x in hold.values()])}
    return out


if __name__ == "__main__":
    import recorded as REC
    root = os.environ.get("L5_OA2_DATA", "/tmp/claude-0/s/528723647497/scratchpad/calib_dl")
    cache = os.environ.get("L5_OA2_CACHE", "/tmp/claude-0/s/528723647497/scratchpad/oa2/rec.pkl")
    o = summarise(REC.complete(REC.load(root, cache)))
    with open(RESULTS, "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    for g in ("FALLS", "D0"):
        print(g, "HOLD", o["cells"][g + "|HOLD"])
        for mode in MODES:
            for X in XS + (SCHEDULES if mode in ("MAKER", "TAKER_0.25") else ()):
                v = o["cells"]["%s|%s|%s" % (g, mode, X)]
                print("%-5s %-15s %-8s n %d done %3d%% t %5.1f margin %4.1f extra %3d lost %3d avoid %.2f forg %.2f "
                      "ev %+.2f (%.2f) diff %+.2f (%.2f)" % (
                          g, mode, X, v["n"], 100 * v["completed"] / v["n"], v["mean_s"] or 0, v["margin"] or 0,
                          v["extra_vs_base"], v["extra_would_have_lost"], v["loss_avoided_per_share"],
                          v["gain_forgone_per_share"], v["ev"], v["ev_se"], v["diff"], v["diff_se"]))
