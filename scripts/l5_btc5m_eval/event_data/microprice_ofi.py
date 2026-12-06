"""Microprice / order-flow imbalance (OFI) on BTC5m books: out-of-sample predictive tests. Research only.

Features (per book observation, UP view; the DOWN side's own view is the complement):
  mid         (bb + ba) / 2
  micro       simple imbalance-weighted microprice (bb*aq + ba*bq) / (bq + aq) = mid + spread*(I - 1/2),
              I = bq / (bq + aq)   (the simple baseline, NOT Stoikov's fitted microprice)
  micro_dN    depth-weighted variant: the same formula with bq, aq replaced by the summed size of the top N levels
  ofi_h       Cont-Kukanov-Stoikov L1 order-flow imbalance summed over the trailing h seconds, divided by the
              mean touch depth over the same span (dimensionless)
Tests, strictly chronological (train = dates before --test-from, test = from it; ONLY test is reported as evidence):
  (a) future mid at +h: MAE of mid_t and micro_t as predictors of mid_{t+h}; out-of-sample R^2 of an OLS fit
      (no intercept) of mid_{t+h} - mid_t on (micro - mid, ofi) fitted on train;
  (b) settlement: Brier score of mid vs micro as P(Up), and of a train-fitted logistic on (logit mid, micro - mid,
      ofi), by time-in-window bucket;
  (c) fill-conditioned markout of maker fills (adverse selection): own-side signal at the decision STEP before the
      order filled vs settlement markout (won - px) and 30 s mid markout; correlation and train-tercile means;
  (d) acquisition decision: among resting maker attempts, place only when the own-side signal at placement is
      >= a threshold chosen on train (or the pre-specified 0); test net settlement P&L per $ of the kept attempts
      vs same-count random selections (maker fee 0, no rebate/reward; settlement-only P&L; first-order: ignores the
      path effect of a skipped fill on later inventory decisions).
Data sources:
  steps   our own STEP books (reports/evidence/residual_paths_20261205 + navd_ab_20261205/frozen_eval), ~5.5 s
          cadence, top of book only (no depth beyond L1, no trades): horizons are next-STEP / 30 s / 60 s; OFI is
          between consecutive STEPs. Attempts and fills from btc5m_lifelines_20261206/attempts.csv.gz.
  tape    PMData event tape (data/pmdata/...) or synthetic (smoke): every book row; sampled on a 1 s grid.
usage: python3 -I microprice_ofi.py steps [--json OUT]
       python3 -I microprice_ofi.py tape --dir data/pmdata --test-from 2026-11-13 [--json OUT]
       python3 -I microprice_ofi.py smoke
"""
import argparse
import collections
import csv
import gzip
import json
import math
import os
import sys

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
EV = os.path.join(ROOT, 'reports', 'evidence')
STEP_FILES = [(os.path.join(EV, 'residual_paths_20261205', 'steps_131.csv.gz'),
               os.path.join(EV, 'residual_paths_20261205', 'windows_131.csv.gz')),
              (os.path.join(EV, 'navd_ab_20261205', 'frozen_eval', 'steps.csv.gz'),
               os.path.join(EV, 'navd_ab_20261205', 'frozen_eval', 'windows.csv'))]
ATTEMPTS = os.path.join(EV, 'btc5m_lifelines_20261206', 'attempts.csv.gz')


# ------------------------------------------------------------------------------------------- features
def micro(bb, ba, bq, aq):
    bb, ba, bq, aq = (np.asarray(x, float) for x in (bb, ba, bq, aq))
    den = bq + aq
    with np.errstate(invalid='ignore', divide='ignore'):
        m = np.where(den > 0, (bb * aq + ba * bq) / den, (bb + ba) / 2)
    return m


def ofi_increments(bb, bq, ba, aq):
    """Cont-Kukanov-Stoikov e_n for consecutive observations (e_0 = 0)."""
    bb, bq, ba, aq = (np.asarray(x, float) for x in (bb, bq, ba, aq))
    e = np.zeros(len(bb))
    if len(bb) < 2:
        return e
    pb, qb, pa, qa = bb[:-1], bq[:-1], ba[:-1], aq[:-1]
    e[1:] = ((bb[1:] >= pb) * bq[1:] - (bb[1:] <= pb) * qb
             - (ba[1:] <= pa) * aq[1:] + (ba[1:] >= pa) * qa)
    return np.nan_to_num(e)


def trailing_sum(t, x, h):
    """sum of x over (t_i - h, t_i] for sorted t."""
    c = np.concatenate([[0.0], np.cumsum(x)])
    j = np.searchsorted(t, t - h, side='right')
    return c[1:] - c[j]


def asof(t, v, q):
    """value of v at the last t <= q (NaN before the first)."""
    i = np.searchsorted(t, q, side='right') - 1
    out = np.where(i >= 0, np.asarray(v, float)[np.clip(i, 0, None)], np.nan)
    return out


def add_features(df, ofi_h=(1.0, 5.0), levels=None):
    """df: one window, sorted by t, with bb, ba, bq, aq (and bq0..bqN-1 / aq0.. if levels). Adds mid, spread,
    imb, micro, micro_dN, ofi_<h>."""
    df = df.copy()
    df['mid'] = (df.bb + df.ba) / 2
    df['spread'] = df.ba - df.bb
    df['imb'] = df.bq / (df.bq + df.aq)
    df['micro'] = micro(df.bb, df.ba, df.bq, df.aq)
    if levels:
        for n in levels:
            B = df[['bq%d' % i for i in range(n)]].fillna(0).sum(axis=1)
            Aq = df[['aq%d' % i for i in range(n)]].fillna(0).sum(axis=1)
            df['micro_d%d' % n] = micro(df.bb, df.ba, B, Aq)
    e = ofi_increments(df.bb, df.bq, df.ba, df.aq)
    t = df.t.to_numpy(float)
    depth = ((df.bq + df.aq) / 2).to_numpy(float)
    for h in ofi_h:
        s = trailing_sum(t, e, h)
        n = trailing_sum(t, np.ones(len(t)), h)
        dm = trailing_sum(t, np.nan_to_num(depth), h) / np.maximum(n, 1)
        df['ofi_%g' % h] = np.where(dm > 0, s / dm, 0.0)
    return df


# ------------------------------------------------------------------------------------------- data
def step_windows():
    """Our STEP books -> list of window frames (t, bb, ba, bq, aq, slug, date, up_won)."""
    out = []
    for fn, wf in STEP_FILES:
        if not os.path.exists(fn):
            continue
        op = gzip.open(wf, 'rt') if wf.endswith('.gz') else open(wf)
        won = {w['id_slug']: w['out_up_won'] == 'True' for w in csv.DictReader(op)
               if w.get('out_up_won') in ('True', 'False')}
        d = pd.read_csv(fn, usecols=['slug', 't', 'bid', 'ask', 'bid_shares', 'ask_shares', 'why'],
                        low_memory=False)
        d = d[d.why != 'SYNTHETIC_VENUE_FINAL']
        for c in ('t', 'bid', 'ask', 'bid_shares', 'ask_shares'):
            d[c] = pd.to_numeric(d[c], errors='coerce')
        d = d.dropna(subset=['t', 'bid', 'ask', 'bid_shares', 'ask_shares'])
        d = d[(d.bid > 0) & (d.ask < 1) & (d.bid < d.ask)]
        for slug, g in d.groupby('slug'):
            if slug not in won:
                continue
            g = g.sort_values('t', kind='stable').rename(columns=dict(bid='bb', ask='ba', bid_shares='bq',
                                                                      ask_shares='aq'))
            g = g[['t', 'bb', 'ba', 'bq', 'aq']].reset_index(drop=True)
            g['slug'], g['date'], g['up_won'] = slug, slug[18:28], won[slug]
            out.append(g)
    return out


def tape_window(slug, l2, up_won, levels=5, grid_s=1.0, t_lo=0.0, t_hi=300.0):
    """PMData / synthetic tape -> feature frame on every OPEN valid book row (UP view), plus a 1 s grid frame."""
    import hbt_adapter as A
    bf, rep = A.book_frame(l2, 'UP', levels=levels)
    if len(bf) == 0:
        return None, None
    bf = bf[bf.flag.isin(['OK'])].copy()
    start = pd.Timestamp('%sT%s:%s:00Z' % (slug[-16:-6], slug[-5:-3], slug[-3:-1])).value
    bf['t'] = (bf.exch_ns - start) / 1e9
    bf = bf[(bf.t >= t_lo - 60) & (bf.t <= t_hi + 60)].reset_index(drop=True)
    if len(bf) < 3:
        return None, None
    f = add_features(bf, levels=[3, levels])
    grid = np.arange(max(t_lo, 1.0), t_hi - 1e-9, grid_s)
    idx = np.searchsorted(f.t.to_numpy(), grid, side='right') - 1
    ok = idx >= 0
    g = f.iloc[idx[ok]].copy()
    g['t'] = grid[ok]
    g['slug'], g['date'], g['up_won'] = slug, slug[-16:-6], up_won
    return f.assign(slug=slug, date=slug[-16:-6], up_won=up_won), g.reset_index(drop=True)


# ------------------------------------------------------------------------------------------- tests
def future_targets(frames, horizons, grid=None):
    """Rows (one per observation) with features and mid at t+h (as-of)."""
    rows = []
    for f in frames:
        t = f.t.to_numpy(float)
        m = f.mid.to_numpy(float)
        g = f if grid is None else grid
        r = g.copy()
        for h in horizons:
            if h == 'next':
                r['fut_next'] = np.append(m[1:], np.nan) if grid is None else np.nan
            else:
                r['fut_%g' % h] = asof(t, m, g.t.to_numpy(float) + h)
                r.loc[g.t.to_numpy(float) + h > t[-1], 'fut_%g' % h] = np.nan
        rows.append(r)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def ols(X, y):
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return beta


def eval_future_mid(train, test, horizons, ofi_col='ofi_5'):
    out = {}
    for h in horizons:
        col = 'fut_%s' % (h if isinstance(h, str) else '%g' % h)
        tr = train.dropna(subset=[col, 'micro', 'mid', ofi_col])
        te = test.dropna(subset=[col, 'micro', 'mid', ofi_col])
        if len(tr) < 20 or len(te) < 20:
            out[col] = dict(n_test=len(te), note='too few rows')
            continue
        Xtr = np.c_[tr.micro - tr.mid, tr[ofi_col]]
        beta = ols(Xtr, (tr[col] - tr.mid).to_numpy())
        Xte = np.c_[te.micro - te.mid, te[ofi_col]]
        dy = (te[col] - te.mid).to_numpy()
        pred = Xte @ beta
        mse0 = float(np.mean(dy ** 2))
        out[col] = dict(n_train=len(tr), n_test=len(te), mae_mid=float(np.mean(np.abs(dy))),
                        mae_micro=float(np.mean(np.abs(te[col] - te.micro))),
                        r2_oos_fit=float(1 - np.mean((dy - pred) ** 2) / mse0) if mse0 > 0 else None,
                        r2_oos_micro_only=float(1 - np.mean((dy - (te.micro - te.mid).to_numpy()) ** 2) / mse0)
                        if mse0 > 0 else None,
                        beta_micro=float(beta[0]), beta_ofi=float(beta[1]),
                        corr_micro_dmid=float(np.corrcoef(te.micro - te.mid, dy)[0, 1])
                        if np.std(dy) > 0 and np.std(te.micro - te.mid) > 0 else None)
    return out


def _logit(p):
    p = np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def fit_logistic(X, y, iters=200, l2=1e-3):
    X = np.c_[np.ones(len(X)), X]
    w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        g = X.T @ (p - y) / len(y) + l2 * w
        H = (X.T * (p * (1 - p))) @ X / len(y) + l2 * np.eye(len(w))
        w -= np.linalg.solve(H, g)
    return w


def eval_settlement(train, test, buckets=((0, 60), (60, 120), (120, 180), (180, 240), (240, 300)), ofi_col='ofi_5'):
    out = {}
    tr = train.dropna(subset=['mid', 'micro', ofi_col])
    te = test.dropna(subset=['mid', 'micro', ofi_col])
    feats = lambda d: np.c_[_logit(d.mid), (d.micro - d.mid) * 10, d[ofi_col]]
    if len(tr) < 50 or len(te) < 20:
        return dict(note='too few rows')
    w = fit_logistic(feats(tr), tr.up_won.astype(float).to_numpy())
    for lo, hi in buckets:
        d = te[(te.t >= lo) & (te.t < hi)]
        if len(d) < 10:
            continue
        y = d.up_won.astype(float).to_numpy()
        pf = 1 / (1 + np.exp(-(np.c_[np.ones(len(d)), feats(d)] @ w)))
        out['%d-%d' % (lo, hi)] = dict(n=len(d), windows=int(d.slug.nunique()),
                                       brier_mid=float(np.mean((d.mid - y) ** 2)),
                                       brier_micro=float(np.mean((d.micro - y) ** 2)),
                                       brier_fit=float(np.mean((pf - y) ** 2)))
    return out


def own_signal(side, mid, mic, ofi):
    s = 1.0 if side == 'UP' else -1.0
    return s * (mic - mid), s * ofi


def attempts_with_signal(frames):
    """Canonical attempts (resting makers) joined to the STEP book at placement (exact t match per slug)."""
    if not os.path.exists(ATTEMPTS):
        return pd.DataFrame()
    a = pd.read_csv(ATTEMPTS)
    a = a[(a.outcome != 'REJECT') & (~a.taker.astype(bool))].copy()
    by = {f.slug.iloc[0]: f for f in frames}
    sig, sofi, mids = [], [], []
    for r in a.itertuples():
        f = by.get(r.slug)
        if f is None:
            sig.append(np.nan); sofi.append(np.nan); mids.append(np.nan)
            continue
        i = int(np.searchsorted(f.t.to_numpy(), r.t_place + 1e-6, side='right')) - 1
        if i < 0:
            sig.append(np.nan); sofi.append(np.nan); mids.append(np.nan)
            continue
        x = f.iloc[i]
        s1, s2 = own_signal(r.side, x.mid, x.micro, x.ofi_5)
        sig.append(s1); sofi.append(s2); mids.append(x.mid if r.side == 'UP' else 1 - x.mid)
    a['sig_micro'], a['sig_ofi'], a['own_mid_place'] = sig, sofi, mids
    a['date'] = a.slug.str[18:28]
    a['filled'] = a.outcome.str.startswith('FILL')
    # `won` in the attempt table is the outcome of the ORDER's side
    a['won_side'] = a.won.astype(str).eq('True')
    a['pnl'] = np.where(a.filled, a.filled_qty * (a.won_side.astype(float) - a.fill_px.fillna(0)), 0.0)
    a['usd'] = np.where(a.filled, a.filled_qty * a.fill_px.fillna(0), 0.0)
    return a.dropna(subset=['sig_micro'])


def eval_markout(att, test_from):
    """(c) fills only: own-side signal at the placement STEP vs settlement markout (won - px)."""
    f = att[att.filled].copy()
    f['mk'] = f.won_side.astype(float) - f.fill_px
    tr, te = f[f.date < test_from], f[f.date >= test_from]
    out = dict(n_train=len(tr), n_test=len(te))
    if len(tr) < 30 or len(te) < 30:
        return dict(out, note='too few fills')
    for col in [c for c in ('sig_micro', 'sig_ofi') if c in f]:
        q = np.nanquantile(tr[col], [1 / 3, 2 / 3])
        lo, mid_, hi = te[te[col] <= q[0]], te[(te[col] > q[0]) & (te[col] <= q[1])], te[te[col] > q[1]]
        out[col] = dict(corr_test=float(np.corrcoef(te[col], te.mk)[0, 1]) if te[col].std() > 0 else None,
                        terciles_train=[float(x) for x in q],
                        mk_low=float(lo.mk.mean()) if len(lo) else None, n_low=len(lo),
                        mk_mid=float(mid_.mk.mean()) if len(mid_) else None, n_mid=len(mid_),
                        mk_high=float(hi.mk.mean()) if len(hi) else None, n_high=len(hi))
    out['mk_all_test'] = float(te.mk.mean())
    return out


def eval_selection(att, test_from, col='sig_micro', n_random=2000, seed=0):
    """(d) keep attempts with signal >= theta; theta = 0 (pre-specified) and the train-best of a small grid."""
    tr, te = att[att.date < test_from], att[att.date >= test_from]
    if len(tr) < 50 or len(te) < 30:
        return dict(note='too few attempts')
    grid = np.nanquantile(tr[col], [0.1, 0.25, 0.4, 0.5, 0.6, 0.75])
    best, best_v = None, -1e9
    for th in grid:
        k = tr[tr[col] >= th]
        if k.usd.sum() > 0 and len(k) >= 0.25 * len(tr):
            v = k.pnl.sum() / k.usd.sum()
            if v > best_v:
                best, best_v = th, v
    rng = np.random.default_rng(seed)
    out = dict(n_train=len(tr), n_test=len(te), test_all=dict(n=len(te), pnl=float(te.pnl.sum()),
                                                              usd=float(te.usd.sum()),
                                                              net_per_usd=float(te.pnl.sum() / te.usd.sum())
                                                              if te.usd.sum() else None))
    for name, th in (('theta0', 0.0), ('theta_train', best)):
        if th is None:
            continue
        k = te[te[col] >= th]
        n = len(k)
        if n == 0 or n == len(te):
            out[name] = dict(theta=float(th), n_kept=n)
            continue
        npu = k.pnl.sum() / k.usd.sum() if k.usd.sum() else 0.0
        rnd = []
        pnl, usd = te.pnl.to_numpy(), te.usd.to_numpy()
        for _ in range(n_random):
            idx = rng.choice(len(te), n, replace=False)
            u = usd[idx].sum()
            rnd.append(pnl[idx].sum() / u if u else 0.0)
        rnd = np.array(rnd)
        out[name] = dict(theta=float(th), n_kept=n, pnl=float(k.pnl.sum()), usd=float(k.usd.sum()),
                         net_per_usd=float(npu), random_mean=float(rnd.mean()),
                         random_p95=float(np.quantile(rnd, 0.95)), pct_random_below=float((rnd < npu).mean()))
        if 'slug' in te:
            #: attempts within a window share its settlement: the i.i.d. random baseline above overstates
            #: significance. Window-cluster bootstrap of (kept net/$ - all net/$) on the test windows.
            keep = (te[col] >= th).to_numpy()
            sl = te.slug.to_numpy()
            ws = np.unique(sl)
            per = {w: (pnl[(sl == w) & keep].sum(), usd[(sl == w) & keep].sum(), pnl[sl == w].sum(),
                       usd[sl == w].sum()) for w in ws}
            diffs = []
            for _ in range(2000):
                b = rng.choice(ws, len(ws), replace=True)
                a = np.array([per[w] for w in b])
                if a[:, 1].sum() > 0 and a[:, 3].sum() > 0:
                    diffs.append(a[:, 0].sum() / a[:, 1].sum() - a[:, 2].sum() / a[:, 3].sum())
            diffs = np.array(diffs)
            out[name].update(test_windows=int(len(ws)), diff_vs_all=float(npu - (pnl.sum() / usd.sum())),
                             window_boot_ci95=[float(np.quantile(diffs, .025)), float(np.quantile(diffs, .975))],
                             window_boot_p_le0=float((diffs <= 0).mean()))
    return out


# ------------------------------------------------------------------------------------------- drivers
def run_steps(test_from='2026-12-05'):
    W = [add_features(f, ofi_h=(6.0, 30.0)).assign(slug=f.slug.iloc[0], date=f.date.iloc[0],
                                                   up_won=f.up_won.iloc[0]) for f in step_windows()]
    for f in W:
        f['ofi_5'] = f['ofi_6']          # one STEP back (~5.5 s): the L1 OFI between consecutive STEPs
    rows = future_targets(W, ['next', 30.0, 60.0])
    tr, te = rows[rows.date < test_from], rows[rows.date >= test_from]
    res = dict(source='STEP books (our lane, L1, ~5.5 s)', test_from=test_from,
               windows_train=int(tr.slug.nunique()), windows_test=int(te.slug.nunique()),
               dates_train=sorted(tr.date.unique()), dates_test=sorted(te.date.unique()))
    res['a_future_mid'] = eval_future_mid(tr, te, ['next', 30.0, 60.0])
    res['b_settlement'] = eval_settlement(tr, te)
    att = attempts_with_signal(W)
    res['attempts'] = dict(n=len(att), filled=int(att.filled.sum()) if len(att) else 0)
    if len(att):
        res['c_markout'] = eval_markout(att, test_from)
        res['d_selection_micro'] = eval_selection(att, test_from, 'sig_micro')
        res['d_selection_ofi'] = eval_selection(att, test_from, 'sig_ofi')
        cur = att[att.current_build.astype(bool)]
        res['d_selection_micro_current_build'] = eval_selection(cur, test_from, 'sig_micro')
    return res


def run_tape(windows, test_from):
    """windows: list of (slug, l2, trades, up_won or None). Settlement for None is inferred from the final book
    (hbt_benchmark.infer_settlement; AMBIGUOUS windows are dropped from (b)-(d)).
    (a)/(b) on a 1 s grid of every OPEN two-sided book. (c)/(d) on VIRTUAL post-only touch buys (both sides, every
    1 s in [0, 270) s, live 0.174 s later, back of the displayed queue; fill = queue consumed by trades at our price
    or a trade through it, within 30 s; hbt_benchmark.virtual_queue_table), with the own-side signal at placement."""
    import hbt_adapter as A
    import hbt_benchmark as B
    G, V = [], []
    for slug, l2, tr, up in windows:
        start = pd.Timestamp('%sT%s:%s:00Z' % (slug[-16:-6], slug[-5:-3], slug[-3:-1])).value
        ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * A.NS, t_to_ns=start + 330 * A.NS)
        if up is None:
            ltp = float(tr.sort_values('timestamp', kind='stable').price.iloc[-1]) if tr is not None and len(tr) else None
            up, _lab = B.infer_settlement(B.Path(applied), start, ltp)
        f, g = tape_window(slug, l2, up)
        if g is None:
            continue
        G.append(g)
        if up is None or tr is None:
            continue
        vr = [r for r in B.virtual_queue_table(applied, A.normalize_trades(tr, 'UP'), start, horizons=(30.0,),
                                               gaps=(0,), up_won=up)]
        ft = f.t.to_numpy(float)
        for r in vr:
            i = int(np.searchsorted(ft, r['t'] + 0.174, side='right')) - 1
            if i < 0 or f.flag.iloc[i] != 'OK':
                continue
            x = f.iloc[i]
            s1, s2 = own_signal(r['side'], x.mid, x.micro, x.ofi_5)
            sd = own_signal(r['side'], x.mid, x.micro_d5, 0.0)[0] if 'micro_d5' in f else np.nan
            px = (x.bb if r['side'] == 'UP' else 1 - x.ba)
            won = float((r['side'] == 'UP') == up)
            V.append(dict(slug=slug, date=slug[-16:-6], side=r['side'], t=r['t'], sig_micro=s1, sig_ofi=s2,
                          sig_micro_d5=sd, filled=bool(r['ra_fill']), mech=r['mech'], fill_px=px, filled_qty=0.07,
                          won_side=bool(won), mk30=r['mk30']))
    rows = future_targets(G, [1.0, 5.0, 30.0], grid=None)
    if test_from is None:                 # default: the last UTC date is the test set
        test_from = sorted(rows.date.unique())[-1]
    tr_, te = rows[rows.date < test_from], rows[rows.date >= test_from]
    res = dict(source='event tape, 1 s grid', test_from=test_from, windows_train=int(tr_.slug.nunique()),
               windows_test=int(te.slug.nunique()), dates_train=sorted(tr_.date.unique()),
               dates_test=sorted(te.date.unique()))
    res['a_future_mid'] = eval_future_mid(tr_, te, [1.0, 5.0, 30.0])
    res['a_future_mid_ofi1'] = eval_future_mid(tr_, te, [1.0, 5.0], ofi_col='ofi_1')
    for n in (3, 5):
        c = 'micro_d%d' % n
        if c in te:
            for h in (1, 5, 30):
                d = te.dropna(subset=['fut_%d' % h, c])
                res['a_mae_fut%ds_%s' % (h, c)] = float(np.mean(np.abs(d['fut_%d' % h] - d[c]))) if len(d) else None
    res['b_settlement'] = eval_settlement(tr_.dropna(subset=['up_won']), te.dropna(subset=['up_won']))
    if V:
        v = pd.DataFrame(V)
        v['pnl'] = np.where(v.filled, v.filled_qty * (v.won_side.astype(float) - v.fill_px), 0.0)
        v['usd'] = np.where(v.filled, v.filled_qty * v.fill_px, 0.0)
        res['virtual'] = dict(n=len(v), filled=int(v.filled.sum()),
                              through_share=float((v.mech == 'through').sum() / max(1, v.filled.sum())))
        res['c_markout_virtual'] = eval_markout(v, test_from)
        res['c_markout_virtual_d5'] = eval_markout(v.assign(sig_micro=v.sig_micro_d5).dropna(subset=['sig_micro']),
                                                   test_from)
        res['d_selection_virtual_micro'] = eval_selection(v, test_from, 'sig_micro')
        res['d_selection_virtual_ofi'] = eval_selection(v, test_from, 'sig_ofi')
        res['d_selection_virtual_micro_d5'] = eval_selection(v.dropna(subset=['sig_micro_d5']), test_from,
                                                             'sig_micro_d5')
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=('steps', 'tape', 'smoke'))
    ap.add_argument('--dir', default=os.path.join(ROOT, 'data', 'pmdata'))
    ap.add_argument('--test-from', default=None)
    ap.add_argument('--json')
    a = ap.parse_args()
    sys.path.insert(0, HERE)
    if a.mode == 'steps':
        res = run_steps(a.test_from or '2026-12-05')
    elif a.mode == 'smoke':
        import synth_tape
        W = []
        for k, d in enumerate(('2026-11-10', '2026-11-11', '2026-11-12')):
            W += [(s, l2, tr, info['settle_up']) for s, l2, tr, info in synth_tape.day(d, n=4, seed=k + 1)]
        res = run_tape(W, a.test_from or '2026-11-12')
        res['source'] = 'SYNTHETIC tape (not market data)'
    else:
        import hbt_benchmark as B
        res = run_tape(B.pmdata_windows(a.dir), a.test_from)
    print(json.dumps(res, indent=1, default=float))
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)), exist_ok=True)
        with open(a.json, 'w') as fh:
            json.dump(res, fh, indent=1, default=float)


if __name__ == '__main__':
    main()
