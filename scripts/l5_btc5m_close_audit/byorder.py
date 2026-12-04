import sys, collections
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
import l5_btc5m_opportunity_audit as A
from decimal import Decimal as D
logs, date, lo, hi = sys.argv[1].split(','), sys.argv[2], sys.argv[3], sys.argv[4]
steps, reps, settle = A.load(logs)
agg = collections.defaultdict(lambda: [0, D(0), D(0), D(0)])
for mk, st in sorted(steps.items()):
    if not A.in_windows(mk, [(lo, hi)], date): continue
    se = settle.get(mk) or {}
    pnl = se.get('pnl') if se.get('pnl') is not None else se.get('mid_pnl')
    yes = se.get('yes')
    if yes is None: yes = A.infer_yes(st, pnl)
    if yes is None: continue
    placed = {}; seen = set(); inv = {'UP': D(0), 'DOWN': D(0)}
    for b in st:
        for f in b.get('fills') or []:
            s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            k = (oid, str(q), str(p))
            if k in seen or s not in inv: continue
            seen.add(k); inv[s] += q
            cls = placed.get(oid, ('UNKNOWN',))[0]
            val = yes if s == 'UP' else 1 - yes
            for c in (cls, 'ALL'):
                a = agg[c]; a[0] += 1; a[1] += q; a[2] += q * p; a[3] += q * (val - p)
        for pl in b.get('placed') or []:
            s = pl[0]; o = 'DOWN' if s == 'UP' else 'UP'
            if pl[3] in placed: continue
            cls = 'FLAT' if inv[s] == 0 and inv[o] == 0 else ('HEAVY' if inv[s] > inv[o] else ('EQUAL' if inv[s] == inv[o] else 'LIGHT'))
            placed[pl[3]] = (cls,)
for k, v in sorted(agg.items()):
    print(f'{lo}-{hi} placed_when={k:8s} fills {v[0]:3d} qty {v[1]:.2f} avgpx {v[2]/v[1]:.4f} settle_edge {v[3]:+.4f} /sh {v[3]/v[1]:+.4f}')
