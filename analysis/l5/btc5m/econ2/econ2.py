"""ECON2 offline analysis (2026-12-10). OFFLINE ONLY: no deploys, no trading.

Inputs (not committed; carry raw order ids) are read from ECON_DATA:
  fri_fills.csv, fri_orders.csv, fri_steps.csv, fri_settlement.csv   (12-04 campaign)
  exec/latency.csv, exec/resting.csv, exec/steps.csv, exec/candidates_ev.csv (b2130c63)
  presets/outcomes.json, presets/steps_raw.json                        (108 settled windows)
Output: econ2_out.txt (sanitized: per-window labels only, no ids).

Sections
  1  fill-conditioned acquisition value: settle - price | fill, PASSIVE vs
     COMPETITIVE, by time since insert
  2  E[pnl] per resting order = P(fill) * E[settle - price | fill]
  3  marginal sizing as a filter on our real fills (p = settle proxy / mid)
  4  selective execution: passive / competitive / taker on our decisions
  5  proxy lead test: settle proxy vs PMUS mid
"""
import csv, json, math, os, random, statistics as st, sys, ast
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
from src import l5_btc5m_fill_prob as FP          # noqa: E402
from src import l5_btc5m_fill_ev as FE            # noqa: E402

S = os.environ.get('ECON_DATA', '/tmp/claude-0/s/528723647497/scratchpad/')
random.seed(7)
NB = int(os.environ.get('NBOOT', '2000'))
f = lambda x: None if x in (None, '') else float(x)
def sd(v, s): return v if s == 'UP' else 1 - v
def fee(th, p): return th * p * (1 - p)
Phi = lambda z: 0.5 * (1 + math.erf(z / math.sqrt(2)))


def boot(rows, key, wkey='w', stat=None):
    """window-cluster bootstrap of mean(key) (or stat(rows))."""
    by = {}
    for r in rows: by.setdefault(r[wkey], []).append(r)
    ws = list(by)
    if not ws: return (float('nan'),) * 3
    g = stat or (lambda rr: sum(r[key] for r in rr) / len(rr))
    est = g(rows); out = []
    for _ in range(NB):
        rr = [r for w in (random.choice(ws) for _ in ws) for r in by[w]]
        if rr: out.append(g(rr))
    out.sort()
    return est, out[int(.025 * len(out))], out[int(.975 * len(out)) - 1]


def fmt(t): return '%+.4f [%+.4f, %+.4f]' % t


# ------------------------------------------------------------ outcomes / proxy
O = json.load(open(S + 'presets/outcomes.json'))
W = {}
for m, o in O.items():
    op = json.loads(o['op']) if o['op'] else None
    if not op or op not in (['1', '0'], ['0', '1']): continue
    cs = o['candles'] if isinstance(o['candles'], list) else ast.literal_eval(o['candles'])
    c = {int(x['timestamp']): float(x['close']) for x in cs}
    W0 = int(o['W0']); K = c.get(W0 - 1)
    if K is None: continue
    W[m] = dict(y=1 if op[0] == '1' else 0, K=K, c=c, W0=W0)


def psettle(w, t):
    """settlement-aware P(UP) from the rolling-60s index (presets_final proxy;
    no lookahead). None if not computable."""
    now = w['W0'] + int(t); c = w['c']
    hist = [c[k] for k in range(now - 120, now + 1) if k in c]
    if len(hist) < 30 or now not in c: return None
    d = [b - a for a, b in zip(hist, hist[1:])]
    sig = max(st.pstdev(d), 0.05) * math.sqrt(60 / 2) * 1.25
    tau = 300 - t; x = c[now]
    var = sig ** 2 * ((tau - 60) + 20) if tau > 60 else sig ** 2 * (tau ** 3 / (3 * 3600)) + 1e-6
    return Phi((x - (w['K'] - 0.005)) / math.sqrt(var))


def market(day, win): return 'cpc-btc-updown-5m-2026-%s-%s' % (day, win)


# ------------------------------------------------------------ 1. fill set
fsteps = {}
for r in csv.DictReader(open(S + 'fri_steps.csv')):
    if not r['yes_bid'] or not r['yes_ask']: continue
    fsteps.setdefault(r['window'], []).append(
        (float(r['t_s']), float(r['yes_bid']), float(r['yes_ask']), f(r['p_up'])))
for v in fsteps.values(): v.sort()
fwin = {r['window']: r['winner'] for r in csv.DictReader(open(S + 'fri_settlement.csv'))}


def book_at(stp, t, before=True):
    c = [x for x in stp if (x[0] <= t + 1e-6 if before else x[0] >= t)]
    if not c: return None
    return c[-1] if before else c[0]


FILLS = []
for r in csv.DictReader(open(S + 'fri_fills.csv')):
    w, s = r['window'], r['side']; px = float(r['own_price']); q = float(r['qty'])
    ti, tf = f(r['t_insert_s']), float(r['t_fill_s'])
    b = book_at(fsteps.get(w, []), ti if ti is not None else tf)
    tb = None; mid = None; pref = None
    if b:
        tb = FP.ticks_behind(s, px, b[1], b[2]); mid = sd((b[1] + b[2]) / 2, s)
        pref = sd(b[3], s) if b[3] is not None else None
    m = market('12-04', w); ww = W.get(m)
    pst = psettle(ww, ti) if ww and ti is not None else None
    later = book_at(fsteps.get(w, []), tf + 30, before=False)
    FILLS.append(dict(ds='FRI', w='1204-' + w, side=s, px=px, q=q,
                      maker=r['liquidity'] == 'MAKER', fee=float(r['venue_fee']) / q if q else 0,
                      dt=(tf - ti) if ti is not None else None, tb=tb,
                      cls=FP.classify(tb) if r['liquidity'] == 'MAKER' else 'TAKER',
                      mid=mid, pref=pref, ps=sd(pst, s) if pst is not None else None,
                      mo30=sd((later[1] + later[2]) / 2, s) if later else None,
                      win=1.0 if fwin[w] == s else 0.0, t=ti))

LAT = list(csv.DictReader(open(S + 'exec/latency.csv')))
RES = list(csv.DictReader(open(S + 'exec/resting.csv')))
tst = {}
for r in csv.DictReader(open(S + 'exec/steps.csv')):
    if f(r['bid']) is None or f(r['ask']) is None: continue
    tst.setdefault(r['window'], []).append((float(r['t']), float(r['bid']), float(r['ask']), f(r['p_up'])))
for v in tst.values(): v.sort()
ORD2 = []   # b2130c63 orders (filled + cancelled), insert time approx = first resting sample
for o in LAT:
    w, s, px = o['window'], o['side'], float(o['px'])
    mm = [r for r in RES if r['window'] == w and r['side'] == s and abs(float(r['our_px']) - px) < 1e-9]
    if not mm: continue
    r0 = min(mm, key=lambda r: float(r['t'])); ti = float(r0['t'])
    ww = W.get(market('12-10', w))
    if ww is None: continue
    b = book_at(tst.get(w, []), ti)
    filled = o['state'] == 'FILLED'
    dur = f(o['create_to_fill_s']) if filled else f(o['rest_s'])
    tb = int(r0['ticks_behind'])
    pst = psettle(ww, ti)
    rec = dict(ds='B2130', w='1210-' + w, side=s, px=px, q=float(o['qty']), maker=True, fee=0.0,
               dt=dur, tb=tb, cls=FP.classify(tb), filled=filled,
               mid=sd((b[1] + b[2]) / 2, s) if b else None, pref=sd(b[3], s) if b and b[3] is not None else None,
               ps=sd(pst, s) if pst is not None else None,
               win=1.0 if (ww['y'] == 1) == (s == 'UP') else 0.0, t=ti, tleft=300 - ti,
               queue=f(r0['displayed_at_touch']))
    later = book_at(tst.get(w, []), ti + (dur or 0) + 30, before=False)
    rec['mo30'] = sd((later[1] + later[2]) / 2, s) if later else None
    ORD2.append(rec)
    if filled: FILLS.append(rec)

for x in FILLS:
    x['pnl'] = x['win'] - x['px'] - x['fee']
    x['adv'] = (x['mid'] - x['win']) if x['mid'] is not None else None
    x['mko'] = (x['mo30'] - x['px']) if x['mo30'] is not None else None

out = []
P = lambda *a: out.append(' '.join(str(z) for z in a))
P('# ECON2 output (offline; sanitized)')
P('## 1 fill-conditioned acquisition value (per contract, unweighted per fill; window-cluster 95% CI)')
P('fills', len(FILLS), 'windows', len({x["w"] for x in FILLS}),
  'FRI', sum(x['ds'] == 'FRI' for x in FILLS), 'B2130', sum(x['ds'] == 'B2130' for x in FILLS))


def grp(name, rows):
    if len(rows) < 3:
        P('%-34s n=%3d (too few)' % (name, len(rows))); return
    a = boot(rows, 'pnl')
    ad = [r for r in rows if r['adv'] is not None]
    b = boot(ad, 'adv') if len(ad) >= 3 else (float('nan'),) * 3
    mo = [r for r in rows if r['mko'] is not None]
    c = boot(mo, 'mko') if len(mo) >= 3 else (float('nan'),) * 3
    P('%-34s n=%3d win=%.3f px=%.3f  settle-px %s  mid-win(adverse) %s  markout30 %s' % (
        name, len(rows), st.mean(r['win'] for r in rows), st.mean(r['px'] for r in rows),
        fmt(a), fmt(b), fmt(c)))


mk_ = [x for x in FILLS if x['maker']]
grp('ALL maker', mk_)
grp('TAKER (FRI)', [x for x in FILLS if not x['maker']])
for ds in ('FRI', 'B2130'):
    grp('%s maker' % ds, [x for x in mk_ if x['ds'] == ds])
for cl in ('COMPETITIVE', 'PASSIVE', 'UNKNOWN'):
    grp('maker %s' % cl, [x for x in mk_ if x['cls'] == cl])
for lo, hi in ((0, 1), (1, 5), (5, 30), (30, 1e9)):
    grp('maker dt[%g,%g)s' % (lo, hi), [x for x in mk_ if x['dt'] is not None and lo <= x['dt'] < hi])
for cl in ('COMPETITIVE', 'PASSIVE'):
    for lo, hi in ((0, 1), (1, 1e9)):
        grp('maker %s dt[%g,%g)' % (cl, lo, hi),
            [x for x in mk_ if x['cls'] == cl and x['dt'] is not None and lo <= x['dt'] < hi])

# fit fill-conditioned shift (shrunk) per class x fast/slow
P('\n## 2 fill-conditioned value model: E[win | fill] = mid_side(insert) - delta[class,speed]')
DELTA = {}
for cl in ('COMPETITIVE', 'PASSIVE'):
    for sp, (lo, hi) in (('FAST', (0, 1)), ('SLOW', (1, 1e9))):
        rr = [x for x in mk_ if x['cls'] == cl and x['adv'] is not None and x['dt'] is not None and lo <= x['dt'] < hi]
        n = len(rr); m = st.mean(r['adv'] for r in rr) if rr else 0.0
        k = 20.0  # shrink toward the pooled maker mean with prior weight 20 fills
        DELTA[(cl, sp)] = (n, m)
pool = st.mean(x['adv'] for x in mk_ if x['adv'] is not None)
P('pooled maker delta (mid - win | fill) = %+.4f' % pool)
for kk, (n, m) in DELTA.items():
    sh = (n * m + 20 * pool) / (n + 20)
    P('delta %-12s %-4s n=%3d raw=%+.4f shrunk=%+.4f module=%+.4f' % (kk[0], kk[1], n, m, sh,
      FE.DELTA[kk[0]]))

# E[pnl] per resting order (b2130 orders + Friday orders with a book at insert)
FORD = []
fo = list(csv.DictReader(open(S + 'fri_orders.csv')))
for r in fo:
    w, s = r['window'], r['side']; px = float(r['limit_own']); ti = f(r['t_insert_s'])
    b = book_at(fsteps.get(w, []), ti) if ti is not None else None
    if not b: continue
    tb = FP.ticks_behind(s, px, b[1], b[2])
    if tb is None or tb < -1: continue   # crossing orders (taker) excluded
    ww = W.get(market('12-04', w))
    pst = psettle(ww, ti) if ww else None
    FORD.append(dict(ds='FRI', w='1204-' + w, side=s, px=px, tb=tb, cls=FP.classify(tb), t=ti,
                     tleft=300 - ti, mid=sd((b[1] + b[2]) / 2, s),
                     ps=sd(pst, s) if pst is not None else None,
                     filled=float(r['filled_qty'] or 0) > 0, win=1.0 if fwin[w] == s else 0.0,
                     queue=None))
ALLORD = FORD + ORD2
for x in ALLORD:
    x['pfill'] = FP.p_fill(time_left_s=x['tleft'], ticks_behind=max(x['tb'], 0),
                           queue_ahead=x.get('queue'), spread_ticks=1)
    for pk in ('mid', 'ps'):
        e = FE.order_ev(p_side=x[pk], price=x['px'], p_fill=x['pfill'], cls=x['cls']) if x[pk] is not None else None
        x['ev_' + pk] = e['ev_usd_per_ct'] if e else None
    x['real'] = (x['win'] - x['px']) if x['filled'] else 0.0
P('\nresting orders scored', len(ALLORD), 'filled', sum(x['filled'] for x in ALLORD))
for cl in ('COMPETITIVE', 'PASSIVE'):
    rr = [x for x in ALLORD if x['cls'] == cl and x['ev_mid'] is not None]
    if not rr: continue
    P('%-12s n=%3d obs fill rate=%.3f mean P(fill)=%.3f  model EV(mid)=%+.4f  model EV(proxy)=%s  realised/order %s' % (
        cl, len(rr), st.mean(x['filled'] for x in rr), st.mean(x['pfill'] for x in rr),
        st.mean(x['ev_mid'] for x in rr),
        '%+.4f' % st.mean(x['ev_ps'] for x in rr if x['ev_ps'] is not None) if any(x['ev_ps'] is not None for x in rr) else 'n/a',
        fmt(boot(rr, 'real'))))
# does the EV sign sort realised outcomes?
for pk in ('mid', 'ps'):
    rr = [x for x in ALLORD if x['ev_' + pk] is not None]
    pos = [x for x in rr if x['ev_' + pk] > 0]; neg = [x for x in rr if x['ev_' + pk] <= 0]
    P('EV(%s)>0: n=%d realised/order %s | EV<=0: n=%d realised/order %s' % (
        pk, len(pos), fmt(boot(pos, 'real')) if len(pos) > 2 else 'n/a', len(neg),
        fmt(boot(neg, 'real')) if len(neg) > 2 else 'n/a'))

# ------------------------------------------------------------ 3 marginal sizing filter on real fills
P('\n## 3 marginal-sizing rule as a filter on our real maker fills (keep iff fill-conditioned EV > 0)')
for pk in ('ps', 'mid'):
    rr = [x for x in mk_ if x.get(pk) is not None and x['cls'] in ('COMPETITIVE', 'PASSIVE')]
    keep = [x for x in rr if FE.fill_value(p_side=x[pk], cls=x['cls']) - x['px'] > 0]
    tot = lambda z: sum(r['pnl'] * r['q'] for r in z)
    base = tot(rr); kept = tot(keep)
    ctl = []
    for _ in range(NB):
        ctl.append(tot(random.sample(rr, len(keep))))
    ctl.sort()
    pct = sum(c < kept for c in ctl) / len(ctl)
    P('p=%-3s fills=%d kept=%d  all $%+.4f  kept $%+.4f  dropped $%+.4f  random-thin mean $%+.4f pct=%.2f' % (
        pk, len(rr), len(keep), base, kept, base - kept, st.mean(ctl), pct))
    for x in rr: x['k_' + pk] = x in keep
    a = boot([dict(w=x['w'], v=x['pnl']) for x in keep], 'v') if len(keep) > 2 else None
    d = boot([dict(w=x['w'], v=x['pnl']) for x in rr if x not in keep], 'v')
    P('      per-ct settle-px: kept %s  dropped %s' % (fmt(a) if a else 'n/a', fmt(d)))
    # out of sample: delta fitted on one campaign, rule applied to the other; and chronological halves
    for tr_ds, te_ds in (('FRI', 'B2130'), ('B2130', 'FRI')):
        fit = {}
        for cl in ('COMPETITIVE', 'PASSIVE'):
            z = [x['adv'] for x in mk_ if x['ds'] == tr_ds and x['cls'] == cl and x['adv'] is not None]
            pz = [x['adv'] for x in mk_ if x['ds'] == tr_ds and x['adv'] is not None]
            fit[cl] = (sum(z) + 20 * st.mean(pz)) / (len(z) + 20)
        te = [x for x in rr if x['ds'] == te_ds]
        kk = [x for x in te if min(1, max(0, x[pk] - fit[x['cls']])) - x['px'] > 0]
        ctl = sorted(tot(random.sample(te, len(kk))) for _ in range(NB)) if kk else [0]
        P('      OOS train=%s test=%s delta=%s: test fills=%d kept=%d all $%+.4f kept $%+.4f thin-pct=%.2f' % (
            tr_ds, te_ds, {k: round(v, 4) for k, v in fit.items()}, len(te), len(kk), tot(te), tot(kk),
            sum(c < tot(kk) for c in ctl) / len(ctl)))
    ws = sorted({x['w'] for x in rr}); h1 = set(ws[:len(ws) // 2])
    for nm, hs in (('first half', h1), ('second half', set(ws) - h1)):
        te = [x for x in rr if x['w'] in hs]; kk = [x for x in te if x in keep]
        P('      %s: fills=%d kept=%d all $%+.4f kept $%+.4f' % (nm, len(te), len(kk), tot(te), tot(kk)))

# ------------------------------------------------------------ 4 + 5 on the 108-window decision steps
raw = json.load(open(S + 'presets/steps_raw.json'))
SW = {}
for s_ in raw:
    m = s_['market']
    if m not in W or s_.get('ask') is None or s_.get('bid') is None: continue
    try: b, a = float(s_['bid']), float(s_['ask'])
    except Exception: continue
    t = s_['t_in_window_s']
    if t is None or not (0 < b < a < 1): continue
    SW.setdefault(m, {})[round(float(t), 2)] = dict(t=float(t), bid=b, ask=a, mid=(a + b) / 2,
                                                   pm=f(s_.get('p_up')))
for m in SW:
    SW[m] = sorted(SW[m].values(), key=lambda x: x['t'])
    for x in SW[m]: x['ps'] = psettle(W[m], x['t'])
SW = {m: v for m, v in SW.items() if len(v) >= 10}
gaps = [b['t'] - a['t'] for v in SW.values() for a, b in zip(v, v[1:])]
P('\n## 4 selective execution on our logged decision steps. TAKER realised = win-ask-fee(0.11); MAKER realised = P(fill)*(win-DELTA-px): uses the true outcome but the modelled P(fill) and DELTA (semi-modelled)')
P('windows', len(SW), 'steps', sum(len(v) for v in SW.values()), 'median step gap %.2fs p90 %.2fs' % (
    st.median(gaps), sorted(gaps)[int(.9 * len(gaps))]))
DEC = []
for m, v in SW.items():
    y = W[m]['y']
    for x in v:
        if x['ps'] is None or x['t'] > 268: continue
        for s in ('UP', 'DOWN'):
            ob = x['bid'] if s == 'UP' else round(1 - x['ask'], 4)
            oa = x['ask'] if s == 'UP' else round(1 - x['bid'], 4)
            win = 1.0 if (y == 1) == (s == 'UP') else 0.0
            for pk in ('ps', 'mid'):
                ev = FE.selective_alternatives(p_side=sd(x[pk], s), own_bid=ob, own_ask=oa,
                                               time_left_s=300 - x['t'])
                if ev is None: continue
                ch = ev['chosen']
                real = {}
                for a in ev['alternatives']:
                    if a['action'] == 'TAKER':
                        real[a['action']] = win - a['price'] - a['fee_per_ct']
                    elif a['action'].startswith('MAKER'):
                        real[a['action']] = a['p_fill'] * (win - FE.DELTA[a['class']] - a['price'])
                DEC.append(dict(w=m[-15:], pk=pk, side=s, ch=ch, **{'r_' + k: vv for k, vv in real.items()},
                                r_ch=real.get(ch, 0.0), ev_ch=ev['ev_chosen'], t=x['t']))
for pk in ('ps', 'mid'):
    rr = [d for d in DEC if d['pk'] == pk]
    cnt = {}
    for d in rr: cnt[d['ch']] = cnt.get(d['ch'], 0) + 1
    P('p=%s decisions(side-steps)=%d chosen=%s' % (pk, len(rr), cnt))
    for k in ('r_MAKER_PASSIVE', 'r_MAKER_COMPETITIVE', 'r_TAKER', 'r_ch'):
        r2 = [dict(w=d['w'], v=d[k]) for d in rr if k in d]
        P('   realised EV/ct-decision %-20s %s' % (k, fmt(boot(r2, 'v'))))
    for c in ('MAKER_PASSIVE', 'MAKER_COMPETITIVE', 'TAKER'):
        r2 = [dict(w=d['w'], v=d['r_ch'], e=d['ev_ch']) for d in rr if d['ch'] == c]
        if len(r2) > 2:
            P('   when chosen=%-18s n=%4d modelled %+.4f realised %s' % (c, len(r2), st.mean(z['e'] for z in r2),
              fmt(boot(r2, 'v'))))

# ------------------------------------------------------------ 5 proxy lead test
P('\n## 5 proxy lead test (settle proxy ps and logged model pm vs PMUS mid)')
def corr(a, b):
    if len(a) < 5: return float('nan')
    ma, mb = st.mean(a), st.mean(b)
    va = sum((x - ma) ** 2 for x in a); vb = sum((y - mb) ** 2 for y in b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb) if va and vb else float('nan')
for pk in ('ps', 'pm'):
    for lag in (-2, -1, 0, 1, 2):
        A, B = [], []
        for v in SW.values():
            d = [(b[pk] - a[pk], b['mid'] - a['mid']) for a, b in zip(v, v[1:])
                 if a[pk] is not None and b[pk] is not None]
            for i in range(len(d)):
                j = i + lag
                if 0 <= j < len(d): A.append(d[i][0]); B.append(d[j][1])
        P('corr(d%s[i], dmid[i%+d]) = %+.3f  (n=%d; lag>0 means proxy leads)' % (pk, lag, corr(A, B), len(A)))
    # does the divergence predict the next mid move?
    for h in (1, 3, 6):
        A, B, rows = [], [], []
        for m, v in SW.items():
            for i in range(len(v) - h):
                if v[i][pk] is None: continue
                A.append(v[i][pk] - v[i]['mid']); B.append(v[i + h]['mid'] - v[i]['mid'])
        bet = sum(a * b for a, b in zip(A, B)) / sum(a * a for a in A)
        P('%s: dmid(+%d steps) on (%s - mid): corr %+.3f beta %+.3f n=%d' % (pk, h, pk, corr(A, B), bet, len(A)))
# EV of acting on divergence
for pk in ('ps', 'pm'):
    for thr in (0.05, 0.10, 0.15):
        R = {'TAKER_095': [], 'TAKER_011': [], 'TAKER_NEXT_095': [], 'MAKER': []}
        for m, v in SW.items():
            y = W[m]['y']; last = -99
            for i, x in enumerate(v):
                if x[pk] is None or x['t'] > 268 or x['t'] - last < 30: continue
                for s in ('UP', 'DOWN'):
                    dv = sd(x[pk], s) - sd(x['mid'], s)
                    if dv < thr: continue
                    last = x['t']
                    win = 1.0 if (y == 1) == (s == 'UP') else 0.0
                    oa = x['ask'] if s == 'UP' else 1 - x['bid']
                    ob = x['bid'] if s == 'UP' else 1 - x['ask']
                    R['TAKER_095'].append(dict(w=m, v=win - oa - fee(.095, oa)))
                    R['TAKER_011'].append(dict(w=m, v=win - oa - fee(.11, oa)))
                    # pessimistic latency: next logged book (send->ack 95 ms is < the step gap; the
                    # snapshot itself is up to a book-age old, so the next book bounds the drift)
                    if i + 1 < len(v):
                        nx = v[i + 1]; oan = nx['ask'] if s == 'UP' else 1 - nx['bid']
                        R['TAKER_NEXT_095'].append(dict(w=m, v=win - oan - fee(.095, oan)))
                    # maker at own bid: filled if within 30 s a later book trades through (own ask <= px)
                    fl = any((z['ask'] if s == 'UP' else 1 - z['bid']) <= ob + 1e-9 or
                             (z['bid'] if s == 'UP' else 1 - z['ask']) < ob - 1e-9
                             for z in v[i + 1:] if z['t'] - x['t'] <= 30)
                    R['MAKER'].append(dict(w=m, v=(win - ob) if fl else 0.0, fl=fl))
                    break
        for k, rr in R.items():
            if len(rr) > 2:
                extra = ' fill=%.2f' % st.mean(r['fl'] for r in rr) if k == 'MAKER' else ''
                P('%s-mid >= %.2f  %-15s n=%3d EV/ct %s%s' % (pk, thr, k, len(rr), fmt(boot(rr, 'v')), extra))

txt = '\n'.join(out)
print(txt)
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'econ2_out.txt'), 'w').write(txt + '\n')
