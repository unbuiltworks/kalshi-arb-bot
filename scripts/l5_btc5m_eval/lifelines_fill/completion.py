"""Sequence completion: P(pair the inventory held after a first leg / an extension before the window ends), and
the out-of-time economic attribution of extension lots by that probability.

STATE = every venue-confirmed fill that grows |UP - DOWN| (FIRST leg from flat, or EXT while holding). Target:
the light side reaches the heavy quantity held right after that fill (the pair is completed) by the end of the
window. Time scale: seconds since the state; the end of the window is administrative censoring at T_END - t0
(a fixed horizon, not a policy competitor), with t0 (time in window) as a covariate. (A window-time scale with
left truncation was tried first: lifelines' baseline hazard does not honour entry times there, so its absolute
probabilities were wrong although the ranking was not; the since-state scale needs no truncation.)
Covariates at the state (all knowable then): kind (FIRST/EXT), imbalance qty, completion distance = ticks the
light-side maker must rest BELOW its own bid to keep pair cost <= 0.96 (0 when the touch is already cheap enough),
time in window, number of growing fills so far. Window-clustered robust SE.
P(complete by end | x, t0) = 1 - exp(-H0(T_END - t0) * exp(x'b)).
Out-of-time: fitted on TRAIN states (windows < 2026-12-05 12:00Z) only; test Brier / log-loss / AUC / calibration
against base-rate baselines (train rate by kind; by kind x distance bucket).
ECONOMIC ATTRIBUTION (settlement-only, fees were 0 on every fill): each extension lot of the FIFO lot lens
(net_per_dollar/sequence_lens.py: EXT_TRAJ is the -2.83c/$) gets the train-fitted P of the state its fill created;
TEST lots are bucketed at the TRAIN terciles of P; per bucket: lots, capital, settled P&L per $ (window bootstrap
CI), split into matched-pair and residual parts. No rule is fitted or tuned here.
usage: python3 -I completion.py [--json out.json]
"""
import argparse, collections, json, math, os, sys, warnings
import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import attempts as AT  # noqa: E402
import common as CMN  # noqa: E402
import data  # noqa: E402
from lifelines import CoxPHFitter  # noqa: E402

warnings.filterwarnings('ignore')
T_END = 300.0
PAIR_TARGET = 0.96
OTHER = {'UP': 'DOWN', 'DOWN': 'UP'}
REC = ('RECOVERY_MAKER', 'STRADDLE_COMPLETING_CROSS')
f = data.f


def step_at(rows, t):
    """last STEP with t <= fill t and a usable book."""
    best = None
    for r in rows:
        tt = f(r['t'])
        if tt is None or tt > t + 1e-6:
            break
        if f(r['bid']) is not None and f(r['ask']) is not None:
            best = r
    return best


def states_for_window(slug, F, rows):
    inv = {'UP': 0.0, 'DOWN': 0.0}
    cost = {'UP': 0.0, 'DOWN': 0.0}
    out = []
    n_grow = 0
    for i, x in enumerate(F):
        s, q, p = x['side'], x['q'], x['p']
        b = inv['UP'] - inv['DOWN']
        flat = inv['UP'] <= 1e-9 and inv['DOWN'] <= 1e-9
        inv[s] += q
        cost[s] += q * p
        a = inv['UP'] - inv['DOWN']
        if abs(a) <= abs(b) + 1e-9:
            continue
        n_grow += 1
        heavy = 'UP' if a > 0 else 'DOWN'
        light = OTHER[heavy]
        target = inv[heavy]
        lq, t_done = inv[light], None
        for y in F[i + 1:]:
            if y['side'] == light:
                lq += y['q']
                if lq >= target - 1e-9:
                    t_done = y['t']
                    break
        avg_h = cost[heavy] / inv[heavy]
        r = step_at(rows, x['t'])
        lb = None
        if r is not None:
            ob, _oa = AT.own_book(f(r['bid']), f(r['ask']), light)
            lb = ob
        gap = None if lb is None else max(0, math.ceil(round((avg_h + lb - PAIR_TARGET) / AT.TICK, 6)))
        # the same state priced at the PLACING STEP (decision time): this order assumed filled at its limit, the
        # light side's own bid as the decision STEP showed it
        tp = x.get('t_place')
        rp = step_at(rows, tp) if tp is not None else None
        lbp = None if rp is None else AT.own_book(f(rp['bid']), f(rp['ask']), light)[0]
        gap_p = None if lbp is None else max(0, math.ceil(round((avg_h + lbp - PAIR_TARGET) / AT.TICK, 6)))
        out.append(dict(slug=slug, i=i, t0=x['t'], kind='FIRST' if flat else 'EXT', heavy=heavy,
                        imb_qty=abs(a), heavy_qty=target, avg_heavy=avg_h, light_bid=lb, gap_ticks=gap,
                        n_grow=n_grow, done=int(t_done is not None), t_done=t_done, t_place=tp, gap_place=gap_p,
                        opening_order=bool(x.get('opening_order')), size_why=x.get('size_why'),
                        step_why=x.get('step_why')))
    return out


def build_states():
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    S = []
    for s in WIN:
        S += states_for_window(s, FW.get(s, []), STEPS.get(s, []))
    d = pd.DataFrame(S)
    d['split'] = np.where(d['slug'].str[-16:] >= AT.SPLIT, 'test', 'train')
    return d, FW, WIN


def design(d):
    X = pd.DataFrame(index=d.index)
    X['kind_EXT'] = (d['kind'] == 'EXT').astype(float)
    X['gap_ticks'] = d['gap_ticks'].fillna(d['gap_ticks'].median()).clip(0, 30)
    X['gap_missing'] = d['gap_ticks'].isna().astype(float)
    X['imb_qty'] = d['imb_qty']
    X['t0_min'] = d['t0'] / 60.0
    X['n_grow'] = d['n_grow'].clip(upper=10)
    return X.loc[:, X.std() > 0] if len(X) > 1 else X


def fit_cox(d):
    X = design(d)
    df = X.copy()
    df['T'] = np.where(d['done'] == 1, d['t_done'], T_END).astype(float) - d['t0'].astype(float)
    df['T'] = np.maximum(df['T'], 0.01)
    df['E'] = d['done'].astype(int)
    df['slug'] = d['slug']
    cph = CoxPHFitter(penalizer=0.01)
    cph.fit(df, duration_col='T', event_col='E', cluster_col='slug')
    return cph, list(X.columns)


def predict(cph, cols, d):
    X = design(d).reindex(columns=cols, fill_value=0.0)
    ph = cph.predict_partial_hazard(X).values.ravel()
    H = cph.baseline_cumulative_hazard_.iloc[:, 0]
    idx = H.index.values

    def Hat(t):
        j = np.searchsorted(idx, t, side='right') - 1
        return float(H.values[j]) if j >= 0 else 0.0
    return np.array([1 - math.exp(-Hat(T_END - t0) * h) for t0, h in zip(d['t0'], ph)])


def auc(y, p):
    y, p = np.asarray(y), np.asarray(p)
    pos, neg = p[y == 1], p[y == 0]
    if not len(pos) or not len(neg):
        return None
    return float(((pos[:, None] > neg[None, :]).sum() + 0.5 * (pos[:, None] == neg[None, :]).sum()) / (len(pos) * len(neg)))


def score(y, p):
    y = np.asarray(y, float)
    pc = np.clip(np.asarray(p, float), 0.01, 0.99)
    return dict(n=int(len(y)), obs=float(y.mean()), pred=float(np.mean(p)), brier=float(np.mean((pc - y) ** 2)),
                logloss=float(-np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))), auc=auc(y, p))


def gap_bucket(g):
    if g is None or (isinstance(g, float) and math.isnan(g)):
        return 'NA'
    return '0' if g == 0 else ('1-4' if g <= 4 else '5+')


# ------------------------------------------------------------------ FIFO lot lens (sequence_lens.py, FIFO)
def lots(F):
    Q = {'UP': [], 'DOWN': []}
    L = []
    for i, x in enumerate(F):
        s, o, q, p = x['side'], OTHER[x['side']], x['q'], x['p']
        while q > 1e-9 and Q[o]:
            lot = Q[o][0]
            n = min(q, lot['rem'])
            lot['matched'].append((n, lot['p'] + p))
            lot['rem'] -= n
            q -= n
            if lot['rem'] <= 1e-9:
                Q[o].remove(lot)
        if q > 1e-9:
            c = 'REC' if x.get('step_why') in REC else ('OPEN' if x.get('opening_order') else (
                'EXT_TRAJ' if x.get('size_why') == 'TRAJECTORY_ADD' else 'EXT_OTHER'))
            lot = dict(cls=c, i=i, p=p, q=q, rem=q, won=1.0 if x['won'] else 0.0, matched=[])
            Q[s].append(lot)
            L.append(lot)
    for lot in L:
        lot['pnl_matched'] = sum(n * (1 - pc) for n, pc in lot['matched'])
        lot['pnl_resid'] = lot['rem'] * (lot['won'] - lot['p'])
        lot['pnl'] = lot['pnl_matched'] + lot['pnl_resid']
        lot['cap'] = lot['q'] * lot['p'] + sum(n * (pc - lot['p']) for n, pc in lot['matched'])
        lot['matched_frac'] = 1 - lot['rem'] / lot['q']
    return L


def attribution(d, FW, WIN, cph, cols, B=2000, at='fill'):
    """at='fill': P from the state the fill created; at='place': the same model on the state as the PLACING STEP
    priced it (decision time: placement time, the light bid then, this order assumed filled at its limit)."""
    d = d.copy()
    if at == 'place':
        dp = d.copy()
        ok = dp['t_place'].notna()
        dp.loc[ok, 't0'] = dp.loc[ok, 't_place']
        dp['gap_ticks'] = dp['gap_place']
        d['p'] = predict(cph, cols, dp)
    else:
        d['p'] = predict(cph, cols, d)
    pmap = {(r.slug, r.i): r.p for r in d.itertuples()}
    tr = d[(d['split'] == 'train') & (d['kind'] == 'EXT')]['p']
    q1, q2 = float(np.quantile(tr, 1 / 3)), float(np.quantile(tr, 2 / 3))
    rows = []
    for s in WIN:
        for lot in lots(FW.get(s, [])):
            lot['slug'] = s
            lot['split'] = 'test' if s[-16:] >= AT.SPLIT else 'train'
            lot['p_complete'] = pmap.get((s, lot['i']))
            rows.append(lot)
    L = pd.DataFrame(rows)
    L['bucket'] = np.where(L['p_complete'].isna(), 'NA', np.where(L['p_complete'] < q1, 'LOW', np.where(L['p_complete'] < q2, 'MID', 'HIGH')))
    res = dict(train_terciles=[q1, q2], cells={})
    allw = {sp: [s for s in WIN if (('test' if s[-16:] >= AT.SPLIT else 'train') == sp)] for sp in ('train', 'test')}
    allw['all'] = list(WIN)
    for sp in ('all', 'train', 'test'):
        Ls = L if sp == 'all' else L[L['split'] == sp]
        for cl in ('OPEN', 'EXT_TRAJ', 'EXT_OTHER', 'EXT'):
            sel = Ls[Ls['cls'].isin(['EXT_TRAJ', 'EXT_OTHER'])] if cl == 'EXT' else Ls[Ls['cls'] == cl]
            for bk in ('ALL', 'LOW', 'MID', 'HIGH'):
                g = sel if bk == 'ALL' else sel[sel['bucket'] == bk]
                if not len(g):
                    continue
                pw = {s: (gg['pnl'].sum(), gg['cap'].sum()) for s, gg in g.groupby('slug')}
                r, lo, hi = CMN.ratio_boot(pw, allw[sp], B=B)
                pm = {s: (gg['pnl_matched'].sum(), gg['cap'].sum()) for s, gg in g.groupby('slug')}
                prr = {s: (gg['pnl_resid'].sum(), gg['cap'].sum()) for s, gg in g.groupby('slug')}
                res['cells']['%s|%s|%s' % (sp, cl, bk)] = dict(
                    lots=int(len(g)), windows=int(g['slug'].nunique()), capital=float(g['cap'].sum()),
                    pnl=float(g['pnl'].sum()), per_usd=r, ci=[lo, hi],
                    matched_per_usd=CMN.ratio_boot(pm, allw[sp], B=200)[0], resid_per_usd=CMN.ratio_boot(prr, allw[sp], B=200)[0],
                    matched_frac=float((g['matched_frac'] * g['q']).sum() / g['q'].sum()),
                    mean_p=float(g['p_complete'].mean()) if g['p_complete'].notna().any() else None)
    return res, L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json')
    ap.add_argument('--boot', type=int, default=2000)
    A = ap.parse_args()
    d, FW, WIN = build_states()
    out = dict(states={sp: {k: int(v) for k, v in d[d['split'] == sp]['kind'].value_counts().items()} for sp in ('train', 'test')})
    print('== completion states: %d (train %d / test %d); completed by end: FIRST %.3f EXT %.3f' % (
        len(d), (d['split'] == 'train').sum(), (d['split'] == 'test').sum(),
        d[d['kind'] == 'FIRST']['done'].mean(), d[d['kind'] == 'EXT']['done'].mean()))
    print('  completion rate by kind x distance bucket (all current-build windows; n):')
    d['gb'] = d['gap_ticks'].map(gap_bucket)
    t = d.groupby(['kind', 'gb'])['done'].agg(['mean', 'size'])
    print(t.round(3).to_string())
    out['by_kind_gap'] = {'%s|%s' % k: dict(rate=float(v['mean']), n=int(v['size'])) for k, v in t.iterrows()}
    tr, te = d[d['split'] == 'train'], d[d['split'] == 'test']
    cph, cols = fit_cox(tr)
    s = cph.summary
    out['cox_train'] = {c: dict(hr=float(s.loc[c, 'exp(coef)']), coef=float(s.loc[c, 'coef']),
                                se_cluster=float(s.loc[c, 'se(coef)']), p=float(s.loc[c, 'p'])) for c in s.index}
    print('\n== completion hazard (Cox, time since state, censored at window end, train only, cluster SE)')
    for c, v in out['cox_train'].items():
        print('  %-12s HR %.3f coef %+.3f se %.3f p %.3g' % (c, v['hr'], v['coef'], v['se_cluster'], v['p']))
    p_te = predict(cph, cols, te)
    base_k = tr.groupby('kind')['done'].mean().to_dict()
    base_kg = tr.groupby(['kind', 'gb'])['done'].mean().to_dict()
    p_b1 = te['kind'].map(base_k).fillna(tr['done'].mean()).values
    p_b2 = np.array([base_kg.get((k, g), base_k.get(k, tr['done'].mean())) for k, g in zip(te['kind'], te['gb'])])
    out['test'] = {}
    print('\n== OUT-OF-TIME (train-fitted) P(complete pair before end), test states')
    for nm, p in (('hazard_model', p_te), ('base_by_kind', p_b1), ('base_by_kind_gap', p_b2)):
        for kind in ('ALL', 'FIRST', 'EXT'):
            m = np.ones(len(te), bool) if kind == 'ALL' else (te['kind'] == kind).values
            sc = score(te['done'].values[m], p[m])
            out['test']['%s|%s' % (nm, kind)] = sc
            print('  %-17s %-5s n %3d obs %.3f pred %.3f brier %.4f logloss %.4f auc %s' % (
                nm, kind, sc['n'], sc['obs'], sc['pred'], sc['brier'], sc['logloss'],
                '%.3f' % sc['auc'] if sc['auc'] is not None else 'NA'))
    # calibration of the hazard model on test EXT states
    m = (te['kind'] == 'EXT').values
    cal = []
    for lo, hi in ((0, .6), (.6, .8), (.8, .9), (.9, 1.01)):
        k = m & (p_te >= lo) & (p_te < hi)
        if k.sum():
            cal.append(dict(bin='%.1f-%.1f' % (lo, min(hi, 1)), n=int(k.sum()), pred=float(p_te[k].mean()),
                            obs=float(te['done'].values[k].mean())))
    out['test_calibration_EXT'] = cal
    print('  calibration (test EXT): ' + '; '.join('%s n %d pred %.2f obs %.2f' % (c['bin'], c['n'], c['pred'], c['obs']) for c in cal))
    # export the train-fitted completion model (coefficients, centring means, baseline cumulative hazard grid)
    H = cph.baseline_cumulative_hazard_.iloc[:, 0]
    grid = np.arange(0, T_END + 1, 1.0)
    H0 = [float(H.values[np.searchsorted(H.index.values, g, side='right') - 1]) if (H.index.values <= g).any() else 0.0
          for g in grid]
    json.dump(dict(version='btc5m-completion-v1', split=AT.SPLIT, n_train_states=int(len(tr)), covariates=cols,
                   coef={c: float(cph.params_[c]) for c in cols}, centre={c: float(v) for c, v in cph._norm_mean.items()},
                   t_end=T_END, pair_target=PAIR_TARGET, H0_grid_s=list(grid), H0=H0,
                   doc='P(pair the heavy qty held after an inventory-growing fill by the window end) = '
                       '1 - exp(-H0(T_END - t0) * exp(sum_c coef_c * (x_c - centre_c))); covariates per completion.design(): '
                       'kind_EXT, gap_ticks (light-side ticks below own bid needed for pair cost <= 0.96, clipped 0..30), '
                       'gap_missing, imb_qty, t0_min, n_grow (clipped 10). Fitted on train windows only.'),
              open(os.path.join(AT.OUT, 'completion_model_train.json'), 'w'), indent=1)
    # economic attribution
    res, L = attribution(d, FW, WIN, cph, cols, B=A.boot)
    out['attribution'] = res
    res_p, _Lp = attribution(d, FW, WIN, cph, cols, B=A.boot, at='place')
    out['attribution_at_placement'] = res_p
    print('\n== EXTENSION LOTS, P priced at the PLACING STEP (decision time), test windows only')
    for key, c in res_p['cells'].items():
        sp, cl, bk = key.split('|')
        if sp != 'test' or cl not in ('EXT', 'EXT_TRAJ'):
            continue
        print('  %-5s %-8s %-4s lots %4d w %3d cap %6.3f pnl %+.4f per$ %+6.2fc [%+.2f,%+.2f] | matched %+.2fc resid %+.2fc | '
              'paired frac %.2f | mean P %s' % (sp, cl, bk, c['lots'], c['windows'], c['capital'], c['pnl'], 100 * c['per_usd'],
                                                100 * c['ci'][0], 100 * c['ci'][1], 100 * c['matched_per_usd'], 100 * c['resid_per_usd'],
                                                c['matched_frac'], '%.3f' % c['mean_p'] if c['mean_p'] is not None else 'NA'))
    print('\n== EXTENSION LOTS by train-fitted completion probability (FIFO lot lens; settled P&L per $, fees 0)')
    print('  train tercile cut points of P(complete | EXT state): %.3f / %.3f' % tuple(res['train_terciles']))
    for key, c in res['cells'].items():
        sp, cl, bk = key.split('|')
        if cl in ('EXT_OTHER',):
            continue
        print('  %-5s %-8s %-4s lots %4d w %3d cap %6.3f pnl %+.4f per$ %+6.2fc [%+.2f,%+.2f] | matched %+.2fc resid %+.2fc | '
              'paired frac %.2f | mean P %s' % (sp, cl, bk, c['lots'], c['windows'], c['capital'], c['pnl'], 100 * c['per_usd'],
                                                100 * c['ci'][0], 100 * c['ci'][1], 100 * c['matched_per_usd'], 100 * c['resid_per_usd'],
                                                c['matched_frac'], '%.3f' % c['mean_p'] if c['mean_p'] is not None else 'NA'))
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1, default=float)


if __name__ == '__main__':
    main()
