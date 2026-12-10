"""Fit src/l5_btc5m_fill_prob.py on fillprob_calib.csv; leave-one-window-out
check of P(fill within 30 s) against the constant-rate baseline and a
COMPETITIVE/PASSIVE-only model. Run from the repo root."""
import csv, math, sys, statistics as st
sys.path.insert(0, '.')
from src import l5_btc5m_fill_prob as FP
R = list(csv.DictReader(open('analysis/l5/btc5m/econ/fillprob_calib.csv')))
H = 30.0
print('n', len(R), 'fills', sum(int(r['filled']) for r in R))
print('full fit', FP.fit(R))
def lab(r):   # observed outcome at H; None if censored before H without a fill
    d = float(r['duration_s'])
    if int(r['filled']) and d <= H: return 1
    if d >= H or float(r['time_left_s']) <= d + 0.5: return 0
    return None
def pred(c, r):
    return FP.p_fill(horizon_s=H, ticks_behind=int(r['ticks_behind']), queue_ahead=r['queue_ahead'],
                     spread_ticks=r['spread_ticks'], time_left_s=r['time_left_s'],
                     touch_change_rate=r['touch_change_rate'], coefs=c)
wins = sorted({r['window'] for r in R}); P = {'model': [], 'const': [], 'class': []}
for w in wins:
    tr = [r for r in R if r['window'] != w]; te = [r for r in R if r['window'] == w]
    c = FP.fit(tr)
    lam = sum(int(r['filled']) for r in tr) / sum(float(r['duration_s']) for r in tr)
    rate = {}
    for k in (0, 1):
        z = [r for r in tr if (int(r['ticks_behind']) > 0) == k]
        rate[k] = sum(int(r['filled']) for r in z) / max(sum(float(r['duration_s']) for r in z), 1)
    for r in te:
        y = lab(r)
        if y is None: continue
        P['model'].append((pred(c, r), y)); P['const'].append((1 - math.exp(-lam * H), y))
        P['class'].append((1 - math.exp(-rate[int(r['ticks_behind']) > 0] * H), y))
for k, v in P.items():
    print('LOWO %-6s n=%d brier %.4f mean_p %.3f obs %.3f' % (k, len(v), st.mean((p - y) ** 2 for p, y in v), st.mean(p for p, _ in v), st.mean(y for _, y in v)))
for cls in ('COMPETITIVE', 'PASSIVE'):
    z = [r for r in R if FP.classify(int(r['ticks_behind'])) == cls]
    lam = sum(int(r['filled']) for r in z) / sum(float(r['duration_s']) for r in z)
    print('%s n=%d fills=%d exposure %.0fs rate/s %.4f P30 %.3f' % (cls, len(z), sum(int(r['filled']) for r in z), sum(float(r['duration_s']) for r in z), lam, 1 - math.exp(-30 * lam)))
q = [r for r in R if int(r['filled'])]
print('fills <1s after insert: %d of %d' % (sum(float(r['duration_s']) < 1 for r in q), len(q)))
