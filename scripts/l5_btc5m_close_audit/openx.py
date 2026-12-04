import sys, collections
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
import l5_btc5m_opportunity_audit as A
from decimal import Decimal as D
logs, date, lo, hi = sys.argv[1].split(','), sys.argv[2], sys.argv[3], sys.argv[4]
steps, reps, settle = A.load(logs)
agg = collections.defaultdict(lambda: [0, D(0), D(0)])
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
            pl = placed.get(oid)
            if not pl or pl[0] != 'FLAT': continue
            val = yes if s == 'UP' else 1 - yes
            band = 'px<0.45' if p < D('0.45') else ('px>0.55' if p > D('0.55') else 'px0.45-0.55')
            tb = 't<30' if pl[1] < 30 else ('t30-90' if pl[1] < 90 else 't>=90')
            for key in (band, tb, pl[2]):
                a = agg[key]; a[0] += 1; a[1] += q; a[2] += q * (val - p)
        for pl in b.get('placed') or []:
            s = pl[0]; o = 'DOWN' if s == 'UP' else 'UP'
            if pl[3] in placed: continue
            placed[pl[3]] = ('FLAT' if inv[s] == 0 and inv[o] == 0 else 'X', float(b['t_in_window_s']), 'action=' + str(b.get('action')))
for k, v in sorted(agg.items()):
    print(f'{lo}-{hi} OPEN {k:22s} fills {v[0]:3d} qty {v[1]:.2f} settle_edge {v[2]:+.4f} /sh {v[2]/v[1]:+.4f}')
