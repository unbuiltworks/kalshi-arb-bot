"""TRAIN-ONLY exploration (PMData BTC5m, dates <= 2026-11-12): which decision-time book observables separate
price-through fills from queue-consumption fills of a virtual 0.07-contract post-only buy at the own touch.
Research only; every figure is SIMULATED on a tape that contains none of our orders.

Virtual orders: every 1 s in [0, 270) s, both sides, joining the own best bid (gap 0), live 0.174 s later.
Fill = min(queue-ahead consumed by seller-aggressor volume at our price, first seller trade below our price)
(the RiskAverse rule of hbt_benchmark.virtual_queue_table). Features use ONLY the book at/before placement
(the STEP-observable touch: own bid/ask, own/opposite touch size; the book 5.5 s earlier = previous STEP).
Outcome per placement within h = 30 s: filled, mechanism, settlement markout (won - px) if filled.

usage: python3 -I pt_explore.py [--max-date 2026-11-12] [--json OUT]
"""
import argparse
import collections
import json
import os
import sys

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'event_data'))
import hbt_adapter as A  # noqa: E402
import hbt_benchmark as B  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
NS = A.NS


def window_list(max_date, min_date='2026-11-08'):
    import glob
    import pandas as pd
    win = pd.read_csv(os.path.join(ROOT, 'reports', 'evidence', 'pmdata_20261206', 'windows.csv'))
    lab = {r.slug: (bool(r.settle_up_won) if not r.ambiguous else None) for r in win.itertuples()}
    out = []
    for p in sorted(glob.glob(os.path.join(ROOT, 'data', 'pmdata', 'l2', '*', '*.parquet'))):
        date, slug = p.split(os.sep)[-2], os.path.basename(p)[:-8]
        if not (min_date <= date <= max_date):
            continue
        out.append((slug, date, p, os.path.join(ROOT, 'data', 'pmdata', 'trades', date, slug + '.parquet'),
                    lab.get(slug)))
    return out


def rows_for_window(slug, l2p, trp, up_won, h=30.0, grid=1.0, entry=0.174, our_qty=0.07):
    import pandas as pd
    l2, tr = pd.read_parquet(l2p), pd.read_parquet(trp)
    start = int(np.datetime64('%sT%s:%s:00' % (slug[-16:-6], slug[-5:-3], slug[-3:-1]), 'ns').astype(np.int64))
    _ev, _rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * NS, t_to_ns=start + 330 * NS)
    trades = A.normalize_trades(tr, 'UP')
    out = []
    for side in ('UP', 'DOWN'):
        T, ob, oa, Q, tt, pidx, seller, qty = B._side_arrays(applied, trades, side)
        won = None if up_won is None else float((side == 'UP') == up_won)
        t = 0.0
        while t < B.T_DECIDE_END:
            ns_obs = start + int(t * NS)                # the observation (STEP) instant
            ns0 = ns_obs + int(entry * NS)              # the order is live here
            t += grid
            k = int(np.searchsorted(T, ns_obs, side='right')) - 1
            kp = int(np.searchsorted(T, ns_obs - int(5.5 * NS), side='right')) - 1
            i0 = int(np.searchsorted(T, ns0, side='right')) - 1
            if k < 0 or i0 < 0 or not (np.isfinite(ob[k]) and np.isfinite(oa[k])):
                continue
            pi = int(round(ob[k] * 100))
            if pi <= 0 or pi >= 100:
                continue
            px = pi / 100
            qb = Q[pi, k]
            qa_idx = int(round(oa[k] * 100))
            # opposite touch size in the own view = qty at the own ask; recover from the other side's matrix
            f = dict(slug=slug, side=side, t=t - grid, px=px, Qb=qb, spread=int(round((oa[k] - ob[k]) * 100)))
            f['dob_prev'] = int(round((ob[k] - ob[kp]) * 100)) if kp >= 0 and np.isfinite(ob[kp]) else None
            f['qb_prev'] = Q[pi, kp] if kp >= 0 else None
            f['oa_idx'] = qa_idx
            # outcome within h from ns0 (book at i0 decides the queue ahead at entry)
            q0 = Q[pi, i0]
            j0 = int(np.searchsorted(tt, ns0, side='right'))
            j1 = int(np.searchsorted(tt, ns0 + int(h * NS), side='right'))
            ts, ps, sl, qs = tt[j0:j1], pidx[j0:j1], seller[j0:j1], qty[j0:j1]
            at = sl & (ps == pi)
            cum = np.cumsum(np.where(at, qs, 0.0))
            kc = np.searchsorted(cum, q0 + our_qty - 1e-12)
            t_c = ts[kc] if kc < len(ts) else None
            thr = np.nonzero(sl & (ps < pi))[0]
            t_t = ts[thr[0]] if len(thr) else None
            mech = None
            if t_c is not None or t_t is not None:
                mech = 'consumed' if (t_c is not None and (t_t is None or t_c <= t_t)) else 'through'
            f['mech'] = mech
            f['filled'] = mech is not None
            f['mk'] = (won - px) if (mech and won is not None) else (0.0 if won is not None else None)
            f['mk60'] = None
            if mech:
                tf = min(x for x in (t_c, t_t) if x is not None)
                omid = (ob + oa) / 2
                f['mk60'] = B._mid_after(T, omid, int(tf), 60) - px
            out.append(f)
    # opposite-touch size: fill from the complementary side arrays (own ask of UP = long ask qty, etc.)
    return out, applied, start


def attach_opp(rows, applied, start):
    T = np.array([b['exch'] for b in applied], dtype=np.int64)
    for r in rows:
        k = int(np.searchsorted(T, start + int(r['t'] * NS), side='right')) - 1
        b = applied[k]
        if r['side'] == 'UP':
            r['Qa'] = b['asks'][min(b['asks'])] if b['asks'] else np.nan
        else:
            r['Qa'] = b['bids'][max(b['bids'])] if b['bids'] else np.nan
    return rows


def _lab(r, key, bins):
    v = key(r)
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return 'NA'
    return next((l for l, (lo, hi) in bins.items() if lo <= v < hi), 'NA')


def _ci(rows, key, bins, lab, nb=400, seed=1):
    """window-cluster bootstrap 90% CI of mk60 per fill (cents) in the bin."""
    per = collections.defaultdict(lambda: [0.0, 0])
    for r in rows:
        if _lab(r, key, bins) == lab and r.get('mk60') is not None and np.isfinite(r['mk60']):
            per[r['slug']][0] += r['mk60']
            per[r['slug']][1] += 1
    ks = list(per)
    if len(ks) < 3:
        return None
    S = np.array([per[k][0] for k in ks]); N = np.array([per[k][1] for k in ks])
    rng = np.random.default_rng(seed)
    bs = []
    for _ in range(nb):
        i = rng.integers(0, len(ks), len(ks))
        bs.append(100 * S[i].sum() / max(N[i].sum(), 1))
    return [round(float(np.percentile(bs, 5)), 2), round(float(np.percentile(bs, 95)), 2)]


def table(rows, key, bins):
    agg = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        v = key(r)
        if v is None or (isinstance(v, float) and not np.isfinite(v)):
            lab = 'NA'
        else:
            lab = next((l for l, (lo, hi) in bins.items() if lo <= v < hi), 'NA')
        a = agg[lab]
        a['n'] += 1
        a['fill'] += r['filled']
        a['thr'] += r['mech'] == 'through'
        a['con'] += r['mech'] == 'consumed'
        if r.get('mk60') is not None and np.isfinite(r['mk60']):
            a['mk60_sum'] += r['mk60']
            a['n60'] += 1
        if r['mk'] is not None:
            a['mk_sum'] += r['mk']
            a['nk'] += 1
            a['mk_fill_n'] += r['filled']
    out = {}
    for lab, a in agg.items():
        out[lab] = dict(n=a['n'], p_fill=a['fill'] / a['n'], thr_share=a['thr'] / max(a['fill'], 1),
                        mk_per_placement_c=100 * a['mk_sum'] / max(a['nk'], 1),
                        mk_per_fill_c=100 * a['mk_sum'] / max(a['mk_fill_n'], 1),
                        mk60_per_fill_c=100 * a['mk60_sum'] / max(a['n60'], 1),
                        ci=_ci(rows, key, bins, lab))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max-date', default='2026-11-12')
    ap.add_argument('--json')
    a = ap.parse_args()
    assert a.max_date <= '2026-11-12', 'exploration is TRAIN-ONLY'
    allr = []
    for slug, date, l2p, trp, up in window_list(a.max_date):
        rows, applied, start = rows_for_window(slug, l2p, trp, up)
        allr += attach_opp(rows, applied, start)
    print('TRAIN virtual touch placements:', len(allr), 'windows', len({r['slug'] for r in allr}))
    res = {}
    specs = {
        'Qb': (lambda r: r['Qb'], {'<10': (0, 10), '10-50': (10, 50), '50-200': (50, 200), '200-1000': (200, 1000),
                                     '>=1000': (1000, 1e18)}),
        'imb_own': (lambda r: r['Qb'] / (r['Qb'] + r['Qa']) if r['Qb'] + r['Qa'] > 0 else None,
                    {'<.1': (0, .1), '.1-.3': (.1, .3), '.3-.5': (.3, .5), '.5-.7': (.5, .7), '.7-.9': (.7, .9),
                     '>=.9': (.9, 1.01)}),
        'dob_prev': (lambda r: r['dob_prev'], {'<=-2': (-100, -1.5), '-1': (-1.5, -0.5), '0': (-0.5, 0.5),
                                               '+1': (0.5, 1.5), '>=+2': (1.5, 100)}),
        'qb_ratio_same_level': (lambda r: (r['Qb'] / r['qb_prev']) if (r['dob_prev'] == 0 and r['qb_prev']) else None,
                                {'<.25': (0, .25), '.25-.5': (.25, .5), '.5-.9': (.5, .9), '.9-1.1': (.9, 1.1),
                                 '>=1.1': (1.1, 1e18)}),
        'spread': (lambda r: r['spread'], {'1': (1, 2), '2': (2, 3), '3-4': (3, 5), '>=5': (5, 100)}),
        'px': (lambda r: r['px'], {'<.2': (0, .2), '.2-.4': (.2, .4), '.4-.6': (.4, .6), '.6-.8': (.6, .8),
                                   '>=.8': (.8, 1)}),
        't': (lambda r: r['t'], {'0-60': (0, 60), '60-120': (60, 120), '120-180': (120, 180), '180-270': (180, 270)}),
    }
    for name, (key, bins) in specs.items():
        res[name] = table(allr, key, bins)
        print('\n==', name)
        for lab in list(bins) + ['NA']:
            if lab in res[name]:
                v = res[name][lab]
                print('  %-10s n %6d p_fill %.3f thr/fills %.2f settle mk/fill %+.2fc | mk60/fill %+.2fc 90%%CI %s' % (
                    lab, v['n'], v['p_fill'], v['thr_share'], v['mk_per_fill_c'], v['mk60_per_fill_c'], v['ci']))
    if a.json:
        with open(a.json, 'w') as fh:
            json.dump(res, fh, indent=1)


if __name__ == '__main__':
    main()
