import sys, json, bisect, collections
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
import l5_btc5m_opportunity_audit as A
from decimal import Decimal as D
from datetime import datetime
logs, date, lo, hi = sys.argv[1].split(','), sys.argv[2], sys.argv[3], sys.argv[4]
steps, reps, settle = A.load(logs)
def ts(u): return datetime.fromisoformat(u).timestamp()
agg = collections.defaultdict(lambda: collections.defaultdict(D))
cnt = collections.Counter()
for mk, st in steps.items():
    if not A.in_windows(mk, [(lo, hi)], date): continue
    se = settle.get(mk) or {}; yes = se.get("yes")
    if yes is None: yes = A.infer_yes(st, se.get("pnl") if se.get("pnl") is not None else se.get("mid_pnl"))
    if yes is None: continue
    tl = [ts(b['utc']) for b in st]
    mids = []
    for b in st:
        bb, aa = A._d(b.get('bid')), A._d(b.get('ask'))
        mids.append(None if bb is None or aa is None else (bb + aa) / 2)
    inv = {'UP': D(0), 'DOWN': D(0)}; seen = set()
    for i, b in enumerate(st):
        for f in b.get('fills') or []:
            s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            k = (oid, str(q), str(p))
            if k in seen or s not in inv: continue
            seen.add(k)
            o = 'DOWN' if s == 'UP' else 'UP'
            cls = 'OPEN' if inv[s] == 0 and inv[o] == 0 else ('EXTEND_HEAVY' if inv[s] >= inv[o] else 'ADD_LIGHT')
            inv[s] += q
            val = yes if s == 'UP' else 1 - yes
            def mid_at(dt):
                j = bisect.bisect_left(tl, tl[i] + dt)
                if j >= len(st): j = len(st) - 1
                m = mids[j]
                if m is None: return None
                return m if s == 'UP' else 1 - m
            for c in (cls, 'ALL'):
                a = agg[c]; cnt[c] += 1
                a['qty'] += q; a['cost'] += q * p
                a['settle_edge'] += q * (val - p)
                m0 = mid_at(0)
                if m0 is not None: a['vs_mid0'] += q * (m0 - p); a['n0'] += q
                for dt in (15, 60):
                    m = mid_at(dt)
                    if m is not None: a[f'mk{dt}'] += q * (m - p); a[f'n{dt}'] += q
print(f'{lo}-{hi}')
for c in ('OPEN', 'EXTEND_HEAVY', 'ADD_LIGHT', 'ALL'):
    a = agg[c]
    if not a['qty']: continue
    print(f"{c:13s} fills {cnt[c]:4d} qty {a['qty']:.2f} avgpx {a['cost']/a['qty']:.4f} "
          f"edge_vs_mid@fill/sh {a['vs_mid0']/a['n0']:+.4f} markout15/sh {a['mk15']/a['n15']:+.4f} "
          f"markout60/sh {a['mk60']/a['n60']:+.4f} settle_edge {a['settle_edge']:+.4f} (/sh {a['settle_edge']/a['qty']:+.4f})")
