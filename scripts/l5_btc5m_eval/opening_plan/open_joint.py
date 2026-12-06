"""Opening-phase JOINT fill table from actual attempts: while flat, at each STEP after the opening legs were
placed, the per-side book state of the live opening orders (CLEARED / TOUCH / BEHIND) and which sides'
fills that STEP reported (none / one / both). Used to give the simulator a joint (not independent)
opening-fill draw. usage: python3 -I open_joint.py [--json out.json]"""
import collections, json, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import data, fillcal  # noqa: E402
f = data.f


def main():
    FW, STEPS, WIN, UPW, SRC = data.load_all()
    T = collections.defaultdict(collections.Counter)
    for slug in WIN:
        rows = STEPS[slug]
        live = {}
        for k, r in enumerate(rows):
            fl = json.loads(r['fills'] or '[]')
            if k > 0 and live:
                st = {}
                for oid, (side, px) in live.items():
                    ob = fillcal.own(r, side)
                    if ob is None:
                        continue
                    b, a = ob
                    s = 'C' if (b < px - 1e-9 or a <= px + 1e-9) else ('T' if abs(b - px) < 1e-9 else 'B')
                    st[side] = min(st.get(side, 'Z'), s)   # C < T < B: the most fill-prone live order per side
                if len(st) == 2:
                    got = {s for s, q, p, oid in fl if oid in live}
                    key = st['UP'] + st['DOWN']
                    key = ''.join(sorted(key))
                    T[key]['n'] += 1
                    T[key]['%d' % len(got)] += 1
            if fl:
                break
            for c in json.loads(r['cancelled'] or '[]'):
                live.pop(c[-1] if isinstance(c, list) else c, None)
            for x in json.loads(r['placed'] or '[]'):
                if len(x) >= 4:
                    live[x[3]] = (x[0], float(x[1]))
    out = {}
    for k in sorted(T):
        c = T[k]
        n = c['n']
        out[k] = {m: c[m] / n for m in ('0', '1', '2')}
        out[k]['n'] = n
        print('both-side state %-3s steps %4d | no fill %.3f | one side %.3f | both sides %.3f' % (
            k, n, c['0'] / n, c['1'] / n, c['2'] / n))
    if len(sys.argv) > 2:
        json.dump(out, open(sys.argv[2], 'w'), indent=1)


if __name__ == '__main__':
    main()
