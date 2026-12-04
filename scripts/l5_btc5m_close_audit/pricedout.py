"""For held, imbalanced steps: light side's market bid vs the 0.96 pair ceiling
(0.96 - heavy avg cost). priced_out = ceiling < market bid (a maker quote at
the ceiling sits behind the book and cannot fill unless price falls to it).
Also: light ask <= ceiling (taker completion inside the pair cap) and the
0.90 taker cap. Seconds are step-weighted (dt to next step, capped 10s)."""
import sys, collections
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
import l5_btc5m_opportunity_audit as A
from decimal import Decimal as D
from datetime import datetime
logs, date, lo, hi = sys.argv[1].split(','), sys.argv[2], sys.argv[3], sys.argv[4]
steps, reps, settle = A.load(logs)
T = collections.Counter(); gaps = []
for mk, st in sorted(steps.items()):
    if not A.in_windows(mk, [(lo, hi)], date): continue
    inv = {'UP': [D(0), D(0)], 'DOWN': [D(0), D(0)]}; seen = set()
    for i, b in enumerate(st):
        for f in b.get('fills') or []:
            s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            if (oid, str(q), str(p)) in seen or s not in inv: continue
            seen.add((oid, str(q), str(p))); inv[s][0] += q; inv[s][1] += q * p
        if i + 1 < len(st):
            dt = min(10.0, datetime.fromisoformat(st[i+1]['utc']).timestamp() - datetime.fromisoformat(b['utc']).timestamp())
        else: dt = 1.0
        bid, ask = A._d(b.get('bid')), A._d(b.get('ask'))
        if bid is None or ask is None or inv['UP'][0] == inv['DOWN'][0]: continue
        h = 'UP' if inv['UP'][0] > inv['DOWN'][0] else 'DOWN'; l = 'DOWN' if h == 'UP' else 'UP'
        havg = inv[h][1] / inv[h][0]
        lbid = bid if l == 'UP' else 1 - ask
        lask = ask if l == 'UP' else 1 - bid
        ceil96 = D('0.96') - havg
        T['imbalanced_s'] += dt
        if ceil96 < lbid: T['light_maker_priced_out_s'] += dt; gaps.append(lbid - ceil96)
        if lask <= ceil96: T['light_ask_inside_0.96_s'] += dt
        if lask + havg <= D('0.90'): T['light_ask_inside_taker_0.90_s'] += dt
        if lask + havg < 1: T['light_ask_pair_below_1_s'] += dt
print(f'{lo}-{hi}', {k: round(v) for k, v in T.items()}, 'median_gap', sorted(gaps)[len(gaps)//2] if gaps else None)
