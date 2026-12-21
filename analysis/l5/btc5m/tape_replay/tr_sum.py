import json, sys, collections
from decimal import Decimal as D
rs = json.load(open("tr_0.json")) + json.load(open("tr_1.json"))
json.dump(sorted(rs, key=lambda r: (r["opening"], r["slug"])), open("tape_replay_239.json", "w"), indent=0)
out = {}
for op in ("default", "atbid"):
    R = [r for r in rs if r["opening"] == op]
    err = [r for r in R if "error" in r["recovery"] or "error" in r["all"]]
    R = [r for r in R if r not in err]
    def cls(x):
        u, d = D(x["inv"]["UP"][0]), D(x["inv"]["DOWN"][0])
        return "flat" if u == 0 and d == 0 else "one_sided" if u == 0 or d == 0 else "two_sided"
    s = {"windows": len(R), "errors": len(err), "error_sample": [(e["slug"], (e["recovery"].get("error") or e["all"].get("error"))) for e in err[:3]]}
    for arm in ("recovery", "all"):
        st = [D(r[arm]["settled"]) for r in R]; c = collections.Counter(cls(r[arm]) for r in R)
        by = collections.defaultdict(lambda: D(0))
        for r in R: by[cls(r[arm])] += D(r[arm]["settled"])
        s[arm] = {"settled_sum": str(sum(st)), "pos": sum(1 for x in st if x > 0), "neg": sum(1 for x in st if x < 0), "zero": sum(1 for x in st if x == 0),
                  "worst": str(min(st)), "best": str(max(st)), "fees": str(sum(D(r[arm]["fees"]) for r in R)), "outlay": str(sum(D(r[arm]["outlay"]) for r in R)),
                  "crossed": sum(1 for r in R if r[arm]["taker"]), "classes": dict(c), "settled_by_class": {k: str(v) for k, v in by.items()},
                  "floor_pos": sum(1 for r in R if min(D(r[arm]["pay_up"]), D(r[arm]["pay_down"])) > 0)}
    diff = [(r, D(r["all"]["settled"]) - D(r["recovery"]["settled"])) for r in R]
    ch = [x for x in diff if x[0]["all"]["inv"] != x[0]["recovery"]["inv"]]
    s["combined_minus_recovery"] = {"windows_inventory_differs": len(ch), "better": sum(1 for _, d in ch if d > 0), "worse": sum(1 for _, d in ch if d < 0), "same": sum(1 for _, d in ch if d == 0),
        "delta_sum": str(sum(d for _, d in diff)), "delta_better_sum": str(sum(d for _, d in ch if d > 0)), "delta_worse_sum": str(sum(d for _, d in ch if d < 0)),
        "d_fees": str(sum(D(r["all"]["fees"]) - D(r["recovery"]["fees"]) for r in R)), "d_outlay": str(sum(D(r["all"]["outlay"]) - D(r["recovery"]["outlay"]) for r in R)),
        "by_reason": {}}
    br = collections.defaultdict(lambda: [0, D(0)])
    for r, d in ch:
        k = "+".join(r["all"]["reasons"]) or "NO_ADMITTED_STEP"; br[k][0] += 1; br[k][1] += d
    s["combined_minus_recovery"]["by_reason"] = {k: [v[0], str(v[1])] for k, v in br.items()}
    # no-crossing one-sided windows where combined added inventory
    out[op] = s
json.dump(out, open("tape_replay_239_summary.json", "w"), indent=1); print(json.dumps(out, indent=1))
