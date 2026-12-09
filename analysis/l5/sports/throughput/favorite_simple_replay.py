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


PROGRAMS = "data/pmus/incentives_2026-11-27/active_programs.json.gz"
_PROG = None


def programs():
    """Liquidity programmes (venue /v1/incentives snapshot 27 Nov 19:50Z,
    in the repo): covers 44 of the 84 28 Nov markets, none of 21 Nov."""
    global _PROG
    if _PROG is None:
        import gzip
        from src import pmus_sports_rewards as RW
        raw = json.load(gzip.open(PROGRAMS))["programs"]
        _PROG = RW.build_program_map({r["marketSlug"]: r for r in raw})
    return _PROG


def fair_series(frames, flip, max_age=20.0):
    """[(t, YES fair)] from the recorded intl book, as the replay reads it."""
    out = []
    for f in frames:
        if f.get("ib") is None or f.get("ia") is None or \
                f["ia"] <= f["ib"] or f.get("ti") is None or \
                abs(f["t"] - float(f["ti"])) > max_age:
            continue
        m = (f["ib"] + f["ia"]) / 2
        out.append((f["t"], float(1 - m if flip else m)))
    return out


def markout(series, t, side, px, h):
    """fair(side) at the first fresh reading >= t + h, minus the price
    paid (per contract; > 0 = bought below the later fair). None when the
    tape has no reading within 60 s after t + h."""
    import bisect
    i = bisect.bisect_left(series, (t + h, -1.0))
    if i >= len(series) or series[i][0] - (t + h) > 60.0:
        return None
    y = series[i][1]
    return (y if side == "YES" else 1.0 - y) - px


def job(a):
    name, var, slots = a
    pol = VARIANTS[var]
    sim = dict(SCM.LIVE_SIM, max_markets=slots, ladder_levels=1,
               campaign_usd="60", open_pace_per_min=3, activity_s=900.0,
               pauses=True, keep_fills=True, loss_stop_usd="3",
               bb_min_qty="0.01", measure=True, programs=programs())
    B.PRODUCTION_CFG["residual_cap_usd"] = "1"
    d = SCM.load(name)
    meta = d[1]
    r = SCM.run(d, pol, sim, "queue")
    s = SCM.summary(r)
    mk = {}
    tot = collections.Counter()
    for x in r["rows"]:
        for k_, v_ in (x.get("measure") or {}).items():
            tot[k_] += v_
        tot["placed"] += int(x["decisions"].get("placed", 0))
        tot["cancels"] += int(x.get("cancels") or 0)
        tot["pnl"] += float(x["trading_pnl"] or 0)
    for x in r["rows"]:
        fl = x.get("fill_list") or []
        if not fl:
            continue
        for f in fl:
            if f.get("placed_t") is not None:
                w_ = float(f["t"]) - float(f["placed_t"])
                tot["ttf_n"] += 1
                tot["ttf_s"] += w_
                tot["ttf_le60"] += 1 if w_ <= 60.0 else 0
        ser = fair_series(d[0][x["slug"]], meta[x["slug"]]["flip"])
        for h in (30, 300):
            for f in fl:
                mo = markout(ser, float(f["t"]), f["side"], float(f["px"]),
                             h)
                if mo is not None:
                    tot["mo%d_q" % h] += float(f["qty"])
                    tot["mo%d_usd" % h] += mo * float(f["qty"])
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
        tot["recentre"] += int(x["decisions"].get("bb_ladder_recentre", 0))
    return dict(set=name, var=var, slots=slots, mk=mk, placed=placed,
                stop=stop, hours=float(SCM.hours(d)),
                unp_peak=s["unp_peak"], dec=dict(dec), tot=dict(tot))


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
                                         dec=collections.Counter(),
                                         tot=collections.Counter(),
                                         per_set={}))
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
        a["tot"].update(r.get("tot") or {})
        a["per_set"][r["set"]] = round((r.get("tot") or {}).get("pnl", 0.0),
                                       4)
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
            settled_per_set=a["per_set"],
            rest_contract_s=round(a["tot"]["rest_cs"]),
            rest_touch_cs=round(a["tot"]["touch_cs"]),
            rest_below_cs=round(a["tot"]["below_cs"]),
            prog_paying_cs=round(a["tot"]["prog_paying_cs"]),
            reward_qual_cs=round(a["tot"]["qual_cs"]),
            reward_theoretical_usd=round(a["tot"]["theo_usd"], 4),
            reward_theoretical_haircut_usd=round(
                a["tot"]["theo_usd"] * 0.5, 4),
            reward_paid_usd=0.0,
            rebates_usd=0.0, fees_usd=0.0,
            orders_placed=int(a["tot"]["placed"]),
            cancels=int(a["tot"]["cancels"]),
            markout30_c=round(100 * a["tot"]["mo30_usd"] /
                              a["tot"]["mo30_q"], 2)
            if a["tot"]["mo30_q"] else None,
            markout300_c=round(100 * a["tot"]["mo300_usd"] /
                               a["tot"]["mo300_q"], 2)
            if a["tot"]["mo300_q"] else None,
            net_paid=round(pnl, 4),
            ttf_mean_s=round(a["tot"]["ttf_s"] / a["tot"]["ttf_n"], 1)
            if a["tot"]["ttf_n"] else None,
            ttf_le60_share=round(a["tot"]["ttf_le60"] / a["tot"]["ttf_n"],
                                 3) if a["tot"]["ttf_n"] else None,
            favorite_flips=int(a["dec"].get("bb_acq_favorite_flip", 0)),
            ladder_recentres=int(a["tot"].get("recentre", 0)),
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
        print("\n#### %d slot(s): economics columns -- SIMULATED; rewards "
              "THEORETICAL (no PAID rows exist for these markets)\n" % s)
        print("| Row | Pair edge | Residual | Settled 21 / 28 Nov | Rest "
              "c-s (touch / below) | Prog-paying c-s | Qualifying c-s | "
              "Theo. reward (x0.5) | Orders / cancels | Markout 30 s / "
              "5 min (c) | Net (trading + PAID) |")
        print("|" + "---|" * 11)
        for v, r in rows.items():
            ps = r["settled_per_set"]
            print("| %s | %+.2f | %+.2f | %+.2f / %+.2f | %d (%d / %d) | "
                  "%d | %d | %.3f (%.3f) | %d / %d | %s / %s | %+.2f |" % (
                      v, r["pair_pnl"], r["residual_pnl"],
                      ps.get("IS_21nov", 0.0), ps.get("OOS_28nov", 0.0),
                      r["rest_contract_s"], r["rest_touch_cs"],
                      r["rest_below_cs"], r["prog_paying_cs"],
                      r["reward_qual_cs"], r["reward_theoretical_usd"],
                      r["reward_theoretical_haircut_usd"],
                      r["orders_placed"], r["cancels"], r["markout30_c"],
                      r["markout300_c"], r["net_paid"]))
    for r in res:
        out["fills"]["%s|%s|%s" % (r["slots"], r["var"], r["set"])] = {
            k: x["fl"] for k, x in r["mk"].items()}
    if len(sys.argv) > 1:
        json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
