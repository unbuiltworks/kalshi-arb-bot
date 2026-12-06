"""decide() parity on real PMData tape: the base controller (8f2cbe6f6) and the integrated tip, stepped through
hftbacktest RA/OBS on the same windows, with action_eval off and on. Per STEP: the orders and the decision
evaluation (action_eval removed) must be byte-identical; action_eval may differ (reporting only).
Research only; nothing here places an order. Every P&L is SIMULATED.

usage: python3 -I parity_decide.py BASE_ROOT TIP_ROOT [--dates 2026-11-08,...] [--max N]
"""
import argparse, hashlib, json, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'pricethrough'))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
import pt_core as P  # noqa: E402
import hbt_benchmark as B  # noqa: E402
import ctl  # noqa: E402


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


class Rec:
    def __init__(self, C):
        self.C, self.rows = C, []

    def decide(self, **kw):
        out = self.C.decide(**kw)
        ev = dict(out.get('evaluation') or {})
        ae = ev.pop('action_eval', None)
        self.rows.append((round(float(kw['t_in_window_s']), 2),
                          hashlib.sha256(canon({k: v for k, v in out.items() if k != 'evaluation'}).encode()).hexdigest(),
                          hashlib.sha256(canon(ev).encode()).hexdigest(),
                          None if ae is None else hashlib.sha256(canon(ae).encode()).hexdigest(),
                          None if not isinstance(ae, dict) else (ae.get('lock_growing') is not None)))
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('base'); ap.add_argument('tip')
    ap.add_argument('--dates', default='2026-11-08,2026-11-09,2026-11-10,2026-11-11,2026-11-12')
    ap.add_argument('--max', type=int, default=30)
    a = ap.parse_args()
    W = [P.prepare(w) for w in P.list_windows(set(a.dates.split(',')))[:a.max]]
    W = [p for p in W if p['up'] is not None]
    res = {}
    for name, root in (('base', a.base), ('tip', a.tip)):
        C = ctl.load(root)
        for ae in (False, True):
            Pm = ctl.params(C, **dict(ctl.TAKER_KW, action_eval=ae))
            rows, nets = [], []
            for p in W:
                r = Rec(C)
                d = P.run_hbt_window(p, r, Pm)
                rows += [(p['slug'],) + x for x in r.rows]
                nets.append(round(d['net'], 10))
            res[(name, ae)] = (rows, nets)
    print('windows %d (dates %s), hbt RA/OBS, live params + completion taker' % (len(W), a.dates))
    ok = True
    for ae in (False, True):
        b, t = res[('base', ae)], res[('tip', ae)]
        n = len(b[0])
        d_orders = sum(x[2] != y[2] for x, y in zip(b[0], t[0])) + abs(n - len(t[0]))
        d_eval = sum(x[3] != y[3] for x, y in zip(b[0], t[0]))
        d_ae = sum(x[4] != y[4] for x, y in zip(b[0], t[0]))
        lg_b = sum(bool(x[5]) for x in b[0]); lg_t = sum(bool(y[5]) for y in t[0])
        same_net = b[1] == t[1]
        ok &= d_orders == 0 and d_eval == 0 and same_net
        print('action_eval=%s: decide() calls %d/%d; orders differing %d; evaluation(minus action_eval) differing %d; '
              'per-window SIMULATED net identical %s; action_eval differing %d; lock_growing non-null base %d tip %d'
              % (ae, n, len(t[0]), d_orders, d_eval, same_net, d_ae, lg_b, lg_t))
    off_on = sum(x[2] != y[2] for x, y in zip(res[('tip', False)][0], res[('tip', True)][0]))
    ok &= off_on == 0
    print('tip action_eval off vs on: orders differing %d' % off_on)
    print('VERDICT: %s' % ('DECIDE PARITY HOLDS' if ok else 'DECIDE PARITY BROKEN'))


if __name__ == '__main__':
    main()
