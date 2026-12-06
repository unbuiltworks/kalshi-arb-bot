"""Calibrate the CLS in-position hazard multiplier on the LIVE plan only (no treatment outcome is used).

For each multiplier, the deployed opening (LIVE) is simulated on all 122 live windows (S seeds, common random
numbers) and compared with what actually happened: capital per window (the target: dollars deployed), fills
per window and net per $. Two in-position knobs (queue hazard x, dead-on-clear x) are gridded; the cell closest to BOTH the actual
capital/window (0.1728) and the actual net/$ (-1.07c) is chosen.
usage: python3 -I calibrate_pos.py CONTROLLER_ROOT [--seeds 10] [--mults 1,1.5,2] [--dead 1,0.5,0] [--json out.json]
"""
import argparse, json, os, sys, zlib
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import cls, ctl, data  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('root')
ap.add_argument('--seeds', type=int, default=10)
ap.add_argument('--mults', default='1,1.5,2,2.5,3')
ap.add_argument('--dead', default='1', help='in-position dead-on-clear multipliers (grid with --mults)')
ap.add_argument('--json', default=None)
A = ap.parse_args()


def main():
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    n = len(WIN)
    act_cap = sum(x['q'] * x['p'] for s in WIN for x in FW.get(s, [])) / n
    act_fills = sum(len(FW.get(s, [])) for s in WIN) / n
    act_net = sum(x['q'] * ((1.0 if x['won'] else 0.0) - x['p']) for s in WIN for x in FW.get(s, [])) / n
    print('actual  capital/window %.4f fills/window %.2f net/window %+.5f net/$ %+.2fc'
          % (act_cap, act_fills, act_net, 100 * act_net / act_cap))
    C = ctl.load(A.root)
    P = ctl.params(C)
    rows = {}
    grid = [(float(m), float(d)) for d in A.dead.split(',') for m in A.mults.split(',')]
    for m, dm in grid:
        cls.POS_HAZ_MULT, cls.POS_DEAD_MULT = m, dm
        cap = fl = net = 0.0
        for s in WIN:
            rs = [cls.simulate(C, P, P, STEPS[s], UPW[s], seed=zlib.crc32(("%s|%d" % (s, i)).encode())) for i in range(A.seeds)]
            cap += sum(x['capital'] for x in rs) / len(rs)
            fl += sum(x['fills'] for x in rs) / len(rs)
            net += sum(x['net'] for x in rs) / len(rs)
        rows['%.2f|%.2f' % (m, dm)] = dict(haz=m, dead=dm, capital_w=cap / n, fills_w=fl / n, net_w=net / n,
                                           net_per_usd=net / cap)
        print('haz x%.2f dead x%.2f capital/window %.4f (%.0f%% of actual) fills/window %.2f net/window %+.5f net/$ %+.2fc'
              % (m, dm, cap / n, 100 * cap / n / act_cap, fl / n, net / n, 100 * net / cap), flush=True)
    #: two targets, LIVE plan only: capital/window (relative error) and net/$ (in cents, scaled to a 1c unit)
    act_npu = act_net / act_cap
    score = lambda r: abs(r['capital_w'] / act_cap - 1) / 0.05 + abs(r['net_per_usd'] - act_npu) / 0.01
    best = min(rows, key=lambda k: score(rows[k]))
    print('chosen (capital within 5%% and net/$ within 1c weighted equally): haz x%.2f dead x%.2f'
          % (rows[best]['haz'], rows[best]['dead']))
    if A.json:
        json.dump(dict(actual=dict(capital_w=act_cap, fills_w=act_fills, net_w=act_net), rows=rows, chosen=best),
                  open(A.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
