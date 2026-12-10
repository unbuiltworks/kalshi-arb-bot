"""HYBRID CYCLE offline replay (2026-12-10). OFFLINE ONLY: no deploys, no trading.

Drives the REAL integrated step (src/l5_btc5m_dynamic_accum.accumulate) over
full settled BTC5m windows that have a recorded L2 book (4 levels, ~0.1 s)
AND a public trade tape, and fills our simulated maker orders conservatively:

  BACK    FIFO, we join the BACK of the displayed queue at our price; only
          aggressor trades AT our level consume queue (cancels never advance
          us); a trade strictly THROUGH our level fills us.
  STRICT  only a trade strictly through our level fills us (no at-level fill).
  FRONT   sensitivity: queue ahead = 0 (at-level aggressor volume fills us).

Inputs (not committed; from ECON_DATA): rec/rows.json (books), rec/trades.json
(public prints, [t, yes_px, qty, aggressor]), presets/outcomes.json (venue
outcomePrices). Output hybrid_cycle_out.txt: per-window sequence numbers only.

Simulated fills are NEVER blended with real fills. Offline replay previously
failed parity with live (CLAUDE.md); this replay has no latency model beyond
the step cadence, ignores our own market impact and assumes instant cancels.
"""
import json, os, random, statistics as st, sys
from decimal import Decimal as D
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
from src import l5_btc5m_controller as C            # noqa: E402
from src import l5_btc5m_dynamic_accum as DA        # noqa: E402

S = os.environ.get('ECON_DATA', '/tmp/claude-0/s/528723647497/scratchpad/')
STEP_S = 5.0                     # live median step gap 5.16 s (ECON2)
ROOM = D(os.environ.get('ROOM', '0.087'))
EXPO = D(os.environ.get('EXPO', '0.60'))
random.seed(11)
NB = 2000
PARAMS = C.Params(entry_mode="STRADDLE", straddle_book_relative=True,
                  straddle_requote_ticks=1, clip_usd=D("0.05"),
                  straddle_max_side_usd=D("0.30"),
                  straddle_max_unmatched_usd=D("0.10"),
                  straddle_max_window_loss_usd=D("0.20"),
                  straddle_leg_max_age_s=60.0, straddle_pair_ceiling=D("0.96"),
                  straddle_price=D("0.45"), straddle_fill_model_measured=True,
                  max_exposure_usd=EXPO)
ARM = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True,
       "recorder": {"ok": True, "gate": "ON", "age_s": 1.0}}

O = json.load(open(S + 'presets/outcomes.json'))
BOOKS = json.load(open(S + 'rec/rows.json'))
TR = json.load(open(S + 'rec/trades.json'))


def windows():
    out = []
    for m in sorted(BOOKS):
        if '-5m-' not in m or m not in O or m not in TR:
            continue
        op = json.loads(O[m]['op']) if O[m]['op'] else None
        if op not in (['1', '0'], ['0', '1']):
            continue
        bk = sorted((float(t), v) for t, v in BOOKS[m].items())
        out.append(dict(m=m, y=1 if op[0] == '1' else 0, W0=int(O[m]['W0']),
                        books=bk, trades=sorted(TR[m])))
    return out


def run_window(w, *, ticks, cycle, fillmode, valuation):
    integ = DA.IntegConfig(passive_ticks=ticks, cycle=cycle)
    inv = {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]}
    rest = []                     # dicts: id side price qty queue t
    seq = [0]; nfill = 0; trs = w['trades']; ti = 0; bi = 0; bk = None
    W0 = w['W0']; n_place = 0
    t = 5.0
    while t <= 255.0:
        now = W0 + t
        # ---- trades in (prev step, now]: fill our resting orders
        while ti < len(trs) and trs[ti][0] <= now:
            ts, px, q, ag = trs[ti]; px = D(px); q = D(q); ti += 1
            if ts < W0:
                continue
            for o in rest:
                if o['qty'] <= 0:
                    continue
                if o['side'] == 'UP':        # we buy YES: hit by YES sellers
                    if ag != 'sell':
                        continue
                    lvl = px
                    ours = o['price']
                else:                        # we buy NO at p: YES buyer at 1-p
                    if ag != 'buy':
                        continue
                    lvl = 1 - px
                    ours = o['price']
                if lvl < ours:               # strictly through our level
                    take = o['qty']
                elif lvl == ours and fillmode != 'STRICT':
                    left = q - o['queue']
                    o['queue'] = max(D(0), o['queue'] - q)
                    take = min(o['qty'], max(D(0), left))
                else:
                    take = D(0)
                if take > 0:
                    inv[o['side']][0] += take
                    inv[o['side']][1] += take * o['price']
                    o['qty'] -= take; nfill += 1
        rest = [o for o in rest if o['qty'] > 0]
        while bi + 1 < len(w['books']) and w['books'][bi + 1][0] <= now:
            bi += 1
        if w['books'][bi][0] > now:
            t += STEP_S; continue
        bids, asks = w['books'][bi][1]
        if not bids or not asks:
            t += STEP_S; continue
        bid, ask = D(bids[0][0]), D(asks[0][0])
        book = {"bid": str(bid), "ask": str(ask), "age_s": 0.1}
        res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
               "evaluation": {}}
        r = DA.accumulate(
            res, book=book, t_in_window_s=t,
            inventory={s: {"qty": str(v[0]), "cost": str(v[1])} for s, v in inv.items()},
            resting=[{"id": o['id'], "side": o['side'], "price": str(o['price']),
                      "qty": str(o['qty']), "age_s": 1, "reason": C.ACCUM_REASON}
                     for o in rest],
            params=PARAMS, p_up=str((bid + ask) / 2), p_age_s=0.5,
            loss_room_usd=str(ROOM), accumulation=ARM, valuation=valuation,
            cfg=DA.DynAccumConfig(), flag_on=True, integ=integ,
            guard=DA.GuardConfig())
        for o in r['orders']:
            if o['op'] == 'CANCEL':
                rest = [x for x in rest if x['id'] != o['id']]
            elif o['op'] == 'PLACE':
                p = D(str(o['price'])); s = o['side']
                # displayed size at our level (YES book: UP=bid ladder at p,
                # DOWN=ask ladder at 1-p); 0 if our level is not displayed
                lad, lv = (bids, p) if s == 'UP' else (asks, 1 - p)
                disp = sum((D(sz) for pp, sz in lad if D(pp) == lv), D(0))
                seq[0] += 1; n_place += 1
                rest.append(dict(id='s%d' % seq[0], side=s, price=p,
                                 qty=D(str(o['qty'])),
                                 queue=D(0) if fillmode == 'FRONT' else disp))
        t += STEP_S
    cost = inv['UP'][1] + inv['DOWN'][1]
    win = 'UP' if w['y'] == 1 else 'DOWN'
    pnl = inv[win][0] - cost
    matched = min(inv['UP'][0], inv['DOWN'][0])
    pc = (inv['UP'][1] / inv['UP'][0] + inv['DOWN'][1] / inv['DOWN'][0]) \
        if matched > 0 else None
    return dict(pnl=float(pnl), cost=float(cost), fills=nfill, places=n_place,
                up=float(inv['UP'][0]), dn=float(inv['DOWN'][0]),
                matched=float(matched), pair_cost=float(pc) if pc else None,
                worst=float(min(inv['UP'][0], inv['DOWN'][0]) - cost))


def boot_mean(v):
    if not v:
        return (float('nan'),) * 3
    bs = sorted(st.mean(random.choice(v) for _ in v) for _ in range(NB))
    return st.mean(v), bs[int(.025 * NB)], bs[int(.975 * NB) - 1]


out = []
P = lambda *a: out.append(' '.join(str(z) for z in a))
WS = windows()
P('# HYBRID CYCLE replay (offline; sanitized; SIMULATED fills only)')
P('windows', len(WS), '(settled, with L2 book + public trade tape; chronological)')
P('caps: loss room %s per window, exposure %s, clip 0.05, side 0.30, unmatched 0.10, window loss 0.20'
  % (ROOM, EXPO))
VAL = DA.FillEvValuation()
ARMS = [('TOUCH k=0 no-cycle', 0, False), ('TOUCH k=0 cycle', 0, True),
        ('k=1 cycle', 1, True), ('k=2 cycle (proposal)', 2, True),
        ('k=3 cycle', 3, True), ('k=2 no-cycle', 2, False)]
RES = {}
for fm in ('BACK', 'STRICT', 'FRONT'):
    P('\n## fill model', fm)
    P('%-22s %5s %6s %6s %-34s %8s %8s %8s %8s %6s %6s' % (
        'arm', 'act', 'fills', 'pairs', 'mean net/window [95% CI]', 'p10', 'min',
        'H1', 'H2', 'lose', 'cost'))
    for nm, k, cy in ARMS:
        rr = [run_window(w, ticks=k, cycle=cy, fillmode=fm, valuation=VAL) for w in WS]
        RES[(fm, nm)] = rr
        v = [r['pnl'] for r in rr]; h = len(v) // 2
        m, lo, hi = boot_mean(v)
        P('%-22s %5d %6d %6d %+.4f [%+.4f, %+.4f]        %+.4f %+.4f %+.4f %+.4f %3d/%-2d %.3f' % (
            nm, sum(r['cost'] > 0 for r in rr), sum(r['fills'] for r in rr),
            sum(r['matched'] > 0 for r in rr), m, lo, hi,
            sorted(v)[max(0, int(.1 * len(v)) - 1)], min(v), st.mean(v[:h]), st.mean(v[h:]),
            sum(x < 0 for x in v), len(v), st.mean(r['cost'] for r in rr)))
P('\n## per-window detail, BACK fill model, k=2 cycle vs TOUCH k=0 cycle (sequence numbers only)')
P('%3s %3s %9s %9s %7s %7s %9s' % ('#', 'y', 'net k2', 'net k0', 'UPq', 'DNq', 'paircost'))
for i, (a, b, w) in enumerate(zip(RES[('BACK', 'k=2 cycle (proposal)')],
                                  RES[('BACK', 'TOUCH k=0 cycle')], WS), 1):
    P('%3d %3s %+9.4f %+9.4f %7.2f %7.2f %9s' % (
        i, 'UP' if w['y'] else 'DN', a['pnl'], b['pnl'], a['up'], a['dn'],
        '%.3f' % a['pair_cost'] if a['pair_cost'] else '-'))
txt = '\n'.join(out)
print(txt)
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'hybrid_cycle_out.txt'), 'w').write(txt + '\n')
