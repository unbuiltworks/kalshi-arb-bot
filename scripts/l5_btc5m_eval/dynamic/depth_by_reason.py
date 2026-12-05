"""Which placements fill far below (or above) the touch, why they were placed, and what they settled at.
Joins every placed order (steps.csv.gz) with its fills and the step reason (`why`) and our fill kind
(fills131.pkl: completion / extension / opening), current build. Dollars are settled leg value
(won - price) x filled qty; +60 s markout per contract; window-clustered bootstrap CI on settled $/ct.
usage: L5_OPENING_STUDY_DIR=... python3 depth_by_reason.py fills131.pkl [CURRENT|ALL|EARLY|CUR_H1|CUR_H2]"""
import os, sys, csv, gzip, json, pickle, random, collections
D = os.environ['L5_OPENING_STUDY_DIR']
F = {x['oid']: x for x in pickle.load(open(sys.argv[1], 'rb'))}
W = {r['id_slug']: r for r in csv.DictReader(open(D + '/windows.csv'))}
f = lambda v: float(v) if v not in ('', None, 'None') else None
rows = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D + '/steps.csv.gz', 'rt')):
    k = r['slug'][-16:]; c = k >= '2026-12-04-1405z'
    sel = sys.argv[2] if len(sys.argv) > 2 else 'CURRENT'
    if (sel == 'ALL' or (sel == 'CURRENT' and c) or (sel == 'EARLY' and not c)
            or (sel == 'CUR_H1' and c and k < '2026-12-05-0000z') or (sel == 'CUR_H2' and k >= '2026-12-05-0000z')):
        rows[r['slug']].append(r)
recs = []
for slug, st in rows.items():
    st.sort(key=lambda r: int(r['step']))
    up_won = W[slug]['out_up_won'] == 'True'
    filled = collections.defaultdict(lambda: [0.0, 0.0])
    for r in st:
        for s, q, p, oid in json.loads(r['fills'] or '[]'):
            filled[oid][0] += float(q); filled[oid][1] += float(q) * float(p)
    for r in st:
        bid, ask = f(r['bid']), f(r['ask'])
        if bid is None or ask is None: continue
        for x in json.loads(r['placed'] or '[]'):
            if len(x) < 4: continue
            s, px, q, oid = x[0], float(x[1]), float(x[2]), x[3]
            sb = bid if s == 'UP' else 1 - ask
            d = round((sb - px) * 100)
            band = 'cross/inside' if d < 0 else ('touch' if d == 0 else ('1-3 below' if d <= 3 else ('4-9 below' if d <= 9 else '>=10 below')))
            fq, fc = filled.get(oid, (0.0, 0.0))
            fx = F.get(oid)
            kind = '' if not fx else ('completion' if fx['cmp'] else ('opening' if fx['opening_order'] else ('extension' if fx['ext'] else 'neutral')))
            won = up_won if s == 'UP' else not up_won
            recs.append(dict(slug=slug, band=band, why=r['why'], kind=kind, q=q, fq=fq,
                             val=fq * (1.0 if won else 0.0) - fc, t=f(r['t'])))
def boot(rs, n=2000):
    g = collections.defaultdict(list)
    for r in rs: g[r['slug']].append(r)
    ks = list(g); rng = random.Random(3); out = []
    for _ in range(n):
        s = [r for k in (rng.choice(ks) for _ in ks) for r in g[k]]
        q = sum(r['fq'] for r in s)
        if q: out.append(sum(r['val'] for r in s) / q)
    out.sort(); return out[int(.025 * len(out))], out[int(.975 * len(out))]
for key in ('band', ('band', 'why'), ('band', 'kind')):
    print('== by', key)
    g = collections.defaultdict(list)
    for r in recs:
        g[r[key] if isinstance(key, str) else tuple(r[k] for k in key)].append(r)
    for k, rs in sorted(g.items(), key=lambda kv: -sum(r['fq'] for r in kv[1])):
        fq = sum(r['fq'] for r in rs)
        if fq < 0.3: continue
        lo, hi = boot([r for r in rs if r['fq'] > 0])
        print('  %-50s placed %4d filled %4d (%5.2f ct, %3.0f%%) | settled $%+.3f = %+5.1fc/ct [%+5.1f,%+5.1f] | windows %d'
              % (str(k)[:50], len(rs), sum(1 for r in rs if r['fq'] > 0), fq, 100 * fq / sum(r['q'] for r in rs),
                 sum(r['val'] for r in rs), 100 * sum(r['val'] for r in rs) / fq, 100 * lo, 100 * hi,
                 len({r['slug'] for r in rs if r['fq'] > 0})))
