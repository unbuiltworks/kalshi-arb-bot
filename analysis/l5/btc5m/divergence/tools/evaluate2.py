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
pols = dict(G2.GRID2)
if phase != 'train':
    sel = json.load(open(sys.argv[5])); pols = {n: pols[n] for n in sel['selected2']}
rows = []
A = G.grid()['t30_alt_L70_hold']
base = [sim.run(W[keys[i]], A, i, lat=lat, qshare=qs)['net'] for i in idx]
print('| variant | mean $/w [95% CI] | minus A [95% CI] | total | both legs filled | open combined med | reversals/w | add fills/w | cycles/w | windows with floor>0 at expiry | floor min med | floor end mean | losing w | worst |')
print('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
lo, hi = boot(base)
print('| A t30_alt_L70_hold | %+.3f [%+.3f, %+.3f] | 0 | %+.1f | n/a | n/a | | | | | | | %d | %.2f |' % (sum(base) / len(base), lo, hi, sum(base), sum(x < 0 for x in base), min(base)))
for n, p in pols.items():
    rs = [sim2.run(W[keys[i]], p, i, lat=lat, qshare=qs) for i in idx]
    net = [r['net'] for r in rs]; lo, hi = boot(net)
    d = [a - b for a, b in zip(net, base)]; dlo, dhi = boot(d)
    oc = [r['open_combined'] for r in rs if r.get('open_combined') is not None]
    N = len(rs)
    rows.append(dict(name=n, mean=sum(net) / N))
    print('| %s | %+.3f [%+.3f, %+.3f] | %+.3f [%+.3f, %+.3f] | %+.1f | %d/%d | %s | %.2f | %.2f | %.2f | %d | %.2f | %+.3f | %d | %.2f |' % (
        n, sum(net) / N, lo, hi, sum(d) / N, dlo, dhi, sum(net), sum(r['both_open'] for r in rs), N,
        '%.3f' % statistics.median(oc) if oc else '-', sum(r['reversals'] for r in rs) / N,
        sum(r['add_fills'] for r in rs) / N, sum(r['cycles'] for r in rs) / N,
        sum(r['floor_end'] > 1e-9 for r in rs), statistics.median(r['floor_min'] for r in rs),
        sum(r['floor_end'] for r in rs) / N, sum(x < -1e-9 for x in net), min(net)))
json.dump(rows, open('res2_%s_lat%d_qs%s.json' % (phase, lat, qs), 'w'))
