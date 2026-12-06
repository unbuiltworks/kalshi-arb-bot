"""CLS in-position under-fill: where it is, and fill models that fix or bracket it (2026-12-06).

Actual (the 122 live windows, venue-confirmed fills) vs the CLS stepping the deployed parameters, by the ROLE of
the order at placement:
  OPEN (placed while flat), TRAJECTORY_ADD (same-side extension sizing), WIN_WIN (payoff completion sizing),
  REC (recovery maker), TAKER (completion-only crossing order), OTHER.
Actual roles: step_why in (RECOVERY_MAKER, STRADDLE_COMPLETING_CROSS) -> REC/TAKER, opening_order -> OPEN,
else the STEP's size_why for that side.
Fill models (all calibrated on the LIVE plan only; no treatment outcome is used):
  ORIGINAL     the pre-registered CLS (no taker completion)
  TAKER        + the completion-only taker every live campaign ran with (emulated executor gate)
  LOW / CAL / HIGH  TAKER + in-position queue hazard x and dead-on-clear x, chosen so LOW under-fills and HIGH
               over-fills the actual 7.90 fills/window, CAL closest on capital AND net/$
  PESSIMISTIC  TAKER with hazards not rescaled for post-only rejections (CLS_REJ = 0)
usage: python3 -I fill_diag.py CONTROLLER_ROOT [--seeds 10] [--grid] [--json out.json]
"""
import argparse, collections, json, os, sys, zlib
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import cls, ctl, data  # noqa: E402

REC = ('RECOVERY_MAKER',)
HAZ_ORIG = dict(cls.HAZ)
MODELS = collections.OrderedDict([
    ('ORIGINAL', dict(taker=False, haz=HAZ_ORIG, pos_haz=1.0, pos_dead=1.0)),
    ('TAKER', dict(taker=True, haz=HAZ_ORIG, pos_haz=1.0, pos_dead=1.0)),
])
#: the named models used by every later study (chosen from the --grid run; LIVE plan only)
NAMED = collections.OrderedDict([
    ('LOW', dict(taker=True, haz=HAZ_ORIG, pos_haz=1.0, pos_dead=1.0)),
    ('CAL', dict(taker=True, haz=HAZ_ORIG, pos_haz=1.5, pos_dead=0.0)),
    ('HIGH', dict(taker=True, haz=HAZ_ORIG, pos_haz=2.0, pos_dead=0.0)),
    ('PESSIMISTIC', dict(taker=True, haz=dict(cls.HAZ_RAW), pos_haz=1.0, pos_dead=1.0)),
])


def actual_role(x):
    if x.get('step_why') == 'STRADDLE_COMPLETING_CROSS':
        return 'TAKER'
    if x.get('step_why') in REC:
        return 'REC'
    if x.get('opening_order'):
        return 'OPEN'
    return x.get('size_why') or 'OTHER'


def set_model(M):
    cls.HAZ, cls.POS_HAZ_MULT, cls.POS_DEAD_MULT = dict(M['haz']), M['pos_haz'], M['pos_dead']


def run_model(C, M, WIN, STEPS, UPW, seeds):
    set_model(M)
    P = ctl.params(C, **(ctl.TAKER_KW if M['taker'] else {}))
    roles = collections.defaultdict(lambda: [0.0, 0.0])   # fills, capital
    net = cap = fl = 0.0
    for s in WIN:
        for i in range(seeds):
            r = cls.simulate(C, P, P, STEPS[s], UPW[s], seed=zlib.crc32(('%s|%d' % (s, i)).encode()))
            net += r['net'] / seeds
            cap += r['capital'] / seeds
            fl += r['fills'] / seeds
            for _k, role, _sd, q, px in r['fill_log']:
                roles[role][0] += 1 / seeds
                roles[role][1] += q * px / seeds
    n = len(WIN)
    return dict(net_w=net / n, cap_w=cap / n, fills_w=fl / n, net_per_usd=net / cap if cap else 0.0,
                roles={k: (v[0] / n, v[1] / n) for k, v in roles.items()})


def show(lab, r, act=None):
    print('  %-12s fills/window %.2f capital/window %.4f net/window %+.5f net/$ %+.2fc | by role (fills, $): %s'
          % (lab, r['fills_w'], r['cap_w'], r['net_w'], 100 * r['net_per_usd'],
             ', '.join('%s %.2f/%.4f' % (k, v[0], v[1]) for k, v in sorted(r['roles'].items()))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--seeds', type=int, default=10)
    ap.add_argument('--grid', action='store_true')
    ap.add_argument('--json')
    A = ap.parse_args()
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    n = len(WIN)
    act = collections.defaultdict(lambda: [0.0, 0.0])
    for s in WIN:
        for x in FW.get(s, []):
            act[actual_role(x)][0] += 1
            act[actual_role(x)][1] += x['q'] * x['p']
    a_net = sum(x['q'] * ((1.0 if x['won'] else 0.0) - x['p']) for s in WIN for x in FW.get(s, []))
    a_cap = sum(x['q'] * x['p'] for s in WIN for x in FW.get(s, []))
    A_ = dict(net_w=a_net / n, cap_w=a_cap / n, fills_w=sum(v[0] for v in act.values()) / n,
              net_per_usd=a_net / a_cap, roles={k: (v[0] / n, v[1] / n) for k, v in act.items()})
    C = ctl.load(A.root)
    out = {'ACTUAL': A_}
    print('== by role, per window (122 live windows)')
    show('ACTUAL', A_)
    for name, M in MODELS.items():
        out[name] = run_model(C, M, WIN, STEPS, UPW, A.seeds)
        show(name, out[name])
    print('== named models')
    for name, M in NAMED.items():
        out[name] = run_model(C, M, WIN, STEPS, UPW, A.seeds)
        show(name, out[name])
    if A.grid:
        print('== grid (TAKER + in-position queue hazard x / dead-on-clear x)')
        grid = {}
        for d in (1.0, 0.5, 0.0):
            for h in (1.0, 1.5, 2.0, 2.5):
                M = dict(taker=True, haz=HAZ_ORIG, pos_haz=h, pos_dead=d)
                r = run_model(C, M, WIN, STEPS, UPW, A.seeds)
                grid['%.1f|%.1f' % (h, d)] = dict(r, haz=h, dead=d)
                show('h%.1f d%.1f' % (h, d), r)
        out['grid'] = grid
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
