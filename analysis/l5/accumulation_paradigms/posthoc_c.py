#!/usr/bin/env python3
"""POST-HOC sensitivity (NOT pre-registered; labelled as such). The pre-registered allowance `a` (60 s drift after
fill) fitted to 0 on TRAIN, so C and D degenerated to B. Adverse selection on a trade-through fill is realised AT the
fill (mid at fill < our price). Here a = q-weighted mean (price - mid at fill) of B STRICT fills on TRAIN, then C/D
are run on both sets. Any result here is a hypothesis for new data, not a candidate."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paradigms as P  # noqa: E402
data = {k: P.SCM.load(k) for k in ("IS_21nov", "OOS_28nov")}
fr, meta = data["IS_21nov"]; num = den = 0.0
for s, frames in sorted(fr.items()):
    oc = (meta.get(s) or {}).get("outcome_yes")
    if oc is None:
        continue
    for f in P.sim(frames, oc, float(meta[s].get("tick") or .01), "B", "strict", 0.0)["fills"]:
        num += f["q"] * (f["px"] - f["mid"]); den += f["q"]
a = max(0.0, num / den)
res = {"a_posthoc": round(a, 5), "label": "POST-HOC, REPLAY/THEORETICAL", "sets": {}}
for name, d in data.items():
    res["sets"][name] = {f"{p}|{fm}": P.run(d, p, fm, a) for p in ("C", "C-STOP", "D", "D-STOP")
                         for fm in ("strict", "optimistic")}
json.dump(res, open(os.path.join(P.HERE, "posthoc_c_result.json"), "w"), indent=1)
print(json.dumps({k: {p: v["net_per_market"] for p, v in d.items()} for k, d in res["sets"].items()}), a)
