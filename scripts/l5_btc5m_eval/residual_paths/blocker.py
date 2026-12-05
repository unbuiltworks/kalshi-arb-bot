"""What still loses money once the last-fill guard and lock-and-grow are on?
Replays the frozen guard (no_avg_down_rx) composed with lock-and-grow M=$0.01 on every live window,
then attributes the KEPT fills: per path, matched pair value (FIFO, credited to the extending leg) and
residual P&L; per window, settled, capital, pair counts; and the residual's direction (did the
side we were left holding win as often as its price implied?).

usage: python3 blocker.py fills131.pkl [ALL|CURRENT]"""
import os, sys, collections, statistics as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sel = sys.argv[2] if len(sys.argv) > 2 else 'CURRENT'
sys.argv = sys.argv[:2]
import evaluate as E, replay as R, attrib as A, marginal as M

rule = E.RULES['no_avg_down_rx']
rows = []
K = []          # kept fills, as fill dicts with the kept quantity
for slug, fl in sorted(E.W.items()):
    sp = E.split(slug)
    if sel == 'CURRENT' and sp == 'EARLY':
        continue
    up = E.UPW[slug]
    inv, kept, _, _ = R.run(fl, rule=rule, lock_m=0.01)
    ks = [dict(fl[i], q=q) for i, q in R.KEPT]
    K.extend(ks)
    cap = inv['UP'][1] + inv['DOWN'][1]
    m, r = R.split_matched(kept, up)
    rows.append(dict(slug=slug, settled=R.settle(inv, up), cap=cap, m=m, r=r,
                     qu=inv['UP'][0], qd=inv['DOWN'][0], n=len(ks)))
for x in K:
    x['path'] = A.path(x)
V = M.values(K)                       # extending legs carry pair margin + residual
RF = A.residual(K, 'FIFO')
agg = collections.defaultdict(collections.Counter)
for k, x in enumerate(K):
    a = agg[x['path']]
    a['n'] += 1; a['q'] += x['q']; a['cost'] += x['q'] * x['p']
    a['val'] += V.get(k, 0.0)
    rq = RF.get(k, 0.0)
    a['rq'] += rq; a['rp'] += rq * (x['won'] - x['p']); a['rexp'] += rq * x['p']; a['rwin'] += rq * x['won']
tot = sum(r['settled'] for r in rows)
print('== %s windows %d | settled %+.4f | matched %+.4f residual %+.4f | capital $%.2f | settled per $ %.4f'
      % (sel, len(rows), tot, sum(r['m'] for r in rows), sum(r['r'] for r in rows),
         sum(r['cap'] for r in rows), tot / max(1e-9, sum(r['cap'] for r in rows))))
print('%-17s %5s %7s %8s | %9s | %7s %9s | resid win%% vs price%%' % ('path', 'n', 'q', 'cost', 'value', 'resQ', 'residP&L'))
for p in ('OPEN', 'TRAJECTORY_ADD', 'SAME_SIDE_REPEAT', 'STALE_EXTEND', 'RECOVERY', 'COMPLETION', 'LATE_VENUE', 'NEUTRAL'):
    a = agg.get(p)
    if not a:
        continue
    print('%-17s %5d %7.2f %8.3f | %+9.4f | %7.2f %+9.4f | %5.1f%% vs %5.1f%%'
          % (p, a['n'], a['q'], a['cost'], a['val'], a['rq'], a['rp'],
             100 * a['rwin'] / a['rq'] if a['rq'] else 0, 100 * a['rexp'] / a['rq'] if a['rq'] else 0))
# window economics
nz = [r for r in rows if r['n'] > 0]
lock = [r for r in nz if min(r['qu'], r['qd']) > 0]
one = [r for r in nz if min(r['qu'], r['qd']) == 0]
print('windows with fills %d of %d | both sides held %d (settled %+.4f) | one side only %d (settled %+.4f)'
      % (len(nz), len(rows), len(lock), sum(r['settled'] for r in lock), len(one), sum(r['settled'] for r in one)))
bal = [r for r in nz if abs(r['qu'] - r['qd']) < 1e-9]
print('balanced endings %d (settled %+.4f) | unbalanced %d (settled %+.4f)'
      % (len(bal), sum(r['settled'] for r in bal), len(nz) - len(bal),
         sum(r['settled'] for r in nz if r not in bal)))
# the first leg of every window: was it ever matched?
first = {}
for k, x in enumerate(K):
    first.setdefault(x['slug'], k)
fm = sum(1 for k in first.values() if RF.get(k, 0.0) < K[k]['q'] - 1e-9)
fv = sum(V.get(k, 0.0) for k in first.values())
print('first fills %d: at least partly matched %d | value of first fills %+.4f | avg first price %.3f'
      % (len(first), fm, fv, st.mean(K[k]['p'] for k in first.values())))
# pair economics of matched contracts
pairs = []
by = collections.defaultdict(list)
for k, x in enumerate(K):
    by[x['slug']].append(k)
for slug, ks in by.items():
    Q = {'UP': [], 'DOWN': []}
    for k in ks:
        x = K[k]; o = 'DOWN' if x['side'] == 'UP' else 'UP'; q = x['q']
        while q > 1e-9 and Q[o]:
            j, rem = Q[o][0]; take = min(q, rem)
            pairs.append((take, K[j]['p'] + x['p'], x['t'] - K[j]['t']))
            Q[o][0][1] -= take; q -= take
            if Q[o][0][1] <= 1e-9:
                Q[o].pop(0)
        if q > 1e-9:
            Q[x['side']].append([k, q])
pq = sum(p[0] for p in pairs)
print('matched contracts %.2f | avg pair cost %.4f | margin %+.4f | pairs >= 1.00: %.2f contracts (margin %+.4f)'
      % (pq, sum(p[0] * p[1] for p in pairs) / pq, sum(p[0] * (1 - p[1]) for p in pairs),
         sum(p[0] for p in pairs if p[1] >= 1 - 1e-9), sum(p[0] * (1 - p[1]) for p in pairs if p[1] >= 1 - 1e-9)))
