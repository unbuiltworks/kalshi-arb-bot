"""Retest of acquisition (H1), fill-wake replenishment (H2) and event-driven cancellation (H3) under the improved
latency profile (pre-registration: reports/evidence/btc5m_latency_20261206/PREREG_latency_v1.md). Research only:
every P&L is SIMULATED (replay on PMData books with none of our orders); nothing is shadow, live, filled, settled or
realized. Uses the frozen cadence simulator through lat_sim.py; no PMData download (local windows only).

  python3 -I lat_run.py calib --controller-root ROOT --json OUT              (TRAIN: p_top_cur, p_top_fast)
  python3 -I lat_run.py test  --controller-root ROOT --p-top-cur X --p-top-fast Y --json OUT   (HELD-OUT)
"""
import argparse
import collections
import json
import os
import sys
import time
from multiprocessing import Pool

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'exec_cadence'))
import lat_sim as LS  # noqa: E402
import ec_sim as E  # noqa: E402
import ec_run as R  # noqa: E402
import pt_core as P  # noqa: E402
import hbt_benchmark as B  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
EVD = os.path.join(ROOT, 'reports', 'evidence', 'btc5m_latency_20261206')
CAD = os.path.join(ROOT, 'reports', 'evidence', 'btc5m_exec_cadence_20261206')
OPL = os.path.join(ROOT, 'reports', 'evidence', 'btc5m_order_plan_20261206')
ALPHA = 0.05 / 3
SEEDS = 10
THETA = 0.10
LIVE_REJECT = 0.321
#: live reject share by decision->venue latency bucket (latency_audit.json) and the live first / 2nd+ order mix
REJ_BY_LAT = [(0.5, 0.2432), (1.0, 0.2704), (1.5, 0.3659), (2.0, 0.4366), (3.0, 0.3964), (99.0, 0.3627)]
W_FIRST, W_LATER = 0.643, 0.357
#: improved profiles (PREREG section 3): OBS / SLOW place0, place1 scaled by the simulated harness ratio
#: after/before; cancel, cancel_pre, ev unchanged (the flags do not change the cancel path or the feed lag)
PROFILES = json.load(open(os.path.join(EVD, 'profiles.json'))) if os.path.exists(
    os.path.join(EVD, 'profiles.json')) else None

_G = {}


def rej_at(lat):
    for hi, r in REJ_BY_LAT:
        if lat < hi:
            return r
    return REJ_BY_LAT[-1][1]


def target_reject(prof, base):
    num = W_FIRST * rej_at(prof['place0']) + W_LATER * rej_at(prof['place1'])
    den = W_FIRST * rej_at(base['place0']) + W_LATER * rej_at(base['place1'])
    return LIVE_REJECT * num / den


def _init(root):
    for k, v in (PROFILES or {}).items():
        if not k.startswith('_'):
            E.LAT[k] = v
    C, Pm = B.load_policy('controller', root)
    _G['C'], _G['Pm'] = C, Pm


def _job(args):
    win, arm, prof, p_top, p_top_cur, rr_p, rs_times, seed = args
    p = _G.setdefault('W', {}).get(win[0])
    if p is None:
        p = P.prepare(win)
        _G['W'][win[0]] = p
    if p['up'] is None:
        return win[0], None
    r = LS.run(p, _G['C'], _G['Pm'], arm, prof, p_top, p_top_cur=p_top_cur, rr_p=rr_p, rs_times=rs_times,
               seed=seed)
    return win[0], {k: float(v) for k, v in r.items()}


def run_arm(pool, W, arm, prof, p_top, p_top_cur=None, rr=None, rs=None, seed=0):
    jobs = [(w, arm, prof, p_top, p_top_cur, None if rr is None else rr.get(w[0], 0.0),
             None if rs is None else rs.get(w[0], []), seed) for w in W]
    return {k: r for k, r in pool.imap_unordered(_job, jobs) if r is not None}


def adj(per):
    """per-window dicts with net := net_adj (the deciding, conversion-charged net)."""
    return {k: dict(v, net=v['net_adj']) for k, v in per.items()}


def compare(a, b):
    a, b = R.clean(a, b)
    aa, bb = adj(a), adj(b)
    return dict(n_windows=len(a),
                d_net_adj_w=P.cluster_boot(aa, bb, 'net', alpha=ALPHA),
                d_net_adj_per_usd=P.cluster_boot(aa, bb, ratio=True, alpha=ALPHA),
                d_net_w=P.cluster_boot(a, b, 'net', alpha=ALPHA),
                d_net_per_usd=P.cluster_boot(a, b, ratio=True, alpha=ALPHA),
                d_matched_w=P.cluster_boot(a, b, 'matched_pnl', alpha=ALPHA),
                d_residual_w=P.cluster_boot(a, b, 'residual_pnl', alpha=ALPHA),
                d_fills_w=P.cluster_boot(a, b, 'fills', alpha=ALPHA),
                d_capital_w=P.cluster_boot(a, b, 'capital', alpha=ALPHA))


def agg(per):
    a = R.agg(per)
    n = max(1, len(per))
    s = lambda m: sum(v.get(m, 0.0) for v in per.values())  # noqa: E731
    a.update(net_adj=s('net_adj'), net_adj_w=s('net_adj') / n, converted_fills_w=s('converted_fills') / n,
             converted_q_w=s('converted_fill_q') / n, converted_orders_w=s('converted_orders') / n)
    return a


def heldout():
    slugs = R._slugs(os.path.join(CAD, 'manifest_test.json')) | R._slugs(os.path.join(OPL,
                                                                                   'manifest_heldout_a1_all.json'))
    assert not (slugs & R._slugs(R.TRAIN_LIST)), 'held-out overlaps cadence train'
    W = P.list_windows({'2026-11-%02d' % d for d in range(1, 16)}, slugs=slugs)
    return [w for w in W if w[0] not in R.EXCLUDE]


def fmt(a):
    return json.dumps({k: (round(v, 5) if isinstance(v, float) else v) for k, v in a.items()})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=('calib', 'test'))
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--p-top-cur', type=float)
    ap.add_argument('--p-top-fast', type=float)
    ap.add_argument('--procs', type=int, default=4)
    ap.add_argument('--json', required=True)
    a = ap.parse_args()
    assert PROFILES, 'profiles.json missing'
    t0 = time.time()
    out = dict(mode=a.mode, label='SIMULATED (replay on PMData books); not realized', profiles=PROFILES)
    if a.mode == 'calib':
        W = R.windows('train')
        out['windows'] = [w[0] for w in W]
        with Pool(a.procs, initializer=_init, initargs=(a.controller_root,)) as pool:
            for prof, base in (('OBS', None), ('FAST', 'OBS')):
                tgt = LIVE_REJECT if base is None else target_reject(PROFILES[prof], E.LAT[base])
                c0 = run_arm(pool, W, dict(kind='C', name='C'), prof, 0.0)
                s = lambda m: sum(v[m] for v in c0.values())  # noqa: E731
                rej, po, jn = s('rejected'), s('po_subs'), s('joins')
                pt = max(0.0, (tgt * po - rej) / max(1e-9, jn - rej))
                c1 = run_arm(pool, W, dict(kind='C', name='C'), prof, pt)
                out[prof] = dict(target_reject=tgt, p_top=pt, C_no_topup=agg(c0), C_topup=agg(c1))
                print('[%s] target %.4f p_top %.4f | no top-up %s | top-up %s (%.0fs)' % (
                    prof, tgt, pt, fmt(agg(c0)), fmt(agg(c1)), time.time() - t0), flush=True)
    else:
        W = heldout()
        out['windows'] = [w[0] for w in W]
        print('held-out: %d windows %s' % (len(W), sorted({w[1] for w in W})), flush=True)
        res = {}
        with Pool(a.procs, initializer=_init, initargs=(a.controller_root,)) as pool:
            for cur, fast in (('SLOW', 'FAST_SLOW'), ('OBS', 'FAST')):
                r = {}
                c_cur = run_arm(pool, W, dict(kind='C', name='C'), cur, a.p_top_cur)
                for v in c_cur.values():
                    v['net_adj'] = v['net']
                c_fast = run_arm(pool, W, dict(kind='C', name='C'), fast, a.p_top_fast, p_top_cur=a.p_top_cur)
                r['C_cur'] = dict(agg=agg(c_cur), per_window=c_cur)
                r['C_fast'] = dict(agg=agg(c_fast), per_window=c_fast)
                h1 = compare(c_fast, c_cur)
                r['H1'] = dict(vs_C_cur=h1, criteria=dict(net_adj_vs_C_cur=h1['d_net_adj_w'][1] > 0,
                                                          net_adj_per_usd_vs_C_cur=h1['d_net_adj_per_usd'][1] > 0))
                print('[%s] C_cur %s\n[%s] C_fast %s\n  H1 %s (%.0fs)' % (cur, fmt(agg(c_cur)), fast, fmt(agg(c_fast)),
                                                                  fmt({k: v for k, v in h1.items()}), time.time() - t0),
                      flush=True)
                for h, kind, ctrl in (('H2', 'F', 'RS3'), ('H3', 'E1', 'RC1')):
                    per = run_arm(pool, W, dict(kind=kind, theta=THETA, name=kind), fast, a.p_top_fast,
                                  p_top_cur=a.p_top_cur)
                    if ctrl == 'RS3':
                        rnd = [run_arm(pool, W, dict(kind='RS3', name='RS3'), fast, a.p_top_fast,
                                       p_top_cur=a.p_top_cur, rs=R.rs_from(per, s), seed=s) for s in range(SEEDS)]
                    else:
                        rr = R.rr_from(per)
                        rnd = [run_arm(pool, W, dict(kind='RC1', name='RC1'), fast, a.p_top_fast,
                                       p_top_cur=a.p_top_cur, rr=rr, seed=s) for s in range(SEEDS)]
                    rm = R.mean_over(rnd)
                    vc, vr = compare(per, c_fast), compare(per, rm)
                    r[h] = dict(arm=kind, agg=agg(per), per_window=per, vs_C_fast=vc, vs_random=vr,
                                random_agg=agg(rm),
                                criteria=dict(net_adj_vs_C_fast=vc['d_net_adj_w'][1] > 0,
                                              net_adj_vs_random=vr['d_net_adj_w'][1] > 0))
                    print('[%s] %s %s %s\n  vs C_fast %s\n  vs %s %s (%.0fs)' % (
                        fast, h, kind, fmt(agg(per)), fmt(vc), ctrl, fmt(vr), time.time() - t0), flush=True)
                res[fast] = r
        out['results'] = res
        verdict = {}
        for h in ('H1', 'H2', 'H3'):
            c = res['FAST_SLOW'][h]['criteria']
            obs = res['FAST'][h]['criteria']
            verdict[h] = dict(c, PASS=all(c.values()), obs_consistent=all(obs.values()))
        out['verdict'] = verdict
        print('VERDICT %s' % json.dumps(verdict), flush=True)
    json.dump(out, open(a.json, 'w'), indent=1, default=float)


if __name__ == '__main__':
    main()
