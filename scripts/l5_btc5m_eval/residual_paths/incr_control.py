"""INCREMENT control for a rule layered on a base rule (both composed with lock-and-grow M=$0.01):
the base replay is the reference, and the control drops, per window and per 10c price bucket, the same
EXTRA extending contracts the candidate drops beyond the base -- chosen at random among the extending
contracts the base keeps. Answers: is the layered rule better than removing as many equally priced
extensions at random from the frozen guard's replay?
usage: SEEDS=200 python3 incr_control.py fills131.pkl BASE_RULE CAND_RULE [CAND_RULE...]"""
import os, sys, random, collections, statistics as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
args = sys.argv[2:]; sys.argv = sys.argv[:2]
import replay as R, evaluate as E
SEEDS = int(os.environ.get('SEEDS', '200'))
def bucket(p): return min(int(p * 10), 9)
base_rule = E.RULES[args[0]]
for nm in args[1:]:
    rule = E.RULES[nm]
    res = collections.defaultdict(lambda: [0.0, [0.0] * SEEDS, 0, 0.0, 0.0, 0.0])
    for slug, fl in sorted(E.W.items()):
        up = E.UPW[slug]; sp = E.split(slug)
        R.DROPS.clear(); b_inv, b_k, _, cand = R.run(fl, rule=base_rule, lock_m=0.01); base = R.settle(b_inv, up)
        bdrop = collections.Counter()
        for x, q, k in R.DROPS:
            if k == 'EXT': bdrop[x['i']] += q
        bm, br = R.split_matched(b_k, up)
        R.DROPS.clear(); inv, k2, _, _ = R.run(fl, rule=rule, lock_m=0.01); v = R.settle(inv, up)
        vm, vr = R.split_matched(k2, up)
        need = collections.Counter()
        for x, q, k in R.DROPS:
            if k == 'EXT': need[bucket(x['p'])] += q
        for x, q, k in []: pass
        # subtract what the base already drops, per bucket
        for i, q in bdrop.items(): need[bucket(fl[[y['i'] for y in fl].index(i)]['p'])] -= q
        idx = {y['i']: j for j, y in enumerate(fl)}
        kept_c = [(i, round(q - bdrop.get(fl[i]['i'], 0.0), 6)) for i, q in cand]
        kept_c = [(i, q) for i, q in kept_c if q > 1e-9]
        rng = random.Random(hash(slug) & 0xffff)
        for j in range(SEEDS):
            fd = collections.Counter()
            for b, q in need.items():
                if q <= 1e-9: continue
                cb = [(i, qq) for i, qq in kept_c if bucket(fl[i]['p']) == b]
                for i, qq in R.random_drop(cb, q, rng).items(): fd[i] += qq
            i2, _, _, _ = R.run(fl, rule=base_rule, forced_drop=dict(fd), lock_m=0.01)
            for key in (sp, 'ALL', 'CURRENT' if sp != 'EARLY' else None):
                if key: res[key][1][j] += R.settle(i2, up) - base
        for key in (sp, 'ALL', 'CURRENT' if sp != 'EARLY' else None):
            if key:
                r = res[key]; r[0] += v - base; r[2] += 1; r[3] += vm - bm; r[4] += vr - br
                r[5] += (b_inv['UP'][1] + b_inv['DOWN'][1]) - (inv['UP'][1] + inv['DOWN'][1])
    print('==', nm, 'over', args[0], '(both + lock-and-grow; price-bucket-matched random extra drops)')
    for key in ('EARLY', 'OOS', 'FRESH', 'AB', 'CURRENT', 'ALL'):
        d, pl, n, dm, dr, dc = res[key]; pct = sum(1 for z in pl if z < d - 1e-12) / SEEDS
        print('  %-8s n%3d increment %+.4f (matched %+.4f residual %+.4f, capital freed $%.2f) | control mean %+.4f sd %.4f | beats %3.0f%%'
              % (key, n, d, dm, dr, dc, st.mean(pl), st.stdev(pl), 100 * pct))
