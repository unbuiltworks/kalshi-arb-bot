"""run with cwd = a checkout. usage: measure.py states.json [compact]"""
import os, sys, json, time
from decimal import Decimal as D
sys.path.insert(0, os.getcwd())
from src import l5_btc5m_controller as C
os.environ[C.CONTROLLER_ENV] = "ON"
from tests.test_l5_btc5m_one_sided_control import live_params
import inspect
R2 = dict(straddle_unified_sizing=True, straddle_trajectory_dip_usd=D("0.02"),
          straddle_trajectory_lock_preserve=True, straddle_trajectory_lock_min_usd=D("0.01"),
          straddle_max_completed_pair_cost=D("0.96"))
P0 = live_params(**dict(R2, straddle_no_avg_down_tol=D("0")))
P1 = live_params(**dict(R2, straddle_no_avg_down_tol=D("0"), action_eval=True))
sig = set(inspect.signature(C.decide).parameters)
states = json.load(open(sys.argv[1]))
compact = None
if len(sys.argv) > 2:
    from src import l5_btc5m_runner as RUN
    compact = RUN.compact_action_eval
def summ(a):
    r = {k: a.get(k) for k in ("fair", "worst_before", "best", "best_guarantee", "lock_growing",
         "hard_blocked_guarantee", "n_candidates", "n_positive", "blocked_positive", "why", "error") if k in a}
    r["top"] = list(a.get("top") or [])[:3]
    return r
t0s, t1s, sz, szc, tc = [], [], [], [], []
for s in states:
    kw = {k: v for k, v in s.items() if k in sig or k == "t"}; t = kw.pop("t")
    a = time.perf_counter(); C.decide(params=P0, t_in_window_s=t, **kw); b = time.perf_counter()
    r = C.decide(params=P1, t_in_window_s=t, **kw); c = time.perf_counter()
    t0s.append(b - a); t1s.append(c - b)
    ae = (r.get("evaluation") or {}).get("action_eval")
    if ae is None: continue
    sm = summ(ae)
    sz.append(len(json.dumps({"action_eval": sm}, sort_keys=True, default=str)))
    if compact:
        x = time.perf_counter(); cm = compact(sm); js = json.dumps({"action_eval": cm}, sort_keys=True, default=str); y = time.perf_counter()
        tc.append(y - x); szc.append(len(js))
def q(v, f=1):
    v = sorted(v); return "p50 %.2f p90 %.2f p99 %.2f max %.2f" % tuple(f * v[i] for i in (len(v)//2, int(.9*len(v)), int(.99*len(v)), -1))
print("n", len(states), "with action_eval", len(sz))
print("decide() eval OFF ms", q(t0s, 1e3))
print("decide() eval ON  ms", q(t1s, 1e3))
print("added by eval ms (paired)", q([b - a for a, b in zip(t0s, t1s)], 1e3))
print("full executor action_eval summary bytes", q(sz))
if compact:
    print("compact action_eval bytes", q(szc))
    print("compact+json ms", q(tc, 1e3))
