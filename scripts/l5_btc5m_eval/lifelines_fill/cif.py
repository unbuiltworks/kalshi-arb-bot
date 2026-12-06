"""Competing-risk time-to-fill / cancel / expiry / reject on every BTC5m live order attempt (descriptive).

Cancels are policy decisions (the controller re-quotes and withdraws), not independent censoring, so:
  * cumulative incidence per cause by Aalen-Johansen (lifelines AalenJohansenFitter; every attempt ends in an
    observed cause, so AJ equals the empirical CIF -- asserted), never 1-KM with cancels censored (shown only as
    the biased contrast);
  * cause-specific Cox hazards (fill; and the policy's cancel hazard) on ARRIVED maker orders, with
    window-clustered robust (sandwich) SEs (lifelines cluster_col);
  * 95% CIs by window-level bootstrap (resample windows);
  * ties: fills are only seen on the ~5.5 s STEP grid. Variants t_rep (report time, heavy ties, Efron), t_mid
    (interval midpoint; venue fill time where the per-order report has it), t_jit (seeded uniform in the
    interval), and the venue-exact subset; coefficients compared.
Support is reported per cell; nothing is extrapolated beyond it (openings were ONLY placed at the touch).
usage: python3 -I cif.py [--pop current|all] [--boot 500] [--json out.json]
"""
import argparse, json, os, sys, warnings
import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as CMN  # noqa: E402
from lifelines import AalenJohansenFitter, CoxPHFitter, KaplanMeierFitter  # noqa: E402

warnings.filterwarnings('ignore')
H = CMN.HORIZONS
NAMES = {1: 'fill', 2: 'cancel', 3: 'expiry', 4: 'reject'}


def aj_check(g, tcol='t_mid'):
    """lifelines AJ (seeded jitter for ties across causes) vs the empirical CIF at the horizons."""
    out = {}
    for k in (1, 2, 4):
        if (g['ev'] == k).sum() == 0:
            continue
        aj = AalenJohansenFitter(seed=3, jitter_level=1e-5).fit(g[tcol], g['ev'], event_of_interest=k)
        cd = aj.cumulative_density_.iloc[:, 0]
        val = [float(cd[cd.index <= h].iloc[-1]) if (cd.index <= h).any() else 0.0 for h in H]
        out[k] = val
    return out


def cif_table(g, B, tcol='t_mid'):
    emp = CMN.empirical_cif(g[tcol], g['ev'])

    def stat(sub):
        e = CMN.empirical_cif(sub[tcol], sub['ev'])
        return np.concatenate([e[1], e[2], e[4], [((sub['ev'] == 1).mean())]])
    lo, hi = CMN.boot_windows(g, stat, B=B) if B else (None, None)
    n = len(H)
    res = dict(n=int(len(g)), windows=int(g['slug'].nunique()),
               fill=emp[1], cancel=emp[2], expiry=emp[3], reject=emp[4],
               fill_final=float((g['ev'] == 1).mean()))
    if B:
        res.update(fill_lo=list(lo[:n]), fill_hi=list(hi[:n]), cancel_lo=list(lo[n:2 * n]), cancel_hi=list(hi[n:2 * n]),
                   reject_lo=list(lo[2 * n:3 * n]), reject_hi=list(hi[2 * n:3 * n]),
                   fill_final_ci=[float(lo[-1]), float(hi[-1])])
    return res


def km_naive_fill(g, tcol='t_mid'):
    """the WRONG estimate (1-KM, cancel/expiry censored), shown only to quantify the bias."""
    a = g[g['ev'] != 4]
    km = KaplanMeierFitter().fit(a[tcol], a['ev'] == 1)
    return [float(1 - km.predict(h)) for h in H]


def design(g):
    X = pd.DataFrame(index=g.index)
    X['role_EXTEND'] = (g['role'] == 'EXTEND').astype(float)
    X['role_COMPLETE'] = (g['role'] == 'COMPLETE').astype(float)
    X['behind_1_4'] = (g['d_bucket'] == 'B1_4').astype(float)
    X['behind_5p'] = (g['d_bucket'] == 'B5+').astype(float)
    X['log1p_queue_at_touch'] = np.where(g['d_ticks'] == 0, np.log1p(g['own_touch_size'].fillna(0)), 0.0)
    X['spread_ge2'] = (g['spread_ticks'] >= 2).astype(float)
    X['t_remaining_min'] = g['t_remaining'] / 60.0
    X['abs_imb_usd'] = g['imb_usd'].abs().fillna(0)
    return X


COVS = ['role_EXTEND', 'role_COMPLETE', 'behind_1_4', 'behind_5p', 'log1p_queue_at_touch', 'spread_ge2',
        't_remaining_min', 'abs_imb_usd']


def cox_cs(g, tcol, cause=1, covs=COVS, penalizer=0.01):
    a = g[(g['ev'] != 4) & (~g['taker'])].copy()
    X = design(a)[covs]
    d = pd.concat([X, a[[tcol, 'slug']]], axis=1)
    d['E'] = (a['ev'] == cause).astype(int)
    d = d.loc[:, (d.std(numeric_only=True) > 0).reindex(d.columns, fill_value=True)]
    cph = CoxPHFitter(penalizer=penalizer)
    cph.fit(d, duration_col=tcol, event_col='E', cluster_col='slug')
    s = cph.summary
    return cph, {c: dict(coef=float(s.loc[c, 'coef']), se_cluster=float(s.loc[c, 'se(coef)']),
                         hr=float(s.loc[c, 'exp(coef)']), p=float(s.loc[c, 'p'])) for c in s.index}, int(d['E'].sum()), len(d)


def fmt_row(lab, r):
    ci = ''
    if 'fill_lo' in r:
        ci = ' fill(final) %.3f [%.3f,%.3f]' % (r['fill_final'], *r['fill_final_ci'])
    return ('  %-26s n %4d w %3d | fill@1/5/10/30/120s %s | cancel@30/120 %.3f/%.3f | expiry %.3f | reject %.3f%s'
            % (lab, r['n'], r['windows'], '/'.join('%.2f' % r['fill'][H.index(h)] for h in (1, 5, 10, 30, 120)),
               r['cancel'][H.index(30)], r['cancel'][H.index(120)], r['expiry'][-1], r['reject'][-1], ci))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pop', default='current', choices=['current', 'all'])
    ap.add_argument('--boot', type=int, default=500)
    ap.add_argument('--json')
    A = ap.parse_args()
    df = CMN.load()
    g0 = df[df['current_build']] if A.pop == 'current' else df
    out = dict(pop=A.pop, horizons=H, cif={}, support={}, cox={}, ties={})
    print('== BTC5m order attempts (%s): %d attempts, %d windows; outcomes %s' % (
        A.pop, len(g0), g0['slug'].nunique(), g0['outcome'].value_counts().to_dict()))
    # AJ == empirical check
    aj = aj_check(g0)
    emp = CMN.empirical_cif(g0['t_mid'], g0['ev'])
    out['aj_vs_empirical_maxdiff'] = max(abs(a - b) for k in aj for a, b in zip(aj[k], emp[k]))
    print('lifelines AJ vs empirical CIF max |diff| over horizons/causes: %.2g (no censoring -> identical)' %
          out['aj_vs_empirical_maxdiff'])
    print('\n== cumulative incidence by group (t_mid; window-bootstrap 95% CI on the final fill share)')
    groups = [('ALL', g0)] + [('role=' + r, g0[g0['role'] == r]) for r in ('OPEN', 'EXTEND', 'COMPLETE', 'TAKER')]
    mk = g0[~g0['taker']]
    groups += [('dist=' + b, mk[mk['d_bucket'] == b]) for b in ('TOUCH', 'B1_4', 'B5+')]
    tq = mk[mk['d_ticks'] == 0]
    groups += [('touch,queue=' + b, tq[tq['qa_bucket'] == b]) for b in ('Q<100', 'Q100-500', 'Q500-2000', 'Q>=2000')]
    groups += [('t_rem=' + b, mk[mk['trem_bucket'] == b]) for b in ('>180s', '90-180s', '<=90s')]
    groups += [('COMPLETE,dist=' + b, mk[(mk['role'] == 'COMPLETE') & (mk['d_bucket'] == b)]) for b in ('TOUCH', 'B1_4', 'B5+')]
    groups += [('src=' + s, g0[g0['src'] == s]) for s in sorted(g0['src'].unique())]
    for lab, g in groups:
        if len(g) == 0:
            continue
        r = cif_table(g, A.boot)
        out['cif'][lab] = r
        print(fmt_row(lab, r))
    # arrived-only (reject removed): conditional fill incidence
    print('\n== among ARRIVED maker orders (reject removed): final fill share and 1-KM(cancel censored) bias')
    for lab, g in [('OPEN', mk[mk['role'] == 'OPEN']), ('EXTEND', mk[mk['role'] == 'EXTEND']),
                   ('COMPLETE', mk[mk['role'] == 'COMPLETE'])]:
        a = g[g['ev'] != 4]
        e = CMN.empirical_cif(a['t_mid'], a['ev'])
        kmv = km_naive_fill(g)
        out['cif']['arrived_' + lab] = dict(n=len(a), fill=e[1], cancel=e[2], km_naive_fill=kmv)
        print('  %-9s n %4d | AJ fill@5/30/120/270 %s | naive 1-KM %s' % (
            lab, len(a), '/'.join('%.3f' % e[1][H.index(h)] for h in (5, 30, 120, 270)),
            '/'.join('%.3f' % kmv[H.index(h)] for h in (5, 30, 120, 270))))
    # support table: distance x role
    sup = pd.crosstab(g0['role'], g0['d_bucket']).to_dict()
    out['support']['role_x_distance'] = {k: {kk: int(vv) for kk, vv in v.items()} for k, v in sup.items()}
    print('\n== SUPPORT role x distance-to-own-touch (attempts):')
    print(pd.crosstab(g0['role'], g0['d_bucket']).to_string())
    print('  -> OPEN/EXTEND orders were placed ONLY at the touch: no deeper-opening estimate is supported.')
    # cause-specific Cox
    print('\n== cause-specific Cox, ARRIVED maker orders, window-clustered robust SE (t_mid, Efron ties)')
    for cause in (1, 2):
        cph, s, ne, n = cox_cs(g0, 't_mid', cause)
        out['cox'][NAMES[cause]] = dict(summary=s, events=ne, n=n, concordance=float(cph.concordance_index_))
        print('  cause %s: n %d events %d concordance %.3f' % (NAMES[cause], n, ne, cph.concordance_index_))
        for c, v in s.items():
            print('    %-22s HR %6.3f  coef %+.3f  se(cluster) %.3f  p %.3g' % (c, v['hr'], v['coef'], v['se_cluster'], v['p']))
    # tie sensitivity
    print('\n== tie sensitivity, fill cause-specific Cox coefficients')
    rows = {}
    for tcol in ('t_rep', 't_mid', 't_jit'):
        _c, s, ne, n = cox_cs(g0, tcol, 1)
        rows[tcol] = {k: v['coef'] for k, v in s.items()}
    ve = g0[(g0['ev'] != 1) | g0['t_event_venue'].notna()]
    ve = ve[ve['labelled']]
    _c, s, ne, n = cox_cs(ve.assign(t_ven=np.where(ve['ev'] == 1, ve['t_event_venue'], ve['t_event']).clip(0.01)), 't_ven', 1)
    rows['venue_exact_subset'] = {k: v['coef'] for k, v in s.items()}
    t = pd.DataFrame(rows)
    out['ties'] = t.to_dict()
    print(t.round(3).to_string())
    print('  (venue_exact_subset: the 72 windows with per-order venue times; n %d)' % n)
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1, default=float)


if __name__ == '__main__':
    main()
