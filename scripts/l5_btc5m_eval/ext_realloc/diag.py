"""DIAGNOSTIC (not pre-registered): split XR into its withholding and its reallocation, under CAL, by split.
XRW = XR's withholding criterion, nothing reallocated. XR - XRW = the reallocation; XRW - SKIP = the extensions XR
kept. usage: python3 -I diag.py CONTROLLER_ROOT [--seeds 10]"""
import argparse, json, os, sys, zlib
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
for d in ('.', '../opening_plan', '../net_per_dollar'):
    sys.path.insert(0, os.path.join(HERE, d))
import calib, cls, ctl, xr  # noqa: E402
ap = argparse.ArgumentParser(); ap.add_argument('root'); ap.add_argument('--seeds', type=int, default=10)
A = ap.parse_args()
S = calib.splits(); T = json.load(open(os.path.join(HERE, 'calib_train.json')))
cls.POS_HAZ_MULT, cls.POS_DEAD_MULT = 1.5, 0.0
C = ctl.load(A.root); P = ctl.params(C, **ctl.TAKER_KW)
R = {}
for pol in ('CURRENT', 'SKIP', 'XRW', 'XR'):
    R[pol] = {}
    for s in S['WIN']:
        v = [0.0, 0.0]
        for i in range(A.seeds):
            r = cls.simulate(C, P, P, S['STEPS'][s], S['UPW'][s], seed=zlib.crc32(('%s|%d' % (s, i)).encode()),
                             policy=xr.Policy(pol, C.AV, T))
            v[0] += r['net'] / A.seeds; v[1] += r['capital'] / A.seeds
        R[pol][s] = v
for lab in ('TRAIN', 'TEST', 'LATEST'):
    ws = S[lab]
    row = {p: (sum(R[p][s][0] for s in ws) / len(ws), sum(R[p][s][1] for s in ws) / len(ws)) for p in R}
    print('%-6s n=%2d | ' % (lab, len(ws)) + ' | '.join('%s net/w %+.5f cap/w %.4f net/$ %+.2fc' % (
        p, n, c, 100 * n / c) for p, (n, c) in row.items()))
    print('        XR-XRW (reallocation) %+.5f | XRW-SKIP (extensions XR kept) %+.5f | SKIP-CURRENT %+.5f' % (
        row['XR'][0] - row['XRW'][0], row['XRW'][0] - row['SKIP'][0], row['SKIP'][0] - row['CURRENT'][0]))
