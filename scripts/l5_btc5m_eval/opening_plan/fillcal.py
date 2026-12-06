"""Fill-model calibration from ACTUAL order attempts (121 current-build windows, every placed order).

For each placed maker order and each later STEP while it can still fill (until its fill is reported, or one
STEP after its cancel), the STEP's book is classified from the order's own side:
  CLEARED   own bid < our price or own ask <= our price: our level is gone from a book that displays us
  TOUCH     own bid == our price (we are in the queue at the touch)
  BEHINDn   own bid is n ticks above our price
and we record whether the order's (first) fill was reported at that STEP. The simulator fills CLEARED with
certainty and TOUCH with the measured per-STEP hazard; BEHIND never fills. This table says how good that is.
usage: python3 -I fillcal.py [--json out.json]
"""
import collections, json, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import data  # noqa: E402
f = data.f


def own(r, side):
    b, a = f(r['bid']), f(r['ask'])
    if b is None or a is None:
        return None
    return (b, a) if side == 'UP' else (round(1 - a, 4), round(1 - b, 4))


def main():
    FW, STEPS, WIN, UPW = data.load()
    C = collections.Counter()
    life = collections.Counter()
    by_open = collections.Counter()
    for slug in WIN:
        rows = STEPS[slug]
        fill_step = {}
        for k, r in enumerate(rows):
            for s, q, p, oid in json.loads(r['fills'] or '[]'):
                fill_step.setdefault(oid, k)
        cancel_step = {}
        for k, r in enumerate(rows):
            for c in json.loads(r['cancelled'] or '[]'):
                cancel_step.setdefault(c[-1] if isinstance(c, list) else c, k)
        first_fill = min(fill_step.values()) if fill_step else None
        for k, r in enumerate(rows):
            for x in json.loads(r['placed'] or '[]'):
                if len(x) < 4:
                    continue
                side, px, oid = x[0], float(x[1]), x[3]
                flat = first_fill is None or k < first_fill
                end = min(fill_step.get(oid, 10 ** 9), cancel_step.get(oid, 10 ** 9) + 1, len(rows) - 1)
                filled = oid in fill_step
                life['orders'] += 1
                life['filled'] += filled
                if flat:
                    by_open['orders'] += 1
                    by_open['filled'] += filled
                for j in range(k + 1, end + 1):
                    ob = own(rows[j], side)
                    if ob is None:
                        C[('NOBOOK', fill_step.get(oid) == j)] += 1
                        continue
                    b, a = ob
                    st = 'CLEARED' if (b < px - 1e-9 or a <= px + 1e-9) else ('TOUCH' if abs(b - px) < 1e-9 else
                          ('BEHIND1' if b - px < 0.015 else ('BEHIND2_4' if b - px < 0.045 else 'BEHIND5+')))
                    C[(st, fill_step.get(oid) == j)] += 1
                if filled and fill_step[oid] <= k:
                    C[('SAME_STEP_REPORT', True)] += 1
    out = {}
    print('orders %d, filled %d (%.1f%%); opening-phase orders %d filled %d (%.1f%%)' % (
        life['orders'], life['filled'], 100 * life['filled'] / life['orders'], by_open['orders'], by_open['filled'],
        100 * by_open['filled'] / max(1, by_open['orders'])))
    for st in ('CLEARED', 'TOUCH', 'BEHIND1', 'BEHIND2_4', 'BEHIND5+', 'NOBOOK'):
        n1, n0 = C[(st, True)], C[(st, False)]
        h = n1 / (n1 + n0) if n1 + n0 else 0
        out[st] = dict(fill=n1, nofill=n0, hazard=h)
        print('  %-8s steps %5d  fill reported %4d  per-STEP hazard %.3f' % (st, n1 + n0, n1, h))
    print('  fills reported on the placing STEP itself (not modelled): %d' % C[('SAME_STEP_REPORT', True)])
    if len(sys.argv) > 2 and sys.argv[1] == '--json':
        json.dump(out, open(sys.argv[2], 'w'), indent=1)


if __name__ == '__main__':
    main()
