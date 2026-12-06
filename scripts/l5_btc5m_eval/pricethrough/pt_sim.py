"""Arm runner for the price-through avoidance rules (pre-registration: reports/evidence/btc5m_pricethrough_20261206/
PREREG_pricethrough_v1.md). Research only; every P&L is SIMULATED on PMData books; nothing is realized.

Arms (all on the release controller decide() of 8f2cbe6f6, live configuration + completion-only taker):
  C        control: the controller unchanged (gate logs, never fires)
  R1/R2/R3 the controller + one rule (rules.RULES): skip NEW OPEN/EXTEND post-only orders (resting untouched)
  RRk      random-removal control for Rk: fires on each eligible event with the per-window probability
           fires(Rk, w) / eligible(Rk, w) measured in Rk's own run (same removal volume, random choice); averaged
           over RR_SEEDS seeds
Primary simulator: hftbacktest RiskAverseQueueModel, OBS latency (0.174 s entry, 0.05 s response).
Secondary: CLS CAL and CLS HAZARD (5 paired seeds) -- reported, not used for the pass decision.

usage:
  python3 -I pt_sim.py --set train --controller-root ROOT --json OUT        (tuning; train dates only)
  python3 -I pt_sim.py --set test  --controller-root ROOT --json OUT        (the pre-registered test)
"""
import argparse
import collections
import json
import os
import sys
import time

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pt_core as P  # noqa: E402
import rules as RL  # noqa: E402
import hbt_benchmark as B  # noqa: E402

TRAIN_DATES = {'2026-11-%02d' % d for d in range(8, 13)}
TEST_DATES = {'2026-11-13', '2026-11-14'}
RR_SEEDS = int(os.environ.get("PT_RR_SEEDS", "20"))
CLS_SEEDS = 5


def run_arm(W, C, Pm, rule=None, rr_p=None, name='C', seed=0, sim='HBT', log=None, pull=False, queue='RA',
            latency='OBS'):
    g = P.Gate(C, rule=rule, rr_p=rr_p, seed=seed, name=name, log=log, pull=pull)
    per, fires = {}, {}
    for p in W:
        g.reset(p['slug'])
        if sim == 'HBT':
            r = P.run_hbt_window(p, g, Pm, queue=queue, latency=latency)
            r.pop('fill_log', None)
        else:
            r = P.run_cls_window(p, g, Pm, sim, seeds=CLS_SEEDS)
        per[p['slug']] = r
        fires[p['slug']] = (g.n_fire, g.n_elig)
    return per, fires


def mean_over(pers):
    keys = pers[0].keys()
    out = {}
    for k in keys:
        d = collections.defaultdict(float)
        for per in pers:
            for m, v in per[k].items():
                if isinstance(v, (int, float)):
                    d[m] += v / len(pers)
        out[k] = dict(d)
    return out


def compare(arm, ctl, rr, alpha):
    res = {}
    for lab, base in (('vs_C', ctl), ('vs_RR', rr)):
        if base is None:
            continue
        res[lab] = dict(
            d_net_w=P.cluster_boot(arm, base, 'net', alpha=alpha),
            d_net_per_usd=P.cluster_boot(arm, base, ratio=True, alpha=alpha),
            d_matched_pnl_w=P.cluster_boot(arm, base, 'matched_pnl', alpha=alpha),
            d_residual_pnl_w=P.cluster_boot(arm, base, 'residual_pnl', alpha=alpha),
            d_matched_ct_w=P.cluster_boot(arm, base, 'matched_ct', alpha=alpha),
            d_fills_w=P.cluster_boot(arm, base, 'fills', alpha=alpha))
    return res


def verdict(cmp_hbt, arm_agg, ctl_agg):
    c = cmp_hbt
    crit = dict(
        net_vs_C=c['vs_C']['d_net_w'][1] > 0,
        net_vs_RR=c['vs_RR']['d_net_w'][1] > 0,
        net_per_usd_vs_C=c['vs_C']['d_net_per_usd'][1] > 0,
        fills_guard=(arm_agg['fills_w'] or 0) >= 0.5 * (ctl_agg['fills_w'] or 0),
        matched_guard=arm_agg['matched_ct'] >= 0.5 * ctl_agg['matched_ct'])
    crit['PASS'] = all(crit.values())
    return crit


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--set', choices=('train', 'test'), required=True)
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--rules', default=','.join(RL.RULES))
    ap.add_argument('--candidates', action='store_true', help='train only: use rules.CANDIDATES (pull as named)')
    ap.add_argument('--robust', default='RA:FAST,RA:SLOW,POW3:OBS')
    ap.add_argument('--cls', default='CAL,HAZARD')
    ap.add_argument('--alpha', type=float, default=RL.ALPHA)
    ap.add_argument('--json')
    a = ap.parse_args()
    dates = TRAIN_DATES if a.set == 'train' else TEST_DATES
    if a.candidates:
        assert a.set == 'train', 'candidates are for train tuning only'
    table = RL.CANDIDATES if a.candidates else RL.RULES
    C, Pm = B.load_policy('controller', a.controller_root)
    W = [P.prepare(w) for w in P.list_windows(dates)]
    excl = [p['slug'] for p in W if p['up'] is None]
    W = [p for p in W if p['up'] is not None]
    print('%s set: %d windows with INFERRED settlement (%d AMBIGUOUS excluded: %s); dates %s' % (
        a.set, len(W), len(excl), excl, sorted({p['date'] for p in W})))
    out = dict(set=a.set, windows=[dict(slug=p['slug'], up_won=p['up'], label=p['lab']) for p in W],
               excluded=excl, alpha=a.alpha, label='SIMULATED (replay on PMData books); not realized')
    t0 = time.time()
    ctl, _ = run_arm(W, C, Pm, name='C')
    out['HBT_C'] = dict(agg=P.agg(ctl), per_window=ctl)
    print('C   HBT RA/OBS %s (%.1fs)' % (json.dumps({k: round(v, 5) if isinstance(v, float) else v
                                                     for k, v in P.agg(ctl).items()}), time.time() - t0))
    cls_ctl = {m: run_arm(W, C, Pm, name='C', sim=m)[0] for m in a.cls.split(',') if m}
    for m, per in cls_ctl.items():
        out['CLS_%s_C' % m] = dict(agg=P.agg(per))
    for rn in a.rules.split(','):
        rule = table[rn]
        pull = a.candidates and not rn.endswith('_SKIP')
        arm, fires = run_arm(W, C, Pm, rule=rule, name=rn, pull=pull)
        rr_p = {k: (f / e if e else 0.0) for k, (f, e) in fires.items()}
        rrs = [run_arm(W, C, Pm, rr_p=rr_p, name='RR' + rn, seed=s, pull=pull)[0] for s in range(RR_SEEDS)]
        rr = mean_over(rrs)
        cmp_ = compare(arm, ctl, rr, a.alpha)
        v = verdict(cmp_, P.agg(arm), P.agg(ctl))
        out['HBT_' + rn] = dict(agg=P.agg(arm), per_window=arm, fires=fires,
                                fire_rate=sum(f for f, _ in fires.values()) / max(1, sum(e for _, e in fires.values())),
                                rr_agg=P.agg(rr), compare=cmp_, verdict=v)
        print('%-3s HBT fire %.3f %s' % (rn, out['HBT_' + rn]['fire_rate'],
                                         json.dumps({k: round(x, 5) if isinstance(x, float) else x
                                                     for k, x in P.agg(arm).items()})))
        print('    RR  %s' % json.dumps({k: round(x, 5) if isinstance(x, float) else x for k, x in P.agg(rr).items()}))
        for lab, d in cmp_.items():
            print('    %s: %s' % (lab, '  '.join('%s %+.5f [%+.5f, %+.5f]' % ((k,) + tuple(x)) for k, x in d.items())))
        print('    verdict: %s' % v)
        for rob in [x for x in a.robust.split(',') if x]:
            q, lat = rob.split(':')
            c0, _ = run_arm(W, C, Pm, name='C', queue=q, latency=lat)
            a1, _ = run_arm(W, C, Pm, rule=rule, name=rn, pull=pull, queue=q, latency=lat)
            out['HBT_%s_%s_%s' % (q, lat, rn)] = dict(
                agg=P.agg(a1), agg_C=P.agg(c0), d_net_w=P.cluster_boot(a1, c0, 'net', alpha=a.alpha),
                d_net_per_usd=P.cluster_boot(a1, c0, ratio=True, alpha=a.alpha))
            print('    HBT %-4s %-4s (robustness) d_net_w %s  d_net/$ %s' % (
                q, lat, '%+.5f [%+.5f, %+.5f]' % out['HBT_%s_%s_%s' % (q, lat, rn)]['d_net_w'],
                '%+.4f [%+.4f, %+.4f]' % out['HBT_%s_%s_%s' % (q, lat, rn)]['d_net_per_usd']))
        for m in cls_ctl:
            ca, _ = run_arm(W, C, Pm, rule=rule, name=rn, sim=m, pull=pull)
            out['CLS_%s_%s' % (m, rn)] = dict(agg=P.agg(ca), d_net_w=P.cluster_boot(ca, cls_ctl[m], 'net', alpha=a.alpha),
                                              d_net_per_usd=P.cluster_boot(ca, cls_ctl[m], ratio=True, alpha=a.alpha))
            print('    CLS %-6s arm net/w %+.5f vs C %+.5f  d_net_w %s  d_net/$ %s' % (
                m, P.agg(ca)['net_w'], P.agg(cls_ctl[m])['net_w'],
                '%+.5f [%+.5f, %+.5f]' % out['CLS_%s_%s' % (m, rn)]['d_net_w'],
                '%+.4f [%+.4f, %+.4f]' % out['CLS_%s_%s' % (m, rn)]['d_net_per_usd']))
    out['elapsed_s'] = time.time() - t0
    if a.json:
        with open(a.json, 'w') as fh:
            json.dump(out, fh, indent=1, default=float)


if __name__ == '__main__':
    main()
