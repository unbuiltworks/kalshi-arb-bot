"""Simplified favorite acquisition (PMUS_BEST_BID_ACQ_SIMPLE) against Route B
and the current favorite mode (2 Dec 2026). OFFLINE, SIMULATED: the same
recorded two-venue tapes as favorite_accumulation_replay.py (21 Nov, 28 Nov;
US book refresh about 27 s), queue-position fills, the harness model of
best-bid mode (src.pmus_directional_backtest: bb_acq = PMUS_BEST_BID_ACQ,
bb_acq_depth / bb_acq_hedge_depth = PMUS_BEST_BID_ACQ_DEPTH / _HEDGE_DEPTH,
bb_simple / bb_acq_min_edge / bb_acq_clip = PMUS_BEST_BID_ACQ_SIMPLE /
_MIN_EDGE / _CLIP), venue settlement per market. No order, no venue, no
money. Maker fee 0 (PMUS maker), rewards 0 (none verified per order).

Identical inputs and risk budget for every row: $1.00 joint residual cap,
$12 per market, pair cap 0.97, 2-contract ceiling, $3 campaign loss stop
counting resting bids, $60 campaign, pauses, 3 opens/min. Simple-profile
rows size and fill in 0.01 steps (venue minimum 0.01); the other rows in
whole contracts (the existing queue model floors partial fills).

    python3 analysis/l5/sports/throughput/favorite_simple_replay.py \\
        OUT.json [slots ...]
"""
import collections
import json
import multiprocessing as mp
import os
import random
import sys

sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, '.')
for _k in [k for k in os.environ if k.startswith("PMUS_")]:
    os.environ.pop(_k)
import scale_common as SCM  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402

SETS = ("IS_21nov", "OOS_28nov")
BB = {"best_bid": True, "tf_conservative": True, "bb_as_usd": "0.01",
      "bb_min_edge_usd": "0.01", "bb_qty": 2, "bb_max_qty": 2,
      "bb_per_market_usd": "12", "bb_unpaired_usd": "1",
      "bb_pair_admit": True, "bb_levels": [0]}
FAV = dict(BB, bb_acq="favorite", bb_acq_hyst="0.02", bb_acq_clip=1)
DEP = dict(FAV, bb_acq_depth=True, bb_acq_hedge_depth=True)


def simple(clip="1", usd=None):
    """PMUS_BEST_BID_ACQ_SIMPLE with its defaults: the production fair-value
    gates (conservative fair, AS 0.01, min edge 0.01, guard)."""
    return dict(FAV, bb_simple=True, bb_acq_clip=clip,
                **({} if usd is None else {"bb_acq_clip_usd": usd}))


def relaxed(edge, clip="1"):
    """OFFLINE ONLY: + PMUS_BEST_BID_ACQ_FRESH_FAIR=1,
    PMUS_BEST_BID_ACQ_SKIP_NOT_CHEAP=1, PMUS_BEST_BID_ACQ_MIN_EDGE=edge."""
    return dict(simple(clip), bb_acq_fresh_fair=True,
                bb_acq_skip_not_cheap=True, bb_acq_min_edge=edge)


VARIANTS = collections.OrderedDict([
    ("Route B", BB),
    ("favorite (production)", FAV),
    ("favorite (production), single-level model",
     {k: v for k, v in FAV.items() if k != "bb_levels"}),
    ("favorite + depth + hedge depth", DEP),
    ("simple (gates unchanged), clip 1", simple()),
    ("simple (gates unchanged), clip 0.2", simple("0.2")),
    ("simple (gates unchanged), $0.20 notional", simple(usd="0.20")),
    ("relaxed: fresh fair, no AS, no not-cheap, min edge 0.01",
     relaxed("0.01")),
    ("relaxed, min edge 0.005", relaxed("0.005")),
    ("relaxed, min edge 0", relaxed("0")),
    ("relaxed, min edge 0.01, clip 0.2", relaxed("0.01", "0.2")),
    ("relaxed, min edge 0, clip 0.2", relaxed("0", "0.2")),
])


def job(a):
    name, var, slots = a
    pol = VARIANTS[var]
    sim = dict(SCM.LIVE_SIM, max_markets=slots, ladder_levels=1,
               campaign_usd="60", open_pace_per_min=3, activity_s=900.0,
               pauses=True, keep_fills=True, loss_stop_usd="3",
               bb_min_qty="0.01")
    B.PRODUCTION_CFG["residual_cap_usd"] = "1"
    d = SCM.load(name)
    meta = d[1]
    r = SCM.run(d, pol, sim, "queue")
    s = SCM.summary(r)
    mk = {}
    for x in r["rows"]:
        fl = x.get("fill_list") or []
        if not fl:
            continue
        oy = (meta.get(x["slug"]) or {}).get("outcome_yes")
        val = sum(float(f["qty"]) * (1.0 if (oy == 1) == (f["side"] == "YES")
                                     else 0.0) for f in fl)
        mk[name + "|" + x["slug"]] = dict(
            pnl=float(x["trading_pnl"] or 0),
            pair=float(x["matched_pnl"]), pairs=float(x["matched_qty"]),
            resid=float(x["residual_pnl"] or 0),
            unp=float(x["residual_qty"]), fills=len(fl),
            contracts=float(x["contracts"]),
            cost=sum(float(f["qty"]) * float(f["px"]) for f in fl),
            value=val,
            placed=int(x["decisions"].get("placed", 0)),
            stop=int(x["decisions"].get("loss_stop_steps", 0)),
            t0=min(float(f["t"]) for f in fl),
            t1=max(float(f["t"]) for f in fl),
            fl=[(f["side"], float(f["px"]), float(f["qty"]), float(f["t"]))
                for f in fl])
    placed = sum(int(x["decisions"].get("placed", 0)) for x in r["rows"])
    stop = sum(int(x["decisions"].get("loss_stop_steps", 0))
               for x in r["rows"])
    dec = collections.Counter()
    for x in r["rows"]:
        dec.update({k: v for k, v in x["decisions"].items()
                    if k.startswith(("bb_acq", "bb_pairing_depth",
                                     "bb_cancel:acq", "bb_refused"))})
    return dict(set=name, var=var, slots=slots, mk=mk, placed=placed,
                stop=stop, hours=float(SCM.hours(d)),
                unp_peak=s["unp_peak"], dec=dict(dec))


def boot(vals, n=4000, seed=4):
    if len(vals) < 2:
        return float("nan"), float("nan")
    rnd = random.Random(seed)
    x = sorted(sum(rnd.choice(vals) for _ in vals) for _ in range(n))
    return x[int(.05 * n)], x[int(.95 * n) - 1]


def drawdown(m):
    """Max drawdown of cumulative settled P&L, markets in order of their
    last fill (a settlement-order proxy)."""
    c, peak, dd = 0.0, 0.0, 0.0
    for x in sorted(m, key=lambda x: x["t1"]):
        c += x["pnl"]
        peak = max(peak, c)
        dd = min(dd, c - peak)
    return dd


def table(res, slots):
    V = collections.OrderedDict((v, dict(mk={}, placed=0, hours=0.0,
                                         unp_peak=0.0, stop=0,
                                         dec=collections.Counter()))
                                for v in VARIANTS)
    for r in res:
        if r["slots"] != slots:
            continue
        a = V[r["var"]]
        a["mk"].update(r["mk"])
        a["placed"] += r["placed"]
        a["hours"] += r["hours"]
        a["stop"] += r["stop"]
        a["dec"].update(r["dec"])
        a["unp_peak"] = max(a["unp_peak"], r["unp_peak"])
    base = V["Route B"]["mk"]
    prod = V["favorite (production), single-level model"]["mk"]
    rows = collections.OrderedDict()
    for v, a in V.items():
        m = list(a["mk"].values())
        pnl = sum(x["pnl"] for x in m)
        out = {}
        for nm, ref in (("B", base), ("fav", prod)):
            keys = sorted(set(a["mk"]) | set(ref))
            diff = [(a["mk"].get(k) or {}).get("pnl", 0.0) -
                    (ref.get(k) or {}).get("pnl", 0.0) for k in keys]
            out[nm] = (round(sum(diff), 4), boot(diff))
        q = sum(x["contracts"] for x in m)
        rows[v] = dict(
            markets=len(m), fills=sum(x["fills"] for x in m),
            contracts=round(q, 2), orders=a["placed"],
            fill_rate=round(sum(x["fills"] for x in m) / a["placed"], 3)
            if a["placed"] else None,
            pairs=round(sum(x["pairs"] for x in m), 2),
            unpaired=round(sum(x["unp"] for x in m), 2),
            pair_pnl=round(sum(x["pair"] for x in m), 4),
            residual_pnl=round(sum(x["resid"] for x in m), 4),
            settled=round(pnl, 4), settled_ci90=boot([x["pnl"] for x in m]),
            diff_vs_B=out["B"][0], diff_vs_B_ci90=out["B"][1],
            diff_vs_fav=out["fav"][0], diff_vs_fav_ci90=out["fav"][1],
            max_drawdown=round(drawdown(m), 4),
            avg_cost=round(sum(x["cost"] for x in m) / q, 4) if q else None,
            avg_settle_value=round(sum(x["value"] for x in m) / q, 4)
            if q else None,
            loss_stop_steps=a["stop"],
            peak_unpaired_committed=a["unp_peak"],
            hours=round(a["hours"], 2), decisions=dict(a["dec"]))
    return rows


def main():
    slots = [int(x) for x in sys.argv[2:]] or [1, 3]
    args = [(n, v, s) for s in slots for n in SETS for v in VARIANTS]
    with mp.Pool(int(os.getenv("FS_PROCS") or 4)) as p:
        res = p.map(job, args)
    out = {"label": "SIMULATED replay; settled = venue settlement of the "
                    "simulated inventory; nothing here is realized",
           "slots": {}, "fills": {}}
    for s in slots:
        rows = table(res, s)
        out["slots"][str(s)] = rows
        print("\n### %d slot(s) -- SIMULATED\n" % s)
        print("| Row | Mkts | Fills | Orders | Fill rate | Contracts | Pairs "
              "| Unpaired | Settled [90%] | vs B [90%] | vs fav [90%] | "
              "Max DD | Avg cost | Settle value |")
        print("|" + "---|" * 14)
        for v, r in rows.items():
            print("| %s | %d | %d | %d | %s | %.2f | %.2f | %.2f | "
                  "%+.2f [%+.2f, %+.2f] | %+.2f [%+.2f, %+.2f] | "
                  "%+.2f [%+.2f, %+.2f] | %+.2f | %s | %s |" % (
                      v, r["markets"], r["fills"], r["orders"],
                      r["fill_rate"], r["contracts"], r["pairs"],
                      r["unpaired"], r["settled"],
                      r["settled_ci90"][0], r["settled_ci90"][1],
                      r["diff_vs_B"], r["diff_vs_B_ci90"][0],
                      r["diff_vs_B_ci90"][1], r["diff_vs_fav"],
                      r["diff_vs_fav_ci90"][0], r["diff_vs_fav_ci90"][1],
                      r["max_drawdown"], r["avg_cost"],
                      r["avg_settle_value"]))
    for r in res:
        out["fills"]["%s|%s|%s" % (r["slots"], r["var"], r["set"])] = {
            k: x["fl"] for k, x in r["mk"].items()}
    if len(sys.argv) > 1:
        json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
