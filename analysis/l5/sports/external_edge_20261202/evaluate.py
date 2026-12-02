#!/usr/bin/env python3
"""TEST window (2 Dec capture + fills from 29 Nov): every table, at the
parameters frozen in params.json by fit.py. Nothing here chooses anything.
usage: EE_S=<scratch root> python3 evaluate.py"""
import json
import os

import ee_lib as L
import report as R

HERE = os.path.dirname(os.path.abspath(__file__))
params = json.load(open(os.path.join(HERE, "params.json")))
lines = []
P = lines.append
res = {"params": params}
data = L.load_test()
settle, ssrc = R.load_settle(data)
P("# TEST window output (2 Dec capture; fills from 29 Nov) at frozen FIT parameters\n")
P("Settlement source: %s\n" % ssrc)
P("Frozen parameters: `%s`\n" % json.dumps(params))
R.coverage(data, P)
R.panel_tables(data, settle, P, res)
R.confound(data, P, res)
P("\n## Rule A (max FIT net per contract)\n")
R.taker_eval(data, settle, P, res, {k: tuple(v) for k, v in params["taker"].items()})
R.maker_eval(data, settle, P, res, {k: tuple(v) for k, v in params["maker"].items()})
P("\n## Rule B (max FIT $ per market-hour)\n")
rb = {}
R.taker_eval(data, settle, P, rb, {k: tuple(v) for k, v in params["taker_ph"].items()})
R.maker_eval(data, settle, P, rb, {k: tuple(v) for k, v in params["maker_ph"].items()})
res["ruleB"] = rb
R.reward_cost(data, settle, P, res)
R.exit_tables(data, settle, P, res)
R.fills_table("test", P, res)
open(os.path.join(HERE, "test_output.md"), "w").write("\n".join(lines) + "\n")
json.dump(res, open(os.path.join(HERE, "test_result.json"), "w"), indent=1, default=str)
print("done", len(lines))
