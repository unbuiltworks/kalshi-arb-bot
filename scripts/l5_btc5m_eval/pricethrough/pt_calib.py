"""Calibration of the PRIMARY simulator (hftbacktest RiskAverse queue, OBS latency 0.174 s entry / 0.05 s response;
also FAST/SLOW and POW3) against our actual live resting maker attempts (lifelines attempt table, 155 windows; the
PMData windows are NOT our windows, so the comparison is distributional). Counts only, no P&L.

Live reference (reports/evidence/btc5m_lifelines_20261206/attempts.csv.gz): resting (non-rejected, non-taker)
attempts per window, fills per window, fill fraction per resting attempt by role, post-only reject share,
Kaplan-Meier F(11 s) / F(30 s).
Simulated: the release controller (8f2cbe6f6, live config + completion taker) on PMData windows.

usage: python3 -I pt_calib.py --controller-root ROOT --dates 2026-11-08,...  [--json OUT]
"""
import argparse
import collections
import json
import os
import sys

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pt_core as P  # noqa: E402
import hbt_benchmark as B  # noqa: E402


def live_reference():
    import pandas as pd
    d = pd.read_csv(B.LIFELINES)
    nw = d.slug.nunique()
    rest = d[(d.outcome != 'REJECT') & (~d.taker.astype(bool))]
    maker = d[~d.taker.astype(bool)]
    att = B.our_attempts()
    km = B.km_fill(att)
    out = dict(windows=int(nw), resting_w=len(rest) / nw, fills_w=float(rest.outcome.str.startswith('FILL').sum()) / nw,
               fill_frac=float(rest.outcome.str.startswith('FILL').mean()),
               reject_share=float((maker.outcome == 'REJECT').mean()),
               km_F11=km['F_11'], km_F30=km['F_30'])
    for role, g in rest.groupby('role'):
        out['fill_frac_' + role] = float(g.outcome.str.startswith('FILL').mean())
        out['resting_w_' + role] = len(g) / nw
    return out


def sim(W, C, Pm, queue, latency):
    n_rest = n_fill_orders = n_rej = n_fills = 0
    ttf = []
    role_n, role_f = collections.Counter(), collections.Counter()
    for p in W:
        log = []
        g = P.Gate(C, rule=None, log=log)
        g.reset(p['slug'])
        r = B.run_hbt(p['ev'], p['start'], g, Pm, p['up'], p['path'], queue=queue, latency=latency)
        n_rej += r['rejected']
        n_fills += r['fills']
        mk = [f for f in r['fill_log'] if not f['taker']]
        filled_keys = {(f['side'], round(f['t_place'], 3)) for f in mk}
        ttf += [f['t_fill'] - f['t_place'] for f in mk]
        subs_maker = r['subs'] - sum(1 for f in r['fill_log'] if f['taker'])
        n_rest += subs_maker - r['rejected']
        n_fill_orders += len(filled_keys)
        for f in mk:
            role_f[f['role'] if f['role'] == 'OPEN' else 'IN_POS'] += f['q'] > 0
    n = len(W)
    return dict(windows=n, resting_w=n_rest / n, fills_w=n_fills / n, filled_orders_w=n_fill_orders / n,
                fill_frac=n_fill_orders / max(n_rest, 1), reject_share=n_rej / max(n_rest + n_rej, 1),
                ttf_p50=float(np.median(ttf)) if ttf else None,
                F11_uncensored=float(np.mean(np.array(ttf) <= 11)) * n_fill_orders / max(n_rest, 1) if ttf else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--dates', required=True)
    ap.add_argument('--json')
    a = ap.parse_args()
    C, Pm = B.load_policy('controller', a.controller_root)
    W = [P.prepare(w) for w in P.list_windows(set(a.dates.split(',')))]
    res = dict(live=live_reference())
    print('LIVE (our attempts, 155 windows):', json.dumps({k: round(v, 3) for k, v in res['live'].items()}))
    for q, lat in (('RA', 'OBS'), ('RA', 'FAST'), ('RA', 'SLOW'), ('POW3', 'OBS')):
        res['%s_%s' % (q, lat)] = s = sim(W, C, Pm, q, lat)
        print('HBT %-4s %-4s:' % (q, lat), json.dumps({k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items()}))
    if a.json:
        with open(a.json, 'w') as fh:
            json.dump(res, fh, indent=1)


if __name__ == '__main__':
    main()
