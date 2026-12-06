"""Event-driven execution simulator for BTC5m (research only; every P&L is SIMULATED replay on PMData books that
contain none of our orders; nothing here is shadow, live, filled, settled or realized).

One hftbacktest (2.4.4) asset per window = the long/UP book, RiskAverseQueueModel (back of the displayed queue, moves
up only on trades or on the level shrinking below it), partial fills; a DOWN buy at p is a post-only long SELL at 1-p
in the same queue. The release controller decide() (8f2cbe6f6, live configuration + completion-only taker; loaded
by hbt_benchmark.load_policy) makes every trading decision in every arm. The simulator walks the feed EVENT BY EVENT
(wait_next_feed on PMData local receive timestamps), so what the strategy sees lags the exchange by the recorded
receive lag, and every arm uses the same mechanics:

  * STEP clock 3.5 + 5.5k s (live cadence p50 5.18 s / mean 5.58 s), no decisions at t >= 270 s, cancel-all at 280 s.
  * submit latency, decision -> order at the venue, by position of the order in its decision (measured, 2,682 live
    orders, latency_audit.py): LAT[...]['place0'] / ['place1']; order entry in hbt = cancel latency LAT['cancel']
    (cancel_sent_at -> venue cancel, 568 live cancels); the submit is held (place_k - cancel) s, then sent.
  * cancels decided at a STEP leave LAT['cancel_pre'] after the decision (step clock -> cancel_sent_at, 569 live).
  * the process's ONE signed-request limiter (PMUS_RPS 1.5/s, burst 4): every decision consumes one token per own
    open order (the poll), 3 per placement (open_orders + positions + POST) and 2 per cancel (DELETE + read-back);
    a request waits until the bucket can pay (debt allowed, repaid at 1.5/s). Event actions pay the same prices.
  * post-only rejects: hbt rejects a GTX that would cross at arrival; on top, a JOIN (price == own best bid at
    decision) is rejected with probability p_top (calibrated on TRAIN so the control reproduces the live 32.1%
    post-only reject share; the draw is seeded by (window, t, side, price), so the same order gets the same draw
    in every arm).
  * cancel races: a cancel reaches the venue after its latency; fills before that stand (hbt).
  * lost queue priority: any re-placement is a new order at the back of the displayed queue (hbt).
  * fills are booked as hbt reports them; inventory for a decision is what the venue had filled by then.

Arms (spec dicts; see ARMS in prereg):
  C      the current schedule.
  E1     DEPLETION CANCEL: a resting maker OPEN/EXTEND buy (role re-checked against inventory at the event; COMPLETE
         legs, recovery and taker orders are never touched) that sits AT the own best bid is cancelled at once when
         the displayed size at its price falls to <= theta x the size seen when it first rested at the touch.
         Nothing is re-placed until the next STEP.
  E2     E1 + IMMEDIATE REASSESS: once the cancel has landed, decide() runs at once on the new book (event step).
  E3     TOUCH-MOVE REASSESS: any change of the UP best bid or best ask price since the last decision triggers an
         event step (decide() at once), debounced to >= DEBOUNCE_S after the previous decision.
  RC1/RC2  same-volume random cancel for E1/E2: each eligible (order, feed event) check fires with the per-window
         probability fires/checks measured in the variant's own run (at most once per order).
  RS3    same-volume random event steps for E3: as many extra decisions per window as E3 made, at seeded uniform
         random times in [3.5, 270) s, same limiter, no debounce (so the realized count matches E3's).
"""
import heapq
import math
import os
import sys
import zlib
from decimal import Decimal as D

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'pricethrough'))
sys.path.insert(0, os.path.join(HERE, '..', 'event_data'))
import pt_core as P  # noqa: E402
import hbt_benchmark as B  # noqa: E402

NS = 10 ** 9
TICK = 0.01
TAKER_FEE = B.TAKER_FEE
FIRST_STEP_S, STEP_S = B.FIRST_STEP_S, B.STEP_S
T_DECIDE_END, T_CANCEL, T_END = B.T_DECIDE_END, B.T_CANCEL, B.T_END
RPS, BURST = 1.5, 4.0
DEBOUNCE_S = 1.0

#: measured live latencies (s), latency_audit.py over 162 windows: OBS = medians, SLOW = p90.
#: ev = extra delay from a feed event to our action (on top of PMData's recorded receive lag, p50 31 ms):
#: OBS 0.010 s (thread wake + check), SLOW 0.080 s (receive-lag p99 108 ms - p50 31 ms, rounded up)
LAT = {
    'OBS': dict(place0=0.476, place1=2.010, cancel=0.164, cancel_pre=0.085, ev=0.010),
    'SLOW': dict(place0=1.574, place1=4.308, cancel=0.237, cancel_pre=0.137, ev=0.080),
}


class Bucket:
    def __init__(self, t0):
        self.tok, self.t = BURST, t0
        self.used = 0

    def _refill(self, t):
        if t > self.t:
            self.tok = min(BURST, self.tok + RPS * (t - self.t))
            self.t = t

    def pay_at(self, t, n):
        """earliest time >= t at which n tokens can be paid (debt allowed once >= 1 token is available, i.e. the
        first request of a burst waits for one token, the rest queue behind it); pays and returns that time."""
        self._refill(t)
        need = 1.0 if n > 0 else 0.0
        if self.tok < need:
            t = t + (need - self.tok) / RPS
            self._refill(t)
        self.tok -= n
        self.used += n
        return t

    def wait_for(self, t, n):
        """time >= t at which n tokens are available (no payment)."""
        self._refill(t)
        if self.tok >= n:
            return t
        return t + (n - self.tok) / RPS


def own_px_view(side, bb, ba):
    """-> own best bid, own best ask for side from the UP book."""
    if side == 'UP':
        return bb, ba
    return round(1 - ba, 4), round(1 - bb, 4)


def run_window(p, policy, params, arm, lat='OBS', p_top=0.0, rr_p=None, rs_times=None, seed=0):
    """Run one arm on one prepared window (pt_core.prepare). -> per-window metrics dict."""
    from hftbacktest import HashMapMarketDepthBacktest
    from hftbacktest.order import GTX, IOC, LIMIT
    from hftbacktest.order import FILLED, PARTIALLY_FILLED, CANCELED, EXPIRED, REJECTED
    L = LAT[lat]
    kind = arm['kind']
    theta = arm.get('theta')
    debounce = arm.get('debounce', DEBOUNCE_S)
    fill_wake = kind in ('F', 'E3F')
    start = p['start']
    hbt = HashMapMarketDepthBacktest([B.make_asset(p['ev'], 'RA', (L['cancel'], 0.050))])
    rng = np.random.default_rng(zlib.crc32(('%s|%s|%d' % (arm.get('name', kind), p['slug'], seed)).encode()))
    pos = {'UP': 0.0, 'DOWN': 0.0}
    cost = {'UP': 0.0, 'DOWN': 0.0}
    st = dict(fees=0.0, subs=0, po_subs=0, rejected=0, top_rejected=0, cancels=0, ev_cancels=0, ev_steps=0,
              steps=0, checks=0, fires=0, nid=0, last_dec=-99.0, ev_trig=0, ev_defer=0, ev_skip=0, joins=0, sim_error=0)
    track = {}
    fills = []
    last_px = {}
    rec = {'maker_sent': 0, 'taker_sent': 0, 'filled_qty': '0', 'filled_usd': '0', 'first_age_s': None,
           'campaign': {'episodes': 0, 'locked_loss_usd': '0', 'expected_cost_usd': '0'}}
    bucket = Bucket(-10.0)
    sched = []          # heap (t_s, seq, kind, payload)
    seq = [0]

    def push(t, k, pl=None):
        seq[0] += 1
        heapq.heappush(sched, (t, seq[0], k, pl))

    def now_s():
        return (hbt.current_timestamp - start) / NS

    def poll():
        od = hbt.orders(0)
        for oid, x in list(track.items()):
            if x['done'] or not x['sent']:
                continue
            o = od.get(oid)
            if o is None:
                continue
            s_ = o.status
            cum = x['qty'] if s_ == FILLED else (x['qty'] - o.leaves_qty if s_ == PARTIALLY_FILLED else x['cum'])
            if cum > x['cum'] + 1e-12:
                dq = cum - x['cum']
                epx = o.exec_price if o.exec_price > 0 else o.price
                opx = round(epx, 4) if x['side'] == 'UP' else round(1 - epx, 4)
                fee = TAKER_FEE * opx * (1 - opx) * dq if x['taker'] else 0.0
                pos[x['side']] += dq
                cost[x['side']] += dq * opx
                st['fees'] += fee
                last_px[x['side']] = opx
                x['cum'] = cum
                if fill_wake and not ev_pending['step'] and now_s() < T_DECIDE_END:
                    # the private order stream reports the fill: reassess at once (no debounce on a fill)
                    ev_pending['step'] = True
                    st['ev_trig'] += 1
                    push(now_s() + L['ev'], 'EVSTEP')
                tf = (o.exch_timestamp - start) / NS
                fills.append(dict(side=x['side'], q=dq, p=opx, t_place=x['t0'], t_fill=tf, role=x['role'],
                                  taker=x['taker'], reason=x['reason'], fee=fee, after_cancel=x['cancel_sent'],
                                  ev_cancelled=x.get('ev_cancel', False)))
            if s_ in (FILLED, CANCELED, EXPIRED, REJECTED):
                if s_ in (EXPIRED, REJECTED) and x['cum'] <= 1e-12 and not x['cancel_sent']:
                    st['rejected'] += 1
                x['done'] = True

    def advance(t_target, watch):
        """walk feed events to t_target (s); on each feed event run the arm's trigger check when watch."""
        tgt = start + int(t_target * NS)
        if hbt.current_timestamp > 2 ** 62:
            hbt.elapse(1)
        while hbt.current_timestamp < tgt:
            r = hbt.wait_next_feed(False, max(1, tgt - hbt.current_timestamp))
            if r not in (0, 1, 2, 3):
                # hftbacktest error (observed: 14 = InvalidOrderStatus on several same-timestamp prints through a
                # resting partial-fill order). The run stops here; the window is flagged and every comparison
                # drops it from ALL arms (prereg section 5). Never silently truncated.
                st['sim_error'] = int(r)
                return False
            poll()
            if r == 1:
                return False
            if r == 2 and watch:
                on_feed()
                if sched and sched[0][0] < t_target:
                    # a trigger scheduled an action before the target: hand control back to the main loop
                    t_target = sched[0][0]
                    tgt = start + int(t_target * NS)
        return True

    def cancel_order(oid, t_req, ev=False):
        x = track.get(oid)
        if x is None or x['done'] or x['cancel_sent']:
            return None
        x['cancel_sent'] = True
        x['ev_cancel'] = ev
        t_send = bucket.pay_at(t_req, 2)
        push(t_send, 'CANCEL', oid)
        st['cancels'] += 1
        if ev:
            st['ev_cancels'] += 1
        return t_send

    # ------------------------------------------------------------------ event triggers
    last_seen = {'bb': None, 'ba': None}
    ev_pending = {'step': False}

    def eligible(x, bb, ba, t):
        if x['done'] or x['cancel_sent'] or not x['sent'] or x['taker'] or x['reason'] == 'STRADDLE_RECOVERY':
            return False
        if t < x['t_live']:
            return False          # our ack has not come back: we do not yet know it rests
        if P.role_of(x['side'], {s: {'qty': pos[s]} for s in pos}) not in ('OPEN', 'EXTEND'):
            return False
        ob, _ = own_px_view(x['side'], bb, ba)
        return abs(ob - x['px']) < 1e-9

    def level_qty(d, x):
        if x['side'] == 'UP':
            return d.bid_qty_at_tick(int(round(x['px'] / TICK)))
        return d.ask_qty_at_tick(int(round((1 - x['px']) / TICK)))

    def on_feed():
        t = now_s()
        if t >= T_DECIDE_END:
            return
        d = hbt.depth(0)
        bb, ba = d.best_bid, d.best_ask
        if not (np.isfinite(bb) and np.isfinite(ba) and 0 < bb < ba < 1):
            return
        if kind in ('E1', 'E2', 'RC1', 'RC2'):
            for oid, x in track.items():
                if not eligible(x, bb, ba, t):
                    continue
                qn = level_qty(d, x)
                if x.get('ref') is None:
                    x['ref'] = max(qn, 1e-9)
                    continue
                st['checks'] += 1
                if kind in ('E1', 'E2'):
                    fire = qn <= theta * x['ref']
                else:
                    fire = rng.random() < (rr_p or 0.0)
                if fire:
                    st['fires'] += 1
                    t_send = cancel_order(oid, t + L['ev'], ev=True)
                    if kind in ('E2', 'RC2') and not ev_pending['step'] and t_send is not None:
                        ev_pending['step'] = True
                        # reassess once the cancel has landed: send time + cancel latency + response
                        push(t_send + L['cancel'] + 0.05, 'EVSTEP')
        elif kind in ('E3', 'E3F'):
            if last_seen['bb'] is not None and (abs(bb - last_seen['bb']) > 1e-9 or abs(ba - last_seen['ba']) > 1e-9):
                if not ev_pending['step'] and t - st['last_dec'] >= debounce:
                    ev_pending['step'] = True
                    st['ev_trig'] += 1
                    push(t + L['ev'], 'EVSTEP')
        last_seen['bb'], last_seen['ba'] = bb, ba

    # ------------------------------------------------------------------ decisions
    def decide(t, event=False):
        d = hbt.depth(0)
        bb, ba = d.best_bid, d.best_ask
        if not (np.isfinite(bb) and np.isfinite(ba) and 0 < bb < ba < 1) or t >= T_DECIDE_END:
            return
        st['last_dec'] = t
        if event:
            st['ev_steps'] += 1
        else:
            st['steps'] += 1
        live = [(oid, x) for oid, x in track.items() if not x['done']]
        flat = pos['UP'] <= 1e-9 and pos['DOWN'] <= 1e-9
        inv = {s: {'qty': '%.6f' % pos[s], 'cost': '%.8f' % cost[s]} for s in pos}
        rs = []
        for oid, x in live:
            if x['taker']:
                continue
            r = {'id': oid, 'side': x['side'], 'price': D('%.2f' % x['px']), 'qty': D('%.2f' % x['qty']),
                 'age_s': t - x['t0'], 'reason': x['reason']}
            if x['cancel_sent']:
                r['cancel_pending'] = True
            rs.append(r)
        book = {'bid': '%.4f' % bb, 'ask': '%.4f' % ba, 'age_s': 0.05,
                'bid_shares': '%.4f' % d.best_bid_qty, 'ask_shares': '%.4f' % d.best_ask_qty}
        kw = dict(book=book, t_in_window_s=t, inventory=inv, resting=rs, params=params, p_up=None,
                  recovery_history=rec, last_fill_px={s: '%.2f' % v for s, v in last_px.items()})
        out = policy.decide(**kw)
        # the poll: one exact read per own open order
        bucket.pay_at(t, len([1 for _, x in live if x['sent']]))
        k_place = 0
        orders = [o for o in out['orders'] if o.get('op') == 'CANCEL'] + \
            [o for o in out['orders'] if o.get('op') != 'CANCEL']
        for o in orders:
            if o.get('op') == 'CANCEL':
                cancel_order(o['id'], t + L['cancel_pre'])
            elif o.get('op', 'PLACE') == 'PLACE' and o.get('intent', 'BUY') == 'BUY':
                if st['subs'] >= 50:
                    continue
                side, px, q = o['side'], float(o['price']), float(o['qty'])
                _ps = (out.get('evaluation') or {}).get('payoff_sizing') or {}
                role = ('OPEN' if flat else 'REC' if o.get('reason') == 'STRADDLE_RECOVERY' else
                        ((_ps.get(side) or {}).get('why') if isinstance(_ps.get(side), dict) else None) or 'OTHER')
                taker = not o.get('post_only', True)
                if taker:
                    o_ = 'DOWN' if side == 'UP' else 'UP'
                    own_ask = ba if side == 'UP' else round(1 - bb, 4)
                    shares = d.best_ask_qty if side == 'UP' else d.best_bid_qty
                    if pos[o_] <= 1e-9:
                        continue
                    basis = cost[o_] / pos[o_]
                    worst = max(own_ask + TICK, px)
                    if (worst >= 1 or basis + worst + TAKER_FEE * worst * (1 - worst) > 1 - 0.01 + 1e-12
                            or worst * q > 0.10 + 1e-12 or shares < q):
                        continue
                    role = 'TAKER'
                st['subs'] += 1
                st['nid'] += 1
                nid = st['nid']
                if o.get('reason') == 'STRADDLE_RECOVERY':
                    rec['maker_sent'] += 1
                    rec['first_age_s'] = rec['first_age_s'] if rec['first_age_s'] is not None else 0.0
                ob, _ = own_px_view(side, bb, ba)
                join = (not taker) and abs(ob - px) < 1e-9
                lat_k = L['place0'] if k_place == 0 else L['place1']
                k_place += 1
                t_pay = bucket.pay_at(t, 3)
                t_send = max(t + lat_k - L['cancel'], t_pay)
                x = dict(side=side, px=px, qty=q, t0=t, done=False, cancel_sent=False, role=role, taker=taker,
                         reason=o.get('reason'), cum=0.0, sent=False, join=join, event=event)
                track[nid] = x
                if not taker:
                    st['po_subs'] += 1
                    st['joins'] += join
                    if join and p_top > 0:
                        u = (zlib.crc32(('%s|%.2f|%s|%.2f' % (p['slug'], t, side, px)).encode()) % 10 ** 6) / 1e6
                        if u < p_top:
                            x['done'] = True
                            x['top_rej'] = True
                            st['rejected'] += 1
                            st['top_rejected'] += 1
                            continue
                push(t_send, 'SUBMIT', nid)

    def do_submit(nid):
        x = track[nid]
        if x['done']:
            return
        x['sent'] = True
        x['t_live'] = now_s() + L['cancel'] + 0.050
        tif = IOC if x['taker'] else GTX
        if x['side'] == 'UP':
            hbt.submit_buy_order(0, nid, x['px'], x['qty'], tif, LIMIT, False)
        else:
            hbt.submit_sell_order(0, nid, round(1 - x['px'], 2), x['qty'], tif, LIMIT, False)

    def do_cancel(oid):
        x = track.get(oid)
        if x is None or x['done']:
            return
        if not x['sent']:
            x['done'] = True          # never reached the venue: the submit is dropped
            return
        hbt.cancel(0, oid, False)

    # random event-step times (RS3)
    for tt in (rs_times or []):
        push(tt, 'RSTEP')
    t_step = FIRST_STEP_S
    watch = kind in ('E1', 'E2', 'E3', 'E3F', 'RC1', 'RC2')
    while True:
        t_s = sched[0][0] if sched else math.inf
        t_st = t_step if t_step <= T_END else math.inf
        t_next = min(t_s, t_st)
        if t_next == math.inf:
            break
        if not advance(t_next, watch):
            break
        # a trigger inside advance() may have scheduled an earlier action: re-read the queue
        t_s = sched[0][0] if sched else math.inf
        if now_s() + 1e-9 < min(t_s, t_st):
            continue
        if t_s <= t_st:
            _, _, k, pl = heapq.heappop(sched)
            tn = now_s()
            if k == 'SUBMIT':
                do_submit(pl)
            elif k == 'CANCEL':
                do_cancel(pl)
            elif k in ('EVSTEP', 'RSTEP'):
                if k == 'EVSTEP':
                    ev_pending['step'] = False
                if tn >= T_DECIDE_END:
                    continue
                if k == 'EVSTEP' and kind in ('E3', 'E3F'):
                    # RSTEP (the random control) is NOT debounced: its count must match E3's realized event steps
                    if tn - st['last_dec'] < debounce:
                        st['ev_skip'] += 1
                        continue
                tt = bucket.wait_for(tn, 1.0)
                if tt > tn + 1e-9:
                    st['ev_defer'] += 1
                    if k == 'EVSTEP':
                        ev_pending['step'] = True
                    push(tt, k)
                else:
                    decide(tn, event=True)
            continue
        t = t_step
        t_step += STEP_S
        if t >= T_CANCEL:
            for oid, x in track.items():
                if not x['done'] and not x['cancel_sent']:
                    cancel_order(oid, t)
            continue
        decide(t)
    if not st['sim_error']:
        advance(T_END + 5, False)
    hbt.close()
    st['requests'] = bucket.used
    return metrics(p, fills, pos, cost, st)


def metrics(p, fills, pos, cost, st):
    d = P.decompose(pos, cost, st['fees'], p['up'])
    path, start, up = p['path'], p['start'], p['up']
    thr = qf = 0
    m_thr = m_q = s_thr = s_q = q_thr = q_q = 0.0
    for f in fills:
        if f['taker']:
            continue
        tf = start + int(f['t_fill'] * NS)
        i = path.at(tf + int(0.5 * NS))
        through = False
        if i is not None and np.isfinite(path.bb[i]) and np.isfinite(path.ba[i]):
            ob, _ = own_px_view(f['side'], path.bb[i], path.ba[i])
            through = ob < f['p'] - 1e-9
        m30 = path.own_mid(tf + 30 * NS, f['side'])
        m30 = (m30 - f['p']) * f['q'] if np.isfinite(m30) else 0.0
        stl = (float((f['side'] == 'UP') == up) - f['p']) * f['q']
        if through:
            thr += 1
            q_thr += f['q']
            m_thr += m30
            s_thr += stl
        else:
            qf += 1
            q_q += f['q']
            m_q += m30
            s_q += stl
    d.update(fills=len(fills), maker_fills=thr + qf, taker_fills=sum(f['taker'] for f in fills),
             through_fills=thr, queue_fills=qf, m30_through=m_thr, m30_queue=m_q, settle_through=s_thr,
             settle_queue=s_q, fills_after_cancel=sum(f['after_cancel'] for f in fills),
             fills_after_ev_cancel=sum(f['ev_cancelled'] for f in fills),
             subs=st['subs'], po_subs=st['po_subs'], rejected=st['rejected'], top_rejected=st['top_rejected'],
             cancels=st['cancels'], ev_cancels=st['ev_cancels'], ev_steps=st['ev_steps'], steps=st['steps'],
             checks=st['checks'], fires=st['fires'], ev_trig=st['ev_trig'], ev_defer=st['ev_defer'],
             ev_skip=st['ev_skip'], joins=st['joins'], sim_error=st['sim_error'], requests=st['requests'], through_q=q_thr, queue_q=q_q)
    return d
