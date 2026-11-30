"""Best-bid ladder configurations (30 Nov) on IDENTICAL recorded tapes.
REPLAY / SIMULATED: conservative queue-position fills, 3 s latency, maker
fee 0, gap guard, recorded settlement of simulated fills. Rewards $0 (none
verified); qualifying time is THEORETICAL resting contract-seconds within
3c of the venue mid. Nothing here is realized.

  PROD  live trading-first policy (reference)
  A     best-bid touch only                 (PMUS_BEST_BID_LEVELS=0)
  B     progressive from 2 ticks behind      (PMUS_BEST_BID_PROGRESSIVE=1)
  C     ladder 1,2,3 ticks behind            (PMUS_BEST_BID_LEVELS=1,2,3)
  D     persistent ladder 0,1,2,3            (PMUS_BEST_BID_LEVELS=0,1,2,3)
Common: 3 slots, $60 campaign, open pace 3/min, max 2 contracts/order,
$12/market, $10 unpaired, pair cap 0.97, AS 0.01, min edge 0.01, any pause
holds new bids, activity slots.

    python3 analysis/l5/sports/throughput/best_bid_ladder_replay.py
"""
import bisect
import json
import multiprocessing as mp
import random
import sys
from collections import Counter
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from levers_scale import _fair_series  # noqa: E402

OUT = "analysis/l5/sports/throughput/best_bid_ladder_result.json"
BASE = dict(SCM.LIVE_SIM, max_markets=3, ladder_levels=2,
            campaign_usd="60", open_pace_per_min=3)
BB = {"best_bid": True, "tf_conservative": True, "bb_as_usd": "0.01",
      "bb_min_edge_usd": "0.01", "bb_qty": 2, "bb_max_qty": 2,
      "bb_per_market_usd": "12", "bb_unpaired_usd": "10"}
BBS = dict(BASE, activity_s=900.0, pauses=True, ladder_levels=1)
VARIANTS = {"PROD": (SCM.LIVE_POL, BASE),
            "A_touch": (BB, BBS),
            "B_progressive": (dict(BB, bb_progressive=True), BBS),
            "C_ladder_123": (dict(BB, bb_levels=[1, 2, 3]), BBS),
            "D_ladder_0123": (dict(BB, bb_levels=[0, 1, 2, 3]), BBS)}
SETS = ["IS_21nov", "OOS_28nov"]
_D = {}


def _data(n):
    if n not in _D:
        _D[n] = SCM.load(n)
    return _D[n]


def markouts(d, r):
    fr, meta = d
    acc = {h: [] for h in (30, 120, 300)}
    acq = []
    for row in r["rows"]:
        fl = row.get("fill_list") or []
        if not fl:
            continue
        ts, vs = _fair_series(fr[row["slug"]], meta[row["slug"]]["flip"])
        for f in fl:
            if f.get("fair_side") is not None:
                acq.append(float(f["fair_side"]) - float(f["px"]))
            for h in acc:
                i = bisect.bisect_left(ts, f["t"] + h) if ts else 0
                if not ts or i >= len(ts):
                    continue
                fy = vs[i]
                acc[h].append((((fy if f["side"] == "YES" else 1 - fy) -
                                float(f["px"])) * float(f["qty"]),
                               float(f["qty"])))
    m = {"%ds" % h: {"mean_c_per_contract": round(
        100 * sum(a for a, _q in v) / sum(q for _a, q in v), 2) if v else
        None, "fills": len(v)} for h, v in acc.items()}
    m["fair_minus_px_at_fill_c"] = round(100 * sum(acq) / len(acq), 2) \
        if acq else None
    return m


def job(arg):
    name, var = arg
    pol, sim = VARIANTS[var]
    d = _data(name)
    r = SCM.run(d, pol, dict(sim, keep_fills=True), "queue")
    s = SCM.summary(r)
    dec = Counter()
    for x in r["rows"]:
        dec.update({k: int(v) for k, v in x["decisions"].items()})
    h = SCM.hours(d)
    s["hours"] = round(h, 2)
    s["fills_per_h"] = round(s["fills"] / h, 2)
    s["contracts"] = sum(float(x["contracts"]) for x in r["rows"])
    s["cancels"] = sum(int(x["cancels"]) for x in r["rows"])
    s["cancel_rate"] = round(s["cancels"] / max(1, s["orders"]), 3)
    s["cancel_reasons"] = {k[10:]: v for k, v in dec.items()
                           if k.startswith("bb_cancel:")}
    s["limits"] = {k: v for k, v in dec.items()
                   if k in ("campaign_cap", "paced", "bb_market_caps",
                            "bb_pair_cap")}
    s["qual_contract_h"] = round(dec.get("bb_qual_contract_s", 0) / 3600, 2)
    s["reward_usd"] = 0.0
    s["markouts"] = markouts(d, r)
    s["per_market"] = {x["slug"]: float(x["trading_pnl"] or 0)
                       for x in r["rows"]}
    s["fill_levels"] = dict(Counter(
        "L%s" % f.get("level") for x in r["rows"]
        for f in x.get("fill_list") or []))
    return (name, var), s


def boot(a, b, n=4000, seed=1):
    ks = sorted(set(a) | set(b))
    dif = [a.get(k, 0.0) - b.get(k, 0.0) for k in ks]
    dif = [x for x in dif if x != 0.0] or [0.0]
    rnd = random.Random(seed)
    sims = sorted(sum(rnd.choice(dif) for _ in dif) for _ in range(n))
    return {"diff": round(sum(dif), 2), "ci90": [round(sims[n // 20], 2),
                                                 round(sims[-n // 20], 2)],
            "p_le_0": round(sum(x <= 0 for x in sims) / n, 3),
            "markets": len(dif)}


def main():
    args = [(n, v) for n in SETS for v in VARIANTS]
    with mp.Pool(min(5, len(args))) as p:
        got = dict(p.map(job, args))
    out = {"label": "REPLAY / SIMULATED queue fills; settled = recorded "
                    "settlement of simulated fills; rewards $0 (none "
                    "verified); NOT realized", "rows": [], "paired": {}}
    for (n, v), s in got.items():
        row = {k: v_ for k, v_ in s.items() if k != "per_market"}
        out["rows"].append(dict(row, set=n, variant=v))
        print("%-9s %-14s ord %4d fills %3d (%.2f/h) ctr %4.0f pnl %6.2f "
              "pair %5.2f res %6.2f worst %6.2f commit pk %6.2f tw %6.2f "
              "unp %5.2f canc %.2f qual %6.2f mo %s" % (
                  n, v, s["orders"], s["fills"], s["fills_per_h"],
                  s["contracts"], s["pnl"], s["matched"], s["residual"],
                  s["worst"], s["commit_peak"], s["cap_tw"], s["unp_peak"],
                  s["cancel_rate"], s["qual_contract_h"],
                  {k: v_.get("mean_c_per_contract") if isinstance(v_, dict)
                   else v_ for k, v_ in s["markouts"].items()}))
    for v in VARIANTS:
        if v == "A_touch":
            continue
        a = {}
        b = {}
        for n in SETS:
            a.update({n + k: x for k, x in got[(n, v)]["per_market"].items()})
            b.update({n + k: x for k, x in
                      got[(n, "A_touch")]["per_market"].items()})
        out["paired"][v + "_minus_A"] = boot(a, b)
        print(v, "- A", out["paired"][v + "_minus_A"])
    open(OUT, "w").write(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
