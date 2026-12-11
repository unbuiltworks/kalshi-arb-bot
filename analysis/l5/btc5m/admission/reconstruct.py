"""Admission reconstruction over saved L5_BTC5M_STEP dumps (offline, read-only, MODELED).
Usage: python3 -I reconstruct.py <repo_root> <dump files...>
Accepts Railway {deploy:[{message}]} JSON dumps or raw log text. Dedups by (proc,step_seq,market).
For every dynamic-accumulation PLACE proposal it reconstructs: (a) Win-Win admission at p_up +/- band
(offline recompute of src/l5_winwin_decide.decide), (b) market-mid valuation less FILL_EV delta,
executable state (maker px vs same-side bid/ask), whether an order at <= px was later filled in-window
(fill-conditioned), and the window outcome (last p_up with t>=280s and |p-.5|>=.4; else unknown).
Policies compared on proposals with known outcome, 1-contract unit, settle-at-outcome, NOT a fill model:
  A current admission; B mid-valuation (value>px); C unified marginal (B and the add's marginal EV at
  mid-delta >0, ignoring secured-floor); R random thinning risk-matched to A's count; ALL accept-all.
Offline replay has not shown parity with live; these are evidence, not realized P&L. With <10 settled
windows the window bootstrap is not meaningful. Feed new dumps as extra file arguments."""
import json, sys, random, collections
from decimal import Decimal as D
root = sys.argv[1]; sys.path.insert(0, root)
from src import l5_winwin_decide as WW
from src import l5_btc5m_fill_ev as FE

def lines(paths):
    for f in paths:
        s = open(f, errors='ignore').read()
        try:
            d = json.loads(s); L = d.get('deploy') if isinstance(d, dict) else None
            if L:
                for x in L: yield x.get('message', '')
                continue
        except Exception: pass
        yield from s.splitlines()

rows, seen = [], set(); pay_vec = {}; settled = {}
for m in lines(sys.argv[2:]):
    for tag in ('L5_BTC5M_SESSION_REPORT', 'L5_BTC5M_MIDWINDOW_SETTLEMENT'):
        i = m.find(tag)
        if i < 0: continue
        try: e = json.loads(m[m.index('{', i):])
        except Exception: continue
        if tag.endswith('REPORT'):
            bs = e.get('by_strategy') or {}
            if bs: pay_vec[e['market']] = (sum(D(v['payoff_if_up_usd']) for v in bs.values()), sum(D(v['payoff_if_down_usd']) for v in bs.values()))
        for st in (e.get('settlement') or {}).get('settled') or []:
            if st.get('settlement_pnl') is not None: settled[st['market']] = D(st['settlement_pnl'])
    i = m.find('L5_BTC5M_STEP')
    if i < 0: continue
    try: j = json.loads(m[m.index('{', i):])
    except Exception: continue
    k = (j.get('proc'), j.get('step_seq'), j.get('market'))
    if k in seen: continue
    seen.add(k); rows.append(j)
by = collections.defaultdict(list)
for j in rows: by[j['market']].append(j)
outcome = {}
for mk, js in by.items():
    js.sort(key=lambda j: j.get('utc') or '')
    late = [j for j in js if j.get('p_up') is not None and (j.get('t_in_window_s') or 0) >= 280]
    if late and abs(late[-1]['p_up'] - .5) >= .4: outcome[mk] = 'UP' if late[-1]['p_up'] > .5 else 'DOWN'
for mk, pnl in settled.items():   # venue settlement P&L vs the window's two-state payoff vector
    if mk in pay_vec and pay_vec[mk][0] != pay_vec[mk][1]:
        u, d = pay_vec[mk]
        if abs(pnl-u) < D('0.002') and abs(pnl-d) >= D('0.002'): outcome[mk] = 'UP'
        elif abs(pnl-d) < D('0.002') and abs(pnl-u) >= D('0.002'): outcome[mk] = 'DOWN'
fills = collections.defaultdict(list)   # market -> [(utc, side, px)]
for j in rows:
    for f in j.get('fills') or []: fills[j['market']].append((j['utc'], f[0], D(f[2])))
band = D('0.02'); recs = []
for j in rows:
    a = j.get('accumulation_eval') or {}
    if a.get('action') != 'PLACE' or j.get('p_up') is None or not j.get('bid') or 'ledger' not in a: continue
    side, px, q = a['side'], D(a['price']), D(a['qty'])
    h = a['ledger']['held']; hu, hd = D(h['UP']), D(h['DOWN']); fc = D(a['ledger']['filled_cost_usd'])
    inv = {'YES': (hu, fc*hu/(hu+hd) if hu+hd else D(0)), 'NO': (hd, fc*hd/(hu+hd) if hu+hd else D(0))}
    role = 'complete' if (hd > hu if side == 'UP' else hu > hd) else ('open' if (hu if side == 'UP' else hd) == 0 else 'extend')
    p = D(str(j['p_up'])); lo, hi = max(D('.01'), p-band), min(D('.99'), p+band)
    sm = {'UP': 'YES', 'DOWN': 'NO'}
    kw = dict(semantics='binary', inventory=inv, outstanding=[], tick='0.01', min_qty='0.01', qty_step='0.01', px_min='0.01')
    r = WW.decide(candidates=[{'side': sm[side], 'px': px, 'qty': q, 'role': role}], fair_yes_lo=lo, fair_yes_hi=hi, **kw)
    why = r['decisions'][0].get('why')
    # same proposal, floor-agnostic: is the secured-floor term the binding one?
    r2 = WW.decide(candidates=[{'side': sm[side], 'px': px, 'qty': q, 'role': role}], fair_yes_lo=lo, fair_yes_hi=hi,
                   cfg={'keep_secured_floor': False}, **kw)
    bid, ask = D(j['bid']), D(j['ask']); mid_up = (bid+ask)/2
    own_bid = bid if side == 'UP' else 1-ask; own_ask = ask if side == 'UP' else 1-bid
    cls = 'PASSIVE' if px < own_bid else 'COMPETITIVE'
    vmid = (mid_up if side == 'UP' else 1-mid_up) - D(str(FE.DELTA[cls]))
    pmod = p if side == 'UP' else 1-p
    later = [f for f in fills[j['market']] if f[0] > j['utc'] and f[1] == side and f[2] <= px]
    recs.append(dict(mk=j['market'], utc=j['utc'], side=side, role=role, px=px, q=q, A=bool(r['kept']), why=why,
                     floor_only=bool(r2['kept']) and not r['kept'], p_model=pmod, v_mid=vmid, own_bid=own_bid,
                     own_ask=own_ask, cls=cls, filled_later=bool(later), out=outcome.get(j['market'])))
print('steps', len(rows), 'markets', len(by), 'outcomes', len(outcome), 'proposals', len(recs))
C = collections.Counter((r['role'], r['A'], r['why']) for r in recs); [print(' ', v, k) for k, v in C.most_common()]
print('rejections where ONLY the secured-floor term binds (unrelated-position veto):', sum(r['floor_only'] for r in recs))
print('executable class:', collections.Counter(r['cls'] for r in recs), ' later same-side fill at<=px:', sum(r['filled_later'] for r in recs))
K = [r for r in recs if r['out']]
def pay(r): return (1 if r['out'] == r['side'] else 0) - float(r['px'])
def bri(key): return sum((float(r[key]) - (r['out'] == r['side']))**2 for r in K)/max(1, len(K))
print('known-outcome proposals', len(K), 'windows', len({r['mk'] for r in K}))
print('Brier p_model %.4f  v_mid(+delta back) %.4f  px %.4f' % (bri('p_model'), sum((float(r['v_mid'])-(r['out']==r['side']))**2 for r in K)/max(1,len(K)), bri('px')))
pol = {'A_current': lambda r: r['A'], 'B_mid': lambda r: r['v_mid'] > r['px'],
       'C_unified': lambda r: r['v_mid'] > r['px'] and r['role'] != 'complete' or r['A'], 'ALL': lambda r: True,
       'A_filled_only': lambda r: r['A'] and r['filled_later'], 'ALL_filled_only': lambda r: r['filled_later']}
nA = sum(r['A'] for r in K); rnd = random.Random(7)
print('%-16s %5s %9s %9s %6s' % ('policy', 'n', 'sum$/ct', 'mean', 'wins'))
for nm, f in pol.items():
    S = [pay(r) for r in K if f(r)]
    print('%-16s %5d %9.3f %9.4f %6d' % (nm, len(S), sum(S), sum(S)/max(1, len(S)), sum(x > 0 for x in S)))
sims = [sum(pay(r) for r in rnd.sample(K, nA)) for _ in range(2000)] if nA and nA <= len(K) else []
if sims: sims.sort(); print('R_random(n=%d) median %.3f  5-95%% [%.3f, %.3f]' % (nA, sims[1000], sims[100], sims[1900]))
# window-clustered bootstrap of B_mid minus A_current (outcomes are shared within a window)
W = collections.defaultdict(list)
for r in K: W[r['mk']].append(r)
ws = list(W); bs = []
for _ in range(2000):
    s = [rnd.choice(ws) for _ in ws]
    bs.append(sum(pay(r)*(pol['B_mid'](r)-pol['A_current'](r)) for w in s for r in W[w]))
bs.sort(); print('B-A window-bootstrap: median %.3f 5-95%% [%.3f, %.3f]' % (bs[1000], bs[100], bs[1900]))

# ---------------- fill-conditioned toxicity (actual own fills only; matured horizons only) ----------------
# adverse markout (buy) = fill px - same-side mid at t+h (positive = adverse). mid-to-mid = mid(t+h) - mid(at fill
# step). settlement contribution = outcome payoff - mid(t+h). Role from the last prior ledger: 'complete' if the
# fill side was the light side (locked complementary payout; NOT markout-deducted), else 'directional'.
import datetime as _dt
def _t(s): return _dt.datetime.fromisoformat(s)
print('\n== own fills: markouts by role (matured only) ==')
HZ = (10, 30, 60); M = collections.defaultdict(list); Sx = collections.defaultdict(list); seenf = set()
for mk, js in by.items():
    js = sorted(js, key=lambda j: j['utc']); held = {'UP': D(0), 'DOWN': D(0)}
    for i, j in enumerate(js):
        L = (j.get('accumulation_eval') or {}).get('ledger') or {}
        for f in j.get('fills') or []:
            if f[3] in seenf or not j.get('bid'): continue
            seenf.add(f[3]); side, px = f[0], D(f[2]); oth = 'DOWN' if side == 'UP' else 'UP'
            role = 'complete' if held[oth] > held[side] else 'directional'
            m0 = (D(j['bid'])+D(j['ask']))/2; m0 = m0 if side == 'UP' else 1-m0
            t0 = _t(j['utc']); late = (float(j.get('t_in_window_s') or 0) >= 150)
            for h in HZ:
                fut = [k for k in js[i+1:] if k.get('bid') and (_t(k['utc'])-t0).total_seconds() >= h]
                if not fut: continue          # not matured in-window: excluded
                mm = (D(fut[0]['bid'])+D(fut[0]['ask']))/2; mm = mm if side == 'UP' else 1-mm
                M[(role, h)].append((float(px-mm), float(mm-m0)))
                M[(role+(':late' if late else ':early'), h)].append((float(px-mm), float(mm-m0)))
            if outcome.get(mk): Sx[role].append(((outcome[mk] == side) - float(px), role))
        h2 = L.get('held')
        if h2: held = {'UP': D(h2['UP']), 'DOWN': D(h2['DOWN'])}
def _ci(xs):
    n = len(xs); m = sum(xs)/n; sd = (sum((x-m)**2 for x in xs)/max(1, n-1))**.5
    return m, 1.96*sd/n**.5
print('%-22s %4s %3s %18s %18s' % ('role', 'h_s', 'n', 'adv_markout(+-95)', 'mid_to_mid'))
for (r, h), v in sorted(M.items()):
    if len(v) < 3: continue
    a, ca = _ci([x[0] for x in v]); b, cb = _ci([x[1] for x in v])
    print('%-22s %4d %3d %8.4f +-%7.4f %8.4f +-%7.4f' % (r, h, len(v), a, ca, b, cb))
for r, v in Sx.items():
    xs = [x[0] for x in v]; m, c = _ci(xs) if len(xs) > 1 else (xs[0], float('nan'))
    print('settled payoff-px per ct, own fills, %-11s n=%d mean %.4f +-%.4f (shrink to 0 by n/(n+20): %.4f)' % (r, len(xs), m, c, m*len(xs)/(len(xs)+20)))
# admit-side audit: admitted non-completion proposals whose mid valuation says negative marginal value
adm = [r for r in recs if r['A'] and r['role'] != 'complete']
print('admitted directional proposals', len(adm), 'with v_mid<=px (negative under mid valuation):', sum(r['v_mid'] <= r['px'] for r in adm))
