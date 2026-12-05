"""Pre-registered test H-R1 (reports/l5_btc5m_postonly_reject_holdoff_preregistration_20261205.md).

Are our non-recovery BUY fills from orders placed within H s after a post-only rejection on the same side
(same window) settled worse than our other non-recovery fills? Replay value of a hold-off.

usage: python3 -I reject_holdoff_test.py fills131.pkl.gz windows_131.csv.gz LOGS...
"""
import collections
import csv
import gzip
import json
import math
import os
import pickle
import random
import statistics as stt
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import campaign_monitor as CM          # noqa: E402
import postonly_rejections as PR       # noqa: E402

GRID = (15.0, 30.0, 60.0)
PRIMARY = 30.0
SPLIT = '2026-12-04-1830z'
BOOT, DRAWS = 5000, 2000


def main():
    F = pickle.load(gzip.open(sys.argv[1]))
    W = {r['id_slug']: r for r in csv.DictReader(gzip.open(sys.argv[2], 'rt'))}
    rows = CM.load(sys.argv[3:])
    rej = collections.defaultdict(list)          # (slug, side) -> [t_in_window of insert]
    for _, lab, j, _ in rows:
        if lab != 'L5_BTC5M_SESSION_REPORT':
            continue
        mk = j.get('market') or ''
        for o in j.get('orders') or []:
            if o.get('venue_state') == 'ORDER_STATE_REJECTED' and o.get('sent_post_only') is True:
                ti = PR.ts((o.get('venue') or {}).get('insertTime'))
                if ti is not None:
                    rej[(mk, o.get('side'))].append(ti - PR.wstart(mk))
    slugs = {x['slug'] for x in F}
    print('fills %d in %d windows; windows with a rejection %d; rejections %d'
          % (len(F), len(slugs), len({k[0] for k in rej if k[0] in slugs}),
             sum(len(v) for k, v in rej.items() if k[0] in slugs)))
    base = [x for x in F if x.get('step_why') != 'RECOVERY_MAKER' and x['t_place'] is not None]

    def flag(x, H):
        return any(tr <= x['t_place'] <= tr + H for tr in rej.get((x['slug'], x['side']), ()))

    def val(x):
        return (1.0 if x['won'] else 0.0) - x['p']

    def kind(x):
        return 'COMPLETION' if x['cmp'] else 'EXTENSION'

    def mean_pc(xs):
        q = sum(x['q'] for x in xs)
        return sum(x['q'] * val(x) for x in xs) / q if q else float('nan')

    def boot_diff(A, B, rng):
        by = collections.defaultdict(lambda: ([], []))
        for x in A:
            by[x['slug']][0].append(x)
        for x in B:
            by[x['slug']][1].append(x)
        ks = list(by)
        out = []
        for _ in range(BOOT):
            a, b = [], []
            for k in (rng.choice(ks) for _ in ks):
                a += by[k][0]
                b += by[k][1]
            if a and b:
                out.append(mean_pc(a) - mean_pc(b))
        out.sort()
        return out[int(.025 * len(out))], out[int(.975 * len(out))]

    for H in GRID:
        A = [x for x in base if flag(x, H)]
        B = [x for x in base if not flag(x, H)]
        rng = random.Random(20261205)
        d = mean_pc(A) - mean_pc(B)
        lo, hi = boot_diff(A, B, rng)
        tag = 'PRIMARY' if H == PRIMARY else 'grid'
        print()
        print('== H = %.0f s (%s): after-reject fills %d (%.2f ct, %d windows) vs other %d (%.2f ct)'
              % (H, tag, len(A), sum(x['q'] for x in A), len({x['slug'] for x in A}), len(B), sum(x['q'] for x in B)))
        print('   settled per contract: after-reject %+.4f | other %+.4f | difference %+.4f  95%% CI [%+.4f, %+.4f]'
              % (mean_pc(A), mean_pc(B), d, lo, hi))
        for nm, fn in (('first half', lambda x: x['slug'][-16:] < SPLIT), ('second half', lambda x: x['slug'][-16:] >= SPLIT)):
            a = [x for x in A if fn(x)]
            b = [x for x in B if fn(x)]
            print('   %-11s after-reject n %3d %+.4f | other n %3d %+.4f | diff %+.4f'
                  % (nm, len(a), mean_pc(a), len(b), mean_pc(b), mean_pc(a) - mean_pc(b)))
        for k in ('EXTENSION', 'COMPLETION'):
            a = [x for x in A if kind(x) == k]
            b = [x for x in B if kind(x) == k]
            print('   %-11s after-reject n %3d (%.2f ct) %+.4f | other n %3d %+.4f'
                  % (k, len(a), sum(x['q'] for x in a), mean_pc(a), len(b), mean_pc(b)))
        m60a = [x['m60'] - x['p'] for x in A if x.get('m60') is not None]
        m60b = [x['m60'] - x['p'] for x in B if x.get('m60') is not None]
        print('   +60 s side-mid markout: after-reject %+.4f (n %d) | other %+.4f (n %d)'
              % (stt.mean(m60a) if m60a else float('nan'), len(m60a), stt.mean(m60b) if m60b else float('nan'), len(m60b)))
        # replay value of the hold-off = - settled leg value of the dropped fills
        removed = sum(x['q'] * val(x) for x in A)
        gain = -removed
        # random-drop control: same count per kind, from the other fills of that kind
        pools = {k: [x for x in B if kind(x) == k] for k in ('EXTENSION', 'COMPLETION')}
        need = collections.Counter(kind(x) for x in A)
        rng2 = random.Random(7)
        beats = 0
        ctrl = []
        for _ in range(DRAWS):
            g = 0.0
            for k, n in need.items():
                pool = pools[k]
                for x in rng2.sample(pool, min(n, len(pool))):
                    g -= x['q'] * val(x)
            ctrl.append(g)
            if g < gain - 1e-12:
                beats += 1
        # window bootstrap CI of the replay gain, per window -> $/day at 288 windows/day
        nW = len(slugs)
        per = collections.defaultdict(float)
        for x in A:
            per[x['slug']] -= x['q'] * val(x)
        allw = sorted(slugs)
        rng3 = random.Random(11)
        bs = []
        for _ in range(BOOT):
            s = 0.0
            for k in (rng3.choice(allw) for _ in allw):
                s += per.get(k, 0.0)
            bs.append(s / nW)
        bs.sort()
        print('   replay hold-off value: %+.4f over %d windows = %+.5f/window [%+.5f, %+.5f] = $%+.2f/day at 288 windows/day [%+.2f, %+.2f]'
              % (gain, nW, gain / nW, bs[int(.025 * BOOT)], bs[int(.975 * BOOT)], 288 * gain / nW,
                 288 * bs[int(.025 * BOOT)], 288 * bs[int(.975 * BOOT)]))
        print('   random-drop control (same count per kind): mean %+.4f | hold-off beats %.1f%% of %d draws'
              % (stt.mean(ctrl), 100.0 * beats / DRAWS, DRAWS))
        if H == PRIMARY:
            ha = [x for x in A if x['slug'][-16:] < SPLIT]
            hb = [x for x in B if x['slug'][-16:] < SPLIT]
            sa = [x for x in A if x['slug'][-16:] >= SPLIT]
            sb = [x for x in B if x['slug'][-16:] >= SPLIT]
            d1, d2 = mean_pc(ha) - mean_pc(hb), mean_pc(sa) - mean_pc(sb)
            ok = {'a: CI excludes 0 and < 0': hi < 0,
                  'b: both halves <= -0.02': d1 <= -0.02 and d2 <= -0.02,
                  'c: beats >= 90% random drops': beats / DRAWS >= 0.90,
                  'd: +60 s markout same sign': (stt.mean(m60a) - stt.mean(m60b)) < 0 if m60a and m60b else False}
            print('   PRE-REGISTERED VERDICT: %s  %s' % ('PASS' if all(ok.values()) else 'FAIL', ok))


if __name__ == '__main__':
    main()
