"""OFFLINE fill benchmark: BTC5m maker acquisition through hftbacktest queue/latency models vs the CLS fill models,
on the SAME event tape. Research only: nothing here is shadow, live, filled, settled or realized P&L.

What runs:
  * a policy with the controller's decide() interface, stepped on the lane's own decision clock (first STEP at
    3.5 s, then every 5.5 s; no decisions at t >= 270 s; every order cancelled at the first STEP at t >= 280 s,
    as cls.py):
      simple      built-in straddle acquisition resembling the release (quote both sides at the own touch, clip
                  $0.05, max side $0.30, max unmatched $0.10, pair ceiling 0.99, requote at 2 ticks, leg max age
                  240 s; maker only);
      controller  the release controller decide() of a checkout (--controller-root, e.g. 8f2cbe6f6) with the live
                  configuration and completion-only taker (opening_plan/ctl.py LIVE + TAKER_KW), as fill_diag.py.
  * hftbacktest (one asset = the long/UP book; a DOWN buy at p is a post-only long SELL at 1-p in the same queue)
    with partial fills, a queue model (RA = RiskAverseQueueModel, POW2/POW3 = PowerProbQueueModel(n),
    LOG = LogProbQueueModel) and constant order latency brackets derived from our lane evidence
    (cancel request -> venue ack: median 0.174 s, p90 0.231 s, p99 0.313 s over 246 cancels, navd_ab + lockgrow
    + r1 session reports; entry latency is not logged separately, so the same figures bracket it):
      FAST 0.05 s, OBS 0.174 s, SLOW 0.313 s entry; response 0.05 s.
    Fees: maker 0, no rebate, no reward (none source-confirmed); taker 0.11 p(1-p) q (the controller's coefficient;
    published API flat 0.0695 since 2026-11-21, so this is conservative).
  * the CLS (opening_plan/cls.py) under the named fill models LOW / CAL / HIGH / PESSIMISTIC (fillmodel/fill_diag.py)
    on STEP rows built from the same tape at the same decision times (top-of-book and touch sizes).
Settlement: synthetic tapes carry it; PMData tapes are settled from the final OPEN book (mid >= 0.85 Up, <= 0.15
Down, else AMBIGUOUS and excluded from P&L), labelled INFERRED.

Also: queue-depletion / trade-arrival tables from a tape (virtual orders at the own touch and 1-3 ticks behind)
and their application to our actual placement states (STEP books of the live windows).

usage:
  python3 -I hbt_benchmark.py smoke [--controller-root ROOT] [--json OUT]
  python3 -I hbt_benchmark.py pmdata --dir data/pmdata [--controller-root ROOT] [--json OUT]
"""
import argparse
import collections
import json
import math
import os
import sys
import time
import zlib
from decimal import Decimal as D

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'fillmodel'))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
sys.path.insert(0, os.path.join(HERE, '..', 'net_per_dollar'))
import hbt_adapter as A  # noqa: E402

NS = A.NS
TICK = 0.01
TAKER_FEE = 0.11
FIRST_STEP_S, STEP_S = 3.5, 5.5
T_DECIDE_END, T_CANCEL, T_END = 270.0, 280.0, 300.0
QUEUES = ('RA', 'POW2', 'POW3', 'LOG')
LATENCIES = {'FAST': (0.050, 0.050), 'OBS': (0.174, 0.050), 'SLOW': (0.313, 0.050)}
CLS_MODELS = ('LOW', 'CAL', 'HIGH', 'PESSIMISTIC', 'HAZARD')
#: the lifelines conditional fill model (train-only fit), used by the CLS model named HAZARD
HAZARD_MODEL = os.environ.get('CLS_FILL_MODEL') or os.path.join(HERE, '..', '..', '..', 'reports', 'evidence',
                                                                  'btc5m_lifelines_20261206', 'fillmodel_train.json')


# ------------------------------------------------------------------------------------------- policies
class SimpleStraddle:
    """decide() with the controller's interface: maker-only straddle acquisition at the own touch."""
    STRADDLE = 'STRADDLE'

    def __init__(self, clip_usd=0.05, max_side_usd=0.30, max_unmatched_usd=0.10, pair_ceiling=0.99,
                 requote_ticks=2, leg_max_age_s=240.0, min_px=0.05, max_px=0.95):
        self.__dict__.update(locals())
        del self.__dict__['self']

    def decide(self, *, book, t_in_window_s, inventory, resting, params=None, p_up=None, recovery_history=None,
               last_fill_px=None, **_kw):
        bid, ask = float(book['bid']), float(book['ask'])
        orders = []
        q = {s: float(inventory[s]['qty']) for s in inventory}
        c = {s: float(inventory[s]['cost']) for s in inventory}
        live = collections.defaultdict(list)
        for r in resting:
            if not r.get('cancel_pending'):
                live[r['side']].append(r)
        for side in ('UP', 'DOWN'):
            own_bid = bid if side == 'UP' else round(1 - ask, 2)
            for r in live[side]:
                if abs(float(r['price']) - own_bid) >= self.requote_ticks * TICK - 1e-9 or \
                        r['age_s'] >= self.leg_max_age_s or t_in_window_s >= T_DECIDE_END:
                    orders.append({'op': 'CANCEL', 'id': r['id']})
                    live[side] = []
            if live[side] or t_in_window_s >= T_DECIDE_END:
                continue
            px = own_bid
            if not self.min_px <= px <= self.max_px:
                continue
            other = 'DOWN' if side == 'UP' else 'UP'
            qty = math.floor(self.clip_usd / px * 100) / 100
            if qty < 0.01 or c[side] + qty * px > self.max_side_usd + 1e-12:
                continue
            unmatched = (q[side] + qty - q[other]) * px
            if q[side] + qty > q[other] + 1e-9 and unmatched > self.max_unmatched_usd + 1e-12 and q[side] > 0:
                continue
            if q[other] > 1e-9 and c[other] / q[other] + px > self.pair_ceiling + 1e-9:
                continue
            orders.append({'op': 'PLACE', 'side': side, 'price': D('%.2f' % px), 'qty': D('%.2f' % qty),
                           'reason': 'STRADDLE_LEG', 'post_only': True, 'intent': 'BUY'})
        return {'orders': orders, 'action': 'STRADDLE', 'why': 'SIMPLE', 'evaluation': {}}


def load_policy(kind, root=None):
    """-> (decide-like object, params or None, taker_enabled)."""
    if kind == 'simple':
        return SimpleStraddle(), None
    import ctl
    C = ctl.load(root)
    return C, ctl.params(C, **ctl.TAKER_KW)


# ------------------------------------------------------------------------------------------- tape helpers
class Path:
    """UP-view top of book over time (applied books), for decisions-independent lookups and markouts."""

    def __init__(self, applied):
        self.t = np.array([b['exch'] for b in applied], dtype=np.int64)
        bb = [max(b['bids']) if b['bids'] else np.nan for b in applied]
        ba = [min(b['asks']) if b['asks'] else np.nan for b in applied]
        self.bb, self.ba = np.array(bb, float), np.array(ba, float)
        self.bq = np.array([b['bids'][max(b['bids'])] if b['bids'] else np.nan for b in applied], float)
        self.aq = np.array([b['asks'][min(b['asks'])] if b['asks'] else np.nan for b in applied], float)
        self.mid = (self.bb + self.ba) / 2
        den = self.bq + self.aq
        with np.errstate(invalid='ignore', divide='ignore'):
            self.micro = np.where(den > 0, (self.bb * self.aq + self.ba * self.bq) / den, self.mid)

    def own_tilt(self, ns, side):
        """own-side (micro - mid): > 0 means the book leans toward this side's price rising."""
        i = self.at(ns)
        if i is None or not np.isfinite(self.mid[i]):
            return np.nan
        d = self.micro[i] - self.mid[i]
        return d if side == 'UP' else -d

    def at(self, ns):
        i = int(np.searchsorted(self.t, ns, side='right')) - 1
        return i if i >= 0 else None

    def own_mid(self, ns, side):
        i = self.at(ns)
        if i is None or not np.isfinite(self.mid[i]):
            return np.nan
        return self.mid[i] if side == 'UP' else 1 - self.mid[i]


def infer_settlement(path, start_ns, last_trade_px=None):
    """-> (up_won or None, label). The last applied OPEN book at or before window end + 60 s (it must be later than
    t = 290 s). Near expiry PMUS books are usually ONE-SIDED (e.g. bids up to 0.99 and no asks): the value is then
    bounded by the remaining side. Up if mid (or bid-only best bid) >= 0.85, Down if mid (or ask-only best ask)
    <= 0.15, else AMBIGUOUS. A last trade price on the other side of 0.5 marks it AMBIGUOUS_CONFLICT."""
    i = path.at(start_ns + int((T_END + 60) * NS))
    if i is None or i < 0 or path.t[i] < start_ns + int((T_END - 10) * NS):
        return None, 'AMBIGUOUS_NO_FINAL_BOOK'
    bb, ba = path.bb[i], path.ba[i]
    if np.isfinite(bb) and np.isfinite(ba):
        up = True if (bb + ba) / 2 >= 0.85 else (False if (bb + ba) / 2 <= 0.15 else None)
        kind = 'TWO_SIDED'
    elif np.isfinite(bb):
        up, kind = (True if bb >= 0.85 else None), 'BID_ONLY'
    elif np.isfinite(ba):
        up, kind = (False if ba <= 0.15 else None), 'ASK_ONLY'
    else:
        return None, 'AMBIGUOUS_EMPTY_FINAL_BOOK'
    if up is None:
        return None, 'AMBIGUOUS_FINAL_%s_%.2f_%.2f' % (kind, bb, ba)
    if last_trade_px is not None and (last_trade_px >= 0.5) != up:
        return None, 'AMBIGUOUS_CONFLICT_LAST_TRADE_%.2f' % last_trade_px
    return up, 'INFERRED_FINAL_BOOK_' + kind


def step_rows(path, start_ns):
    """STEP-like rows (cls.simulate input) at the lane's decision times, from the tape."""
    rows = []
    t = FIRST_STEP_S
    while t <= T_END:
        i = path.at(start_ns + int(t * NS))
        if i is not None and np.isfinite(path.bb[i]) and np.isfinite(path.ba[i]):
            rows.append(dict(t='%.2f' % t, bid='%.4f' % path.bb[i], ask='%.4f' % path.ba[i],
                             bid_shares='%.4f' % path.bq[i], ask_shares='%.4f' % path.aq[i], armed='True',
                             stream_age_s='0.05'))
        else:
            rows.append(dict(t='%.2f' % t, bid='', ask='', bid_shares='', ask_shares='', armed='True',
                             stream_age_s=''))
        t += STEP_S
    return rows


# ------------------------------------------------------------------------------------------- hftbacktest run
def make_asset(events, queue, latency):
    from hftbacktest import BacktestAsset
    entry, resp = LATENCIES[latency] if isinstance(latency, str) else latency
    a = (BacktestAsset().data([events]).linear_asset(1.0)
         .constant_order_latency(int(entry * NS), int(resp * NS))
         .partial_fill_exchange().trading_value_fee_model(0.0, 0.0)
         .tick_size(TICK).lot_size(0.01).last_trades_capacity(0))
    if queue == 'RA':
        a = a.risk_adverse_queue_model()
    elif queue.startswith('POW'):
        a = a.power_prob_queue_model(float(queue[3:]))
    elif queue == 'LOG':
        a = a.log_prob_queue_model()
    else:
        raise ValueError(queue)
    return a


def run_hbt(events, start_ns, policy, params, up_won, path, queue='RA', latency='OBS', poll_s=0.1,
            max_subs=50):
    """Step the policy through hftbacktest on one window. -> dict(fills, net, capital, ...)."""
    from hftbacktest import HashMapMarketDepthBacktest
    from hftbacktest.order import GTX, IOC, LIMIT
    from hftbacktest.order import FILLED, PARTIALLY_FILLED, CANCELED, EXPIRED, REJECTED, NEW
    hbt = HashMapMarketDepthBacktest([make_asset(events, queue, latency)])
    pos = {'UP': 0.0, 'DOWN': 0.0}
    cost = {'UP': 0.0, 'DOWN': 0.0}
    fees = 0.0
    track = {}          # oid -> dict(side, px, qty, t0, done, cancel_sent, role, taker, reason)
    fills = []
    subs = rejected = cancels = 0
    last_px = {}
    rec = {'maker_sent': 0, 'taker_sent': 0, 'filled_qty': '0', 'filled_usd': '0', 'first_age_s': None,
           'campaign': {'episodes': 0, 'locked_loss_usd': '0', 'expected_cost_usd': '0'}}
    nid = 0

    def now_s():
        return (hbt.current_timestamp - start_ns) / NS

    def advance_to(t_s):
        target = start_ns + int(t_s * NS)
        if hbt.current_timestamp > 2 ** 62:          # not started: initialise at the first event
            hbt.elapse(1)
        while hbt.current_timestamp < target:
            step = min(int(poll_s * NS), target - hbt.current_timestamp)
            if hbt.elapse(max(1, step)) != 0:
                return False
            poll()
        return True

    def poll():
        nonlocal fees, rejected
        od = hbt.orders(0)
        for oid, x in list(track.items()):
            if x['done']:
                continue
            o = od.get(oid)
            if o is None:
                continue
            st = o.status
            cum = x['qty'] if st == FILLED else (x['qty'] - o.leaves_qty if st == PARTIALLY_FILLED else x['cum'])
            if cum > x['cum'] + 1e-12:
                dq = cum - x['cum']
                epx = o.exec_price if o.exec_price > 0 else o.price
                own_px = round(epx, 4) if x['side'] == 'UP' else round(1 - epx, 4)
                fee = TAKER_FEE * own_px * (1 - own_px) * dq if x['taker'] else 0.0
                pos[x['side']] += dq
                cost[x['side']] += dq * own_px
                fees += fee
                last_px[x['side']] = own_px
                x['cum'] = cum
                tf = (o.exch_timestamp - start_ns) / NS
                fills.append(dict(side=x['side'], q=dq, p=own_px, t_place=x['t0'], t_fill=tf, role=x['role'],
                                  taker=x['taker'], reason=x['reason'], fee=fee))
            if st in (FILLED, CANCELED, EXPIRED, REJECTED):
                if st in (EXPIRED, REJECTED) and x['cum'] <= 1e-12 and not x['cancel_sent']:
                    rejected += 1
                    x['rejected'] = True
                x['done'] = True

    t = FIRST_STEP_S
    ok = True
    while t <= T_END and ok:
        ok = advance_to(t)
        if not ok:
            break
        d = hbt.depth(0)
        bb, ba = d.best_bid, d.best_ask
        book_ok = np.isfinite(bb) and np.isfinite(ba) and 0 < bb < ba < 1
        live = [(oid, x) for oid, x in track.items() if not x['done']]
        if t >= T_CANCEL:
            for oid, x in live:
                if not x['cancel_sent']:
                    hbt.cancel(0, oid, False)
                    x['cancel_sent'] = True
                    cancels += 1
            t += STEP_S
            continue
        if not book_ok or t >= T_DECIDE_END:
            t += STEP_S
            continue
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
                  recovery_history=rec)
        if not isinstance(policy, SimpleStraddle):
            kw['last_fill_px'] = {s: '%.2f' % v for s, v in last_px.items()}
        out = policy.decide(**kw)
        for o in out['orders']:
            if o.get('op') == 'CANCEL':
                x = track.get(o['id'])
                if x is not None and not x['done'] and not x['cancel_sent']:
                    hbt.cancel(0, o['id'], False)
                    x['cancel_sent'] = True
                    cancels += 1
            elif o.get('op', 'PLACE') == 'PLACE' and o.get('intent', 'BUY') == 'BUY':
                if subs >= max_subs:
                    continue
                side, px, q = o['side'], float(o['price']), float(o['qty'])
                _ps = (out.get('evaluation') or {}).get('payoff_sizing') or {}
                role = ('OPEN' if flat else 'REC' if o.get('reason') == 'STRADDLE_RECOVERY' else
                        ((_ps.get(side) or {}).get('why') if isinstance(_ps.get(side), dict) else None) or 'OTHER')
                taker = not o.get('post_only', True)
                if taker:
                    #: the executor's completion-taker gate, as cls.py emulates it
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
                subs += 1
                nid += 1
                if o.get('reason') == 'STRADDLE_RECOVERY':
                    rec['maker_sent'] += 1
                    rec['first_age_s'] = rec['first_age_s'] if rec['first_age_s'] is not None else 0.0
                tif = IOC if taker else GTX
                if side == 'UP':
                    hbt.submit_buy_order(0, nid, px, q, tif, LIMIT, False)
                else:
                    hbt.submit_sell_order(0, nid, round(1 - px, 2), q, tif, LIMIT, False)
                track[nid] = dict(side=side, px=px, qty=q, t0=t, done=False, cancel_sent=False, role=role,
                                  taker=taker, reason=o.get('reason'), cum=0.0)
        t += STEP_S
    advance_to(T_END + 5)
    hbt.close()
    return summarize(fills, pos, cost, fees, up_won, path, start_ns, subs=subs, rejected=rejected,
                     cancels=cancels)


def summarize(fills, pos, cost, fees, up_won, path, start_ns, **extra):
    capital = cost['UP'] + cost['DOWN'] + fees
    net = None if up_won is None else (pos['UP'] if up_won else pos['DOWN']) - cost['UP'] - cost['DOWN'] - fees
    for f in fills:
        tf = start_ns + int(f['t_fill'] * NS)
        f['m0'] = path.own_mid(tf, f['side']) if path is not None else np.nan
        f['m5'] = path.own_mid(tf + 5 * NS, f['side']) if path is not None else np.nan
        f['m30'] = path.own_mid(tf + 30 * NS, f['side']) if path is not None else np.nan
        f['settle'] = None if up_won is None else float((f['side'] == 'UP') == up_won)
        f['sig_place'] = path.own_tilt(start_ns + int(f['t_place'] * NS), f['side']) if path is not None else np.nan
    return dict(fills=len(fills), fill_log=fills, net=net, capital=capital, fees=fees, pos=dict(pos),
                cost=dict(cost), **extra)


def run_cls(C, P, steps, up_won, model, seeds=10, key='w'):
    """CLS (cls.simulate) under a named fill model on STEP rows from the tape. -> mean dict over seeds."""
    import cls
    import fill_diag
    if model == 'HAZARD':
        #: lifelines conditional maker fill model; taker / everything else as the LOW (= TAKER) model
        fill_diag.set_model(fill_diag.NAMED['LOW'])
        cls.set_fill_model(HAZARD_MODEL)
    else:
        fill_diag.set_model(fill_diag.NAMED[model])
        cls.set_fill_model(None)        # never inherit CLS_FILL_MODEL from the environment for the named models
    P_ = P
    acc = collections.defaultdict(float)
    logs = []
    for i in range(seeds):
        r = cls.simulate(C, P_, P_, steps, bool(up_won) if up_won is not None else False,
                         seed=zlib.crc32(('%s|%d' % (key, i)).encode()))
        acc['fills'] += r['fills'] / seeds
        acc['capital'] += r['capital'] / seeds
        acc['net'] += r['net'] / seeds if up_won is not None else 0.0
        logs.append(r['fill_log'])
    out = dict(acc)
    out['net'] = out['net'] if up_won is not None else None
    roles = collections.Counter()
    for lg in logs:
        for _k, role, _s, _q, _p in lg:
            roles['OPEN' if role == 'OPEN' else 'IN_POS'] += 1 / seeds
            if role == 'TAKER':
                roles['TAKER'] += 1 / seeds
    out['roles'] = dict(roles)
    return out


class _SimpleAsController:
    """Gives SimpleStraddle the module-level decide() cls.simulate calls."""

    def __init__(self, pol):
        self.pol = pol

    def decide(self, **kw):
        kw.pop('last_fill_px', None)
        return self.pol.decide(**kw)


# ------------------------------------------------------------------------------------------- queue calibration
QBUCKETS = (0, 10, 50, 200, 1000, float('inf'))


def qbucket(q):
    if q is None or not np.isfinite(q):
        return 'NA'
    for lo, hi in zip(QBUCKETS[:-1], QBUCKETS[1:]):
        if lo <= q < hi:
            return '%g-%g' % (lo, hi)
    return 'NA'


def _side_arrays(applied, trades_norm, side):
    """Own-view arrays for buys on `side`: book times, own best bid/ask, qty-at-own-price matrix (101 x books),
    and trades as (t, own px index, seller flag, qty). UP: long bids; DOWN: long asks complemented."""
    nb = len(applied)
    T = np.array([b['exch'] for b in applied], dtype=np.int64)
    ob = np.full(nb, np.nan)
    oa = np.full(nb, np.nan)
    Q = np.zeros((101, nb))
    for k, b in enumerate(applied):
        bids = b['bids'] or {}
        asks = b['asks'] or {}
        if side == 'UP':
            own_b = bids
            if asks:
                oa[k] = min(asks)
        else:
            own_b = {round(1 - p, 2): q for p, q in asks.items()}
            if bids:
                oa[k] = round(1 - max(bids), 2)
        if own_b:
            ob[k] = max(own_b)
            for p, q in own_b.items():
                Q[int(round(p * 100)), k] = q
    tt = np.array([x['exch'] for x in trades_norm], dtype=np.int64)
    if side == 'UP':
        pidx = np.array([int(round(x['px'] * 100)) for x in trades_norm], dtype=np.int64)
        seller = np.array([x['aggr'] < 0 for x in trades_norm], dtype=bool)
    else:
        pidx = np.array([int(round((1 - x['px']) * 100)) for x in trades_norm], dtype=np.int64)
        seller = np.array([x['aggr'] > 0 for x in trades_norm], dtype=bool)
    qty = np.array([x['qty'] for x in trades_norm], dtype=float)
    o = np.argsort(tt, kind='stable')
    return T, ob, oa, Q, tt[o], pidx[o], seller[o], qty[o]


def _mid_after(T, omid, ns, sec):
    i = int(np.searchsorted(T, ns + int(sec * NS), side='right')) - 1
    return float(omid[i]) if i >= 0 and np.isfinite(omid[i]) else float('nan')


def virtual_queue_table(applied, trades_norm, start_ns, horizons=(5.5, 30.0, 120.0), grid_s=1.0, gaps=(0, 1, 2, 3),
                        sides=('UP', 'DOWN'), our_qty=0.07, entry_s=0.174, up_won=None):
    """Virtual post-only buys placed every grid_s in [0, 270) s at own_bid - gap ticks, live entry_s later (our median
    order latency), joining the BACK of the displayed queue Q. For each, the first time of each mechanism:
      consumed   seller-aggressor volume AT our price since we joined >= Q + our qty (queue progress, RiskAverse:
                 cancels ahead never advance us);
      through    a seller-aggressor trade BELOW our price (the price moved through our level: our level was emptied);
      cleared    the CLS 'cleared' book state: own best bid < our price or own best ask <= our price (may also happen
                 by cancels alone, which would NOT fill us);
    fill = min(consumed, through). Per horizon h: ra_fill, mechanism of the fill (first), cleared, trades/vol at our
    price, displayed-qty depletion at our price. -> list of dict rows (one per virtual order x horizon)."""
    out = []
    if not applied or not trades_norm:
        return out
    H = max(horizons)
    for side in sides:
        T, ob, oa, Q, tt, pidx, seller, qty = _side_arrays(applied, trades_norm, side)
        omid = (ob + oa) / 2
        won = None if up_won is None else float((side == 'UP') == up_won)
        t = 0.0
        while t < T_DECIDE_END:
            ns0 = start_ns + int((t + entry_s) * NS)
            i0 = int(np.searchsorted(T, ns0, side='right')) - 1
            t += grid_s
            if i0 < 0 or not np.isfinite(ob[i0]):
                continue
            i1 = int(np.searchsorted(T, ns0 + int(H * NS), side='right'))
            j0 = int(np.searchsorted(tt, ns0, side='right'))
            j1 = int(np.searchsorted(tt, ns0 + int(H * NS), side='right'))
            ts, ps, sl, qs = tt[j0:j1], pidx[j0:j1], seller[j0:j1], qty[j0:j1]
            for g in gaps:
                pi = int(round(ob[i0] * 100)) - g
                if pi <= 0:
                    continue
                px = pi / 100
                q0 = Q[pi, i0]
                at = sl & (ps == pi)
                cum = np.cumsum(np.where(at, qs, 0.0))
                kc = np.searchsorted(cum, q0 + our_qty - 1e-12)
                t_cons = ts[kc] if kc < len(ts) else None
                thr = np.nonzero(sl & (ps < pi))[0]
                t_thr = ts[thr[0]] if len(thr) else None
                bk = slice(i0 + 1, i1)
                clr = np.nonzero((ob[bk] < px - 1e-9) | (oa[bk] <= px + 1e-9))[0]
                t_clr = T[i0 + 1 + clr[0]] if len(clr) else None
                qrow = Q[pi, i0:i1]
                for h in horizons:
                    end = ns0 + int(h * NS)
                    c = t_cons is not None and t_cons <= end
                    th = t_thr is not None and t_thr <= end
                    first = None
                    if c or th:
                        first = 'consumed' if (c and (not th or t_cons <= t_thr)) else 'through'
                    tf = min(x for x in (t_cons if c else None, t_thr if th else None) if x is not None) if first else None
                    jh = int(np.searchsorted(ts, end, side='right'))
                    kh = int(np.searchsorted(T[i0:i1], end, side='right'))
                    dq = np.diff(qrow[:max(kh, 1)])
                    out.append(dict(t=t - grid_s, side=side, gap=g, Q=q0, qb=qbucket(q0), h=h,
                                    n_trades=int(at[:jh].sum()), vol=float(qs[:jh][at[:jh]].sum()),
                                    depletion=float(-dq[dq < 0].sum()), through=th, consumed=c,
                                    cleared=t_clr is not None and t_clr <= end, ra_fill=bool(c or th), mech=first,
                                    t_fill=(tf - ns0) / NS if tf is not None else None,
                                    mk30=_mid_after(T, omid, tf, 30) - px if tf is not None else None,
                                    mk_settle=(won - px) if tf is not None and won is not None else None))
    return out


def calib_table(rows):
    """Aggregate virtual orders -> {'gap|qb|h': dict(n, p_ra_fill, p_consumed_first, p_through_first, p_cleared,
    p_fill_given_cleared, hazard (constant-hazard MLE: fills / exposure s, exposure capped at h), trade/s, ...)}"""
    agg = collections.defaultdict(collections.Counter)
    for r in rows:
        for key in ((r['gap'], r['qb'], r['h']), (r['gap'], 'ALL', r['h'])):
            a = agg[key]
            a['n'] += 1
            a['fill'] += r['ra_fill']
            a['cons_first'] += r['mech'] == 'consumed'
            a['thr_first'] += r['mech'] == 'through'
            a['cleared'] += r['cleared']
            a['fill_and_cleared'] += r['ra_fill'] and r['cleared']
            a['trades'] += r['n_trades']
            a['vol'] += r['vol']
            a['depl'] += r['depletion']
            a['expo'] += r['t_fill'] if r['ra_fill'] and r.get('t_fill') is not None else r['h']
            a['Q'] += r['Q']
            if r['ra_fill'] and r['h'] == 30.0:
                for m in (r['mech'], 'any'):
                    if r.get('mk30') is not None and np.isfinite(r['mk30']):
                        a['mk30_' + m] += r['mk30']
                        a['n30_' + m] += 1
                    if r.get('mk_settle') is not None:
                        a['mks_' + m] += r['mk_settle']
                        a['ns_' + m] += 1
    out = {}
    for (g, qb, h), a in agg.items():
        n = a['n']
        out['%d|%s|%g' % (g, qb, h)] = dict(
            gap=g, qb=qb, h=h, n=n, p_ra_fill=a['fill'] / n, p_consumed_first=a['cons_first'] / n,
            p_through_first=a['thr_first'] / n, p_cleared=a['cleared'] / n,
            p_fill_given_cleared=a['fill_and_cleared'] / a['cleared'] if a['cleared'] else None,
            hazard_per_s=a['fill'] / a['expo'] if a['expo'] else None,
            hazard_consumed_per_s=a['cons_first'] / a['expo'] if a['expo'] else None,
            hazard_through_per_s=a['thr_first'] / a['expo'] if a['expo'] else None,
            mean_Q=a['Q'] / n, trades_per_s=a['trades'] / n / h, vol_per_s=a['vol'] / n / h,
            depletion_per_s=a['depl'] / n / h,
            **{'%s_%s' % (lab, m): (a[k + m] / a[c + m] if a[c + m] else None)
               for lab, k, c in (('mk30', 'mk30_', 'n30_'), ('mk_settle', 'mks_', 'ns_'))
               for m in ('consumed', 'through', 'any')})
    return out


LIFELINES = os.path.join(HERE, '..', '..', '..', 'reports', 'evidence', 'btc5m_lifelines_20261206', 'attempts.csv.gz')


def our_attempts(path=LIFELINES):
    """Our actual RESTING maker attempts from the canonical attempt table (scripts/l5_btc5m_eval/lifelines_fill/
    attempts.py): venue post-only rejections and taker orders excluded; gap = d_ticks, Q = queue_ahead (own-touch
    displayed size when joining the touch), lifetime = t_event, filled = FILL_*. Falls back to the STEP extraction
    below when the table is absent."""
    if os.path.exists(path):
        import pandas as pd
        d = pd.read_csv(path)
        d = d[(d.outcome != 'REJECT') & (~d.taker.astype(bool))]
        return [dict(slug=r.slug, date=r.slug[18:28], side=r.side, px=r.price, gap=int(r.d_ticks),
                     Q=(None if pd.isna(r.queue_ahead) else float(r.queue_ahead)) if int(r.d_ticks) == 0 else None,
                     life_s=float(r.t_event), filled=str(r.outcome).startswith('FILL'), t=r.t_place,
                     current_build=bool(r.current_build), role=r.role)
                for r in d.itertuples()]
    return _attempts_from_steps()


def _attempts_from_steps():
    """Our actual maker placements (122 current-build windows) from the STEP books: gap at placement, touch queue
    (own-side touch shares), lifetime to cancel/fill/end, filled. Same extraction as opening_plan/fillcal.py. If the
    canonical attempt table reports/evidence/btc5m_lifelines_20261206/attempts.csv.gz exists it should be preferred
    (it carries venue rejection status); this extraction cannot see post-only rejections (~32.5% per cls.py)."""
    import data
    f = data.f
    FW, STEPS, WIN, UPW = data.load()
    out = []
    for slug in WIN:
        rows = STEPS[slug]
        fill_step, cancel_step = {}, {}
        for k, r in enumerate(rows):
            for s, q, p, oid in json.loads(r['fills'] or '[]'):
                fill_step.setdefault(oid, k)
            for c in json.loads(r['cancelled'] or '[]'):
                cancel_step.setdefault(c[-1] if isinstance(c, list) else c, k)
        for k, r in enumerate(rows):
            b, a = f(r['bid']), f(r['ask'])
            if b is None or a is None:
                continue
            for x in json.loads(r['placed'] or '[]'):
                if len(x) < 4:
                    continue
                side, px, oid = x[0], float(x[1]), x[3]
                ob = b if side == 'UP' else round(1 - a, 4)
                qt = f(r['bid_shares']) if side == 'UP' else f(r['ask_shares'])
                gap = round((ob - px) / TICK)
                end = min(fill_step.get(oid, 10 ** 9), cancel_step.get(oid, 10 ** 9) + 1, len(rows) - 1)
                life = max(0.0, f(rows[end]['t']) - f(r['t'])) if end < len(rows) else None
                out.append(dict(slug=slug, date=slug[18:28], side=side, px=px, gap=gap, Q=qt if gap == 0 else None,
                                life_s=life, filled=oid in fill_step, t=f(r['t'])))
    return out


def apply_calibration(attempts, table, horizons=(5.5, 30.0, 120.0)):
    """Predict P(fill within lifetime) for each attempt from a tape table (RA fill, nearest horizon >= lifetime,
    gap 0 by queue bucket, deeper gaps by gap marginal). -> summary by gap with predicted vs actual fills."""
    by = collections.defaultdict(lambda: [0, 0.0, 0, 0.0])   # n, pred, actual, brier
    for x in attempts:
        if x['gap'] < 0 or x['life_s'] is None:
            continue
        g = min(x['gap'], 3)
        h = next((hh for hh in horizons if hh >= x['life_s']), horizons[-1])
        key = '%d|%s|%g' % (g, qbucket(x['Q']) if g == 0 and x['Q'] is not None else 'ALL', h)
        row = table.get(key) or table.get('%d|ALL|%g' % (g, h))
        if row is None:
            continue
        p = row['p_ra_fill']
        a = by['gap%d' % g]
        a[0] += 1
        a[1] += p
        a[2] += x['filled']
        a[3] += (p - x['filled']) ** 2
    out = {k: dict(n=v[0], predicted=v[1], actual=v[2], brier=v[3] / v[0] if v[0] else None) for k, v in by.items()}
    # censoring-aware comparison (lifetime ends AT the fill for filled orders, so the per-horizon prediction above
    # is biased toward over-prediction): constant-hazard MLE fills / exposure-seconds vs the tape's implied hazard
    haz = collections.defaultdict(lambda: [0, 0.0])
    for x in attempts:
        if x['gap'] < 0 or x['life_s'] is None:
            continue
        g = min(x['gap'], 3)
        for key in ('gap%d|ALL' % g,) + (('gap0|%s' % qbucket(x['Q']),) if g == 0 and x['Q'] is not None else ()):
            haz[key][0] += bool(x['filled'])
            haz[key][1] += max(x['life_s'], 0.5)
    for key, (n1, expo) in sorted(haz.items()):
        g, qb = key.split('|')
        row = {}
        t = table.get('%s|%s|%g' % (g[3:], qb, horizons[-1]))
        if t is not None:
            row = dict(tape_n=t['n'], tape_mean_Q=t.get('mean_Q'), tape_hazard_per_s=t.get('hazard_per_s'),
                       tape_hazard_consumed_per_s=t.get('hazard_consumed_per_s'),
                       tape_hazard_through_per_s=t.get('hazard_through_per_s'),
                       tape_share_through=(t['p_through_first'] / t['p_ra_fill']) if t['p_ra_fill'] else None)
        out['hazard_' + key] = dict(fills=n1, exposure_s=expo, actual_hazard_per_s=n1 / expo if expo else None, **row)
    return out


def km_fill(attempts, at=(5.5, 11.0, 30.0)):
    """Kaplan-Meier P(filled by tau) from attempts (event = fill at life_s; censored at cancel / expiry)."""
    d = sorted((max(x['life_s'], 0.0), bool(x['filled'])) for x in attempts if x['life_s'] is not None)
    n = len(d)
    S, out, i = 1.0, {}, 0
    taus = list(at)
    for k, (t, e) in enumerate(d):
        while taus and t > taus[0]:
            out['F_%g' % taus.pop(0)] = 1 - S
        if e:
            S *= 1 - 1 / (n - k)
    for tau in taus:
        out['F_%g' % tau] = 1 - S
    out['n'] = n
    return out


def km_compare(attempts, table):
    """Actual (KM over our attempts) vs tape P(fill by h) at h = 5.5 / 30 s, by gap and touch-queue bucket."""
    groups = collections.defaultdict(list)
    for x in attempts:
        if x['gap'] < 0 or x['life_s'] is None:
            continue
        g = min(x['gap'], 3)
        groups['%d|ALL' % g].append(x)
        if g == 0 and x['Q'] is not None:
            groups['0|%s' % qbucket(x['Q'])].append(x)
    out = {}
    for key, xs in sorted(groups.items()):
        km = km_fill(xs)
        row = dict(actual_n=km['n'], actual_F_5_5=km['F_5.5'], actual_F_11=km['F_11'], actual_F_30=km['F_30'])
        for h in (5.5, 30.0):
            t = table.get('%s|%g' % (key, h))
            if t:
                row['tape_F_%g' % h] = t['p_ra_fill']
                row['tape_consumed_first_%g' % h] = t['p_consumed_first']
                row['tape_through_first_%g' % h] = t['p_through_first']
                row['tape_n'] = t['n']
        out[key] = row
    return out


def attempt_summary(attempts, horizons=(5.5, 30.0, 120.0)):
    """Actual fill rate of our resting maker attempts by (gap, touch-queue bucket, lifetime bucket): the target the
    tape-derived table must predict."""
    agg = collections.defaultdict(lambda: [0, 0])
    for x in attempts:
        if x['gap'] < 0 or x['life_s'] is None:
            continue
        g = min(x['gap'], 3)
        h = next((hh for hh in horizons if hh >= x['life_s']), 'gt%g' % horizons[-1])
        for key in ('%d|%s|%s' % (g, qbucket(x['Q']) if g == 0 and x['Q'] is not None else 'ALL', h),
                    '%d|ALL|ALL' % g):
            agg[key][0] += 1
            agg[key][1] += bool(x['filled'])
    return {k: dict(n=v[0], filled=v[1], rate=v[1] / v[0]) for k, v in sorted(agg.items())}


# ------------------------------------------------------------------------------------------- reporting
def pct(xs, q):
    return float(np.percentile(xs, q)) if len(xs) else None


def agg_hbt(results):
    n = len(results)
    fl = [f for r in results for f in r['fill_log']]
    settled = [r for r in results if r['net'] is not None]
    cap = sum(r['capital'] for r in settled)
    net = sum(r['net'] for r in settled)
    mk = [f for f in fl if not f['taker']]
    ttf = [f['t_fill'] - f['t_place'] for f in mk]

    def mo(key):
        v = [(f[key] - f['p']) for f in mk if f.get(key) is not None and np.isfinite(f[key])]
        return float(np.mean(v)) if v else None
    stl = [(f['settle'] - f['p']) * f['q'] for f in mk if f['settle'] is not None]
    usd = [f['p'] * f['q'] for f in mk if f['settle'] is not None]
    return dict(windows=n, fills_w=len(fl) / n if n else 0,
                open_fills_w=sum(f['role'] == 'OPEN' for f in fl) / n if n else 0,
                inpos_fills_w=sum(f['role'] != 'OPEN' for f in fl) / n if n else 0,
                taker_fills_w=sum(f['taker'] for f in fl) / n if n else 0,
                subs_w=sum(r['subs'] for r in results) / n if n else 0,
                rejected_w=sum(r['rejected'] for r in results) / n if n else 0,
                ttf_p10=pct(ttf, 10), ttf_p50=pct(ttf, 50), ttf_p90=pct(ttf, 90),
                markout_m0=mo('m0'), markout_5s=mo('m5'), markout_30s=mo('m30'),
                markout_settle_per_usd=sum(stl) / sum(usd) if usd else None,
                capital_w=cap / len(settled) if settled else None, net_w=net / len(settled) if settled else None,
                net_per_usd=net / cap if cap else None, settled_windows=len(settled))


def run_windows(windows, policy_kind, root, queues, latencies, cls_models, seeds, log=print):
    """windows: list of (slug, l2, trades, settle_up or None). -> dict of results."""
    pol, P = load_policy(policy_kind, root)
    C_cls = _SimpleAsController(pol) if policy_kind == 'simple' else pol
    prepared = []
    for slug, l2, tr, up in windows:
        start = int(np.datetime64('%sT%s:%s:00' % (slug[-16:-6], slug[-5:-3], slug[-3:-1]), 'ns').astype(np.int64))
        ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * NS, t_to_ns=start + 330 * NS)
        path = Path(applied)
        lab = 'GIVEN'
        if up is None:
            ltp = float(tr.sort_values('timestamp', kind='stable').price.iloc[-1]) if tr is not None and len(tr) else None
            up, lab = infer_settlement(path, start, ltp)
        prepared.append(dict(slug=slug, ev=ev, rep=rep, applied=applied, path=path, start=start, up=up, lab=lab,
                             steps=step_rows(path, start), trades=A.normalize_trades(tr, 'UP') if tr is not None else []))
    res = {'adapter': [dict(slug=p['slug'], settle=p['lab'], up_won=p['up'],
                            **{k: v for k, v in p['rep'].items()}) for p in prepared]}
    for q in queues:
        for lat in latencies:
            t0 = time.time()
            rs = [run_hbt(p['ev'], p['start'], pol, P, p['up'], p['path'], queue=q, latency=lat) for p in prepared]
            res['HBT_%s_%s' % (q, lat)] = dict(agg_hbt(rs), per_window=[dict(slug=p['slug'], fills=r['fills'],
                                                net=r['net'], capital=r['capital']) for p, r in zip(prepared, rs)])
            log('HBT %-4s %-4s %s (%.1fs)' % (q, lat, fmt(res['HBT_%s_%s' % (q, lat)]), time.time() - t0))
    for m in cls_models:
        rs = [run_cls(C_cls, P, p['steps'], p['up'], m, seeds=seeds, key=p['slug']) for p in prepared]
        settled = [r for r in rs if r['net'] is not None]
        cap = sum(r['capital'] for r in settled)
        res['CLS_' + m] = dict(windows=len(rs), fills_w=sum(r['fills'] for r in rs) / len(rs),
                               open_fills_w=sum(r['roles'].get('OPEN', 0) for r in rs) / len(rs),
                               inpos_fills_w=sum(r['roles'].get('IN_POS', 0) for r in rs) / len(rs),
                               taker_fills_w=sum(r['roles'].get('TAKER', 0) for r in rs) / len(rs),
                               capital_w=cap / len(settled) if settled else None,
                               net_w=sum(r['net'] for r in settled) / len(settled) if settled else None,
                               net_per_usd=sum(r['net'] for r in settled) / cap if cap else None)
        log('CLS %-11s %s' % (m, fmt(res['CLS_' + m])))
    # (c)/(d) microprice on the tape's own maker fills (RA/OBS run): adverse-selection prediction and selection
    import pandas as pd
    import microprice_ofi as M
    rs = [run_hbt(p['ev'], p['start'], pol, P, p['up'], p['path'], queue='RA', latency='OBS') for p in prepared]
    fl = [dict(f, date=p['slug'][-16:-6]) for p, r in zip(prepared, rs) for f in r['fill_log']
          if not f['taker'] and f['settle'] is not None and np.isfinite(f['sig_place'])]
    dates = sorted({f['date'] for f in fl})
    if len(dates) >= 2:
        att = pd.DataFrame(dict(date=[f['date'] for f in fl], sig_micro=[f['sig_place'] for f in fl], filled=True,
                                won_side=[bool(f['settle']) for f in fl], fill_px=[f['p'] for f in fl],
                                filled_qty=[f['q'] for f in fl]))
        att['pnl'] = att.filled_qty * (att.won_side.astype(float) - att.fill_px)
        att['usd'] = att.filled_qty * att.fill_px
        res['microprice_on_hbt_fills'] = dict(test_from=dates[-1], c_markout=M.eval_markout(att, dates[-1]),
                                              d_selection=M.eval_selection(att, dates[-1]))
    # queue-depletion calibration on this tape
    vrows = []
    for p in prepared:
        vrows += virtual_queue_table(p['applied'], p['trades'], p['start'], up_won=p['up'])
    res['queue_table'] = calib_table(vrows)
    return res


def fmt(r):
    g = lambda k, f='%.2f': (f % r[k]) if r.get(k) is not None else 'NA'
    return ('fills/w %s (open %s, in-pos %s, taker %s) ttf p50 %s s | markout m0 %s 5s %s 30s %s settle/$ %s | '
            'capital/w %s net/w %s net/$ %s' % (
                g('fills_w'), g('open_fills_w'), g('inpos_fills_w'), g('taker_fills_w'), g('ttf_p50', '%.1f'),
                g('markout_m0', '%+.4f'), g('markout_5s', '%+.4f'), g('markout_30s', '%+.4f'),
                g('markout_settle_per_usd', '%+.3f'), g('capital_w', '%.4f'), g('net_w', '%+.5f'),
                g('net_per_usd', '%+.4f')))


def pmdata_windows(root_dir):
    """data/pmdata/{l2,trades}/{date}/{slug}.parquet -> list of (slug, l2, trades, None)."""
    import glob
    import pandas as pd
    out = []
    for p in sorted(glob.glob(os.path.join(root_dir, 'l2', '*', '*.parquet'))):
        date, slug = p.split(os.sep)[-2], os.path.basename(p)[:-8]
        tp = os.path.join(root_dir, 'trades', date, slug + '.parquet')
        out.append((slug, pd.read_parquet(p), pd.read_parquet(tp) if os.path.exists(tp) else None, None))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('mode', choices=('smoke', 'pmdata'))
    ap.add_argument('--dir', default=os.path.join(HERE, '..', '..', '..', 'data', 'pmdata'))
    ap.add_argument('--policy', default=None, choices=('simple', 'controller'))
    ap.add_argument('--controller-root')
    ap.add_argument('--queues', default=','.join(QUEUES))
    ap.add_argument('--latencies', default=','.join(LATENCIES))
    ap.add_argument('--seeds', type=int, default=10)
    ap.add_argument('--windows', type=int, default=6)
    ap.add_argument('--json')
    a = ap.parse_args()
    policy = a.policy or ('controller' if a.controller_root else 'simple')
    if a.mode == 'smoke':
        import synth_tape
        W = [(s, l2, tr, info['settle_up']) for d, sd in (('2026-11-10', 7), ('2026-11-11', 8))
             for s, l2, tr, info in synth_tape.day(d, n=max(1, a.windows // 2), seed=sd, inject=True)]
        print('SYNTHETIC TAPE (not market data): %d windows, policy %s' % (len(W), policy))
    else:
        W = pmdata_windows(a.dir)
        print('PMData tape: %d market-days, policy %s' % (len(W), policy))
    models = [m for m in CLS_MODELS if m != 'HAZARD' or os.path.exists(HAZARD_MODEL)]
    res = run_windows(W, policy, a.controller_root, a.queues.split(','), a.latencies.split(','), models, a.seeds)
    att = our_attempts()
    res['attempts_actual'] = attempt_summary(att)
    res['attempts_applied'] = apply_calibration(att, res['queue_table'])
    res['attempts_km_vs_tape'] = km_compare(att, res['queue_table'])
    print('KM actual vs tape P(fill by h):')
    for k, v in res['attempts_km_vs_tape'].items():
        print('  %-12s %s' % (k, json.dumps({a: (round(b, 3) if isinstance(b, float) else b) for a, b in v.items()})))
    print('our resting attempts (actual):', json.dumps({k: v for k, v in res['attempts_actual'].items()
                                                         if k.endswith('|ALL|ALL')}))
    print('tape-table prediction for our attempts%s:' % (' (SYNTHETIC TABLE: plumbing only, no meaning)'
                                                        if a.mode == 'smoke' else ''),
          json.dumps(res['attempts_applied']))
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)), exist_ok=True)
        with open(a.json, 'w') as fh:
            json.dump(res, fh, indent=1, default=float)


if __name__ == '__main__':
    main()
