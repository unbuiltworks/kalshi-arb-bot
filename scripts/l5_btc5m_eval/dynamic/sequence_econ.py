"""Multi-step acquisition economics from our own venue-confirmed fills (fills131.pkl), current build.

Every fill that ADDS to a side's excess opens a "lot". Later opposite-side fills complete lots FIFO.
For each lot we know, from what actually happened under the live completion policy (maker at the bid,
pair cap 0.96, recovery as configured):
  * whether, how much and how fast it was completed (no completion probability is assumed);
  * the completion legs' price, their fill-time edge (+60 s markout) and settled value;
  * the residual left unmatched and its settled value.
Sequence value per lot contract = its own settled value + the settled value of the completion
contracts matched to it. Window-clustered bootstrap CIs (2,000 draws).
Also: replenishment (a same-side fill within 30 s of a same-side fill) vs other excess-creating fills.
usage: python3 sequence_econ.py fills131.pkl [CURRENT|ALL]"""
import sys, pickle, random, collections
F = pickle.load(open(sys.argv[1], 'rb'))
sel = sys.argv[2] if len(sys.argv) > 2 else 'CURRENT'
cur = lambda s: s[-16:] >= '2026-12-04-1405z'
by = collections.defaultdict(list)
for x in F:
    if sel == 'CURRENT' and not cur(x['slug']):
        continue
    by[x['slug']].append(x)
lots = []         # one per excess-creating fill
comps = []        # completion slices: (lot index, qty, price, won, m60)
for slug, fl in by.items():
    fl.sort(key=lambda x: (x['t'], x['i']))
    Q = {'UP': [], 'DOWN': []}
    last = {}
    for x in fl:
        s = x['side']; o = 'DOWN' if s == 'UP' else 'UP'; q = x['q']
        won = 1.0 if x['won'] else 0.0
        while q > 1e-9 and Q[o]:
            L = Q[o][0]; take = min(q, L['open'])
            L['open'] -= take; L['mq'] += take; L['mt'] = x['t']
            L['cval'] += take * (won - x['p']); L['ccost'] += take * x['p']
            if x.get('m60') is not None:
                L['cm60'] += take * (x['m60'] - x['p']); L['cm60q'] += take
            q -= take
            if L['open'] <= 1e-9:
                Q[o].pop(0)
        if q > 1e-9:
            prev = last.get(s)
            L = dict(slug=slug, side=s, t=x['t'], p=x['p'], q=q, open=q, mq=0.0, mt=None, cval=0.0, ccost=0.0,
                     cm60=0.0, cm60q=0.0, won=won, m60=x.get('m60'), rec=x.get('step_why') == 'RECOVERY_MAKER',
                     first=not Q[s] and not any(l['slug'] == slug for l in lots[-50:] if l['slug'] == slug),
                     replen=prev is not None and x['t'] - prev <= 30.0)
            Q[s].append(L); lots.append(L)
        last[s] = x['t']

def boot(rows, num, den, n=2000):
    g = collections.defaultdict(list)
    for r in rows: g[r['slug']].append(r)
    ks = list(g); rng = random.Random(7); out = []
    for _ in range(n):
        s = [r for k in (rng.choice(ks) for _ in ks) for r in g[k]]
        d = sum(den(r) for r in s)
        if d: out.append(sum(num(r) for r in s) / d)
    out.sort(); return out[int(.025 * len(out))], out[int(.975 * len(out))]

def line(lab, rs):
    q = sum(r['q'] for r in rs)
    if q < 0.2 or len({r['slug'] for r in rs}) < 4:
        return
    mq = sum(r['mq'] for r in rs)
    pm = mq / q
    lo, hi = boot(rs, lambda r: r['mq'], lambda r: r['q'])
    own = lambda r: r['q'] * (r['won'] - r['p'])
    seq = lambda r: own(r) + r['cval']
    sv = sum(seq(r) for r in rs) / q
    slo, shi = boot(rs, seq, lambda r: r['q'])
    resid = sum((r['q'] - r['mq']) * (r['won'] - r['p']) for r in rs)
    c60q = sum(r['cm60q'] for r in rs)
    c60 = sum(r['cm60'] for r in rs) / c60q if c60q else float('nan')
    pc = (sum(r['p'] * r['mq'] for r in rs) + sum(r['ccost'] for r in rs)) / mq if mq else float('nan')
    ttm = [r['mt'] - r['t'] for r in rs if r['mt'] is not None]
    print('  %-26s lots %4d w %3d q %6.2f | completed %5.1f%% [%4.1f,%4.1f] median %4.0fs | pair %.3f | completion +60s edge %+5.1fc'
          ' | own leg %+5.1fc | SEQUENCE %+5.1fc [%+5.1f,%+5.1f] /ct | residual $%+.3f'
          % (lab[:26], len(rs), len({r['slug'] for r in rs}), q, 100 * pm, 100 * lo, 100 * hi,
             sorted(ttm)[len(ttm) // 2] if ttm else float('nan'), pc, 100 * c60,
             100 * sum(own(r) for r in rs) / q, 100 * sv, 100 * slo, 100 * shi, resid))

L = [l for l in lots if not l['rec']]
print('== %s: %d windows, %d excess-creating lots (recovery lots excluded: %d)' % (sel, len(by), len(L), len(lots) - len(L)))
print('-- all'); line('all lots', L)
print('-- by minute of the opening fill')
for m in range(5):
    line('minute %d' % m, [l for l in L if m * 60 <= l['t'] < (m + 1) * 60])
print('-- by price paid')
for a, b in ((0, .2), (.2, .4), (.4, .6), (.6, .8), (.8, 1.01)):
    line('price %.1f-%.1f' % (a, b), [l for l in L if a <= l['p'] < b])
print('-- by minute x price paid (cheap side < 0.4 / mid 0.4-0.6 / rich > 0.6)')
for m in range(5):
    for lab, f in (('cheap', lambda p: p < .4), ('mid', lambda p: .4 <= p <= .6), ('rich', lambda p: p > .6)):
        line('min %d %s' % (m, lab), [l for l in L if m * 60 <= l['t'] < (m + 1) * 60 and f(l['p'])])
print('-- replenishment: same-side fill within 30 s of a same-side fill, vs other excess-creating fills')
line('replenish (<=30s)', [l for l in L if l['replen']])
line('other', [l for l in L if not l['replen']])
print('-- recovery lots'); line('recovery', [l for l in lots if l['rec']])
