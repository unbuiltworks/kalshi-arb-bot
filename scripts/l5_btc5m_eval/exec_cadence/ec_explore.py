"""TRAIN-ONLY mechanism exploration for the event-driven variants (no test window is read). SIMULATED, not realized.
usage: python3 -I ec_explore.py --controller-root ROOT --p-top X --json OUT"""
import argparse, json, os, sys, time
from multiprocessing import Pool
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ec_run as R  # noqa: E402

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--p-top', type=float, required=True)
    ap.add_argument('--lat', default='OBS')
    ap.add_argument('--json', required=True)
    a = ap.parse_args()
    W = R.windows('train', R.os.path.join(R.EVD, 'manifest_test.json') if os.path.exists(os.path.join(R.EVD, 'manifest_test.json')) else None)
    out = {}
    t0 = time.time()
    with Pool(4, initializer=R._init, initargs=(a.controller_root,)) as pool:
        ctl = R.run_arm(pool, W, dict(kind='C', name='C'), a.lat, a.p_top)
        out['C'] = R.agg(ctl)
        print('C %s' % R.fmt(out['C']), flush=True)
        arms = [('E3_d1', dict(kind='E3', name='E3', debounce=1.0)), ('E3_d2.5', dict(kind='E3', name='E3', debounce=2.5)),
                ('F', dict(kind='F', name='F')), ('E3F_d2.5', dict(kind='E3F', name='E3F', debounce=2.5))]
        pers = {}
        for lab, arm in arms:
            per = R.run_arm(pool, W, arm, a.lat, a.p_top)
            pers[lab] = per
            c = R.compare(per, ctl, alpha=0.05)
            out[lab] = dict(agg=R.agg(per), vs_C={k: c[k] for k in ('d_net_w', 'd_net_per_usd', 'd_matched_w', 'd_residual_w')})
            print('%s %s\n   vs C %s (%.0fs)' % (lab, R.fmt(out[lab]['agg']), json.dumps({k: [round(x, 5) for x in v] for k, v in out[lab]['vs_C'].items()}), time.time() - t0), flush=True)
        for lab in ('E3_d1', 'F'):
            rnd = [R.run_arm(pool, W, dict(kind='RS3', name='RS3'), a.lat, a.p_top, rs=R.rs_from(pers[lab], s), seed=s) for s in range(3)]
            rm = R.mean_over(rnd)
            c = R.compare(pers[lab], rm, alpha=0.05)
            out['RS_' + lab] = dict(agg=R.agg(rm), arm_vs_random={k: c[k] for k in ('d_net_w', 'd_net_per_usd')})
            print('RS for %s %s\n   %s vs random %s (%.0fs)' % (lab, R.fmt(out['RS_' + lab]['agg']), lab, json.dumps({k: [round(x, 5) for x in v] for k, v in out['RS_' + lab]['arm_vs_random'].items()}), time.time() - t0), flush=True)
    json.dump(out, open(a.json, 'w'), indent=1, default=float)

if __name__ == '__main__':
    main()
