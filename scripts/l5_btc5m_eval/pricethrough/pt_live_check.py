"""Supplementary DESCRIPTIVE check S1 (pre-registered, not part of the pass decision): on OUR actual settled
maker fills (lifelines attempt table, 155 live windows), is the settlement markout of OPEN/EXTEND fills worse when
the own-touch displayed size at placement was >= Q (the R1/R2/R3 skip states) than when it was < Q?
Rows: non-rejected, non-taker OPEN/EXTEND attempts that filled, with won known and own_touch_size known.
Markout per contract = won - fill_px (SETTLED outcome of real fills; the rule itself was not live, so this is a
description of fills it would have skipped, not a P&L of the rule). Window-cluster bootstrap 95% CI of the
difference (>= Q minus < Q), 4000 resamples, seed 7. Also: fill fraction of all such attempts by group.

usage: python3 -I pt_live_check.py [--json OUT]
"""
import argparse
import json
import os
import sys

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'event_data'))
import hbt_benchmark as B  # noqa: E402

QS = (1000, 500, 300)


def main():
    import pandas as pd
    ap = argparse.ArgumentParser()
    ap.add_argument('--json')
    a = ap.parse_args()
    d = pd.read_csv(B.LIFELINES)
    d = d[(d.outcome != 'REJECT') & (~d.taker.astype(bool)) & d.role.isin(['OPEN', 'EXTEND'])
          & d.own_touch_size.notna()].copy()
    d['filled'] = d.outcome.str.startswith('FILL')
    f = d[d.filled & d.won.notna() & d.fill_px.notna()].copy()
    f['mk'] = f.won.astype(float) - f.fill_px.astype(float)
    res = dict(attempts=len(d), fills=len(f), windows=int(f.slug.nunique()),
               label='DESCRIPTIVE on real settled fills; not a P&L of the rule')
    rng = np.random.default_rng(7)
    slugs = sorted(f.slug.unique())
    for q in QS:
        hi = f.own_touch_size >= q
        g = {s: (x.mk[hi.loc[x.index]].sum(), int(hi.loc[x.index].sum()), x.mk[~hi.loc[x.index]].sum(),
                 int((~hi.loc[x.index]).sum())) for s, x in f.groupby('slug')}
        arr = np.array([g[s] for s in slugs], float)

        def stat(i):
            s = arr[i].sum(0)
            return (s[0] / s[1] if s[1] else np.nan) - (s[2] / s[3] if s[3] else np.nan)
        pt = stat(np.arange(len(slugs)))
        bs = np.array([stat(rng.integers(0, len(slugs), len(slugs))) for _ in range(4000)])
        bs = bs[np.isfinite(bs)]
        res['Q%d' % q] = dict(n_hi=int(hi.sum()), n_lo=int((~hi).sum()), mk_hi_c=100 * float(f.mk[hi].mean()),
                              mk_lo_c=100 * float(f.mk[~hi].mean()), diff_c=100 * float(pt),
                              ci95_c=[100 * float(np.percentile(bs, 2.5)), 100 * float(np.percentile(bs, 97.5))],
                              fill_frac_hi=float(d.filled[d.own_touch_size >= q].mean()),
                              fill_frac_lo=float(d.filled[d.own_touch_size < q].mean()),
                              share_attempts_hi=float((d.own_touch_size >= q).mean()))
        print('Q>=%-5d fills hi %4d lo %4d | markout/ct hi %+.2fc lo %+.2fc diff %+.2fc 95%%CI [%+.2f, %+.2f] | '
              'fill frac hi %.3f lo %.3f | share of attempts hi %.2f' % (
                  q, res['Q%d' % q]['n_hi'], res['Q%d' % q]['n_lo'], res['Q%d' % q]['mk_hi_c'], res['Q%d' % q]['mk_lo_c'],
                  res['Q%d' % q]['diff_c'], *res['Q%d' % q]['ci95_c'], res['Q%d' % q]['fill_frac_hi'],
                  res['Q%d' % q]['fill_frac_lo'], res['Q%d' % q]['share_attempts_hi']))
    if a.json:
        with open(a.json, 'w') as fh:
            json.dump(res, fh, indent=1)


if __name__ == '__main__':
    main()
