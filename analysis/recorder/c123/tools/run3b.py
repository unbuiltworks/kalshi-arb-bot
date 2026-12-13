import itertools, json, math, os, statistics as S, sys
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run3, sim3
from run3 import run_cfg, init, fam, SF
PKL, OUT = sys.argv[1], sys.argv[2]
run3.PKL = PKL
if __name__ == "__main__":
    G = []
    for (ret, b), h, m, s, k, rr, cut in itertools.product([("RA",0.0),("RB",0.0),("RC",0.1),("RC",0.2),("RC",0.4)], (0.028, 0.04), (0.0, 0.01),
                                                             (0.75, 0.86), (0.05, 0.10, 0.15), (0.98, 1.00), (210.0, 285.0)):
        G.append((f"Bh|{ret}{b}|h{h}|m{m}|s{s}|k{k}|rr{rr}|cut{int(cut)}", dict(ctrl="B", retention=ret, budget=b, spec=True, haircut=h, margin=m, seed=s, clip=k, rr_cap=rr, add_cutoff=cut)))
    with Pool(4, initializer=init) as p:
        rows = p.map(run_cfg, [(n, kw, 0.2) for n, kw in G], chunksize=8)
    best = {}
    for r in rows:
        f = fam(r["cfg"]) + "-h028"
        if f not in best or r["tune"]["net"] > best[f]["tune"]["net"]:
            best[f] = r
    finals = []
    for f, r in best.items():
        finals.append((f + "|no_filter", r["cfg"]))
        with Pool(4, initializer=init) as p:
            cr = p.map(run_cfg, [(f"{f}|sf{sf}", dict(r["cfg"], skip_fast=sf), 0.2) for sf in SF if sf > 0])
        b = max(cr, key=lambda x: x["tune"]["net"])
        finals.append((f + f"|filter{b['cfg']['skip_fast']}", b["cfg"]))
    with Pool(4, initializer=init) as p:
        fr = p.map(run_cfg, [(n, kw, 0.2) for n, kw in finals])
        sens = p.map(run_cfg, [(n + "|lat2", kw, 2.0) for n, kw in finals] + [(n + "|fee0.01", dict(kw, fee=0.01), 0.2) for n, kw in finals])
    json.dump({"finals": fr, "sens": sens}, open(OUT, "w"))
    for r in fr:
        print(f"{r['name']:40} tune {r['tune']['net']:7} hold {r['hold']['net']:7} ±{r['hold']['se']} all {r['all']['net']:7} L{r['all']['loss_w']}/W{r['all']['win_w']} spec_pnl {r['all']['pnl_by_tag'].get('spec')} rr {r['all']['pnl_by_tag'].get('rr')}")
    for r in sens: print(f"{r['name']:50} all {r['all']['net']:7} hold {r['hold']['net']:7}")
