"""RN1 G1 selective taker test on our recorded PMUS sports tapes.
Implements reports/evidence/rn1_g1_taker_20261205/PREREGISTRATION.md exactly.
HYPOTHETICAL throughout: replayed against recorded public quotes; never realized P&L.

    G1_IN=<dir with the copied tapes> python3 scripts/rn1_g1/g1_eval.py \
        reports/evidence/rn1_g1_taker_20261205/settlements.json \
        reports/evidence/rn1_g1_taker_20261205/result.json
"""
import bisect
import json
import math
import os
import pickle
import random
import statistics as st
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import g1_data as G  # noqa: E402
from src import pmus_fees as FEES  # noqa: E402

FLOOR, SLIP, MAX_AGE, MAX_SPR = 0.80, 0.005, 10.0, 0.05
LAT, LAT_MAX, COOL, MAX_TAKES = 1.0, 15.0, 60.0, 10
K_PRIMARY, K_SECONDARY = 0.02, (0.01, 0.04)
Q_PRIMARY, Q_CAP = 10.0, (1.0, 10.0, 50.0, 100.0, 250.0)
THETA, THETA_SENS = 0.0695, (0.095, 0.11)
N_BOOT, N_C1, N_C2 = 2000, 200, 200
EPS = 1e-9


# ------------------------------------------------------------------ helpers
def fee_total(fills, theta):
    if not fills:
        return 0.0
    ch = FEES.taker_fee_order([(D(str(round(p, 4))), D(str(round(q, 4)))) for p, q in fills],
                              theta=D(str(theta)))
    return float(sum(ch, D(0)))


def side_asks(r, side):
    if side == "YES":
        return r["asks"]
    return [(round(1 - p, 6), q) for p, q in r["bids"]]


def walk(asks, Q, limit=None):
    sh, cost, worst, fills = 0.0, 0.0, None, []
    for p, q in asks:
        if limit is not None and p > limit + EPS:
            break
        take = min(q, Q - sh)
        if take <= 0:
            break
        fills.append((p, take))
        sh += take
        cost += take * p
        worst = p
        if sh >= Q - EPS:
            break
    return sh, cost, worst, fills


def sane(r):
    return bool(r["bids"]) and bool(r["asks"]) and r["bids"][0][0] < r["asks"][0][0]


def mid(r):
    return (r["bids"][0][0] + r["asks"][0][0]) / 2


def fair_ok(r, t):
    f = r["fair_yes"]
    if f is None or r["fair_t"] is None or r["fair_t"] > t or t - r["fair_t"] > MAX_AGE:
        return False
    return r["fair_spr"] is not None and r["fair_spr"] <= MAX_SPR


# ------------------------------------------------------------------ prepare
def prepare(settle):
    cache = os.path.join(os.environ.get("G1_CACHE", "/tmp"), "g1_loaded.pkl")
    if os.path.exists(cache):
        data = pickle.load(open(cache, "rb"))
    else:
        data = G.load_all()
        pickle.dump(data, open(cache, "wb"))
    mk, dropped = {}, {"mapping_guard": [], "few_fair": [], "no_settle": []}
    for tag, mm in data.items():
        for slug, rows in mm.items():
            rows = [r for r in rows if sane(r)]
            okf = [abs(r["fair_yes"] - mid(r)) for r in rows if fair_ok(r, r["t"])]
            if len(okf) < 5:
                dropped["few_fair"].append(slug)
                continue
            if st.median(okf) > 0.10:
                dropped["mapping_guard"].append(slug)
                continue
            sp = (settle.get(slug) or {}).get("settlementPx")
            if sp is None:
                dropped["no_settle"].append(slug)
                continue
            ts = [r["t"] for r in rows]
            nxt = []
            for r in rows:
                j = bisect.bisect_left(ts, r["t"] + LAT)
                nxt.append(j if j < len(rows) and rows[j]["t"] <= r["t"] + LAT_MAX else None)
            elig = [i for i, r in enumerate(rows)
                    if any(side_asks(r, s) and side_asks(r, s)[0][0] >= FLOOR - EPS for s in ("YES", "NO"))]
            fts = [r["t"] for r in rows if fair_ok(r, r["t"])]
            fvs = [r for r in rows if fair_ok(r, r["t"])]
            mk[(tag, slug)] = {"tag": tag, "slug": slug, "fam": G.family(slug), "rows": rows,
                               "ts": ts, "nxt": nxt, "elig": elig, "Y": float(sp),
                               "fts": fts, "fvs": fvs,
                               "hours": (ts[-1] - ts[0]) / 3600 if ts else 0.0}
    return mk, dropped


def own_fair(m, i):
    r = m["rows"][i]
    return r["fair_yes"] if fair_ok(r, r["t"]) else None


def lookup_fair(src, t):
    """latest fair-usable sample of market src at or before t, still within MAX_AGE."""
    j = bisect.bisect_right(src["fts"], t) - 1
    if j < 0:
        return None
    r = src["fvs"][j]
    if r["fair_t"] > t or t - r["fair_t"] > MAX_AGE:
        return None
    return r["fair_yes"]


# ------------------------------------------------------------------ execution
_dec_cache, _exe_cache = {}, {}


def decision(m, i, side, Q, theta):
    key = (m["tag"], m["slug"], i, side, Q, theta)
    v = _dec_cache.get(key)
    if v is None:
        asks = side_asks(m["rows"][i], side)
        if not asks or asks[0][0] < FLOOR - EPS:
            v = False
        else:
            sh, cost, worst, fills = walk(asks, Q)
            v = False if sh <= 0 else (cost / sh, fee_total(fills, theta) / sh, worst)
        _dec_cache[key] = v
    return v


def mark(m, j, side, h):
    t0 = m["rows"][j]["t"]
    k = bisect.bisect_left(m["ts"], t0 + h)
    if k >= len(m["rows"]) or m["rows"][k]["t"] > t0 + h + max(10.0, 0.5 * h):
        return None
    x = mid(m["rows"][k])
    return x if side == "YES" else 1 - x


def execute(m, i, side, worst, Q, theta):
    key = (m["tag"], m["slug"], i, side, worst, Q, theta)
    if key in _exe_cache:
        return _exe_cache[key]
    j = m["nxt"][i]
    res = None
    if j is not None:
        sh, cost, _w, fills = walk(side_asks(m["rows"][j], side), Q, limit=worst)
        if sh > 0:
            vw = cost / sh
            fee = fee_total(fills, theta)
            ys = m["Y"] if side == "YES" else 1 - m["Y"]
            res = {"sh": sh, "vw": vw, "fee": fee, "val": ys - vw - fee / sh,
                   "t": m["rows"][i]["t"], "tx": m["rows"][j]["t"], "side": side,
                   "slip": vw - side_asks(m["rows"][i], side)[0][0],
                   "mo": {h: (lambda x: None if x is None else x - vw)(mark(m, j, side, h))
                          for h in (30, 60, 300)},
                   "hold_lb_h": (m["ts"][-1] - m["rows"][j]["t"]) / 3600}
    _exe_cache[key] = res
    return res


def run_rule(mk, k, Q, theta, fairf=None, fair_cond=True):
    """fairf(m, i) -> fair_yes or None. Returns (takes, misses)."""
    fairf = fairf or own_fair
    takes, misses = [], 0
    for key, m in mk.items():
        last, n = -1e18, 0
        for i in m["elig"]:
            if n >= MAX_TAKES:
                break
            t = m["rows"][i]["t"]
            if t - last < COOL:
                continue
            f = fairf(m, i) if fair_cond else None
            if fair_cond and f is None:
                continue
            for side in ("YES", "NO"):
                d = decision(m, i, side, Q, theta)
                if not d:
                    continue
                vw, fps, worst = d
                if fair_cond:
                    fs = f if side == "YES" else 1 - f
                    edge = fs - vw - fps - SLIP
                    if edge < k - EPS:
                        continue
                else:
                    edge = None
                x = execute(m, i, side, worst, Q, theta)
                if x is None:
                    misses += 1
                    break
                x = dict(x, key=key, edge=edge, fam=m["fam"], tag=m["tag"],
                         fair=(f if side == "YES" else 1 - f) if fair_cond else None,
                         ask0=side_asks(m["rows"][i], side)[0][0])
                if fair_cond:
                    # displayed shares at the execution sample at or below the
                    # rule's own price bound (edge >= k with the unrounded fee)
                    bound = None
                    for p in (v / 1000 for v in range(800, 1000)):
                        if x["fair"] - p - theta * p * (1 - p) - SLIP >= k - EPS:
                            bound = p
                    j = m["nxt"][i]
                    x["cap_sh"] = sum(q for p, q in side_asks(m["rows"][j], side)
                                      if bound is not None and p <= bound + EPS)
                takes.append(x)
                last, n = t, n + 1
                break
    return takes, misses


def band(x):
    for lo, hi in ((0.98, 1.0), (0.95, 0.98), (0.90, 0.95), (0.85, 0.90), (0.80, 0.85)):
        if x["vw"] >= lo - EPS:
            return "%.2f-%.2f" % (lo, hi)
    return "<0.80"


# ------------------------------------------------------------------ stats
def swmean(takes):
    s = sum(x["sh"] for x in takes)
    return None if s <= 0 else sum(x["sh"] * x["val"] for x in takes) / s


def boot(takes, seed=7, n=N_BOOT, field="val"):
    by = {}
    for x in takes:
        a = by.setdefault(x["key"], [0.0, 0.0])
        a[0] += x["sh"] * x[field]
        a[1] += x["sh"]
    keys = list(by)
    if len(keys) < 2:
        return None, None
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        num = den = 0.0
        for _k in range(len(keys)):
            a = by[keys[rng.randrange(len(keys))]]
            num += a[0]
            den += a[1]
        out.append(num / den)
    out.sort()
    return out[int(0.025 * n)], out[int(0.975 * n) - 1]


def cell(takes):
    if not takes:
        return {"n": 0, "mkts": 0}
    lo, hi = boot(takes)
    sw = swmean(takes)
    mos = {}
    for h in (30, 60, 300):
        v = [(x["sh"], x["mo"][h]) for x in takes if x["mo"][h] is not None]
        mos[h] = (sum(a * b for a, b in v) / sum(a for a, _ in v) * 100) if v else None
    return {"n": len(takes), "mkts": len({x["key"] for x in takes}),
            "shares": round(sum(x["sh"] for x in takes), 1),
            "notional": round(sum(x["sh"] * x["vw"] for x in takes), 2),
            "c_per_sh": None if sw is None else round(sw * 100, 3),
            "ci95": None if lo is None else [round(lo * 100, 3), round(hi * 100, 3)],
            "usd": round(sum(x["sh"] * x["val"] for x in takes), 2),
            "lost_frac": round(sum(1 for x in takes if x["val"] < -0.5) / len(takes), 3),
            "mean_vw": round(sum(x["sh"] * x["vw"] for x in takes) / sum(x["sh"] for x in takes), 4),
            "mean_slip_c": round(st.mean(x["slip"] for x in takes) * 100, 3),
            "fee_c_per_sh": round(sum(x["fee"] for x in takes) / sum(x["sh"] for x in takes) * 100, 3),
            "markout_c": {h: (None if v is None else round(v, 3)) for h, v in mos.items()}}


def split(takes, fn):
    g = {}
    for x in takes:
        g.setdefault(fn(x), []).append(x)
    return {k: cell(v) for k, v in sorted(g.items())}


# ------------------------------------------------------------------ controls
def control_c1(mk, takes, Q, theta, seed=11, n=N_C1):
    rng = random.Random(seed)
    means = []
    per_m = {}
    for x in takes:
        per_m[x["key"]] = per_m.get(x["key"], 0) + 1
    for _ in range(n):
        draw = []
        for key, cnt in per_m.items():
            m = mk[key]
            for _c in range(cnt):
                for _try in range(20):
                    i = m["elig"][rng.randrange(len(m["elig"]))]
                    sides = [s for s in ("YES", "NO") if decision(m, i, s, Q, theta)]
                    if not sides:
                        continue
                    s = sides[rng.randrange(len(sides))]
                    y = execute(m, i, s, decision(m, i, s, Q, theta)[2], Q, theta)
                    if y is not None:
                        draw.append(dict(y, key=key))
                        break
        mu = swmean(draw)
        if mu is not None:
            means.append(mu)
    return means


def derange(keys, rng):
    if len(keys) < 2:
        return None
    while True:
        p = keys[:]
        rng.shuffle(p)
        if all(a != b for a, b in zip(keys, p)):
            return dict(zip(keys, p))


def control_c2(mk, k, Q, theta, seed=13, n=N_C2):
    rng = random.Random(seed)
    tags = {}
    for key in mk:
        tags.setdefault(key[0], []).append(key)
    means, empty, counts = [], 0, []
    for _ in range(n):
        pi = {}
        for tag, keys in tags.items():
            d = derange(keys, rng)
            if d:
                pi.update(d)
        def ff(m, i, pi=pi):
            src = pi.get((m["tag"], m["slug"]))
            return None if src is None else lookup_fair(mk[src], m["rows"][i]["t"])
        tk, _ = run_rule(mk, k, Q, theta, fairf=ff)
        counts.append(len(tk))
        mu = swmean(tk)
        if mu is None:
            empty += 1
        else:
            means.append(mu)
    return means, empty, counts


def pct(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else None


# ------------------------------------------------------------------ main
def main():
    settle = json.load(open(sys.argv[1]))
    out_fn = sys.argv[2]
    mk, dropped = prepare(settle)
    R = {"label": "HYPOTHETICAL tape replay (never realized P&L)",
         "params": {"floor": FLOOR, "slip": SLIP, "max_age_s": MAX_AGE, "max_spread": MAX_SPR,
                    "latency_s": [LAT, LAT_MAX], "cooldown_s": COOL, "max_takes": MAX_TAKES,
                    "k": K_PRIMARY, "k_secondary": K_SECONDARY, "Q": Q_PRIMARY, "theta": THETA},
         "markets_used": len(mk), "dropped": {k: len(v) for k, v in dropped.items()},
         "dropped_slugs": dropped}
    hours = {}
    for m in mk.values():
        hours.setdefault(m["fam"], 0.0)
        hours[m["fam"]] += m["hours"]
    R["market_hours_by_family"] = {k: round(v, 2) for k, v in hours.items()}
    R["market_hours_total"] = round(sum(hours.values()), 2)
    R["markets_by_tag"] = {}
    for m in mk.values():
        R["markets_by_tag"][m["tag"]] = R["markets_by_tag"].get(m["tag"], 0) + 1
    R["eligible_samples"] = sum(len(m["elig"]) for m in mk.values())

    takes, misses = run_rule(mk, K_PRIMARY, Q_PRIMARY, THETA)
    R["primary"] = cell(takes)
    R["primary"]["misses"] = misses
    ts = sorted(x["t"] for x in takes)
    med = ts[len(ts) // 2] if ts else 0
    R["split_half"] = split(takes, lambda x: "H1" if x["t"] < med else "H2")
    R["split_half_cut_utc"] = med
    R["split_tag"] = split(takes, lambda x: x["tag"])
    R["split_family"] = split(takes, lambda x: x["fam"])
    R["split_price_band"] = split(takes, band)
    R["split_edge"] = split(takes, lambda x: "edge<4c" if x["edge"] < 0.04 else ("4-8c" if x["edge"] < 0.08 else ">=8c"))
    R["takes_detail"] = [{k: (round(v, 5) if isinstance(v, float) else v) for k, v in x.items()
                          if k not in ("key", "mo")} | {"slug": x["key"][1]} for x in takes]

    R["secondary_k"] = {}
    for k in K_SECONDARY:
        tk, ms = run_rule(mk, k, Q_PRIMARY, THETA)
        R["secondary_k"][str(k)] = dict(cell(tk), misses=ms)
    R["fee_sensitivity"] = {}
    for th in THETA_SENS:
        tk, ms = run_rule(mk, K_PRIMARY, Q_PRIMARY, th)
        R["fee_sensitivity"][str(th)] = dict(cell(tk), misses=ms)
    R["size"] = {}
    for q in Q_CAP:
        tk, ms = run_rule(mk, K_PRIMARY, q, THETA)
        c = cell(tk)
        c["misses"] = ms
        c["mean_filled_sh"] = round(st.mean(x["sh"] for x in tk), 2) if tk else None
        c["usd_per_take"] = round(c["usd"] / c["n"], 4) if tk else None
        R["size"][str(int(q))] = c
    R["capacity_shares_at_bound"] = {
        "median": st.median([x["cap_sh"] for x in takes]) if takes else None,
        "p25": pct([x["cap_sh"] for x in takes], 0.25),
        "p75": pct([x["cap_sh"] for x in takes], 0.75)}
    R["hold_lb_h_median"] = st.median([x["hold_lb_h"] for x in takes]) if takes else None

    # controls
    unc, _ = run_rule(mk, K_PRIMARY, Q_PRIMARY, THETA, fair_cond=False)
    R["control_unconditional"] = cell(unc)
    R["control_unconditional_family"] = split(unc, lambda x: x["fam"])
    c1 = control_c1(mk, takes, Q_PRIMARY, THETA)
    R["control_c1"] = {"draws": len(c1), "mean_c": round(st.mean(c1) * 100, 3) if c1 else None,
                       "p95_c": round(pct(c1, 0.95) * 100, 3) if c1 else None,
                       "p05_c": round(pct(c1, 0.05) * 100, 3) if c1 else None,
                       "rule_rank_p": (sum(1 for v in c1 if v >= swmean(takes)) / len(c1)) if c1 and takes else None}
    c2, empty, counts = control_c2(mk, K_PRIMARY, Q_PRIMARY, THETA)
    R["control_c2"] = {"perms_with_takes": len(c2), "perms_empty": empty,
                       "takes_per_perm_median": st.median(counts) if counts else None,
                       "mean_c": round(st.mean(c2) * 100, 3) if c2 else None,
                       "p95_c": round(pct(c2, 0.95) * 100, 3) if c2 else None,
                       "p05_c": round(pct(c2, 0.05) * 100, 3) if c2 else None,
                       "rule_rank_p": (sum(1 for v in c2 if v >= swmean(takes)) / len(c2)) if c2 and takes else None}

    # verdict
    P = R["primary"]
    enough = P["n"] >= 30 and P["mkts"] >= 10
    ci_ok = bool(P.get("ci95")) and P["ci95"][0] > 0
    stab = [("half", k, v["c_per_sh"]) for k, v in R["split_half"].items()]
    for name in ("split_tag", "split_family"):
        stab += [(name, k, v["c_per_sh"]) for k, v in R[name].items() if v["n"] >= 20 and v["mkts"] >= 5]
    stab_ok = all(c is not None and c > 0 for _a, _b, c in stab)
    sw = swmean(takes) if takes else None
    c1_ok = bool(c1) and sw is not None and sw > pct(c1, 0.95)
    c2_ok = bool(c2) and sw is not None and sw > pct(c2, 0.95)
    R["verdict_checks"] = {"sample": enough, "ci_excludes_0_positive": ci_ok,
                           "sign_stable": stab_ok, "stability_cells": stab,
                           "beats_c1": c1_ok, "beats_c2": c2_ok}
    R["verdict"] = ("BLOCKED (insufficient sample)" if not enough else
                    "PASS" if (ci_ok and stab_ok and c1_ok and c2_ok) else "FAIL")
    json.dump(R, open(out_fn, "w"), indent=1, default=str)
    print(json.dumps({k: R[k] for k in ("verdict", "verdict_checks", "primary", "control_c1",
                                        "control_c2", "markets_used", "dropped")}, indent=1, default=str))


if __name__ == "__main__":
    main()
