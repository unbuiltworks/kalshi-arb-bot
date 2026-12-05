"""Realistic STEP line size and logging cost with L5_BTC5M_STEP_LOG_EVAL=YES: take the real 1500z-1655z STEP lines,
replay the evaluator on each STEP's state (campaign_monitor reconstruction), build the executor's summary, and
append the three blocks exactly as the runner would. Run with cwd = /home/user/wt-next."""
import sys, os, json, time, gzip, importlib.util, collections
sys.dont_write_bytecode = True
sys.path.insert(0, os.getcwd())
from decimal import Decimal as D
from src import l5_btc5m_runner as RUN, l5_action_value as AV
spec = importlib.util.spec_from_file_location('cm', '/home/user/kalshi-arb-bot/scripts/l5_btc5m_eval/live/campaign_monitor.py')
cm = importlib.util.module_from_spec(spec); spec.loader.exec_module(cm)
rows = cm.load(['/home/user/kalshi-arb-bot/reports/evidence/lockgrow_20261205/ab_campaign_lane_logs_1459z-1714z.jsonl.gz'])
A = type('A', (), dict(no_eval=True, worktree=os.getcwd(), first='1500z', last='1655z', date='2026-12-05', arms='lockgrow', lock_grow='ALTERNATE'))()
Wd, *_ = cm.run(rows, A)
msgs = {}
for ts, lab, j, e in rows:
    if lab == 'L5_BTC5M_STEP':
        msgs[ts] = j
def summ(a):
    r = {k: a.get(k) for k in ("fair", "worst_before", "best", "best_guarantee", "lock_growing", "hard_blocked_guarantee", "n_candidates", "n_positive", "blocked_positive", "why", "error") if k in a}
    r["top"] = list(a.get("top") or [])[:3]; return r
base, full, comp, t_fields, t_emit0, t_emit1 = [], [], [], [], [], []
os.environ[RUN.STEP_LOG_EVAL_ENV] = 'YES'
for mk, w in Wd.items():
    idx = cm.win_index(mk[-5:]); arm = 'B' if idx % 2 else 'A'
    lg = {'mode': 'ALTERNATE', 'arm': arm, 'on': arm == 'B', 'window_index': idx, 'min_usd': '0.01', 'dip_usd': '0.02'}
    nv = {'mode': 'ALTERNATE', 'arm': 'G' if idx % 2 else 'C', 'on': bool(idx % 2), 'tol': '0', 'window_index': idx}
    for s0 in w.steps:
        j = msgs[s0['ts']]
        if s0['bid'] is None or s0['ask'] is None: continue
        work = [{'side': o['side'], 'price': o['price'], 'qty': o['qty']} for o in cm.working_at(w, s0['ts'])][-8:]
        a = AV.evaluate(inv={x: (s0['inv'][x][0], s0['inv'][x][1]) for x in cm.SIDES},
                        book={'bid': str(s0['bid']), 'ask': str(s0['ask']), 'bid_shares': str(s0['bid_sh'] or 0), 'ask_shares': str(s0['ask_sh'] or 0)},
                        working=work, t=s0['t'], limits=cm.LIM,
                        static={'pair_cap': cm.PAIR_CAP, 'floor': cm.floor_of(s0['inv'], lg['on']), 'anchors': None, 'cutoff_s': None, 'clip': s0['clip']})
        rep = {'action_eval': summ(a), 'lock_grow': lg, 'no_avg_down_arm': nv}
        b = 'L5_BTC5M_STEP ' + json.dumps(j, sort_keys=True, default=str)
        f = 'L5_BTC5M_STEP ' + json.dumps(dict(j, **rep), sort_keys=True, default=str)
        x = time.perf_counter(); flds = RUN.step_log_eval_fields(rep); y = time.perf_counter()
        c = 'L5_BTC5M_STEP ' + json.dumps(dict(j, **flds), sort_keys=True, default=str); z = time.perf_counter()
        'L5_BTC5M_STEP ' + json.dumps(j, sort_keys=True, default=str); zz = time.perf_counter()
        t_fields.append(y - x); t_emit1.append(z - y); t_emit0.append(zz - z)
        base.append(len(b.encode())); full.append(len(f.encode())); comp.append(len(c.encode()))
def q(v, f=1, fmt='%.0f'):
    v = sorted(v); return ' '.join(('%s ' + fmt) % (n, f * v[i]) for n, i in (('p50', len(v)//2), ('p90', int(.9*len(v))), ('p99', int(.99*len(v))), ('max', -1)))
print('real STEP lines 1500z-1655z with a usable book: n=%d' % len(base))
print('STEP line bytes, as logged today (flag off)          :', q(base))
print('STEP line bytes, 68d9da418 form (full action_eval)   :', q(full))
print('STEP line bytes, compact (this branch, flag YES)     :', q(comp))
print('added bytes, compact                                 :', q([c - b for b, c in zip(base, comp)]))
print('per window (sum over STEP lines) KB: off %.1f | full %.1f | compact %.1f' % tuple(sum(v) / 1024 / len(Wd) for v in (base, full, comp)))
print('step_log_eval_fields() ms                            :', q(t_fields, 1e3, '%.3f'))
print('STEP json.dumps ms flag off                          :', q(t_emit0, 1e3, '%.3f'))
print('STEP json.dumps ms flag YES (compact blocks)         :', q(t_emit1, 1e3, '%.3f'))
print('added logging ms (fields + extra serialisation)      :', q([a + c - b for a, b, c in zip(t_fields, t_emit0, t_emit1)], 1e3, '%.3f'))
