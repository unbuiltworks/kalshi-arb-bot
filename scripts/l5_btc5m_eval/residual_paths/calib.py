"""Calibration of the side mid at fixed times: (a) every window's UP side (is the market calibrated?);
(b) our HEAVY side when the guard + lock-and-grow replay is unbalanced at that time (does our residual
side win less often than its price says, using only what was known then?).
usage: L5_OPENING_STUDY_DIR=... python3 calib.py fills131.pkl [CURRENT|ALL]"""
import os, sys, csv, gzip, collections, statistics as st, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sel = sys.argv[2] if len(sys.argv) > 2 else 'CURRENT'; sys.argv = sys.argv[:2]
os.environ.setdefault('SEEDS', '1')
import evaluate as E, replay as R, complete_cf as C
rule = E.RULES['no_avg_down_rx']
for T in (60, 120, 180, 240):
    a, b = [], []
    for slug, fl in sorted(E.W.items()):
        if sel == 'CURRENT' and E.split(slug) == 'EARLY': continue
        up = E.UPW[slug]
        st_ = [r for r in C.STEPS.get(slug, []) if C.f(r['t']) <= T]
        if not st_: continue
        r = st_[-1]; m = C.mid(r, 'UP')
        a.append((m, up))
        R.run(fl, rule=rule, lock_m=0.01); inv = C.inv_at(fl, T)
        e = inv['UP'][0] - inv['DOWN'][0]
        if abs(e) >= 0.01:
            h = 'UP' if e > 0 else 'DOWN'
            b.append((C.mid(r, h), (h == 'UP') == up, abs(e), inv[h][1] / inv[h][0]))
    def z(v):
        n = len(v); pm = st.mean(x[0] for x in v); w = st.mean(x[1] for x in v)
        sd = math.sqrt(sum(x[0] * (1 - x[0]) for x in v)) / n
        return n, pm, w, (w - pm) / sd if sd else 0
    print('t=%3ds  all windows UP: n %3d mid %.3f won %.3f (z %+.2f) | our heavy side: n %3d mid %.3f won %.3f (z %+.2f) avg cost %.3f excess %.2f'
          % ((T,) + z(a) + z(b) + (st.mean(x[3] for x in b), sum(x[2] for x in b))))
