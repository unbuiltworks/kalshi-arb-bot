"""Replay harness: the EXISTING controller `decide()` (src/l5_btc5m_controller.py) stepped over a recorded book,
with a simulated venue. No new controller: parameters are resolved through the executor's own
`Btc5mExecutor.effective_params()` from the live variable set, then the behaviour-probe grants the live campaigns
ran under (`with_ev_waiver`, `with_completion_taker`) are attached exactly as `Btc5mExecutor.step` attaches them.
Only window-POSITION parameters are scaled by window length (see `SCALED`).

Simulated venue (all three models share it):
  * steps every STEP_S from FIRST_STEP_S until window_s - CANCEL_LEAD_S (the runner's loop); then cancel all;
  * a PLACE is live LAT_PLACE_S after its step; a post-only order that would cross the book is refused
    (auth_post_only_guard); a non-post-only order (completion cross / recovery taker) fills at once against the
    displayed touch, walking visible rungs up to its limit, taker fee FEE_COEF*p*(1-p), remainder cancelled;
  * a CANCEL is terminal LAT_CANCEL_S after its step and the order can fill until then; a PLACE in the same step as a
    CANCEL is refused (executor CANCEL_PENDING) and comes back next step; at most MAX_LIVE working orders;
  * fill models for a resting maker BUY (own-price convention: UP bid p rests at YES bid p; DOWN bid q rests at YES
    ask 1-q):
      BACK    queue ahead = displayed size at our level when we join (0 if we improve the touch); reduced by signed
              prints AT our level (UP: taker SELL at p; DOWN: taker BUY at 1-q) and capped by the displayed level
              size as it shrinks; the excess of a print over the queue fills us. Plus a definite fill when a print
              goes THROUGH our level or the book's opposite touch reaches our price (YES ask <= p / YES bid >= 1-q).
      FRONT   as BACK with queue ahead = 0 always.
      THROUGH only the definite book fill (opposite touch at/through our price), checked on step snapshots only --
              the one model that also runs on the BTC5m step-log books, which carry no trades.
Labels: every figure is a REPLAY of hypothetical orders on a recorded book. Nothing here is a fill of ours."""
import os, sys, json, math, collections, dataclasses
from decimal import Decimal as D

CTRL_ROOT = os.environ.get('L5_CTRL_ROOT', '/home/user/wt-navd')      # 8f2cbe6f6, branch l5-btc5m-no-avg-down
sys.path.insert(0, CTRL_ROOT)

#: the live BTC5m set: L5_BTC5M_EFFECTIVE_CONFIG (5 Dec) + the campaign arm sets (no credentials)
LIVE_ENV = {
    'L5_BTC5M_CONTROLLER': 'ON', 'L5_BTC5M_ENTRY_MODE': 'STRADDLE', 'L5_BTC5M_STRADDLE_PRICE': '0.08', 'L5_BTC5M_CLIP_USD': '0.05',
    'L5_BTC5M_MAX_RESTING_ENTRIES': '4', 'L5_ACCOUNT_MAX_EXPOSURE_USD': '10.00',
    'L5_BTC5M_STRADDLE_REPEAT': 'YES', 'L5_BTC5M_STRADDLE_MAX_SIDE_USD': '0.30',
    'L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD': '0.10', 'L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD': '0.20',
    'L5_BTC5M_STRADDLE_BOOK_RELATIVE': 'YES', 'L5_BTC5M_STRADDLE_JOIN_TICKS': '0',
    'L5_BTC5M_STRADDLE_PAIR_CEILING': '0.99', 'L5_BTC5M_STRADDLE_FILL_MODEL': 'UNMEASURED_DISCOVERY_AUTHORIZED',
    'L5_BTC5M_STRADDLE_REQUOTE_TICKS': '2', 'L5_BTC5M_STRADDLE_LEG_MAX_AGE_S': '240',
    'L5_BTC5M_COMPLETION_PAIR_COST': '0.96', 'L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST': '0.96',
    'L5_BTC5M_STRADDLE_PAYOFF_SIZING': 'ON', 'L5_BTC5M_STRADDLE_UNIFIED_SIZING': 'ON',
    'L5_BTC5M_STRADDLE_STOP_ADD_BELOW_COST': 'ON', 'L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD': '0.02',
    'L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD': '0.01', 'L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE': 'YES',
    'L5_BTC5M_STRADDLE_RECOVERY_MODE': 'MAKER', 'L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT': 'YES',
    'L5_BTC5M_TAKER_COMPLETION': 'YES', 'L5_BTC5M_TAKER_COMPLETION_MAX_USD': '0.10',
    'L5_BTC5M_TAKER_FEE_COEF_FLOOR': '0.11', 'L5_BTC5M_TAKER_MIN_MARGIN': '0.01',
    'L5_BTC5M_TAKER_SLIPPAGE_TICKS': '1', 'L5_LATE_FAVORITE': 'OFF',
}
CONFIGS = {
    'a_guard_lock': {'L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL': '0'},
    'b_guard_cutoff_lock': {'L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL': '0', 'L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S': '180'},
    'c_lock': {},
}
#: window-position parameters (seconds into / within a 300 s window); everything else is unchanged
SCALED = ('window_s', 'no_new_entry_after_s', 'straddle_leg_max_age_s', 'straddle_extend_cutoff_s',
          'straddle_recovery_stop_s', 'straddle_recovery_maker_wait_s')
STEP_S, FIRST_STEP_S, CANCEL_LEAD_S = 5.5, 3.5, 30.0
LAT_PLACE_S, LAT_CANCEL_S, MAX_LIVE = 0.3, 0.5, 2
FEE_COEF, TICK = 0.095, 0.01
EPS = 1e-9


def params_for(config, window_s):
    for k in list(os.environ):
        if k.startswith('L5_BTC5M_') or k in ('L5_ACCOUNT_MAX_EXPOSURE_USD', 'L5_LATE_FAVORITE'):
            del os.environ[k]
    os.environ.update(LIVE_ENV); os.environ.update(CONFIGS[config])
    from src import l5_btc5m_controller as C, l5_btc5m_execution as X
    import tempfile
    ex = X.Btc5mExecutor(None, os.path.join(tempfile.mkdtemp(), 'ledger.json'))
    p = ex.effective_params('0.60')
    p = C.with_completion_taker(C.with_ev_waiver(p))
    f = window_s / 300.0
    over = {}
    for k in SCALED:
        v = getattr(p, k)
        if v is not None: over[k] = type(v)(v * f) if not isinstance(v, D) else v * D(str(f))
    return dataclasses.replace(p, **over), C


class Order:
    __slots__ = ('id', 'side', 'px', 'qty', 'left', 'post_only', 'reason', 'placed', 'active', 'cancel_at',
                 'q_ahead', 'joined', 'filled', 'cost', 'mid_send', 'fee')

    def __init__(self, i, side, px, qty, post_only, reason, t, mid):
        self.id, self.side, self.px, self.qty, self.left = i, side, px, qty, qty
        self.post_only, self.reason, self.placed, self.active = post_only, reason, t, t + LAT_PLACE_S
        self.cancel_at, self.q_ahead, self.joined = None, None, False
        self.filled, self.cost, self.mid_send, self.fee = 0.0, 0.0, mid, 0.0


def level_size(book, side, px):
    """displayed size at OUR level: UP bid px = YES bid px; DOWN bid px = YES ask 1-px"""
    if side == 'UP':
        for p, q in book['bids']:
            if abs(p - px) < 1e-6: return q
        return None
    a = round(1 - px, 2)
    for p, q in book['asks']:
        if abs(p - a) < 1e-6: return q
    return None


def improves(book, side, px):
    return px > book['bid'] + 1e-6 if side == 'UP' else (1 - px) < book['ask'] - 1e-6


def crossed(book, side, px):
    """the opposite touch is at/through our price: a resting order there is certainly consumed"""
    return book['ask'] <= px + 1e-6 if side == 'UP' else book['bid'] >= (1 - px) - 1e-6


class Sim:
    def __init__(self, params, C, model, window_s, campaign):
        self.P, self.C, self.model, self.ws = params, C, model, window_s
        self.inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
        self.orders, self.done, self.fills, self.n = [], [], [], 0
        self.last_px = {}
        self.campaign = campaign
        self.book = None
        self.why = collections.Counter()
        self.refused = collections.Counter()

    # ------------------------------------------------------------- venue
    def fill(self, o, q, px, t, kind):
        q = min(q, o.left)
        if q <= EPS: return
        o.left -= q; o.filled += q; o.cost += q * px
        fee = 0.0 if o.post_only else FEE_COEF * px * (1 - px) * q
        o.fee += fee
        self.inv[o.side][0] += q; self.inv[o.side][1] += q * px
        self.last_px[o.side] = px
        self.fills.append({'t': t, 'side': o.side, 'p': px, 'q': q, 'fee': fee, 'reason': o.reason,
                           'maker': o.post_only, 'how': kind, 'order': o.id})

    def on_book(self, t, book, definite=True):
        self.book = book
        for o in self.orders:
            if o.left <= EPS or t < o.active or (o.cancel_at is not None and t >= o.cancel_at): continue
            if not o.joined:
                o.joined = True
                if self.model == 'BACK':
                    o.q_ahead = 0.0 if improves(book, o.side, o.px) else level_size(book, o.side, o.px)
                else:
                    o.q_ahead = 0.0
            if definite and crossed(book, o.side, o.px):
                self.fill(o, o.left, o.px, t, 'BOOK_THROUGH'); continue
            if self.model == 'BACK':
                s = level_size(book, o.side, o.px)
                if s is not None:
                    o.q_ahead = s if o.q_ahead is None else min(o.q_ahead, s)

    def on_trade(self, t, px, qty, d):
        if self.model == 'THROUGH': return
        for o in self.orders:
            if o.left <= EPS or t < o.active or (o.cancel_at is not None and t >= o.cancel_at) or not o.joined:
                continue
            if o.side == 'UP':
                if d != 'sell': continue
                lvl = o.px; at = abs(px - lvl) < 1e-6; thru = px < lvl - 1e-6
            else:
                if d != 'buy': continue
                lvl = round(1 - o.px, 2); at = abs(px - lvl) < 1e-6; thru = px > lvl + 1e-6
            if thru:
                self.fill(o, o.left, o.px, t, 'PRINT_THROUGH'); continue
            if not at: continue
            if o.q_ahead is None:          # level not yet seen displayed: back of whatever printed
                o.q_ahead = 0.0 if self.model == 'FRONT' else qty
            over = qty - o.q_ahead
            o.q_ahead = max(0.0, o.q_ahead - qty)
            if over > EPS: self.fill(o, over, o.px, t, 'PRINT_QUEUE')

    def expire(self, t):
        keep = []
        for o in self.orders:
            if o.left <= EPS or (o.cancel_at is not None and t >= o.cancel_at): self.done.append(o)
            else: keep.append(o)
        self.orders = keep

    # ------------------------------------------------------------- controller
    def resting(self, t):
        return [{'id': o.id, 'side': o.side, 'price': '%.2f' % o.px, 'qty': repr(round(o.left, 6)),
                 'age_s': max(0.0, t - o.placed), 'reason': o.reason, 'cancel_pending': o.cancel_at is not None}
                for o in self.orders if o.left > EPS]

    def inventory(self):
        return {s: {'qty': repr(round(q, 6)), 'cost': repr(round(c, 6))} for s, (q, c) in self.inv.items() if q > EPS}

    def recovery_history(self, t):
        rows = [o for o in self.orders + self.done if o.reason == self.C.RECOVERY_REASON]
        return {'maker_sent': sum(1 for o in rows if o.post_only), 'taker_sent': sum(1 for o in rows if not o.post_only),
                'filled_qty': repr(round(sum(o.filled for o in rows), 6)),
                'filled_usd': repr(round(sum(o.cost for o in rows), 6)),
                'first_age_s': (t - min(o.placed for o in rows)) if rows else None,
                'campaign': self.campaign.view()}

    def step(self, t, book, age):
        C = self.C
        self.expire(t)
        bk = {'bid': '%.2f' % book['bid'], 'ask': '%.2f' % book['ask'], 'age_s': age,
              'bid_shares': repr(book['bids'][0][1]) if book['bids'] else None,
              'ask_shares': repr(book['asks'][0][1]) if book['asks'] else None} if book else None
        lp = {s: D('%.2f' % v) for s, v in self.last_px.items() if self.inv[s][0] > EPS} \
            if self.P.straddle_no_avg_down_tol is not None else None
        dec = C.decide(book=bk, t_in_window_s=t, inventory=self.inventory(), resting=self.resting(t),
                       params=self.P, p_up=None, p_source=None, p_age_s=None, loss_room_usd='10',
                       recovery_history=(self.recovery_history(t) if self.P.straddle_recovery_mode != C.RECOVERY_OFF
                                         else None), last_fill_px=lp)
        self.why[dec['why']] += 1
        cancelled = False
        byid = {o.id: o for o in self.orders}
        for op in dec['orders']:
            if op['op'] == 'CANCEL' and op['id'] in byid and byid[op['id']].cancel_at is None:
                byid[op['id']].cancel_at = t + LAT_CANCEL_S; cancelled = True
        for op in dec['orders']:
            if op['op'] != 'PLACE': continue
            if cancelled or any(o.cancel_at is not None for o in self.orders):
                self.refused['CANCEL_PENDING'] += 1; continue
            if len([o for o in self.orders if o.left > EPS]) >= MAX_LIVE:
                self.refused['MAX_LIVE_ORDERS'] += 1; continue
            side, px, qty = op['side'], float(op['price']), float(op['qty'])
            if book is None or qty <= EPS: self.refused['NO_BOOK'] += 1; continue
            mid = (book['bid'] + book['ask']) / 2
            post = op.get('post_only', True) is not False
            if post and crossed(book, side, px):
                self.refused['POST_ONLY_WOULD_CROSS'] += 1; continue
            self.n += 1
            o = Order(self.n, side, px, qty, post, op.get('reason'), t, mid if side == 'UP' else 1 - mid)
            if not post:
                self.taker(o, book, t)
                o.cancel_at = t                     # immediate-or-cancel remainder
                self.done.append(o); continue
            self.orders.append(o)

    def taker(self, o, book, t):
        if o.px * o.left > 0.10 + 1e-9: o.left = 0.10 / o.px     # TAKER_COMPLETION_MAX_USD
        lv = book['asks'] if o.side == 'UP' else [(round(1 - p, 2), q) for p, q in book['bids']]
        for p, q in lv:
            if p > o.px + 1e-6 or o.left <= EPS: break
            self.fill(o, min(q, o.left), p, t, 'TAKER')

    def close(self, t):
        for o in self.orders:
            if o.cancel_at is None: o.cancel_at = t + LAT_CANCEL_S


class Campaign:
    """recovery campaign guards (`Btc5mExecutor.recovery_campaign`), one campaign per 2-hour UTC block"""
    def __init__(self): self.rows = []; self.block = None

    def start_window(self, w0):
        b = int(w0 // 7200)
        if b != self.block: self.block, self.rows = b, []

    def add(self, orders, up_won):
        for o in orders:
            if o.reason == 'STRADDLE_RECOVERY' and o.filled > EPS:
                pay = o.filled if (o.side == 'UP') == up_won else 0.0
                self.rows.append((pay - o.cost - o.fee, o.cost + o.fee - o.mid_send * o.filled))

    def view(self):
        return {'episodes': len(self.rows), 'locked_loss_usd': repr(round(max(0.0, -sum(r[0] for r in self.rows)), 6)),
                'expected_cost_usd': repr(round(sum(r[1] for r in self.rows), 6))}


def split_matched(fills, up):
    """FIFO matched-pair and residual P&L (same convention as scripts/l5_btc5m_eval/residual_paths/replay.py)"""
    Q = {'UP': [], 'DOWN': []}; m = 0.0
    for f in fills:
        s, q, p = f['side'], f['q'], f['p']; o = 'DOWN' if s == 'UP' else 'UP'
        while q > EPS and Q[o]:
            k = min(q, Q[o][0][0]); m += k * (1 - p - Q[o][0][1]); Q[o][0][0] -= k; q -= k
            if Q[o][0][0] <= EPS: Q[o].pop(0)
        if q > EPS: Q[s].append([q, p])
    r = sum(q * ((1 if (s == 'UP') == up else 0) - p) for s in Q for q, p in Q[s])
    return m, r


def run_window(events, params, C, model, window_s, up_won, campaign, step_times=None, w0=0.0):
    """events: time-sorted ('L', t, book) / ('T', t, px, qty, dir), t in seconds into the window"""
    sim = Sim(params, C, model, window_s, campaign)
    stop = window_s - CANCEL_LEAD_S
    steps = step_times if step_times is not None else \
        [FIRST_STEP_S + k * STEP_S for k in range(int((stop - FIRST_STEP_S) / STEP_S) + 1)]
    steps = [s for s in steps if s < stop]
    i, last_book, last_bt = 0, None, None
    step_books = model == 'THROUGH'
    for ts in steps + [stop]:
        while i < len(events) and events[i][1] <= ts:
            e = events[i]; i += 1
            if e[0] == 'L':
                last_book, last_bt = e[2], e[1]
                if not step_books and e[2] is not None: sim.on_book(e[1], e[2])
            else:
                sim.on_trade(e[1], e[2], e[3], e[4])
        if step_books and last_book is not None: sim.on_book(ts, last_book)
        if ts >= stop:
            sim.close(ts); break
        age = None if last_bt is None else ts - last_bt
        #: the recorder samples a continuous book in ~4 s bursts; a sampling gap is not a stale venue book
        bk = last_book if (last_book is not None and age <= 20.0) else None
        sim.step(ts, bk, 0.2 if bk is not None else None)
    # cancels in flight can still fill until terminal
    end = stop + LAT_CANCEL_S
    while i < len(events) and events[i][1] <= end:
        e = events[i]; i += 1
        if e[0] == 'L':
            if e[2] is not None: sim.on_book(e[1], e[2])
        else: sim.on_trade(e[1], e[2], e[3], e[4])
    sim.expire(1e18)
    campaign.add(sim.done, up_won)
    q_up, c_up = sim.inv['UP']; q_dn, c_dn = sim.inv['DOWN']
    cost = c_up + c_dn; fees = sum(f['fee'] for f in sim.fills)
    payoff = q_up if up_won else q_dn
    m, r = split_matched(sim.fills, up_won)
    return {'settled': payoff - cost - fees, 'matched': m, 'residual': r, 'fees': fees, 'capital': cost,
            'q_up': q_up, 'q_dn': q_dn, 'matched_ct': min(q_up, q_dn), 'n_fills': len(sim.fills),
            'fills': sim.fills, 'why': dict(sim.why), 'refused': dict(sim.refused), 'up_won': up_won}
