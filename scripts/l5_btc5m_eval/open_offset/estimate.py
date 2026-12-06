"""k=2 opening-offset estimate with the IMPLEMENTED option, under three CLS fill models, plus what a 12-window
ALTERNATE probe can resolve. REPLAY COUNTERFACTUAL: nothing here is shadow, live or realized.

Plans (controller = the option tree; P_open = P_live, the controller itself decides what is an opening leg):
  LIVE   the deployed parameters, offset 0
  OO2    the same with straddle_open_offset_ticks=2
  BELOW2 the earlier plan (straddle_below_ticks=2 while flat) -- must reproduce OO2 exactly
Fill models: ORIGINAL (the pre-registered CLS), POSCAL (in-position correction calibrated on LIVE only:
calibrate_pos.py, queue hazard x1.5, dead-on-clear x0), PESSIMISTIC (hazards not rescaled for rejections,
CLS_REJ=0). Seeds are stable (crc32 of window|i), common random numbers across plans.
usage: python3 -I estimate.py CONTROLLER_ROOT [--seeds 20] [--boot 5000] [--json out.json]
"""
import argparse, collections, json, os, random, statistics as st, sys, zlib
from decimal import Decimal as D
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import cls, ctl, data  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('root')
ap.add_argument('--seeds', type=int, default=20)
ap.add_argument('--boot', type=int, default=5000)
ap.add_argument('--json', default=None)
A = ap.parse_args()
HAZ_ORIG = dict(cls.HAZ)
MODELS = collections.OrderedDict([
    ('ORIGINAL', dict(haz=HAZ_ORIG, pos_haz=1.0, pos_dead=1.0)),
    ('POSCAL', dict(haz=HAZ_ORIG, pos_haz=1.5, pos_dead=0.0)),
    ('PESSIMISTIC', dict(haz=dict(cls.HAZ_RAW), pos_haz=1.0, pos_dead=1.0)),
])


def boot_mean(d, n, seed=7):
    rng = random.Random(seed)
    m = len(d)
    v = sorted(sum(d[rng.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return v[int(0.025 * n)], v[int(0.975 * n) - 1]


def boot_ratio_diff(na, ca, nb, cb, n, seed=11):
    rng = random.Random(seed)
    m = len(na)
    out = []
    for _ in range(n):
        ix = [rng.randrange(m) for _ in range(m)]
        x, y = sum(ca[i] for i in ix), sum(cb[i] for i in ix)
        if x > 0 and y > 0:
            out.append(sum(na[i] for i in ix) / x - sum(nb[i] for i in ix) / y)
    out.sort()
    return out[int(0.025 * len(out))], out[int(0.975 * len(out)) - 1]


def main():
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    S97 = [s for s in WIN if SRC[s] == 'S97']
    NAV = [s for s in WIN if SRC[s] == 'NAVD24']
    TEST = S97[len(S97) // 2:] + NAV
    C = ctl.load(A.root)
    PL = ctl.params(C)
    PO = ctl.params(C, straddle_open_offset_ticks=2)
    PB = ctl.params(C, straddle_below_ticks=2)
    seeds = lambda s: [zlib.crc32(('%s|%d' % (s, i)).encode()) for i in range(A.seeds)]
    out = {}
    for mname, M in MODELS.items():
        cls.HAZ, cls.POS_HAZ_MULT, cls.POS_DEAD_MULT = dict(M['haz']), M['pos_haz'], M['pos_dead']
        R = {}
        for pname, (P_live, P_open) in (('LIVE', (PL, PL)), ('OO2', (PO, PO)), ('BELOW2', (PL, PB))):
            R[pname] = {}
            for s in WIN:
                rs = [cls.simulate(C, P_live, P_open, STEPS[s], UPW[s], seed=sd) for sd in seeds(s)]
                R[pname][s] = rs
        mean = lambda rs, k: sum(x[k] for x in rs) / len(rs)
        same = sum(1 for s in WIN for a, b in zip(R['OO2'][s], R['BELOW2'][s])
                   if (round(a['net'], 10), round(a['capital'], 10), a['fills']) ==
                   (round(b['net'], 10), round(b['capital'], 10), b['fills']))
        print('== FILL MODEL %s (%d seeds): OO2 (implemented) reproduces plan BELOW2 in %d/%d runs'
              % (mname, A.seeds, same, len(WIN) * A.seeds))
        res = {'oo2_equals_below2_runs': same}
        for lab, ws in (('ALL 122', WIN), ('TEST (out of time)', TEST)):
            row = {}
            for p in ('LIVE', 'OO2'):
                rr = [x for s in ws for x in R[p][s]]
                opened = [x for x in rr if x['open_filled'] > 0]
                oc = collections.Counter(('BOTH' if x['outcome'] == 'BOTH' else ('NONE' if x['outcome'] == 'NONE'
                                                                                 else 'ONE')) for x in rr)
                row[p] = dict(
                    net_w=sum(mean(R[p][s], 'net') for s in ws) / len(ws),
                    cap_w=sum(mean(R[p][s], 'capital') for s in ws) / len(ws),
                    fills_w=sum(mean(R[p][s], 'fills') for s in ws) / len(ws),
                    open_sent_w=sum(mean(R[p][s], 'open_sent') for s in ws) / len(ws),
                    open_fill_rate=sum(x['open_filled'] for x in rr) / max(1, sum(x['open_sent'] for x in rr)),
                    p_open_fill=len(opened) / len(rr),
                    cond_completion=(sum(1 for x in opened if x['mq'] > 1e-9) / len(opened)) if opened else None,
                    p_both_open=oc['BOTH'] / len(rr), p_one_open=oc['ONE'] / len(rr), p_none_open=oc['NONE'] / len(rr),
                    open_px_mean=(st.mean(p_ for x in rr for p_ in x['open_px'])
                                  if any(x['open_px'] for x in rr) else None),
                    resid_qty_w=sum(mean(R[p][s], 'resid_qty') for s in ws) / len(ws))
                row[p]['net_per_usd'] = row[p]['net_w'] / row[p]['cap_w'] if row[p]['cap_w'] else 0.0
            d = [mean(R['OO2'][s], 'net') - mean(R['LIVE'][s], 'net') for s in ws]
            lo, hi = boot_mean(d, A.boot)
            rl, rh = boot_ratio_diff([mean(R['OO2'][s], 'net') for s in ws], [mean(R['OO2'][s], 'capital') for s in ws],
                                     [mean(R['LIVE'][s], 'net') for s in ws], [mean(R['LIVE'][s], 'capital') for s in ws],
                                     A.boot)
            row['d_net_w'] = sum(d) / len(d)
            row['d_net_w_ci'] = (lo, hi)
            row['d_net_per_usd_ci'] = (rl, rh)
            res[lab] = row
            L, O = row['LIVE'], row['OO2']
            print('  %-19s n=%3d | net/window LIVE %+.5f OO2 %+.5f d %+.5f [%+.5f, %+.5f] | net/$ %+.2fc vs %+.2fc'
                  ' (d CI %+.2f, %+.2f) | capital/window %.4f vs %.4f (%.0f%%)'
                  % (lab, len(ws), L['net_w'], O['net_w'], row['d_net_w'], lo, hi, 100 * L['net_per_usd'],
                     100 * O['net_per_usd'], 100 * rl, 100 * rh, L['cap_w'], O['cap_w'], 100 * O['cap_w'] / L['cap_w']))
            for p in ('LIVE', 'OO2'):
                x = row[p]
                print('      %-4s opening legs sent/window %.2f, fill rate per opening leg %.3f, P(any opening fill) %.3f,'
                      ' opening NONE/ONE/BOTH %.2f/%.2f/%.2f, completion | opened %.3f, mean opening fill px %.3f,'
                      ' fills/window %.2f, |residual qty|/window %.3f'
                      % (p, x['open_sent_w'], x['open_fill_rate'], x['p_open_fill'], x['p_none_open'], x['p_one_open'],
                         x['p_both_open'], x['cond_completion'] or 0, x['open_px_mean'] or 0, x['fills_w'],
                         x['resid_qty_w']))
        # ---- what a 12-window ALTERNATE probe can resolve (6 T + 6 C windows drawn from the 122, model outcomes
        # with one seed each = one realization per window, as live would give)
        rng = random.Random(20261206)
        obs_d, obs_fr, sign_ok = [], [], 0
        true_d = res['ALL 122']['d_net_w']
        for _ in range(4000):
            ws = rng.sample(WIN, 12)
            T, Cw = ws[:6], ws[6:]
            t = [rng.choice(R['OO2'][s]) for s in T]
            c = [rng.choice(R['LIVE'][s]) for s in Cw]
            dd = sum(x['net'] for x in t) / 6 - sum(x['net'] for x in c) / 6
            obs_d.append(dd)
            sign_ok += (dd > 0) == (true_d > 0)
            ft = sum(x['open_filled'] for x in t) / max(1, sum(x['open_sent'] for x in t))
            fc = sum(x['open_filled'] for x in c) / max(1, sum(x['open_sent'] for x in c))
            obs_fr.append(ft - fc)
        obs_d.sort()
        obs_fr.sort()
        q = lambda v, a: v[int(a * len(v))]
        res['probe12'] = dict(d_net_w_true=true_d, d_net_w_obs_90=(q(obs_d, 0.05), q(obs_d, 0.95)),
                              p_sign_correct=sign_ok / 4000,
                              d_open_fill_rate_true=(res['ALL 122']['OO2']['open_fill_rate']
                                                     - res['ALL 122']['LIVE']['open_fill_rate']),
                              d_open_fill_rate_obs_90=(q(obs_fr, 0.05), q(obs_fr, 0.95)),
                              p_fill_rate_lower=sum(1 for v in obs_fr if v < 0) / len(obs_fr))
        p12 = res['probe12']
        print('  12-window ALTERNATE probe (6 T / 6 C, one realization per window, 4000 draws): true d net/window'
              ' %+.5f; observed d 90%% range [%+.5f, %+.5f]; sign correct %.0f%% | opening fill-rate d true %+.3f,'
              ' observed 90%% [%+.3f, %+.3f], observed lower in %.0f%%'
              % (p12['d_net_w_true'], p12['d_net_w_obs_90'][0], p12['d_net_w_obs_90'][1], 100 * p12['p_sign_correct'],
                 p12['d_open_fill_rate_true'], p12['d_open_fill_rate_obs_90'][0], p12['d_open_fill_rate_obs_90'][1],
                 100 * p12['p_fill_rate_lower']), flush=True)
        out[mname] = res
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1, default=str)


if __name__ == '__main__':
    main()
