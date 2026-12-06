"""BTC5m latency harness: the REAL runner Session + REAL executor on a simulated clock, against a mock venue that
replays a recorded PMData book path, charges every venue request a sampled round trip through the REAL shared
RateLimiter (1.5 rps, burst 4, writes never wait), fills resting maker buys when the recorded book trades through
them, and rejects a post-only buy that would cross at the instant it ARRIVES at the venue.

SIMULATED. "before" = every latency flag off (production behaviour). "after" = the default-off flags of the
l5-btc5m-latency branch switched on. Nothing here is a live measurement; the live "before" reference numbers come
from the 2026-12-05 latency audit and are printed beside the simulated "before" so the calibration gap is visible.
Fair value p_fn is the recorded mid (a neutral stand-in: the harness measures timing, not edge).

Run from anywhere:  python3 lat_harness.py --wt /home/user/wt-latency2 --out OUT.jsonl --windows N [--configs ...]
"""
import argparse
import datetime as dt
import json
import math
import os
import random
import sys
import tempfile
import time
from decimal import Decimal as D

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
sys.path.insert(0, os.path.join(HERE, '..', 'pricethrough'))

#: request round trip (s): lognormal median / sigma, a 2% slow tail x4; the request reaches the venue at ONE_WAY of
#: its round trip. Calibrated so the simulated BEFORE first-order decision->venue p50 sits near the live 0.48 s.
RTT_MED, RTT_SIG, TAIL_P, TAIL_X, ONE_WAY = float(os.environ.get('LAT_RTT_MED', '0.12')), 0.30, 0.02, 4.0, 0.5
P_NOISE = 0.05         # sd of the workload generator's fair-value noise
FRAME_S = 0.035          # auth-book frame age p50 (live audit): a book/print event reaches the waker this late
LIVE_BEFORE = {'step_cadence': (5.18, 6.98, 9.46), 'dec_to_venue_first': (0.48, 1.57, 8.84),
               'dec_to_venue_later': (2.01, 4.31, 12.83), 'cancel_to_venue': (0.165, 0.237, 0.757),
               'fill_detect': (4.69, 6.27, 6.58)}

CONFIGS = {
    'BEFORE': {},
    'WAKE_FILL': {'L5_BTC5M_WS_WAKE': 'FILL'},
    'REUSE': {'L5_BTC5M_ACCOUNT_REUSE': 'YES'},
    'CONC': {'L5_BTC5M_CONCURRENT_LEGS': 'YES'},
    'REUSE_CONC': {'L5_BTC5M_ACCOUNT_REUSE': 'YES', 'L5_BTC5M_CONCURRENT_LEGS': 'YES'},
    'WAKE_REUSE': {'L5_BTC5M_WS_WAKE': 'FILL', 'L5_BTC5M_ACCOUNT_REUSE': 'YES'},
    'WAKE_REUSE_T4': {'L5_BTC5M_WS_WAKE': 'FILL', 'L5_BTC5M_WS_WAKE_MIN_TOKENS': '4', 'L5_BTC5M_ACCOUNT_REUSE': 'YES'},
    'AFTER': {'L5_BTC5M_WS_WAKE': 'FILL', 'L5_BTC5M_ACCOUNT_REUSE': 'YES', 'L5_BTC5M_CONCURRENT_LEGS': 'YES'},
    'AFTER_BOOK': {'L5_BTC5M_WS_WAKE': 'FILL_BOOK', 'L5_BTC5M_ACCOUNT_REUSE': 'YES',
                   'L5_BTC5M_CONCURRENT_LEGS': 'YES'},
}


class SimClock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, float(s))


def build(wt):
    sys.path.insert(0, wt)
    import pt_core  # noqa: F401  (pricethrough; numpy/pandas only)
    from src import l5_btc5m_latency as LAT
    from src import l5_pmus_transport as T
    from tests import test_l5_btc5m_runner as TR

    class LatVenue(TR.LiveVenue):
        def __init__(self, clock, path, start_ns, ws, rng):
            super().__init__(clock, settle_after_s=330.0)
            self.path, self.start_ns, self.ws, self.rng = path, start_ns, ws, rng
            self.limiter = T.RateLimiter(rps=1.5, burst=4.0, now_fn=clock, sleep_fn=clock.sleep)
            self.par = None                  # branch start time while inside a simulated parallel send
            self.live_from, self.fill_t, self.seen_t, self.arrive = {}, {}, {}, {}
            self.rejected, self.cancel_arrive = set(), []
            self.req = {}                    # class -> [n, limiter wait s]

        # ---- book
        def idx(self, t):
            return self.path.at(self.start_ns + int(round((t - self.ws) * 1e9)))

        def quote(self, t):
            i = self.idx(t)
            if i is None:
                i = 0
            bb, ba = self.path.bb[i], self.path.ba[i]
            if not (np.isfinite(bb) and np.isfinite(ba)):
                return None
            return {'bid': D('%.2f' % bb), 'ask': D('%.2f' % ba)}

        # ---- request cost
        def _rtt(self):
            r = RTT_MED * math.exp(self.rng.gauss(0.0, RTT_SIG))
            return r * TAIL_X if self.rng.random() < TAIL_P else r

        def _req(self, cls, write):
            t0 = self.clock() if self.par is None else self.par
            self.limiter.before(write=write)             # a read may sleep the sim clock
            t1 = self.clock() if self.par is None else self.par
            c = self.req.setdefault(cls, [0, 0.0])
            c[0] += 1
            c[1] += t1 - t0
            return t1, self._rtt()

        def _done(self, t_end):
            if self.par is None:
                self.clock.t = max(self.clock.t, t_end)
            else:
                self.par = t_end

        # ---- fills: a resting maker buy fills when the recorded book trades through / to it
        def _cross_t(self, oid, t_from, t_to):
            i = self.by_oid[oid]
            px = float(i['price'])
            a = self.start_ns + int(round((t_from - self.ws) * 1e9))
            b = self.start_ns + int(round((t_to - self.ws) * 1e9))
            lo = int(np.searchsorted(self.path.t, a, side='left'))
            hi = int(np.searchsorted(self.path.t, b, side='right'))
            if hi <= lo:
                return None
            if i['side'] == 'UP':
                hit = np.nonzero(self.path.ba[lo:hi] <= px + 1e-9)[0]
            else:
                hit = np.nonzero(self.path.bb[lo:hi] >= 1.0 - px - 1e-9)[0]
            if not len(hit):
                return None
            return self.ws + (self.path.t[lo + hit[0]] - self.start_ns) / 1e9

        def resting(self):
            return [o for o in self.live_from if o not in self.full and o not in self.retired]

        def advance(self, t):
            for oid in self.resting():
                tf = self._cross_t(oid, self.live_from[oid], t)
                if tf is not None:
                    self.fill(oid)
                    self.fill_t[oid] = tf

        def next_fill(self, t_from, t_to):
            best = None
            for oid in self.resting():
                tf = self._cross_t(oid, max(t_from, self.live_from[oid]), t_to)
                if tf is not None and (best is None or tf < best):
                    best = tf
            return best

        def next_book(self, t_from, t_to):
            a = self.start_ns + int(round((t_from - self.ws) * 1e9))
            b = self.start_ns + int(round((t_to - self.ws) * 1e9))
            lo = int(np.searchsorted(self.path.t, a, side='right'))
            hi = int(np.searchsorted(self.path.t, b, side='right'))
            if hi <= lo or lo == 0:
                return None
            bb, ba = self.path.bb, self.path.ba
            ch = np.nonzero((bb[lo:hi] != bb[lo - 1:hi - 1]) | (ba[lo:hi] != ba[lo - 1:hi - 1]))[0]
            return None if not len(ch) else self.ws + (self.path.t[lo + ch[0]] - self.start_ns) / 1e9

        # ---- the transport surface
        def submit(self, intent):
            t, r = self._req('PREVIEW', True)
            t += r
            if self.par is None:
                self.clock.t = t
            else:
                self.par = t
            t, r = self._req('ORDER_POST', True)
            arr = t + ONE_WAY * r
            self.advance(arr)
            ack = super().submit(intent)
            oid = ack['order_id']
            self.arrive[oid] = arr
            q = self.quote(arr)
            px = float(intent['price'])
            cross = q is not None and (
                (intent['side'] == 'UP' and px >= float(q['ask']) - 1e-9) or
                (intent['side'] == 'DOWN' and px >= 1.0 - float(q['bid']) - 1e-9))
            if cross and intent.get('post_only') is not False:
                self.rejected.add(oid)
                self.retired.add(oid)          # the venue's post-only reject: terminal, nothing filled
            else:
                self.live_from[oid] = arr
            self._done(t + r)
            return ack

        def cancel(self, order_id, market_slug=None):
            t, r = self._req('CANCEL', True)
            arr = t + ONE_WAY * r
            self.advance(arr)
            self.cancel_arrive.append((order_id, arr))
            out = super().cancel(order_id, market_slug)
            self._done(t + r)
            return out

        def order(self, oid):
            t, r = self._req('ORDER_READ', False)
            self.advance(t + ONE_WAY * r)
            self._done(t + r)
            row = super().order(oid)
            if oid in self.fill_t and oid not in self.seen_t:
                self.seen_t[oid] = self.clock()
            return row

        def open_orders(self):
            t, r = self._req('OPEN_ORDERS', False)
            self.advance(t + ONE_WAY * r)
            self._done(t + r)
            return super().open_orders()

        def positions(self):
            t, r = self._req('POSITIONS', False)
            self.advance(t + ONE_WAY * r)
            self._done(t + r)
            return super().positions()

    class SimWaker(LAT.Waker):
        """event_wait on the simulated clock: FILL wakes when the recorded book trades to one of OUR resting
        prices (the auth-book print-at-own-price kick), FILL_BOOK also on every touch change; FRAME_S late."""

        def __init__(self, mode, clock, venue):
            super().__init__(mode)
            self.clock, self.v = clock, venue

        def event_wait(self, timeout):
            now = self.clock()
            end = now + max(0.0, timeout)
            cand = []
            if self.mode == 'FILL_BOOK':
                tb = self.v.next_book(now - FRAME_S, end - FRAME_S)
                if tb is not None:
                    cand.append((tb + FRAME_S, 'BOOK'))
            tf = self.v.next_fill(now - FRAME_S, end - FRAME_S)
            if tf is not None:
                cand.append((tf + FRAME_S, 'TRADE_AT_OWN'))
            cand = [c for c in cand if c[0] <= end]
            if not cand:
                self.clock.t = end
                return False
            t, why = min(cand)
            self.clock.t = max(now, t)
            self.kick(why, self.clock.t)
            return True

    return LAT, T, TR, LatVenue, SimWaker


def pct(xs, q):
    return None if not xs else float(np.percentile(np.asarray(xs, float), q))


def pair_workload(C, real):
    """PAIR workload (synthetic, for the 2nd-order path only): when the real decision places exactly one post-only
    maker BUY and nothing rests on the other side, add the opposite leg at min(its bid, 1 - price - 0.04)."""
    def decide(**kw):
        out = real(**kw)
        orders = out.get('orders') or []
        pl = [o for o in orders if o.get('op') == 'PLACE' and o.get('post_only') is True
              and o.get('intent', 'BUY') == 'BUY']
        if len(pl) != 1:
            return out
        o = pl[0]
        other = 'DOWN' if o['side'] == 'UP' else 'UP'
        rest = kw.get('resting') or ()
        if any(isinstance(r, dict) and r.get('side') == other for r in rest):
            return out
        b = kw.get('book') or {}
        try:
            ob = D(str(b['bid'])) if other == 'UP' else D(1) - D(str(b['ask']))
        except Exception:               # noqa: BLE001
            return out
        px = min(ob, D(1) - D(str(o['price'])) - D('0.04')).quantize(D('0.01'), rounding='ROUND_FLOOR')
        if px >= D('0.02'):
            orders.append(dict(o, side=other, price=px, reason='PAIR_WORKLOAD'))
            out['orders'] = orders
        return out
    return decide


def run_one(mods, win_p, cfg_name, seed, workdir, workload='CTRL'):
    import pytest
    from src import l5_btc5m_controller as C
    from src import l5_btc5m_execution as X
    from src import l5_btc5m_runner as RUN
    LAT, T, TR, LatVenue, SimWaker = mods
    flags = CONFIGS[cfg_name]
    mp = pytest.MonkeyPatch()
    try:
        for k in ('L5_BTC5M_LATENCY_LOG', 'L5_BTC5M_WS_WAKE', 'L5_BTC5M_PRIVATE_WS', 'L5_BTC5M_ACCOUNT_REUSE',
                  'L5_BTC5M_CONCURRENT_LEGS', 'L5_BTC5M_WS_WAKE_DEBOUNCE_S', 'L5_BTC5M_WS_WAKE_MIN_TOKENS',
                  'L5_BTC5M_ACCOUNT_REUSE_MAX_AGE_S', 'L5_BTC5M_FOREIGN_EXPOSURE'):
            mp.delenv(k, raising=False)
        for k, v in flags.items():
            mp.setenv(k, v)
        if workload == 'PAIR':
            mp.setattr(C, 'decide', pair_workload(C, C.decide))
        mp.setenv('L5_SHARED_RESERVATION', os.path.join(workdir, 'resv.json'))
        rig = TR.Rig.__new__(TR.Rig)
        ws = TR.WS.timestamp()
        clock = SimClock(ws - 40)
        rng = random.Random(seed)
        venue = LatVenue(clock, win_p['path'], win_p['start'], ws, rng)
        TR.T5.authorize_5m(mp, _P(workdir), now_fn=lambda: dt.datetime.fromtimestamp(clock(), TR.UTC),
                           starts=(TR.WS,))
        for k, v in TR.T5.ARMED.items():
            mp.setenv(k, v)
        mp.setenv(X.MARKET_ENV, TR.M)
        mp.setenv(X.NOT_AFTER_ENV, '2026-11-11T12:05:00Z')
        ex = X.Btc5mExecutor(venue, os.path.join(workdir, 'btc5m', 'ledger.json'),
                             now_fn=lambda: dt.datetime.fromtimestamp(clock(), TR.UTC))
        ev = []
        ex.latency_hook = lambda e, **kw: ev.append((e, clock(), kw))

        def sim_parallel(fn, items):
            t0, ends, outs = clock(), [], []
            for it in items:
                venue.par = t0
                try:
                    outs.append(('ok', fn(it)))
                except Exception as exc:          # noqa: BLE001
                    outs.append(('raised', exc))
                ends.append(venue.par)
            venue.par = None
            clock.t = max([t0] + ends)
            return outs
        if flags.get('L5_BTC5M_CONCURRENT_LEGS'):
            ex.parallel_submit = sim_parallel
            ex.limiter_tokens = lambda: LAT.limiter_peek(venue.limiter)

        def book_fn(market):
            return dict(venue.quote(clock()) or {'bid': None, 'ask': None}, age_s=0.1)

        def p_fn(m, w, now):
            # WORKLOAD GENERATOR, not a model: recorded mid + a noise term that is a fixed function of the window
            # and the 5 s bucket (identical across configs, independent of the future book)
            q = venue.quote(clock())
            if q is None:
                return {'ok': False, 'reason': 'NO_BOOK'}
            k = int((clock() - ws) // 5.0)
            eps = random.Random('%s|%d' % (win_p['slug'], k)).gauss(0.0, P_NOISE)
            p = min(0.97, max(0.03, float(q['bid'] + q['ask']) / 2 + eps))
            return {'ok': True, 'p_up': '%.3f' % p}
        sess = RUN.Session(
            market=TR.M, executor=ex, transport=venue, root=os.path.join(workdir, 'root'), book_fn=book_fn,
            p_fn=p_fn, risk_fn=TR.ok_risk, halt_fn=TR.ok_halt, clock=clock, sleep=clock.sleep,
            arm_fn=lambda t: t.arm(),
            bounds_fn=lambda m: {'start': TR.WS.isoformat(),
                                 'end': (TR.WS + dt.timedelta(minutes=5)).isoformat(), 'source': 'VENUE'})
        venue.ws_book = TR.MirrorAuthBook(lambda: venue.quote(clock()))
        if flags.get('L5_BTC5M_WS_WAKE'):
            sess.waker = SimWaker(flags['L5_BTC5M_WS_WAKE'], clock, venue)
        wall = time.time()
        import contextlib
        with open(os.devnull, 'w') as dn, contextlib.redirect_stdout(dn):
            rep = sess.run()
        wall = time.time() - wall
    finally:
        mp.undo()
    # ---- metrics (sim seconds)
    steps = [t for e, t, _ in ev if e == 'step_start']
    decided = [t for e, t, _ in ev if e == 'decided']
    sends = [(t, kw) for e, t, kw in ev if e == 'submit_send']
    coid_vid = {kw.get('coid'): kw.get('vid') for e, t, kw in ev if e == 'created'}
    out = {'cfg': cfg_name, 'workload': workload, 'slug': win_p['slug'], 'seed': seed, 'wall_s': round(wall, 2),
           'steps': len(steps), 'cadence': list(np.diff(steps)), 'first': [], 'later': [], 'cancel': [],
           'fill_detect': [], 'n_sent': len(venue.sent), 'n_rejected': len(venue.rejected),
           'n_filled': len(venue.fill_t), 'req': venue.req,
           'requests': sum(v[0] for v in venue.req.values()),
           'limiter_wait_s': sum(v[1] for v in venue.req.values()),
           'reject_by_dec_to_venue': []}
    # decision -> venue arrival, per order, ranked within its step
    vid_of_coid = {}
    for e, t, kw in ev:
        if e == 'created':
            vid_of_coid[kw.get('coid')] = kw.get('vid')
    rank = {}
    # reference = the executor's step start (poll reads, decide, account reads, preview, post all inside), the
    # nearest simulated analogue of the live audit's t_dec (which also includes gates(); gates make no venue call here)
    for t, kw in sends:
        d = max([x for x in steps if x <= t + 1e-12], default=None)
        if d is None:
            continue
        k = rank.get(d, 0)
        rank[d] = k + 1
        vid = vid_of_coid.get(kw.get('coid'))
        if vid is None or vid not in venue.arrive:
            continue
        lat = venue.arrive[vid] - d
        out['first' if k == 0 else 'later'].append(lat)
        out['reject_by_dec_to_venue'].append((lat, vid in venue.rejected))
    ends = [t for e, t, _ in ev if e == 'places_end']
    for vid, arr in venue.cancel_arrive:        # in-step cancels only (not the end-of-window sweep)
        d = max([x for x in steps if x <= arr], default=None)
        if d is not None and any(d <= e_ and arr <= e_ + 1.0 for e_ in ends):
            out['cancel'].append(arr - d)
    for vid, tf in venue.fill_t.items():
        if vid in venue.seen_t:
            out['fill_detect'].append(venue.seen_t[vid] - tf)
    import collections
    out['whys'] = dict(collections.Counter(str(e.get('why')) for e in sess.events if e.get('kind') == 'L5_BTC5M_STEP'))
    out['refusals'] = dict(collections.Counter(str(x.get('reason') if isinstance(x, dict) else x)
                                               for e in sess.events
                                               if e.get('kind') == 'L5_BTC5M_STEP' for x in e.get('refused') or ()))
    out['clean'] = bool((rep.get('close') or {}).get('clean'))
    return out


class _P(str):
    def __truediv__(self, o):
        return _P(os.path.join(self, o))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--wt', default='/home/user/wt-latency2')
    ap.add_argument('--out', required=True)
    ap.add_argument('--windows', type=int, default=30)
    ap.add_argument('--configs', default=','.join(CONFIGS))
    ap.add_argument('--seed', type=int, default=11)
    ap.add_argument('--workload', default='CTRL', choices=('CTRL', 'PAIR'))
    ap.add_argument('--slugs', default='train', help='train (cadence-study train windows) or a JSON list file')
    a = ap.parse_args()
    os.chdir(a.wt)
    mods = build(a.wt)
    import pt_core
    tr = json.load(open(os.path.join(ROOT, 'reports/evidence/btc5m_exec_cadence_20261206/train_windows.json')))
    slugs = sorted(tr['slugs'])[: a.windows]
    dates = sorted({s[-16:-6] for s in slugs})
    wins = pt_core.list_windows(dates, set(slugs))
    base = tempfile.mkdtemp(prefix='lat_', dir=os.environ.get('LAT_TMP'))
    with open(a.out, 'w') as fh:
        for wi, w in enumerate(wins):
            p = pt_core.prepare(w)
            for cfg in a.configs.split(','):
                d = os.path.join(base, '%s_%s_%s' % (p['slug'][-16:], cfg, a.workload))
                os.makedirs(d, exist_ok=True)
                r = run_one(mods, p, cfg, a.seed * 1000 + wi, d, a.workload)
                fh.write(json.dumps(r, default=float) + '\n')
                fh.flush()
                print(cfg, p['slug'][-16:], r['steps'], r['n_sent'], r['n_rejected'], r['n_filled'],
                      r['requests'], r['wall_s'], flush=True)


if __name__ == '__main__':
    main()
