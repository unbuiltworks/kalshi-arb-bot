"""Fit and check the decision-time execution model EXM1 (see op_core.py). Research only; every P&L is SIMULATED.

1. reject calibration: hbt RA/SLOW post-only reject share of the unchanged controller on the TRAIN tape -> the extra
   reject probability that brings the total to the live 32.1% (lifelines, current build) -> frozen in the model.
2. training snapshots: the release controller (8f2cbe6f6, live params + completion taker) and the same controller with
   every post-only BUY re-priced 1/2/3 ticks deeper, through hbt RA/SLOW + extra rejects on the TRAIN tape (PMData
   Nov 8-14, the 90 windows earlier studies used). Labels: fill before the next STEP, y - pi (op_core docstring),
   price-through flag (own bid below the fill price 0.5 s after the fill).
3. fit EXM1 cells (shrunk), then kappa(role) = live TRAIN first-STEP fill rate / EXM1 prediction on the live TRAIN
   attempts (74 current-build windows < 2026-12-05 12:00Z).
4. held-out LIVE check (48 current-build windows, never used in 1-3): first-STEP fill calibration by role (Brier,
   ECE, obs vs pred) and fill-conditional adverse selection (settled win rate of filled orders vs pi + a), with
   window-clustered bootstrap CIs; the joint OPEN-pair fill table (both / UP only / DOWN only / none) vs the
   conditional-independence prediction.

usage: python3 -I exm.py --controller-root R --out-model M.json --json OUT.json
"""
import argparse
import collections
import json
import os
import sys
import time

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import op_core as O  # noqa: E402
import ctl  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
TRAIN_DATES = {'2026-11-%02d' % d for d in range(8, 15)}
LIVE = os.path.join(ROOT, 'reports', 'evidence', 'btc5m_lifelines_20261206', 'attempts.csv.gz')
LIVE_REJECT = 0.321


def boot(x, groups, nb=2000, seed=3):
    keys = sorted(set(groups))
    idx = {k: [i for i, g in enumerate(groups) if g == k] for k in keys}
    x = np.asarray(x, float)
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(nb):
        pick = rng.integers(0, len(keys), len(keys))
        ii = [i for j in pick for i in idx[keys[j]]]
        vals.append(x[ii].mean() if ii else np.nan)
    return float(x.mean()), float(np.nanpercentile(vals, 2.5)), float(np.nanpercentile(vals, 97.5))


def live_feats(r):
    book = {'bid': r.own_bid if r.side == 'UP' else 1 - r.own_ask, 'ask': r.own_ask if r.side == 'UP' else 1 - r.own_bid,
            'bid_shares': 1, 'ask_shares': 1}
    inv = {'UP': {'qty': 0}, 'DOWN': {'qty': 0}}
    f = O.feats(book, r.side, float(r.price), inv, 300.0 - float(r.t_remaining), 0.0)
    if f is not None:
        f['role'] = r.role
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--out-model', required=True)
    ap.add_argument('--json', required=True)
    a = ap.parse_args()
    t0 = time.time()
    C = ctl.load(a.controller_root)
    Pm = ctl.params(C, **ctl.TAKER_KW)
    W = [O.P.prepare(w) for w in O.P.list_windows(TRAIN_DATES)]
    W = [p for p in W if p['up'] is not None]
    out = dict(label='SIMULATED (hbt replay on PMData books) + SETTLED live attempts; nothing realized',
               train_windows=[p['slug'] for p in W])
    print('train tape windows: %d (%s .. %s)' % (len(W), W[0]['slug'][-16:], W[-1]['slug'][-16:]))
    # 1. reject calibration
    subs = rej = 0
    for p in W:
        r = O.run_window(p, O.Outer(C), Pm)
        subs += r['subs']
        rej += r['rejected']
    r_hbt = rej / subs if subs else 0.0
    r_extra = max(0.0, (LIVE_REJECT - r_hbt) / (1 - r_hbt))
    out['reject'] = dict(hbt_slow_share=r_hbt, live_share=LIVE_REJECT, extra_p=r_extra, subs=subs)
    print('reject: hbt RA/SLOW %.3f (%d subs) -> extra reject p %.4f (live %.3f)' % (r_hbt, subs, r_extra, LIVE_REJECT))
    # 2. snapshots
    snaps = []
    for k in O.SHIFTS:
        for p in W:
            rec = []
            g = O.Outer(O.Shift(C, k), reject_p=r_extra, rec=rec)
            g.reset(p['slug'])
            r = O.run_window(p, g, Pm)
            for s in O.label_snaps(rec, r['fill_log'], p):
                s['shift'] = k
                s['date'] = p['date']
                snaps.append(s)
            # price-through flag per fill (descriptive)
    for s in snaps:
        s.pop('key', None)
    print('snapshots: %d (NEW %d, AGED %d), fills %d  (%.0fs)' % (
        len(snaps), sum(s['age'] == 'NEW' for s in snaps), sum(s['age'] == 'AGED' for s in snaps),
        sum(s['fill'] for s in snaps), time.time() - t0))
    model = O.fit(snaps)
    model['reject_extra_p'] = r_extra
    model['train'] = dict(tape_windows=len(W), dates=sorted(TRAIN_DATES), shifts=list(O.SHIFTS), queue='RA',
                          latency='SLOW', snapshots=len(snaps))
    # descriptive fit tables
    tab = collections.defaultdict(lambda: [0, 0, 0.0, 0.0])
    for s in snaps:
        k = (s['age'], s['role'], s['dbk'])
        t_ = tab[k]
        t_[0] += 1
        t_[1] += s['fill']
        if s['fill']:
            t_[2] += s['y_minus_pi']
            t_[3] += s['settle_minus_pi']
    rows = []
    for k in sorted(tab):
        n, nf, sy, ss = tab[k]
        rows.append(dict(cell='|'.join(k), n=n, p1=nf / n, fills=nf, a_mid60=sy / nf if nf else None,
                         a_settle=ss / nf if nf else None))
    out['train_cells'] = rows
    print('train cells (age|role|depth): n, P1, fills, a(mid60), a(settle)')
    for r_ in rows:
        if r_['n'] >= 30:
            print('  %-22s %5d %.3f %5d %+.4f %+.4f' % (r_['cell'], r_['n'], r_['p1'], r_['fills'],
                                                       r_['a_mid60'] or 0, r_['a_settle'] or 0))
    # 3/4. live
    import pandas as pd
    L = pd.read_csv(LIVE)
    L = L[L.current_build & ~L.taker & L.role.isin(['OPEN', 'EXTEND', 'COMPLETE'])].copy()
    L['first'] = ((L.outcome == 'FILL_FULL') & (L.fill_report_lag_steps <= 1)).astype(int)
    L['filled'] = (L.outcome == 'FILL_FULL').astype(int)
    pred, aa, pis = [], [], []
    for r in L.itertuples():
        f = live_feats(r)
        p1, a_ = O.lookup(model, f) if f else (np.nan, np.nan)
        pred.append(p1)
        aa.append(a_)
        pis.append(f['pi'] if f else np.nan)
    L['pred'], L['a'], L['pi'] = pred, aa, pis
    L = L[np.isfinite(L.pred)]
    kappa = {}
    for role in ('OPEN', 'EXTEND', 'COMPLETE'):
        tr = L[(L.split == 'train') & (L.role == role)]
        kappa[role] = float(tr['first'].mean() / tr.pred.mean()) if len(tr) and tr.pred.mean() > 0 else 1.0
    model['kappa'] = kappa
    print('kappa (live train first-STEP fill / EXM1): %s' % {k: round(v, 3) for k, v in kappa.items()})
    cal = []
    for split in ('train', 'test'):
        for role in ('OPEN', 'EXTEND', 'COMPLETE', 'ALL'):
            d = L[(L.split == split) & ((L.role == role) if role != 'ALL' else True)]
            if not len(d):
                continue
            pk = np.clip(d.pred * d.role.map(kappa), 0, 1)
            y = d['first'].values
            br = float(((pk - y) ** 2).mean())
            br0 = float(((d['first'].mean() - y) ** 2).mean())
            bins = np.clip((pk * 5).astype(int), 0, 4)
            ece = float(sum(abs(y[bins == b].mean() - pk[bins == b].mean()) * (bins == b).mean()
                            for b in range(5) if (bins == b).any()))
            fl = d[d.filled == 1]
            won = fl.won.astype(float).values
            gap = boot(won - (fl.pi + fl.a).values, list(fl.slug)) if len(fl) else (np.nan,) * 3
            asel = boot(won - fl.pi.values, list(fl.slug)) if len(fl) else (np.nan,) * 3
            cal.append(dict(split=split, role=role, n=len(d), windows=d.slug.nunique(), obs_first=float(y.mean()),
                            pred_raw=float(d.pred.mean()), pred_kappa=float(pk.mean()), brier=br, brier_base=br0,
                            ece=ece, fills=len(fl), won_minus_pi_filled=asel, pred_a=float(fl.a.mean()) if len(fl)
                            else None, won_minus_pi_minus_a=gap))
    out['live_calibration'] = cal
    print('live first-STEP fill calibration + fill-conditional adverse selection (SETTLED live fills; 95% window CI)')
    for c in cal:
        print('  %-5s %-8s n %4d w %3d obs %.3f pred %.3f(raw %.3f) Brier %.3f (base %.3f) ECE %.3f | fills %3d '
              'won-pi %+.3f [%+.3f,%+.3f] pred a %+.4f | won-pi-a %+.3f [%+.3f,%+.3f]' % (
                  c['split'], c['role'], c['n'], c['windows'], c['obs_first'], c['pred_kappa'], c['pred_raw'],
                  c['brier'], c['brier_base'], c['ece'], c['fills'], *c['won_minus_pi_filled'], c['pred_a'] or 0,
                  *c['won_minus_pi_minus_a']))
    # joint OPEN pairs (both sides placed at the same STEP while flat), held-out live
    jt = []
    for split in ('train', 'test'):
        d = L[(L.split == split) & (L.role == 'OPEN')]
        cnt = collections.Counter()
        pr = collections.Counter()
        for (slug, t), g in d.groupby(['slug', 't_place']):
            if set(g.side) != {'UP', 'DOWN'} or len(g) != 2:
                continue
            u, dn = g[g.side == 'UP'].iloc[0], g[g.side == 'DOWN'].iloc[0]
            cnt[(int(u.filled), int(dn.filled))] += 1
            fu = live_feats(u)
            fd = live_feats(dn)
            # lifetime fill is what is observed here; use first-STEP P1 x kappa as the per-STEP model and the
            # same conditional-independence structure
            pu_ = O.cond_fill(model, fu)
            pd_ = O.cond_fill(model, fd)
            k_ = kappa['OPEN']
            piu = fu['pi']
            for xu in (0, 1):
                for xd in (0, 1):
                    def pf(pw, x):
                        p_ = min(pw * k_, 1.0)
                        return p_ if x else 1 - p_
                    w = piu * pf(pu_[0], xu) * pf(pd_[1], xd) + (1 - piu) * pf(pu_[1], xu) * pf(pd_[0], xd)
                    pr[(xu, xd)] += w
        n = sum(cnt.values())
        jt.append(dict(split=split, pairs=n, observed={'%d%d' % k: v / n for k, v in sorted(cnt.items())} if n else {},
                       predicted_first_step={'%d%d' % k: v / n for k, v in sorted(pr.items())} if n else {}))
        print('  OPEN pairs %s: n %d observed (lifetime fill) %s; EXM1 first-STEP joint %s' % (
            split, n, jt[-1]['observed'], {k: round(v, 3) for k, v in jt[-1]['predicted_first_step'].items()}))
    out['open_pairs_joint'] = jt
    # price-through vs surviving-level fills (descriptive, train tape, NEW orders)
    pt = collections.defaultdict(lambda: [0, 0.0, 0, 0.0])
    for s in snaps:
        if s['fill'] and s['age'] == 'NEW':
            k = (s['role'], s['dbk'])
            x = pt[k]
            if s['through']:
                x[0] += 1; x[1] += s['y_minus_pi'] + s['pi'] - s['px']
            else:
                x[2] += 1; x[3] += s['y_minus_pi'] + s['pi'] - s['px']
    out['through_vs_surviving'] = []
    print('NEW fills, train tape: role|depth  through n, edge/sh (mid60 - px) | surviving n, edge/sh')
    for k in sorted(pt):
        nt, et, ns_, es = pt[k]
        out['through_vs_surviving'].append(dict(cell='|'.join(k), through=nt, edge_through=et / nt if nt else None,
                                                surviving=ns_, edge_surviving=es / ns_ if ns_ else None))
        print('  %-18s %5d %+.4f | %5d %+.4f' % ('|'.join(k), nt, et / nt if nt else 0, ns_, es / ns_ if ns_ else 0))
    out['elapsed_s'] = time.time() - t0
    with open(a.out_model, 'w') as fh:
        json.dump(model, fh, indent=0, sort_keys=True)
    with open(a.json, 'w') as fh:
        json.dump(out, fh, indent=1, default=float)
    print('model -> %s (%d cells)' % (a.out_model, len(model['cells'])))


if __name__ == '__main__':
    main()
