"""Patient complementary acquisition: OFFLINE counterfactual on the calibrated replay.

MODELLED ONLY.  Calibrated replay = bias_decomp.replay(conservative, cancels
applied): logged placements, logged cancels attributed by the declared rule,
whole-order fills only when a later STEP book trades one tick through.

Overlay (one extra maker order, never a taker): while the replayed inventory
holds an unmatched lot on side S, rest a bid on the other side at
p* = floor_cent(0.96 - avg cost of S) (pair cost <= 0.96, maker fee 0), for
qty = unmatched qty, re-sized each step.  It fills under the same conservative
rule.  Hard caps kept: unmatched <= 0.40 $, exposure <= 2.00 $, window
worst-case loss <= 0.50 $ (an add that would breach any is skipped), no add
after t >= 270 s, no new first leg (the overlay only ever completes).
Outcome: venue table if present, else SETTLE_RECON outcome_own (UNVERIFIED).
"""
import json, sys
from collections import defaultdict
from decimal import Decimal as D, ROUND_FLOOR
sys.path.insert(0, __import__("os").path.dirname(__file__))
from bias_decomp import Z, T, book, window, replay, load_venue

CAP_PAIR = D("0.96"); MAX_UNM = D("0.40"); MAX_EXP = D("2.00"); MAX_LOSS = D("0.50")


def settle(fills, win):
    q = defaultdict(lambda: Z); c = defaultdict(lambda: Z)
    for sd, qty, px in fills:
        q[sd] += qty; c[sd] += qty * px
    mt = min(q["UP"], q["DOWN"])
    net = sum(((q[s] if s == win else Z) - c[s] for s in ("UP", "DOWN")), Z)
    return net, mt, abs(q["UP"] - q["DOWN"])


def run(ss, orders, win, overlay):
    filled_at, _ = replay(ss, orders, "conservative", True)
    by_step = defaultdict(list)
    for t, i in filled_at.items():
        o = orders[t]; by_step[i].append((o["side"], o["q"], o["px"]))
    fills = []; extra = Z; po = None
    for i, s in enumerate(ss):
        bk = book(s)
        if overlay and po and bk is not None:
            b, a = bk
            own = a if po[0] == "UP" else 1 - b
            if own <= po[2] - T:
                fills.append(po); extra += po[1]; po = None
        fills += by_step.get(i, [])
        po = None
        if not overlay or D(str(s.get("t_in_window_s") or 0)) >= 270:
            continue
        q = {"UP": Z, "DOWN": Z}; c = {"UP": Z, "DOWN": Z}
        for sd, qty, px in fills:
            q[sd] += qty; c[sd] += qty * px
        heavy = "UP" if q["UP"] > q["DOWN"] else "DOWN" if q["DOWN"] > q["UP"] else None
        if heavy is None:
            continue
        light = "DOWN" if heavy == "UP" else "UP"
        unm = q[heavy] - q[light]
        avg = c[heavy] / q[heavy]
        px = ((CAP_PAIR - avg) / T).to_integral_value(ROUND_FLOOR) * T
        if px <= 0:
            continue
        cost = sum(c.values()) + unm * px
        worst = max(cost - (q[s] + (unm if s == light else Z)) for s in ("UP", "DOWN"))
        if cost > MAX_EXP or worst > MAX_LOSS:
            continue
        po = (light, unm, px)
    return settle(fills, win), extra


def main(venue_p, files):
    v = load_venue(venue_p)
    tot = defaultdict(lambda: Z); n = 0; diffs = []
    for f in files:
        steps = defaultdict(list); own = {}
        for l in open(f):
            lab, _, j = l.partition(" ")
            d = json.loads(j)
            if lab == "L5_BTC5M_STEP":
                steps[d["market"]].append(d)
            elif lab == "L5_BTC5M_SETTLE_RECON":
                own[d["market"]] = d.get("outcome_own")
        for m, ss in steps.items():
            win = v[m][0] if m in v else own.get(m)
            if win not in ("UP", "DOWN"):
                continue
            n += 1; tot["venue_outcomes"] += 1 if m in v else 0
            orders, _ = window(ss, win)
            (bn, bm, br), _ = run(ss, orders, win, False)
            (pn, pm, pr), ex = run(ss, orders, win, True)
            tot["base_net"] += bn; tot["base_matched"] += bm; tot["base_resid"] += br
            tot["pat_net"] += pn; tot["pat_matched"] += pm; tot["pat_resid"] += pr; tot["overlay_qty"] += ex
            diffs.append(pn - bn)
    import statistics as st
    diffs = [float(x) for x in diffs]; mu = st.mean(diffs); se = st.pstdev(diffs) / (len(diffs) ** 0.5)
    print(f"windows {n} (venue outcomes {tot['venue_outcomes']})")
    for k in ("base_net", "pat_net", "base_matched", "pat_matched", "base_resid", "pat_resid", "overlay_qty"):
        print(f"  {k:14s} {tot[k]:+.4f}")
    print(f"  paired diff/window {mu:+.5f}  se {se:.5f}  95%CI [{mu-2*se:+.5f}, {mu+2*se:+.5f}]  windows improved {sum(1 for d in diffs if d>0)} worse {sum(1 for d in diffs if d<0)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
