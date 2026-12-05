"""Event-conditioned adverse selection of our BTC5m maker fills: does the UNDERLYING (the venue's BTC index,
through the controller's p_up) move before the book, and does that predict which fills are bad?
Separates book-only moves (temporary dislocation) from index-confirmed moves (genuine probability change).

For every venue-confirmed fill (fills131.pkl), from the step log (steps.csv.gz, ~5-7 s apart):
  at placement and at the last step BEFORE the fill: side mid (from the UP book) and side p (p_up or 1-p_up);
  d_mid   = side mid change while resting      (book move)
  d_idx   = side p change while resting        (index move)
  lean    = side p - side mid at the last step before the fill (index says the side is worth more (+) / less (-)
            than the book is quoting)
Outcomes per contract: +60 s markout (mid after fill - price) and settled value (won - price).
Window-clustered bootstrap CIs. Time split (date) for any rule.
usage: L5_OPENING_STUDY_DIR=... python3 event_conditioned.py fills131.pkl [CURRENT|ALL]"""
import os, sys, csv, gzip, pickle, bisect, random, collections
D = os.environ['L5_OPENING_STUDY_DIR']
sel = sys.argv[2] if len(sys.argv) > 2 else 'CURRENT'
cur = lambda s: s[-16:] >= '2026-12-04-1405z'
f = lambda v: float(v) if v not in ('', None, 'None') else None
S = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D + '/steps.csv.gz', 'rt')):
    if r['why'] == 'SYNTHETIC_VENUE_FINAL': continue
    if f(r['t']) is not None: S[r['slug']].append((f(r['t']), f(r['bid']), f(r['ask']), f(r['p_up'])))
for k in S: S[k].sort(key=lambda x: x[0] or 0)
F = [x for x in pickle.load(open(sys.argv[1], 'rb')) if sel == 'ALL' or cur(x['slug'])]

def at(slug, t, side, strict=True):
    """(mid, p) for side at the last step at or before t (strictly before if strict)."""
    st = S[slug]; T = [x[0] for x in st]
    i = (bisect.bisect_left(T, t) if strict else bisect.bisect_right(T, t)) - 1
    mid = p = None
    j = i
    while j >= 0 and mid is None:
        if st[j][1] is not None and st[j][2] is not None: mid = (st[j][1] + st[j][2]) / 2
        j -= 1
    j = i
    while j >= 0 and p is None:
        p = st[j][3]; j -= 1
    if side == 'DOWN':
        mid = None if mid is None else 1 - mid
        p = None if p is None else 1 - p
    return mid, p

rows = []
for x in F:
    s = x['side']
    if x.get('t_place') is None or x.get('t') is None: continue
    m0, p0 = at(x['slug'], x['t_place'], s, strict=False)
    m1, p1 = at(x['slug'], x['t'], s, strict=True)
    if None in (m0, p0, m1, p1): continue
    rows.append(dict(slug=x['slug'], q=x['q'], p=x['p'], won=1.0 if x['won'] else 0.0,
                     m60=None if x['m60'] is None else x['m60'] - x['p'], t=x['t'],
                     d_mid=m1 - m0, d_idx=p1 - p0, lean=p1 - m1, lean0=p0 - m0,
                     kind='completion' if x['cmp'] else ('extension' if x['ext'] else 'neutral'),
                     day=x['slug'][-16:-6]))

def boot(rs, val, n=2000):
    g = collections.defaultdict(list)
    for r in rs: g[r['slug']].append(r)
    ks = list(g); rng = random.Random(5); out = []
    for _ in range(n):
        s = [r for k in (rng.choice(ks) for _ in ks) for r in g[k]]
        q = sum(r['q'] for r in s if val(r) is not None)
        if q: out.append(sum(val(r) * r['q'] for r in s if val(r) is not None) / q)
    out.sort(); return (out[int(.025 * len(out))], out[int(.975 * len(out))]) if out else (float('nan'),) * 2

def line(lab, rs):
    rs = [r for r in rs]
    if sum(r['q'] for r in rs) < 0.3 or len({r['slug'] for r in rs}) < 5: return
    def m(v):
        z = [(v(r), r['q']) for r in rs if v(r) is not None]; q = sum(w for _, w in z)
        return sum(a * w for a, w in z) / q if q else float('nan')
    mk = lambda r: r['m60']; st = lambda r: r['won'] - r['p']
    lo, hi = boot(rs, mk); slo, shi = boot(rs, st)
    print('  %-44s n %4d w %3d q %6.2f | +60s %+5.1fc [%+5.1f,%+5.1f] | settled %+6.1fc [%+6.1f,%+6.1f] | $%+.3f'
          % (lab[:44], len(rs), len({r['slug'] for r in rs}), sum(r['q'] for r in rs), 100 * m(mk), 100 * lo, 100 * hi,
             100 * m(st), 100 * slo, 100 * shi, sum(r['q'] * (r['won'] - r['p']) for r in rs)))

print('== %s: %d fills with index and book at placement and before the fill' % (sel, len(rows)))
line('all', rows)
print('-- lean before the fill (side p - side mid): index says the side is worth ... than the book')
for lab, a, b in (('much less (< -5c)', -9, -.05), ('less (-5..-2c)', -.05, -.02), ('about equal (+-2c)', -.02, .02),
                  ('more (+2..+5c)', .02, .05), ('much more (> +5c)', .05, 9)):
    line(lab, [r for r in rows if a <= r['lean'] < b])
print('-- what moved while the order rested (side terms; 1c threshold)')
def q(r):
    bm = 'book down' if r['d_mid'] < -.01 else ('book up' if r['d_mid'] > .01 else 'book flat')
    im = 'index down' if r['d_idx'] < -.01 else ('index up' if r['d_idx'] > .01 else 'index flat')
    return bm + ' / ' + im
g = collections.defaultdict(list)
for r in rows: g[q(r)].append(r)
for k in sorted(g): line(k, g[k])
print('-- book fell while resting: index-confirmed (genuine) vs book-only (dislocation)')
line('book down >=1c, index down >=1c (genuine)', [r for r in rows if r['d_mid'] <= -.01 and r['d_idx'] <= -.01])
line('book down >=1c, index flat/up (dislocation)', [r for r in rows if r['d_mid'] <= -.01 and r['d_idx'] > -.01])
print('-- by kind x lean sign (lean < -2c vs >= -2c)')
for k in ('extension', 'completion'):
    line(k + ', lean < -2c', [r for r in rows if r['kind'] == k and r['lean'] < -.02])
    line(k + ', lean >= -2c', [r for r in rows if r['kind'] == k and r['lean'] >= -.02])
print('-- by day, lean < -2c vs >= -2c (time split)')
for d in sorted({r['day'] for r in rows}):
    line(d + ' lean < -2c', [r for r in rows if r['day'] == d and r['lean'] < -.02])
    line(d + ' lean >= -2c', [r for r in rows if r['day'] == d and r['lean'] >= -.02])
