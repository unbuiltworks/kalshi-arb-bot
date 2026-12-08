"""REPLAY (THEORETICAL, nothing realized): the five Sports accumulator
corrections, each alone and combined, on the recorded PMUS books.

Discipline: every parameter is chosen on IS_21nov ONLY (grids below, best
IS net among points keeping >= 50% of the baseline's IS fills), then each
chosen config is evaluated ONCE on OOS_28nov.

Fill model = replay_abcd.py's STRICT model, unchanged: a resting maker bid
fills only when that side's ask is STRICTLY below it (level traded through)
on a frame where the order is active (3 s latency after the decision, still
fillable 3 s after a cancel), size capped by displayed size; a recording gap
> 60 s voids resting orders; a taker executes at the ask of the first frame
>= 3 s after the decision, only if still <= the decided price. No at-price /
queue credit. Fees: maker 0, taker 0.0695*p*(1-p). Rewards: $0 (none
credited on these markets; modelled reward share is never money).

Each market is simulated independently (the live campaign runs ONE market
at a time, so dollar totals are a sum over the slate, not a campaign P&L).

    python3 analysis/l5/sports/accumulator_corrections/replay_corrections.py tune
    python3 analysis/l5/sports/accumulator_corrections/replay_corrections.py evaluate
"""
import itertools
import json
import multiprocessing as mp
import random
import statistics as st
import sys
from dataclasses import replace
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from src import sports_winwin_maker as W  # noqa: E402

LAT, GAP = 3.0, 60.0
HERE = "analysis/l5/sports/accumulator_corrections/"
OUT = HERE + "replay_corrections_result.json"
PROG = "analysis/l5/sports/throughput/programme_targets_20261128.json"

# Envelopes. LIVE = the 7 Dec probe envelope (2 contracts per order, $6 per
# market, unpaired cost <= $1.00); RESEARCH = the EXPERIMENT_SPEC harness
# sizes (5 / 15 contracts, $12). Neither is changed by any correction.
ENVELOPES = {
    "live": dict(qty=D(2), max_qty=D(4), per_market_usd=D(6),
                 max_unpaired_usd=D(1)),
    "research": dict(qty=D(5), max_qty=D(15), per_market_usd=D(12)),
}


def base_cfg(env="live"):
    """RN1-style accumulator baseline: Win-Win sizing and patient
    completion, opening legs NOT gated on a reachable 0.96 pair."""
    return replace(W.CONFIG_C, name="BASE", open_pair_gate=False,
                   **ENVELOPES[env])


_DATA = {}


def data(name):
    if name not in _DATA:
        fr, meta = SCM.load(name)
        prog = json.load(open(PROG))
        tgt = {}
        for slug, v in prog.items():
            for p in v.get("timePeriods", []):
                if p.get("period") == "live":
                    tgt[slug] = p["targetSize"]
        by_sport = {}
        for slug, v in tgt.items():
            by_sport.setdefault(slug.split("-")[1], []).append(v)
        proxy = {k: st.median(v) for k, v in by_sport.items()}
        keep = {}
        for s, f in fr.items():
            m = meta.get(s) or {}
            if m.get("outcome_yes") is None:
                continue
            sp = s.split("-")[1]
            # 28 Nov: the recorded programme snapshot. 21 Nov: no snapshot
            # in the repo -> sport-level median of 28 Nov (PROXY, labelled).
            m["reward_target"] = tgt.get(s) if name == "OOS_28nov" \
                else proxy.get(sp)
            m["sport"] = sp
            keep[s] = f
        _DATA[name] = (keep, meta)
    return _DATA[name]


def sim(frames, m, cfg, venue=W.PMUS):
    outcome, start_t, flip = m["outcome_yes"], m.get("start_t"), m.get("flip")
    rt = m.get("reward_target")
    rt = None if rt is None else D(str(rt))
    inv = W.Inventory()
    orders, pend_taker = [], None
    cnt = {"fills": 0, "taker": 0, "orders": 0}
    hist, prev_t = [], None
    lone = {"YES": [], "NO": []}

    def fill(t, side, px, q, taker=False):
        fee = venue.taker_fee(px, q) if taker else venue.maker_fee(px, q)
        inv.add(side, px, q, fee)
        cnt["fills"] += 1
        o = "NO" if side == "YES" else "YES"
        rem = q
        while rem > 0 and lone[o]:
            t0, k = lone[o][0]
            mm = min(k, rem)
            rem -= mm
            if mm == k:
                lone[o].pop(0)
            else:
                lone[o][0] = (t0, k - mm)
        if rem > 0:
            lone[side].append((t, rem))

    for f in frames:
        t = f["t"]
        if prev_t is not None and t - prev_t > GAP:
            orders, pend_taker = [], None
        prev_t = t
        if f.get("state") not in (None, "MARKET_STATE_OPEN"):
            continue
        yb, ya = f["yes_bid"], f["yes_ask"]
        if ya <= yb:
            continue
        ask = {"YES": ya, "NO": W.ONE - yb}
        size = {"YES": f.get("ask_q"), "NO": f.get("bid_q")}
        for o in orders:
            if o["left"] <= 0 or t < o["active_t"] or \
                    (o["dead_t"] is not None and t > o["dead_t"]):
                continue
            if ask[o["side"]] < o["px"]:
                q = o["left"]
                if size[o["side"]] is not None:
                    q = min(q, D(int(size[o["side"]])))
                if q > 0:
                    o["left"] -= q
                    fill(t, o["side"], o["px"], q)
        orders = [o for o in orders if o["left"] > 0 and
                  (o["dead_t"] is None or t <= o["dead_t"])]
        if pend_taker and t >= pend_taker[3]:
            s, px, q, _ = pend_taker
            if ask[s] <= px:
                av = size[s]
                q = q if av is None else min(q, D(int(av)))
                if q > 0:
                    fill(t, s, ask[s], q, taker=True)
                    cnt["taker"] += 1
            pend_taker = None
        mid = (yb + ya) / 2
        hist = [(tt, x) for tt, x in hist if t - tt <= 30] + [(t, mid)]
        jump = max(x for _, x in hist) - min(x for _, x in hist) >= 2 * venue.tick
        h10 = [x for tt, x in hist if t - tt <= 10]
        vel = int((max(h10) - min(h10)) / venue.tick)
        ln = lone["YES"] or lone["NO"]
        fair = age = None
        if f.get("ib") is not None and f.get("ia") is not None and \
                flip is not None and f.get("ti") is not None:
            im = (f["ib"] + f["ia"]) / 2
            fair = (W.ONE - im) if flip else im
            age = t - f["ti"]
        book = W.Book(
            yb, ya,
            None if f.get("ask_q") is None else D(str(f["ask_q"])),
            None if f.get("bid_q") is None else D(str(f["bid_q"])),
            jump, start_t is not None and t >= start_t, vel,
            (t - ln[0][0]) if ln else 0.0,
            fair_yes=fair, fair_age_s=age, sport=m.get("sport"),
            to_start_s=None if start_t is None else start_t - t,
            reward_target=rt)
        live = {s: None for s in W.SIDES}
        placed = {}
        for o in orders:
            if o["dead_t"] is None:
                live[o["side"]] = (o["px"], o["left"])
                placed[o["side"]] = o["placed_t"]
        dec = W.decide(cfg, venue, book, inv, live)
        if dec.taker and pend_taker is None:
            pend_taker = (*dec.taker, t + LAT)
        for s in W.SIDES:
            q, cur = dec.quotes[s], live[s]
            if W.keep_resting(cfg, cur, q, t - placed.get(s, t)):
                continue
            for o in orders:
                if o["side"] == s and o["dead_t"] is None:
                    o["dead_t"] = t + LAT
            if q is not None:
                cnt["orders"] += 1
                orders.append({"side": s, "px": q[0], "left": q[1],
                               "active_t": t + LAT, "dead_t": None,
                               "placed_t": t})
    return W.economics(inv, outcome), cnt


KEYS = ("matched_contracts", "residual_contracts", "matched_gross",
        "residual_pnl", "fees", "net")


def run(name, cfg):
    fr, meta = data(name)
    tot = {k: D(0) for k in KEYS}
    n = dict(markets=0, traded=0, orders=0, fills=0, taker_fills=0)
    per, pcn, pcd = [], D(0), D(0)
    for s, frames in sorted(fr.items()):
        e, cnt = sim(frames, meta[s], cfg)
        n["markets"] += 1
        n["orders"] += cnt["orders"]
        if not cnt["fills"]:
            continue
        n["traded"] += 1
        n["fills"] += cnt["fills"]
        n["taker_fills"] += cnt["taker"]
        for k in KEYS:
            tot[k] += e[k]
        per.append(float(e["net"]))
        if e["pair_cost"] is not None:
            pcn += e["pair_cost"] * e["matched_contracts"]
            pcd += e["matched_contracts"]
    out = {k: round(float(v), 2) for k, v in tot.items()}
    out.update(n)
    rng = random.Random(7)
    boots = sorted(sum(rng.choice(per) for _ in per) for _ in range(2000)) \
        if per else [0.0]
    out.update(avg_pair_cost=round(float(pcn / pcd), 4) if pcd else None,
               worst_market=round(min(per), 2) if per else None,
               net_boot90=[round(boots[int(.05 * len(boots))], 2),
                           round(boots[int(.95 * len(boots)) - 1], 2)],
               rewards_credited=0.0, label="REPLAY/THEORETICAL")
    return out


# ---- IS-only grids (one correction at a time, on the live envelope)
GRIDS = {
    "1_open_select": dict(open_min_edge_ticks=[None, 0, 1, 2],
                          open_min_depth=[None, D(1000), D(5000)],
                          open_min_spread_ticks=[None, 2]),
    "2_inventory_skew": dict(skew_ticks_per_clip=[0, 1, 2],
                             skew_withdraw_clips=[None, 1, 2],
                             pair_cap=[D("0.96"), D("0.98"), D("0.99")]),
    "3_execution": dict(place=[("back", 2, None), ("back", 1, None),
                               ("join", 2, None), ("join", 2, D(2000)),
                               ("join", 2, D(10000)), ("improve", 2, None)],
                        requote_min_s=[0.0, 15.0, 60.0]),
    "4_taker_completion": dict(taker_completion=[True],
                               taker_floor_min=[D(0), D("-0.25"), D("-0.5"),
                                                D("-1")],
                               taker_min_gain_usd=[D("0.01"), D("0.05")]),
}
# 5: fixed A PRIORI (no 21 Nov programme snapshot to tune on): a live
# programme must exist and its target size must be within reach of a small
# account. 10,000 separates the small-target programmes (NHL 8,000, small
# CFB 4,500, TT/ITF 4,800-7,500) from the 75,000-103,000 ones.
REWARD_FIXED = dict(reward_select=True, reward_max_target=D(10000))


def expand(kw):
    kw = dict(kw)
    if "place" in kw:
        mode, dep, qa = kw.pop("place")
        kw.update(place_mode=mode, depth_ticks=dep, queue_max_ahead=qa)
    return kw


def _one(args):
    name, env, kw = args
    return kw, run(name, replace(base_cfg(env), **expand(kw)))


MIN_FILL_SHARE = 0.5     # declared before any OOS run (see select())
TUNE = HERE + "replay_corrections_tune_IS.json"


def select(scored, base_fills):
    """Best IS net among grid points that keep at least MIN_FILL_SHARE of
    the baseline's IS fills. Without that floor the best IS net is simply
    "do not trade" (0 fills, $0), which is not an accumulator."""
    ok = [x for x in scored if x[1]["fills"] >= MIN_FILL_SHARE * base_fills]
    ok.sort(key=lambda x: (x[1]["net"], x[1]["fills"]), reverse=True)
    return ok[0] if ok else None


def _ser(kw):
    return {k: (list(map(str, v)) if isinstance(v, tuple) else str(v))
            for k, v in kw.items()}


_INT = ("open_min_edge_ticks", "open_min_spread_ticks",
        "skew_ticks_per_clip", "skew_withdraw_clips")


def _de(k, v):
    """Inverse of _ser for the grid parameters."""
    if isinstance(v, list):
        return (v[0], int(v[1]), None if v[2] == "None" else D(v[2]))
    if v in ("None", "True", "False"):
        return {"None": None, "True": True, "False": False}[v]
    return int(v) if k in _INT else float(v) if k == "requote_min_s" else D(v)


def tune():
    """Stage 1: IS_21nov only. Writes the grids and the chosen points."""
    data("IS_21nov")
    res = {"note": "IS_21nov only; live envelope; strict through fills",
           "min_fill_share": MIN_FILL_SHARE, "grids": {}, "chosen": {}}
    base = run("IS_21nov", base_cfg("live"))
    res["base_IS"] = base
    chosen = {}
    with mp.Pool(4) as pool:
        for cname, grid in GRIDS.items():
            keys = list(grid)
            combos = [dict(zip(keys, v))
                      for v in itertools.product(*grid.values())]
            sc = pool.map(_one, [("IS_21nov", "live", kw) for kw in combos])
            best = select(sc, base["fills"])
            chosen[cname] = best[0] if best else {}
            sc.sort(key=lambda x: (x[1]["net"], x[1]["fills"]), reverse=True)
            res["grids"][cname] = [
                {"params": _ser(kw), "net": r["net"], "fills": r["fills"],
                 "orders": r["orders"], "matched": r["matched_gross"],
                 "residual": r["residual_pnl"],
                 "pair_cost": r["avg_pair_cost"]} for kw, r in sc]
            print(cname, "chosen", chosen[cname], flush=True)
            for row in res["grids"][cname]:
                print("  ", row, flush=True)
    chosen["5_reward_select"] = dict(REWARD_FIXED)
    res["chosen"] = {k: _ser(v) for k, v in chosen.items()}
    with open(TUNE, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True, default=str))


def evaluate():
    """Stage 2: the chosen points, once, on both days and both envelopes."""
    chosen = {c: {k: _de(k, v) for k, v in kw.items()}
              for c, kw in json.load(open(TUNE))["chosen"].items()}
    for nm in ("IS_21nov", "OOS_28nov"):
        data(nm)
    comb14 = {}
    for c in GRIDS:
        comb14.update(chosen[c])
    comb15 = dict(comb14, **REWARD_FIXED)
    arms = [("BASE", {})] + sorted(chosen.items()) + \
        [("COMBINED_1_4", comb14), ("COMBINED_1_5", comb15)]
    jobs = [(nm, env, kw) for env in ENVELOPES
            for nm in ("IS_21nov", "OOS_28nov") for _, kw in arms]
    with mp.Pool(4) as pool:
        outs = pool.map(_one, jobs)
    res = {"note": "REPLAY/THEORETICAL; strict through fills; tuned on "
           "IS_21nov only (live envelope, " + TUNE + "); OOS_28nov "
           "evaluated once; rewards credited 0",
           "arms": {a: _ser(kw) for a, kw in arms}}
    i = 0
    for env in ENVELOPES:
        for nm in ("IS_21nov", "OOS_28nov"):
            for an, _ in arms:
                res.setdefault(env, {}).setdefault(nm, {})[an] = outs[i][1]
                i += 1
    with open(OUT, "w") as fh:
        fh.write(json.dumps(res, indent=1, sort_keys=True, default=str))
    for env in ENVELOPES:
        for nm in ("IS_21nov", "OOS_28nov"):
            for an, r in res[env][nm].items():
                print(env, nm, an, r["orders"], r["fills"], r["taker_fills"],
                      r["avg_pair_cost"], r["matched_gross"],
                      r["residual_pnl"], r["fees"], r["net"],
                      r["net_boot90"], r["worst_market"])


if __name__ == "__main__":
    {"tune": tune, "evaluate": evaluate}[sys.argv[1]]()
