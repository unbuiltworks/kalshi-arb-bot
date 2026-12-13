"""Three-way chronological protocol: TUNE w[0:60] -> SELECT w[60:90] -> FINAL w[90:120] (reported once)."""
import itertools, json, os, sys
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim, sim2, sim3, run3
from run3 import metrics, adverse, fam, SF

PKL, OUT = sys.argv[1], sys.argv[2]
TU, SE_ = slice(0, 60), slice(60, 90)
FI = slice(90, 120)
WS = None


def init():
    global WS
    WS = sim.load(PKL)


def run_pw(item):
    name, kw, lat = item
    sim2.LAT_S = lat
    c = sim3.Cfg3(**kw)
    nets = []
    for w in WS[:90]:                      # FINAL windows are NOT simulated during tuning/selection
        nets.append(sim3.simulate(w, c)["net"])
    return {"name": name, "cfg": kw, "tune": round(sum(nets[TU]), 4), "select": round(sum(nets[SE_]), 4)}


def grid():
    G = [(f"C4", dict(ctrl="C4", seed=0.5))]
    for s in (0.5, 0.75, 0.86):
        G.append((f"BASE2|s{s}", dict(ctrl="BASE2", seed=s, add_cutoff=240.0)))
    for s, cap, k, cut in itertools.product((0.5, 0.75, 0.86), (0.96, 0.98), (0.05, 0.10, 0.15), (210.0, 285.0)):
        G.append((f"A|s{s}|cap{cap}|k{k}|cut{int(cut)}", dict(ctrl="A", seed=s, capA=cap, clip=k, add_cutoff=cut)))
    rets = [("RA", 0.0), ("RB", 0.0), ("RC", 0.10), ("RC", 0.20), ("RC", 0.40)]
    specs = [dict(spec=False)] + [dict(spec=True, haircut=h, margin=m) for h in (0.0016, 0.028, 0.04) for m in (0.0, 0.01)]
    for (ret, b), sp, s, k, rr, cut in itertools.product(rets, specs, (0.75, 0.86), (0.05, 0.10, 0.15), (0.98, 1.00), (210.0, 285.0)):
        G.append((f"B|{ret}{b}|{sp}|s{s}|k{k}|rr{rr}|cut{int(cut)}",
                  dict(ctrl="B", retention=ret, budget=b, seed=s, clip=k, rr_cap=rr, add_cutoff=cut, **sp)))
    return G


if __name__ == "__main__":
    G = grid()
    with Pool(4, initializer=init) as p:
        rows = p.map(run_pw, [(n, kw, 0.2) for n, kw in G], chunksize=8)
    # 1) TUNE: best params per family (no filter), then filter threshold on TUNE
    best = {}
    for r in rows:
        f = fam(r["cfg"])
        if f not in best or r["tune"] > best[f]["tune"]:
            best[f] = r
    cands = []
    for f, r in best.items():
        cands.append((f + "|nofilter", r["cfg"]))
        with Pool(4, initializer=init) as p:
            fr = p.map(run_pw, [(f"{f}|sf{sf}", dict(r["cfg"], skip_fast=sf), 0.2) for sf in SF if sf > 0])
        b = max(fr, key=lambda x: x["tune"])
        cands.append((f + f"|filter{b['cfg']['skip_fast']}", b["cfg"]))
    with Pool(4, initializer=init) as p:
        cr = p.map(run_pw, [(n, kw, 0.2) for n, kw in cands])
    # 2) SELECT: the single winner by SELECT net
    win = max(cr, key=lambda x: x["select"])
    # 3) FINAL: run once, report
    init()
    sim2.LAT_S = 0.2
    c = sim3.Cfg3(**win["cfg"])
    rs = [sim3.simulate(w, c) for w in WS]
    final = {"tune": metrics(rs[TU]), "select": metrics(rs[SE_]), "final": metrics(rs[FI]), "all": metrics(rs),
             "adv_final": adverse(rs[FI]), "adv_all": adverse(rs)}
    sens = {}
    for lat, fee in ((2.0, 0.0), (0.2, 0.01)):
        sim2.LAT_S = lat
        rr = [sim3.simulate(w, sim3.Cfg3(**dict(win["cfg"], fee=fee))) for w in WS]
        sens[f"lat{lat}_fee{fee}"] = {"tune": metrics(rr[TU])["net"], "select": metrics(rr[SE_])["net"], "final": metrics(rr[FI])["net"]}
    json.dump({"split": {"tune": [WS[0].name[-15:], WS[59].name[-15:]], "select": [WS[60].name[-15:], WS[89].name[-15:]],
                         "final": [WS[90].name[-15:], WS[119].name[-15:]]},
               "n_grid": len(rows), "candidates": cr, "winner": win, "result": final, "sens": sens}, open(OUT, "w"))
    print(json.dumps({"winner": win, "final": final["final"], "sens": sens}, indent=0)[:3000])
    for x in sorted(cr, key=lambda x: -x["select"]):
        print(f"{x['name']:36} tune {x['tune']:7} select {x['select']:7}")
