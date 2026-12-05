"""Baseline for the 2-hour guard validation, from EXISTING live data (no new collection).
Per window, on the current build (OOS + FRESH + AB, 97 windows): settled, FIFO matched and residual P&L,
capital, matched contracts, extending contracts bought at/above vs below our last same-side fill,
completion contracts, win-win and unbalanced endings -- for (A) the actual live fills, (L) the
lock-and-grow-only replay and (G) the frozen guard + lock-and-grow replay (what the validation arm
runs, assuming NO redirection of freed room). Prints mean, sd and the smallest shift a 24-window
campaign resolves at about 2 standard errors.
usage: python3 validation_baseline.py fills131.pkl [windows.csv]"""
import os, sys, csv, math, statistics as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
args = sys.argv[1:]; sys.argv = sys.argv[:2]; os.environ.setdefault('SEEDS', '1')
import evaluate as E, replay as R
TICK = 0.005
def per_window(fl, up, rule, lock):
    inv, kept, _, _ = R.run(fl, rule=rule, lock_m=lock)
    m, r = R.split_matched(kept, up)
    q = {'UP': 0.0, 'DOWN': 0.0}; last = {'UP': None, 'DOWN': None}
    ext_hi = ext_lo = comp = 0.0
    for i, k in R.KEPT:
        x = fl[i]; s = x['side']; o = 'DOWN' if s == 'UP' else 'UP'
        c = min(k, max(0.0, q[o] - q[s])); e = k - c; comp += c
        if e > 1e-9:
            if last[s] is not None and x['p'] < last[s] - TICK: ext_lo += e
            else: ext_hi += e
        q[s] += k; last[s] = x['p']
    cap = inv['UP'][1] + inv['DOWN'][1]
    mn = min(inv['UP'][0], inv['DOWN'][0]) - cap
    return dict(settled=R.settle(inv, up), matched=m, residual=r, capital=cap,
                matched_ct=min(inv['UP'][0], inv['DOWN'][0]), ext_at_above=ext_hi, ext_below=ext_lo,
                completion_ct=comp, win_win=1.0 if mn >= 0.01 - 1e-9 else 0.0,
                unbalanced=1.0 if abs(inv['UP'][0] - inv['DOWN'][0]) >= 0.01 else 0.0)
arms = {'A actual': (None, None), 'L lock-and-grow replay': (None, 0.01),
        'G guard + lock-and-grow replay': (E.RULES['no_avg_down_rx'], 0.01)}
out = {a: [] for a in arms}
for slug, fl in sorted(E.W.items()):
    if E.split(slug) == 'EARLY': continue
    up = E.UPW[slug]
    for a, (rule, lock) in arms.items(): out[a].append(per_window(fl, up, rule, lock))
keys = list(out['A actual'][0])
n = len(out['A actual'])
print('current build, %d windows with fills (per-window mean | sd | 2*SE at 24 windows)' % n)
print('%-16s' % 'metric' + ''.join('| %-34s' % a for a in arms))
for k in keys:
    row = '%-16s' % k
    for a in arms:
        v = [w[k] for w in out[a]]
        row += '| %+9.4f  sd %7.4f  2SE24 %7.4f ' % (st.mean(v), st.stdev(v), 2 * st.stdev(v) / math.sqrt(24))
    print(row)
g = out['G guard + lock-and-grow replay']; sg = sum(w['settled'] for w in g); cg = sum(w['capital'] for w in g)
a = out['A actual']; sa = sum(w['settled'] for w in a); ca = sum(w['capital'] for w in a)
print('settled per $ deployed: actual %+.4f | guard+lock replay %+.4f' % (sa / ca, sg / cg))
if len(args) > 1:
    # armed windows without fills count as 0 (the frozen convention)
    rows = [r for r in csv.DictReader(open(args[1])) if E.split(r['id_slug']) != 'EARLY']
    v = [float(r['out_settled_pnl'] or 0) for r in rows]
    print('windows.csv current-build armed windows %d: settled mean %+.5f sd %.4f (fills-only windows %d)' % (len(v), st.mean(v), st.stdev(v), n))
