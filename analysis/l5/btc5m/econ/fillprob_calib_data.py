"""Build the sanitized fill/cancel calibration set from the b2130c63 execution
diagnostics (exec/latency.csv, exec/resting.csv, exec/steps.csv). Output has
per-window sequence numbers only (no order ids, no account data)."""
import csv, os, sys
S = os.environ.get('ECON_DATA', '/tmp/claude-0/s/528723647497/scratchpad/') + 'exec/'
L = list(csv.DictReader(open(S + 'latency.csv')))
R = list(csv.DictReader(open(S + 'resting.csv')))
ST = list(csv.DictReader(open(S + 'steps.csv')))
f = lambda x: None if x in (None, '') else float(x)
steps = {}
for s in ST:
    if f(s['bid']) is None or f(s['ask']) is None: continue
    steps.setdefault(s['window'], []).append((float(s['t']), f(s['bid']), f(s['ask'])))
for v in steps.values(): v.sort()
out = []
seq = {}
for o in L:
    m = [r for r in R if r['window'] == o['window'] and r['side'] == o['side']
         and abs(float(r['our_px']) - float(o['px'])) < 1e-9]
    if not m: continue
    r0 = min(m, key=lambda r: float(r['t']))
    t = float(r0['t'])
    st = [x for x in steps.get(o['window'], []) if x[0] <= t + 1e-6]
    if not st: continue
    _, b, a = st[-1]
    prev = [x for x in steps[o['window']] if t - 30 <= x[0] <= t]
    own = lambda x: x[1] if o['side'] == 'UP' else round(1 - x[2], 4)
    ch = sum(1 for p, q in zip(prev, prev[1:]) if own(p) != own(q))
    span = max(prev[-1][0] - prev[0][0], 1.0) if len(prev) > 1 else 30.0
    rest = f(o['rest_s']); filled = o['state'] == 'FILLED'
    dur = f(o['create_to_fill_s']) if filled else rest
    if dur is None: continue
    seq[o['window']] = seq.get(o['window'], 0) + 1
    out.append(dict(window=o['window'], seq=seq[o['window']], side=o['side'],
                    ticks_behind=int(r0['ticks_behind']),
                    queue_ahead=f(r0['displayed_at_touch']),
                    spread_ticks=round((a - b) / 0.01), time_left_s=round(300 - t, 2),
                    touch_change_rate=round(ch / span, 4), duration_s=round(dur, 3),
                    filled=int(filled)))
w = csv.DictWriter(sys.stdout, list(out[0])); w.writeheader(); w.writerows(out)
