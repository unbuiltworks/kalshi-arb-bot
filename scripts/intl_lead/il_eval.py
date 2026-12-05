"""Intl-lead short-duration study: driver. Implements
reports/evidence/intl_lead_20261205/PREREGISTRATION.md. HYPOTHETICAL tape replay; never realized P&L.

Paired tapes (fit H1 / test H2, selection, variants, controls, maker filter):
    G1_IN=<dir with the copied tapes> IL_CACHE=<scratch dir> python3 scripts/intl_lead/il_eval.py \
        tapes reports/evidence/rn1_g1_taker_20261205/settlements.json \
        reports/evidence/intl_lead_20261205/result.json

Recorder layout (rec_fetch.py --unpack), frozen configurations from a previous result.json:
    python3 scripts/intl_lead/il_eval.py rec <legacy_dir> <settlements.json> <out.json> \
        --frozen reports/evidence/intl_lead_20261205/result.json
"""
import json
import math
import multiprocessing as mp
import os
import pickle
import random
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import il_data as L  # noqa: E402
import il_filter as F  # noqa: E402
import il_sim as S  # noqa: E402

THETAS = (0.01, 0.02, 0.03, 0.04, 0.06)
HS = (30, 60, 300)
N_BOOT, SEED_BOOT, N_C2, SEED_C2 = 2000, 7, 50, 13
MK = []          # prepared markets (module global, inherited by forked workers)
BOUNDARY = 0.0
LABEL = "HYPOTHETICAL tape replay against recorded public quotes; not realized P&L"


def cfg(**kw):
    c = {"entry": "T", "exit": "T", "theta": 0.02, "H": 30, "xprice": "touch", "fb": "T",
         "queue": "BACK", "Q": 2.0, "Lp": 1.0, "Lc": 2.0, "fee": 0.0695}
    c.update(kw)
    return c


def ckey(c):
    return "|".join("%s=%s" % (k, c[k]) for k in sorted(c))


def mode_grid():
    g = {"MM": [], "MT": [], "TM": [], "TT": [], "HOLD-T": [], "HOLD-M": []}
    for th in THETAS:
        for H in HS:
            for xp in ("touch", "fair"):
                g["MM"].append(cfg(entry="M", exit="M", theta=th, H=H, xprice=xp))
                g["TM"].append(cfg(entry="T", exit="M", theta=th, H=H, xprice=xp))
        for H in HS + ("dyn",):
            g["MT"].append(cfg(entry="M", exit="T", theta=th, H=H))
            g["TT"].append(cfg(entry="T", exit="T", theta=th, H=H))
        g["HOLD-T"].append(cfg(entry="T", exit="S", theta=th, H=0))
        g["HOLD-M"].append(cfg(entry="M", exit="S", theta=th, H=0))
    return g


ENGINE = cfg(entry="E", exit="T", theta=0.0, H="dyn")


# ------------------------------------------------------------------ workers
def _derange(keys, rng):
    while True:
        p = keys[:]
        rng.shuffle(p)
        if all(a != b for a, b in zip(keys, p)):
            return p


def _perm(seed):
    rng = random.Random(seed)
    perm = {}
    tags = sorted({m["tag"] for m in MK})
    for tg in tags:
        ms = [m for m in MK if m["tag"] == tg]
        if len(ms) < 2:
            continue
        idx = list(range(len(ms)))
        p = _derange(idx, rng)
        for a, b in zip(idx, p):
            perm[id(ms[a])] = ms[b]
    return perm


def _run(job):
    c, fmode, seed = job
    if fmode == "own":
        ff = S.fair_own
    elif fmode == "stale":
        ff = S.fair_stale
    elif fmode == "gate_intl":
        ff = S.fair_gate_intl
    elif fmode == "gate_kalshi":
        ff = S.fair_gate_kalshi
    else:
        ff = S.fair_cross(_perm(seed))
    rts, st = [], {}
    for m in MK:
        r, s = S.simulate(m, c, ff)
        for x in r:
            x.pop("fb_detail", None)
        rts.extend(r)
        st[(m["tag"], m["slug"])] = s
    return rts, st


def run_many(jobs, procs=4):
    if procs <= 1:
        return [_run(j) for j in jobs]
    with mp.get_context("fork").Pool(procs) as pool:
        return pool.map(_run, jobs, chunksize=1)


def _place(args):
    qc = args
    c = cfg(queue=qc)
    out = []
    for m in MK:
        out.extend(F.placements(m, c))
    return out


# ------------------------------------------------------------------ aggregation
def mkey(m):
    return (m["tag"], m["slug"])


def scope(half=None, tag=None, fam=None):
    return [m for m in MK if (tag is None or m["tag"] == tag) and (fam is None or m["fam"] == fam)]


def in_half(t, half):
    return half is None or (half == "H1") == (t < BOUNDARY)


def hours(m, half):
    s = m["sec"]
    return (s[0] + s[1] if half is None else s[0] if half == "H1" else s[1]) / 3600.0


def boot(per, field_num, field_den, seed=SEED_BOOT, n=N_BOOT):
    if len(per) < 2:
        return None
    num = np.array([p[field_num] for p in per], float)
    den = np.array([p[field_den] for p in per], float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(per), (n, len(per)))
    dd = den[idx].sum(1)
    v = num[idx].sum(1)
    ok = dd > 0
    r = v[ok] / dd[ok]
    if len(r) < 10:
        return None
    return [float(np.percentile(r, 2.5)), float(np.percentile(r, 97.5))]


def summarize(rts, stats, half=None, tag=None, fam=None, ci=True):
    ms = scope(half, tag, fam)
    keys = {mkey(m) for m in ms}
    per = {mkey(m): {"n": 0, "sh": 0.0, "net": 0.0, "h": hours(m, half)} for m in ms}
    sel = [x for x in rts if (x["tag"], x["slug"]) in keys and in_half(x["td"], half)]
    for x in sel:
        p = per[(x["tag"], x["slug"])]
        p["n"] += 1
        p["sh"] += x["sh"]
        p["net"] += x["net"]
    n = len(sel)
    H = sum(p["h"] for p in per.values())
    sh = sum(x["sh"] for x in sel)
    net = sum(x["net"] for x in sel)
    miss = unf = att = 0
    for k in keys:
        for e in (stats.get(k) or {}).get("ev", []):
            t, kind = (e, None) if not isinstance(e, tuple) else e
            if not in_half(t, half):
                continue
            att += 1
            miss += kind == "miss"
            unf += kind == "unfilled"
    out = {"rt": n, "markets_traded": len({(x["tag"], x["slug"]) for x in sel}),
           "markets": len(ms), "market_hours": round(H, 2), "shares": round(sh, 2),
           "net_usd": round(net, 4),
           "c_per_share": None if sh <= 0 else round(100 * net / sh, 3),
           "usd_per_rt": None if n == 0 else round(net / n, 5),
           "rt_per_mh": None if H <= 0 else round(n / H, 3),
           "usd_per_mh": None if H <= 0 else round(net / H, 5),
           "win": None if n == 0 else round(sum(x["net"] > 0 for x in sel) / n, 3),
           "attempts": att, "entry_miss": miss, "maker_unfilled": unf,
           "maker_fill_rate": None if att == 0 else round((att - miss - unf) / att, 3)}
    if n:
        hold = sorted(x["hold_s"] for x in sel)
        occ = [x["occ_s"] for x in sel]
        out.update({
            "hold_s_mean": round(sum(hold) / n, 1), "hold_s_median": round(hold[n // 2], 1),
            "occ_s_mean": round(sum(occ) / n, 1),
            "held_to_settle": sum(x["held"] > 1e-9 for x in sel),
            "held_why": _count(x["held_why"] for x in sel if x["held_why"]),
            "entry_notional_mean": round(sum(x["cost"] for x in sel) / n, 3),
            "capital_usd_s_per_rt": round(sum(x["cost"] * x["hold_s"] for x in sel) / n, 1),
            "fees_per_share_c": round(100 * sum(x["fee_e"] + x["fee_x"] for x in sel) / sh, 3)})
        caps = sorted(x["cap"] for x in sel if x["cap"] is not None)
        if caps:
            out["capacity_sh_median"] = round(caps[len(caps) // 2], 1)
            out["capacity_sh_p25"] = round(caps[len(caps) // 4], 1)
            out["capacity_usd_median"] = round(
                sorted(x["cap"] * x["px"] for x in sel if x["cap"] is not None)[len(caps) // 2], 2)
        fb = [x for x in sel if x["fb"]]
        if fb or any(x for x in sel if x.get("fb") is not None):
            out["exit_fallback_rate"] = round(len(fb) / n, 3)
            sold = [x for x in fb if x["fb"].get("proceeds")]
            fsh = sum(x["fb"]["sh"] for x in sold)
            if fsh > 0:
                # cost of the fallback vs the maker exit price it replaced, c/share incl. fee
                out["fallback_cost_c_per_sh"] = round(100 * sum(
                    x["fb"]["sh"] * x["fb"]["X"] - x["fb"]["proceeds"] + x["fb"]["fees"]
                    for x in sold) / fsh, 3)
            out["net_c_with_fallback"] = _cps(fb)
            out["net_c_without_fallback"] = _cps([x for x in sel if not x["fb"]])
    if ci and n:
        pl = list(per.values())
        c1 = boot(pl, "net", "sh")
        c2 = boot(pl, "net", "h")
        out["c_per_share_ci95"] = None if c1 is None else [round(100 * v, 3) for v in c1]
        out["usd_per_mh_ci95"] = None if c2 is None else [round(v, 5) for v in c2]
    return out


def _cps(xs):
    sh = sum(x["sh"] for x in xs)
    return None if sh <= 0 else round(100 * sum(x["net"] for x in xs) / sh, 3)


def _count(it):
    d = {}
    for k in it:
        d[k] = d.get(k, 0) + 1
    return d


def cells(rts, stats):
    tags = sorted({m["tag"] for m in MK})
    fams = sorted({m["fam"] for m in MK})
    return {"tag": {t: summarize(rts, stats, tag=t, ci=False) for t in tags},
            "family": {f: summarize(rts, stats, fam=f, ci=False) for f in fams},
            "H1_family": {f: summarize(rts, stats, half="H1", fam=f, ci=False) for f in fams},
            "H2_family": {f: summarize(rts, stats, half="H2", fam=f, ci=False) for f in fams}}


def per_day(h2, rts_h2_occ):
    """$/day at S1 (1 market x 10 h) and the lane (6 markets x 8 h, one position at a time)."""
    if not h2 or h2.get("usd_per_mh") is None or not h2.get("rt"):
        return None
    s1 = h2["usd_per_mh"] * 10
    occ_frac = rts_h2_occ  # slot-seconds occupied per watched second
    scale = 1.0 if occ_frac * 6 <= 1 else 1.0 / (6 * occ_frac)
    lane = h2["usd_per_mh"] * 6 * 8 * scale
    ci = h2.get("usd_per_mh_ci95")
    return {"S1_usd_day": round(s1, 3),
            "S1_ci95": None if not ci else [round(ci[0] * 10, 3), round(ci[1] * 10, 3)],
            "lane_usd_day": round(lane, 3),
            "lane_ci95": None if not ci else [round(ci[0] * 48 * scale, 3), round(ci[1] * 48 * scale, 3)],
            "lane_occupancy_per_market": round(occ_frac, 4), "lane_scale": round(scale, 3),
            "rt_per_day_S1": round(h2["rt_per_mh"] * 10, 2),
            "rt_per_day_lane": round(h2["rt_per_mh"] * 48 * scale, 2)}


def occupancy(stats, rts, half):
    occ = 0.0
    for x in rts:
        if in_half(x["td"], half):
            occ += x["occ_s"]
    H = sum(hours(m, half) for m in MK) * 3600
    # unfilled / missed working-order time is inside stats occ_s (whole tape); scale by half share
    extra = sum(s["occ_s"] for s in stats.values()) - sum(x["occ_s"] for x in rts)
    tot = sum(hours(m, None) for m in MK) * 3600
    if tot > 0 and half is not None:
        extra *= H / tot
    return (occ + max(0.0, extra)) / H if H > 0 else 0.0


# ------------------------------------------------------------------ main (tapes)
def load_tapes(cache_dir):
    fn = os.path.join(cache_dir, "il_tapes.pkl")
    if os.path.exists(fn):
        return pickle.load(open(fn, "rb"))
    d = L.load_tapes()
    pickle.dump(d, open(fn, "wb"))
    return d


def select(grid_res, mode):
    best = None
    for c, (rts, st) in grid_res:
        h1 = summarize(rts, st, half="H1", ci=False)
        if h1["rt"] < 20 or h1["markets_traded"] < 5:
            continue
        v = h1["usd_per_mh"]
        if best is None or v > best[0] + 1e-12 or (abs(v - best[0]) <= 1e-12 and c["theta"] > best[1]["theta"]):
            best = (v, c, rts, st)
    return best


def main_tapes(settle_fn, out_fn, procs):
    global MK, BOUNDARY
    t0 = time.time()
    cache = os.environ.get("IL_CACHE", "/tmp")
    data = load_tapes(cache)
    settle = json.load(open(settle_fn))
    MK, dropped, BOUNDARY = S.prepare(data, settle, latmax=15.0)
    res = {"label": LABEL, "boundary_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(BOUNDARY)),
           "boundary": BOUNDARY, "markets": len(MK),
           "dropped": {k: len(v) for k, v in dropped.items()}, "dropped_slugs": dropped,
           "market_hours": {"all": round(sum(hours(m, None) for m in MK), 2),
                            "H1": round(sum(hours(m, "H1") for m in MK), 2),
                            "H2": round(sum(hours(m, "H2") for m in MK), 2)},
           "families": _count(m["fam"] for m in MK), "tags": _count(m["tag"] for m in MK)}
    print("prepared", len(MK), res["boundary_utc"], res["market_hours"], flush=True)
    grid = mode_grid()
    jobs, idx = [], []
    for mode, cs in grid.items():
        for c in cs:
            jobs.append((c, "own", 0))
            idx.append(mode)
    jobs.append((ENGINE, "own", 0))
    idx.append("ENGINE")
    out = run_many(jobs, procs)
    print("grid done %.0fs" % (time.time() - t0), flush=True)
    by_mode = {}
    for mode, (c, _f, _s), r in zip(idx, jobs, out):
        by_mode.setdefault(mode, []).append((c, r))
    res["grid"] = {}
    for mode, lst in by_mode.items():
        res["grid"][mode] = [{"cfg": c, "H1": summarize(r[0], r[1], half="H1", ci=False),
                              "H2": summarize(r[0], r[1], half="H2", ci=False)} for c, r in lst]
    sel = {}
    for mode in grid:
        b = select(by_mode[mode], mode)
        if b is not None:
            sel[mode] = b[1]
    sel["ENGINE"] = ENGINE
    res["selected"] = sel
    # variants and controls for every selected configuration
    vjobs, vidx = [], []
    for mode, c in sel.items():
        vs = {"fee0.095": dict(c, fee=0.095), "fee0.11": dict(c, fee=0.11),
              "L5": dict(c, Lp=5.0, Lc=5.0), "Q1": dict(c, Q=1.0), "Q10": dict(c, Q=10.0)}
        if c["entry"] == "M" or c["exit"] == "M":
            vs["FRONT"] = dict(c, queue="FRONT")
        if c["exit"] == "M":
            vs["FB-S"] = dict(c, fb="S")
            vs["xprice_other"] = dict(c, xprice="fair" if c["xprice"] == "touch" else "touch")
        for k, v in vs.items():
            vjobs.append((v, "own", 0))
            vidx.append((mode, k))
        vjobs.append((c, "stale", 0))
        vidx.append((mode, "C3"))
        for p in range(N_C2):
            vjobs.append((c, "cross", SEED_C2 * 1000 + p))
            vidx.append((mode, "C2"))
    vout = run_many(vjobs, procs)
    print("variants done %.0fs" % (time.time() - t0), flush=True)
    vres = {}
    for (mode, k), r in zip(vidx, vout):
        vres.setdefault(mode, {}).setdefault(k, []).append(r)
    res["modes"] = {}
    for mode, c in sel.items():
        rts, st = dict((ckey(cc), r) for cc, r in by_mode[mode])[ckey(c)]
        h1 = summarize(rts, st, half="H1")
        h2 = summarize(rts, st, half="H2")
        allh = summarize(rts, st)
        d = {"cfg": c, "H1": h1, "H2": h2, "all": allh, "cells": cells(rts, st),
             "per_day_H2": per_day(h2, occupancy(st, rts, "H2")),
             "per_day_all": per_day(allh, occupancy(st, rts, None)),
             "variants": {}}
        for k, lst in vres[mode].items():
            if k == "C2":
                vals = [summarize(r[0], r[1], half="H2", ci=False)["c_per_share"] for r in lst]
                got = [v for v in vals if v is not None]
                d["C2"] = {"n_perm": len(lst), "n_with_trades": len(got),
                           "mean": None if not got else round(sum(got) / len(got), 3),
                           "p95": None if not got else round(float(np.percentile(got, 95)), 3)}
                continue
            r = lst[0]
            d["variants"][k] = {"H2": summarize(r[0], r[1], half="H2", ci=(k in ("FRONT",))),
                                "all": summarize(r[0], r[1], ci=False)}
        d["C3"] = d["variants"].pop("C3")
        d["verdict"] = verdict(d)
        if mode in ("TT", "ENGINE"):
            d["rts_sample"] = rts[:5]
        res["modes"][mode] = d
    # maker filter
    pout = run_many_place(procs)
    res["maker_filter"] = filter_summary(pout)
    res["runtime_s"] = round(time.time() - t0)
    json.dump(res, open(out_fn, "w"), indent=1, default=str)
    print("done %.0fs" % (time.time() - t0))


def verdict(d):
    h2 = d["H2"]
    checks = {}
    checks["sample_h2"] = h2["rt"] >= 30 and h2["markets_traded"] >= 10
    ci = h2.get("c_per_share_ci95")
    checks["h2_ci_positive"] = bool(ci and ci[0] > 0)
    v95 = d["variants"].get("fee0.095", {}).get("H2", {}).get("c_per_share")
    vl5 = d["variants"].get("L5", {}).get("H2", {}).get("c_per_share")
    checks["fee095_positive"] = v95 is not None and v95 > 0
    checks["L5_positive"] = vl5 is not None and vl5 > 0
    bad = []
    for kind in ("tag", "family"):
        for k, s in d["cells"][kind].items():
            if s["rt"] >= 20 and s["markets_traded"] >= 5 and (s["c_per_share"] or 0) <= 0:
                bad.append("%s:%s %.2f" % (kind, k, s["c_per_share"] or 0))
    checks["cells_positive"] = not bad
    checks["cells_failing"] = bad
    c3 = d["C3"]["H2"].get("c_per_share")
    c2 = d.get("C2", {}).get("p95")
    x = h2.get("c_per_share")
    checks["beats_C3"] = x is not None and (c3 is None or x > c3)
    checks["beats_C2_p95"] = x is not None and (c2 is None or x > c2)
    if not checks["sample_h2"]:
        v = "INCONCLUSIVE"
    elif all(checks[k] for k in ("h2_ci_positive", "fee095_positive", "L5_positive", "cells_positive",
                                 "beats_C3", "beats_C2_p95")):
        v = "CREDIBLE POSITIVE"
    else:
        v = "REJECTED"
    return {"checks": checks, "verdict": v}


def run_many_place(procs):
    with mp.get_context("fork").Pool(min(procs, 2)) as pool:
        out = pool.map(_place, ["BACK", "FRONT"], chunksize=1)
    return dict(zip(["BACK", "FRONT"], out))


def filter_summary(pout):
    res = {}
    for qc, recs in pout.items():
        res[qc] = {}
        for half in (None, "H1", "H2"):
            hk = half or "all"
            rr = [r for r in recs if in_half(r["t"], half)]
            res[qc][hk] = filt_cells(rr)
        fams = sorted({r["fam"] for r in recs})
        res[qc]["family_H2"] = {f: filt_cells([r for r in recs if r["fam"] == f and in_half(r["t"], "H2")],
                                              ci=False, phis=(0.01,)) for f in fams}
        res[qc]["family_all"] = {f: filt_cells([r for r in recs if r["fam"] == f], ci=False, phis=(0.01,))
                                 for f in fams}
    return res


def filt_cells(rr, ci=True, phis=(0.0, 0.01, 0.02)):
    out = {"placements": len(rr), "markets": len({(r["tag"], r["slug"]) for r in rr})}
    base = _fstats(rr, "BASE", 0.0, len(rr))
    out["BASE"] = base
    for ph in phis:
        for v in ("F1", "F2", "F1F2", "F3"):
            s = _fstats(rr, v, ph, len(rr))
            if ci:
                s["delta_ci95"] = _fboot(rr, v, ph)
            out["%s_phi%.2f" % (v, ph)] = s
    return out


def _fstats(rr, v, ph, nbase):
    placed = filled = 0
    tot = {"settled": 0.0, 30: 0.0, 60: 0.0, 300: 0.0}
    cnt = {"settled": 0, 30: 0, 60: 0, 300: 0}
    for r in rr:
        if v == "BASE":
            p, f = True, r["fill_t"] is not None
        else:
            p, f = F.filled_under(r, v, ph)
        placed += p
        if not f:
            continue
        filled += 1
        tot["settled"] += r["settled"]
        cnt["settled"] += 1
        for h in (30, 60, 300):
            x = r["mo"].get(h)
            if x is not None:
                tot[h] += x
                cnt[h] += 1
    o = {"placed": placed, "filled": filled,
         "fill_rate_per_placed": None if not placed else round(filled / placed, 4),
         "fill_rate_per_base": None if not nbase else round(filled / nbase, 4)}
    for k in ("settled", 30, 60, 300):
        o["per_fill_%s_c" % k] = None if not cnt[k] else round(100 * tot[k] / cnt[k], 3)
    o["per_base_placement_settled_c"] = None if not nbase else round(100 * tot["settled"] / nbase, 4)
    o["per_base_placement_mk300_c"] = None if not nbase else round(100 * tot[300] / nbase, 4)
    return o


def _fboot(rr, v, ph, seed=SEED_BOOT, n=N_BOOT):
    """CI of (filtered - baseline) per-fill mk300 and settled, and per-base-placement settled,
    bootstrap over markets."""
    by = {}
    for r in rr:
        k = (r["tag"], r["slug"])
        a = by.setdefault(k, np.zeros(9))
        a[0] += 1
        if r["fill_t"] is not None:
            a[1] += 1
            a[2] += r["settled"]
            if r["mo"].get(300) is not None:
                a[3] += 1
                a[4] += r["mo"][300]
        p, f = F.filled_under(r, v, ph)
        if f:
            a[5] += 1
            a[6] += r["settled"]
            if r["mo"].get(300) is not None:
                a[7] += 1
                a[8] += r["mo"][300]
    if len(by) < 2:
        return None
    M = np.array(list(by.values()))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(M), (n, len(M)))
    S_ = M[idx].sum(1)
    with np.errstate(divide="ignore", invalid="ignore"):
        d_set = S_[:, 6] / S_[:, 5] - S_[:, 2] / S_[:, 1]
        d_m300 = S_[:, 8] / S_[:, 7] - S_[:, 4] / S_[:, 3]
        d_pp = (S_[:, 6] - S_[:, 2]) / S_[:, 0]

    def pc(a):
        a = a[np.isfinite(a)]
        if len(a) < 10:
            return None
        return [round(100 * float(np.percentile(a, 2.5)), 3), round(100 * float(np.percentile(a, 97.5)), 3)]
    return {"per_fill_settled": pc(d_set), "per_fill_mk300": pc(d_m300), "per_base_placement_settled": pc(d_pp)}


# ------------------------------------------------------------------ recorder data (frozen configs)
def main_rec(legacy, settle_fn, out_fn, frozen_fn, procs):
    global MK, BOUNDARY
    data = L.load_rec(legacy)
    settle = json.load(open(settle_fn)) if os.path.exists(settle_fn) else {}
    MK, dropped, BOUNDARY = S.prepare(data, settle, latmax=120.0)
    fz = json.load(open(frozen_fn))
    sel = fz["selected"]
    cad = []
    for m in MK:
        T = [t for t, ok in zip(m["t"], m["ok"]) if ok]
        cad += [b - a for a, b in zip(T, T[1:]) if b - a < 600]
    cad.sort()
    res = {"label": LABEL, "source": legacy, "markets": len(MK),
           "dropped": {k: len(v) for k, v in dropped.items()},
           "cadence_s_median": None if not cad else round(cad[len(cad) // 2], 1),
           "market_hours": round(sum(hours(m, None) for m in MK), 2),
           "resolvable": "300 s exits and settlement holds only; 30 s / 60 s horizons and the "
                         "ENGINE dynamic exit are NOT resolvable at this cadence (execution >= next "
                         "sample, ~45 s)", "modes": {}}
    jobs, idx = [], []
    for mode, c in sel.items():
        for H in ([300] if c["exit"] in ("T", "M") else [c["H"]]):
            cc = dict(c, H=H) if c["exit"] != "S" else c
            jobs.append((cc, "own", 0))
            idx.append(mode)
    out = run_many(jobs, procs)
    for mode, (c, _f, _s), r in zip(idx, jobs, out):
        res["modes"][mode] = {"cfg": c, "all": summarize(r[0], r[1]),
                              "cells": cells(r[0], r[1])}
    json.dump(res, open(out_fn, "w"), indent=1, default=str)
    print(json.dumps({k: (v["all"].get("c_per_share"), v["all"].get("c_per_share_ci95"), v["all"]["rt"])
                      for k, v in res["modes"].items()}))


if __name__ == "__main__":
    a = sys.argv[1:]
    procs = int(os.environ.get("IL_PROCS", "4"))
    if a[0] == "tapes":
        main_tapes(a[1], a[2], procs)
    elif a[0] == "rec":
        main_rec(a[1], a[2], a[3], a[a.index("--frozen") + 1], procs)
