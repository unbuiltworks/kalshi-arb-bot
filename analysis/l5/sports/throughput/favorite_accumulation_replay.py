"""Favorite-weighted accumulation against Route B (1 Dec 2026). OFFLINE,
SIMULATED: recorded two-venue tapes (21 Nov, 28 Nov; US book refresh about
27 s), queue-position fills, the harness model of best-bid mode
(src.pmus_directional_backtest, policy bb_acq = engine PMUS_BEST_BID_ACQ),
venue settlement per market (market_meta outcome_yes). No order, no venue,
no money. Maker fee 0 (PMUS maker), rewards 0 (none verified per order).

Identical inputs and risk budget for every row: touch only, $1.00 joint
residual cap, $12 per market, pair cap 0.97 (unless the row says), 2-
contract ceiling, $60 campaign, pauses, 3 opens/min.

    python3 analysis/l5/sports/throughput/favorite_accumulation_replay.py \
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
VARIANTS = collections.OrderedDict([
    ("Route B", BB),
    ("favorite (clip 1, hyst 0.02)", FAV),
    ("favorite, clip 2", dict(FAV, bb_acq_clip=2)),
    ("favorite, hyst 0", dict(FAV, bb_acq_hyst="0")),
    ("favorite, economical hedge (pair cap 0.95)",
     dict(FAV, bb_pair_cap="0.95")),
    ("balanced", dict(BB, bb_acq="balanced", bb_acq_clip=1)),
    ("hold (no adds after first leg)", dict(BB, bb_acq="hold",
                                            bb_acq_clip=1)),
    ("underdog / complementary", dict(BB, bb_acq="underdog",
                                      bb_acq_hyst="0.02", bb_acq_clip=1)),
])


def job(a):
    name, var, slots = a
    pol = VARIANTS[var]
    sim = dict(SCM.LIVE_SIM, max_markets=slots, ladder_levels=1,
               campaign_usd="60", open_pace_per_min=3, activity_s=900.0,
               pauses=True, keep_fills=True)
    B.PRODUCTION_CFG["residual_cap_usd"] = "1"
    d = SCM.load(name)
    r = SCM.run(d, pol, sim, "queue")
    s = SCM.summary(r)
    mk = {}
    for x in r["rows"]:
        fl = x.get("fill_list") or []
        if not fl:
            continue
        mk[name + "|" + x["slug"]] = dict(
            pnl=float(x["trading_pnl"] or 0),
            pair=float(x["matched_pnl"]), pairs=float(x["matched_qty"]),
            resid=float(x["residual_pnl"] or 0),
            unp=float(x["residual_qty"]), fills=len(fl),
            contracts=float(x["contracts"]),
            placed=int(x["decisions"].get("placed", 0)),
            t0=min(float(f["t"]) for f in fl),
            t1=max(float(f["t"]) for f in fl),
            fl=[(f["side"], float(f["px"]), float(f["qty"]), float(f["t"]))
                for f in fl],
            acq={k: v for k, v in x["decisions"].items()
                 if k.startswith("bb_acq")})
    placed = sum(int(x["decisions"].get("placed", 0)) for x in r["rows"])
    return dict(set=name, var=var, slots=slots, mk=mk, placed=placed,
                hours=float(SCM.hours(d)), unp_peak=s["unp_peak"],
                commit_peak=s["commit_peak"])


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
                                         unp_peak=0.0)) for v in VARIANTS)
    for r in res:
        if r["slots"] != slots:
            continue
        a = V[r["var"]]
        a["mk"].update(r["mk"])
        a["placed"] += r["placed"]
        a["hours"] += r["hours"]
        a["unp_peak"] = max(a["unp_peak"], r["unp_peak"])
    base = V["Route B"]["mk"]
    rows = collections.OrderedDict()
    for v, a in V.items():
        m = list(a["mk"].values())
        pnl = sum(x["pnl"] for x in m)
        keys = sorted(set(a["mk"]) | set(base))
        diff = [(a["mk"].get(k) or {}).get("pnl", 0.0) -
                (base.get(k) or {}).get("pnl", 0.0) for k in keys]
        rows[v] = dict(
            markets=len(m), fills=sum(x["fills"] for x in m),
            contracts=sum(x["contracts"] for x in m),
            orders=a["placed"],
            fill_rate=round(sum(x["fills"] for x in m) / a["placed"], 3)
            if a["placed"] else None,
            two_sided=sum(1 for x in m if x["pairs"] > 0),
            pairs=sum(x["pairs"] for x in m),
            unpaired=sum(x["unp"] for x in m),
            pair_pnl=round(sum(x["pair"] for x in m), 4),
            residual_pnl=round(sum(x["resid"] for x in m), 4),
            residual_losing_markets=sum(1 for x in m if x["resid"] < 0),
            settled=round(pnl, 4), settled_ci90=boot([x["pnl"] for x in m]),
            diff_vs_B=round(sum(diff), 4), diff_ci90=boot(diff),
            max_drawdown=round(drawdown(m), 4),
            peak_unpaired_committed=a["unp_peak"],
            hours=round(a["hours"], 2),
            acq=dict(sum((collections.Counter(x["acq"]) for x in m),
                         collections.Counter())))
    return rows


def main():
    slots = [int(x) for x in sys.argv[2:]] or [1, 3]
    args = [(n, v, s) for s in slots for n in SETS for v in VARIANTS]
    with mp.Pool(4) as p:
        res = p.map(job, args)
    out = {"label": "SIMULATED replay; settled = venue settlement of the "
                    "simulated inventory; nothing here is realized",
           "slots": {}, "fills": {}}
    for s in slots:
        rows = table(res, s)
        out["slots"][str(s)] = rows
        print("\n### %d slot(s) -- SIMULATED\n" % s)
        print("| Row | Mkts | Fills | Orders | Fill rate | Pairs | Unpaired "
              "| Pair P&L | Residual P&L | Settled [90%] | vs B [90%] | "
              "Max DD |")
        print("|" + "---|" * 12)
        for v, r in rows.items():
            print("| %s | %d | %d | %d | %s | %.0f | %.0f | %+.2f | %+.2f | "
                  "%+.2f [%+.2f, %+.2f] | %+.2f [%+.2f, %+.2f] | %+.2f |" % (
                      v, r["markets"], r["fills"], r["orders"],
                      r["fill_rate"], r["pairs"], r["unpaired"],
                      r["pair_pnl"], r["residual_pnl"], r["settled"],
                      r["settled_ci90"][0], r["settled_ci90"][1],
                      r["diff_vs_B"], r["diff_ci90"][0], r["diff_ci90"][1],
                      r["max_drawdown"]))
    for r in res:
        out["fills"]["%s|%s|%s" % (r["slots"], r["var"], r["set"])] = {
            k: x["fl"] for k, x in r["mk"].items()}
    if len(sys.argv) > 1:
        json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
