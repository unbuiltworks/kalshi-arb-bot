"""Is the controller's own probability (p_up, from the BTC index vs the strike) a better fair value than the
market mid? Per window and time bucket, one observation (the last step in the bucket) to limit within-window
dependence: Brier score and log loss of p_up vs mid, and the P&L of a hypothetical 1-share taker buy of the side
p_up favours over the ask whenever |p_up - mid| exceeds a threshold, after the taker fee 0.095 p(1-p) and one
tick of slippage. Window-clustered bootstrap CI. usage: L5_OPENING_STUDY_DIR=... python3 p_model_vs_mid.py"""
import os, csv, gzip, collections, math, random
D = os.environ['L5_OPENING_STUDY_DIR']
f = lambda v: float(v) if v not in ('', None, 'None') else None
W = {r['id_slug']: r for r in csv.DictReader(open(D + '/windows.csv'))}
S = collections.defaultdict(list)
for r in csv.DictReader(gzip.open(D + '/steps.csv.gz', 'rt')):
    if r['why'] != 'SYNTHETIC_VENUE_FINAL' and f(r['p_up']) is not None and f(r['bid']) is not None and f(r['ask']) is not None:
        S[r['slug']].append(r)
obs = []
for slug, rows in S.items():
    up = 1.0 if W[slug]['out_up_won'] == 'True' else 0.0
    last = {}
    for r in sorted(rows, key=lambda r: f(r['t'])):
        last[min(int(f(r['t']) // 60), 4)] = r
    for b, r in last.items():
        bid, ask, p = f(r['bid']), f(r['ask']), min(max(f(r['p_up']), 1e-4), 1 - 1e-4)
        obs.append(dict(slug=slug, b=b, up=up, p=p, mid=(bid + ask) / 2, bid=bid, ask=ask))
def score(o, k):
    x = min(max(o[k], 1e-4), 1 - 1e-4)
    return (x - o['up']) ** 2, -(o['up'] * math.log(x) + (1 - o['up']) * math.log(1 - x))
print('observations %d in %d windows' % (len(obs), len({o['slug'] for o in obs})))
for b in range(5):
    v = [o for o in obs if o['b'] == b]
    if not v: continue
    bp = sum(score(o, 'p')[0] for o in v) / len(v); bm = sum(score(o, 'mid')[0] for o in v) / len(v)
    lp = sum(score(o, 'p')[1] for o in v) / len(v); lm = sum(score(o, 'mid')[1] for o in v) / len(v)
    print('minute %d n %3d | Brier p_up %.4f mid %.4f | log loss p_up %.4f mid %.4f' % (b, len(v), bp, bm, lp, lm))
def pnl(o, th):
    d = o['p'] - o['mid']
    if abs(d) < th: return None
    if d > 0:                                   # buy UP at ask + 1 tick
        a = min(o['ask'] + 0.01, 0.99); return o['up'] - a - 0.095 * a * (1 - a)
    a = min(1 - o['bid'] + 0.01, 0.99); return (1 - o['up']) - a - 0.095 * a * (1 - a)
for th in (0.03, 0.05, 0.10, 0.15):
    tr = [(o['slug'], pnl(o, th)) for o in obs if pnl(o, th) is not None]
    if len(tr) < 5: continue
    by = collections.defaultdict(list)
    for s, x in tr: by[s].append(x)
    ks = list(by); rng = random.Random(2); bs = []
    for _ in range(2000):
        z = [x for k in (rng.choice(ks) for _ in ks) for x in by[k]]
        bs.append(sum(z) / len(z))
    bs.sort()
    print('taker toward p_up when |p_up-mid| >= %.2f: trades %3d in %3d windows, mean %+.4f/share [%+.4f, %+.4f]'
          % (th, len(tr), len(ks), sum(x for _, x in tr) / len(tr), bs[50], bs[1949]))
