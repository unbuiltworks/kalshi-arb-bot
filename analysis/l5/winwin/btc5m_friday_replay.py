"""Offline: run the shared Win-Win step (src/l5_winwin_decide.decide, as wired by
l5_btc5m_controller.winwin_apply) over the RECORDED Friday campaign steps (btc5m-campaign-20261204-1505z,
analysis/l5/btc5m/friday_reference/data on dev/l5-btc5m-friday-reference) and compare with what was placed.

Research only. Offline replay has NOT shown parity with live for this campaign; nothing here is P&L.
Usage: python -m analysis.l5.winwin.btc5m_friday_replay <dir with steps/orders/window_states/settlement.csv>
"""
import collections
import csv
import json
import os
import sys
from decimal import Decimal as D

from src import l5_btc5m_controller as C


def rows(d, name):
    with open(os.path.join(d, name + '.csv')) as f:
        return list(csv.DictReader(f))


def main(d, band='0.02', selective=False):
    os.environ[C.WINWIN_FAIR_BAND_ENV] = band
    if selective:
        os.environ[C.WINWIN_SELECTIVE_COMPLETION_ENV] = 'ON'
    else:
        os.environ.pop(C.WINWIN_SELECTIVE_COMPLETION_ENV, None)
    fills = collections.defaultdict(list)
    for r in rows(d, 'window_states'):
        fills[r['window']].append(r)
    orders = collections.defaultdict(list)
    for r in rows(d, 'orders'):
        orders[r['window']].append(r)
    winner = {r['window']: r['winner'] for r in rows(d, 'settlement')}
    steps_by_w = collections.defaultdict(list)
    for x in rows(d, 'steps'):
        steps_by_w[x['window']].append(x)
    filled_ids = {r['order_id']: r for v in fills.values() for r in v}
    st = collections.Counter()
    why = collections.Counter()
    dropped_fill_value = D(0)
    for s in rows(d, 'steps'):
        if not s['placed']:
            continue
        w, t = s['window'], float(s['t_s'])
        inv = {C.UP: [D(0), D(0)], C.DOWN: [D(0), D(0)]}
        for f in fills[w]:
            if float(f['t_fill_s']) < t:
                inv[f['side']][0] += D(f['qty'])
                inv[f['side']][1] += D(f['qty']) * D(f['own_price'])
        placed_ids = set(filter(None, s['placed_ids'].split(';')))
        rest = []
        for o in orders[w]:
            if o['order_id'] in placed_ids:
                continue
            if float(o['t_insert_s']) <= t < float(o['t_last_s'] or 1e9):
                rest.append({'id': o['order_id'], 'side': o['side'], 'price': o['limit_own'],
                             'qty': o['qty'], 'age_s': max(0.0, t - float(o['t_insert_s']))})
        pl = []
        for part in s['placed'].split(';'):
            side, rest_ = part.split('@')
            px, q = rest_.split('x')
            pl.append({'op': 'PLACE', 'side': side, 'price': D(px), 'qty': D(q), 'post_only': True})
        res = {'action': s['action'], 'why': s['why'], 'orders': pl, 'evaluation': {}}
        os.environ[C.WINWIN_PROPOSE_ENV] = 'ON'
        out = C.winwin_apply(res, inventory={k: {'qty': str(v[0]), 'cost': str(v[1])} for k, v in inv.items()},
                             resting=rest, params=C.Params(), p_up=s['p_up'] or None,
                             book={'bid': s['yes_bid'], 'ask': s['yes_ask']})
        later = [x for x in steps_by_w[w] if float(x['t_s']) > t]
        for pz in (out['evaluation'].get('winwin_propose') or {}).get('proposals', []):
            if pz.get('from') in (None, 'None') or pz['px'] == pz['from']:
                continue
            st['proposer_changed'] += 1
            npx = D(pz['px'])
            up = pz['side'] == 'YES'
            st['proposer_raised' if npx > D(pz['from']) else 'proposer_lowered'] += 1
            # PRICE-TOUCH INDICATOR (not a fill): did the recorded opposite quote later reach the proposed price?
            hit = any((D(x['yes_ask']) <= npx) if up else (D(1) - D(x['yes_bid']) <= npx) for x in later
                      if x['yes_ask'] and x['yes_bid'])
            hit0 = any((D(x['yes_ask']) <= D(pz['from'])) if up else (D(1) - D(x['yes_bid']) <= D(pz['from']))
                       for x in later if x['yes_ask'] and x['yes_bid'])
            st['proposed_price_later_touched'] += hit
            st['original_price_later_touched'] += hit0
        st['steps'] += 1
        st['baseline_orders'] += len(pl)
        st['winwin_orders'] += len(out['orders'])
        st['steps_with_p_up'] += bool(s['p_up'])
        dec = out['evaluation']['winwin'].get('decisions') or []
        for x in dec:
            st['action:' + x['action']] += 1
            why[x.get('why')] += 1
        # recorded orders of this step that the step would have dropped and that actually filled
        ids = s['placed_ids'].split(';') if s['placed_ids'] else []
        for i, x in enumerate(dec):
            if x['action'] == 'drop' and i < len(ids) and ids[i] in filled_ids:
                f = filled_ids[ids[i]]
                st['dropped_that_filled'] += 1
                pay = D(1) if f['side'] == winner.get(w) else D(0)
                v_ = D(f['qty']) * (pay - D(f['own_price']))
                dropped_fill_value += v_
                st['dropped_fill_settled_positive' if v_ > 0 else 'dropped_fill_settled_nonpositive'] += 1
                st['dropped_fill_positive_usd_x1e4'] += int(max(v_, 0) * 10000)
                st['dropped_fill_negative_usd_x1e4'] += int(min(v_, 0) * 10000)
    return dict(stats=dict(st), why=dict(why),
                recorded_settlement_value_of_dropped_fills_usd=str(dropped_fill_value),
                note='settlement value of the RECORDED fills of orders the step would have dropped (qty x (payout -'
                     ' price)); not a counterfactual P&L: no queue, re-quote or later-fill model')


if __name__ == '__main__':
    d = sys.argv[1]
    out = {'band_0.02': main(d), 'band_0.05': main(d, '0.05'), 'band_0.02_selective': main(d, selective=True),
           'source': 'dev/l5-btc5m-friday-reference @ 6df78aab6d5598f4709f063df2b847a83892298e',
           'limitations': ['offline replay has NOT shown parity with live (paired -2.82 vs live +0.2735)',
                           'inventory from fill rows before the step time; resting orders from insert/last '
                           'transact times, at FULL quantity (partial-fill timing not recorded)',
                           'p_up missing on some steps -> adds fail closed',
                           'fair band is p_up +/- band, an assumption, not a measured interval',
                           'step ids paired to decisions by position; no profit claim']}
    json.dump(out, sys.stdout, indent=1, default=str)
