"""Conditional fill probability and post-fill value of our PLACED maker orders, by depth below the side's
bid at placement, from the live STEP log (steps.csv.gz: placed [side, price, qty, id], fills [side, qty,
price, id], UP bid/ask). Answers: does quoting below the touch buy a genuine discount, or only fill when
the price runs through? Per placed order: filled (any later fill with its id in the window), the side
mid 60 s after the fill (from the step books), and the settled outcome.
usage: L5_OPENING_STUDY_DIR=... python3 fill_by_depth.py"""
import os, csv, gzip, json, collections, bisect
D = os.environ['L5_OPENING_STUDY_DIR']
f = lambda v: float(v) if v not in ('', None, 'None') else None
W = {r['id_slug']: r for r in csv.DictReader(open(D + '/windows.csv'))}
S = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D + '/steps.csv.gz', 'rt')):
    if r['why'] != 'SYNTHETIC_VENUE_FINAL': S[r['slug']].append(r)
agg = collections.defaultdict(collections.Counter)
for slug, rows in S.items():
    rows.sort(key=lambda r: f(r['t']) or 0)
    up_won = W[slug]['out_up_won'] == 'True'
    cur = slug[-16:] >= '2026-12-04-1405z'
    T = [f(r['t']) for r in rows]
    M = [None if f(r['bid']) is None or f(r['ask']) is None else (f(r['bid']) + f(r['ask'])) / 2 for r in rows]
    def mid_at(t, side):
        i = bisect.bisect_right(T, t) - 1
        while i >= 0 and M[i] is None: i -= 1
        if i < 0: return None
        return M[i] if side == 'UP' else 1 - M[i]
    filled = {}
    for r in rows:
        for s, q, p, oid in json.loads(r['fills'] or '[]'):
            filled.setdefault(oid, [0.0, 0.0, f(r['t'])]); filled[oid][0] += float(q); filled[oid][1] += float(q) * float(p)
    for r in rows:
        bid, ask, t = f(r['bid']), f(r['ask']), f(r['t'])
        if bid is None or ask is None: continue
        for x in json.loads(r['placed'] or '[]'):
            if len(x) < 4: continue
            s, px, q, oid = x[0], float(x[1]), float(x[2]), x[3]
            sb = bid if s == 'UP' else round(1 - ask, 6)
            sa = ask if s == 'UP' else round(1 - bid, 6)
            d = round((sb - px) * 100)
            lab = 'above bid (inside/cross)' if d < 0 else ('at bid' if d == 0 else ('1c below' if d == 1 else ('2-3c below' if d <= 3 else ('4-9c below' if d <= 9 else '>=10c below'))))
            tb = 'min0-1' if t < 120 else ('min2' if t < 180 else 'min3-4')
            won = up_won if s == 'UP' else not up_won
            for key in ((cur, lab, 'all'), (cur, lab, tb)):
                a = agg[key]; a['n'] += 1; a['q'] += q
                if oid in filled:
                    fq, fc, ft = filled[oid]; fp = fc / fq
                    a['nf'] += 1; a['fq'] += fq
                    m = mid_at(ft + 60, s)
                    if m is not None: a['m60'] += fq * (m - fp); a['m60q'] += fq
                    a['leg'] += fq * ((1.0 if won else 0.0) - fp)
                    a['disc'] += fq * (((sb + sa) / 2) - fp)
for cur in (True, False):
    print('##', 'CURRENT BUILD' if cur else 'EARLY BUILD')
    for tb in ('all', 'min0-1', 'min2', 'min3-4'):
        for lab in ('above bid (inside/cross)', 'at bid', '1c below', '2-3c below', '4-9c below', '>=10c below'):
            a = agg.get((cur, lab, tb))
            if not a or a['n'] < 5: continue
            print('  %-7s %-25s placed %5d (%6.2f ct) filled %4d = %5.1f%% | discount vs mid at placement %+5.1fc | +60s markout %+5.1fc | settled %+6.1fc /ct'
                  % (tb, lab, a['n'], a['q'], a['nf'], 100 * a['nf'] / a['n'], 100 * a['disc'] / a['fq'] if a['fq'] else 0,
                     100 * a['m60'] / a['m60q'] if a['m60q'] else 0, 100 * a['leg'] / a['fq'] if a['fq'] else 0))
