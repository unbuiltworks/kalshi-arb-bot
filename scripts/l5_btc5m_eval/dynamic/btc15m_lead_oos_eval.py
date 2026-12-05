"""Pre-registered OOS evaluation of H1 (reports/evidence/dynamic_execution_20261205/btc15m_lead/PREREGISTRATION.md).
Runs btc15m_lead.py unchanged (runpy) and reads its `out` rows. Fixed choices are taken as-is from that script:
10 s lookback (x15_10), 1c threshold, BTC5m-not-yet-moved filter (d_mid > -1c).

H1: among fills with d_mid > -1c, settled value per contract (q-weighted mean of won - price) is lower for
x15_10 <= -1c ("against") than for x15_10 > -1c ("not against").
diff = not_against - against (positive = H1 direction).
PASS needs: diff >= 5c/ct, window-bootstrap 90% CI of diff excludes 0 (2,000 window-cluster resamples),
and diff > 0 on each OOS day separately.
usage: L5_OPENING_STUDY_DIR=... python3 btc15m_lead_oos_eval.py fills131.pkl btc15m_touch_oos.csv.gz"""
import os, sys, io, runpy, random, contextlib, collections
HERE = os.path.dirname(os.path.abspath(__file__))
argv = list(sys.argv)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    sys.argv = [os.path.join(HERE, 'btc15m_lead.py')] + argv[1:3]
    G = runpy.run_path(os.path.join(HERE, 'btc15m_lead.py'))
out = G['out']
st = lambda r: r['won'] - r['p']
H = [r for r in out if r['d_mid'] > -.01 and r['x15_10'] is not None]
for r in H: r['cls'] = 'against' if r['x15_10'] <= -.01 else 'not_against'

def wmean(rs):
    q = sum(r['q'] for r in rs)
    return sum(st(r) * r['q'] for r in rs) / q if q else None

def stats(rs):
    a = wmean([r for r in rs if r['cls'] == 'against']); n = wmean([r for r in rs if r['cls'] == 'not_against'])
    return a, n, (None if a is None or n is None else n - a)

def boot(rs, n=2000, seed=5):
    g = collections.defaultdict(list)
    for r in rs: g[r['slug']].append(r)
    ks = sorted(g); rng = random.Random(seed); A, N, D = [], [], []
    for _ in range(n):
        s = [r for k in (rng.choice(ks) for _ in ks) for r in g[k]]
        a, b, d = stats(s)
        if a is not None: A.append(a)
        if b is not None: N.append(b)
        if d is not None: D.append(d)
    ci = lambda v: (sorted(v)[int(.05 * len(v))], sorted(v)[int(.95 * len(v))]) if v else (float('nan'),) * 2
    return ci(A), ci(N), ci(D), len(D)

def desc(rs, lab):
    a, n, d = stats(rs)
    ca, cn, cd, nd = boot(rs)
    cnt = lambda c: (sum(1 for r in rs if r['cls'] == c), len({r['slug'] for r in rs if r['cls'] == c}),
                     sum(r['q'] for r in rs if r['cls'] == c))
    print('== %s: %d fills, %d windows' % (lab, len(rs), len({r['slug'] for r in rs})))
    for c, v, ci in (('against', a, ca), ('not_against', n, cn)):
        k = cnt(c)
        print('  %-12s n %4d w %3d q %6.2f | settled %+6.1fc  90%% CI [%+6.1f, %+6.1f]'
              % (c, k[0], k[1], k[2], 100 * v, 100 * ci[0], 100 * ci[1]) if v is not None else '  %-12s none' % c)
    if d is not None:
        print('  diff (not_against - against) %+6.1fc  90%% CI [%+6.1f, %+6.1f]  (%d valid resamples)'
              % (100 * d, 100 * cd[0], 100 * cd[1], nd))
    return d, cd

print('BTC5m fills in tape (all, before H1 filter): %d fills, %d windows' % (len(out), len({r['slug'] for r in out})))
for day in sorted({r['day'] for r in out}):
    o = [r for r in out if r['day'] == day]
    print('  day %s: %d fills, %d windows, slugs %s .. %s' % (day, len(o), len({r['slug'] for r in o}),
          min(r['slug'] for r in o)[-16:], max(r['slug'] for r in o)[-16:]))
print()
d, cd = desc(H, 'H1 pooled OOS (d_mid > -1c, x15_10 defined)')
days = {}
for day in sorted({r['day'] for r in H}):
    print()
    days[day] = desc([r for r in H if r['day'] == day], 'H1 day %s' % day)[0]
print()
c1 = d is not None and d >= .05
c2 = d is not None and (cd[0] > 0 or cd[1] < 0)
c3 = len(days) == 2 and all(v is not None and v > 0 for v in days.values())
print('PASS RULE  diff >= 5c: %s (%+.1fc) | 90%% CI excludes 0: %s [%+.1f, %+.1f] | same sign (H1 direction) both days: %s (%s)'
      % (c1, 100 * d, c2, 100 * cd[0], 100 * cd[1], c3, ', '.join('%s %+.1fc' % (k, 100 * v) for k, v in days.items())))
print('RESULT: %s' % ('PASS' if c1 and c2 and c3 else 'FAIL'))
