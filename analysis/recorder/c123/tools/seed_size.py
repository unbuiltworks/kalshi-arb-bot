"""Study 5: seed size under BASE2 + fast filter 0.07 (TUNE 0:60 / SELECT 60:90 / FINAL 90:120).
usage: python3 -I seed_size.py <btc5m.pkl> <out.json>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim, sim3

ws = sim.load(sys.argv[1])
SL = {"TUNE": slice(0, 60), "SELECT": slice(60, 90), "FINAL": slice(90, 120), "ALL": slice(0, 120)}
out = {}
for s in (0.5, 0.6, 0.72, 0.86):
    c = sim3.Cfg3(ctrl="BASE2", seed=s, add_cutoff=240.0, skip_fast=0.07)
    rs = [sim3.simulate(w, c) for w in ws]
    out[s] = {}
    for k, sl in SL.items():
        R = rs[sl]
        tr = [r for r in R if r["fills"]]
        os_ = [r for r in R if r["one_sided"]]
        net = sum(r["net"] for r in R)
        out[s][k] = {"windows": len(R), "traded": len(tr), "net": round(net, 4),
                     "net_per_window": round(net / len(R), 4),
                     "net_per_traded": round(net / len(tr), 4) if tr else None,
                     "paired_profit": round(sum(r["matched"] for r in R), 4),
                     "residual_pnl": round(sum(r["resid"] for r in R), 4),
                     "one_sided_w": len(os_), "one_sided_net": round(sum(r["net"] for r in os_), 4),
                     "cap_util": round(sum(r["max_exp"] for r in R) / len(R) / 2.0, 3)}
json.dump(out, open(sys.argv[2], "w"), indent=1)
print(json.dumps(out)[:500])
