#!/usr/bin/env python3
"""Summarise LADDER_TAKER.json: matched with/without-cross pairs for arm C."""
import json, random, sys
j = json.load(open(sys.argv[1]))

f = lambda k, rs: sum(float(r[k]) for r in rs)  # noqa: E731


def ci(v, n=4000):
    rng = random.Random(7); m = []
    for _ in range(n):
        m.append(sum(v[rng.randrange(len(v))] for _ in v))
    m.sort(); return m[int(.025 * n)], m[int(.975 * n)]


def line(name, rs):
    """d_* are with-cross minus without-cross, same window, same state."""
    if not rs:
        return
    lo, hi = ci([float(r["d_net"]) for r in rs])
    print(f"{name:26} n={len(rs):3} qty={f('qty', rs):6.2f} d_net={f('d_net', rs):+8.4f} "
          f"[{lo:+.4f},{hi:+.4f}] d_matched={f('d_matched', rs):+8.4f} d_resid={f('d_resid', rs):+8.4f} "
          f"d_fees={f('d_fees', rs):+7.4f} d_ct={f('d_contracts', rs):+7.2f} "
          f"locked/ct={f('locked_margin', rs)/len(rs):+.4f}")


for arm in ("B_LOCK", "B_EV", "C", "C_EV"):
    print(arm, j[arm]["evaluations"], "filled legs", j[arm]["legs_filled"])
for arm in ("C", "C_EV"):
    P = j[arm + "_counterfactual_legs"]
    print("\n== matched with/without-cross pairs, arm", arm)
    line("ALL legs", P)
    line("leg side won", [r for r in P if r["won"]])
    line("leg side lost", [r for r in P if not r["won"]])
    for lo, hi in ((0, .05), (.05, .15), (.15, .3), (.3, 1)):
        line(f"locked margin {lo:.2f}-{hi:.2f}", [r for r in P if lo <= float(r["locked_margin"]) < hi])
    line("first leg in window", [r for r in P if r["k"] == 0])
    line("later legs", [r for r in P if r["k"] > 0])
    line("edge vs model > 0", [r for r in P if float(r["edge_vs_model"]) > 0])
    line("edge vs model <= 0", [r for r in P if float(r["edge_vs_model"]) <= 0])
    print("    sum qty*edge_vs_model", round(sum(float(r["qty"]) * float(r["edge_vs_model"]) for r in P), 4),
          " sum qty*locked", round(sum(float(r["qty"]) * float(r["locked_margin"]) for r in P), 4))
