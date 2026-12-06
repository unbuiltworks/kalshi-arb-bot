"""How well does the reconstructed LIVE configuration reproduce the logged STEP decisions?

For every logged armed STEP of the 121 current-build windows: rebuild the inventory (fills reported up to and
including that STEP), the resting orders (placed earlier, not cancelled earlier, not fully filled), call the
controller, and compare its PLACE orders (side, price, qty) with the orders the lane logged as placed.
Reported separately for FLAT steps (the opening plan) and for steps in position.
usage: python3 -I validate.py CONTROLLER_ROOT [CONFIG overrides as k=v ...]
"""
import collections, json, os, sys
from decimal import Decimal as D
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import ctl, data  # noqa: E402

f = data.f


def logged_states(FW, STEPS, slug):
    """yield (row, state kwargs, logged placed set) per armed STEP with a usable book"""
    inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
    live = {}          # oid -> dict(side, price, qty, t0, reason, filled)
    for r in STEPS[slug]:
        t = f(r['t'])
        for s, q, p, oid in json.loads(r['fills'] or '[]'):
            inv[s][0] += float(q)
            inv[s][1] += float(q) * float(p)
            if oid in live:
                live[oid]['filled'] += float(q)
                if live[oid]['filled'] >= live[oid]['qty'] - 1e-9:
                    del live[oid]
        placed = [(x[0], D(x[1]), D(x[2])) for x in json.loads(r['placed'] or '[]') if len(x) >= 4]
        ok = r['armed'] == 'True' and f(r['bid']) is not None and f(r['ask']) is not None
        if ok:
            st = dict(book={'bid': r['bid'], 'ask': r['ask'], 'age_s': f(r['stream_age_s']) or 0.05,
                            'bid_shares': r['bid_shares'], 'ask_shares': r['ask_shares']},
                      t_in_window_s=t,
                      inventory={s: {'qty': '%.6f' % inv[s][0], 'cost': '%.8f' % inv[s][1]} for s in inv},
                      resting=[{'id': k, 'side': o['side'], 'price': D(o['price']), 'qty': D('%.6f' % (o['qty'] - o['filled'])),
                                'age_s': t - o['t0'], 'reason': o['reason']} for k, o in live.items()])
            yield r, st, sorted(placed)
        for x in json.loads(r['placed'] or '[]'):
            if len(x) >= 4:
                live[x[3]] = dict(side=x[0], price=x[1], qty=float(x[2]), t0=t, filled=0.0,
                                  reason='STRADDLE_RECOVERY' if r['why'] == 'RECOVERY_MAKER' else 'STRADDLE_LEG')
        for c in json.loads(r['cancelled'] or '[]'):
            oid = c[-1] if isinstance(c, list) else c
            live.pop(oid, None)


def main():
    root = sys.argv[1]
    over = {}
    for kv in sys.argv[2:]:
        k, v = kv.split('=', 1)
        over[k] = D(v) if v.replace('.', '', 1).isdigit() else (v == 'True' if v in ('True', 'False') else v)
    C = ctl.load(root)
    P = ctl.params(C, **over)
    FW, STEPS, WIN, UPW = data.load()
    agg = collections.Counter()
    ex = []
    for slug in WIN:
        for r, st, logged in logged_states(FW, STEPS, slug):
            flat = all(float(st['inventory'][s]['qty']) <= 1e-9 for s in ('UP', 'DOWN'))
            out = C.decide(params=P, **st)
            mine = sorted((o['side'], D(str(o['price'])), D(str(o['qty']))) for o in out['orders']
                          if o.get('op', 'PLACE') == 'PLACE')
            k = 'FLAT' if flat else 'POS'
            agg[k + '_n'] += 1
            agg[k + '_exact'] += mine == logged
            agg[k + '_sides'] += sorted(x[0] for x in mine) == sorted(x[0] for x in logged)
            agg[k + '_both_empty'] += (not mine and not logged)
            if flat and mine != logged and len(ex) < 8:
                ex.append((slug[-16:], r['step'], r['why'], logged, mine, out['why']))
    for k in ('FLAT', 'POS'):
        n = agg[k + '_n']
        print('%-4s steps %5d | identical placed set %5.1f%% | same sides %5.1f%% | both place nothing %5.1f%%'
              % (k, n, 100 * agg[k + '_exact'] / n, 100 * agg[k + '_sides'] / n, 100 * agg[k + '_both_empty'] / n))
    for e in ex:
        print('  flat mismatch', e)


if __name__ == '__main__':
    main()
