"""Four-market release candidate: 2 slots (live) vs 4 slots, pause-depth,
economic slot rotation, pause-side and the opening pace. OFFLINE,
THEORETICAL, PRE-REWARD: recorded two-venue books, modelled maker fills
(touch = optimistic and queue-blind, through = the level must trade
through), 3 s latency, maker fee 0, rewards NOT modelled. In-sample 21 Nov,
out-of-sample 28 Nov. Rotation parameters are tuned on the in-sample tape
ONLY (FM_TUNE=1) and then frozen in ROT below. Nothing here is realized.

  FM_TUNE=1 python analysis/l5/sports/throughput/four_market.py   # IS grid
  python analysis/l5/sports/throughput/four_market.py             # table
"""
import itertools, json, os, sys
import multiprocessing as mp
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C

# engine default PMUS_RN1_PAUSE_DEPTH_COMPLETIONS=0: a completion keeps its
# ordinary price and size during a pause (PD_OLD = the earlier behaviour,
# as THROUGHPUT_20261129 lever b1 modelled it)
PD_OLD = {"pause_depth": True, "pause_min_size": True}
PD = dict(PD_OLD, pause_completions_normal=True)
PS = {"pause_side": True}
# frozen after the in-sample grid (FOUR_MARKET_TUNE_20261129.txt)
ROT = json.loads(os.getenv("FM_ROT") or "null") or {
    "econ_rotate": True, "rot_margin": "0.02", "rot_min_edge": "0",
    "rot_min_hold_s": 300.0, "rot_backoff_s": 600.0, "rot_gap_s": 600.0,
    "rot_persist_s": 600.0}
VARIANTS = [
    ("V0 live: 2 slots", {}, {}),
    ("V1 4 slots", {}, {"max_markets": 4}),
    ("V2 4 slots + pause-depth", PD, {"max_markets": 4}),
    ("V3 4 slots + pause-depth + rotation", PD, dict(ROT, max_markets=4)),
    ("V4 4 slots + pause-depth + pause-side", dict(PD, **PS),
     {"max_markets": 4}),
    ("V5 4 slots + pause-depth + pause-side + rotation", dict(PD, **PS),
     dict(ROT, max_markets=4)),
    ("V6 4 slots + rotation (no pause-depth)", {}, dict(ROT, max_markets=4)),
    ("V7 = V3 + opening pace 3/min", PD,
     dict(ROT, max_markets=4, open_pace_per_min=3)),
    ("V8 2 slots + pause-depth (reference)", PD, {}),
    ("V9 2 slots + pause-depth + rotation (reference)", PD, dict(ROT)),
    ("V10 = V2 with completions deepened too (earlier behaviour)", PD_OLD,
     {"max_markets": 4}),
    ("V11 = V5 + opening pace 3/min", dict(PD, **PS),
     dict(ROT, max_markets=4, open_pace_per_min=3)),
]
# grid 1 (four_market_tune_grid1_result.json, run before the completion
# fix): margin 0.005/0.01/0.015 x min edge -0.005/0 x hold 60/120/300 x
# backoff 300/600 at gap 60 -> 100-190 rotations in 3.8 h and 3x the
# orders of V2 at every point. Grid 2 (FOUR_MARKET_TUNE_GRID2_20261129.txt):
# margin 0.01/0.02/0.03 x hold 120/300/600 x backoff 600/1800 x gap
# 60/300/600: 21-143 rotations, still 2-3.5x the orders of V2 and LESS
# committed capital, because the best "edge at the touch" is usually a book
# that is stale for seconds after the international price moved. Grid 3
# adds persistence of the candidate's edge.
GRID = [{"econ_rotate": True, "rot_margin": a, "rot_min_edge": "0",
         "rot_min_hold_s": 300.0, "rot_backoff_s": 600.0, "rot_gap_s": g,
         "rot_persist_s": ps}
        for a, g, ps in itertools.product(
            ("0.01", "0.02"), (60.0, 300.0, 600.0),
            (0.0, 60.0, 180.0, 600.0))]
DATA = {}


def job(arg):
    setn, fill, pol, sim = arg
    r = C.run(DATA[setn], dict(C.LIVE_POL, **pol), dict(C.LIVE_SIM, **sim),
              fill)
    sm = C.summary(r)
    sm["rotations"] = r["capital"].get("rotations", 0)
    sm["rest_tw"] = r["capital"]["time_weighted_resting_usd"]
    sm["paced"] = sum(int(x["decisions"].get("paced", 0)) for x in r["rows"])
    sm["span_h"] = r["capital"]["span_s"] / 3600.0
    return sm, [(x["slug"], x["trading_pnl"], x["fills"]) for x in r["rows"]]


def paired(rows, brows):
    b = {s: (p, fl) for s, p, fl in brows}
    d = [float(p or 0) - float(b[s][0] or 0) for s, p, fl in rows
         if int(fl) or int(b[s][1])]
    k = len(d)
    mu = sum(d) / k if k else 0.0
    se = ((sum((x - mu) ** 2 for x in d) / (k - 1)) ** 0.5 * k ** 0.5) \
        if k > 1 else 0.0
    return sum(d), se, k


if __name__ == "__main__":
    print(__doc__)
    tune = bool(os.getenv("FM_TUNE"))
    sets = ["IS_21nov"] if tune else list(C.SETS)
    for n in sets:
        DATA[n] = C.load(n)
    if tune:
        var = [("V0 live: 2 slots", {}, {}),
               ("V2 4 slots + pause-depth", PD, {"max_markets": 4})] + \
            [("G %s" % json.dumps({k: v for k, v in g.items()
                                   if k != "econ_rotate"}), PD,
              dict(g, max_markets=4)) for g in GRID]
    else:
        var = VARIANTS
    jobs = [(n, f, p_, s_) for n in sets for f in ("touch", "through")
            for _nm, p_, s_ in var]
    with mp.get_context("fork").Pool(int(os.getenv("FM_PROCS", "3"))) as pool:
        res = pool.map(job, jobs, chunksize=1)
    it = iter(res)
    out = {}
    for n in sets:
        for f in ("touch", "through"):
            block = [next(it) for _ in var]
            base = block[0]
            print(f"\n#### {n} [{f}]  (THEORETICAL, pre-reward)")
            print("| variant | settled P&L | fills | orders | orders/h | "
                  "paired vs V0 (±SE, n) | worst mkt | peak unpaired $ | "
                  "tw committed $ | tw resting $ | rotations | paced |")
            print("|---|---|---|---|---|---|---|---|---|---|---|---|")
            for (name, _p, _s), (sm, rows) in zip(var, block):
                d, se, k = paired(rows, base[1])
                print(f"| {name} | {sm['pnl']:+.2f} | {sm['fills']} | "
                      f"{sm['orders']} | {sm['orders'] / sm['span_h']:.0f} | "
                      f"{d:+.2f} ± {se:.2f} (n {k}) | {sm['worst']:+.2f} | "
                      f"{sm['unp_peak']:.2f} | {sm['cap_tw']:.2f} | "
                      f"{sm['rest_tw']:.2f} | {sm['rotations']} | "
                      f"{sm['paced']} |")
                out[f"{n}|{f}|{name}"] = dict(sm, paired=d, paired_se=se, n=k)
    tag = "four_market_tune" if tune else "four_market"
    json.dump(out, open(f"analysis/l5/sports/throughput/{tag}_result.json",
                        "w"), indent=1, default=str)
