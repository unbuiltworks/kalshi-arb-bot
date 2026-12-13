import sys, os, json, statistics as S, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
ws = sim.load(sys.argv[1])
out = []
for lat in (0.2, 1.0, 2.0):
    for fee in (0.0, 0.01):
        sim.LAT_S = lat
        for kw in (dict(seed=1.0, comp="existing", mode="join"), dict(seed=0.75, comp="existing", mode="join"),
                   dict(seed=0.5, comp="existing", mode="join"), dict(seed=1.0, comp="existing", mode="below"),
                   dict(seed=1.0, comp="hold", mode="join"), dict(seed=0.5, comp="hold", mode="below"),
                   dict(seed=1.0, comp="existing", mode="join", clip=0.05)):
            a = sim.Arm(fee=fee, **kw)
            rs = [sim.simulate(w, a) for w in ws]
            xs = [r["net"] for r in rs]
            out.append({"lat": lat, "fee": fee, **kw, "net": round(sum(xs), 4),
                        "se": round(S.stdev(xs) * math.sqrt(len(xs)), 3),
                        "one_sided": sum(r["resid_qty"] >= 0.01 for r in rs),
                        "paired": sum(1 for r in rs if r["seed_eff"])})
            print(out[-1])
json.dump(out, open(sys.argv[2], "w"), indent=0)
