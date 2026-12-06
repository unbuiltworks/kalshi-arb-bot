"""POST-HOC diagnostic (after the pre-registered test; NOT part of the decision): did R1-R3 shift the fill mechanism
of OPEN/EXTEND maker fills on the test windows? hbt RA/OBS. A maker fill is classed THROUGH if the own best bid
0.5 s after the fill is below the fill price (the level was traded through), else QUEUE. Per role class
(OPEN/EXTEND at placement vs COMPLETE), counts, through share and mean settlement markout per contract. SIMULATED.

usage: python3 -I pt_posthoc.py --controller-root ROOT [--json OUT]
"""
import argparse
import collections
import json
import os
import sys

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pt_core as P  # noqa: E402
import pt_sim as S  # noqa: E402
import rules as RL  # noqa: E402
import hbt_benchmark as B  # noqa: E402


def own_bid(path, ns, side):
    i = path.at(ns)
    if i is None:
        return np.nan
    return path.bb[i] if side == 'UP' else (1 - path.ba[i] if np.isfinite(path.ba[i]) else np.nan)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--controller-root', required=True)
    ap.add_argument('--json')
    a = ap.parse_args()
    C, Pm = B.load_policy('controller', a.controller_root)
    W = [p for p in (P.prepare(w) for w in P.list_windows(S.TEST_DATES)) if p['up'] is not None]
    res = {}
    for name, rule in [('C', None)] + list(RL.RULES.items()):
        g = P.Gate(C, rule=rule, name=name)
        acc = collections.defaultdict(lambda: collections.Counter())
        for p in W:
            g.reset(p['slug'])
            r = B.run_hbt(p['ev'], p['start'], g, Pm, p['up'], p['path'], queue='RA', latency='OBS')
            for f in r['fill_log']:
                if f['taker']:
                    continue
                tf = p['start'] + int((f['t_fill'] + 0.5) * P.NS)
                thr = own_bid(p['path'], tf, f['side']) < f['p'] - 1e-9
                won = float((f['side'] == 'UP') == p['up'])
                for key in ('ALL', 'OPEN' if f['role'] == 'OPEN' else 'IN_POS'):
                    c = acc[key]
                    c['n'] += 1
                    c['q'] += f['q']
                    c['thr'] += thr
                    c['mk_q'] += (won - f['p']) * f['q']
                    c['mk_q_thr' if thr else 'mk_q_que'] += (won - f['p']) * f['q']
                    c['q_thr' if thr else 'q_que'] += f['q']
        res[name] = {k: dict(fills=c['n'], through_share=c['thr'] / max(c['n'], 1),
                             settle_markout_c_per_ct=100 * c['mk_q'] / max(c['q'], 1e-12),
                             markout_through_c=100 * c['mk_q_thr'] / c['q_thr'] if c['q_thr'] else None,
                             markout_queue_c=100 * c['mk_q_que'] / c['q_que'] if c['q_que'] else None)
                     for k, c in acc.items()}
        print(name, json.dumps({k: {x: (round(y, 3) if isinstance(y, float) else y) for x, y in v.items()}
                                for k, v in res[name].items()}))
    if a.json:
        with open(a.json, 'w') as fh:
            json.dump(res, fh, indent=1)


if __name__ == '__main__':
    main()
