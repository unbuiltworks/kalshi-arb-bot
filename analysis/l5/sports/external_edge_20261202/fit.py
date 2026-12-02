#!/usr/bin/env python3
"""FIT window (28-29 Nov tapes + fills before 29 Nov): all tables, and the
pre-registered parameter choice, frozen to params.json.
usage: EE_S=<scratch root> python3 fit.py"""
import json
import os

import ee_lib as L
import report as R

HERE = os.path.dirname(os.path.abspath(__file__))
lines = []
P = lines.append
res = {}
data = L.load_fit()
settle, ssrc = R.load_settle(data)
P("# FIT window output (28–29 Nov tapes; fills before 29 Nov)\n")
P("Settlement source: %s\n" % ssrc)
R.coverage(data, P)
R.panel_tables(data, settle, P, res)
R.confound(data, P, res)
tg = R.taker_tables(data, settle, P, res)
mg = R.maker_grid(data, settle, P)
# ---- pre-registered choice: max FIT net/ct with >= 30 trades; category -> pooled fallback
chosen_t, chosen_m = {}, {}
for c in list(L.CATS) + ["pooled"]:
    cand = [(v["per_ct"], k) for k, v in tg.items() if k[0] == c and v.get("n", 0) >= 30]
    if cand:
        best = max(cand)[1]
        chosen_t[c] = [best[1], best[2]]
    cand = [(v["per_ct"], k) for k, v in mg.items() if k[0] == c and v.get("n", 0) >= 30]
    if cand:
        best = max(cand)[1]
        chosen_m[c] = [best[1], best[2], best[3]]
# secondary rule (amendment 18:50Z, before any TEST number): max FIT $ per market-hour, >= 30 trades
chosen_tph, chosen_mph = {}, {}
for c in list(L.CATS) + ["pooled"]:
    cand = [(v["per_hour"], k) for k, v in tg.items() if k[0] == c and v.get("n", 0) >= 30]
    if cand:
        best = max(cand)[1]
        chosen_tph[c] = [best[1], best[2]]
    cand = [(v["net_ph"], k) for k, v in mg.items() if k[0] == c and v.get("n", 0) >= 30]
    if cand:
        best = max(cand)[1]
        chosen_mph[c] = [best[1], best[2], best[3]]
params = {"taker": chosen_t, "maker": chosen_m, "taker_ph": chosen_tph, "maker_ph": chosen_mph, "note": "chosen on FIT only; category falls back to pooled"}
json.dump(params, open(os.path.join(HERE, "params.json"), "w"), indent=1)
P("\n## Frozen parameters\n\n```\n%s\n```\n" % json.dumps(params, indent=1))
P("\n## Rule A (max net per contract)\n")
R.taker_eval(data, settle, P, res, {k: tuple(v) for k, v in chosen_t.items()})
R.maker_eval(data, settle, P, res, {k: tuple(v) for k, v in chosen_m.items()})
P("\n## Rule B (max $ per market-hour)\n")
rb = {}
R.taker_eval(data, settle, P, rb, {k: tuple(v) for k, v in chosen_tph.items()})
R.maker_eval(data, settle, P, rb, {k: tuple(v) for k, v in chosen_mph.items()})
res["ruleB"] = rb
R.reward_cost(data, settle, P, res)
R.exit_tables(data, settle, P, res)
R.fills_table("fit", P, res)
open(os.path.join(HERE, "fit_output.md"), "w").write("\n".join(lines) + "\n")
json.dump(res, open(os.path.join(HERE, "fit_result.json"), "w"), indent=1, default=str)
print("\n".join(lines[-40:]))
