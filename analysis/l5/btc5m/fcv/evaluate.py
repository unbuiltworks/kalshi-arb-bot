"""FCV offline evaluation over saved L5_BTC5M_STEP dumps (read-only; MODELED; replay has NOT matched live).
Usage: python3 -I evaluate.py <repo_root> [--grid] <dump files...>   ({deploy:[{message}]} JSON or raw log text)

Unit: each distinct dynamic-accumulation PLACE intent (market, side, price) proposed at >= 1 step. A policy admits
it at the FIRST step where it would pass Win-Win (offline src.l5_winwin_decide.decide, same inputs as the logged
ledger). Fill proxy (book-touch): a later step in the same window whose same-side ASK <= px (seller at our price).
Outcome: venue settlement / settled_side / payoff-vector match when logged, else book-inferred (a step at
t >= 180 s with the UP bid >= 0.95 or ask <= 0.05). Modelled per-intent P&L = qty * (payout - px) if filled, else 0.
Completions are not valued by FCV (passthrough in both arms). Policies:
  A   current admission (p_up -/+ 0.02)
  F   FCV (src.l5_btc5m_fcv, defaults or --w/--k/--r0)
  R   random thinning of ALL proposals risk-matched to F's admitted contract count (2000 draws)
Per-window settled-net deltas with window-bootstrap 90% CIs; tail = worst window and mean of worst 20% windows.
"""
import json, sys, random, collections, argparse
from decimal import Decimal as D
ap = argparse.ArgumentParser(); ap.add_argument('root'); ap.add_argument('files', nargs='+')
ap.add_argument('--grid', action='store_true'); ap.add_argument('--w'); ap.add_argument('--k'); ap.add_argument('--r0')
ap.add_argument('--strict', action='store_true', help='fill proxy ask < px (trade-through) instead of <=')
A = ap.parse_args(); sys.path.insert(0, A.root)
from src import l5_winwin_decide as WW
from src import l5_btc5m_fcv as FCV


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


rows, seen, pay_vec, settled, sside = [], set(), {}, {}, {}
for m in lines(A.files):
    for tag in ('L5_BTC5M_SESSION_REPORT', 'L5_BTC5M_MIDWINDOW_SETTLEMENT'):
        i = m.find(tag)
        if i < 0: continue
        try:
            e = json.loads(m[m.index('{', i):])
            bs = e.get('by_strategy') or {}
            if bs and tag.endswith('REPORT'):
                pay_vec[e['market']] = (sum(D(v['payoff_if_up_usd']) for v in bs.values()),
                                        sum(D(v['payoff_if_down_usd']) for v in bs.values()))
            for st in (e.get('settlement') or {}).get('settled') or []:
                if st.get('settlement_pnl') is not None: settled[st['market']] = D(st['settlement_pnl'])
        except Exception: pass
    i = m.find('L5_BTC5M_STEP')
    if i < 0: continue
    try: j = json.loads(m[m.index('{', i):])
    except Exception: continue
    if j.get('settled_side') in ('UP', 'DOWN'): sside[j.get('market')] = j['settled_side']
    k = (j.get('proc'), j.get('step_seq'), j.get('market'))
    if k in seen: continue
    seen.add(k); rows.append(j)
by = collections.defaultdict(list)
for j in rows: by[j['market']].append(j)
for js in by.values(): js.sort(key=lambda j: j.get('utc') or '')
outcome, osrc = {}, {}
for mk, js in by.items():
    for j in js:
        if j.get('bid') and float(j.get('t_in_window_s') or 0) >= 180:
            b, a = float(j['bid']), float(j['ask'])
            if b >= .95: outcome[mk], osrc[mk] = 'UP', 'book'
            elif a <= .05: outcome[mk], osrc[mk] = 'DOWN', 'book'
for mk, pnl in settled.items():
    if mk in pay_vec and pay_vec[mk][0] != pay_vec[mk][1]:
        u, d = pay_vec[mk]
        if abs(pnl - u) < D('0.002') <= abs(pnl - d): outcome[mk], osrc[mk] = 'UP', 'venue'
        elif abs(pnl - d) < D('0.002') <= abs(pnl - u): outcome[mk], osrc[mk] = 'DOWN', 'venue'
for mk, s in sside.items(): outcome[mk], osrc[mk] = s, 'settled_side'

steps = []   # one per proposal step
for j in rows:
    a = j.get('accumulation_eval') or {}
    if a.get('action') != 'PLACE' or j.get('p_up') is None or not j.get('bid') or 'ledger' not in a: continue
    side, px, q = a['side'], D(a['price']), D(a['qty'])
    h = a['ledger']['held']; hu, hd = D(h['UP']), D(h['DOWN']); fc = D(a['ledger']['filled_cost_usd'])
    inv = {'YES': (hu, fc * hu / (hu + hd) if hu + hd else D(0)), 'NO': (hd, fc * hd / (hu + hd) if hu + hd else D(0))}
    role = 'complete' if (hd > hu if side == 'UP' else hu > hd) else ('open' if (hu if side == 'UP' else hd) == 0 else 'extend')
    steps.append(dict(j=j, side=side, px=px, q=q, inv=inv, role=role, p=D(str(j['p_up'])), bid=D(j['bid']),
                      ask=D(j['ask']), t=float(j.get('t_in_window_s') or 0)))
SM = {'UP': 'YES', 'DOWN': 'NO'}


def admit_A(s):
    lo, hi = max(D('.01'), s['p'] - D('.02')), min(D('.99'), s['p'] + D('.02'))
    r = WW.decide(semantics='binary', inventory=s['inv'], outstanding=[], candidates=[
        {'side': SM[s['side']], 'px': s['px'], 'qty': s['q'], 'role': s['role']}], fair_yes_lo=lo, fair_yes_hi=hi,
        tick='0.01', min_qty='0.01', qty_step='0.01', px_min='0.01')
    return r['kept'][0]['px'] if r['kept'] else None


def admit_F(s, cfg):
    ff = FCV.fair_fn(p_up=s['p'], bid=s['bid'], ask=s['ask'], t_left_s=300 - s['t'], cfg=cfg)
    r = WW.decide(semantics='binary', inventory=s['inv'], outstanding=[], candidates=[
        {'side': SM[s['side']], 'px': s['px'], 'qty': s['q'], 'role': s['role']}], fair_fn=ff,
        tick='0.01', min_qty='0.01', qty_step='0.01', px_min='0.01')
    return r['kept'][0]['px'] if r['kept'] else None


def filled(s, px):
    later = [k for k in by[s['j']['market']] if (k.get('utc') or '') > s['j']['utc'] and k.get('ask')]
    for k in later:
        oa = D(k['ask']) if s['side'] == 'UP' else 1 - D(k['bid'])
        if (oa < px) if A.strict else (oa <= px): return True
    return False


def run(policy):
    """-> {intent_key: (mk, side, role, px_admitted, q, filled, pnl or None)} for admitted intents."""
    out = {}
    for s in steps:
        key = (s['j']['market'], s['side'], s['px'])
        if key in out: continue
        px = policy(s)
        if px is None: continue
        f = filled(s, px); o = outcome.get(key[0])
        pnl = None if o is None else (s['q'] * ((1 if o == s['side'] else 0) - px) if f else D(0))
        out[key] = (key[0], s['side'], s['role'], px, s['q'], f, pnl)
    return out


ALLK = {}
for s in steps: ALLK.setdefault((s['j']['market'], s['side'], s['px']), s)
WS = sorted({k[0] for k in ALLK if k[0] in outcome})


def per_window(res):
    w = {m: 0.0 for m in WS}
    for v in res.values():
        if v[6] is not None: w[v[0]] += float(v[6])
    return w


def boot(dw, n=4000, seed=7):
    r = random.Random(seed); xs = [dw[m] for m in WS]
    if not xs: return (0, 0, 0)
    bs = sorted(sum(r.choice(xs) for _ in xs) / len(xs) for _ in range(n))
    return (sum(xs) / len(xs), bs[int(.05 * n)], bs[int(.95 * n)])


def tail(w):
    xs = sorted(w[m] for m in WS); k = max(1, len(xs) // 5)
    return (xs[0], sum(xs[:k]) / k) if xs else (0, 0)


def summary(nm, res):
    w = per_window(res); m, lo, hi = boot(w); t0, t20 = tail(w)
    nf = sum(v[5] for v in res.values()); ct = sum(float(v[4]) for v in res.values())
    dirn = [v for v in res.values() if v[2] != 'complete' and v[6] is not None and v[5]]
    print('%-10s intents %3d ct %7.2f filled %3d  per-window mean $%+.3f [90%% %+.3f, %+.3f]  worst %+.3f  worst20%% %+.3f'
          '  filled-dir n=%d $/ct %+.4f' % (nm, len(res), ct, nf, m, lo, hi, t0, t20, len(dirn),
          (sum(float(v[6]) for v in dirn) / max(1e-9, sum(float(v[4]) for v in dirn))) if dirn else 0))
    return w


print('steps', len(rows), 'markets', len(by), 'proposal steps', len(steps), 'intents', len(ALLK),
      'windows w/ outcome+intent', len(WS), collections.Counter(osrc[m] for m in WS))
print('LABEL: MODELED offline replay; book-touch fill proxy; NOT realized P&L; replay has not matched live.')
cfg = dict(FCV.DEFAULTS)
for k in ('w', 'k', 'r0'):
    if getattr(A, k) is not None: cfg[k] = D(getattr(A, k))
print('FCV cfg', {k: str(v) for k, v in cfg.items()})
rA = run(admit_A); rF = run(lambda s: admit_F(s, cfg)); rALL = run(lambda s: s['px'])
wA = summary('A_current', rA); wF = summary('F_fcv', rF); summary('ALL', rALL)
d = {m: wF[m] - wA[m] for m in WS}; m_, lo, hi = boot(d)
print('F - A per-window: mean %+.3f [90%% %+.3f, %+.3f]  windows F>A %d, F<A %d' % (
    m_, lo, hi, sum(d[x] > 1e-9 for x in WS), sum(d[x] < -1e-9 for x in WS)))
# risk-matched random thinning: sample ALL intents to F's contract count
ctF = sum(float(v[4]) for v in rF.values()); keys = list(rALL); rr = random.Random(11); sims = []
for _ in range(2000):
    rr.shuffle(keys); sel, c = {}, 0.0
    for k in keys:
        if c >= ctF: break
        sel[k] = rALL[k]; c += float(rALL[k][4])
    w = per_window(sel); sims.append(sum(w.values()) / max(1, len(WS)))
sims.sort(); print('R_random (ct-matched to F, %.1f ct): per-window mean median %+.3f [5-95%% %+.3f, %+.3f]; F percentile %.2f'
                   % (ctF, sims[1000], sims[100], sims[1900], sum(x < sum(wF.values()) / max(1, len(WS)) for x in sims) / 2000))
print('\nper-window (modelled $):  window  src  A  F  ALL')
wALL = per_window(rALL)
for m in WS: print('  %s %-12s %+.3f %+.3f %+.3f' % (m[-16:], osrc[m], wA[m], wF[m], wALL[m]))
if A.grid:
    print('\nGRID (w,k,r0) -> per-window mean F, F-A [90% CI], worst window   (in-sample; use for shrinkage only)')
    for w in ('0', '0.25', '0.5', '0.75', '1'):
        for k in ('0', '0.25', '0.5', '0.75', '1'):
            for r0 in ('0', '0.02', '0.04'):
                c = dict(FCV.DEFAULTS, w=D(w), k=D(k), r0=D(r0)); r = run(lambda s: admit_F(s, c)); ww = per_window(r)
                dd = {m: ww[m] - wA[m] for m in WS}; mm, l, h = boot(dd, 1000)
                print('  w=%-4s k=%-4s r0=%-4s n=%3d mean %+.3f  F-A %+.3f [%+.3f, %+.3f] worst %+.3f' % (
                    w, k, r0, len(r), sum(ww.values()) / max(1, len(WS)), mm, l, h, tail(ww)[0]))
