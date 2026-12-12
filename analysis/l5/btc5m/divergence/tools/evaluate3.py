import pickle, sys, json, random, statistics, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim, sim2, grid as G, grid2 as G2
W = pickle.load(open(sys.argv[1], 'rb')); phase = sys.argv[2]; lat = int(sys.argv[3]); qs = float(sys.argv[4])
keys = sorted(W); cut = int(len(keys) * 0.6)
idx = list(range(cut)) if phase == 'train' else list(range(cut, len(keys)))
def boot(v, B=1000, blk=12, seed=7):
    bl = [v[i:i + blk] for i in range(0, len(v), blk)]; rnd = random.Random(seed); m = []
    for _ in range(B):
        s = [x for _ in bl for x in rnd.choice(bl)]; m.append(sum(s) / len(s))
    m.sort(); return m[25], m[975]
A = G.grid()['t30_alt_L70_hold']
base = [sim.run(W[keys[i]], A, i, lat=lat, qshare=qs)['net'] for i in idx]
if phase == 'train':
    pols = dict(G2.GRID3)
else:
    sel = json.load(open(sys.argv[5]))
    pols = {n: G2.GRID2[n] for n in sel['selected2']}
    pols.update({n: G2.GRID3[n] for n in sel['selected3']})
hdr = ('| policy | mean $/w [95% CI] | minus A [95% CI] | total | both legs filled | open combined med | avg combined acq cost med | '
       'excursion med | reversals/w | add fills/w | cycles/w | unmatched-at-expiry w / loss $ | floor>0 at expiry | floor min med | losing w | worst |')
print(hdr); print('|' + '---|' * 16)
lo, hi = boot(base)
print('| A t30_alt_L70_hold (single-sided) | %+.3f [%+.3f, %+.3f] | 0 | %+.1f | n/a |  |  |  |  |  |  |  |  |  | %d | %.2f |' % (
    sum(base) / len(base), lo, hi, sum(base), sum(x < 0 for x in base), min(base)))
rows = []; strat = {}
for n, p in pols.items():
    rs = [sim2.run(W[keys[i]], p, i, lat=lat, qshare=qs) for i in idx]
    net = [r['net'] for r in rs]; lo, hi = boot(net); N = len(rs)
    d = [a - b for a, b in zip(net, base)]; dlo, dhi = boot(d)
    oc = [r['open_combined'] for r in rs if r.get('open_combined') is not None]
    pc = [r['pair_cost'] for r in rs if 'pair_cost' in r]
    un = [r for r in rs if abs(r['qU'] - r['qD']) > 1e-6]
    rows.append(dict(name=n, mean=sum(net) / N))
    print('| %s | %+.3f [%+.3f, %+.3f] | %+.3f [%+.3f, %+.3f] | %+.1f | %d/%d | %s | %s | %.2f | %.2f | %.2f | %.2f | %d / %.1f | %d | %.2f | %d | %.2f |' % (
        n, sum(net) / N, lo, hi, sum(d) / N, dlo, dhi, sum(net), sum(r['both_open'] for r in rs), N,
        '%.3f' % statistics.median(oc) if oc else '-', '%.3f' % statistics.median(pc) if pc else '-',
        statistics.median(r['excursion'] for r in rs), sum(r['reversals'] for r in rs) / N,
        sum(r['add_fills'] for r in rs) / N, sum(r['cycles'] for r in rs) / N,
        len(un), sum(r['net'] for r in un if r['net'] < 0), sum(r['floor_end'] > 1e-9 for r in rs),
        statistics.median(r['floor_min'] for r in rs), sum(x < -1e-9 for x in net), min(net)))
    if phase != 'train':
        b = {}
        for r in rs:
            s0 = r.get('split0')
            if s0 is None: continue
            m = max(s0, 1 - s0)
            k = '50-55' if m < .55 else '55-60' if m < .6 else '60-70' if m < .7 else '70-80' if m < .8 else '80+'
            b.setdefault(k, []).append(r['net'])
        strat[n] = {k: (len(v), sum(v) / len(v)) for k, v in sorted(b.items())}
json.dump(rows, open('res3_%s_lat%d_qs%s.json' % (phase, lat, qs), 'w'))
if strat:
    print('\nBy opening price split (favourite share at t_open): n, mean $/w')
    print('| policy | 50/50-55/45 | 55/45-60/40 | 60/40-70/30 | 70/30-80/20 | >80/20 |'); print('|---|---|---|---|---|---|')
    for n, b in strat.items():
        print('| %s | %s |' % (n, ' | '.join('%d, %+.3f' % b[k] if k in b else '-' for k in ('50-55', '55-60', '60-70', '70-80', '80+'))))
