"""Replayed-window parity: the deployed parameters stepped through the CLS on all 122 live windows, on two
controller trees (base vs option tree with the option unset / 0 / out of range), comparing EVERY decision
(action, why, orders placed per step) and every outcome, seed by seed.
usage: python3 -I cls_parity.py BASE_ROOT NEW_ROOT [--seeds 5]"""
import argparse, json, os, sys, zlib, hashlib
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import cls, ctl, data  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('base')
ap.add_argument('new')
ap.add_argument('--seeds', type=int, default=5)
A = ap.parse_args()
FW, STEPS, WIN, UPW, SRC = data.load_all()


def run(root, **over):
    C = ctl.load(root)
    P = ctl.params(C, **over)
    h = hashlib.sha256()
    n = 0
    for s in WIN:
        for i in range(A.seeds):
            log = []
            r = cls.simulate(C, P, P, STEPS[s], UPW[s], seed=zlib.crc32(('%s|%d' % (s, i)).encode()), log=log)
            r.pop('open_px', None)
            h.update(json.dumps([s, i, log, r], sort_keys=True, default=str).encode())
            n += sum(1 for _ in log)
    return h.hexdigest(), n


base = run(A.base)
print('base tree %s: digest %s over %d decisions' % (A.base, base[0][:16], base[1]))
for lab, over in (('unset', {}), ('0', dict(straddle_open_offset_ticks=0)), ('7 (out of range)', dict(straddle_open_offset_ticks=7))):
    d = run(A.new, **over)
    print('option tree, offset %-17s digest %s over %d decisions: %s' % (lab, d[0][:16], d[1],
          'IDENTICAL' if d == base else 'DIFFERS'))
