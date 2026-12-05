"""Fidelity of the reconstructed live parameter set: on the FIRST step of every current-build BTC5m live window
(flat, nothing resting) feed `decide()` the step's own book and compare its PLACE orders with what the live lane
placed at that step (steps.csv.gz `placed`). usage: python3 param_fidelity.py steps.csv.gz"""
import sys, csv, gzip, json, os, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E
P, C = E.params_for('a_guard_lock', 300.0)
first = {}
for r in csv.DictReader(gzip.open(sys.argv[1], 'rt')):
    if r['utc'] < '2026-12-04T14:05' or r['armed'] != 'True': continue
    if r['slug'] not in first: first[r['slug']] = r
res = collections.Counter(); bad = []
for s, r in sorted(first.items()):
    if not r['bid'] or not r['ask']: res['no_book'] += 1; continue
    bk = {'bid': r['bid'], 'ask': r['ask'], 'age_s': 0.2, 'bid_shares': r['bid_shares'] or None,
          'ask_shares': r['ask_shares'] or None}
    d = C.decide(book=bk, t_in_window_s=float(r['t']), inventory={}, resting=[], params=P, p_up=None,
                 loss_room_usd='10', recovery_history={'maker_sent': 0, 'taker_sent': 0, 'filled_qty': '0',
                 'filled_usd': '0', 'first_age_s': None, 'campaign': {'episodes': 0, 'locked_loss_usd': '0',
                 'expected_cost_usd': '0'}}, last_fill_px={})
    mine = sorted((o['side'], '%.2f' % float(o['price']), '%.2f' % float(o['qty'])) for o in d['orders'] if o['op'] == 'PLACE')
    live = sorted((x[0], '%.2f' % float(x[1]), '%.2f' % float(x[2])) for x in json.loads(r['placed'] or '[]'))
    ok = mine == live
    res['match' if ok else 'differ'] += 1
    if not ok and len(bad) < 8: bad.append((s[-16:], r['why'], live, mine, d['why']))
print('first armed step, current build:', dict(res))
for b in bad: print('  ', b)
