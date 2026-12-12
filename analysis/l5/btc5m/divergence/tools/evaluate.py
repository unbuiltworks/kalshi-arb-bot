import pickle, sys, json, random, statistics
sys.path.insert(0, __import__('os').path.dirname(__file__))
import sim, grid as G
W = pickle.load(open(sys.argv[1], 'rb')); phase = sys.argv[2]; lat = int(sys.argv[3]); qs = float(sys.argv[4])
keys = sorted(W); cut = int(len(keys) * 0.6)
idx = list(range(cut)) if phase == 'train' else list(range(cut, len(keys)))

def boot(v, B=1000, blk=12, seed=7):
    bl = [v[i:i + blk] for i in range(0, len(v), blk)]
    rnd = random.Random(seed); m = []
    for _ in range(B):
        s = [x for _ in bl for x in rnd.choice(bl)]
        m.append(sum(s) / len(s))
    m.sort(); return m[25], m[975]

def evalpol(name, pol):
    rs = [sim.run(W[keys[i]], pol, i, lat=lat, qshare=qs) for i in idx]
    net = [r['net'] for r in rs]; lo, hi = boot(net)
    op = [r for r in rs if r['opened']]
    pcs = [r['pair_cost'] for r in rs if 'pair_cost' in r]
    un = [r for r in op if r.get('unmatched_qty', 0) > 1e-6]
    return dict(name=name, n=len(rs), mean=sum(net) / len(net), lo=lo, hi=hi, total=sum(net),
                opened=len(op), matched_w=len(pcs),
                pc_med=statistics.median(pcs) if pcs else None,
                pc90=sum(p < 0.90 for p in pcs), pc80=sum(p < 0.80 for p in pcs), pc70=sum(p < 0.70 for p in pcs), pc60=sum(p < 0.60 for p in pcs),
                matched_pnl=sum(r.get('matched_pnl', 0) for r in rs), residual_pnl=sum(r.get('residual_pnl', 0) for r in rs),
                fees=sum(r['fees'] for r in rs), unm_w=len(un), unm_loss=sum(r['net'] for r in un if r['net'] < 0),
                losing_w=sum(1 for x in net if x < -1e-9), worst=min(net))
pols = dict(G.grid())
if phase != 'train':
    sel = json.load(open(sys.argv[5]))['selected']
    pols = {sel: pols[sel]}
pols.update(G.COMPARE)
res = [evalpol(n, p) for n, p in pols.items()]
res.sort(key=lambda r: -r['mean'])
json.dump(res, open('res_%s_lat%d_qs%s.json' % (phase, lat, qs), 'w'), indent=1)
print('| policy | n | mean $/w [95% CI] | total | opened | matched w | med pair | <.90/<.80/<.70/<.60 | matched $ | residual $ | fees | unmatched w / loss $ | losing w | worst |')
print('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
for r in res:
    print('| %s | %d | %+.3f [%+.3f, %+.3f] | %+.1f | %d | %d | %s | %d/%d/%d/%d | %+.1f | %+.1f | %.2f | %d / %.1f | %d | %.2f |' % (
        r['name'], r['n'], r['mean'], r['lo'], r['hi'], r['total'], r['opened'], r['matched_w'],
        '%.3f' % r['pc_med'] if r['pc_med'] else '-', r['pc90'], r['pc80'], r['pc70'], r['pc60'],
        r['matched_pnl'], r['residual_pnl'], r['fees'], r['unm_w'], r['unm_loss'], r['losing_w'], r['worst']))
