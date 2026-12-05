"""Edge of our live maker fills by state, the input a dynamic controller needs to rank actions.
For every venue-confirmed fill (fills131.pkl): markout of the side mid after the fill
(m_fill, m30, m60 minus price) and the settled leg value (won - price), per contract, by state at the fill.
Markouts are lower-variance than settlement (one outcome per window); both are reported. Window-clustered
bootstrap CIs (2,000 draws). Current build = windows from 2026-12-04 14:05Z.
usage: python3 edge_by_state.py fills131.pkl"""
import sys, pickle, random, collections, statistics as st
F = pickle.load(open(sys.argv[1], 'rb'))
cur = lambda x: x['slug'][-16:] >= '2026-12-04-1405z'
def kind(x):
    if x.get('step_why') == 'RECOVERY_MAKER': return 'recovery'
    if x['cmp']: return 'completion'
    if x['ext'] and x['opening_order']: return 'opening leg'
    if x['ext']: return 'extension'
    return 'neutral'
def boot(rows, f, n=2000):
    by = collections.defaultdict(list)
    for r in rows: by[r['slug']].append(r)
    ks = list(by); rng = random.Random(1); out = []
    for _ in range(n):
        s = [r for k in (rng.choice(ks) for _ in ks) for r in by[k]]
        q = sum(r['q'] for r in s)
        if q: out.append(sum(f(r) * r['q'] for r in s) / q)
    out.sort(); return out[int(.025 * len(out))], out[int(.975 * len(out))]
def row(lab, rs):
    q = sum(r['q'] for r in rs)
    if q < 0.3 or len({r['slug'] for r in rs}) < 5: return
    def m(f):
        z = [(f(r), r['q']) for r in rs if f(r) is not None]
        qq = sum(w for _, w in z); return sum(v * w for v, w in z) / qq if qq else float('nan')
    mf = lambda r: None if r['m_fill'] is None else r['m_fill'] - r['p']
    m30 = lambda r: None if r['m30'] is None else r['m30'] - r['p']
    m60 = lambda r: None if r['m60'] is None else r['m60'] - r['p']
    leg = lambda r: r['won'] - r['p']
    rs60 = [r for r in rs if r['m60'] is not None]
    lo, hi = boot(rs60, m60) if rs60 else (float('nan'),) * 2
    print('  %-34s n%4d w%3d q%6.2f | fill %+6.1fc  +30s %+6.1fc  +60s %+6.1fc [%+5.1f,%+5.1f] | settled %+6.1fc'
          % (lab[:34], len(rs), len({r['slug'] for r in rs}), q, 100 * m(mf), 100 * m(m30), 100 * m(m60), 100 * lo, 100 * hi, 100 * m(leg)))
def tab(title, key, rows):
    print('==', title)
    g = collections.defaultdict(list)
    for r in rows:
        k = key(r)
        if k is not None: g[k].append(r)
    for k in sorted(g, key=str): row(str(k), g[k])
for scope, rows in (('CURRENT BUILD', [x for x in F if cur(x)]), ('ALL', F)):
    print('##########', scope, len(rows), 'fills')
    tab('kind', kind, rows)
    tab('kind x minute', lambda x: (kind(x), min(int(x['t'] // 60), 4)), rows)
    tab('price paid below side mid at placement (c)', lambda x: None if x['m_place'] is None else
        (kind(x) if kind(x) in ('completion', 'recovery') else 'buy') + ' ' + ('<0 (above mid)' if x['m_place'] - x['p'] < -0.001 else ('0-1c' if x['m_place'] - x['p'] < 0.0101 else ('1-3c' if x['m_place'] - x['p'] < 0.0301 else '>3c'))), rows)
    tab('mid move while resting (m_pre - m_place)', lambda x: None if x['m_pre'] is None or x['m_place'] is None else
        (kind(x) if kind(x) in ('completion',) else 'buy') + ' ' + ('fell >=5c' if x['m_pre'] - x['m_place'] <= -0.05 else ('fell 1-5c' if x['m_pre'] - x['m_place'] < -0.01 else ('flat +-1c' if x['m_pre'] - x['m_place'] <= 0.01 else 'rose >1c'))), rows)
    tab('side price level at fill', lambda x: (('completion' if x['cmp'] else 'buy') + ' %.1f-%.1f' % (min(int(x['p'] * 5), 4) / 5, min(int(x['p'] * 5), 4) / 5 + .2)), rows)
