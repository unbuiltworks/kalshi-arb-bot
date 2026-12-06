"""Arm runner for the whole-order-plan selector PS1 (pre-registration PREREG_order_plan_v1.md). Research only; every
P&L is SIMULATED (replay on PMData books that contain none of our orders); nothing is realized.

Arms, all on the release controller decide() of 8f2cbe6f6 (live params + completion-only taker), PRIMARY execution
= hftbacktest RiskAverse queue, SLOW latency (0.313 s entry), extra post-only rejects to the live 32.1%:
  C     control: the controller unchanged
  PS1   C + the plan selector (op_core.Selector, EXM1 frozen model, evaluate_plan from the integrated tip)
  RAND  same-volume random control: PS1's per-window drop rate, deeper-shift distribution and cancel rate applied
        at random to the controller's orders (10 seeds, averaged)
Equal-capital control: net per $ deployed (sum net / sum capital) vs C.
Secondary (reported, not deciding): hbt RA/OBS without extra rejects (C vs PS1) and CLS CAL (C vs PS1).

usage: python3 -I op_sim.py --set heldout --manifest M.json --controller-root R --oplan-root T --model EXM1.json --json OUT
       python3 -I op_sim.py --set train ...   (design run on the 90 train windows; in-sample, disclosed)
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
import op_core as O  # noqa: E402
import ctl  # noqa: E402

P = O.P
TRAIN_DATES = {'2026-11-%02d' % d for d in range(8, 15)}
RAND_SEEDS = int(os.environ.get('OP_RAND_SEEDS', '10'))
ALPHA = 0.05
LIMITS = dict(side_cap='0.30', total_cap='0.40', unmatched_cap='0.10', loss_cap='0.20')
METRICS = ('net', 'matched_pnl', 'residual_pnl', 'fees', 'matched_ct', 'capital', 'fills', 'contracts',
           'lock_reached', 'lock_kept')


def run_arm(W, mk, Pm, queue='RA', latency='SLOW', sim='HBT'):
    per = {}
    for p in W:
        pol = mk()
        pol.reset(p['slug'])
        if sim == 'HBT':
            r = O.run_window(p, pol, Pm, queue=queue, latency=latency)
            r.pop('fill_log', None)
        else:
            r = P.run_cls_window(p, pol, Pm, sim, seeds=5)
        per[p['slug']] = {k: float(v) for k, v in r.items() if isinstance(v, (int, float)) and v is not None}
    return per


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
    a = P.agg(per)
    ks = sorted(per)
    a['lock_reached'] = sum(per[k].get('lock_reached', 0) for k in ks)
    a['lock_kept'] = sum(per[k].get('lock_kept', 0) for k in ks)
    a['lock_kept_share'] = a['lock_kept'] / a['lock_reached'] if a['lock_reached'] else None
    return a


def compare(arm, base, alpha=ALPHA):
    return dict(d_net_w=P.cluster_boot(arm, base, 'net', alpha=alpha),
                d_net_per_usd=P.cluster_boot(arm, base, ratio=True, alpha=alpha),
                d_matched_pnl_w=P.cluster_boot(arm, base, 'matched_pnl', alpha=alpha),
                d_residual_pnl_w=P.cluster_boot(arm, base, 'residual_pnl', alpha=alpha),
                d_fees_w=P.cluster_boot(arm, base, 'fees', alpha=alpha),
                d_capital_w=P.cluster_boot(arm, base, 'capital', alpha=alpha),
                d_fills_w=P.cluster_boot(arm, base, 'fills', alpha=alpha))


def windows(a):
    if a.set == 'train':
        W = P.list_windows(TRAIN_DATES)
    else:
        with open(a.manifest) as fh:
            slugs = {x['market_slug'] for x in json.load(fh)}
        W = P.list_windows({w[-16:-6] for w in slugs}, slugs=slugs)
        missing = slugs - {w[0] for w in W}
        assert not missing, 'held-out files missing: %s' % sorted(missing)
    W = [P.prepare(w) for w in W]
    excl = [p['slug'] for p in W if p['up'] is None]
    return [p for p in W if p['up'] is not None], excl


def fmt(d):
    return '  '.join('%s %+.5f [%+.5f, %+.5f]' % ((k,) + tuple(x)) for k, x in d.items())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--set', choices=('train', 'heldout'), required=True)
    ap.add_argument('--manifest')
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--oplan-root', required=True)
    ap.add_argument('--model', required=True)
    ap.add_argument('--secondary', default='OBS,CLS_CAL')
    ap.add_argument('--json')
    a = ap.parse_args()
    t0 = time.time()
    with open(a.model) as fh:
        model = json.load(fh)
    rx = float(model['reject_extra_p'])
    C = ctl.load(a.controller_root)
    Pm = ctl.params(C, **ctl.TAKER_KW)
    opv = O.load_opv(a.oplan_root)
    W, excl = windows(a)
    print('%s: %d windows with INFERRED settlement (%d AMBIGUOUS excluded: %s); dates %s; extra reject p %.4f' % (
        a.set, len(W), len(excl), excl, sorted({p['date'] for p in W}), rx))
    out = dict(set=a.set, label='SIMULATED (replay on PMData books); not realized', excluded=excl,
               windows=[dict(slug=p['slug'], up_won=p['up'], label=p['lab']) for p in W], model=model['version'],
               reject_extra_p=rx, alpha=ALPHA, limits=LIMITS)
    ctl_ = run_arm(W, lambda: O.Outer(C, rx), Pm)
    sel = O.Selector(C, model, opv, LIMITS)
    ps1 = run_arm(W, lambda: O.Outer(sel, rx), Pm)
    rates = O.rand_rates(sel.stats)
    rands = [run_arm(W, lambda s=s: O.Outer(O.Rand(C, rates, s), rx), Pm) for s in range(RAND_SEEDS)]
    rnd = mean_over(rands)
    st = collections.Counter()
    for s in sel.stats.values():
        st.update(s)
    cmp_c, cmp_r = compare(ps1, ctl_), compare(ps1, rnd)
    A = {k: agg(v) for k, v in (('C', ctl_), ('PS1', ps1), ('RAND', rnd))}
    crit = dict(net_vs_C=cmp_c['d_net_w'][1] > 0, net_vs_RAND=cmp_r['d_net_w'][1] > 0,
                net_per_usd_vs_C=cmp_c['d_net_per_usd'][1] > 0,
                fills_guard=(A['PS1']['fills_w'] or 0) >= 0.5 * (A['C']['fills_w'] or 0),
                matched_guard=A['PS1']['matched_ct'] >= 0.5 * A['C']['matched_ct'])
    crit['PASS'] = all(crit.values())
    out['primary'] = dict(execution='hbt RA/SLOW + extra rejects', agg=A, per_window=dict(C=ctl_, PS1=ps1, RAND=rnd),
                          vs_C=cmp_c, vs_RAND=cmp_r, verdict=crit, selector_stats=dict(st),
                          rand_rates_mean={k: float(np.mean([r[k] if k != 'shift' else r[k][0] for r in rates.values()]))
                                           for k in ('drop', 'cancel', 'shift')})
    print('PRIMARY hbt RA/SLOW + rejects (SIMULATED)')
    for k, v in A.items():
        print('  %-4s %s' % (k, json.dumps({x: round(y, 5) if isinstance(y, float) else y for x, y in v.items()})))
    print('  PS1 vs C    : ' + fmt(cmp_c))
    print('  PS1 vs RAND : ' + fmt(cmp_r))
    print('  selector: %s' % dict(st))
    print('  verdict: %s' % crit)
    sec = {}
    for s in [x for x in a.secondary.split(',') if x]:
        if s == 'OBS':
            c0 = run_arm(W, lambda: O.Outer(C, 0.0), Pm, latency='OBS')
            s1 = O.Selector(C, model, opv, LIMITS)
            a1 = run_arm(W, lambda: O.Outer(s1, 0.0), Pm, latency='OBS')
        else:
            c0 = run_arm(W, lambda: C, Pm, sim=s.split('_')[1])
            a1 = run_arm(W, lambda: O.Selector(C, model, opv, LIMITS), Pm, sim=s.split('_')[1])
        sec[s] = dict(agg_C=P.agg(c0), agg_PS1=P.agg(a1), vs_C=compare(a1, c0))
        print('SECONDARY %s: C net/w %+.5f PS1 net/w %+.5f | %s' % (s, P.agg(c0)['net_w'], P.agg(a1)['net_w'],
                                                                 fmt({k: sec[s]['vs_C'][k] for k in
                                                                      ('d_net_w', 'd_net_per_usd')})))
    out['secondary'] = sec
    out['elapsed_s'] = time.time() - t0
    if a.json:
        with open(a.json, 'w') as fh:
            json.dump(out, fh, indent=1, default=float)


if __name__ == '__main__':
    main()
