"""BTC5m completion-gate v2: DECISION-TIME value model, fitted on TRAIN windows only (< 2026-12-05 12:00Z).

Leak-free by construction: every input is a field of the placing STEP (decision time) — the order's side, limit
and qty, the inventory then (qty, average cost), the YES book then (own bid/ask, own touch size), the time in the
window then, and the number of inventory-growing fills already REPORTED by then. Fill-time state, time since the
growing fill, later rows and settlement are used ONLY as training labels / one train-fitted constant (AS).

Parts (all exported to completion_value_v2.json):
  * P_fill: P(this maker OPEN/EXTEND placement fills before the window ends) by cell (role x location
    TOUCH / B1_4 / B5 x thin own-touch queue < 100 x time remaining >180 / 90-180 / <=90 s), Beta-shrunk (m 10)
    toward role x location.
  * P_complete: logistic, P(the heavy qty held right after this order's fill is paired by the window end | filled),
    covariates at decision time: kind_EXT, gap_ticks (ticks the light side must rest below its own bid for
    pair cost <= 0.96 with this order filled at its limit, 0..30), imb_qty (q_side + qty - q_other), t_min,
    n_grow (growing fills reported so far + 1, <= 10). Ridge 1e-2, centred.
  * AS: adverse selection per share of a maker OPEN/EXTEND fill = TRAIN mean(fill px - own side mid 30 s later).
Value per share (frozen in the pre-registration): V = P_fill * (P_c * (1 - x - c) + (1 - P_c) * (m_h - x - AS)),
  c = light own bid if gap = 0 else 0.96 - avg_heavy_after (the deeper completion), m_h = own mid at decision,
  maker fees 0. Thresholds from TRAIN EXT placements: rho = share with V < 0 (random-block placebo rate),
  V_HI = upper tercile of V (size-up tier).
usage: python3 -I v2_fit.py OUT.json
"""
import json, math, os, sys
import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import data  # noqa: E402

SPLIT = '2026-12-05-1200z'
PAIR_TARGET, TICK, PRIOR_M, RIDGE = 0.96, 0.01, 10.0, 1e-2
COV = ('kind_EXT', 'gap_ticks', 'imb_qty', 't_min', 'n_grow')
REC = ('RECOVERY_MAKER', 'STRADDLE_COMPLETING_CROSS')


def loc_of(d):
    if d is None or (isinstance(d, float) and math.isnan(d)) or d <= 0:
        return 'TOUCH'
    return 'B1_4' if d <= 4 else 'B5'


def trem_of(tr):
    return 'GT180' if tr > 180 else ('90_180' if tr > 90 else 'LE90')


def fill_cell(role, d, touch, trem):
    unk = touch is None or (isinstance(touch, float) and math.isnan(touch))
    thin = 'THIN' if (loc_of(d) == 'TOUCH' and (unk or touch < 100)) else 'THICK'
    return '%s|%s|%s|%s' % (role, loc_of(d), thin, trem_of(trem))


def decision_features(side, price, qty, q_own, cost_own, q_oth, own_bid, own_ask, t, grows_before):
    """THE decision-time feature function (mirrored byte-for-byte in src/l5_btc5m_completion_gate.py)."""
    big_q = q_own + qty
    avg_h = (cost_own + qty * price) / big_q
    lb = round(1 - own_ask, 4)                         # the light side's own bid = 1 - this side's own ask
    gap = max(0, math.ceil(round((avg_h + lb - PAIR_TARGET) / TICK, 6)))
    return dict(kind_EXT=0.0 if (q_own <= 0 and q_oth <= 0) else 1.0, gap_ticks=float(min(gap, 30)),
                imb_qty=big_q - q_oth, t_min=t / 60.0, n_grow=float(min(10, 1 + grows_before)),
                avg_heavy=avg_h, light_bid=lb, own_mid=(own_bid + own_ask) / 2)


def logit_fit(X, y, ridge=RIDGE):
    Xc = np.column_stack([np.ones(len(X)), X])
    b = np.zeros(Xc.shape[1])
    for _ in range(100):
        p = 1 / (1 + np.exp(-Xc @ b))
        W = p * (1 - p)
        R = ridge * np.eye(len(b))
        R[0, 0] = 0
        g = Xc.T @ (y - p) - R @ b
        H = Xc.T @ (Xc * W[:, None]) + R
        step = np.linalg.solve(H, g)
        b += step
        if np.max(np.abs(step)) < 1e-10:
            break
    return b


MAX_DEEPEN = 5


def p_fill(model, kind_ext, d, touch, trem):
    c = fill_cell('EXTEND' if kind_ext else 'OPEN', d, touch, trem)
    return model['fill_cells'].get(c, model['fill_pooled'].get(c.rsplit('|', 2)[0], model['fill_base']))


def value(model, side, price, qty, q_own, cost_own, q_oth, own_bid, own_ask, t, grows_before, touch):
    """-> (V per share, P_complete, P_fill, components). Decision-time inputs only."""
    x = decision_features(side, price, qty, q_own, cost_own, q_oth, own_bid, own_ask, t, grows_before)
    z = model['logit_intercept'] + sum(model['logit_coef'][c] * (x[c] - model['logit_centre'][c]) for c in COV)
    pc = 1 / (1 + math.exp(-z))
    d = round((own_bid - price) / TICK)
    tch = None if touch is None or (isinstance(touch, float) and math.isnan(touch)) else touch
    pf = p_fill(model, x['kind_EXT'], d, tch, 300.0 - 30.0 - t)
    c = x['light_bid'] if x['gap_ticks'] == 0 else PAIR_TARGET - x['avg_heavy']
    pi_c = 1 - price - c
    pi_r = x['own_mid'] - price - model['adverse_selection']
    v = pf * (pc * pi_c + (1 - pc) * pi_r)
    return v, pc, pf, dict(x, completion_px=c, pi_complete=pi_c, pi_residual=pi_r, d_ticks=d)


def best_depth(model, side, price, qty, q_own, cost_own, q_oth, own_bid, own_ask, t, grows_before, touch):
    """The depth k in 0..MAX_DEEPEN ticks below `price` with the highest V per share (ties: shallower)."""
    best = (0, value(model, side, price, qty, q_own, cost_own, q_oth, own_bid, own_ask, t, grows_before, touch)[0])
    for k in range(1, MAX_DEEPEN + 1):
        px = round(price - k * TICK, 2)
        if px < 0.01:
            break
        v = value(model, side, px, qty, q_own, cost_own, q_oth, own_bid, own_ask, t, grows_before, touch)[0]
        if v > best[1] + 1e-12:
            best = (k, v)
    return best


def main(out):
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    A = pd.read_csv(os.path.join(HERE, '..', '..', '..', 'reports', 'evidence', 'btc5m_lifelines_20261206',
                                 'attempts.csv.gz'))
    A['current_build'] = A['current_build'].astype(str).str.lower().isin(['true', '1'])
    A = A[A['current_build'] & A['role'].isin(['OPEN', 'EXTEND']) & ~A['step_why'].isin(REC)
          & A['own_bid'].notna() & A['own_ask'].notna()].copy()
    A['split'] = np.where(A['slug'].str[-16:] >= SPLIT, 'test', 'train')
    # ---- label: completion of the heavy qty right after this order's (first) fill, by window end
    pos_of = {}
    for s in WIN:
        F = FW.get(s, [])
        inv = {'UP': 0.0, 'DOWN': 0.0}
        for j, x in enumerate(F):
            inv[x['side']] += x['q']
            if x['oid'] in pos_of:
                continue
            a = inv['UP'] - inv['DOWN']
            if abs(a) <= 1e-9:
                pos_of[x['oid']] = 1
                continue
            heavy = 'UP' if a > 0 else 'DOWN'
            light = 'DOWN' if heavy == 'UP' else 'UP'
            lq = inv[light]
            done = 0
            for y in F[j + 1:]:
                if y['side'] == light:
                    lq += y['q']
                    if lq >= inv[heavy] - 1e-9:
                        done = 1
                        break
            pos_of[x['oid']] = done
    A['filled'] = (A['filled_qty'] > 0).astype(int)
    A['completed'] = A['oid'].map(pos_of)
    rows = []
    for r in A.itertuples():
        avg = 0.0 if pd.isna(r.avg_own) else r.avg_own
        x = decision_features(r.side, r.price, r.qty, r.q_own, avg * r.q_own, r.q_oth, r.own_bid, r.own_ask,
                              r.t_place, int(r.n_ext_fills_before))
        x['cell'] = fill_cell(r.role, r.d_ticks, r.own_touch_size, r.t_remaining)
        rows.append(x)
    A = pd.concat([A.drop(columns=['imb_qty']).reset_index(drop=True), pd.DataFrame(rows)], axis=1)
    tr = A[A['split'] == 'train']
    # ---- P_fill cells
    pool = tr.groupby(tr['cell'].str.rsplit('|', n=2).str[0])['filled'].agg(['sum', 'count'])
    cells = {}
    for c, g in tr.groupby('cell'):
        k = c.rsplit('|', 2)[0]
        prior = pool.loc[k, 'sum'] / pool.loc[k, 'count']
        cells[c] = float((g['filled'].sum() + PRIOR_M * prior) / (len(g) + PRIOR_M))
    pooled = {k: float(v['sum'] / v['count']) for k, v in pool.iterrows()}
    base_fill = float(tr['filled'].mean())
    # ---- P_complete logistic on TRAIN filled placements with a label
    fl = tr[(tr['filled'] == 1) & tr['completed'].notna()]
    X = fl[list(COV)].values.astype(float)
    centre = X.mean(axis=0)
    b = logit_fit(X - centre, fl['completed'].values.astype(float))
    # ---- AS from TRAIN maker OPEN/EXTEND fills (growing fills, not recovery), 30 s side-mid markout
    asv = [x['p'] - x['m30'] for s in WIN if s[-16:] < SPLIT for x in FW.get(s, [])
           if x.get('ext') and x.get('step_why') not in REC and x.get('m30') is not None]
    AS = float(np.mean(asv))
    model = dict(version='btc5m-completion-value-v2', split=SPLIT, pair_target=PAIR_TARGET, tick=TICK,
                 fill_cells=cells, fill_pooled=pooled, fill_base=base_fill, prior_m=PRIOR_M,
                 logit_cov=list(COV), logit_intercept=float(b[0]), logit_coef={c: float(v) for c, v in zip(COV, b[1:])},
                 logit_centre={c: float(v) for c, v in zip(COV, centre)}, adverse_selection=AS,
                 n=dict(train_placements=int(len(tr)), train_filled_labelled=int(len(fl)), as_fills=len(asv)))
    # ---- V on TRAIN EXT placements -> frozen thresholds
    A['V'], A['pc'], A['pf'] = zip(*[value(model, r.side, r.price, r.qty, r.q_own, (0.0 if pd.isna(r.avg_own) else r.avg_own) * r.q_own,
                                           r.q_oth, r.own_bid, r.own_ask, r.t_place, int(r.n_ext_fills_before),
                                           r.own_touch_size)[:3] for r in A.itertuples()])
    A['best_k'] = [best_depth(model, r.side, r.price, r.qty, r.q_own, (0.0 if pd.isna(r.avg_own) else r.avg_own) * r.q_own,
                              r.q_oth, r.own_bid, r.own_ask, r.t_place, int(r.n_ext_fills_before), r.own_touch_size)[0]
                   for r in A.itertuples()]
    ext_tr = A[(A['split'] == 'train') & (A['kind_EXT'] == 1)]
    model['rho_block'] = float((ext_tr['V'] < 0).mean())
    model['v_lo'] = float(np.quantile(ext_tr['V'], 1 / 3))
    model['v_hi'] = float(np.quantile(ext_tr['V'], 2 / 3))
    op_tr = A[(A['split'] == 'train') & (A['kind_EXT'] == 0)]
    model['v_lo_open'] = float(np.quantile(op_tr['V'], 1 / 3))
    model['v_hi_open'] = float(np.quantile(op_tr['V'], 2 / 3))
    #: DIAGNOSTIC ONLY: OPEN/EXTEND were only ever placed at the touch, so P_fill below the touch is an
    #: extrapolation from pooled cells; a deepen arm is NOT evaluable on this data (see the v2 pre-registration).
    model['depth_freq_diagnostic'] = {str(k): float((ext_tr['best_k'] == k).mean()) for k in range(MAX_DEEPEN + 1)}
    fx = []
    for r in A[A['kind_EXT'] == 1].sort_values(['slug', 't_place']).iloc[::3].itertuples():
        avg = 0.0 if pd.isna(r.avg_own) else r.avg_own
        fx.append(dict(side=r.side, price=r.price, qty=r.qty, q_own=r.q_own, cost_own=avg * r.q_own, q_oth=r.q_oth,
                       own_bid=r.own_bid, own_ask=r.own_ask, t=r.t_place, grows_before=int(r.n_ext_fills_before),
                       touch=None if pd.isna(r.own_touch_size) else r.own_touch_size,
                       expect=dict(gap_ticks=r.gap_ticks, imb_qty=r.imb_qty, t_min=r.t_min, n_grow=r.n_grow,
                                   V=r.V, pc=r.pc, pf=r.pf, best_k=int(r.best_k))))
    model['_fixture'] = fx
    fx = model.pop('_fixture')
    json.dump(model, open(out, 'w'), indent=1, sort_keys=True)
    json.dump(dict(model_file=os.path.basename(out), states=fx), open(out.replace('.json', '_fixture.json'), 'w'), indent=0)
    # descriptive fit quality (labelled; test = out of time for the fit, not new data)
    for sp in ('train', 'test'):
        g = A[(A['split'] == sp) & (A['filled'] == 1) & A['completed'].notna() & (A['kind_EXT'] == 1)]
        y, p = g['completed'].values, g['pc'].values
        pos, neg = p[y == 1], p[y == 0]
        auc = float(((pos[:, None] > neg[None, :]).sum() + .5 * (pos[:, None] == neg[None, :]).sum()) / (len(pos) * len(neg)))
        print('%s EXT filled n %d obs %.3f pred %.3f brier %.4f auc %.3f' % (sp, len(g), y.mean(), p.mean(),
                                                                        np.mean((p - y) ** 2), auc))
        e = A[(A['split'] == sp) & (A['kind_EXT'] == 1)]
        print('   EXT placements %d: V<0 %.1f%%, V>=v_hi %.1f%%; fill-model obs %.3f pred %.3f' % (
            len(e), 100 * (e['V'] < 0).mean(), 100 * (e['V'] >= model['v_hi']).mean(), e['filled'].mean(), e['pf'].mean()))
    print(json.dumps({k: model[k] for k in ('logit_intercept', 'logit_coef', 'adverse_selection', 'rho_block', 'v_lo',
                                            'v_hi', 'v_lo_open', 'v_hi_open', 'depth_freq_diagnostic', 'n')}, indent=1))


if __name__ == '__main__':
    main(sys.argv[1])
