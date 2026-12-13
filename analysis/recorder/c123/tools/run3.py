import itertools, json, math, os, statistics as S, sys
from dataclasses import asdict, replace
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim, sim2, sim3

PKL, OUT = sys.argv[1], sys.argv[2]
NT = 72
WS = None
SF = (0.0, 0.03, 0.05, 0.07, 0.08, 0.10)


def init():
    global WS
    WS = sim.load(PKL)


def metrics(rs):
    if not rs:
        return {}
    xs = [r["net"] for r in rs]
    wins = [x for x in xs if x > 1e-9]
    losses = [x for x in xs if x < -1e-9]
    cum, peak, mdd = 0.0, 0.0, 0.0
    for x in xs:
        cum += x
        peak = max(peak, cum)
        mdd = min(mdd, cum - peak)
    resid = [r["resid"] for r in rs]
    fav = max([v for v in resid if v > 0], default=0.0)
    adds = [f for r in rs for f in r["fills"] if f["tag"] not in ("seed", "complete")]
    tagp = {}
    for r in rs:
        for f in r["fills"]:
            tagp.setdefault(f["tag"], [0.0, 0, 0.0])
            tagp[f["tag"]][0] += f["pnl"]
            tagp[f["tag"]][1] += 1
            tagp[f["tag"]][2] += f["qty"]
    return {"n": len(rs), "net": round(sum(xs), 4),
            "se": round(S.stdev(xs) * math.sqrt(len(xs)), 3) if len(xs) > 1 else None,
            "net_ex_best_resid": round(sum(xs) - fav, 4),
            "seed_pnl": round(sum(r["seed_pnl"] for r in rs), 4), "acc_pnl": round(sum(r["acc_pnl"] for r in rs), 4),
            "mean_w": round(S.fmean(xs), 4), "median_w": round(S.median(xs), 4),
            "profitable_adds_per_w": round(sum(1 for f in adds if f["pnl"] > 0) / len(rs), 3),
            "adds_per_w": round(len(adds) / len(rs), 3),
            "cap_util": round(S.fmean(r["max_exp"] for r in rs) / 2.0, 3), "cap_max": round(max(r["max_exp"] for r in rs), 3),
            "resid_losses": round(sum(v for v in resid if v < 0), 4),
            "max_dd": round(mdd, 4), "worst": round(min(xs), 4),
            "loss_w": len(losses), "win_w": len(wins),
            "loss_to_win": round(-sum(losses) / sum(wins), 3) if wins else None,
            "max_asym": round(max(r["max_asym"] for r in rs), 3),
            "pnl_by_tag": {k: [round(v[0], 4), v[1], round(v[2], 3)] for k, v in tagp.items()}}


def adverse(rs):
    out = {}
    for r in rs:
        for f in r["fills"]:
            d = out.setdefault(f["tag"], {"n": 0, "d5": [], "d30": [], "d60": [], "p_minus_win": [], "pnl": 0.0})
            d["n"] += 1
            for h in (5, 30, 60):
                if f["dr"].get(h) is not None:
                    d[f"d{h}"].append(f["dr"][h])
            if f["p_mid"] is not None:
                d["p_minus_win"].append(f["p_mid"] - (1.0 if f["win"] else 0.0))
            d["pnl"] += f["pnl"]
    m = lambda v: round(S.fmean(v), 4) if v else None
    return {k: {"n": v["n"], "drift5": m(v["d5"]), "drift30": m(v["d30"]), "drift60": m(v["d60"]),
                "p_mid_minus_win": m(v["p_minus_win"]), "pnl": round(v["pnl"], 4)} for k, v in out.items()}


def run_cfg(item):
    name, kw, lat = item
    sim2.LAT_S = lat
    c = sim3.Cfg3(**kw)
    rs = [sim3.simulate(w, c) for w in WS]
    return {"name": name, "cfg": kw, "lat": lat, "tune": metrics(rs[:NT]), "hold": metrics(rs[NT:]), "all": metrics(rs),
            "adv": adverse(rs), "per_window": [round(r["net"], 4) for r in rs]}


def fam(kw):
    if kw["ctrl"] != "B":
        return kw["ctrl"]
    r = kw["retention"] + ("" if kw["retention"] != "RC" else str(kw["budget"]))
    return f"B-{r}-{'spec' if kw['spec'] else 'RRonly'}"


if __name__ == "__main__":
    init()
    # measured haircut on the tuning split (spec allowed with zero haircut)
    probe = sim3.Cfg3(ctrl="B", seed=0.86, clip=0.10, retention="RB", spec=True, haircut=0.0, margin=0.0, add_cutoff=285.0)
    pr = [sim3.simulate(w, probe) for w in WS[:NT]]
    adv_probe = adverse(pr)
    allf = [f for r in pr for f in r["fills"] if f["p_mid"] is not None]
    h_meas = round(S.fmean(f["p_mid"] - (1.0 if f["win"] else 0.0) for f in allf), 4)
    h_meas = max(h_meas, 0.0)
    G = []
    for sf in SF:
        G.append((f"C4|sf{sf}", dict(ctrl="C4", seed=0.5, skip_fast=sf)))
    for s in (0.5, 0.75, 0.86):
        for sf in SF:
            G.append((f"BASE2|s{s}|sf{sf}", dict(ctrl="BASE2", seed=s, skip_fast=sf, add_cutoff=240.0)))
    for s, cap, k, cut in itertools.product((0.5, 0.75, 0.86), (0.96, 0.98), (0.05, 0.10, 0.15), (210.0, 285.0)):
        G.append((f"A|s{s}|cap{cap}|k{k}|cut{int(cut)}", dict(ctrl="A", seed=s, capA=cap, clip=k, add_cutoff=cut)))
    rets = [("RA", 0.0), ("RB", 0.0), ("RC", 0.10), ("RC", 0.20), ("RC", 0.40)]
    specs = [dict(spec=False)] + [dict(spec=True, haircut=h, margin=m) for h in (0.0, 0.01, h_meas) for m in (0.0, 0.01)]
    for (ret, b), sp, s, k, rr, cut in itertools.product(rets, specs, (0.75, 0.86), (0.05, 0.10, 0.15), (0.98, 1.00), (210.0, 285.0)):
        kw = dict(ctrl="B", retention=ret, budget=b, seed=s, clip=k, rr_cap=rr, add_cutoff=cut, **sp)
        G.append((f"B|{ret}{b}|{'spec_h'+str(sp.get('haircut'))+'_m'+str(sp.get('margin')) if sp['spec'] else 'RRonly'}|s{s}|k{k}|rr{rr}|cut{int(cut)}", kw))
    with Pool(4, initializer=init) as p:
        rows = p.map(run_cfg, [(n, kw, 0.2) for n, kw in G], chunksize=8)
    # selection on tuning split only, per family (sf=0 configs for non-C4/BASE2 families)
    best = {}
    for r in rows:
        f = fam(r["cfg"])
        if r["cfg"].get("skip_fast", 0.0) != 0.0:
            continue
        if f not in best or r["tune"]["net"] > best[f]["tune"]["net"]:
            best[f] = r
    # opening filter: threshold chosen on tuning split for each selected config
    finals = []
    for f, r in best.items():
        finals.append((f + "|no_filter", r["cfg"]))
        cand = [(sf, dict(r["cfg"], skip_fast=sf)) for sf in SF if sf > 0]
        with Pool(4, initializer=init) as p:
            cr = p.map(run_cfg, [(f"{f}|sf{sf}", kw, 0.2) for sf, kw in cand])
        bsf = max(cr, key=lambda x: x["tune"]["net"])
        finals.append((f + f"|filter{bsf['cfg']['skip_fast']}", bsf["cfg"]))
    with Pool(4, initializer=init) as p:
        fr = p.map(run_cfg, [(n, kw, 0.2) for n, kw in finals])
        sens = p.map(run_cfg, [(n + "|lat2", kw, 2.0) for n, kw in finals] +
                     [(n + "|fee0.01", dict(kw, fee=0.01), 0.2) for n, kw in finals])
    json.dump({"h_meas": h_meas, "adv_probe": adv_probe, "grid": [{k: v for k, v in r.items() if k != "per_window"} | {"pw": r["per_window"]} for r in rows],
               "finals": fr, "sens": sens}, open(OUT, "w"))
    print("h_meas", h_meas, "grid", len(rows), "finals", len(fr))
