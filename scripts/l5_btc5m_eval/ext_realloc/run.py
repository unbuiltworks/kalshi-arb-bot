"""Extension-budget reallocation test: CURRENT / SKIP / XR under the five fill models, RAND equal-capital controls,
and the pre-registered pass bar (reports/l5_btc5m_extension_reallocation_preregistration_20261206.md).
REPLAY COUNTERFACTUAL ONLY. usage:
  python3 -I run.py CONTROLLER_ROOT [--seeds 10] [--draws 100] [--boot 5000] [--models CAL,LOW,HIGH,PESSIMISTIC]
         [--json out.json]
"""
import argparse, collections, json, os, random, sys, time, zlib
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
sys.path.insert(0, os.path.join(HERE, '..', 'fillmodel'))
import calib, cls, ctl, xr  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('root')
ap.add_argument('--seeds', type=int, default=10)
ap.add_argument('--draws', type=int, default=100)
ap.add_argument('--boot', type=int, default=5000)
ap.add_argument('--models', default='CAL,LOW,HIGH,PESSIMISTIC')
ap.add_argument('--limit', type=int, default=0, help='debug: first N windows only')
ap.add_argument('--json')
A = ap.parse_args()
HAZ_ORIG = dict(cls.HAZ)
MODELS = {'LOW': (HAZ_ORIG, 1.0, 1.0), 'CAL': (HAZ_ORIG, 1.5, 0.0), 'HIGH': (HAZ_ORIG, 2.0, 0.0),
          'PESSIMISTIC': (dict(cls.HAZ_RAW), 1.0, 1.0)}


def seed(s, i):
    return zlib.crc32(('%s|%d' % (s, i)).encode())


def boot_mean(d, n, sd=7):
    rng = random.Random(sd)
    m = len(d)
    v = sorted(sum(d[rng.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return v[int(0.025 * n)], v[int(0.975 * n) - 1]


def main():
    S = calib.splits()
    CAL_T = json.load(open(os.path.join(HERE, 'calib_train.json')))
    WIN = S['WIN'][:A.limit] if A.limit else S['WIN']
    TEST = [s for s in S['TEST'] if s in WIN]
    LATEST = [s for s in S['LATEST'] if s in WIN]
    TRAIN = [s for s in S['TRAIN'] if s in WIN]
    C = ctl.load(A.root)
    AV = C.AV
    P = ctl.params(C, **ctl.TAKER_KW)
    res = {}
    out = dict(calib=dict(completion_edge=CAL_T['completion_edge'],
                          ext_c_per_usd=CAL_T['tables']['EXT']['cents_per_usd'],
                          acq_c_per_usd=CAL_T['tables']['ACQ']['cents_per_usd']), models={})
    for mname in A.models.split(','):
        haz, ph, pd = MODELS[mname]
        cls.HAZ, cls.POS_HAZ_MULT, cls.POS_DEAD_MULT = dict(haz), ph, pd
        R = {}
        t0 = time.time()
        for pol in ('CURRENT', 'SKIP', 'XR'):
            R[pol] = {}
            for s in WIN:
                rows = []
                for i in range(A.seeds):
                    p = xr.Policy(pol, AV, CAL_T)
                    r = cls.simulate(C, P, P, S['STEPS'][s], S['UPW'][s], seed=seed(s, i), policy=p)
                    rows.append(dict(net=r['net'], cap=r['capital'], matched=r['matched'], resid=r['residual'],
                                     fills=r['fills'], n=dict(p.n), withheld=p.withheld, placed=p.placed_usd,
                                     ex=p.examples))
                R[pol][s] = rows
        res[mname] = R
        mean = lambda rows, k: sum(x[k] for x in rows) / len(rows)
        M = {}
        print('== FILL MODEL %s (%d seeds, %.0fs)' % (mname, A.seeds, time.time() - t0), flush=True)
        for lab, ws in (('TEST', TEST), ('LATEST', LATEST), ('TRAIN', TRAIN), ('ALL', WIN)):
            if not ws:
                continue
            row = {}
            for pol in R:
                net = sum(mean(R[pol][s], 'net') for s in ws)
                cap = sum(mean(R[pol][s], 'cap') for s in ws)
                row[pol] = dict(net_w=net / len(ws), cap_w=cap / len(ws), net_per_usd=net / cap if cap else 0.0,
                                matched_w=sum(mean(R[pol][s], 'matched') for s in ws) / len(ws),
                                resid_w=sum(mean(R[pol][s], 'resid') for s in ws) / len(ws),
                                fills_w=sum(mean(R[pol][s], 'fills') for s in ws) / len(ws))
            for a, b in (('XR', 'CURRENT'), ('XR', 'SKIP'), ('SKIP', 'CURRENT')):
                d = [mean(R[a][s], 'net') - mean(R[b][s], 'net') for s in ws]
                row['%s-%s' % (a, b)] = dict(d_net_w=sum(d) / len(d), ci=boot_mean(d, A.boot) if len(ws) > 1 else None)
            M[lab] = row
            print('  %-6s n=%3d | net/window CURRENT %+.5f SKIP %+.5f XR %+.5f | net/$ %+.2fc %+.2fc %+.2fc | '
                  'capital/window %.4f %.4f %.4f | XR-CURRENT %+.5f [%+.5f, %+.5f] | XR-SKIP %+.5f [%+.5f, %+.5f] | '
                  'SKIP-CURRENT %+.5f'
                  % (lab, len(ws), row['CURRENT']['net_w'], row['SKIP']['net_w'], row['XR']['net_w'],
                     100 * row['CURRENT']['net_per_usd'], 100 * row['SKIP']['net_per_usd'],
                     100 * row['XR']['net_per_usd'], row['CURRENT']['cap_w'], row['SKIP']['cap_w'],
                     row['XR']['cap_w'], row['XR-CURRENT']['d_net_w'], *(row['XR-CURRENT']['ci'] or (0, 0)),
                     row['XR-SKIP']['d_net_w'], *(row['XR-SKIP']['ci'] or (0, 0)), row['SKIP-CURRENT']['d_net_w']),
                  flush=True)
            for pol in R:
                print('         %-7s matched/window %+.5f residual/window %+.5f fills/window %.2f'
                      % (pol, row[pol]['matched_w'], row[pol]['resid_w'], row[pol]['fills_w']))
        # changed decisions (XR, all windows)
        cnt = collections.Counter()
        for s in WIN:
            for x in R['XR'][s]:
                cnt.update(x['n'])
        cnt = {k: v / A.seeds for k, v in cnt.items()}
        M['xr_decisions_per_seed_all_windows'] = cnt
        M['xr_withheld_usd_w'] = sum(mean(R['XR'][s], 'withheld') for s in WIN) / len(WIN)
        M['xr_placed_usd_w'] = sum(mean(R['XR'][s], 'placed') for s in WIN) / len(WIN)
        print('  XR decisions (per seed, all %d windows): %s | withheld $/window %.4f, reallocated (placed) $/window %.4f'
              % (len(WIN), {k: round(v, 1) for k, v in sorted(cnt.items())}, M['xr_withheld_usd_w'],
                 M['xr_placed_usd_w']))
        ex = [e for s in WIN[:40] for e in R['XR'][s][0]['ex']][:8]
        M['xr_examples'] = ex
        for e in ex:
            print('    e.g. t=%s inv=%s ext=%s EV_ext=%s -> %s | alts %s' % (e['t'], e['inv'], e['ext'], e['ev_ext'],
                                                                       e['chosen'], e['alts']))
        out['models'][mname] = M
    # ---- RAND equal-capital controls, TEST, CAL
    if 'CAL' in res and A.draws and TEST:
        haz, ph, pd = MODELS['CAL']
        cls.HAZ, cls.POS_HAZ_MULT, cls.POS_DEAD_MULT = dict(haz), ph, pd
        R = res['CAL']
        rng = random.Random(20261206)
        ctrl, xrd = [], []
        t0 = time.time()
        for dno in range(A.draws):
            i = dno % A.seeds
            tot_r = tot_x = 0.0
            for s in TEST:
                p = xr.Policy('RAND', AV, CAL_T, rng=random.Random(rng.getrandbits(32)),
                              spend_cap=R['XR'][s][i]['placed'])
                r = cls.simulate(C, P, P, S['STEPS'][s], S['UPW'][s], seed=seed(s, i), policy=p)
                tot_r += r['net'] - R['CURRENT'][s][i]['net']
                tot_x += R['XR'][s][i]['net'] - R['CURRENT'][s][i]['net']
            ctrl.append(tot_r)
            xrd.append(tot_x)
        beats = sum(1 for a, b in zip(xrd, ctrl) if a > b + 1e-12) + 0.5 * sum(1 for a, b in zip(xrd, ctrl)
                                                                              if abs(a - b) <= 1e-12)
        pct = beats / len(ctrl)
        out['rand'] = dict(draws=len(ctrl), pct_beaten=pct, rand_d_mean=sum(ctrl) / len(ctrl) / len(TEST),
                           xr_d_mean=sum(xrd) / len(xrd) / len(TEST))
        print('== RAND equal-capital controls (TEST, CAL, %d draws, %.0fs): XR beats %.1f%% | mean (policy - CURRENT)'
              ' per window: XR %+.5f, RAND %+.5f' % (len(ctrl), time.time() - t0, 100 * pct,
                                                    out['rand']['xr_d_mean'], out['rand']['rand_d_mean']))
    # ---- pass bar
    chk = {}
    if 'CAL' in out['models']:
        T = out['models']['CAL'].get('TEST', {})
        L = out['models']['CAL'].get('LATEST', {})
        if T:
            chk['1_xr_minus_current_ci_lower_gt_0'] = T['XR-CURRENT']['ci'][0] > 0
            chk['2_xr_beats_skip_net_w_and_net_per_usd'] = (T['XR']['net_w'] > T['SKIP']['net_w']
                                                           and T['XR']['net_per_usd'] > T['SKIP']['net_per_usd'])
            chk['6_capital_le_105pct'] = T['XR']['cap_w'] <= 1.05 * T['CURRENT']['cap_w']
        if L:
            chk['3_latest_xr_gt_current_and_skip'] = L['XR-CURRENT']['d_net_w'] > 0 and L['XR-SKIP']['d_net_w'] > 0
        if 'rand' in out:
            chk['4_beats_90pct_rand'] = out['rand']['pct_beaten'] >= 0.90
    oth = [m for m in ('PESSIMISTIC', 'LOW', 'HIGH') if m in out['models']]
    if oth:
        chk['5_other_models_xr_gt_current_and_skip'] = all(
            out['models'][m]['TEST']['XR-CURRENT']['d_net_w'] > 0 and out['models'][m]['TEST']['XR-SKIP']['d_net_w'] > 0
            for m in oth)
    out['checks'] = chk
    out['verdict'] = 'PASS' if chk and all(chk.values()) and len(chk) == 6 else 'FAIL'
    print('== PASS BAR: %s -> %s' % (chk, out['verdict']))
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1, default=str)


if __name__ == '__main__':
    main()
