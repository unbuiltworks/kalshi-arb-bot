"""Arm runner for the BTC5m event-driven execution study (pre-registration: reports/evidence/btc5m_exec_cadence_20261206/
PREREG_exec_cadence_v1.md). Research only: every P&L is SIMULATED (replay on PMData books with none of our orders);
nothing is shadow, live, filled, settled or realized.

  python3 -I ec_run.py calib  --controller-root ROOT --json OUT          (train: control reject share -> p_top)
  python3 -I ec_run.py tune   --controller-root ROOT --p-top X --json OUT (train: theta grid for E1/E2, OBS)
  python3 -I ec_run.py test   --controller-root ROOT --p-top X --theta T --set test --json OUT
       (C, E1, RC1, E2, RC2, E3, RS3 under OBS and SLOW; window-cluster bootstrap; pre-registered verdict)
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
import ec_sim as E  # noqa: E402
import pt_core as P  # noqa: E402
import hbt_benchmark as B  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
EVD = os.path.join(ROOT, 'reports', 'evidence', 'btc5m_exec_cadence_20261206')
LIVE_REJECT_SHARE = 0.321          # latency_audit.py: 840 / 2,617 post-only orders
ALPHA = 0.05 / 3                    # Bonferroni over the three variants (98.33% CIs)
SEEDS = int(os.environ.get('EC_SEEDS', '10'))
THETA_GRID = (0.10, 0.25, 0.50)
EXCLUDE = {'cpc-btc-updown-5m-2026-11-08-1800z'}      # book starts at 47.6 s (pmdata README)

_G = {}


def _init(root):
    C, Pm = B.load_policy('controller', root)
    _G['C'], _G['Pm'] = C, Pm


def _job(args):
    win, arm, lat, p_top, rr_p, rs_times, seed = args
    p = _G.setdefault('W', {}).get(win[0])
    if p is None:
        p = P.prepare(win)
        _G['W'][win[0]] = p
    if p['up'] is None:
        return win[0], None
    r = E.run_window(p, _G['C'], _G['Pm'], arm, lat=lat, p_top=p_top, rr_p=rr_p, rs_times=rs_times, seed=seed)
    return win[0], {k: float(v) for k, v in r.items()}


#: TRAIN = exactly the 89 PMData windows earlier studies already used and this study tuned on (train_windows.json:
#: the 180 downloads in the ledger before this study, minus EXCLUDE). Frozen as a list, not re-derived from disk.
TRAIN_LIST = os.path.join(EVD, 'train_windows.json')


def _slugs(path):
    d = json.load(open(path))
    if isinstance(d, dict):
        d = d['slugs']
    return {m['market_slug'] if isinstance(m, dict) else m for m in d}


def windows(kind, manifest=None):
    if kind == 'train':
        slugs = _slugs(TRAIN_LIST)
        if manifest:
            assert not (slugs & _slugs(manifest)), 'train and test overlap'
    else:
        slugs = _slugs(manifest)
    W = P.list_windows({'2026-11-%02d' % d for d in range(1, 16)}, slugs=slugs)
    return [w for w in W if w[0] not in EXCLUDE]


def run_arm(pool, W, arm, lat, p_top, rr=None, rs=None, seed=0):
    jobs = []
    for w in W:
        rr_p = None if rr is None else rr.get(w[0], 0.0)
        rs_t = None if rs is None else rs.get(w[0], [])
        jobs.append((w, arm, lat, p_top, rr_p, rs_t, seed))
    out = {}
    for k, r in pool.imap_unordered(_job, jobs):
        if r is not None:
            out[k] = r
    return out


def mean_over(pers):
    out = {}
    for k in pers[0]:
        d = collections.defaultdict(float)
        for per in pers:
            for m, v in per[k].items():
                d[m] += v / len(pers)
        out[k] = dict(d)
    return out


def agg(per):
    ks = sorted(per)
    n = len(ks)
    s = lambda m: sum(per[k].get(m, 0.0) for k in ks)  # noqa: E731
    cap = s('capital')
    a = P.agg(per)
    a.update(fills_w=s('fills') / n, maker_w=s('maker_fills') / n, taker_w=s('taker_fills') / n,
             through_share=s('through_fills') / max(1e-9, s('maker_fills')),
             m30_through_c=100 * s('m30_through') / max(1e-9, s('through_q')),
             m30_queue_c=100 * s('m30_queue') / max(1e-9, s('queue_q')),
             settle_through_c=100 * s('settle_through') / max(1e-9, s('through_q')),
             settle_queue_c=100 * s('settle_queue') / max(1e-9, s('queue_q')),
             cancels_w=s('cancels') / n, ev_cancels_w=s('ev_cancels') / n, ev_steps_w=s('ev_steps') / n,
             requests_w=s('requests') / n, subs_w=s('subs') / n,
             reject_share=s('rejected') / max(1e-9, s('po_subs')),
             fills_after_ev_cancel_w=s('fills_after_ev_cancel') / n,
             net_per_usd_c=100 * s('net') / cap if cap else None,
             sim_error_windows=sum(1 for k in ks if per[k].get('sim_error')))
    return a


def clean(*pers):
    """windows where no arm of the comparison hit a simulator error (prereg section 5)"""
    keys = set(pers[0])
    for per in pers:
        keys &= {k for k, v in per.items() if not v.get('sim_error')}
    return [{k: per[k] for k in keys} for per in pers]


def compare(arm, base, alpha=ALPHA):
    arm, base = clean(arm, base)
    return dict(n_windows=len(arm),d_net_w=P.cluster_boot(arm, base, 'net', alpha=alpha),
                d_net_per_usd=P.cluster_boot(arm, base, ratio=True, alpha=alpha),
                d_matched_w=P.cluster_boot(arm, base, 'matched_pnl', alpha=alpha),
                d_residual_w=P.cluster_boot(arm, base, 'residual_pnl', alpha=alpha),
                d_fees_w=P.cluster_boot(arm, base, 'fees', alpha=alpha),
                d_fills_w=P.cluster_boot(arm, base, 'fills', alpha=alpha))


def rr_from(per):
    return {k: (v['fires'] / v['checks'] if v.get('checks') else 0.0) for k, v in per.items()}


def rs_from(per, seed):
    rng = np.random.default_rng(1000 + seed)
    return {k: sorted(rng.uniform(E.FIRST_STEP_S, E.T_DECIDE_END, int(round(v['ev_steps']))).tolist())
            for k, v in per.items()}


def fmt(a):
    return json.dumps({k: (round(v, 5) if isinstance(v, float) else v) for k, v in a.items()})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=('calib', 'tune', 'test'))
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--set', default='train', choices=('train', 'test'))
    ap.add_argument('--manifest', default=os.path.join(EVD, 'manifest_test.json'))
    ap.add_argument('--p-top', type=float, default=0.0)
    ap.add_argument('--theta', type=float)
    ap.add_argument('--lats', default='SLOW,OBS')
    ap.add_argument('--procs', type=int, default=4)
    ap.add_argument('--json', required=True)
    a = ap.parse_args()
    W = windows(a.set, a.manifest if os.path.exists(a.manifest) else None)
    print('%s set: %d windows (dates %s)' % (a.set, len(W), sorted({w[1] for w in W})), flush=True)
    out = dict(mode=a.mode, set=a.set, windows=[w[0] for w in W], p_top=a.p_top, theta=a.theta,
               label='SIMULATED (replay on PMData books); not realized')
    t0 = time.time()
    with Pool(a.procs, initializer=_init, initargs=(a.controller_root,)) as pool:
        if a.mode == 'calib':
            c0 = run_arm(pool, W, dict(kind='C', name='C'), 'OBS', 0.0)
            ag = agg(c0)
            s = lambda m: sum(v[m] for v in c0.values())  # noqa: E731
            rej, po, jn = s('rejected'), s('po_subs'), s('joins')
            # extra rejects needed among joins not already rejected by the book
            p_top = max(0.0, (LIVE_REJECT_SHARE * po - rej) / max(1e-9, jn - rej))
            c1 = run_arm(pool, W, dict(kind='C', name='C'), 'OBS', p_top)
            out.update(C_no_topup=ag, p_top=p_top, C_topup=agg(c1),
                       live_targets=dict(reject_share=LIVE_REJECT_SHARE, fills_w=7.73, fill_frac=0.674))
            print('C (no top-up) %s' % fmt(ag))
            print('p_top %.4f -> C %s' % (p_top, fmt(agg(c1))))
        elif a.mode == 'tune':
            ctl = run_arm(pool, W, dict(kind='C', name='C'), 'OBS', a.p_top)
            out['C'] = agg(ctl)
            print('C  %s (%.0fs)' % (fmt(out['C']), time.time() - t0), flush=True)
            for kind in ('E1', 'E2'):
                for th in THETA_GRID:
                    per = run_arm(pool, W, dict(kind=kind, theta=th, name=kind), 'OBS', a.p_top)
                    cmp_ = compare(per, ctl, alpha=0.05)
                    out['%s_%.2f' % (kind, th)] = dict(agg=agg(per), vs_C=cmp_)
                    print('%s theta %.2f %s | dnet/w vs C %s (%.0fs)' % (
                        kind, th, fmt(agg(per)), [round(x, 5) for x in cmp_['d_net_w']], time.time() - t0),
                        flush=True)
            per = run_arm(pool, W, dict(kind='E3', name='E3'), 'OBS', a.p_top)
            cmp_ = compare(per, ctl, alpha=0.05)
            out['E3'] = dict(agg=agg(per), vs_C=cmp_)
            print('E3 %s | dnet/w vs C %s (%.0fs)' % (fmt(agg(per)), [round(x, 5) for x in cmp_['d_net_w']],
                                                       time.time() - t0), flush=True)
        else:
            assert a.theta is not None
            for lat in a.lats.split(','):
                res = {}
                ctl = run_arm(pool, W, dict(kind='C', name='C'), lat, a.p_top)
                res['C'] = dict(agg=agg(ctl), per_window=ctl)
                print('[%s] C  %s (%.0fs)' % (lat, fmt(res['C']['agg']), time.time() - t0), flush=True)
                for v, ctrl in (('E1', 'RC1'), ('E2', 'RC2'), ('E3', 'RS3')):
                    arm = dict(kind=v, theta=a.theta, name=v)
                    per = run_arm(pool, W, arm, lat, a.p_top)
                    if ctrl == 'RS3':
                        rnd = [run_arm(pool, W, dict(kind='RS3', name='RS3'), lat, a.p_top, rs=rs_from(per, s),
                                       seed=s) for s in range(SEEDS)]
                    else:
                        rr = rr_from(per)
                        rnd = [run_arm(pool, W, dict(kind=ctrl, name=ctrl), lat, a.p_top, rr=rr, seed=s)
                               for s in range(SEEDS)]
                    rm = mean_over(rnd)
                    vc, vr = compare(per, ctl), compare(per, rm)
                    crit = dict(net_vs_C=vc['d_net_w'][1] > 0, net_vs_random=vr['d_net_w'][1] > 0)
                    res[v] = dict(agg=agg(per), per_window=per, vs_C=vc, vs_random=vr, criteria=crit)
                    res[ctrl] = dict(agg=agg(rm), per_window=rm)
                    print('[%s] %s %s\n      vs C dnet/w %s dnet/$ %s | vs %s dnet/w %s (%.0fs)' % (
                        lat, v, fmt(res[v]['agg']), [round(x, 5) for x in vc['d_net_w']],
                        [round(x, 5) for x in vc['d_net_per_usd']], ctrl, [round(x, 5) for x in vr['d_net_w']],
                        time.time() - t0), flush=True)
                    print('[%s] %s %s' % (lat, ctrl, fmt(res[ctrl]['agg'])), flush=True)
                out[lat] = res
            # pre-registered verdict: SLOW decides; CI lower bounds > 0 vs C and vs random
            verdict = {}
            for v in ('E1', 'E2', 'E3'):
                c = out['SLOW'][v]['criteria'] if 'SLOW' in out else {}
                verdict[v] = dict(c, PASS=bool(c) and all(c.values()))
            out['verdict'] = verdict
            print('VERDICT %s' % json.dumps(verdict))
    json.dump(out, open(a.json, 'w'), indent=1, default=float)


if __name__ == '__main__':
    main()
