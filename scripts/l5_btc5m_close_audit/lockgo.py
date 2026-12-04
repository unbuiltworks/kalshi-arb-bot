"""Counterfactual: take the short-side taker LOCK (worst >= +margin) at the
first step it exists (fee coef 0.11, depth x0.75, $0.10 taker cap), then keep
all ACTUAL later fills (lock-and-continue) -- an upper bound on continuing,
since later fills were made under the old inventory. Also lock-and-stop.
Margin = min whole-position worst after, >= 0.01/contract of locked qty."""
import sys, json
sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
import l5_btc5m_opportunity_audit as A
from decimal import Decimal as D
logs, date, lo, hi = sys.argv[1].split(','), sys.argv[2], sys.argv[3], sys.argv[4]
steps, reps, settle = A.load(logs)
T = {'actual': D(0), 'lock_continue': D(0), 'lock_stop': D(0)}; n = 0; nl = 0; slip = D(0); rows = []
for mk, st in sorted(steps.items()):
    if not A.in_windows(mk, [(lo, hi)], date): continue
    se = settle.get(mk) or {}
    pnl = se.get('pnl') if se.get('pnl') is not None else se.get('mid_pnl')
    yes = se.get('yes')
    if yes is None: yes = A.infer_yes(st, pnl)
    if yes is None: continue
    inv = {'UP': [D(0), D(0)], 'DOWN': [D(0), D(0)]}; seen = set(); lock = None; snap = None
    for b in st:
        for f in b.get('fills') or []:
            s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            if (oid, str(q), str(p)) in seen or s not in inv: continue
            seen.add((oid, str(q), str(p))); inv[s][0] += q; inv[s][1] += q * p
        if lock: continue
        if float(b.get('t_in_window_s') or 0) > 270: continue
        if not (inv['UP'][0] or inv['DOWN'][0]) or b.get('bid') is None: continue
        dd = b.get('depth_at_decision') or {}
        book = {'bid': A._d(b.get('bid')), 'ask': A._d(b.get('ask')), 'bid_shares': A._d(dd.get('bid_shares')), 'ask_shares': A._d(dd.get('ask_shares'))}
        r = A.best_lock(inv, book, D('0.11'), A._d((b.get('entry') or {}).get('room_usd')))
        if r.get('short') and 'worst_after' in r and D(r['qty']) > 0 and D(r['worst_before']) < 0 \
           and D(r['worst_after']) >= D('0.01') * D(r['qty']):
            lock = r; snap = {s: [v[0], v[1]] for s, v in inv.items()}
            hv = 'DOWN' if r['short']=='UP' else 'UP'; lock['marg_pair'] = str(round(inv[hv][1]/inv[hv][0] + D(r['ask'])*(1+D('0.11')*(1-D(r['ask']))),4)) if inv[hv][0] else None; lock['t']=b['t_in_window_s']
    def settle_of(iv):
        pu, pd = A.payoffs(iv); return pu if yes == 1 else pd
    act = settle_of(inv); T['actual'] += act; n += 1
    if lock:
        k = D(lock['ask']) * (1 + D('0.11') * (1 - D(lock['ask'])))
        q = D(lock['qty'])
        i2 = {s: [v[0], v[1]] for s, v in inv.items()}; i2[lock['short']][0] += q; i2[lock['short']][1] += q * k
        s2 = {s: [v[0], v[1]] for s, v in snap.items()}; s2[lock['short']][0] += q; s2[lock['short']][1] += q * k
        T['lock_continue'] += settle_of(i2); T['lock_stop'] += settle_of(s2); nl += 1
        val = yes if lock['short'] == 'UP' else 1 - yes
        a1 = D(lock['ask']) + D('0.01'); k1 = a1 * (1 + D('0.11') * (1 - a1))
        slip += q * (val - k1)
        rows.append((mk[-5:], lock['t'], lock['marg_pair'], lock['short'], lock['ask'], str(q), lock['worst_before'], lock['worst_after'], float(round(q*(val-k),4))))
    else:
        T['lock_continue'] += act; T['lock_stop'] += act
print(f'{lo}-{hi} windows {n} locks {nl} slip1tick {float(round(slip,4))}', {k: float(round(v, 4)) for k, v in T.items()})

for r in rows: print('  ', r)
