"""Decision parity for the opening-offset option (L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS).

Run INSIDE a checkout (cwd = that tree). States: the 12,000 replayed states used for the release parity
check, plus the same states FLATTENED (inventory zeroed, last fills dropped, resting orders kept) so that
opening legs are actually exercised. One canonical JSON line per (state, config) with the full decide()
output. A config field absent from this tree's Params must be at its OFF value and is then dropped.
usage: python3 parity.py states.json CONFIG out.jsonl"""
import os, sys, json, copy, dataclasses, inspect
from decimal import Decimal as D
sys.path.insert(0, os.getcwd())
from src import l5_btc5m_controller as C
os.environ[C.CONTROLLER_ENV] = "ON"
from tests.test_l5_btc5m_one_sided_control import live_params

R2 = dict(straddle_unified_sizing=True, straddle_trajectory_dip_usd=D("0.02"),
          straddle_trajectory_lock_preserve=True, straddle_trajectory_lock_min_usd=D("0.01"),
          straddle_max_completed_pair_cost=D("0.96"))
CONFIGS = {
    "R2": dict(R2),
    "R2_GUARD_EVAL": dict(R2, straddle_no_avg_down_tol=D("0"), action_eval=True),
    "R2_OO0": dict(R2, straddle_open_offset_ticks=0),
    "R2_OO1": dict(R2, straddle_open_offset_ticks=1),
    "R2_OO2": dict(R2, straddle_open_offset_ticks=2),
    "R2_OO3": dict(R2, straddle_open_offset_ticks=3),
    "R2_OO_BAD": dict(R2, straddle_open_offset_ticks=7),
    "R2_GUARD_EVAL_OO2": dict(R2, straddle_no_avg_down_tol=D("0"), action_eval=True,
                              straddle_open_offset_ticks=2),
}
OFF = {"straddle_open_offset_ticks": 0}


def flattened(states):
    out = []
    for s in states:
        x = copy.deepcopy(s)
        x["inventory"] = {k: {"qty": "0", "cost": "0"} for k in x["inventory"]}
        x["last_fill_px"] = {}
        out.append(x)
    return out


if __name__ == "__main__":
    fields = {f.name for f in dataclasses.fields(C.Params)}
    cfg = {}
    for k, v in CONFIGS[sys.argv[2]].items():
        if k in fields:
            cfg[k] = v
        elif k in OFF and v == OFF[k]:
            continue
        else:
            raise SystemExit("FIELD_MISSING_IN_TREE: %s" % k)
    P = live_params(**cfg)
    canon = lambda o: json.dumps(o, sort_keys=True, default=str)
    sig = set(inspect.signature(C.decide).parameters)
    base = json.load(open(sys.argv[1]))
    states = base + flattened(base)
    with open(sys.argv[3], "w") as out:
        for s in states:
            kw = {k: v for k, v in s.items() if k in sig or k == "t"}
            t = kw.pop("t")
            out.write(canon(C.decide(params=P, t_in_window_s=t, **kw)) + "\n")
    print(os.path.basename(os.getcwd()), sys.argv[2], "n=%d" % len(states))
