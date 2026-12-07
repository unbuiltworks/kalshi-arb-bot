"""BTC5m every-second maker-to-profit-locking-taker experiment. HYPOTHETICAL historical replay; pure (no I/O).

One narrow question, not a variant search: resting maker bids `offset` ticks (1 or 2) BELOW the best bid on BOTH
sides, as MAKER_ONLY versus with a selective TAKER on the stranded side that is sent only when the full inventory
payoff vector (src/l5_payoff_optimizer) says a positive floor is executable on the displayed opposite asks.

Evaluated at all 300 one-second marks plus every book and fill event, using only the book state at or before
the evaluation time. Order actions (post, cancel, take) take effect `latency_s` later:
  * maker order: joins the queue behind the displayed size (re-read when it becomes active); a re-price is a
    cancel-replace -- the old order stays fillable until the cancel lands (CANCEL RACE fills are counted);
  * taker order: marketable limit; fills against the ACTUAL ask ladder at arrival, level by level up to the
    limit and the remaining displayed size (our own earlier takes are deducted from that price level for the rest
    of the window: no impact model, no double use of displayed size); may fill partially or not at all;
  * fees: taker theta * sum(q p (1-p)), cent-rounded per order (MODELLED); maker 0; no rebates / rewards.

Queue / tie bounds (both always reported):
  CONS  trade before book at equal exchange timestamps (the adapter contract: the tied book is post-trade);
        size that disappears from our level without a trade is assumed to have been BEHIND us;
  OPT   book before trade at equal timestamps (the tied book is assumed pre-trade); unexplained size
        reductions at our level are assumed to have been AHEAD of us.
An authoritative sequence field, when the tape has one, fixes the tie order for both; the queue assumption then
remains the only difference.

Sizing of the taker (existing caps are never raised: clip per order, clips per side per window):
  FIXED     the Friday rule: top of book only, heavy all-in average + ask <= pair_max, notional <= $0.10;
  ADAPTIVE  optimizer: integer-increment quantity that maximizes the floor of the FULL payoff vector over the
            displayed ladder; sent only if that floor is > 0; marketable limit = worst level the plan touches;
            at most one clip per order (the remainder is re-planned on later information).
Guard (both modes, optimizer.guard): once the fills so far have a positive floor, no order whose fill -- alone or
together with the other outstanding orders -- could lower it is posted or kept. An opening fill needs no
positive floor and completion is never forced.

Vocabulary kept strictly apart in the output:
  hypothetical_opportunities  what the visible book offered at the one-second marks (no execution claimed);
  executable_modeled_fills    fills the latency / queue / depth model actually produced;
  payoff                      payoff vector of those modeled fills. `floor` is guaranteed only GIVEN the modeled
                              fills; settled_net uses the INFERRED settlement and is HYPOTHETICAL.
"""
import math
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR

import l5_payoff_optimizer as O

NS = 1_000_000_000
TICK = 0.01
LOT = D('0.01')
UPC, DNC = O.binary_contracts('BTC5M_WINDOW', 'UP', 'DOWN')      # state 0 = UP wins, state 1 = DOWN wins
CON = {'UP': UPC, 'DOWN': DNC}
OTHER = {'UP': 'DOWN', 'DOWN': 'UP'}


class Params:
    def __init__(self, **k):
        self.clip = 5.0                 # shares per maker / taker order
        self.cap_clips = 6              # per side, per window
        self.replenish_s = 5.0
        self.latency_s = 0.174
        self.theta = '0.095'
        self.decide_end_s = 270         # no new maker quotes from here; resting quotes cancelled
        self.window_s = 300
        self.increment = '1'            # ADAPTIVE taker quantity increment (contracts)
        self.friday_notional = 0.10
        self.friday_pair_max = 0.90
        self.depth_levels = 5
        self.stale_s = 3.0              # a taker is not sent off a book older than this
        self.latency_sens = (0.05, 0.5)
        self.theta_sens = ('0.07', '0.12')
        self.__dict__.update(k)


def arms(P):
    out = []
    for off in (1, 2):
        for bound in ('CONS', 'OPT'):
            base = dict(offset=off, bound=bound, latency_s=P.latency_s, theta=P.theta)
            out.append(('T%d|MAKER_ONLY|%s' % (off, bound), dict(base, mode='MAKER_ONLY', sizing=None)))
            out.append(('T%d|TAKER_LOCK_FIXED|%s' % (off, bound), dict(base, mode='TAKER_LOCK', sizing='FIXED')))
            ad = dict(base, mode='TAKER_LOCK', sizing='ADAPTIVE')
            out.append(('T%d|TAKER_LOCK_ADAPTIVE|%s' % (off, bound), ad))
            for lat in P.latency_sens:
                out.append(('T%d|TAKER_LOCK_ADAPTIVE|%s|lat%g' % (off, bound, lat), dict(ad, latency_s=lat)))
            for th in P.theta_sens:
                out.append(('T%d|TAKER_LOCK_ADAPTIVE|%s|theta%s' % (off, bound, th), dict(ad, theta=th)))
    return out


def order_events(applied, trs, tie, book_seq=None, trade_seq=None):
    """-> [(ts, kind, k)] kind 0 = book, 1 = trade. tie 'CONS': trade first at equal timestamps (adapter
    contract); 'OPT': book first. With both sequence arrays the sequence decides (authoritative)."""
    if book_seq is not None and trade_seq is not None:
        evs = [(b['exch'], book_seq[k], 0, k) for k, b in enumerate(applied)] + \
              [(t['exch'], trade_seq[k], 1, k) for k, t in enumerate(trs)]
    else:
        rb, rt = (1, 0) if tie == 'CONS' else (0, 1)
        evs = [(b['exch'], rb, 0, k) for k, b in enumerate(applied)] + \
              [(t['exch'], rt, 1, k) for k, t in enumerate(trs)]
    evs.sort()
    return [(e[0], e[2], e[3]) for e in evs]


def _touch_bid(book, x):
    if x == 'UP':
        return max(book['bids']) if book['bids'] else None
    return round(1 - min(book['asks']), 6) if book['asks'] else None


def _size_at(book, x, px):
    if x == 'UP':
        return book['bids'].get(round(px, 6), 0.0)
    return book['asks'].get(round(1 - px, 6), 0.0)


def _dq(q):
    return D(str(round(float(q), 2)))


def _dp(p):
    return D(str(round(float(p), 4)))


class MOrder:
    __slots__ = ('side', 'px', 'rem', 'ahead', 'active', 'cancel_at', 'joined', 'last_disp', 'traded')

    def __init__(self, side, px, rem, ahead, active):
        self.side, self.px, self.rem, self.ahead, self.active = side, px, rem, ahead, active
        self.cancel_at, self.joined, self.last_disp, self.traded = None, False, None, 0.0


class LockSim:
    def __init__(self, arm, P, start_ns):
        self.P, self.start, self.end = P, start_ns, start_ns + P.window_s * NS
        self.offset, self.mode, self.sizing, self.bound = arm['offset'], arm['mode'], arm['sizing'], arm['bound']
        self.lat_s = float(arm['latency_s'])
        self.lat = int(self.lat_s * NS)
        self.fee_fn = O.theta_fee(arm['theta'])
        self.cap = D(str(P.clip * P.cap_clips))
        self.clip = D(str(P.clip))
        self.inc = D(str(P.increment))
        self.q = {'UP': D(0), 'DOWN': D(0)}
        self.c = {'UP': D(0), 'DOWN': D(0)}           # all-in cost (fees included)
        self.fees = D(0)
        self.orders = []
        self.next_post = {'UP': -1e9, 'DOWN': -1e9}
        self.inflight = None
        self.eaten = {}
        self.book = self.book_ts = None
        self.ver = 0
        self.memo = None
        self.plan_cache = (None, None)
        self.locked = False
        self.max_cap = D(0)
        self.done_cancel = False
        self.n = dict(maker_fills=0, taker_attempts=0, taker_full=0, taker_partial=0, taker_unsuccessful=0,
                      cancel_race_fills=0, reprices=0, locks=0, lock_breaks=0, attempts_exposed_to_open_orders=0,
                      event_guard_cancels=0)
        self.break_causes = {}
        self.shares = dict(maker=D(0), taker=D(0))
        self.lock_by = {}
        self.guard_rej = {}
        self.first_fill_s = self.first_lock_s = None
        self.stranded_marks = 0
        self.opp_marks = []
        self.opp_on, self.opp_since, self.opp_episodes, self.opp_time = False, None, 0, 0.0
        self.taker_fill_s = []

    # ------------------------------------------------------------------ inventory / payoff
    def legs(self):
        return [O.Leg(CON[x], self.q[x], self.c[x]) for x in ('UP', 'DOWN') if self.q[x] > 0]

    def vec(self):
        return O.payoff_vector(self.legs(), 2)

    def _add(self, x, qty, cost, kind, ts, cause=None):
        t_s = (ts - self.start) / NS
        self.q[x] += qty
        self.c[x] += cost
        self.shares[kind] += qty
        self.ver += 1
        self.max_cap = max(self.max_cap, self.c['UP'] + self.c['DOWN'])
        if self.first_fill_s is None:
            self.first_fill_s = t_s
        f = O.floor(self.vec())
        if f > 0 and not self.locked:
            self.locked = True
            self.n['locks'] += 1
            self.lock_by[kind] = self.lock_by.get(kind, 0) + 1
            if self.first_lock_s is None:
                self.first_lock_s = t_s
        elif f <= 0 and self.locked:
            self.locked = False
            self.n['lock_breaks'] += 1
            self.break_causes[cause] = self.break_causes.get(cause, 0) + 1

    def _protect(self, ts):
        """Event-level guard: the moment the modeled fills have a positive floor, every resting order whose fill
        (alone or with the other outstanding orders) could lower it is cancelled NOW, not at the next
        one-second mark. The cancel still needs `latency`: fills inside it are cancel-race fills."""
        if not self.locked:
            return
        for o in self.orders:
            if o.cancel_at is not None:
                continue
            gd = O.guard(self.legs(), self._outstanding(skip=o), O.Order(CON[o.side], o.rem, 'maker', _dp(o.px)),
                         self.fee_fn, LOT, max_position=self.cap, max_scenarios=64)
            if not gd['accept']:
                o.cancel_at = ts + self.lat
                self.n['event_guard_cancels'] += 1

    def _gap(self):
        """-> (light side, heavy side, gap) or None when balanced."""
        g = self.q['UP'] - self.q['DOWN']
        if abs(g) < LOT:
            return None
        return ('DOWN', 'UP', g) if g > 0 else ('UP', 'DOWN', -g)

    # ------------------------------------------------------------------ book views
    def ladder(self, x):
        b = self.book
        if b is None:
            return []
        if x == 'UP':
            lv = [(round(p, 6), s) for p, s in sorted(b['asks'].items())[:self.P.depth_levels]]
        else:
            lv = [(round(1 - p, 6), s) for p, s in sorted(b['bids'].items(), reverse=True)[:self.P.depth_levels]]
        out = []
        for p, s in lv:
            s = math.floor((s - self.eaten.get((x, p), 0.0)) * 100 + 1e-6) / 100
            if s >= 0.01 and 0 < p < 1:
                out.append((_dp(p), _dq(s)))
        return out

    def _outstanding(self, skip=None):
        out = [O.Order(CON[o.side], o.rem, 'maker', _dp(o.px)) for o in self.orders
               if o is not skip and o.cancel_at is None]
        if self.inflight is not None:
            x, qty, limit, _ = self.inflight
            out.append(O.Order(CON[x], qty, 'taker', limit, depth=[(limit, qty)]))
        return out

    # ------------------------------------------------------------------ taker planning
    def _adaptive_plan(self, x, lad):
        """Optimizer plan on the visible ladder -> best_floor_quantity dict, or None when no positive floor is
        executable (MODELED)."""
        key = (self.ver, x, tuple(lad))
        if self.plan_cache[0] == key:
            return self.plan_cache[1]
        res = None
        g = self._gap()
        room = (self.cap - self.q[x]) // self.inc * self.inc
        qmax = min((g[2] / self.inc).to_integral_value(rounding=ROUND_CEILING) * self.inc, room)
        if lad and qmax >= self.inc and self._fee_free_floor_can_be_positive(x, lad, qmax):
            best = O.best_floor_quantity(self.legs(), O.Order(CON[x], qmax, 'taker', None, depth=lad), self.fee_fn,
                                         self.inc)
            if best['qty'] > 0 and best['floor'] > 0:
                res = best
        self.plan_cache = (key, res)
        return res

    def _fee_free_floor_can_be_positive(self, x, lad, qmax):
        """Cheap float screen (speed only): the fee-free floor bounds the modelled floor from above, so when it
        is clearly negative for every quantity the optimizer cannot find a plan. The optimizer stays the
        arbiter for everything that passes."""
        nx, ny = float(self.q[x]), float(self.q[OTHER[x]])
        c0 = float(self.c['UP'] + self.c['DOWN'])
        inc, q, cost, best = float(self.inc), 0.0, 0.0, -1e9
        lv = [[float(p), float(s)] for p, s in lad]
        i = 0
        while q + inc <= float(qmax) + 1e-9 and i < len(lv):
            need = inc
            while need > 1e-9 and i < len(lv):
                t = min(need, lv[i][1])
                cost += t * lv[i][0]
                lv[i][1] -= t
                need -= t
                if lv[i][1] <= 1e-9:
                    i += 1
            if need > 1e-9:
                break
            q += inc
            best = max(best, min(ny, nx + q) - c0 - cost)
        return best > -1e-6

    def _census(self, ts):
        """Hypothetical opportunity state at this evaluation (identical definition for every arm): stranded
        inventory AND a positive-floor completion on the visible ladder. Tracks episodes and total duration
        at event resolution. -> (gap tuple or None, opportunity bool)."""
        g = self._gap() if self.book is not None else None
        opp = False
        if g is not None:
            lad = self.ladder(g[0])
            opp = bool(lad) and self._adaptive_plan(g[0], lad) is not None
        if opp and not self.opp_on:
            self.opp_episodes += 1
            self.opp_since = ts
        elif not opp and self.opp_on:
            self.opp_time += (ts - self.opp_since) / NS
        self.opp_on = opp
        return g, opp

    def _fixed_plan(self, x, y, gap, lad):
        px, size = lad[0]
        if self.c[y] / self.q[y] + px > D(str(self.P.friday_pair_max)):
            return None
        cap_q = (D(str(self.P.friday_notional)) / px).quantize(LOT, rounding=ROUND_FLOOR)
        qty = min(gap, self.clip, size, cap_q, self.cap - self.q[x]).quantize(LOT, rounding=ROUND_FLOOR)
        return (qty, px) if qty >= LOT else None

    def try_lock(self, ts):
        self._census(ts)
        if self.mode != 'TAKER_LOCK' or self.inflight is not None or self.book is None or ts + self.lat >= self.end:
            return
        g = self._gap()
        if g is None:
            return
        x, y, gap = g
        lad = self.ladder(x)
        if not lad:
            return
        key = (self.ver, x, tuple(lad))
        if key == self.memo:
            return
        self.memo = key
        if self.sizing == 'ADAPTIVE':
            best = self._adaptive_plan(x, lad)
            if best is None:
                return
            qty, limit, inc = min(best['qty'], self.clip // self.inc * self.inc), best['limit_price'], self.inc
        else:
            pl = self._fixed_plan(x, y, gap, lad)
            if pl is None:
                return
            (qty, limit), inc = pl, LOT
        cand = O.Order(CON[x], qty, 'taker', limit, depth=lad, book_age_s=(ts - self.book_ts) / NS)
        out = self._outstanding()
        gd = O.guard(self.legs(), out, cand, self.fee_fn, inc, max_position=self.cap,
                     max_book_age_s=self.P.stale_s, max_scenarios=64)
        if not gd['accept']:
            for r in gd['reasons']:
                self.guard_rej[r] = self.guard_rej.get(r, 0) + 1
            return
        if out and O.scenarios(self.legs(), out + [cand], self.fee_fn, inc, 64)['worst_floor'] < min(
                0, O.floor(self.vec())):
            self.n['attempts_exposed_to_open_orders'] += 1
        self.n['taker_attempts'] += 1
        for o in self.orders:                     # we take instead of resting: cancel quotes (race modelled)
            if o.cancel_at is None:
                o.cancel_at = ts + self.lat
        self.inflight = (x, qty, limit, ts + self.lat)

    def _arrive(self, ts):
        x, qty, limit, _ = self.inflight
        self.inflight = None
        self.memo = None
        lad = self.ladder(x)
        got, cost, _ = O.fill(O.Order(CON[x], qty, 'taker', limit, depth=lad), qty, self.fee_fn)
        if got <= 0:
            self.n['taker_unsuccessful'] += 1
            return
        self.n['taker_full' if got >= qty else 'taker_partial'] += 1
        left, notional = got, D(0)
        for p, s in lad:
            if left <= 0:
                break
            t = min(left, s)
            self.eaten[(x, float(p))] = self.eaten.get((x, float(p)), 0.0) + float(t)
            notional += p * t
            left -= t
        self.fees += cost - notional
        self.taker_fill_s.append((ts - self.start) / NS)
        self._add(x, got, cost, 'taker', ts, 'TAKER_ARRIVAL_AFTER_MAKER_LOCK')
        self._protect(ts)
        self.try_lock(ts)

    # ------------------------------------------------------------------ maker queue
    def _join(self, o):
        disp = _size_at(self.book, o.side, o.px) if self.book is not None else 0.0
        o.ahead = max(o.ahead, disp) if self.bound == 'CONS' else disp
        o.last_disp, o.joined = disp, True

    def _live(self, ts):
        keep = []
        for o in self.orders:
            if o.cancel_at is not None and ts >= o.cancel_at:
                continue
            keep.append(o)
            if ts >= o.active and not o.joined:
                self._join(o)
        self.orders = keep

    def on_book(self, book, ts):
        self._live(ts)
        self.book, self.book_ts = book, ts
        for o in self.orders:
            if not o.joined:
                continue
            disp = _size_at(book, o.side, o.px)
            if self.bound == 'OPT':
                gone = o.last_disp - disp - o.traded
                if gone > 1e-9:
                    o.ahead -= gone
            o.ahead = max(0.0, min(o.ahead, disp))
            o.last_disp, o.traded = disp, 0.0
        self.try_lock(ts)

    def on_trade(self, t, ts):
        self._live(ts)
        hit = False
        for o in list(self.orders):
            if not o.joined:
                continue
            if o.side == 'UP':
                if t['aggr'] >= 0 or t['px'] > o.px + 1e-9:
                    continue
                through = t['px'] < o.px - 1e-9
            else:
                if t['aggr'] <= 0 or t['px'] < 1 - o.px - 1e-9:
                    continue
                through = t['px'] > 1 - o.px + 1e-9
            avail = t['qty']
            if not through:
                o.traded += t['qty']
                take = min(avail, o.ahead)
                o.ahead -= take
                avail -= take
            fq = min(o.rem, D(str(math.floor(avail * 100 + 1e-6) / 100)))
            if fq < LOT:
                continue
            o.rem -= fq
            px = _dp(o.px)
            self.n['maker_fills'] += 1
            if o.cancel_at is not None:
                self.n['cancel_race_fills'] += 1
            self._add(o.side, fq, px * fq + self.fee_fn([(px, fq)], 'maker'), 'maker', ts,
                      'CANCEL_RACE_MAKER_FILL' if o.cancel_at is not None else 'RESTING_MAKER_FILL_NO_CANCEL_REQUESTED')
            hit = True
            if o.rem < LOT:
                self.orders.remove(o)
                self.next_post[o.side] = (ts - self.start) / NS + self.P.replenish_s
        if hit:
            self._protect(ts)
            self.try_lock(ts)

    # ------------------------------------------------------------------ one-second mark
    def _cancel(self, o, ts):
        if o is not None and o.cancel_at is None:
            o.cancel_at = ts + self.lat

    def mark(self, k):
        ts = self.start + k * NS
        self._live(ts)
        if self.book is None:
            return
        g, opp = self._census(ts)                  # hypothetical opportunity census at the one-second mark
        if g is not None:
            self.stranded_marks += 1
            if opp:
                self.opp_marks.append(k)
        self.try_lock(ts)
        if k >= self.P.decide_end_s:
            if not self.done_cancel:
                for o in self.orders:
                    self._cancel(o, ts)
                self.done_cancel = True
            return
        if self.inflight is not None:
            return
        for x in ('UP', 'DOWN'):
            live = next((o for o in self.orders if o.side == x and o.cancel_at is None), None)
            bid = _touch_bid(self.book, x)
            tgt = None if bid is None else round(bid - self.offset * TICK, 6)
            want = min(self.clip, self.cap - self.q[x])
            if tgt is None or not 0.01 - 1e-9 <= tgt <= 0.99 + 1e-9 or want < LOT:
                self._cancel(live, ts)
                continue
            same = live is not None and abs(live.px - tgt) < 1e-9
            if live is None and k < self.next_post[x]:
                continue
            rem = live.rem if live is not None else want
            gd = O.guard(self.legs(), self._outstanding(skip=live), O.Order(CON[x], rem, 'maker', _dp(tgt)),
                         self.fee_fn, LOT, max_position=self.cap, max_scenarios=64)
            if not gd['accept']:
                for r in gd['reasons']:
                    self.guard_rej[r] = self.guard_rej.get(r, 0) + 1
                self._cancel(live, ts)
                continue
            if same:
                continue
            if live is not None:
                self._cancel(live, ts)
                self.n['reprices'] += 1
            self.orders.append(MOrder(x, tgt, rem, _size_at(self.book, x, tgt), ts + self.lat))

    # ------------------------------------------------------------------ result
    def result(self, up_won):
        v = self.vec()
        if self.opp_on:
            self.opp_time += (self.end - self.opp_since) / NS
            self.opp_on = False
        settled = None if up_won is None else (v[0] if up_won else v[1])
        missed = sum(1 for k in self.opp_marks
                     if not any(k <= f < k + 1 + self.lat_s for f in self.taker_fill_s))
        by_min = [0] * (self.P.window_s // 60)
        for k in self.opp_marks:
            by_min[min(len(by_min) - 1, k // 60)] += 1
        r2 = lambda x: None if x is None else round(float(x), 2)      # noqa: E731
        r4 = lambda x: None if x is None else round(float(x), 4)      # noqa: E731
        return dict(
            hypothetical_opportunities=dict(
                stranded_seconds=self.stranded_marks, opp_seconds=len(self.opp_marks),
                opp_seconds_by_minute=by_min, first_opp_s=self.opp_marks[0] if self.opp_marks else None,
                missed_opp_seconds=missed, opp_episodes_event_level=self.opp_episodes,
                opp_time_s_event_level=round(self.opp_time, 2)),
            executable_modeled_fills=dict(
                self.n, maker_shares=r2(self.shares['maker']), taker_shares=r2(self.shares['taker']),
                lock_by=self.lock_by, lock_break_causes=self.break_causes, guard_rejections=self.guard_rej, first_fill_s=r2(self.first_fill_s),
                time_to_first_lock_s=r2(self.first_lock_s),
                first_fill_to_lock_s=r2(None if self.first_lock_s is None else self.first_lock_s - self.first_fill_s)),
            payoff=dict(
                up_shares=r2(self.q['UP']), down_shares=r2(self.q['DOWN']),
                cost_all_in=r4(self.c['UP'] + self.c['DOWN']), fees_taker_modelled=r2(self.fees),
                net_if_up=r4(v[0]), net_if_down=r4(v[1]), floor=r4(O.floor(v)), locked_at_close=bool(O.floor(v) > 0),
                max_capital=r2(self.max_cap), settled_net=r4(settled),
                settled_label='HYPOTHETICAL_SETTLED_INFERRED' if settled is not None else
                'AMBIGUOUS_SETTLEMENT_EXCLUDED'))


def run_arm(arm, applied, trs, evs, start_ns, up_won, P):
    sim = LockSim(arm, P, start_ns)
    k = 0

    def advance(to_ns):
        nonlocal k
        while True:
            tm = start_ns + k * NS if k < P.window_s else None
            ta = sim.inflight[3] if sim.inflight is not None else None
            nxt = min(x for x in (tm, ta, 2 ** 62) if x is not None)
            if nxt > to_ns or nxt == 2 ** 62:
                return
            if ta is not None and ta == nxt:
                sim._live(ta)
                sim._arrive(ta)
            else:
                sim.mark(k)
                k += 1

    for ts, kind, i in evs:
        if ts >= sim.end:
            break
        advance(ts)
        if kind == 0:
            sim.on_book(applied[i], ts)
        elif ts >= start_ns:
            sim.on_trade(trs[i], ts)
    advance(sim.end - 1)
    return sim.result(up_won)


def run_window(applied, trs, evs_by_bound, start_ns, up_won, P=None):
    P = P or Params()
    return {key: run_arm(arm, applied, trs, evs_by_bound[arm['bound']], start_ns, up_won, P)
            for key, arm in arms(P)}


# ------------------------------------------------------------------------------------------------ pooling
_SUM_H = ('stranded_seconds', 'opp_seconds', 'missed_opp_seconds', 'opp_episodes_event_level',
          'opp_time_s_event_level')
_SUM_E = ('maker_fills', 'taker_attempts', 'taker_full', 'taker_partial', 'taker_unsuccessful',
          'cancel_race_fills', 'reprices', 'locks', 'lock_breaks', 'attempts_exposed_to_open_orders',
          'event_guard_cancels')


def pool(results):
    """results: [arm result dict per window] -> pooled aggregate over ALL given windows (including windows with
    no fills and losing windows). Ambiguous-settlement windows cannot be settled: they are counted, kept in the
    worst/best-case bounds, and excluded only from settled_net_inferred."""
    a = dict(windows=len(results), windows_traded=0, windows_locked_at_close=0, windows_ever_locked=0,
             settled_windows=0, ambiguous_windows=0, settled_net_inferred=0.0, wins=0, losses=0, flat=0,
             worst_case_all_windows=0.0, best_case_all_windows=0.0, fees_taker_modelled=0.0, max_capital=0.0,
             maker_shares=0.0, taker_shares=0.0, guard_rejections=0, lock_break_causes={})
    a.update({k: 0 for k in _SUM_H + _SUM_E})
    ttl, f2l = [], []
    for r in results:
        h, e, p = r['hypothetical_opportunities'], r['executable_modeled_fills'], r['payoff']
        for k in _SUM_H:
            a[k] += h[k]
        for k in _SUM_E:
            a[k] += e[k]
        a['maker_shares'] += e['maker_shares']
        a['taker_shares'] += e['taker_shares']
        a['guard_rejections'] += sum(e['guard_rejections'].values())
        for c, v in e['lock_break_causes'].items():
            a['lock_break_causes'][c] = a['lock_break_causes'].get(c, 0) + v
        a['windows_traded'] += int(e['first_fill_s'] is not None)
        a['windows_ever_locked'] += int(e['time_to_first_lock_s'] is not None)
        a['windows_locked_at_close'] += int(p['locked_at_close'])
        if e['time_to_first_lock_s'] is not None:
            ttl.append(e['time_to_first_lock_s'])
            f2l.append(e['first_fill_to_lock_s'])
        a['worst_case_all_windows'] += p['floor']
        a['best_case_all_windows'] += max(p['net_if_up'], p['net_if_down'])
        a['fees_taker_modelled'] += p['fees_taker_modelled']
        a['max_capital'] = max(a['max_capital'], p['max_capital'])
        if p['settled_net'] is None:
            a['ambiguous_windows'] += 1
        else:
            a['settled_windows'] += 1
            a['settled_net_inferred'] += p['settled_net']
            a['wins' if p['settled_net'] > 1e-9 else ('losses' if p['settled_net'] < -1e-9 else 'flat')] += 1
    for k in ('opp_time_s_event_level', 'settled_net_inferred', 'worst_case_all_windows', 'best_case_all_windows', 'fees_taker_modelled',
              'maker_shares', 'taker_shares'):
        a[k] = round(a[k], 4)
    med = lambda v: None if not v else round(sorted(v)[len(v) // 2], 2)       # noqa: E731
    a['time_to_first_lock_s_median'] = med(ttl)
    a['time_to_first_lock_s_mean'] = round(sum(ttl) / len(ttl), 2) if ttl else None
    a['first_fill_to_lock_s_median'] = med(f2l)
    a['settled_label'] = 'HYPOTHETICAL_SETTLED_INFERRED'
    return a


def holdout_dates(dates, frac=1 / 3):
    """Held-out split by window DATE: the latest floor(n_dates * frac) dates (at least 1 when >= 2 dates);
    empty when there is a single date. Nothing in this experiment is fitted; the split is reporting only."""
    ds = sorted(set(dates))
    if len(ds) < 2:
        return []
    return ds[-max(1, int(len(ds) * frac)):]
