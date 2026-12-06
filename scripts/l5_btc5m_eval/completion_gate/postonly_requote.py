"""Post-only rejects on the CURRENT build, by role: what the book did next and what a re-quote one tick behind
would have bought (existing evidence only; MODELED counterfactual fills, settlement-priced, not realized).

Joins the per-order post-only table of reports/l5_btc5m_postonly_rejections_20261205.md
(`next_improvement_20261205/postonly_orders_joined.tsv.gz`: venue state, cause, one-tick-back counterfactual
fill / settled / +30 s markout, own-price +30 s markout, next same-side placement) to the lifelines attempt table
(role at placement: OPEN / EXTEND / COMPLETE; current-build flag). Window-cluster bootstrap CIs.
usage: python3 -I postonly_requote.py [--json out.json]
"""
import argparse, json, os

import numpy as np
import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument('--json')
A = ap.parse_args()
HERE = os.path.dirname(os.path.abspath(__file__))
EV = os.path.join(HERE, '..', '..', '..', 'reports', 'evidence')
P = pd.read_csv(os.path.join(EV, 'next_improvement_20261205', 'postonly_orders_joined.tsv.gz'), sep='\t')
AT = pd.read_csv(os.path.join(EV, 'btc5m_lifelines_20261206', 'attempts.csv.gz'))
AT['current_build'] = AT['current_build'].astype(str).str.lower().isin(['true', '1'])
d = P.merge(AT[['oid', 'role', 'current_build', 'fill_px', 'won', 'outcome', 'price']].rename(
    columns={'price': 'px_at'}), on='oid', how='inner')
d = d[d['current_build']]
for c in ('rejected', 'cf_fill', 'filled'):
    d[c] = d[c].astype(str).str.lower().isin(['true', '1'])
rng = np.random.default_rng(20261206)


def boot_mean(g, col, B=4000):
    g = g[g[col].notna()]
    if not len(g):
        return None, None, None, 0
    w = {k: v[col].values for k, v in g.groupby('market')}
    keys = list(w)
    est = float(np.concatenate([w[k] for k in keys]).mean())
    bs = []
    for _ in range(B):
        s = rng.integers(0, len(keys), len(keys))
        v = np.concatenate([w[keys[i]] for i in s])
        bs.append(v.mean())
    return est, float(np.quantile(bs, .025)), float(np.quantile(bs, .975)), int(len(g))


out = {'orders': int(len(d)), 'windows': int(d['market'].nunique()), 'roles': {}}
print('== CURRENT BUILD post-only orders %d in %d windows; rejected %d (%.1f%%)' % (
    len(d), d['market'].nunique(), d['rejected'].sum(), 100 * d['rejected'].mean()))
acc = d[~d['rejected'] & d['filled']].copy()
acc['settled'] = np.where(acc['won'].astype(str).str.lower().isin(['true', '1']), 1.0, 0.0) - acc['fill_px']
for role in ('ALL', 'OPEN', 'EXTEND', 'COMPLETE'):
    g = d if role == 'ALL' else d[d['role'] == role]
    rj = g[g['rejected']]
    if not len(g):
        continue
    cf = rj[rj['cf_fill']]
    r = dict(orders=int(len(g)), rejected=int(len(rj)), reject_rate=float(rj.shape[0] / len(g)),
             causes={k: int(v) for k, v in rj['cause'].value_counts().items()},
             own_px_mid30=boot_mean(rj, 'cf0_m30'),
             next_same_side_ticks_lower=round(float(((rj['price'] - rj['next_price']) / 0.01).median()), 1)
             if rj['next_price'].notna().any() else None,
             cf_fill_rate=float(rj['cf_fill'].mean()) if len(rj) else None,
             cf_settled=boot_mean(cf, 'cf_settled'), cf_m30=boot_mean(cf, 'cf_m30'),
             accepted_filled_settled=boot_mean(acc if role == 'ALL' else acc[acc['role'] == role], 'settled'))
    out['roles'][role] = r
    f = lambda t: 'NA' if t[0] is None else '%+.1fc [%+.1f,%+.1f] n %d' % (100 * t[0], 100 * t[1], 100 * t[2], t[3])
    print('\n  %s: orders %d, rejected %d (%.1f%%); causes %s' % (role, r['orders'], r['rejected'],
                                                               100 * r['reject_rate'], r['causes']))
    print('    after the reject, own-price side mid +30 s minus our price: %s' % f(r['own_px_mid30']))
    print('    controller next same-side placement: median %s ticks lower' % r['next_same_side_ticks_lower'])
    print('    re-quote one tick behind (MODELED, no queue): filled %.0f%%; settled/contract %s; +30 s markout %s' % (
        100 * (r['cf_fill_rate'] or 0), f(r['cf_settled']), f(r['cf_m30'])))
    print('    reference, accepted orders that filled: settled/contract %s' % f(r['accepted_filled_settled']))
if A.json:
    json.dump(out, open(A.json, 'w'), indent=1, default=str)
