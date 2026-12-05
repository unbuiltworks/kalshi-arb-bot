"""Cross-commit decision parity for the BTC5m controller.

Run INSIDE a checkout (cwd = that tree); reads states from a JSON file, writes one canonical JSON line per
(state, config) with the full decide() output. A config only uses Params fields; a field absent in this tree's
Params is an error unless it is a new field set to its OFF value (None / False), which is then dropped.
usage: python3 parity_driver.py states.json CONFIG_NAME out.jsonl [--time]"""
import os, sys, json, time, dataclasses
from decimal import Decimal as D
sys.path.insert(0, os.getcwd())
from src import l5_btc5m_controller as C
os.environ[C.CONTROLLER_ENV] = "ON"
from tests.test_l5_btc5m_one_sided_control import live_params

R2 = dict(straddle_unified_sizing=True, straddle_trajectory_dip_usd=D("0.02"),
          straddle_trajectory_lock_preserve=True, straddle_trajectory_lock_min_usd=D("0.01"),
          straddle_max_completed_pair_cost=D("0.96"))
CONFIGS = {
    "R2": dict(R2),                                             # deployed behaviour, every new option off
    "R2_NEWOFF": dict(R2, straddle_no_avg_down_tol=None, straddle_extend_cutoff_s=None,
                      action_eval=False, straddle_completion_max_depth_ticks=None),
    "R2_GUARD": dict(R2, straddle_no_avg_down_tol=D("0")),       # campaign arm G
    "R2_GUARD_EVAL": dict(R2, straddle_no_avg_down_tol=D("0"), action_eval=True),
    "R2_EVAL": dict(R2, action_eval=True),                       # campaign arm C with the evaluator recording
}
OFF = {"straddle_no_avg_down_tol": None, "straddle_extend_cutoff_s": None, "action_eval": False,
       "straddle_completion_max_depth_ticks": None}
fields = {f.name for f in dataclasses.fields(C.Params)}
cfg = {}
for k, v in CONFIGS[sys.argv[2]].items():
    if k in fields: cfg[k] = v
    elif k in OFF and v == OFF[k]: continue
    else: raise SystemExit("FIELD_MISSING_IN_TREE: %s" % k)
P = live_params(**cfg)
canon = lambda o: json.dumps(o, sort_keys=True, default=str)
import inspect
_sig = set(inspect.signature(C.decide).parameters)
states = json.load(open(sys.argv[1]))
#: an input the deployed decide() does not take (last_fill_px arrived with the guard) is dropped for that tree
dropped = sorted({k for s in states for k in s if k != "t" and k not in _sig})
print("inputs not accepted by this tree (dropped):", dropped)
ts = []
with open(sys.argv[3], "w") as out:
    for s in states:
        kw = {k: v for k, v in s.items() if k in _sig or k == "t"}; t = kw.pop("t")
        t0 = time.perf_counter()
        r = C.decide(params=P, t_in_window_s=t, **kw)
        ts.append(time.perf_counter() - t0)
        out.write(canon(r) + "\n")
ts.sort()
print("%s %s n=%d decide() ms p50 %.2f p90 %.2f p99 %.2f max %.2f" % (
    os.path.basename(os.getcwd()), sys.argv[2], len(ts), 1e3 * ts[len(ts) // 2], 1e3 * ts[int(.9 * len(ts))],
    1e3 * ts[int(.99 * len(ts))], 1e3 * ts[-1]))
