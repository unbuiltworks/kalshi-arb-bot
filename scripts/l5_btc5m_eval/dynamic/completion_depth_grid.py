"""Drop completion fills whose order rested >= k ticks below its side's bid at placement; compare with a
random control that drops the same filled quantity from shallower completion fills (same windows' pool,
2,000 draws). Grid fixed in advance: k = 5, 7, 10, 15. Value = settled leg value removed (won - price).
usage: L5_OPENING_STUDY_DIR=... python3 completion_depth_grid.py fills131.pkl [CURRENT|ALL|CUR_H1|CUR_H2|EARLY]"""
import os, sys, csv, gzip, json, pickle, random, collections
D = os.environ['L5_OPENING_STUDY_DIR']
FX = {x['oid']: x for x in pickle.load(open(sys.argv[1], 'rb'))}
sel = sys.argv[2] if len(sys.argv) > 2 else 'CURRENT'
W = {r['id_slug']: r for r in csv.DictReader(open(D + '/windows.csv'))}
f = lambda v: float(v) if v not in ('', None, 'None') else None
rows = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D + '/steps.csv.gz', 'rt')):
    k = r['slug'][-16:]; c = k >= '2026-12-04-1405z'
    if (sel == 'ALL' or (sel == 'CURRENT' and c) or (sel == 'EARLY' and not c)
            or (sel == 'CUR_H1' and c and k < '2026-12-05-0000z') or (sel == 'CUR_H2' and k >= '2026-12-05-0000z')):
        rows[r['slug']].append(r)
comp = []    # (depth ticks, filled qty, settled value, slug)
for slug, st in rows.items():
    up_won = W[slug]['out_up_won'] == 'True'
    filled = collections.defaultdict(lambda: [0.0, 0.0])
    for r in st:
        for s, q, p, oid in json.loads(r['fills'] or '[]'):
            filled[oid][0] += float(q); filled[oid][1] += float(q) * float(p)
    for r in st:
        bid, ask = f(r['bid']), f(r['ask'])
        if bid is None or ask is None: continue
        for x in json.loads(r['placed'] or '[]'):
            if len(x) < 4 or x[3] not in filled: continue
            fx = FX.get(x[3])
            if not fx or not fx['cmp'] or fx.get('step_why') == 'RECOVERY_MAKER': continue
            s, px = x[0], float(x[1])
            sb = bid if s == 'UP' else 1 - ask
            fq, fc = filled[x[3]]
            won = up_won if s == 'UP' else not up_won
            comp.append((round((sb - px) * 100), fq, fq * (1.0 if won else 0.0) - fc, slug))
print('== %s: %d completion fills (recovery excluded), %d windows' % (sel, len(comp), len(rows)))
rng = random.Random(11)
for k in (5, 7, 10, 15):
    deep = [c for c in comp if c[0] >= k]; pool = [c for c in comp if c[0] < k]
    if not deep: print('  k=%2d: none' % k); continue
    gain = -sum(c[2] for c in deep); q = sum(c[1] for c in deep)
    ctl = []
    for _ in range(2000):
        pp = pool[:]; rng.shuffle(pp); acc = 0.0; v = 0.0
        for c in pp:
            if acc >= q - 1e-9: break
            take = min(c[1], q - acc); v += -c[2] * take / c[1]; acc += take
        ctl.append(v)
    ctl.sort()
    print('  k=%2d: drop %3d fills %5.2f ct in %2d windows | gain $%+.3f (%+.1fc/ct) | random shallower drop: median $%+.3f, 95%% [%+.3f,%+.3f] | beats %4.1f%%'
          % (k, len(deep), q, len({c[3] for c in deep}), gain, 100 * gain / q, ctl[1000], ctl[50], ctl[1950],
             100 * sum(1 for v in ctl if gain > v) / len(ctl)))
