"""Three completion policies on the calibrated replay (OFFLINE, MODELLED).

Calibrated replay = task-4 component calibration applied structurally: logged
cancels attributed and applied (bias_decomp), conservative whole-order fills
(one tick through), no blanket factor.  The remaining measured components
(intra-step fills not visible on 5 s samples, queue) cannot be applied per
counterfactual order and are reported as a bound, not added.

Opening policy, caps and execution are IDENTICAL across arms: every arm keeps
the logged placements (opens, extends and the controller's own completions);
(b) and (c) add ONE extra maker completion bid on the light side for the
unmatched qty, pair cost <= 0.96 at the light-side price, no add after 270 s,
skipped if exposure > 2.00 or window worst case > 0.50.
  (a) current      no extra order (immediate completion as logged).
  (b) deep         rest at p* - DEPTH (p* = floor_cent(0.96 - heavy avg cost)).
  (c) excursion    bid min(p*, light bid) only once the lot is >= TAU s old AND
                   the light side's ask has fallen >= DELTA below its level when
                   the lot opened.  TAU/DELTA are chosen on the calibration set
                   only, then frozen for the holdout (no hindsight, no fixed
                   95 s timer).
"""
import json, sys, itertools, statistics as st, os
from collections import defaultdict
from decimal import Decimal as D, ROUND_FLOOR
sys.path.insert(0, os.path.dirname(__file__))
from bias_decomp import Z, T, book, window, replay, load_venue

CAP = D("0.96"); MAXEXP = D("2.00"); MAXLOSS = D("0.50")


def fl(x):
    return (x / T).to_integral_value(ROUND_FLOOR) * T


def sim(ss, orders, win, pol, prm):
    fa, _ = replay(ss, orders, "conservative", True)
    by = defaultdict(list)
    for t, i in fa.items():
        o = orders[t]; by[i].append((o["side"], o["q"], o["px"]))
    fills = []; po = None; lot = None; capt = Z; last_t = Z
    for i, s in enumerate(ss):
        bk = book(s); t = D(str(s.get("t_in_window_s") or 0))
        cost_now = sum((q * p for _, q, p in fills), Z)
        capt += cost_now * max(Z, t - last_t); last_t = t
        if po and bk:
            b, a = bk; own = a if po[0] == "UP" else 1 - b
            if own <= po[2] - T:
                fills.append(po)
        po = None
        fills += by.get(i, [])
        q = {"UP": Z, "DOWN": Z}; c = {"UP": Z, "DOWN": Z}
        for sd, qq, p in fills:
            q[sd] += qq; c[sd] += qq * p
        heavy = "UP" if q["UP"] > q["DOWN"] else "DOWN" if q["DOWN"] > q["UP"] else None
        if heavy is None or bk is None:
            lot = None; continue
        light = "DOWN" if heavy == "UP" else "UP"
        b, a = bk
        lask = a if light == "UP" else 1 - b
        lbid = b if light == "UP" else 1 - a
        if lot is None or lot[0] != heavy:
            lot = (heavy, t, lask)
        if pol == "a" or t >= 270:
            continue
        unm = q[heavy] - q[light]; pstar = fl(CAP - c[heavy] / q[heavy])
        if pol == "b":
            px = pstar - prm["depth"]
        else:
            if t - lot[1] < prm["tau"] or lot[2] - lask < prm["delta"]:
                continue
            px = min(pstar, lbid)
        if px <= 0:
            continue
        cost = sum(c.values()) + unm * px
        worst = max(cost - (q[x] + (unm if x == light else Z)) for x in ("UP", "DOWN"))
        if cost > MAXEXP or worst > MAXLOSS:
            continue
        po = (light, unm, px)
    q = {"UP": Z, "DOWN": Z}; c = {"UP": Z, "DOWN": Z}
    for sd, qq, p in fills:
        q[sd] += qq; c[sd] += qq * p
    mt = min(q.values()); hv = "UP" if q["UP"] >= q["DOWN"] else "DOWN"
    mcost = sum(((c[x] / q[x]) * mt for x in q if q[x]), Z)
    rq = q[hv] - mt; rcost = (c[hv] / q[hv]) * rq if q[hv] else Z
    resid = (rq if hv == win else Z) - rcost
    net = sum(((q[x] if x == win else Z) - c[x] for x in q), Z)
    return dict(net=net, mq=mt, mmargin=mt - mcost, resid=resid, rq=rq,
                missed=1 if rq > 0 else 0, capt=capt)


def load(files, v):
    out = []
    for f in files:
        steps = defaultdict(list); own = {}
        for l in open(f):
            lab, _, j = l.partition(" ")
            d = json.loads(j)
            if lab == "L5_BTC5M_STEP":
                steps[d["market"]].append(d)
            elif lab == "L5_BTC5M_SETTLE_RECON":
                own[d["market"]] = d.get("outcome_own")
        for m, ss in sorted(steps.items()):
            win = v[m][0] if m in v else own.get(m)
            if win in ("UP", "DOWN"):
                out.append((os.path.basename(f).split("-")[1] + "/" + m[-10:-6], m, ss, win, window(ss, win)[0]))
    return out


def evaluate(W, pol, prm):
    return [(blk, m, sim(ss, o, win, pol, prm)) for blk, m, ss, win, o in W]


def table(name, rows, base=None):
    k = lambda key: sum((r[2][key] for r in rows), Z)
    n = len(rows)
    line = (f"| {name} | {n} | {k('net'):+.4f} | {k('mq'):.2f} | {k('mmargin'):+.4f} | "
            f"{k('resid'):+.4f} | {k('rq'):.2f} | {k('missed')} | {k('capt')/n:.1f} |")
    if base:
        d = [float(r[2]["net"] - b[2]["net"]) for r, b in zip(rows, base)]
        mu = st.mean(d); se = st.pstdev(d) / len(d) ** .5
        blocks = defaultdict(float)
        for r, b in zip(rows, base):
            blocks[r[0]] += float(r[2]["net"] - b[2]["net"])
        line += f" {mu:+.5f} [{mu-2*se:+.5f},{mu+2*se:+.5f}] | " + ", ".join(f"{b} {x:+.4f}" for b, x in blocks.items()) + " |"
    else:
        line += " - | - |"
    return line


HDR = ("| policy | windows | settled net $ | matched ct | matched margin $ | residual $ | residual ct | windows ending unmatched | capital-time $·s/window | paired diff vs (a) per window [95% CI] | diff by block |\n"
       "|---|---|---|---|---|---|---|---|---|---|---|")

if __name__ == "__main__":
    venue = load_venue(sys.argv[1])
    sd = sys.argv[2]
    CAL = load([f"{sd}/btc5m-larger24-20261210-2325z.txt", f"{sd}/btc5m-acab24-20261211-0315z.txt"], venue)
    HO = load([f"{sd}/btc5m-fcvab24-20261211-0550z.txt"], venue)
    HO2 = load([f"{sd}/btc5m-dsab24-20261211-1400z.txt", f"{sd}/btc5m-dsob24-20261211-1605z.txt",
                f"{sd}/btc5m-dsob24-20261211-1830z.txt", f"{sd}/btc5m-integ24-20261211-2110z.txt"], venue)
    # choose parameters on CAL only
    base_cal = evaluate(CAL, "a", {})
    best = {}
    for pol, grid in (("b", [{"depth": D(x)} for x in ("0", "0.02", "0.04", "0.06")]),
                      ("c", [{"tau": D(t), "delta": D(d)} for t, d in itertools.product(("0", "30", "60", "120"), ("0.02", "0.05", "0.10"))])):
        sc = [(sum((r[2]["net"] for r in evaluate(CAL, pol, g)), Z), i, g) for i, g in enumerate(grid)]
        best[pol] = max(sc)[2]
        print(f"calibration grid {pol}:", ", ".join(f"{g}={s:+.4f}" for s, _, g in sc))
    print("frozen:", best)
    for title, W in (("CALIBRATION larger24+acab24 (in-sample)", CAL),
                     ("HOLDOUT fcvab24 = exact bd3bfbe9 tape, venue outcomes", HO),
                     ("SECONDARY HOLDOUT dsab24/dsob24x2/integ24 (NOT bd3 config; own-oracle outcomes)", HO2)):
        b = evaluate(W, "a", {})
        print(f"\n#### {title}\n" + HDR)
        print(table("(a) current", b))
        print(table(f"(b) deep {best['b']}", evaluate(W, "b", best["b"]), b))
        print(table(f"(c) excursion {best['c']}", evaluate(W, "c", best["c"]), b))
