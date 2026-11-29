"""Inventory / queue levers on both recorded slates (29 Nov 2026).
OFFLINE / THEORETICAL / PRE-REWARD; nothing here is realized.

    python3 analysis/l5/sports/throughput/inv_queue_eval.py [group ...]

Groups: U (every market quoting, no request budget), S4 (four slots, pace
3/min, shared request budget), Q (queue-model variants on a subset).
Base policy = what Window A actually ran: trading-first, 2c edge against
the conservative band, hedge at fair + 1c, pause-DEPTH with the pause
minimum size, three ladder levels two ticks apart. Simulation: place 0.9 s
and cancel 0.55 s per order in sequence, one decision per market every 5 s
(all three from the Window A log), recording holes void resting bids.
Paired = sum over markets traded by either policy of (variant - base)
settled P&L, +/- SE (n). Results merge into inv_queue_result.json."""
import json
import math
import multiprocessing as mp
import os
import statistics
import sys
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402

OUT = "analysis/l5/sports/throughput/inv_queue_result.json"
DP = dict(SCM.LIVE_POL, pause_depth=True, pause_min_size=True,
          pause_completions_normal=True)
CAL = {"place_latency_s": 0.9, "cancel_latency_s": 0.55, "step_s": 5.0,
       "ladder_levels": 3, "ladder_step_ticks": 2}
SU = dict(SCM.UNL, **CAL)
S4 = dict(SCM.LIVE_SIM, max_markets=4, open_pace_per_min=3,
          req_budget={"rps": 0.6, "burst": 6, "place": 2, "cancel": 2},
          **CAL)
EC = {"size_edge": [["0.03", "4"]], "size_edge_no_pause": True,
      "size_edge_complete": "4"}
COMBO = dict(inv_ladder=True, inv_pause_heavy=True, completion_first=True)


def _levers(sim):
    return {
        "B0 base (Window A policy)": (DP, sim),
        "R1 refresh tolerance 1 tick": (DP, dict(sim, refresh_tol_ticks=1)),
        "R2 refresh tolerance 2 ticks": (DP, dict(sim, refresh_tol_ticks=2)),
        "K1 existing keep-deeper 1 tick (level 0)": (
            DP, dict(sim, keep_deeper_ticks=1)),
        "P1 premium 0.25c per unpaired contract ahead": (
            dict(DP, conc_held="0.0025"), sim),
        "P2 premium 0.5c per unpaired contract ahead": (
            dict(DP, conc_held="0.005"), sim),
        "PC old TF_CONC 0.5c (counts own contracts)": (
            dict(DP, conc="0.005"), sim),
        "IL opposite-side ladder only as fresh openings": (
            dict(DP, inv_ladder=True), sim),
        "IP no heavy-side extension while paused": (
            dict(DP, inv_pause_heavy=True), sim),
        "CF completion first": (dict(DP, completion_first=True), sim),
        "CE completion sized to the imbalance": (
            dict(DP, pause_completions_normal=False, complete_exact=True),
            sim),
        "A2 full clip only with 2c spare edge": (
            dict(DP, adapt_size={"edge": "0.02"}), sim),
        "E4 edge clip 4 at >= 3c (owner decision)": (dict(DP, **EC), sim),
        "X1 IL + IP + CF": (dict(DP, **COMBO), sim),
        "X2 IL + IP + CF + R2": (dict(DP, **COMBO),
                                 dict(sim, refresh_tol_ticks=2)),
        "L1 one ladder level instead of three": (
            DP, dict(sim, ladder_levels=1)),
        "D0 pauses withhold (pause-depth off)": (
            dict(SCM.LIVE_POL), sim),
        "V1 in-play only": (dict(DP, phase="live"), sim),
        "T3 legacy 3 s latency, every frame (earlier studies)": (
            DP, dict(sim, place_latency_s=None, cancel_latency_s=None,
                     step_s=None)),
    }


QV = {"queue": {}, "queue_opt": {"queue_cancel": "ahead",
                                 "queue_hit_frac": 1.0},
      "queue_pess": {"queue_cancel": "behind", "queue_hit_frac": 0.25}}
VARIANTS = {"U": _levers(SU), "S4": _levers(S4)}
VARIANTS["Q"] = {k: v for k, v in _levers(SU).items()
                 if k[:2] in ("B0", "R2", "IL", "IP", "X2", "D0", "V1",
                              "E4", "L1")}
S2 = dict(S4, max_markets=2)
# calibration group: the Window A policy at the live slot counts, all five
# fill models (campaigns 87 / 89 ran 2 slots, Window A 4)
VARIANTS["C"] = {"B0 two slots": (DP, S2), "C4 four slots": (DP, S4),
                 "C2n two slots, no request budget, no pace": (
                     DP, dict(S2, req_budget=None, open_pace_per_min=None))}
FILLS = {"U": ("touch", "through", "queue"),
         "S4": ("touch", "through", "queue"),
         "Q": ("queue_opt", "queue_pess"),
         "C": ("touch", "through", "queue", "queue_opt", "queue_pess")}
_DATA = {}


def job(arg):
    group, name, label, fill = arg
    if name not in _DATA:
        _DATA[name] = SCM.load(name)
    pol, sim = VARIANTS[group][label]
    sim = dict(sim, keep_fills=True, **QV.get(fill, {}))
    r = SCM.run(_DATA[name], pol, sim,
                "queue" if fill.startswith("queue") else fill)
    s = SCM.summary(r)
    rows = r["rows"]
    dsum = lambda k: sum(int(x["decisions"].get(k, 0))  # noqa: E731
                         for x in rows)
    ps = [p for x in rows for p in x.get("pair_s") or []]
    s.update(
        cancels=sum(int(x.get("cancels", 0)) for x in rows),
        requests=sum(int(x.get("requests", 0)) for x in rows),
        contracts=sum(float(x["contracts"]) for x in rows),
        same_px=dsum("replace_same_px_30s"), kept_tol=dsum("kept_tol"),
        placed_open=dsum("placed_open"),
        placed_complete=dsum("placed_complete"),
        deferred_complete=dsum("deferred_complete"),
        deferred_open=dsum("deferred_open"), yielded=dsum("yield_to_completion"),
        queue_lost=round(sum(float(x.get("queue_lost", 0)) for x in rows), 1),
        queue_kept=round(sum(float(x.get("queue_kept", 0)) for x in rows), 1),
        pairs=len(ps),
        pair_s_median=round(statistics.median(ps), 1) if ps else None,
        unpaired_at_end=sum(1 for x in rows
                            if x.get("unpaired_open_since") is not None),
        open_fills=sum(1 for x in rows for f in x.get("fill_list") or []
                       if f["role"] != "complete"),
        fill_wait_s=sorted(round(f["t"] - f["placed_t"]) for x in rows
                           for f in x.get("fill_list") or []
                           if f.get("placed_t") is not None),
        stale_fills=sum(int(x.get("stale_fills", 0)) for x in rows),
        hours=round(SCM.hours(_DATA[name]), 2))
    per = {x["slug"]: (float(x["trading_pnl"] or 0), int(x["fills"]))
           for x in rows}
    return group, name, label, fill, s, per


def main():
    groups = sys.argv[1:] or ["U", "S4", "Q"]
    jobs = [(g, n, lab, f) for g in groups for n in SCM.SETS
            for lab in VARIANTS[g] for f in FILLS[g]]
    res = json.load(open(OUT)) if os.path.exists(OUT) else {}
    per_all = {}
    with mp.Pool(int(os.getenv("NPROC", "3"))) as pool:
        for g, n, lab, f, s, per in pool.imap_unordered(job, jobs):
            res.setdefault(g, {}).setdefault(n, {}).setdefault(
                lab, {})[f] = s
            per_all[(g, n, lab, f)] = per
            print(g, n, f, lab[:2], s["pnl"], s["fills"], s["orders"],
                  flush=True)
    for g in groups:
        base = next(iter(VARIANTS[g]))
        for n in SCM.SETS:
            for f in FILLS[g]:
                b = per_all[(g, n, base, f)]
                for lab in VARIANTS[g]:
                    v = per_all[(g, n, lab, f)]
                    d = [v[s][0] - b[s][0] for s in b if b[s][1] or v[s][1]]
                    k = len(d)
                    m = sum(d) / k if k else 0.0
                    se = math.sqrt(sum((x - m) ** 2 for x in d) /
                                   (k - 1) / k) * k if k > 1 else 0.0
                    res[g][n][lab][f]["paired"] = [round(m * k, 3),
                                                   round(se, 3), k]
    json.dump(res, open(OUT, "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
