"""Does the evaluator (or the controller) pass up buys that would secure or raise the guaranteed payoff?
And what does each value component say once fill-time fair value and measured sequences are used?

Population: current-build armed steps with a two-sided book (3,443 of 4,244 current-build steps; the
other 801 are BOOK_UNUSABLE 791 and SYNTHETIC_VENUE_FINAL 10, where no action can be priced).
For each step and model: the best feasible guarantee-raising buy (fill-weighted increase of the worst
outcome, EV >= -0.0005), its EV components, whether it would make the guaranteed payoff >= 0, the hard
limits that block guarantee-raising buys, and whether the controller placed a buy on that side at or
above that price in the same step.
usage: python3 guarantee_replay.py WORKTREE steps.csv.gz"""
import sys, csv, gzip, json, collections
from decimal import Decimal as D
sys.path.insert(0, sys.argv[1])
from src import l5_action_value as AV

cur = lambda slug: slug[-16:] >= '2026-12-04-1405z'
LIM = {'side_cap_usd': D('0.30'), 'unmatched_cap_usd': D('0.10'), 'window_loss_usd': D('0.20')}
MEAS_FILL = {0: '0.47', 1: '0.70', 2: '0.886', 4: '0.72', 10: '0.31'}
CONT = {'0:cheap': (.868, -.005), '0:mid': (.927, -.007), '0:rich': (.959, -.055),
        '1:cheap': (.66, -.031), '1:mid': (.908, -.001), '1:rich': (1.0, -.015),
        '2:cheap': (.544, -.083), '2:mid': (.828, -.063), '2:rich': (.932, -.039),
        '3:cheap': (.13, -.128), '3:rich': (.872, .015),
        '4:cheap': (.109, .285), '4:rich': (.917, -.021)}
MODELS = {
    'ZERO': {'guarantee_ev_tolerance': '0.0005'},
    'MARKOUT': {'fill_prob': MEAS_FILL, 'guarantee_ev_tolerance': '0.0005',
                'maker_edge': {0: '0.000', 1: '-0.060', 2: '-0.049', 4: '0.020', 10: '-0.050'}},
    'MARKOUT+COMPLETION_AS': {'fill_prob': MEAS_FILL, 'guarantee_ev_tolerance': '0.0005',
                              'maker_edge': {0: '0.000', 1: '-0.060', 2: '-0.049', 4: '0.020', 10: '-0.050'},
                              'completion_edge': '-0.024'},
    'MARKOUT+COMPLETION_AS+SEQUENCE': {'fill_prob': MEAS_FILL, 'guarantee_ev_tolerance': '0.0005',
                              'maker_edge': {0: '0.000', 1: '-0.060', 2: '-0.049', 4: '0.020', 10: '-0.050'},
                              'completion_edge': '-0.024',
                              'continuation': {k: {'p_complete': str(a), 'edge': str(b)} for k, (a, b) in CONT.items()}},
}
rows = [r for r in csv.DictReader(gzip.open(sys.argv[2], 'rt')) if cur(r['slug'])]
by = collections.defaultdict(list)
for r in rows: by[r['slug']].append(r)
A = {k: collections.Counter() for k in MODELS}
V = {k: collections.defaultdict(D) for k in MODELS}
HB = {k: collections.Counter() for k in MODELS}
n = 0
for slug, st in by.items():
    st.sort(key=lambda r: int(r['step']))
    live = {}          # side -> [price, open qty, id]: the latest order per side not yet filled or cancelled
    for r in st:
        for f in json.loads(r['fills'] or '[]'):
            o_ = live.get(f[0])
            if o_ and o_[2] == f[3]:
                o_[1] -= float(f[1])
                if o_[1] <= 1e-9: live.pop(f[0])
        for cid in json.loads(r['cancelled'] or '[]'):
            for sd in list(live):
                if live[sd][2] == cid: live.pop(sd)
        for p in json.loads(r['placed'] or '[]'):
            if len(p) > 3: live[p[0]] = [D(p[1]), float(p[2]), p[3]]
        if r['armed'] != 'True' or not r['bid'] or not r['ask']:
            continue
        n += 1
        inv = {'UP': (D(r['q_up']), D(r['cost_up'])), 'DOWN': (D(r['q_down']), D(r['cost_down']))}
        g0 = min(AV.payoffs(inv, []))
        placed = json.loads(r['placed'] or '[]')
        book = {'bid': r['bid'], 'ask': r['ask'], 'bid_shares': r['bid_shares'], 'ask_shares': r['ask_shares']}
        for name, m in MODELS.items():
            o = AV.evaluate(inv=inv, book=book, working=[], t=float(r['t']), limits=LIM, model=m, top=1)
            a = A[name]
            for b, k in o.get('hard_blocked_guarantee', {}).items():
                HB[name][b] += 1
            if o['best']['kind'] != 'HOLD':
                a['best_not_hold'] += 1
            bg = o.get('best_guarantee')
            if not bg:
                continue
            a['steps_with_guarantee_buy'] += 1
            rk = bg['risk_if_filled']; vv = bg['value']
            secures = D(rk['guaranteed_after']) >= 0
            a['makes_guaranteed>=0'] += secures
            a['raises_existing_lock'] += secures and g0 >= 0
            a['turns_negative_to>=0'] += secures and g0 < 0
            took = any(p[0] == bg['side'] and D(p[1]) >= D(bg['price']) for p in placed)
            a['controller_placed_it_or_better'] += took
            lv = live.get(bg['side'])
            a['controller_live_on_that_side'] += lv is not None
            a['controller_live_at_or_above_price'] += lv is not None and lv[0] >= D(bg['price'])
            if not lv:
                a['nothing_live_why=' + r['why']] += 1
            a['kind_' + bg['kind']] += 1
            for f in ('ev_trading', 'ev_reward', 'ev_rebate', 'ev_continuation', 'ev_total', 'ev_naive_at_placement_mid'):
                V[name][f] += D(vv[f])
            V[name]['expected_d_guaranteed'] += D(rk['expected_d_guaranteed'])
            V[name]['d_expected_shortfall_if_filled'] += D(rk['d_expected_shortfall'])
            V[name]['d_variance_if_filled'] += D(rk['d_variance'])
print('steps analysed: %d (current build, armed, two-sided book)' % n)
for name in MODELS:
    a = A[name]; k = a['steps_with_guarantee_buy'] or 1
    print('-- %s' % name)
    print('   %s' % dict(a))
    print('   summed over those steps (upper bound, re-offered each step): ' +
          ' | '.join('%s %+.4f' % (f, v) for f, v in V[name].items()))
    print('   per step with a guarantee buy: EV total %+.5f, naive placement-mid EV %+.5f, expected d_guaranteed %+.5f'
          % (V[name]['ev_total'] / k, V[name]['ev_naive_at_placement_mid'] / k, V[name]['expected_d_guaranteed'] / k))
    print('   guarantee-raising candidates hard-blocked (candidate count): %s' % dict(HB[name]))
