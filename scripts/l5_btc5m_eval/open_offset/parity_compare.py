"""Compare parity.py outputs: base tree vs option tree (byte parity), and what k=1..3 change.

usage: python3 -I parity_compare.py OUTDIR states.json
Byte parity: base_R2 vs new_R2, base_R2_GUARD_EVAL vs new_R2_GUARD_EVAL, base_R2 vs new_R2_OO0, base_R2 vs
new_R2_OO_BAD (k=7 -> 0). For k in 1..3 (new_R2_OOk vs new_R2), with the reporting key removed:
  * every state holding inventory must be byte-identical;
  * a changed FLAT state may differ only in straddle legs (price lower, same dollar clip) and in the
    requote/cancel of resting straddle legs, plus report fields;
  * every placed opening leg is at or below own bid - k ticks.
The first 12,000 lines are the replayed states, the next 12,000 the same states flattened."""
import json, sys, collections
from decimal import Decimal as D

OUT, ST = sys.argv[1], sys.argv[2]
states = json.load(open(ST))
N = len(states)


def lines(name):
    with open('%s/%s.jsonl' % (OUT, name)) as fh:
        for l in fh:
            yield l.rstrip('\n')


def same(a, b):
    n = diff = 0
    for x, y in zip(lines(a), lines(b)):
        n += 1
        diff += x != y
    return n, diff


print('== BYTE PARITY (full decide() output, canonical JSON), %d replayed + %d flattened states' % (N, N))
for a, b in (('base_R2', 'new_R2'), ('base_R2_GUARD_EVAL', 'new_R2_GUARD_EVAL'), ('base_R2', 'new_R2_OO0'),
             ('base_R2', 'base_R2_OO0'), ('base_R2', 'new_R2_OO_BAD')):
    n, d = same(a, b)
    print('  %-20s vs %-20s n=%d differing=%d %s' % (a, b, n, d, 'IDENTICAL' if d == 0 and n == 2 * N else 'DIFFER'))

FLATTENED = [dict(s, inventory={k: {'qty': '0', 'cost': '0'} for k in s['inventory']}) for s in states]
ALL = states + FLATTENED


def is_flat(s):
    return all(D(str(v['qty'])) == 0 for v in s['inventory'].values())


def legs(r):
    return [o for o in r['orders'] if o.get('op', 'PLACE') == 'PLACE' and o.get('reason') == 'STRADDLE_LEG']


def cancels(r):
    return sorted(str(o.get('id')) for o in r['orders'] if o.get('op') == 'CANCEL')


def nonleg(r):
    return [o for o in r['orders'] if not (o.get('op', 'PLACE') == 'PLACE' and o.get('reason') == 'STRADDLE_LEG')
            and o.get('op') != 'CANCEL']


print('== WHAT k CHANGES (option tree, k vs k=0, report key removed)')
for k in (1, 2, 3):
    c = collections.Counter()
    pr = collections.Counter()
    for i, (x, y, s) in enumerate(zip(lines('new_R2'), lines('new_R2_OO%d' % k), ALL)):
        a, b = json.loads(x), json.loads(y)
        oo = b['evaluation'].pop('open_offset', None)
        flat = is_flat(s)
        c['flat' if flat else 'in_position'] += 1
        if oo is None:
            c['no_report'] += 1
        elif oo['applied'] != flat and oo.get('flat', False) != flat:
            c['applied_mismatch'] += 1
        if json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True):
            c['identical_' + ('flat' if flat else 'pos')] += 1
            continue
        c['changed_' + ('flat' if flat else 'pos')] += 1
        if not flat:
            continue
        if nonleg(a) != nonleg(b):
            c['changed_nonleg_orders'] += 1
        bid, ask = D(str(s['book']['bid'])), D(str(s['book']['ask']))
        la = {o['side']: o for o in legs(a)}
        for o in legs(b):
            own = bid if o['side'] == 'UP' else 1 - ask
            px, q = D(str(o['price'])), D(str(o['qty']))
            if px > own - k * D('0.01'):
                c['leg_above_bid_minus_k'] += 1
            if px >= own:
                c['leg_at_or_above_bid'] += 1
            if not o.get('post_only', False):
                c['leg_not_post_only'] += 1
            if px * q > D('0.05'):
                c['leg_notional_above_clip'] += 1
            if o['side'] in la:
                pa = D(str(la[o['side']]['price']))
                pr['%+d ticks' % int(round((px - pa) / D('0.01')))] += 1
            else:
                pr['leg only with k'] += 1
        for sd in la:
            if sd not in {o['side'] for o in legs(b)}:
                pr['leg only with k=0'] += 1
        if cancels(a) != cancels(b):
            c['cancel_set_differs'] += 1
    print('  k=%d %s' % (k, dict(sorted(c.items()))))
    print('       opening-leg price change vs k=0: %s' % dict(sorted(pr.items())))

print('== GUARD+EVALUATOR with k=2: in-position states identical to k=0 with the same configuration')
c = collections.Counter()
for x, y, s in zip(lines('new_R2_GUARD_EVAL'), lines('new_R2_GUARD_EVAL_OO2'), ALL):
    if is_flat(s):
        continue
    b = json.loads(y)
    b['evaluation'].pop('open_offset', None)
    c['identical' if json.dumps(json.loads(x), sort_keys=True) == json.dumps(b, sort_keys=True) else 'DIFFER'] += 1
print('  in-position states: %s' % dict(c))
