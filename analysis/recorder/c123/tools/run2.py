import json, math, os, statistics as S, sys
from dataclasses import asdict, replace
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim, sim2
from run import CAMPAIGNS

PKL, OUT = sys.argv[1], sys.argv[2]
WS = None


def init():
    global WS
    WS = sim.load(PKL)


def camp(w):
    for c, (s, e) in CAMPAIGNS.items():
        if s <= w.t0 and w.t0 + 300 <= e:
            return c
    return "other"


def summ(rs):
    xs = [r["net"] for r in rs]
    wins = [x for x in xs if x > 1e-9]
    losses = [x for x in xs if x < -1e-9]
    return {"n": len(rs), "net": round(sum(xs), 4),
            "se": round(S.stdev(xs) * math.sqrt(len(xs)), 3) if len(xs) > 1 else None,
            "worst": round(min(xs), 4), "loss_w": len(losses), "win_w": len(wins),
            "loss_sum": round(sum(losses), 4), "win_sum": round(sum(wins), 4),
            "loss_to_win": round(-sum(losses) / sum(wins), 3) if wins else None,
            "matched": round(sum(r["matched"] for r in rs), 4), "resid": round(sum(r["resid"] for r in rs), 4),
            "one_sided_w": sum(r["one_sided"] for r in rs),
            "max_asym": round(max(r["max_asym"] for r in rs), 3),
            "max_unm": round(max(r["max_unm"] for r in rs), 3),
            "cap_max": round(max(r["max_exp"] for r in rs), 3),
            "cap_mean": round(S.fmean(r["max_exp"] for r in rs), 3),
            "fills": sum(len(r["fills"]) for r in rs)}


def run_cfg(item):
    name, kw = item
    cfg = sim2.Cfg(**kw)
    rs = [sim2.simulate(w, cfg) for w in WS]
    out = {"name": name, "cfg": kw, "all": summ(rs)}
    for c in ("c1", "c2", "c3"):
        out[c] = summ([r for r, w in zip(rs, WS) if camp(w) == c])
    out["per_window"] = [round(r["net"], 4) for r in rs]
    return out


def grid():
    G = []
    base = dict(ctrl="base")
    G.append(("baseline_C4style", base))
    for o in (1, 2, 3):
        G.append((f"M1_offset{o}", dict(base, offset=o)))
    for f in (0.03, 0.05, 0.08):
        G.append((f"M1_skipfast{f}", dict(base, skip_fast=f)))
    for cap in (1.00, 0.98, 0.96):
        for wt in (15.0, 30.0, 60.0):
            G.append((f"M2_def{cap}_w{int(wt)}", dict(base, comp="defensive", def_cap=cap, def_wait=wt)))
    for s in (0.5, 1.0):
        G.append((f"M3_seed{s}", dict(base, seed=s)))
    for cut in (210.0, 270.0):
        for cap in (0.96, 0.98):
            for k in (0.05, 0.10, 0.15):
                for s in (0.5, 0.75, 1.0):
                    G.append((f"A_cap{cap}_k{k}_s{s}_cut{int(cut)}", dict(ctrl="A", pair_cap=cap, clip=k, seed=s, new_cutoff=cut)))
    for cut in (210.0, 270.0):
        for cap in (0.96, 0.98):
            for k in (0.05, 0.10, 0.15):
                for sw in (0.03, 0.05, 0.10):
                    for s in (0.5, 0.75, 1.0):
                        G.append((f"B_cap{cap}_k{k}_sw{sw}_s{s}_cut{int(cut)}",
                                  dict(ctrl="B", pair_cap=cap, clip=k, swing=sw, seed=s, new_cutoff=cut)))
    G.append(("B_noretain_cap0.96_k0.10_sw0.05", dict(ctrl="B", pair_cap=0.96, clip=0.10, swing=0.05, new_cutoff=270.0, retain=0.0)))
    return G


if __name__ == "__main__":
    G = grid()
    with Pool(4, initializer=init) as p:
        rows = p.map(run_cfg, G, chunksize=2)
    json.dump(rows, open(OUT, "w"))
    print(len(rows))
