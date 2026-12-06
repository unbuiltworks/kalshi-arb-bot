"""DESCRIPTIVE ONLY: how often the frozen completion gate would have blocked on historical EXTEND placements.

Applies the gate build's own `features()` / `probability()` (pre-registration section 3) to every logged
EXTEND attempt of the lifelines attempt table (role EXTEND = maker buy on the side holding >= the other while in
position; recovery orders excluded), from the placing STEP's inventory, book and time. No outcome is evaluated:
this is the expected behaviour change, not evidence for the rule (the 122 windows are not new data).
usage: python3 -I historical_block_rate.py GATE_TREE [--json out.json]
"""
import argparse, collections, json, os, sys

import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument('tree')
ap.add_argument('--json')
A = ap.parse_args()
sys.path.insert(0, os.path.abspath(A.tree))
from src import l5_btc5m_completion_gate as CG  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
EV = os.path.join(HERE, '..', '..', '..', 'reports', 'evidence', 'btc5m_lifelines_20261206', 'attempts.csv.gz')
df = pd.read_csv(EV)
for c in ('current_build', 'taker'):
    df[c] = df[c].astype(str).str.lower().isin(['true', '1'])
REC = ('RECOVERY_MAKER', 'STRADDLE_COMPLETING_CROSS')
x = df[(df['role'] == 'EXTEND') & ~df['step_why'].isin(REC)].copy()
m = CG.model()
P, why = [], collections.Counter()
for r in x.itertuples():
    try:
        side, oth = r.side, ('DOWN' if r.side == 'UP' else 'UP')
        if pd.isna(r.own_bid) or pd.isna(r.own_ask):
            raise CG.Unavailable('NO_BOOK')
        bid, ask = (r.own_bid, r.own_ask) if side == 'UP' else (round(1 - r.own_ask, 4), round(1 - r.own_bid, 4))
        avg = 0.0 if pd.isna(r.avg_own) else r.avg_own
        inv = {side: {'qty': r.q_own, 'cost': avg * r.q_own}, oth: {'qty': r.q_oth, 'cost': 0.0}}
        f = CG.features(side=side, price=r.price, qty=r.qty, inventory=inv, bid=bid, ask=ask, t=r.t_place,
                        grows_before=int(r.n_ext_fills_before))
        P.append(CG.probability(f, m))
    except CG.Unavailable as e:
        P.append(None)
        why[str(e)] += 1
x['p'] = P
x['would'] = ['UNAVAILABLE' if p is None else ('BLOCK' if p < CG.CUT else 'ALLOW') for p in P]
x['usd'] = x['qty'] * x['price']
x['filled'] = x['filled_qty'] > 0
out = dict(cut=CG.CUT, unavailable=dict(why), cells={})
print('== historical EXTEND placements (lifelines attempt table), frozen gate, DESCRIPTIVE ONLY')
for lab, g in (('all_logged', x), ('current_build', x[x['current_build']]),
               ('current_train', x[x['current_build'] & (x['split'] == 'train')]),
               ('current_test', x[x['current_build'] & (x['split'] == 'test')])):
    n = len(g)
    b = g[g['would'] == 'BLOCK']
    c = dict(attempts=n, windows=int(g['slug'].nunique()), would_block=int(len(b)),
             block_share=float(len(b) / n) if n else None,
             notional_share_blocked=float(b['usd'].sum() / g['usd'].sum()) if n else None,
             filled_attempts=int(g['filled'].sum()), filled_would_block=int(b['filled'].sum()),
             filled_usd_share_blocked=float(b.loc[b['filled'], 'usd'].sum() / g.loc[g['filled'], 'usd'].sum())
             if g['filled'].any() else None,
             windows_with_a_block=int(b['slug'].nunique()),
             unavailable=int((g['would'] == 'UNAVAILABLE').sum()),
             p_median=float(g['p'].dropna().median()) if n else None)
    out['cells'][lab] = c
    print('  %-14s attempts %4d (w %3d) would BLOCK %4d = %.1f%% (notional %.1f%%); filled %d of which BLOCK %d '
          '(filled $ %.1f%%); windows with >=1 block %d; unavailable %d; median P %.3f' % (
              lab, n, c['windows'], c['would_block'], 100 * c['block_share'], 100 * c['notional_share_blocked'],
              c['filled_attempts'], c['filled_would_block'], 100 * (c['filled_usd_share_blocked'] or 0),
              c['windows_with_a_block'], c['unavailable'], c['p_median']))
if A.json:
    json.dump(out, open(A.json, 'w'), indent=1)
