"""Marginal value (FIFO) of the EXTENDING fills that survive the frozen guard + lock-and-grow replay,
by state at the fill, current build vs all. Same accounting as tables.py, on the kept fills.
usage: python3 blocker_tables.py fills131.pkl"""
import os, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.argv = sys.argv[:2]; os.environ.setdefault('SEEDS', '1')
import evaluate as E, replay as R, attrib as A, marginal as M
rule = E.RULES['no_avg_down_rx']
K = []
for slug, fl in sorted(E.W.items()):
    R.run(fl, rule=rule, lock_m=0.01)
    inv = {'UP': 0.0, 'DOWN': 0.0}; n_ext = {'UP': 0, 'DOWN': 0}
    for i, q in R.KEPT:
        x = dict(fl[i], q=q); s = x['side']; o = 'DOWN' if s == 'UP' else 'UP'
        x['heavy_before'] = inv[s] - inv[o]
        x['ext_q'] = max(0.0, q - max(0.0, inv[o] - inv[s]))
        x['n_ext_before'] = n_ext[s]
        if x['ext_q'] > 1e-9: n_ext[s] += 1
        inv[s] += q; x['cur'] = E.split(slug) != 'EARLY'
        K.append(x)
V = M.values(K)
for x in K: x['path'] = A.path(x)
def tab(name, key):
    D = collections.defaultdict(collections.Counter)
    for k, x in enumerate(K):
        if x['ext_q'] <= 1e-9: continue
        g = key(x)
        if g is None: continue
        for scope in ('ALL', 'CUR') if x['cur'] else ('ALL',):
            d = D[(g, scope)]; d['n'] += 1; d['q'] += x['q']; d['v'] += V.get(k, 0)
    print('== extending fills by', name)
    for g in sorted({g for g, _ in D}, key=str):
        c, a = D[(g, 'CUR')], D[(g, 'ALL')]
        print('  %-34s CURRENT n%4d q%6.2f value %+.4f /ct %+.4f | ALL n%4d value %+.4f /ct %+.4f'
              % (str(g)[:34], c['n'], c['q'], c['v'], c['v'] / c['q'] if c['q'] else 0, a['n'], a['v'], a['v'] / a['q'] if a['q'] else 0))
tab('path', lambda x: x['path'])
tab('size_why', lambda x: x['size_why'])
tab('price bucket', lambda x: '%.1f-%.1f' % (min(int(x['p'] * 5), 4) / 5, min(int(x['p'] * 5), 4) / 5 + .2))
tab('minute of window', lambda x: min(int(x['t'] // 60), 4))
tab('before: flat / light / heavy', lambda x: 'flat' if abs(x['heavy_before']) < 1e-9 else ('heavy (adds to excess)' if x['heavy_before'] > 0 else 'light (overshoots)'))
tab('n extending fills already on side', lambda x: min(x['n_ext_before'], 4))
tab('path x minute', lambda x: (x['path'], min(int(x['t'] // 60), 4)))
