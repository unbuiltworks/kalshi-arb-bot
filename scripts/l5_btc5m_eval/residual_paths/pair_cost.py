"""Where matched pairs cost >= $1: (1) windows by average pair cost (avg UP + avg DOWN) with locked value
min(q)*(1 - pair) and the rest as residual; (2) every completion contract by the pair cost it made
against the held side's running average, by path. Actual fills (A) and the guard + lock-and-grow replay (G).
usage: python3 pair_cost.py fills131.pkl"""
import os, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.argv = sys.argv[:2]; os.environ.setdefault('SEEDS', '1')
import evaluate as E, replay as R
rule = E.RULES['no_avg_down_rx']
B = collections.Counter(); agg = collections.defaultdict(collections.Counter)
for slug, fl in sorted(E.W.items()):
    sp = 'CUR' if E.split(slug) != 'EARLY' else 'EARLY'; up = E.UPW[slug]
    for nm, (ru, lk) in {'A': (None, None), 'G': (rule, 0.01)}.items():
        inv, kept, _, _ = R.run(fl, rule=ru, lock_m=lk)
        if sp == 'CUR':
            qu, cu = inv['UP']; qd, cd = inv['DOWN']
            if min(qu, qd) < 0.01:
                B[nm, 'one-sided', 'n'] += 1; B[nm, 'one-sided', 'res'] += R.settle(inv, up)
            else:
                pc = cu / qu + cd / qd; m = min(qu, qd); lv = m * (1 - pc)
                k = 'pair<0.94' if pc < 0.94 else ('0.94-0.97' if pc < 0.97 else ('0.97-1.00' if pc < 1 else 'pair>=1.00'))
                B[nm, k, 'n'] += 1; B[nm, k, 'lock'] += lv; B[nm, k, 'res'] += R.settle(inv, up) - lv; B[nm, k, 'm'] += m
        q = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
        for i, k in R.KEPT:
            x = fl[i]; s = x['side']; o = 'DOWN' if s == 'UP' else 'UP'
            c = min(k, max(0.0, q[o][0] - q[s][0]))
            if c > 1e-9:
                pc = q[o][1] / q[o][0] + x['p']
                b = '>1.00' if pc > 1 + 1e-9 else ('0.96-1.00' if pc > 0.96 + 1e-9 else '<=0.96')
                path = 'RECOVERY' if x['step_why'] == 'RECOVERY_MAKER' else ('CROSS' if x['step_why'] == 'STRADDLE_COMPLETING_CROSS' else ('LATE_VENUE' if x['oid'] == 'LATE' else 'MAKER:' + str(x['size_why'])))
                a = agg[(nm, sp, b, path)]; a['n'] += 1; a['q'] += c; a['pc'] += c * pc; a['p'] += c * x['p']; a['won'] += c * x['won']
                a['lock'] += c * (1 - pc); a['leg'] += c * (x['won'] - x['p'])
            q[s][0] += k; q[s][1] += k * x['p']
print('(1) current build, windows by average pair cost')
for nm in 'AG':
    print('  %s one-sided windows %d settled %+.4f' % (nm, B[nm, 'one-sided', 'n'], B[nm, 'one-sided', 'res']))
    for k in ('pair<0.94', '0.94-0.97', '0.97-1.00', 'pair>=1.00'):
        print('    %-11s windows %3d matched ct %.2f locked %+.4f residual %+.4f' % (k, B[nm, k, 'n'], B[nm, k, 'm'], B[nm, k, 'lock'], B[nm, k, 'res']))
print('(2) completion contracts by pair cost made and path (leg value = q*(won-p), the settled change vs not buying)')
for key in sorted(agg):
    a = agg[key]
    print('  %s %-5s %-9s %-30s n%4d q%6.2f pair %.3f price %.3f won %3.0f%% pair margin %+.4f leg value %+.4f'
          % (key[0], key[1], key[2], key[3][:30], a['n'], a['q'], a['pc'] / a['q'], a['p'] / a['q'], 100 * a['won'] / a['q'], a['lock'], a['leg']))
