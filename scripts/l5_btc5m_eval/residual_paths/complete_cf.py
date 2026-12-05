"""Is the remaining residual a MISSED completion or an IMPOSSIBLE one?
Under the frozen guard + lock-and-grow replay, walk every STEP's book (steps.csv.gz) with the replayed
inventory and ask, causally (only what was known at that step):
  * how often the deficit side could have been bought as a TAKER at heavy-avg + ask + fee <= X;
  * what a taker-completion policy T(X) would have settled: at the first step where the pair cost
    (heavy average + deficit ask + taker fee 0.095*p*(1-p)) is <= X, buy min(deficit, displayed depth)
    and continue the replay (later original completions are truncated by the replay).
Also reports, at the moment the window's last imbalance was formed, the heavy side's mid against how often
the heavy side won (is the residual adversely selected AFTER we can observe it, or only at the fill?).
usage: L5_OPENING_STUDY_DIR=... python3 complete_cf.py fills131.pkl [CURRENT|ALL]"""
import os, sys, csv, gzip, collections, statistics as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sel = sys.argv[2] if len(sys.argv) > 2 else 'CURRENT'
sys.argv = sys.argv[:2]
os.environ.setdefault('SEEDS', '1')
import evaluate as E, replay as R
D = os.environ['L5_OPENING_STUDY_DIR']
f = lambda v: float(v) if v not in ('', None, 'None') else None
STEPS = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D + '/steps.csv.gz', 'rt')):
    if r['why'] != 'SYNTHETIC_VENUE_FINAL' and f(r['t']) is not None and f(r['bid']) is not None and f(r['ask']) is not None:
        STEPS[r['slug']].append(r)
for k in STEPS: STEPS[k].sort(key=lambda r: f(r['t']))
rule = E.RULES['no_avg_down_rx']
COEF = 0.095
def fee(p): return COEF * p * (1 - p)
def book(r, side):
    """taker ask and depth for buying `side`"""
    if side == 'UP': return f(r['ask']), f(r['ask_shares']) or 0.0
    return round(1 - f(r['bid']), 6), f(r['bid_shares']) or 0.0
def mid(r, side):
    m = (f(r['bid']) + f(r['ask'])) / 2
    return m if side == 'UP' else 1 - m
def inv_at(fl, t):
    inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
    for i, q in R.KEPT:
        x = fl[i]
        if x['t'] <= t + 1e-9: inv[x['side']][0] += q; inv[x['side']][1] += q * x['p']
    return inv
def policy(fl, steps, X, tmin=0.0, maker_ok=False):
    """taker completion policy, causal; returns the augmented fill list"""
    R.run(fl, rule=rule, lock_m=0.01)
    extra = []
    for r in steps:
        t = f(r['t'])
        if t < tmin: continue
        inv = inv_at(fl, t)
        for e in extra:
            inv[e['side']][0] += e['q']; inv[e['side']][1] += e['q'] * e['p']
        h = 'UP' if inv['UP'][0] > inv['DOWN'][0] else 'DOWN'; d = 'DOWN' if h == 'UP' else 'UP'
        dq = round(inv[h][0] - inv[d][0], 2)
        if dq < 0.01: continue
        a, dep = book(r, d)
        if a is None or a <= 0 or a >= 1: continue
        ha = inv[h][1] / inv[h][0]
        if ha + a + fee(a) <= X + 1e-9:
            q = min(dq, round(dep, 2))
            if q >= 0.01:
                extra.append(dict(slug=fl[0]['slug'], t=t + 0.001, side=d, q=q, p=a + fee(a), cmp=False, imb_before=0.0, step_why='TAKER_CF', won=None))
    if not extra: return fl
    return sorted(fl + extra, key=lambda x: x['t'])
rows = collections.defaultdict(list)
cal = []
feas = collections.Counter()
for slug, fl in sorted(E.W.items()):
    if sel == 'CURRENT' and E.split(slug) == 'EARLY': continue
    up = E.UPW[slug]; steps = STEPS.get(slug, [])
    inv, kept, _, _ = R.run(fl, rule=rule, lock_m=0.01)
    base = R.settle(inv, up)
    rows['BASE'].append(base)
    # feasibility of the FINAL residual after the heavy side's last fill
    h = 'UP' if inv['UP'][0] > inv['DOWN'][0] else 'DOWN'; d = 'DOWN' if h == 'UP' else 'UP'
    dq = inv[h][0] - inv[d][0]
    if dq > 1e-9:
        feas['unbal'] += 1
        lastf = max(fl[i]['t'] for i, q in R.KEPT)
        ha = inv[h][1] / inv[h][0]
        best = min([book(r, d)[0] + fee(book(r, d)[0]) + ha for r in steps if f(r['t']) > lastf] or [9])
        for X in (0.96, 1.00, 1.04):
            if best <= X: feas['le%.2f' % X] += 1
        after = [r for r in steps if f(r['t']) > lastf]
        if after:
            cal.append((mid(after[0], h), (h == 'UP') == up, dq, ha, f(after[0]['t'])))
    for X in (0.90, 0.94, 0.96, 0.98, 1.00, 1.02):
        fl2 = policy(fl, steps, X)
        i2, _, _, _ = R.run(fl2, rule=lambda s, x: x.get('step_why') == 'TAKER_CF' or rule(s, x), lock_m=0.01)
        rows['T%.2f' % X].append(R.settle(i2, up))
    for tm in (180, 240):
        fl2 = policy(fl, steps, 1.00, tmin=tm)
        i2, _, _, _ = R.run(fl2, rule=lambda s, x: x.get('step_why') == 'TAKER_CF' or rule(s, x), lock_m=0.01)
        rows['T1.00@%d' % tm].append(R.settle(i2, up))
n = len(rows['BASE'])
print('== %s: %d windows, guard + lock-and-grow replay settled %+.4f' % (sel, n, sum(rows['BASE'])))
print('unbalanced endings %d | a taker completion existed after the last fill at pair <=0.96: %d, <=1.00: %d, <=1.04: %d'
      % (feas['unbal'], feas['le0.96'], feas['le1.00'], feas['le1.04']))
if cal:
    print('heavy side at the first step after its last fill: mean mid %.3f, won %.0f%% (n %d, excess %.2f ct, heavy avg %.3f, t %.0fs)'
          % (st.mean(c[0] for c in cal), 100 * st.mean(c[1] for c in cal), len(cal), sum(c[2] for c in cal),
             st.mean(c[3] for c in cal), st.mean(c[4] for c in cal)))
for k, v in rows.items():
    if k == 'BASE': continue
    dd = [a - b for a, b in zip(v, rows['BASE'])]
    print('%-10s settled %+.4f  delta %+.4f  windows changed %d (better %d, worse %d)'
          % (k, sum(v), sum(dd), sum(1 for z in dd if abs(z) > 1e-9), sum(1 for z in dd if z > 1e-9), sum(1 for z in dd if z < -1e-9)))
