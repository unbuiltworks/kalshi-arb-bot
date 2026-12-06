"""Conditional BTC5m fill model fitted on TRAIN windows only, exported as JSON the CLS can consume (drop-in, default
off: scripts/l5_btc5m_eval/opening_plan/cls.py reads it only when CLS_FILL_MODEL=<path> is set).

Two parts, both discrete on the lane's STEP clock (what the CLS steps on):
  1. REJECT at placement (post-only order that never rested): p by (role group OPEN|EXTEND vs COMPLETE,
     at-touch vs behind, thin own-touch queue < 100 shares). Taker (crossing) orders are not modelled here.
  2. per-STEP FILL hazard of an ARRIVED maker order, given the STEP's book state at our price
     (CLEARED / TOUCH / B1 / B2_4 / B5 / NOBOOK, as fillcal.py), FIRST STEP after placement vs later, and role
     (OPEN while flat / EXTEND / COMPLETE by inventory geometry at placement). This is the discrete-time
     cause-specific hazard: cancel and expiry leave the risk set (one STEP after a cancel, the cancel race).
Cells are Beta-shrunk toward the (state, first) pooled hazard with prior weight PRIOR_M, and the pooled cell
toward the all-state hazard, so sparse cells do not overfit. Fit window set and split recorded in the JSON.
Accuracy objects (`first_step_eval`): per attempt, P(fill reported at the first STEP after placement), a target
no later policy action can censor (86% of fills are reported there), for this model and for the CLS rule
set (LOW / CAL / HIGH / PESSIMISTIC) with the same book states; Brier, log-loss, calibration.
usage: python3 -I fillmodel.py [--json-out model.json] [--eval-out eval.json]
"""
import argparse, json, math, os, sys
import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import attempts as AT  # noqa: E402
import common as CMN  # noqa: E402

PRIOR_M = 10.0
STATES = ('CLEARED', 'TOUCH', 'B1', 'B2_4', 'B5', 'NOBOOK')
ROLES = ('OPEN', 'EXTEND', 'COMPLETE')
VERSION = 'btc5m-fillmodel-v1'


def rej_key(role, d, touch_size):
    rg = 'COMPLETE' if role == 'COMPLETE' else 'OPEN_EXTEND'
    if d is None or (isinstance(d, float) and math.isnan(d)):
        loc = 'TOUCH'
    else:
        loc = 'TOUCH' if d <= 0 else 'BEHIND'
    thin = 'THIN' if (loc == 'TOUCH' and (touch_size is None or (isinstance(touch_size, float) and math.isnan(touch_size))
                                          or touch_size < 100)) else 'THICK'
    return '%s|%s|%s' % (rg, loc, thin if loc == 'TOUCH' else 'NA')


def _shrink(k, n, prior, m=PRIOR_M):
    return (k + m * prior) / (n + m)


def fit(att, steps, train_slugs):
    a = att[att['slug'].isin(train_slugs) & ~att['taker']]
    s = steps[steps['slug'].isin(train_slugs)]
    # reject
    a = a.assign(rk=[rej_key(r, d, q) for r, d, q in zip(a['role'], a['d_ticks'], a['own_touch_size'])],
                 rej=(a['outcome'] == 'REJECT').astype(int))
    base_rej = float(a['rej'].mean())
    rej = {k: _shrink(g['rej'].sum(), len(g), base_rej) for k, g in a.groupby('rk')}
    rej_n = {k: int(len(g)) for k, g in a.groupby('rk')}
    # hazards
    allh = float(s['event'].mean())
    pooled, pooled_n, haz, haz_n = {}, {}, {}, {}
    for st in STATES:
        for fs in (1, 0):
            g = s[(s['state'] == st) & (s['first'] == fs)]
            key = '%s|%d' % (st, fs)
            pooled[key] = _shrink(g['event'].sum(), len(g), allh)
            pooled_n[key] = int(len(g))
            for ro in ROLES:
                gg = g[g['role'] == ro]
                haz['%s|%d|%s' % (st, fs, ro)] = _shrink(gg['event'].sum(), len(gg), pooled[key])
                haz_n['%s|%d|%s' % (st, fs, ro)] = int(len(gg))
    return dict(version=VERSION, prior_m=PRIOR_M, train_windows=sorted(train_slugs), n_train_windows=len(train_slugs),
                split=AT.SPLIT, reject=rej, reject_n=rej_n, reject_base=base_rej, hazard=haz, hazard_n=haz_n,
                pooled=pooled, pooled_n=pooled_n, all_state_hazard=allh,
                doc='p_reject[rej_key(role,d,touch_size)] at placement; per-STEP fill hazard[state|first|role] for a '
                    'live maker order; state from the STEP book at our price (CLEARED/TOUCH/B1/B2_4/B5/NOBOOK); '
                    'first=1 on the first STEP after placement; role OPEN (placed flat) / EXTEND / COMPLETE by '
                    'inventory geometry. Fitted on train windows only (window start < split).')


class Model:
    def __init__(self, js):
        self.j = js if isinstance(js, dict) else json.load(open(js))

    def p_reject(self, role, d, touch_size):
        return self.j['reject'].get(rej_key(role, d, touch_size), self.j['reject_base'])

    def hazard(self, state, first, role):
        k = '%s|%d|%s' % (state, int(bool(first)), role)
        return self.j['hazard'].get(k, self.j['pooled'].get('%s|%d' % (state, int(bool(first))), self.j['all_state_hazard']))


# ------------------------------------------------------------------ CLS rule sets on the same book states
def cls_rule_p(state, first, d, flat, model):
    """P(fill at a STEP) under the CLS rules (cls.py) for an order the CLS considers live; model in
    LOW/CAL/HIGH/PESSIMISTIC (fill_diag.NAMED). Gap of a non-cleared order from the state bucket."""
    rej = 0.0 if model == 'PESSIMISTIC' else 0.325
    raw = {'TOUCH': 0.234, 'B1': 0.220, 'B2_4': 0.162, 'B5': 0.021}
    pos_h, pos_d = {'LOW': (1.0, 1.0), 'CAL': (1.5, 0.0), 'HIGH': (2.0, 0.0), 'PESSIMISTIC': (1.0, 1.0)}[model]
    if state == 'NOBOOK':
        return 0.0
    if state == 'CLEARED':
        if d is None or (isinstance(d, float) and math.isnan(d)) or d == 0:
            pdead = 0.497 if first else 0.386
        else:
            pdead = 0.0 if d < 0 else 0.064
        if not flat:
            pdead *= pos_d
        return 1 - pdead
    h = min(1.0, raw[state] / (1 - rej))
    if not flat:
        h = min(1.0, h * pos_h)
    return h


def first_step_table(att, steps):
    """one row per non-taker attempt: the first-STEP book state (if any STEP follows) and whether its fill was
    reported at that STEP (rejected attempts: 0)."""
    fs = steps[steps['first'] == 1][['slug', 'oid', 'state']]
    a = att[~att['taker']].merge(fs, on=['slug', 'oid'], how='left')
    a['y_first'] = ((a['ev'] == 1) & (a['fill_report_lag_steps'] == 1) & ~a['late_fill']).astype(int)
    # rejected orders have no at-risk STEP rows: recover their next-STEP state from the full STEP list
    return a


def next_state_for_all(att):
    S = AT.load_steps()
    out = {}
    for slug, rows in S.items():
        real = [r for r in rows if r['why'] != 'SYNTHETIC_VENUE_FINAL']
        out[slug] = real
    st = []
    for slug, k, side, px in zip(att['slug'], att['k'], att['side'], att['price']):
        real = out.get(slug) or []
        st.append(AT.book_state(real[int(k) + 1], side, px) if int(k) + 1 < len(real) else None)
    return st


def metrics(y, p):
    y, p = np.asarray(y, float), np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return dict(n=int(len(y)), obs=float(y.mean()), pred=float(p.mean()), brier=float(np.mean((p - y) ** 2)),
                logloss=float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))))


def calib(y, p, bins=(0, .1, .3, .5, .7, .9, 1.0001)):
    y, p = np.asarray(y, float), np.asarray(p, float)
    out = []
    for lo, hi in zip(bins[:-1], bins[1:]):
        m = (p >= lo) & (p < hi)
        if m.sum():
            out.append(dict(bin='%.1f-%.1f' % (lo, min(hi, 1)), n=int(m.sum()), pred=float(p[m].mean()), obs=float(y[m].mean())))
    ece = sum(abs(c['pred'] - c['obs']) * c['n'] for c in out) / max(1, len(y))
    return out, float(ece)


def first_step_eval(att, model):
    a = att[~att['taker']].copy()
    a['state1'] = next_state_for_all(a)
    a = a[a['state1'].notna()]
    a['y'] = ((a['ev'] == 1) & (a['fill_report_lag_steps'] == 1) & ~a['late_fill']).astype(int)
    M = Model(model)
    a['p_fm'] = [(1 - M.p_reject(r, d, q)) * M.hazard(s, 1, r)
                 for r, d, q, s in zip(a['role'], a['d_ticks'], a['own_touch_size'], a['state1'])]
    for nm in ('LOW', 'CAL', 'HIGH', 'PESSIMISTIC'):
        a['p_' + nm] = [cls_rule_p(s, True, d, fl, nm) for s, d, fl in zip(a['state1'], a['d_ticks'], a['flat'])]
    res = {}
    for split in ('train', 'test'):
        g = a[a['split'] == split]
        res[split] = {}
        for nm in ('fm', 'LOW', 'CAL', 'HIGH', 'PESSIMISTIC'):
            m = metrics(g['y'], g['p_' + nm])
            m['calibration'], m['ece'] = calib(g['y'], g['p_' + nm])
            m['by_role'] = {r: metrics(gg['y'], gg['p_' + nm]) for r, gg in g.groupby('role')}
            res[split][nm] = m
    return res, a


def later_step_eval(steps, model):
    """per-STEP hazard after the first STEP (arrived orders still at risk), test windows."""
    M = Model(model)
    s = steps[steps['first'] == 0].copy()
    s['p_fm'] = [M.hazard(st, 0, r) for st, r in zip(s['state'], s['role'])]
    res = {}
    for split in ('train', 'test'):
        g = s[s['split'] == split]
        res[split] = metrics(g['event'], g['p_fm'])
    return res


def load_tables():
    att = CMN.load()
    att = att[att['current_build']]
    steps = pd.read_csv(os.path.join(AT.OUT, 'attempt_steps.csv.gz'))
    steps = steps[steps['current_build'].astype(str).str.lower().isin(['true', '1'])]
    return att, steps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--json-out', default=os.path.join(AT.OUT, 'fillmodel_train.json'))
    ap.add_argument('--eval-out', default=os.path.join(AT.OUT, 'fillmodel_first_step_eval.json'))
    A = ap.parse_args()
    att, steps = load_tables()
    train = sorted(att.loc[att['split'] == 'train', 'slug'].unique())
    js = fit(att, steps, set(train))
    json.dump(js, open(A.json_out, 'w'), indent=1)
    print('fitted on %d train windows (< %s); reject base %.3f' % (len(train), AT.SPLIT, js['reject_base']))
    for k in sorted(js['reject']):
        print('  reject %-28s %.3f (n %d)' % (k, js['reject'][k], js['reject_n'].get(k, 0)))
    for st in STATES:
        print('  hazard %-8s first: %s | later: %s' % (st, ' '.join('%s %.2f(n%d)' % (r[:3], js['hazard']['%s|1|%s' % (st, r)],
              js['hazard_n']['%s|1|%s' % (st, r)]) for r in ROLES), ' '.join('%s %.2f(n%d)' % (
              r[:3], js['hazard']['%s|0|%s' % (st, r)], js['hazard_n']['%s|0|%s' % (st, r)]) for r in ROLES)))
    res, _a = first_step_eval(att, js)
    res['later_steps'] = later_step_eval(steps, js)
    json.dump(res, open(A.eval_out, 'w'), indent=1)
    print('\n== P(fill reported at the first STEP after placement), every non-taker attempt')
    for split in ('train', 'test'):
        for nm, m in res[split].items():
            print('  %-5s %-12s n %4d obs %.3f pred %.3f brier %.4f logloss %.4f ECE %.3f | by role pred/obs %s' % (
                split, nm, m['n'], m['obs'], m['pred'], m['brier'], m['logloss'], m['ece'],
                ' '.join('%s %.2f/%.2f' % (r[:3], v['pred'], v['obs']) for r, v in m['by_role'].items())))
    for split, m in res['later_steps'].items():
        print('  later-STEP hazard %-5s n %d obs %.3f pred %.3f brier %.4f logloss %.4f' % (
            split, m['n'], m['obs'], m['pred'], m['brier'], m['logloss']))


if __name__ == '__main__':
    main()
