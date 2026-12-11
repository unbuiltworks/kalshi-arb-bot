"""Recovery decisions vs HOLD vs IMMEDIATE TAKER, from FILL logs + venue settlement.
Historical, settled outcomes. Fees: taker fee 0.095*p*(1-p) per contract (bot formula, no
rounding); maker fills assumed fee-free (sports maker). Pre-reward."""
import json, gzip, sys, bisect, collections
from datetime import datetime
D = sys.argv[1]; META = sys.argv[2]
fills = sorted(json.load(open(D + '/fills.json')), key=lambda r: r['t'])
meta = json.load(open(META))
quotes = {}
for l in gzip.open(D + '/events.jsonl.gz', 'rt'):
    r = json.loads(l)
    q = [(e['t'], float(e['bid']), float(e['ask'])) for e in r['events']
         if e.get('bid') not in (None, 'None') and e.get('ask') not in (None, 'None')]
    quotes[r['slug']] = q
def ts(s): return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()
def taker(slug, t, lead):
    q = quotes.get(slug) or []
    i = bisect.bisect_right([x[0] for x in q], t) - 1
    if i < 0: return None
    _, b, a = q[i]
    p = (1 - b) if lead == 'YES' else a      # buy the opposite side at the touch
    if not (0 < p < 1): return None
    return p + 0.095 * p * (1 - p)
fee = lambda p: 0.095 * p * (1 - p)
eps = []                                     # one row per lead lot (contract-weighted)
by_m = collections.defaultdict(list)
for f in fills: by_m[f['slug']].append(f)
for slug, fs in by_m.items():
    m = meta.get(slug) or {}
    if m.get('yes_px') is None: continue
    yes_win = float(m['yes_px'])
    start = ts(m['start']) if m.get('start') else None
    lots = collections.deque(); lead = None
    for f in fs:
        s, p, q = f['side'], float(f['px']), float(f['qty'])
        if lead is None or s == lead:
            if lead is None: lead = s
            ph = 'live' if (start and ts(f['t']) >= start) else 'pregame'
            lots.append(dict(slug=slug, lead=s, px=p, q=q, t=f['t'], phase=ph,
                             typ=m.get('type'), tk=taker(slug, f['t'], s), comp=[]))
            continue
        # opposite side: completes the oldest lead lots
        while q > 1e-9 and lots:
            L = lots[0]; take = min(q, L['q'] - sum(c[0] for c in L['comp']))
            L['comp'].append((take, p, f['t'])); q -= take
            if sum(c[0] for c in L['comp']) >= L['q'] - 1e-9:
                eps.append(lots.popleft())
        if not lots:
            lead = None
            if q > 1e-9:
                lead = s
                ph = 'live' if (start and ts(f['t']) >= start) else 'pregame'
                lots.append(dict(slug=slug, lead=s, px=p, q=q, t=f['t'], phase=ph,
                                 typ=m.get('type'), tk=taker(slug, f['t'], s), comp=[]))
    eps.extend(lots)
    for L in eps:
        if L['slug'] == slug: L['win'] = yes_win if L['lead'] == 'YES' else 1 - yes_win
tot = collections.defaultdict(float); grp = collections.defaultdict(lambda: collections.defaultdict(float))
n_comp = n_held = n_tk = 0
for L in eps:
    w = L['win']; cq = sum(c[0] for c in L['comp']); hq = L['q'] - cq
    act = sum(c[0] * (1 - L['px'] - c[1]) for c in L['comp']) + hq * (w - L['px'])
    hold = L['q'] * (w - L['px'])
    tk = None if L['tk'] is None else L['q'] * (1 - L['px'] - L['tk'])
    if cq > 0: n_comp += 1
    else: n_held += 1
    for k, g in (('all', tot), (L['phase'], grp[L['phase']])):
        g['lots'] += 1; g['q'] += L['q']; g['actual'] += act; g['hold'] += hold
        if tk is not None:
            g['tk_q'] += L['q']; g['taker'] += tk; g['actual_tkset'] += act; g['hold_tkset'] += hold
        if cq > 0:
            g['comp_q'] += cq
            g['comp_leg_pnl'] += sum(c[0] * ((1 - w) - c[1]) for c in L['comp'])
            g['comp_pair_cost_x_q'] += sum(c[0] * (L['px'] + c[1]) for c in L['comp'])
            g['comp_lots'] += 1
            g['comp_lead_won'] += w
            if tk is not None:
                g['comp_better_than_taker'] += 1 if (sum(c[0]*c[1] for c in L['comp'])/cq) < L['tk'] else 0
                g['comp_with_tk'] += 1
out = {'note': 'HISTORICAL settled, pre-reward; maker fills fee-free, taker fee modelled',
       'lead_lots': len(eps), 'lots_with_completion': n_comp, 'lots_held_to_settle': n_held,
       'all': dict(tot), 'by_phase': {k: dict(v) for k, v in grp.items()}}
for g in [out['all']] + list(out['by_phase'].values()):
    if g.get('comp_q'): g['avg_pair_cost'] = g['comp_pair_cost_x_q'] / g['comp_q']
print(json.dumps(out, indent=1, default=lambda x: round(x, 4)))
# ledger split from the same lots
rw = rl = pm = 0.0; nw = nl = 0; qw = ql = 0.0
for L in eps:
    cq = sum(c[0] for c in L['comp']); hq = L['q'] - cq
    pm += sum(c[0] * (1 - L['px'] - c[1]) for c in L['comp'])
    if hq > 1e-9:
        v = hq * (L['win'] - L['px'])
        if L['win'] >= 0.5: rw += v; nw += 1; qw += hq
        else: rl += v; nl += 1; ql += hq
print(json.dumps({'matched_pair_margin': round(pm, 4), 'residual_win_usd': round(rw, 4), 'residual_win_lots': nw, 'residual_win_q': round(qw, 2),
                  'residual_loss_usd': round(rl, 4), 'residual_loss_lots': nl, 'residual_loss_q': round(ql, 2)}))
