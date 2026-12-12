"""Deliverable 1: opportunity frequency (SIMULATED, touch-through, qshare, latency)."""
import pickle, sys, json, statistics
from collections import defaultdict
W = pickle.load(open(sys.argv[1], 'rb'))
LAT, QS, Q0 = int(sys.argv[2]) if len(sys.argv) > 2 else 2, 0.5, 10.0
TH = [0.90, 0.80, 0.70, 0.60]
keys = sorted(W)
rows = []
for i, k in enumerate(keys):
    tr = W[k]['trades']; win = W[k]['win']
    for to in (5, 30, 60, 120):
        s = 'U' if i % 2 == 0 else 'D'
        before = [x for x in tr if x[0] < to and x[1] == s]
        if not before: continue
        p0 = before[-1][2]
        # open fill: through prints from to+LAT within 60 s
        got, tf = 0.0, None
        for t, tok, px, sz, _ in tr:
            if t < to + LAT or t > to + 60 or tok != s: continue
            if px <= p0 - 0.01 + 1e-9:
                got += QS * sz
                if got >= Q0: tf = t; break
        if tf is None:
            rows.append(dict(i=i, to=to, p0=p0, open=False)); continue
        opp = [(t, px, sz) for t, tok, px, sz, _ in tr if tok != s and t >= tf + LAT]
        r = dict(i=i, to=to, p0=p0, open=True, won=(s == win))
        for X in TH:
            b = round(X - p0, 2)
            if b < 0.01:
                r[X] = None; continue
            acc, tc = 0.0, None
            for t, px, sz in opp:
                if px <= b - 0.01 + 1e-9:
                    acc += QS * sz
                    if acc >= Q0: tc = t; break
            r[X] = tc
            r['part%s' % X] = acc > 0
        rows.append(r)
json.dump(rows, open(sys.argv[3], 'w'))
def tab(rows, label):
    print('\n###', label)
    print('| group | n opened | ' + ' | '.join('<%.2f full (partial)' % X for X in TH) + ' | P(open side lost) unmatched@<0.90 | mean unmatched loss $/window (q0=10) |')
    print('|---|---|' + '---|' * (len(TH) + 2))
    return
def summarize(sel, name):
    op = [r for r in sel if r['open']]
    if not op: return None
    cells = []
    for X in TH:
        el = [r for r in op if r.get(X, 'na') != 'na' and (X - r['p0']) >= 0.01]
        f = sum(1 for r in el if r.get(X) is not None); pp = sum(1 for r in el if r.get('part%s' % X))
        cells.append('%.3f (%.3f) n=%d' % (f / len(op), pp / len(op), len(el)))
    un = [r for r in op if r.get(0.90) is None]
    lost = [r for r in un if not r['won']]
    loss = sum(r['p0'] * Q0 for r in lost) - sum((1 - r['p0']) * Q0 for r in un if r['won'])
    return '| %s | %d of %d | %s | %d/%d | %.3f |' % (name, len(op), len(sel), ' | '.join(cells), len(lost), len(un), -loss / max(1, len(un)))
print('Opportunity frequency, lat=%ds, qshare=%.1f, q0=%d shares, alt side (no skill). Fraction of OPENED windows where a full q0 complement fills at combined < X; partial in ().' % (LAT, QS, Q0))
print('| group | opened/attempted | <0.90 | <0.80 | <0.70 | <0.60 | unmatched@0.90: open side lost/n | net of unmatched open lots, $/unmatched window |')
print('|---|---|---|---|---|---|---|---|')
for to in (5, 30, 60, 120):
    print(summarize([r for r in rows if r['to'] == to], 'open t=%ds' % to))
for lo, hi in ((0, .3), (.3, .45), (.45, .55), (.55, .7), (.7, 1.01)):
    print(summarize([r for r in rows if r['to'] == 5 and lo <= r['p0'] < hi], 't=5, p0 [%.2f,%.2f)' % (lo, hi)))
n = len(keys); cut = int(n * 0.6)
print(summarize([r for r in rows if r['to'] == 5 and r['i'] < cut], 't=5 train (first 60%)'))
print(summarize([r for r in rows if r['to'] == 5 and r['i'] >= cut], 't=5 held-out (last 40%)'))
# time remaining at first qualifying complement
print('\nTime remaining (s) at full complement fill, open t=5:')
for X in TH:
    v = [300 - r[X] for r in rows if r['to'] == 5 and r['open'] and r.get(X) is not None]
    if v:
        v.sort(); print('  <%.2f: n=%d, p25 %d, median %d, p75 %d' % (X, len(v), v[len(v)//4], v[len(v)//2], v[3*len(v)//4]))
