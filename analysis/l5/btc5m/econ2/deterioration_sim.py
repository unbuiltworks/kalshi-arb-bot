"""DETERIORATION candidate offline replay (2026-12-10). OFFLINE ONLY.

Same harness and fill conventions as hybrid_cycle_sim.py (BACK = FIFO at the
back of the displayed queue, only aggressor prints at our level consume it,
a print strictly through our level fills us; STRICT = through-only). Drives
the REAL src step with three same-risk arms (identical caps, clip, valuation
FILL_EV, passive ticks, hybrid cycle):

  BASE      deterioration off (byte-identical step)
  MIDONLY   refuse/cancel OPEN/EXTEND on a side whose mid fell >= k ticks in
            L seconds (DetConfig(use_p=False))
  CAND      mid fell AND the BTC/strike/TTE settle proxy for that side fell
            by >= share * mid drop (DetConfig(use_p=True)); proxy fed as the
            arm's settlement-filter estimate, exactly like live.

Chronological split: TRAIN = earliest half of the windows (parameters chosen
there only, on BACK k=2), TEST = later half. No lookahead in any signal; the
settle proxy uses candles at or before each step (econ2.psettle).
Inputs from ECON_DATA (not committed). Output deterioration_out.txt.
"""
import ast, json, math, os, random, statistics as st, sys
from decimal import Decimal as D
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
from src import l5_btc5m_controller as C            # noqa: E402
from src import l5_btc5m_dynamic_accum as DA        # noqa: E402
from src import l5_btc5m_deterioration as DET       # noqa: E402

S = os.environ.get('ECON_DATA', '/tmp/claude-0/s/528723647497/scratchpad/')
STEP_S = 5.0
ROOM, EXPO = D('0.087'), D('0.60')
NB = 2000
PARAMS = C.Params(entry_mode="STRADDLE", straddle_book_relative=True,
                  straddle_requote_ticks=1, clip_usd=D("0.05"),
                  straddle_max_side_usd=D("0.30"),
                  straddle_max_unmatched_usd=D("0.10"),
                  straddle_max_window_loss_usd=D("0.20"),
                  straddle_leg_max_age_s=60.0, straddle_pair_ceiling=D("0.96"),
                  straddle_price=D("0.45"), straddle_fill_model_measured=True,
                  max_exposure_usd=EXPO)
REC = {"ok": True, "gate": "ON", "age_s": 1.0}
Phi = lambda z: 0.5 * (1 + math.erf(z / math.sqrt(2)))
O = json.load(open(S + 'presets/outcomes.json'))
BOOKS = json.load(open(S + 'rec/rows.json'))
TR = json.load(open(S + 'rec/trades.json'))


def psettle(w, t):
    """econ2.psettle verbatim: settlement-aware P(UP), candles <= now."""
    now = w['W0'] + int(t); c = w['c']
    hist = [c[k] for k in range(now - 120, now + 1) if k in c]
    if len(hist) < 30 or now not in c:
        return None
    d = [b - a for a, b in zip(hist, hist[1:])]
    sig = max(st.pstdev(d), 0.05) * math.sqrt(60 / 2) * 1.25
    tau = 300 - t; x = c[now]
    var = sig ** 2 * ((tau - 60) + 20) if tau > 60 else sig ** 2 * (tau ** 3 / (3 * 3600)) + 1e-6
    return Phi((x - (w['K'] - 0.005)) / math.sqrt(var))


def windows():
    out = []
    for m in sorted(BOOKS, key=lambda m: int(O[m]['W0']) if m in O else 0):
        if '-5m-' not in m or m not in O or m not in TR:
            continue
        op = json.loads(O[m]['op']) if O[m]['op'] else None
        if op not in (['1', '0'], ['0', '1']):
            continue
        cs = O[m]['candles'] if isinstance(O[m]['candles'], list) else ast.literal_eval(O[m]['candles'])
        c = {int(x['timestamp']): float(x['close']) for x in cs}
        W0 = int(O[m]['W0'])
        out.append(dict(m=m, y=1 if op[0] == '1' else 0, W0=W0, c=c, K=c.get(W0 - 1),
                        books=sorted((float(t), v) for t, v in BOOKS[m].items()),
                        trades=sorted(TR[m])))
    return out


def mid_at(w, ts):
    bk = w['books']; v = None
    for t, b in bk:
        if t > ts:
            break
        v = b
    if not v or not v[0] or not v[1]:
        return None
    return (float(v[0][0][0]) + float(v[1][0][0])) / 2


def run_window(w, *, ticks, det, fillmode='BACK', shadow=None, val=None, integ=None, dom=None, log=None):
    integ = integ or DA.IntegConfig(passive_ticks=ticks, cycle=True)
    val = val or DA.FillEvValuation()
    trk = DET.Tracker(); shtrk = DET.Tracker(); domtrk = DET.Tracker()
    inv = {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]}
    rest = []; seq = 0; trs = w['trades']; ti = 0; bi = 0; W0 = w['W0']
    fills = []
    t = 5.0
    while t <= 255.0:
        now = W0 + t
        while ti < len(trs) and trs[ti][0] <= now:
            ts, px, q, ag = trs[ti]; px = D(px); q = D(q); ti += 1
            if ts < W0:
                continue
            for o in rest:
                if o['qty'] <= 0:
                    continue
                if o['side'] == 'UP':
                    if ag != 'sell':
                        continue
                    lvl = px
                else:
                    if ag != 'buy':
                        continue
                    lvl = 1 - px
                if lvl < o['price']:
                    take = o['qty']
                elif lvl == o['price'] and fillmode != 'STRICT':
                    left = q - o['queue']
                    o['queue'] = max(D(0), o['queue'] - q)
                    take = min(o['qty'], max(D(0), left))
                else:
                    take = D(0)
                if take > 0:
                    inv[o['side']][0] += take
                    inv[o['side']][1] += take * o['price']
                    o['qty'] -= take
                    fills.append(dict(side=o['side'], px=float(o['price']), q=float(take),
                                      ts=ts, tag=o['tag'], pcal=o.get('pcal'),
                                      oid=o['id'], tp=o.get('tp'), mid0=o.get('mid0'), role=o.get('role'),
                                      fav=o.get('fav'), falling=o.get('falling'), pre=(inv['UP'][0] - take if o['side'] == 'UP' else inv['UP'][0],
                                                        inv['DOWN'][0] - take if o['side'] == 'DOWN' else inv['DOWN'][0])))
        rest = [o for o in rest if o['qty'] > 0]
        while bi + 1 < len(w['books']) and w['books'][bi + 1][0] <= now:
            bi += 1
        if w['books'][bi][0] > now:
            t += STEP_S; continue
        bids, asks = w['books'][bi][1]
        if not bids or not asks:
            t += STEP_S; continue
        bid, ask = D(bids[0][0]), D(asks[0][0])
        mid = (bid + ask) / 2
        ps = psettle(w, t)
        if hasattr(val, 'observe'):
            val.observe(t=t, mid_up=float(mid), ps=ps)
        arm = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True, "recorder": REC}
        if ps is not None:
            arm["settle"] = {"ok": True, "p_up": repr(ps), "age_s": 0.0}
        # shadow classification (does not act) for the fill-conditioned table
        tag = shtrk.observe(t, float(mid), DET.p_input(arm, mid, 5.0), shadow) if shadow else {}
        res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [], "evaluation": {}}
        r = DA.accumulate(
            res, book={"bid": str(bid), "ask": str(ask), "age_s": 0.1}, t_in_window_s=t,
            inventory={s: {"qty": str(v[0]), "cost": str(v[1])} for s, v in inv.items()},
            resting=[{"id": o['id'], "side": o['side'], "price": str(o['price']),
                      "qty": str(o['qty']), "age_s": 1, "reason": C.ACCUM_REASON} for o in rest],
            params=PARAMS, p_up=str(mid), p_age_s=0.5, loss_room_usd=str(ROOM),
            accumulation=arm, valuation=val, cfg=DA.DynAccumConfig(), flag_on=True,
            integ=integ, guard=DA.GuardConfig(), deterioration=det, det_tracker=trk,
            **({'dominance': True, 'dom_tracker': domtrk} if dom else {}))
        if log is not None:
            log.append(dict(t=t, had_rest=bool(rest), tr=r['evaluation'].get('accumulation') or {},
                            orders=[dict(o) for o in r['orders']], seq0=seq))
        for o in r['orders']:
            if o['op'] == 'CANCEL':
                rest = [x for x in rest if x['id'] != o['id']]
            elif o['op'] == 'PLACE':
                p = D(str(o['price'])); s = o['side']
                lad, lv = (bids, p) if s == 'UP' else (asks, 1 - p)
                disp = sum((D(sz) for pp, sz in lad if D(pp) == lv), D(0))
                seq += 1
                long_ = inv[s][0] >= inv['DOWN' if s == 'UP' else 'UP'][0]
                rest.append(dict(id='s%d' % seq, side=s, price=p, qty=D(str(o['qty'])),
                                 queue=disp,
                                 tag=(tag.get(s, {}).get('state') if long_ else 'COMPLETE'),
                                 pcal=(None if ps is None else (ps if s == 'UP' else 1 - ps)),
                                 tp=now, role=(r['evaluation'].get('accumulation') or {}).get('role'),
                                 mid0=float(mid if s == 'UP' else 1 - mid),
                                 falling=(((r['evaluation'].get('accumulation') or {}).get('market_dominance') or {})
                                          .get('falling') or {}).get(s)))
        t += STEP_S
    win = 'UP' if w['y'] == 1 else 'DOWN'
    cost = inv['UP'][1] + inv['DOWN'][1]
    pnl = inv[win][0] - cost
    m = min(inv['UP'][0], inv['DOWN'][0])
    pair = D(0)
    if m > 0:
        pair = m - m * (inv['UP'][1] / inv['UP'][0] + inv['DOWN'][1] / inv['DOWN'][0])
    for f in fills:
        f['val'] = (1.0 if f['side'] == win else 0.0) - f['px']
        mm = mid_at(w, f['ts'] + 30)
        f['mk30'] = None if mm is None else ((mm if f['side'] == 'UP' else 1 - mm) - f['px'])
        for hz in (1, 5, 15):
            mm = mid_at(w, f['ts'] + hz)
            f['mk%d' % hz] = None if mm is None else ((mm if f['side'] == 'UP' else 1 - mm) - f['px'])
    return dict(pnl=float(pnl), pair=float(pair), resid=float(pnl - pair), cost=float(cost),
                nfill=len(fills), ct=sum(f['q'] for f in fills), fills=fills,
                act=cost > 0)


rng = random.Random(11)


def boot(v):
    if not v:
        return float('nan'), float('nan'), float('nan')
    bs = sorted(st.mean(rng.choice(v) for _ in v) for _ in range(NB))
    return st.mean(v), bs[int(.025 * NB)], bs[int(.975 * NB) - 1]


def boot_fill(rows, key):
    """window-cluster bootstrap of contract-weighted mean per filled ct."""
    by = [[(f[key], f['q']) for f in r['fills'] if f[key] is not None] for r in rows]
    def g(sel):
        num = sum(x * q for b in sel for x, q in b); den = sum(q for b in sel for _x, q in b)
        return num / den if den else None
    est = g(by)
    bs = []
    for _ in range(NB):
        x = g([rng.choice(by) for _ in by])
        if x is not None:
            bs.append(x)
    bs.sort()
    if est is None or not bs:
        return 'n/a'
    return '%+.4f [%+.4f, %+.4f]' % (est, bs[int(.025 * len(bs))], bs[int(.975 * len(bs)) - 1])



def main():
    global P
    out = []
    P = lambda *a: out.append(' '.join(str(z) for z in a))
    WS = windows()
    WS = [w for w in WS if w['K'] is not None]
    h = len(WS) // 2
    TRAIN, TEST = WS[:h], WS[h:]
    P('# DETERIORATION replay (offline; sanitized; SIMULATED fills only)')
    P('windows %d (settled, L2 book + public tape), chronological; TRAIN first %d, TEST last %d'
      % (len(WS), len(TRAIN), len(TEST)))
    P('same risk all arms: clip 0.05, side 0.30, unmatched 0.10, window loss 0.20, loss room %s, exposure %s; FILL_EV; hybrid cycle; pair target 1-min_ev'
      % (ROOM, EXPO))

    # ---- calibration on TRAIN only (BACK, k=2)
    grid_mid = [DET.DetConfig(lookback_s=L, drop_ticks=k, use_p=False)
                for L in (20.0, 30.0, 60.0) for k in (1, 2, 3)]
    grid_c = [DET.DetConfig(lookback_s=L, drop_ticks=k, p_share=s)
              for L in (20.0, 30.0, 60.0) for k in (1, 2, 3) for s in (0.25, 0.5, 1.0)]
    base_tr = st.mean(run_window(w, ticks=2, det=None)['pnl'] for w in TRAIN)


    def score(cfg):
        return st.mean(run_window(w, ticks=2, det=cfg)['pnl'] for w in TRAIN)


    sm = [(score(c), c) for c in grid_mid]
    sc = [(score(c), c) for c in grid_c]
    bm = max(sm, key=lambda x: x[0]); bc = max(sc, key=lambda x: x[0])
    P('\n## TRAIN calibration (BACK, k=2): mean net/window; base %+.4f' % base_tr)
    P('MIDONLY grid: ' + ', '.join('L%g/k%d %+.4f' % (c.lookback_s, c.drop_ticks, s) for s, c in sm))
    P('CAND grid best 5: ' + ', '.join('L%g/k%d/s%.2f %+.4f' % (c.lookback_s, c.drop_ticks, c.p_share, s)
                                       for s, c in sorted(sc, key=lambda x: -x[0])[:5]))
    P('chosen MIDONLY L%g k%d (train %+.4f); chosen CAND L%g k%d share %.2f (train %+.4f); default CAND L30 k2 share 0.50 (train %+.4f)'
      % (bm[1].lookback_s, bm[1].drop_ticks, bm[0], bc[1].lookback_s, bc[1].drop_ticks,
         bc[1].p_share, bc[0], score(DET.DetConfig())))

    ARMS = [('BASE', None), ('MIDONLY(train-chosen)', bm[1]), ('CAND(train-chosen)', bc[1]),
            ('CAND(default)', DET.DetConfig())]
    for fm in ('BACK', 'STRICT'):
        for ticks in (2, 1):
            P('\n## TEST windows, fill model %s, passive k=%d' % (fm, ticks))
            P('%-22s %4s %5s %7s %-30s %-30s %8s %8s %7s %-28s %-28s %-30s' % (
                'arm', 'act', 'fills', 'ct', 'net/window [95% CI]', 'diff vs BASE (paired) [CI]',
                'pair', 'resid', 'cost', 'settle-px | fill /ct [CI]', '30s markout /ct [CI]', 'TRAIN net [CI]'))
            base = None
            for nm, cfg in ARMS:
                rr = [run_window(w, ticks=ticks, det=cfg, fillmode=fm) for w in TEST]
                rt = [run_window(w, ticks=ticks, det=cfg, fillmode=fm) for w in TRAIN]
                v = [r['pnl'] for r in rr]
                if base is None:
                    base = v
                d = [a - b for a, b in zip(v, base)]
                P('%-22s %4d %5d %7.2f %+.4f [%+.4f, %+.4f]   %+.4f [%+.4f, %+.4f]   %+8.4f %+8.4f %7.3f %-28s %-28s %+.4f [%+.4f, %+.4f]' % (
                    (nm, sum(r['act'] for r in rr), sum(r['nfill'] for r in rr),
                     sum(r['ct'] for r in rr)) + boot(v) + boot(d) +
                    (st.mean(r['pair'] for r in rr), st.mean(r['resid'] for r in rr),
                     st.mean(r['cost'] for r in rr), boot_fill(rr, 'val'), boot_fill(rr, 'mk30'))
                    + boot([r['pnl'] for r in rt])))

    # ---- fill-conditioned calibration: BASE fills tagged by a shadow classifier
    P('\n## fill-conditioned value of BASE (k=2, BACK) fills by shadow state at order insert (default CAND classifier)')
    P('%-6s %-20s %5s %7s %-28s' % ('split', 'state at insert', 'fills', 'ct', 'settle-px | fill /ct [CI]'))
    for nm, ws in (('TRAIN', TRAIN), ('TEST', TEST), ('ALL', WS)):
        rr = [run_window(w, ticks=2, det=None, shadow=DET.DetConfig()) for w in ws]
        for tg in ('STABLE', 'TEMPORARY_WEAKNESS', 'DETERIORATION', 'COMPLETE'):
            sub = [dict(r, fills=[f for f in r['fills'] if f['tag'] == tg]) for r in rr]
            n = sum(len(r['fills']) for r in sub)
            P('%-6s %-20s %5d %7.2f %-28s' % (nm, tg, n, sum(f['q'] for r in sub for f in r['fills']),
                                             boot_fill(sub, 'val') if n else 'n/a'))
    txt = '\n'.join(out)
    print(txt)
    open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'deterioration_out.txt'), 'w').write(txt + '\n')


if __name__ == '__main__':
    main()
