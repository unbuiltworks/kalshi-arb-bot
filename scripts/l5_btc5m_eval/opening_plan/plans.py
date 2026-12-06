"""Pre-registered evaluation of the BTC5m joint opening-plan rule (reports/l5_btc5m_opening_plan_preregistration_20261206.md).

Plans (override the controller's parameters ONLY while the inventory is flat; LIVE parameters after):
  HOLD       place nothing this window
  LIVE       the deployed opening: straddle at each side's bid, clip $0.05 on the dearer leg
  X2         as LIVE, clip $0.10 (first leg <= $0.10 = the unmatched cap)
  BELOW1     both legs 1 tick below each side's bid (pair 0.97 on a 1-tick book)
  BELOW2     both legs 2 ticks below (pair 0.95)
  BELOW2_X2  BELOW2 with clip $0.10
State (observed at the first armed STEP with a two-sided book, before any submit): skew = |UP mid - 0.5|,
cells S0 [0, 0.10), S1 [0.10, 0.25), S2 [0.25, 0.50].
Rule: on the TRAINING windows (first half by time of the 98 S97 windows), each plan's joint outcome table and
mean net per window are computed per cell with the CLS (20 seeds, common random numbers); per cell the rule
opens with the plan of highest mean net per window, and HOLDs only if every plan's mean is <= 0. Ties -> LIVE.
Test: the other 49 S97 windows + the 24 NAVD windows (out of time). Pass bar in the pre-registration.
usage: python3 -I plans.py CONTROLLER_ROOT [--seeds 20] [--boot 5000] [--ctrl 200] [--json out.json]
"""
import argparse, collections, json, os, random, sys
from decimal import Decimal as D
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import cls, ctl, data  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('root')
ap.add_argument('--seeds', type=int, default=20)
ap.add_argument('--boot', type=int, default=5000)
ap.add_argument('--ctrl', type=int, default=200)
ap.add_argument('--json', default=None)
A = ap.parse_args()
f = data.f
PLANS = collections.OrderedDict([
    ('HOLD', None), ('LIVE', {}), ('X2', dict(clip_usd=D('0.10'))),
    ('BELOW1', dict(straddle_below_ticks=1)), ('BELOW2', dict(straddle_below_ticks=2)),
    ('BELOW2_X2', dict(straddle_below_ticks=2, clip_usd=D('0.10')))])


def cell(steps):
    for r in steps:
        b, a = f(r['bid']), f(r['ask'])
        if r['armed'] == 'True' and b is not None and a is not None and 0 < b < a < 1:
            m = abs((b + a) / 2 - 0.5)
            return 'S0' if m < 0.10 else ('S1' if m < 0.25 else 'S2')
    return 'S0'


def boot_paired(d, n, seed=7):
    rng = random.Random(seed)
    m = len(d)
    v = sorted(sum(d[rng.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return v[int(0.025 * n)], v[int(0.975 * n) - 1]


def boot_ratio_diff(num_a, den_a, num_b, den_b, n, seed=11):
    rng = random.Random(seed)
    m = len(num_a)
    out = []
    for _ in range(n):
        ix = [rng.randrange(m) for _ in range(m)]
        da, db = sum(den_a[i] for i in ix), sum(den_b[i] for i in ix)
        if da > 0 and db > 0:
            out.append(sum(num_a[i] for i in ix) / da - sum(num_b[i] for i in ix) / db)
    out.sort()
    return out[int(0.025 * len(out))], out[int(0.975 * len(out)) - 1]


def main():
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    S97 = [s for s in WIN if SRC[s] == 'S97']
    NAV = [s for s in WIN if SRC[s] == 'NAVD24']
    TRAIN = S97[:len(S97) // 2]
    TEST_S97 = S97[len(S97) // 2:]
    TEST = TEST_S97 + NAV
    C = ctl.load(A.root)
    P_live = ctl.params(C)
    PP = {k: (ctl.params(C, **v) if v is not None else None) for k, v in PLANS.items()}
    CELL = {s: cell(STEPS[s]) for s in WIN}
    seeds = lambda s: [hash((s, i)) & 0xffffffff for i in range(A.seeds)]
    R = {}
    for name, P in PP.items():
        R[name] = {}
        for s in WIN:
            rs = [cls.simulate(C, P_live, P if P is not None else P_live, STEPS[s], UPW[s], seed=sd,
                               hold=P is None) for sd in seeds(s)]
            R[name][s] = dict(net=sum(x['net'] for x in rs) / len(rs), capital=sum(x['capital'] for x in rs) / len(rs),
                              matched=sum(x['matched'] for x in rs) / len(rs),
                              residual=sum(x['residual'] for x in rs) / len(rs),
                              fills=sum(x['fills'] for x in rs) / len(rs),
                              outcomes=collections.Counter(x['outcome'] for x in rs),
                              runs=[(x['net'], x['capital'], x['outcome']) for x in rs])
    # ---- joint outcome tables (training), per plan x cell: P(outcome) and mean net | outcome
    print('== JOINT OPENING OUTCOMES, training windows (%d), CLS %d seeds; FAV/DOG = the side that was the favourite'
          ' at the first armed STEP' % (len(TRAIN), A.seeds))
    table = {}
    for name in PLANS:
        if name == 'HOLD':
            continue
        for c in ('S0', 'S1', 'S2'):
            ws = [s for s in TRAIN if CELL[s] == c]
            cnt = collections.Counter()
            val = collections.defaultdict(float)
            for s in ws:
                fav_up = None
                for r in STEPS[s]:
                    if f(r['bid']) is not None and f(r['ask']) is not None:
                        fav_up = (f(r['bid']) + f(r['ask'])) / 2 >= 0.5
                        break
                for net, cap, oc in R[name][s]['runs']:
                    o = oc if oc in ('NONE', 'BOTH') else ('FAV_ONLY' if (oc == 'UP_ONLY') == bool(fav_up) else 'DOG_ONLY')
                    cnt[o] += 1
                    val[o] += net
            n = sum(cnt.values()) or 1
            ev = sum(val.values()) / n
            table[(name, c)] = dict(n_windows=len(ws), ev=ev, p={o: cnt[o] / n for o in cnt},
                                    v={o: val[o] / cnt[o] for o in cnt})
            print('  %-10s %s n=%2d | EV/window %+.5f = sum P x V: %s' % (
                name, c, len(ws), ev, ', '.join('%s %.2f x %+.4f' % (o, cnt[o] / n, val[o] / cnt[o])
                                                for o in ('NONE', 'FAV_ONLY', 'DOG_ONLY', 'BOTH') if cnt[o])))
    # ---- the rule, fitted on training only
    choice = {}
    for c in ('S0', 'S1', 'S2'):
        best = max((k for k in PLANS if k != 'HOLD'), key=lambda k: (round(table[(k, c)]['ev'], 9), k == 'LIVE'))
        choice[c] = best if table[(best, c)]['ev'] > 0 else 'HOLD'
    print('== RULE (fitted on training): %s' % choice)
    rule = {s: R[choice[CELL[s]]][s] for s in WIN}
    plan_of = {s: choice[CELL[s]] for s in WIN}

    def summ(lab, ws, res=None, base='LIVE', boot=True):
        res = res or rule
        b = R[base]
        n = len(ws)
        net = sum(res[s]['net'] for s in ws)
        cap = sum(res[s]['capital'] for s in ws)
        bn = sum(b[s]['net'] for s in ws)
        bc = sum(b[s]['capital'] for s in ws)
        d = [res[s]['net'] - b[s]['net'] for s in ws]
        lo, hi = boot_paired(d, A.boot) if boot and n > 1 else (float('nan'), float('nan'))
        rl, rh = (boot_ratio_diff([res[s]['net'] for s in ws], [res[s]['capital'] for s in ws],
                                  [b[s]['net'] for s in ws], [b[s]['capital'] for s in ws], A.boot)
                  if boot and cap > 0 and bc > 0 else (float('nan'), float('nan')))
        row = dict(n=n, net_w=net / n, base_net_w=bn / n, d_net_w=(net - bn) / n, ci=(lo, hi),
                   net_per_usd=net / cap if cap else 0.0, base_net_per_usd=bn / bc if bc else 0.0,
                   d_per_usd_ci=(rl, rh), cap_w=cap / n, base_cap_w=bc / n,
                   matched_w=sum(res[s]['matched'] for s in ws) / n, resid_w=sum(res[s]['residual'] for s in ws) / n,
                   base_matched_w=sum(b[s]['matched'] for s in ws) / n, base_resid_w=sum(b[s]['residual'] for s in ws) / n)
        print('  %-22s n=%3d | net/window %+.5f vs LIVE %+.5f, d %+.5f [%+.5f, %+.5f] | net/$ %+.2fc vs %+.2fc '
              '(d CI %+.2f, %+.2f) | capital/window %.4f vs %.4f (%.0f%%) | matched %+.4f/%+.4f resid %+.4f/%+.4f'
              % (lab, n, row['net_w'], row['base_net_w'], row['d_net_w'], lo, hi, 100 * row['net_per_usd'],
                 100 * row['base_net_per_usd'], 100 * rl, 100 * rh, row['cap_w'], row['base_cap_w'],
                 100 * row['cap_w'] / row['base_cap_w'] if row['base_cap_w'] else 0, row['matched_w'],
                 row['base_matched_w'], row['resid_w'], row['base_resid_w']))
        return row

    out = dict(choice=choice, table={'%s|%s' % k: v for k, v in table.items()})
    print('== EVALUATION (rule vs LIVE, CLS, paired by window, window-clustered bootstrap)')
    out['train'] = summ('TRAIN (in-sample)', TRAIN)
    out['test'] = summ('TEST (out of time)', TEST)
    out['test_s97'] = summ('TEST S97 second half', TEST_S97)
    out['test_navd'] = summ('TEST NAVD24 (latest)', NAV)
    print('== every plan on TEST (fixed, no state)')
    out['plans_test'] = {k: summ('plan %s' % k, TEST, res=R[k], boot=False) for k in PLANS}
    # ---- equal-volume control: random plan per test window with the rule's plan mix
    mix = [plan_of[s] for s in TEST]
    rng = random.Random(20261206)
    rd = sum(rule[s]['net'] - R['LIVE'][s]['net'] for s in TEST)
    ctrl = []
    for _ in range(A.ctrl):
        perm = mix[:]
        rng.shuffle(perm)
        ctrl.append(sum(R[p][s]['net'] - R['LIVE'][s]['net'] for p, s in zip(perm, TEST)))
    pct = (sum(1 for v in ctrl if v < rd - 1e-12) + 0.5 * sum(1 for v in ctrl if abs(v - rd) <= 1e-12)) / len(ctrl)
    print('== equal-volume control (rule plan mix assigned at random to test windows, %d draws): rule beats %.1f%%'
          % (A.ctrl, 100 * pct))
    out['ctrl_pct'] = pct
    # ---- changed acquisition decisions on test windows
    chg = collections.Counter(plan_of[s] for s in TEST)
    print('== plan chosen on test windows: %s' % dict(chg))
    out['plan_mix_test'] = dict(chg)
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1, default=str)


if __name__ == '__main__':
    main()
