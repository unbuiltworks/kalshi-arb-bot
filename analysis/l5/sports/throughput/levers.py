"""Task 2: throughput levers vs the live trading-first policy (release
010af772). OFFLINE, THEORETICAL, pre-reward: recorded books + international
fair, modelled maker fills (touch = optimistic, through = strict), 3 s
latency, maker fee 0, rewards NOT modelled. In-sample 21 Nov, out-of-sample
28 Nov closed games (levers were specified before the 28 Nov run and are not
tuned on it). Paired difference = sum over markets traded by either policy
of (lever - baseline) settled P&L, with its SE. Nothing here is realized."""
import json, os, sys
import multiprocessing as mp
from collections import defaultdict
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C

L = C.LIVE_POL
LEVERS = [
    ("L0 live baseline (2 slots)", {}, {}),
    ("a1 join touch when edge holds", {"price_mode": "join"}, {}),
    ("a2 anchor at fair-2c instead of refusing", {"price_mode": "anchor"}, {}),
    ("a3 join+anchor = min(touch, fair-2c)", {"price_mode": "join_anchor"}, {}),
    ("b1 pause-depth instead of pull", {"pause_depth": True, "pause_min_size": True}, {}),
    ("b2 pull only the threatened side", {"pause_side": True}, {}),
    ("b3 threatened side to pause-depth, other side normal", {"pause_side": True, "pause_depth": True, "pause_min_size": True}, {}),
    ("b4 shorter pauses (jump 5 s, vol calm 20 s)", {}, {"jump_pause_s": 5.0, "vol_calm_s": 20.0}),
    ("c1 ladder 2 levels, deeper level needs edge>=3c", {}, {"ladder_levels": 2, "ladder_step_ticks": 2}, ),
    ("c2 ladder 3 levels, deeper levels need edge>=4c", {}, {"ladder_levels": 3, "ladder_step_ticks": 2}),
    ("c3 clip 4 when edge>=3c", {"size_edge": [["0.03", "4"]]}, {}),
    ("c4 clip 4 when edge>=4c", {"size_edge": [["0.04", "4"]]}, {}),
    ("d1 3 market slots (caps fixed)", {}, {"max_markets": 3}),
    ("d2 4 market slots (caps fixed)", {}, {"max_markets": 4}),
    ("d3 2 slots + flat rotation 300 s", {}, {"flat_rotate_s": 300.0}),
    ("d4 2 slots + flat rotation 120 s", {}, {"flat_rotate_s": 120.0}),
    ("d5 2 slots + release balanced", {}, {"release_balanced": True}),
    ("d6 unlimited slots (opportunity ceiling; NOT a proposal)", {}, {"max_markets": None}),
]
# ladder edge minimums for c1/c2
LEVERS[8][1]["ladder_edge_min"] = "0.03"
LEVERS[9][1]["ladder_edge_min"] = "0.04"
COMBOS = [
    ("X1 a1+b2+d3", {"price_mode": "join", "pause_side": True}, {"flat_rotate_s": 300.0}),
    ("X2 a3+b2+d3", {"price_mode": "join_anchor", "pause_side": True}, {"flat_rotate_s": 300.0}),
    ("X3 a1+d3", {"price_mode": "join"}, {"flat_rotate_s": 300.0}),
    ("X4 a1+b2+d3+d1(3 slots)", {"price_mode": "join", "pause_side": True}, {"flat_rotate_s": 300.0, "max_markets": 3}),
]
if os.getenv("TP_COMBOS"):
    LEVERS = LEVERS[:1] + COMBOS
if os.getenv("TP_UNL"):
    # price/pause/size levers with every market allowed to quote, so the
    # result is not dominated by which two markets captured the slots
    keep = ("L0", "a1", "a3", "b1", "b2", "b3", "b4", "c1", "c3")
    LEVERS = [(n.replace("(2 slots)", "") + " [unlimited slots]", p_, dict(s_, max_markets=None))
              for n, p_, s_ in LEVERS if n.split()[0] in keep]
DATA = {}


def job(arg):
    setn, fill, i = arg
    name, pol, sim = LEVERS[i]
    r = C.run(DATA[setn], dict(L, **pol), dict(C.LIVE_SIM, **sim), fill)
    sp = defaultdict(lambda: [0, 0.0])
    for x in r["rows"]:
        if int(x["fills"]):
            sp[C.sport(x["slug"])][0] += int(x["fills"])
            sp[C.sport(x["slug"])][1] += float(x["trading_pnl"] or 0)
    return (setn, fill, i, C.summary(r), {k: v for k, v in sp.items()},
            [(x["slug"], x["trading_pnl"], x["fills"]) for x in r["rows"]])


if __name__ == "__main__":
    print(__doc__)
    for n in C.SETS:
        DATA[n] = C.load(n)
    jobs = [(n, f, i) for n in C.SETS for f in ("touch", "through")
            for i in range(len(LEVERS))]
    with mp.get_context("fork").Pool(4) as pool:
        res = pool.map(job, jobs)
    R = {(a, b, c): (d, e, g) for a, b, c, d, e, g in res}
    out = {}
    for n in C.SETS:
        for f in ("touch", "through"):
            base = R[(n, f, 0)]
            brow = {s: (p, fl) for s, p, fl in base[2]}
            print(f"\n#### {n} [{f}]")
            print("| lever | settled P&L | matched | residual | fills | orders | spend | cap tw $ | unpaired tw $ | peak unpaired $ | worst mkt | paired vs L0 (±SE, n) | fills by sport (pnl) |")
            print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
            for i, (name, _p, _s) in enumerate(LEVERS):
                sm, sp, rows = R[(n, f, i)]
                d = [float(p or 0) - float(brow[s][0] or 0) for s, p, fl in rows
                     if int(fl) or int(brow[s][1])]
                k = len(d); mu = sum(d) / k if k else 0.0
                se = ((sum((x - mu) ** 2 for x in d) / (k - 1)) ** 0.5 * k ** 0.5) if k > 1 else 0.0
                sps = " ".join(f"{a}:{v[0]}({v[1]:+.2f})" for a, v in sorted(sp.items()))
                print(f"| {name} | {sm['pnl']:+.2f} | {sm['matched']:+.2f} | {sm['residual']:+.2f} | {sm['fills']} | {sm['orders']} | {sm['spend']:.2f} "
                      f"| {sm['cap_tw']:.2f} | {sm['unp_tw']:.2f} | {sm['unp_peak']:.2f} | {sm['worst']:+.2f} | {sum(d):+.2f} ± {se:.2f} (n {k}) | {sps} |")
                out[f"{n}|{f}|{name}"] = dict(sm, paired=sum(d), paired_se=se, n=k, sports=sp)
    tag = "combos" if os.getenv("TP_COMBOS") else "unlimited" if os.getenv("TP_UNL") else "levers"
    json.dump(out, open(f"analysis/l5/sports/throughput/{tag}_result.json", "w"), indent=1, default=str)
