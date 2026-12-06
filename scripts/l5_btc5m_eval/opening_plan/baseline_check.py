"""CLS fidelity: the LIVE plan simulated on the 122 live windows vs what actually happened.

Compares per-window means (net, capital, fills) and the opening-outcome distribution (NONE / UP_ONLY /
DOWN_ONLY / BOTH, from the orders placed while flat) between the simulator (S seeds, common random numbers)
and the logged venue-confirmed fills.
usage: python3 -I baseline_check.py CONTROLLER_ROOT [--seeds 20] [--json out.json]
"""
import argparse, collections, json, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import cls, ctl, data  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('root')
ap.add_argument('--seeds', type=int, default=20)
ap.add_argument('--json', default=None)
A = ap.parse_args()


def actual(FW, slug, up):
    F = FW.get(slug, [])
    net = sum(x['q'] * ((1.0 if x['won'] else 0.0) - x['p']) for x in F)
    cap = sum(x['q'] * x['p'] for x in F)
    # orders placed while flat, i.e. strictly before the STEP that reported the first fill
    opb = [x for x in F if x['t_place'] is not None and x['t_place'] < F[0]['t'] - 1e-9]
    sides = {x['side'] for x in opb}
    outcome = 'NONE' if not opb else ('BOTH' if len(sides) == 2 else ('UP_ONLY' if 'UP' in sides else 'DOWN_ONLY'))
    return dict(net=net, capital=cap, fills=len(F), outcome=outcome)


def main():
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    C = ctl.load(A.root)
    P = ctl.params(C)
    sim = {s: [cls.simulate(C, P, P, STEPS[s], UPW[s], seed=hash((s, i)) & 0xffffffff) for i in range(A.seeds)]
           for s in WIN}
    act = {s: actual(FW, s, UPW[s]) for s in WIN}
    n = len(WIN)
    rows = {}
    for lab, get in (('actual', lambda s: [act[s]]), ('CLS', lambda s: sim[s])):
        net = sum(sum(x['net'] for x in get(s)) / len(get(s)) for s in WIN)
        cap = sum(sum(x['capital'] for x in get(s)) / len(get(s)) for s in WIN)
        fl = sum(sum(x['fills'] for x in get(s)) / len(get(s)) for s in WIN)
        oc = collections.Counter()
        for s in WIN:
            for x in get(s):
                oc[x['outcome']] += 1 / len(get(s))
        rows[lab] = dict(net=net, capital=cap, fills=fl, outcomes={k: v / n for k, v in oc.items()})
        print('%-7s windows %d | net %+.4f (%+.5f/window) | capital %.3f (%.4f/window) | net/$ %+.2fc | fills/window %.2f'
              % (lab, n, net, net / n, cap, cap / n, 100 * net / cap, fl / n))
        print('        opening outcome: ' + ', '.join('%s %.1f%%' % (k, 100 * v / n) for k, v in sorted(oc.items())))
    # per-window agreement of the outcome class and correlation of net
    agree = sum(sum(1 for x in sim[s] if x['outcome'] == act[s]['outcome']) / A.seeds for s in WIN) / n
    import statistics as st
    a = [act[s]['net'] for s in WIN]
    b = [sum(x['net'] for x in sim[s]) / A.seeds for s in WIN]
    print('per-window: opening outcome class agrees %.1f%%; corr(actual net, CLS mean net) %.2f' % (
        100 * agree, st.correlation(a, b)))
    if A.json:
        json.dump(dict(rows=rows, agree=agree, corr=st.correlation(a, b)), open(A.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
