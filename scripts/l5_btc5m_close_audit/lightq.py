"""Counterfactual light-side maker quote while imbalanced and the 0.96-ceiling
quote is priced out: a bid at the light side's CURRENT best bid for
min(gap, unmatched-$0.10-room) shares, filled only if a LATER step's light
ASK trades at or below it within 30 s (price came through our level: a
conservative, queue-free fill model; a rising light side never fills it).
Settled at the actual winner. Hypothetical fills reduce the gap for later
steps. Labelled COUNTERFACTUAL on recorded books, not a policy result."""
import sys, collections
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
import l5_btc5m_opportunity_audit as A
from decimal import Decimal as D
from datetime import datetime
logs, date, lo, hi = sys.argv[1].split(','), sys.argv[2], sys.argv[3], sys.argv[4]
steps, reps, settle = A.load(logs)
def ts(u): return datetime.fromisoformat(u).timestamp()
tot = collections.Counter(); per = []
for mk, st in sorted(steps.items()):
    if not A.in_windows(mk, [(lo, hi)], date): continue
    se = settle.get(mk) or {}
    pnl = se.get('pnl') if se.get('pnl') is not None else se.get('mid_pnl')
    yes = se.get('yes')
    if yes is None: yes = A.infer_yes(st, pnl)
    if yes is None or pnl is None: continue
    inv = {'UP': [D(0), D(0)], 'DOWN': [D(0), D(0)]}; seen = set()
    extra = {'UP': [D(0), D(0)], 'DOWN': [D(0), D(0)]}
    pending = None  # (side, px, qty, t_expire)
    for i, b in enumerate(st):
        t = ts(b['utc'])
        for f in b.get('fills') or []:
            s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            if (oid, str(q), str(p)) in seen or s not in inv: continue
            seen.add((oid, str(q), str(p))); inv[s][0] += q; inv[s][1] += q * p
        bid, ask = A._d(b.get('bid')), A._d(b.get('ask'))
        if bid is None or ask is None: continue
        if float(b.get('t_in_window_s') or 0) > 270: break
        if pending:
            s, px, q, te = pending
            lask = ask if s == 'UP' else 1 - bid
            if t > te: pending = None
            elif lask <= px:
                extra[s][0] += q; extra[s][1] += q * px; pending = None
        tot_inv = {s: [inv[s][0] + extra[s][0], inv[s][1] + extra[s][1]] for s in inv}
        if pending or tot_inv['UP'][0] == tot_inv['DOWN'][0]: continue
        h = 'UP' if tot_inv['UP'][0] > tot_inv['DOWN'][0] else 'DOWN'; l = 'DOWN' if h == 'UP' else 'UP'
        havg = inv[h][1] / inv[h][0] if inv[h][0] else D(0)
        lbid = bid if l == 'UP' else 1 - ask
        if D('0.96') - havg >= lbid or not (D('0.02') <= lbid <= D('0.98')): continue
        gap = tot_inv[h][0] - tot_inv[l][0]
        q = A.floor_q(min(gap, D('0.10') / lbid))
        if q > 0: pending = (l, lbid, q, t + 30)
    pu, pd = A.payoffs(inv); a = pu if yes == 1 else pd
    both = {s: [inv[s][0] + extra[s][0], inv[s][1] + extra[s][1]] for s in inv}
    pu, pd = A.payoffs(both); c = pu if yes == 1 else pd
    tot['actual'] += a; tot['cf'] += c; tot['extra_qty'] += extra['UP'][0] + extra['DOWN'][0]
    per.append((mk[-5:], float(round(a, 4)), float(round(c, 4))))
print(f'{lo}-{hi}', {k: float(round(v, 4)) for k, v in tot.items()})
print('  ', per)
