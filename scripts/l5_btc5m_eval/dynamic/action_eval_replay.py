"""Replay the dynamic action evaluator (src/l5_action_value.py) over every recorded armed STEP.

At each step: the inventory, the UP book, this step's placed orders (working), the last fill price per
side so far (the guard's anchors), the lock-and-grow floor, R2 limits. For several value models it asks:
  * is there ANY feasible (hard limits respected) action with positive EV?
  * which static rule (pair cap, lock-and-grow floor, last-fill guard, extension cutoff 180 s, fixed clip)
    labels the positive-EV actions -- i.e. what the fixed rules prevent;
  * what the best action is worth per step, and how the controller's actual placements score.
Models (per filled share; depth = ticks below the side's bid):
  ZERO        the default: no maker edge, fair = mid (what the live evidence supports)
  MARKOUT     maker edge = our measured +60 s markout by depth, measured fill rates (fill_by_depth.py)
  SETTLED     maker edge = our measured settled value by depth (noisy, optimistic upper bound)
  REWARD_x    ZERO plus a calibrated reward of x c/share on both sides (hypothetical: BTC5m has none)
usage: python3 action_eval_replay.py WORKTREE steps.csv.gz [CURRENT|ALL]"""
import sys, csv, gzip, json, collections
from decimal import Decimal as D
sys.path.insert(0, sys.argv[1])
from src import l5_action_value as AV

sel = sys.argv[3] if len(sys.argv) > 3 else 'CURRENT'
cur = lambda slug: slug[-16:] >= '2026-12-04-1405z'
LIM = {'side_cap_usd': D('0.30'), 'unmatched_cap_usd': D('0.10'), 'window_loss_usd': D('0.20')}
DIP, LOCKMIN = D('0.02'), D('0.01')
MEAS_FILL = {0: '0.47', 1: '0.70', 2: '0.886', 4: '0.72', 10: '0.31'}
MODELS = {
    'ZERO': {},
    'MARKOUT': {'fill_prob': MEAS_FILL, 'maker_edge': {0: '0.000', 1: '-0.060', 2: '-0.049', 4: '0.020', 10: '-0.050'}},
    'SETTLED': {'fill_prob': MEAS_FILL, 'maker_edge': {0: '0.007', 1: '0.052', 2: '0.056', 4: '-0.008', 10: '-0.209'}},
    'REWARD_0.5c': {'reward_per_share': {'UP': '0.005', 'DOWN': '0.005'}},
    'REWARD_1c': {'reward_per_share': {'UP': '0.01', 'DOWN': '0.01'}},
    'REWARD_2c': {'reward_per_share': {'UP': '0.02', 'DOWN': '0.02'}},
}

def floor(inv):
    up, dn = AV.payoffs(inv, [])
    w = min(up, dn)
    if w >= LOCKMIN and (inv['UP'][0] > 0 or inv['DOWN'][0] > 0):
        return w
    return w - DIP if w >= 0 else w

rows = list(csv.DictReader(gzip.open(sys.argv[2], 'rt')))
by = collections.defaultdict(list)
for r in rows:
    if sel == 'CURRENT' and not cur(r['slug']):
        continue
    by[r['slug']].append(r)
res = {k: collections.Counter() for k in MODELS}
blk = {k: collections.Counter() for k in MODELS}
kinds = {k: collections.Counter() for k in MODELS}
evsum = {k: D(0) for k in MODELS}
actual = {k: [D(0), 0] for k in MODELS}
lockg = collections.Counter()
RULES = ('PAIR_CAP', 'TRAJECTORY_FLOOR', 'LAST_FILL_GUARD', 'EXTEND_CUTOFF', 'FIXED_CLIP')
relax = {k: collections.Counter() for k in MODELS}
nsteps = 0
for slug, st in by.items():
    st.sort(key=lambda r: int(r['step']))
    last = {}
    for r in st:
        for f in json.loads(r['fills'] or '[]'):
            last[f[0]] = f[2]                  # [side, qty, price, id]
        if r['armed'] != 'True' or not r['bid'] or not r['ask']:
            continue
        inv = {'UP': (D(r['q_up']), D(r['cost_up'])), 'DOWN': (D(r['q_down']), D(r['cost_down']))}
        placed = json.loads(r['placed'] or '[]')
        work = [{'side': p[0], 'price': p[1], 'qty': p[2]} for p in placed]
        clip = max([D(p[2]) for p in placed] or [D('0.08')])
        book = {'bid': r['bid'], 'ask': r['ask'], 'bid_shares': r['bid_shares'], 'ask_shares': r['ask_shares']}
        static = {'pair_cap': D('0.96'), 'floor': floor(inv), 'anchors': dict(last), 'cutoff_s': 180.0, 'clip': clip}
        nsteps += 1
        for name, m in MODELS.items():
            o = AV.evaluate(inv=inv, book=book, working=[], t=float(r['t']), limits=LIM, static=static,
                            model=m, top=200)
            if o.get('why'):
                res[name][o['why']] += 1
                continue
            b = o['best']
            res[name]['HOLD' if b['kind'] == 'HOLD' else 'ACT'] += 1
            if b['kind'] != 'HOLD':
                kinds[name][(b['kind'], tuple(b['static_blocks']) or ('NONE',))] += 1
                evsum[name] += D(b['ev'])
            # EV of the best action that the static rules allow, and with each rule relaxed alone
            def bestev(ok):
                v = [D(c['ev']) for c in o['top'] if ok(set(c['static_blocks']))]
                return max([D(0)] + v)
            relax[name]['ALL_RULES'] += bestev(lambda b: not b)
            relax[name]['NO_RULES'] += bestev(lambda b: True)
            for R in RULES:
                relax[name]['relax ' + R] += bestev(lambda b, R=R: b <= {R})
            relax[name]['relax all but FIXED_CLIP'] += bestev(lambda b: b <= set(RULES) - {'FIXED_CLIP'})
            # unique positive actions (by kind/side/price) and the rules that label them
            seen = set()
            for c in o['top']:
                if D(c['ev']) > 0:
                    key = (c['kind'], c['side'], c['price'])
                    if key in seen: continue
                    seen.add(key)
                    for x in c['static_blocks'] or ['NONE']:
                        blk[name][x] += 1
            if name == 'ZERO' and o.get('lock_growing'):
                lockg['steps_with_lock_growing_action'] += 1
            # how the controller's own placements score under this model
            for p in placed:
                s, px, q = p[0], D(p[1]), D(p[2])
                sbk = AV.side_book(book, s)
                k = int(round((sbk[0] - px) / AV.TICK)) if sbk else 0
                mm = dict(AV.DEFAULT_MODEL); mm.update(m)
                pf = AV._table(mm['fill_prob'], max(k, 0))
                edge = AV._table(mm['maker_edge'], max(k, 0)) if mm.get('maker_edge') else D(0)
                rw = D(str((mm.get('reward_per_share') or {}).get(s, '0')))
                actual[name][0] += pf * q * (edge + rw); actual[name][1] += 1
print('== %s windows %d armed steps %d' % (sel, len(by), nsteps))
for name in MODELS:
    n = sum(res[name].values())
    print('-- %-12s best action: %s' % (name, dict(res[name])))
    print('   best-action EV summed over steps $%+.4f (%.5f/step; an upper bound, the same order is re-offered every step)'
          % (evsum[name], evsum[name] / max(1, n)))
    print('   controller placements: %d, model EV $%+.4f' % (actual[name][1], actual[name][0]))
    print('   best action by (kind, static rules that label it): %s' % dict(kinds[name].most_common(8)))
    print('   per-step best EV summed (upper bound): ' + ' | '.join('%s %+.3f' % (k, v) for k, v in relax[name].items()))
    print('   unique positive actions per static label: %s' % dict(blk[name].most_common()))
print('ZERO: steps where some feasible action raises the worst outcome and keeps it >= 0 (lock-growing): %d'
      % lockg['steps_with_lock_growing_action'])
