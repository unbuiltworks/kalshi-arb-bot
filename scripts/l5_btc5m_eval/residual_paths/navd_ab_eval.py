"""FROZEN evaluation of the no-averaging-down A/B (pre-registered in
reports/l5_btc5m_no_avg_down_preregistration_20261205.md). Do not edit after the first
A/B window settles; any change is a new, separately labelled analysis.

usage: python3 navd_ab_eval.py <fills.pkl> <windows.csv> [first_slug last_slug]

  fills.pkl    the fill table of the A/B windows (load.build(), same as the 131-window study)
  windows.csv  every window the lane was ARMED for (one row per window, including windows with
               no fills), columns: id_slug, out_settled_pnl (settled net, USD; cash-confirmed at campaign close),
               as written by scripts/l5_btc5m_opening_dataset.py

Arm: 5-minute window index since 00:00Z from the slug; odd -> G (guard ON), even -> C.

H3 (fidelity, decisive at any N): in G windows, extending contracts bought by an order priced
    below our last same-side fill at placement (STRADDLE_RECOVERY excluded). Expected 0.
H1 (primary economic): mean settled net per window, G minus C. Welch one-sided t and a
    permutation p (arm labels shuffled within clock-hour blocks, 20,000 draws).
H2 (out-of-sample replication): on C windows only, the frozen replay of the rule (tol 0,
    recovery exempt, composed with lock-and-grow M=$0.01) against the per-window
    price-bucket-matched random control (200 seeds): share of controls beaten.
"""
import os, sys, csv, math, random, collections, statistics as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pickle
import replay as R
import marginal as M

TICK = 0.005
SEEDS = 200


def window_index(slug):
    hhmm = slug[-5:-1]
    return (int(hhmm[:2]) * 60 + int(hhmm[2:])) // 5


def arm(slug):
    try:
        return 'G' if window_index(slug) % 2 == 1 else 'C'
    except (ValueError, IndexError):
        return 'C'


def rule(st_, x):
    if x.get('step_why') == 'RECOVERY_MAKER':
        return True
    last = st_['last'][st_['side']]
    return last is None or st_['p'] >= last - TICK


def welch_one_sided(a, b):
    if len(a) < 2 or len(b) < 2:
        return None, None
    va, vb = st.variance(a) / len(a), st.variance(b) / len(b)
    se = math.sqrt(va + vb)
    if se == 0:
        return None, None
    t = (st.mean(a) - st.mean(b)) / se
    return t, 0.5 * math.erfc(t / math.sqrt(2))


def main():
    fills = pickle.load(open(sys.argv[1], 'rb'))
    rows = list(csv.DictReader(open(sys.argv[2])))
    lo, hi = (sys.argv[3], sys.argv[4]) if len(sys.argv) > 4 else (None, None)

    def keep(s):
        return (lo is None or s[-16:] >= lo[-16:]) and (hi is None or s[-16:] <= hi[-16:])
    rows = [r for r in rows if keep(r['id_slug'])]
    fills = [x for x in fills if keep(x['slug'])]
    M.state(fills)

    # ---------------------------------------------------------------- H3
    viol_q, ext_g = 0.0, 0.0
    viol = []
    for x in fills:
        if arm(x['slug']) != 'G':
            continue
        s = x['side']
        d0 = max(0.0, -x['imb_before'] if s == 'UP' else x['imb_before'])
        extq = 0.0 if x['cmp'] else max(0.0, x['q'] - d0)
        ext_g += extq
        lp = x.get('last_same_p')
        if (extq > 1e-9 and lp is not None and x['p'] < lp - TICK
                and x.get('step_why') != 'RECOVERY_MAKER'):
            viol_q += extq
            viol.append((x['slug'], s, x['p'], lp, round(extq, 4)))
    print('H3 G-arm extending contracts below the placement anchor: %.4f of %.4f (%.1f%%) in %d fills'
          % (viol_q, ext_g, 100 * viol_q / ext_g if ext_g else 0.0, len(viol)))
    for v in viol[:20]:
        print('   ', v)

    # ---------------------------------------------------------------- H1
    g = [float(r['out_settled_pnl']) for r in rows if arm(r['id_slug']) == 'G']
    c = [float(r['out_settled_pnl']) for r in rows if arm(r['id_slug']) == 'C']
    t, p = welch_one_sided(g, c)
    print('H1 windows G %d C %d | G sum %+.4f mean %+.5f | C sum %+.4f mean %+.5f'
          % (len(g), len(c), sum(g), st.mean(g) if g else 0, sum(c), st.mean(c) if c else 0))
    if t is not None:
        obs = st.mean(g) - st.mean(c)
        blocks = collections.defaultdict(list)
        for r in rows:
            blocks[r['id_slug'][-16:-3]].append((arm(r['id_slug']), float(r['out_settled_pnl'])))
        rng = random.Random(20261205)
        ge = 0
        for _ in range(20000):
            gg, cc = [], []
            for b in blocks.values():
                labs = [a for a, _ in b]
                rng.shuffle(labs)
                for a, (_, v) in zip(labs, b):
                    (gg if a == 'G' else cc).append(v)
            if gg and cc and st.mean(gg) - st.mean(cc) >= obs - 1e-12:
                ge += 1
        print('H1 G-C mean %+.5f per window | Welch t %+.2f one-sided p %.4f | permutation p %.4f'
              % (obs, t, p, ge / 20000))

    # ---------------------------------------------------------------- H2
    W = collections.defaultdict(list)
    for x in fills:
        if arm(x['slug']) == 'C':
            W[x['slug']].append(x)
    tot, pl = 0.0, [0.0] * SEEDS

    def bucket(px):
        return min(int(px * 10), 9)
    for slug, fl in sorted(W.items()):
        f0 = fl[0]
        up = f0['won'] if f0['side'] == 'UP' else not f0['won']
        R.DROPS.clear()
        inv, _, _, _ = R.run(fl, rule=rule, lock_m=0.01)
        v = R.settle(inv, up)
        need = collections.Counter()
        for x, q, k in R.DROPS:
            if k == 'EXT':
                need[bucket(x['p'])] += q
        b_inv, _, _, cand = R.run(fl, lock_m=0.01)
        base = R.settle(b_inv, up)
        tot += v - base
        rng = random.Random(hash(slug) & 0xffff)
        for j in range(SEEDS):
            fd = collections.Counter()
            for b, q in need.items():
                cb = [(i, qq) for i, qq in cand if bucket(fl[i]['p']) == b]
                for i, qq in R.random_drop(cb, q, rng).items():
                    fd[i] += qq
            i2, _, _, _ = R.run(fl, forced_drop=dict(fd), lock_m=0.01)
            pl[j] += R.settle(i2, up) - base
    beats = sum(1 for z in pl if z < tot - 1e-12) / SEEDS
    print('H2 C windows with fills %d | replayed rule %+.4f vs price-matched control mean %+.4f | beats %.0f%%'
          % (len(W), tot, st.mean(pl), 100 * beats))


if __name__ == '__main__':
    main()
