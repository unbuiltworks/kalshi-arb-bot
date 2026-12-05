"""Task 3/5 tables from the replay output: settled $/window, per $ of capital, FIFO matched vs residual, fees, worst
window, per-day split, window-bootstrap 90% CIs; the pre-registered verdict against the BTC5m live-fill reference.
usage: python3 analyze.py REPLAY_DIR > summary.txt   (also writes REPLAY_DIR/summary.json)"""
import sys, os, csv, json, random, collections
D = sys.argv[1]
#: BTC5m reference, current build, 97 live windows with fills (PREREGISTRATION.md; validation_baseline.txt and
#: late_cutoff_increment_over_guard.txt): settled, capital, matched, residual per window
REF5 = {'a_guard_lock': (0.0004, 0.1262, 0.0037, -0.0034),
        'b_guard_cutoff_lock': (0.0004 + 0.0584 / 97, 0.1262 - 0.49 / 97, 0.0037 - 0.0339 / 97, -0.0034 + 0.0923 / 97),
        'c_lock': (-0.0011, 0.1621, 0.0048, -0.0059)}
B = 2000


def load(tag):
    p = os.path.join(D, 'windows_%s.csv' % tag)
    if not os.path.exists(p): return None
    return [{k: (float(v) if k not in ('slug', 'why', 'refused', 'up_won') else v) for k, v in r.items()}
            for r in csv.DictReader(open(p))]


def ratio_ci(rows, num, den='capital', rng=random.Random(7)):
    v = []
    for _ in range(B):
        s = [rows[rng.randrange(len(rows))] for _ in rows]
        d = sum(r[den] for r in s)
        if d > 0: v.append(sum(r[num] for r in s) / d)
    v.sort(); return v[int(0.05 * len(v))], v[int(0.95 * len(v))]


def mean_ci(rows, k, rng=random.Random(11)):
    v = []
    for _ in range(B):
        s = [rows[rng.randrange(len(rows))] for _ in rows]; v.append(sum(r[k] for r in s) / len(s))
    v.sort(); return v[int(0.05 * B)], v[int(0.95 * B)]


def stats(rows):
    n = len(rows); K = sum(r['capital'] for r in rows)
    out = {'n': n}
    for k in ('settled', 'matched', 'residual', 'fees', 'capital', 'matched_ct', 'n_fills'):
        out[k + '_w'] = sum(r[k] for r in rows) / n
    out['per_usd'] = sum(r['settled'] for r in rows) / K if K else 0
    out['matched_per_usd'] = sum(r['matched'] for r in rows) / K if K else 0
    out['residual_per_usd'] = sum(r['residual'] for r in rows) / K if K else 0
    out['per_usd_ci90'] = ratio_ci(rows, 'settled') if K else (0, 0)
    out['residual_per_usd_ci90'] = ratio_ci(rows, 'residual') if K else (0, 0)
    out['settled_w_ci90'] = mean_ci(rows, 'settled')
    w = min(rows, key=lambda r: r['settled']); out['worst'] = (w['slug'][-16:], w['settled'])
    out['traded_windows'] = sum(1 for r in rows if r['n_fills'] > 0)
    out['unbalanced_windows'] = sum(1 for r in rows if abs(r['q_up'] - r['q_dn']) >= 0.01)
    days = collections.defaultdict(list)
    for r in rows: days[r['slug'][-16:-6]].append(r)
    out['days'] = {d: (len(v), sum(r['settled'] for r in v) / len(v),
                       sum(r['settled'] for r in v) / max(1e-9, sum(r['capital'] for r in v))) for d, v in sorted(days.items())}
    return out


res = {}
print('REPLAY figures: hypothetical orders on recorded books, settled at the venue outcome. NOT realized P&L.\n')
for cfg in REF5:
    s5, k5, m5, r5 = REF5[cfg]
    print('=' * 110)
    print('%s   | BTC5m live-fill reference (97 w): settled/w %+.4f capital/w %.4f per$ %+.2f%% matched/$ %+.2f%% residual/$ %+.2f%%'
          % (cfg, s5, k5, 100 * s5 / k5, 100 * m5 / k5, 100 * r5 / k5))
    for mk, model in (('15m', 'BACK'), ('15m', 'FRONT'), ('15m', 'THROUGH'), ('5m', 'THROUGH')):
        rows = load('%s_%s_%s' % (mk, cfg, model))
        if not rows: continue
        st = stats(rows); res['%s_%s_%s' % (mk, cfg, model)] = st
        print('  %-3s %-7s n %3d | settled/w %+.4f [%+.4f,%+.4f] | capital/w %.3f | per$ %+.2f%% [%+.2f,%+.2f] | '
              'matched/w %+.4f (%+.2f%%/$) residual/w %+.4f (%+.2f%%/$ [%+.2f,%+.2f]) fees/w %.4f'
              % (mk, model, st['n'], st['settled_w'], *st['settled_w_ci90'], st['capital_w'], 100 * st['per_usd'],
                 100 * st['per_usd_ci90'][0], 100 * st['per_usd_ci90'][1], st['matched_w'], 100 * st['matched_per_usd'],
                 st['residual_w'], 100 * st['residual_per_usd'], 100 * st['residual_per_usd_ci90'][0],
                 100 * st['residual_per_usd_ci90'][1], st['fees_w']))
        print('              fills/w %.1f matched ct/w %.3f traded windows %d unbalanced %d worst %s %+.4f | days %s'
              % (st['n_fills_w'], st['matched_ct_w'], st['traded_windows'], st['unbalanced_windows'], st['worst'][0],
                 st['worst'][1], '; '.join('%s n%d %+.4f/w %+.2f%%/$' % (d, n, a, 100 * b) for d, (n, a, b) in st['days'].items())))
print('\n' + '=' * 110)
print('PRE-REGISTERED VERDICT (config a, BACK and FRONT; BTC5m reference = live-fill G):')
s5, k5, m5, r5 = REF5['a_guard_lock']
need, rlim = s5 / k5 + 0.01, r5 / k5
ok_all = True
for model in ('BACK', 'FRONT'):
    st = res.get('15m_a_guard_lock_%s' % model)
    c1 = st['per_usd'] >= need; c2 = st['residual_per_usd'] > rlim
    ok_all &= c1 and c2
    print('  %-5s net/$ %+.2f%% (need >= %+.2f%%) %s | residual/$ %+.2f%% (need > %+.2f%%) %s'
          % (model, 100 * st['per_usd'], 100 * need, 'PASS' if c1 else 'FAIL', 100 * st['residual_per_usd'],
             100 * rlim, 'PASS' if c2 else 'FAIL'))
print('  VERDICT:', 'PASS' if ok_all else 'FAIL')
print('\nSupporting, same rule per configuration:')
for cfg in REF5:
    s5, k5, m5, r5 = REF5[cfg]
    for model in ('BACK', 'FRONT'):
        st = res.get('15m_%s_%s' % (cfg, model))
        print('  %-20s %-5s net/$ %+.2f%% vs %+.2f%%+1 -> %s | residual/$ %+.2f%% vs %+.2f%% -> %s'
              % (cfg, model, 100 * st['per_usd'], 100 * s5 / k5, 'PASS' if st['per_usd'] >= s5 / k5 + 0.01 else 'FAIL',
                 100 * st['residual_per_usd'], 100 * r5 / k5, 'PASS' if st['residual_per_usd'] > r5 / k5 else 'FAIL'))
print('\nSame harness, same fill model (THROUGH on step-resolution top of book) on both markets:')
for cfg in REF5:
    a, b = res.get('15m_%s_THROUGH' % cfg), res.get('5m_%s_THROUGH' % cfg)
    print('  %-20s 15m net/$ %+.2f%% residual/$ %+.2f%% | 5m net/$ %+.2f%% residual/$ %+.2f%% | diff net %+.2f pt'
          % (cfg, 100 * a['per_usd'], 100 * a['residual_per_usd'], 100 * b['per_usd'], 100 * b['residual_per_usd'],
             100 * (a['per_usd'] - b['per_usd'])))
json.dump(res, open(os.path.join(D, 'summary.json'), 'w'), indent=1, default=str)
