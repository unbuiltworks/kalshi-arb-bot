"""One-shot, non-trading PMData analysis of the downloaded BTC5m windows on the l5-research volume.

DERIVED OUTPUTS ONLY. PMData terms forbid redistributing raw data: this script never prints or writes raw rows
(no order-book snapshots, no individual trades, no trade ids). Every emitted number is an aggregate (counts,
quantiles, means, simulated P&L), a derived price feature (move/realized vol/max adverse move, in ticks) or
the simulated inventory path. No price path, final best bid/ask or last trade price is emitted.

Safety scope:
- imports only the read-only event_data analysis modules (hbt_adapter, hbt_benchmark, pmus_event_audit,
  pmdata_summary); no venue/trading/order code, no credentials;
- ALL networking is blocked in-process before any other import (socket.socket / create_connection /
  getaddrinfo raise);
- reads <root>/pmdata/polymarket_us/{l2,trades}/YYYY/MM/DD/{slug}.parquet; writes ONLY
  <root>/pmdata/analysis/<run_id>/{windows.jsonl,summary.json};
- prints one `L5_PMDATA_ANALYSIS_WINDOW {...}` line per window and one `L5_PMDATA_ANALYSIS_SUMMARY {...}` line.

All simulated P&L is HYPOTHETICAL (historical replay, event-driven, queue-conservative). Nothing here is
submitted/filled/realized. Settlement is INFERRED from the tape; ambiguous windows are excluded from totals.
Taker fees are MODELLED: theta 0.095 * q * p * (1 - p), banker's rounded to the cent per order
(calib_lib.fee_cents); maker fee 0; no rebates or rewards assumed.
"""
import socket
import sys


class NetworkBlocked(RuntimeError):
    pass


def _blocked(*a, **k):
    raise NetworkBlocked('network disabled in l5_pmdata_analysis')


class _BlockedSocket(socket.socket):
    """Stays a class (ssl/pyarrow subclass socket.socket at import) but can never be instantiated."""

    def __init__(self, *a, **k):
        raise NetworkBlocked('network disabled in l5_pmdata_analysis')


def block_network():
    socket.socket = _BlockedSocket                # type: ignore[assignment,misc]
    socket.create_connection = _blocked           # type: ignore[assignment]
    socket.getaddrinfo = _blocked                 # type: ignore[assignment]
    socket.socketpair = _blocked                  # type: ignore[assignment]


block_network()

import datetime as dt  # noqa: E402
import glob  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
from decimal import Decimal as D, ROUND_HALF_EVEN  # noqa: E402

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(HERE, 'event_data'),
           os.path.join(HERE, '..', '..', 'scripts', 'l5_btc5m_eval', 'event_data')):
    if os.path.isfile(os.path.join(_p, 'hbt_adapter.py')):
        sys.path.insert(0, os.path.abspath(_p))
        break

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import hbt_adapter as A  # noqa: E402
import hbt_benchmark as B  # noqa: E402
import pmdata_summary as S  # noqa: E402

_build_events = A.build_events


def _build_events_no_hbt(*a, **k):
    """hftbacktest is not installed: the event ndarray is unused here, so skip its dual-stream reordering
    (receive-order reversals are still reported by the audit)."""
    k['correct_order'] = False
    return _build_events(*a, **k)


A.build_events = _build_events_no_hbt

NS = A.NS
STATE_ROOT = os.environ.get('L5_RESEARCH_ROOT', '/state/l5-research')
EXPECTED = ['cpc-btc-updown-5m-2026-11-' + s for s in (
    '11-0045z', '08-0235z', '12-0550z', '09-0740z', '13-1000z', '14-1210z', '11-1530z', '12-1700z', '10-2045z',
    '13-2230z')]
MAX_LINE = 60_000

# ---- simulation parameters (Friday reference: btc5m-campaign-20261204-1505z, release 99e4a7bc3 STRADDLE)
THETA = D('0.095')          # taker fee coefficient (MODELLED)
CLIP = 5.0                  # shares per maker clip / taker clip
CAP_CLIPS = 6               # per side, per window
REPLENISH_S = 5.0           # after a clip completes, wait before re-posting that side
LATENCY_S = 0.174           # post/cancel/take latency (observed median, hbt_benchmark 'OBS')
STEP_S = 1.0                # decision cadence
T_DECIDE_END, T_CANCEL, T_FORCE = 270.0, 270.0, 280.0
TAKER_PAIR_MAX = 0.90       # taker completion only at pair (avg heavy + ask + fee/share) <= 0.90
TAKER_NOTIONAL_MAX = 0.10   # Friday L5_BTC5M_TAKER_COMPLETION_MAX_USD: price * qty <= $0.10 per taker order
MAKER_PAIR_MAX = 0.96       # B/D maker completion target (spring discipline)
C_TILT_MIN = 0.005          # C: microprice tilt needed to take
C_ASK_MAX = 0.90            # C: never take above this
HORIZONS = (1, 5, 10, 30, 60)
# B/C/D are run twice: taker orders capped like Friday ($0.10 notional) and uncapped (within the clip/side caps)
STRATS = ('FRIDAY', 'A_PURE_MAKER', 'B_MAKER_SELECTIVE_COMPLETION|capped', 'B_MAKER_SELECTIVE_COMPLETION|uncapped',
          'C_TAKER_SAME_SIDE|capped', 'C_TAKER_SAME_SIDE|uncapped', 'D_COMBINED|capped', 'D_COMBINED|uncapped')


def fee(px, q):
    """theta*q*p*(1-p), banker's rounded to the cent (calib_lib.fee_cents)."""
    raw = THETA * D(str(round(q, 4))) * D(str(round(px, 4))) * (1 - D(str(round(px, 4))))
    return float(raw.quantize(D('0.01'), rounding=ROUND_HALF_EVEN))


def _r(x, n=4):
    if x is None:
        return None
    x = float(x)
    return round(x, n) if math.isfinite(x) else None


def _q(a):
    a = np.asarray([x for x in a if x is not None and np.isfinite(x)], float)
    if not len(a):
        return dict(n=0)
    return dict(n=int(len(a)), mean=_r(a.mean()), p10=_r(np.quantile(a, .1)), p50=_r(np.median(a)),
                p90=_r(np.quantile(a, .9)))


# ------------------------------------------------------------------------------------------------ loading
def find_windows(root):
    base = os.path.join(root, 'pmdata', 'polymarket_us')
    out = {}
    for p in sorted(glob.glob(os.path.join(base, 'l2', '*', '*', '*', '*.parquet'))):
        slug = os.path.basename(p)[:-8]
        rel = os.path.relpath(p, os.path.join(base, 'l2'))
        tp = os.path.join(base, 'trades', rel)
        out[slug] = (p, tp if os.path.exists(tp) else None)
    return out


# ------------------------------------------------------------------------------------------------ audit
def audit_window(slug, l2, tr, start):
    row, full = S.summarize(slug, l2, tr)
    au = full['audit']
    end = start + 300 * NS
    ex = A._ns(l2['timestamp'])
    lo = A._ns(l2['local_timestamp'])
    l2_key = pd.util.hash_pandas_object(
        l2[['timestamp', 'state']].assign(b=l2.bid_prices.map(tuple).astype(str),
                                          bs=l2.bid_sizes.map(tuple).astype(str),
                                          o=l2.offer_prices.map(tuple).astype(str),
                                          os_=l2.offer_sizes.map(tuple).astype(str)), index=False)
    out = dict(
        coverage=dict(
            l2_rows=int(len(l2)), l2_rows_in_window=int(((ex >= start) & (ex < end)).sum()),
            trades=int(0 if tr is None else len(tr)),
            trades_in_window=int(0 if tr is None else ((A._ns(tr['timestamp']) >= start) &
                                                       (A._ns(tr['timestamp']) < end)).sum()),
            l2_first_s=_r((ex.min() - start) / NS, 3), l2_last_s=_r((ex.max() - start) / NS, 3),
            covers_open=bool(ex.min() <= start), covers_close=bool(ex.max() >= end),
            first_open_book_s=_r(row.get('first_open_book_s'), 3), last_open_book_s=_r(row.get('last_open_book_s'), 3),
            max_book_gap_in_window_s=_r(row.get('max_book_gap_in_window_s'), 3),
            first_trade_s=_r(row.get('first_trade_s'), 3), last_trade_s=_r(row.get('last_trade_s'), 3),
            one_sided_s_in_window=_r(row.get('one_sided_s_in_window'), 3),
            median_spread_ticks=_r(row.get('median_spread_ticks'), 2)),
        timestamps=dict(
            l2_recv_lag_ms=_q((lo - ex) / 1e6),
            l2_recv_lag_open_ms_p50=_r(row.get('recv_lag_open_ms_p50'), 3),
            l2_recv_lag_open_ms_p99=_r(row.get('recv_lag_open_ms_p99'), 3),
            trades_recv_lag_ms=_q((A._ns(tr['local_timestamp']) - A._ns(tr['timestamp'])) / 1e6)
            if tr is not None and len(tr) else dict(n=0),
            l2_exchange_time_reversals=au.get('l2', {}).get('exchange_time_reversals') if isinstance(au, dict) else None,
            l2_receive_time_reversals=au.get('l2', {}).get('receive_time_reversals') if isinstance(au, dict) else None,
            l2_negative_receive_lag=au.get('l2', {}).get('negative_receive_lag') if isinstance(au, dict) else None,
            trades_exchange_time_reversals=au.get('trades', {}).get('exchange_time_reversals')
            if isinstance(au, dict) else None),
        book=dict(
            invalid_books=au.get('invalid_books'), open_locked_or_crossed=au.get('open_locked_or_crossed'),
            open_one_sided=au.get('open_one_sided'), book_states=au.get('book_states'),
            adapter={k: v for k, v in full['adapter'].items()}),
        trade_side=dict(
            has_taker_side=bool(tr is not None and 'taker_side' in tr and tr['taker_side'].notna().any()),
            has_maker_side=bool(tr is not None and 'maker_side' in tr and tr['maker_side'].notna().any()),
            taker_side_missing=int(tr['taker_side'].isna().sum()) if tr is not None and 'taker_side' in tr else None,
            side_intent_mismatch=full['adapter'].get('trades_side_intent_mismatch'),
            maker_taker_same_side=full['adapter'].get('trades_maker_taker_same_side'),
            no_side=full['adapter'].get('trades_no_side'), trade_states=au.get('trade_states')),
        dedup=dict(duplicate_trade_ids=au.get('duplicate_trade_ids'),
                   duplicate_l2_rows=int(l2_key.duplicated().sum()),
                   invalid_trade_values=au.get('invalid_trade_values')),
    )
    if isinstance(au, dict) and 'error' in au:
        out['audit_error'] = au['error']
    settle = dict(up_won=row.get('settle_up_won'), label=row.get('settle_label'), ambiguous=bool(row.get('ambiguous')),
                  final_open_mid=_r(row.get('final_open_mid')), final_book_s=_r(row.get('final_open_mid_s'), 2))
    return out, settle


# ------------------------------------------------------------------------------------------------ tape
def tape(l2, tr, start):
    if tr is not None and len(tr):
        tr = tr.drop_duplicates('trade_id', keep='first') if 'trade_id' in tr else tr
    ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * NS, t_to_ns=start + 330 * NS)
    path = B.Path(applied)
    trs = [t for t in A.normalize_trades(tr, 'UP') if start - 120 * NS <= t['exch'] <= start + 330 * NS] \
        if tr is not None and len(tr) else []
    return applied, path, trs


def _val(path, i, arr):
    return arr[i] if i is not None and i >= 0 and np.isfinite(arr[i]) else np.nan


def markouts(applied, path, trs, start):
    """Trades AT the touch (a maker buy at our hypothetical touch would have been hit). Sell-aggressor at the
    best bid = an UP-bid fill; buy-aggressor at the best ask = a DOWN-bid fill (sold UP at the ask). Markout in
    the filled side's terms (positive = good for the maker), vs mid and microprice, by depth-ahead bucket."""
    res = {}
    end = start + 300 * NS
    for t in trs:
        if not start <= t['exch'] < end or t['aggr'] == 0:
            continue
        i = path.at(t['exch'] - 1)       # book strictly before the trade
        if i is None:
            continue
        if t['aggr'] < 0:
            px_touch, depth, side = path.bb[i], path.bq[i], 'UP_BID_hit_by_sell'
        else:
            px_touch, depth, side = path.ba[i], path.aq[i], 'DOWN_BID_hit_by_buy'
        if not np.isfinite(px_touch) or abs(t['px'] - px_touch) > 1e-9:
            continue
        db = 'depth_lt50' if depth < 50 else ('depth_50_200' if depth < 200 else 'depth_ge200')
        for key in (side + '|all', side + '|' + db):
            d = res.setdefault(key, {})
            for h in HORIZONS:
                j = path.at(t['exch'] + h * NS)
                m, mc = _val(path, j, path.mid), _val(path, j, path.micro)
                sgn = 1 if t['aggr'] < 0 else -1
                d.setdefault('mid_%ds' % h, []).append(sgn * (m - t['px']))
                d.setdefault('micro_%ds' % h, []).append(sgn * (mc - t['px']))
            d.setdefault('_q', []).append(t['qty'])
    out = {}
    for k, d in res.items():
        q = d.pop('_q')
        out[k] = dict(n=len(q), shares=_r(sum(q), 2), **{h: dict(mean=_q(v).get('mean'), p50=_q(v).get('p50'),
                                                                  n=_q(v).get('n')) for h, v in d.items()})
    return out


# ------------------------------------------------------------------------------------------------ simulator
class Order:
    __slots__ = ('side', 'px', 'rem', 'ahead', 'active', 'filled')

    def __init__(self, side, px, qty, ahead, active):
        self.side, self.px, self.rem, self.ahead, self.active, self.filled = side, px, qty, ahead, active, 0.0


def _touch(book, side):
    """-> (our bid price for side, displayed size at it, ask price for side, ask size) in that side's terms."""
    b, a = book['bids'], book['asks']
    if side == 'UP':
        bb = max(b) if b else None
        ba = min(a) if a else None
        return bb, (b[bb] if bb is not None else 0.0), ba, (a[ba] if ba is not None else 0.0)
    ba = min(a) if a else None      # DOWN bid = 1 - UP ask
    bb = max(b) if b else None      # DOWN ask = 1 - UP bid
    return (None if ba is None else round(1 - ba, 6), a[ba] if ba is not None else 0.0,
            None if bb is None else round(1 - bb, 6), b[bb] if bb is not None else 0.0)


def _size_at(book, side, px):
    if side == 'UP':
        return book['bids'].get(round(px, 6), 0.0)
    return book['asks'].get(round(1 - px, 6), 0.0)


class Sim:
    def __init__(self, strat, start, path):
        base, _, var = strat.partition('|')
        self.s, self.start, self.path = base, start, path
        self.cap = TAKER_NOTIONAL_MAX if (base == 'FRIDAY' or var == 'capped') else None
        self.inv = {'UP': [], 'DOWN': []}     # (px, qty, kind, t_s)
        self.fees = 0.0
        self.orders = {}
        self.next_post = {'UP': -1e9, 'DOWN': -1e9}
        self.maker_fills = self.taker_fills = 0
        self.taker_completion_orders = 0
        self.inv_path = []
        self.cash_min = 0.0

    # -- state
    def n(self, x):
        return sum(q for _, q, _, _ in self.inv[x])

    def cost(self, x):
        return sum(p * q for p, q, _, _ in self.inv[x])

    def avg(self, x):
        n = self.n(x)
        return self.cost(x) / n if n > 1e-9 else None

    def floor(self, add=None):
        nu, nd = self.n('UP'), self.n('DOWN')
        c = self.cost('UP') + self.cost('DOWN') + self.fees
        if add:
            x, p, q = add
            nu, nd, c = nu + (q if x == 'UP' else 0), nd + (q if x == 'DOWN' else 0), c + p * q
        return min(nu, nd) - c

    def _record(self, x, px, q, kind, t_s):
        self.inv[x].append((px, q, kind, t_s))
        spent = self.cost('UP') + self.cost('DOWN') + self.fees
        self.cash_min = max(self.cash_min, spent)
        self.inv_path.append((round(t_s, 1), round(self.n('UP'), 2), round(self.n('DOWN'), 2), kind))

    # -- events
    def on_book(self, book):
        for o in self.orders.values():
            disp = _size_at(book, o.side, o.px)
            o.ahead = min(o.ahead, disp)          # risk-averse queue: only shrinks to the displayed size

    def on_trade(self, t, t_s):
        for x, o in list(self.orders.items()):
            if t['exch'] < o.active:
                continue
            if x == 'UP':
                if t['aggr'] >= 0 or t['px'] > o.px + 1e-9:
                    continue
                through = t['px'] < o.px - 1e-9
            else:
                if t['aggr'] <= 0 or t['px'] < 1 - o.px - 1e-9:
                    continue
                through = t['px'] > 1 - o.px + 1e-9
            avail = t['qty']
            if not through:
                take = min(avail, o.ahead)
                o.ahead -= take
                avail -= take
            fill = min(o.rem, avail)
            if fill <= 1e-9:
                continue
            o.rem -= fill
            self._record(x, o.px, fill, 'maker', t_s)
            self.maker_fills += 1
            if o.rem <= 1e-9:
                del self.orders[x]
                self.next_post[x] = t_s + REPLENISH_S

    def take(self, x, t_s, max_px, qty, kind, pair_ref=None, capped=True):
        i = self.path.at(self.start + int((t_s + LATENCY_S) * NS))
        if i is None:
            return 0.0
        if x == 'UP':
            ask, depth = self.path.ba[i], self.path.aq[i]
        else:
            ask, depth = (1 - self.path.bb[i]) if np.isfinite(self.path.bb[i]) else np.nan, self.path.bq[i]
        if not np.isfinite(ask) or ask > max_px + 1e-9:
            return 0.0
        q = min(qty, float(depth))
        if capped and self.cap is not None:
            q = min(q, math.floor(self.cap / ask * 100 + 1e-9) / 100)   # notional cap: price * qty <= cap
        # Friday admission rule: held average + offer <= 0.90 (fee charged separately, labelled MODELLED)
        if pair_ref is not None and pair_ref + ask > TAKER_PAIR_MAX + 1e-9:
            return 0.0
        if q < 0.01:
            return 0.0
        f = fee(ask, q)
        self.fees += f
        self._record(x, round(float(ask), 6), q, kind, t_s + LATENCY_S)
        self.taker_fills += 1
        return q

    def post(self, x, book, t_s):
        px, disp, _, _ = _touch(book, x)
        if px is None or px <= 0 or px >= 1:
            self.orders.pop(x, None)
            return
        o = self.orders.get(x)
        if o is not None and abs(o.px - px) < 1e-9:
            return
        rem = CLIP if o is None else o.rem
        self.orders[x] = Order(x, px, rem, disp, self.start + int((t_s + LATENCY_S) * NS))

    def cancel(self, x):
        self.orders.pop(x, None)

    # -- policy
    def decide(self, book, t_s):
        s = self.s
        n = {x: self.n(x) for x in ('UP', 'DOWN')}
        want = set()
        maker = s in ('FRIDAY', 'A_PURE_MAKER', 'B_MAKER_SELECTIVE_COMPLETION', 'D_COMBINED')
        if maker:
            for x, y in (('UP', 'DOWN'), ('DOWN', 'UP')):
                if n[x] >= CAP_CLIPS * CLIP - 1e-9:
                    continue
                px = _touch(book, x)[0]
                if px is None:
                    continue
                if s == 'A_PURE_MAKER':
                    want.add(x)
                elif s == 'FRIDAY':
                    # heavy side held; same-side add only if it does not lower the locked floor
                    if n[x] <= n[y] + 1e-9 or self.floor((x, px, CLIP)) >= self.floor() - 1e-9:
                        want.add(x)
                else:   # B / D: balanced -> quote (B only); light side completes at fee-safe pair <= 0.96
                    if n[x] < n[y] - 1e-9:
                        if px + self.avg(y) <= MAKER_PAIR_MAX + 1e-9:
                            want.add(x)
                    elif abs(n[x] - n[y]) < 1e-9 and s == 'B_MAKER_SELECTIVE_COMPLETION':
                        want.add(x)
        for x in ('UP', 'DOWN'):
            if x in want and t_s >= self.next_post[x]:
                self.post(x, book, t_s)
            elif x not in want:
                self.cancel(x)
        # taker completion (FRIDAY, B, D): pair <= 0.90 including fee, $0.10 fee cap, no forced pairing
        if s in ('FRIDAY', 'B_MAKER_SELECTIVE_COMPLETION', 'D_COMBINED'):
            for x, y in (('UP', 'DOWN'), ('DOWN', 'UP')):
                gap = n[y] - n[x]
                if gap > 1e-9:
                    got = self.take(x, t_s, TAKER_PAIR_MAX - self.avg(y), min(gap, CLIP), 'taker_completion',
                                    pair_ref=self.avg(y))
                    if got:
                        self.taker_completion_orders += 1
                        self.cancel(x)
                        n[x] += got
        # C / D: taker-led same-side accumulation, every REPLENISH_S, on the microprice-favoured side
        if s in ('C_TAKER_SAME_SIDE', 'D_COMBINED') and abs((t_s / REPLENISH_S) - round(t_s / REPLENISH_S)) < 1e-6:
            i = self.path.at(self.start + int(t_s * NS))
            if i is not None and np.isfinite(self.path.mid[i]):
                tilt = self.path.micro[i] - self.path.mid[i]
                x = 'UP' if tilt >= C_TILT_MIN else ('DOWN' if tilt <= -C_TILT_MIN else None)
                heavy = 'UP' if n['UP'] > n['DOWN'] + 1e-9 else ('DOWN' if n['DOWN'] > n['UP'] + 1e-9 else None)
                if x is not None and (heavy is None or heavy == x) and n[x] < CAP_CLIPS * CLIP - 1e-9:
                    self.take(x, t_s, C_ASK_MAX, CLIP, 'taker_entry')

    def force_rebalance(self, t_s):
        nu, nd = self.n('UP'), self.n('DOWN')
        x, gap = ('UP', nd - nu) if nd > nu else ('DOWN', nu - nd)
        if gap > 1e-9:
            return self.take(x, t_s, 0.99, gap, 'forced_rebalance', capped=False)
        return 0.0


def run_strategy(strat, applied, trs, path, start, up_won, forced):
    sim = Sim(strat, start, path)
    evs = [(b['exch'], 0, k) for k, b in enumerate(applied)] + [(t['exch'], 1, k) for k, t in enumerate(trs)]
    evs.sort()
    book = None
    next_dec = 0.0
    done_cancel = done_force = False
    for ts, kind, k in evs:
        t_s = (ts - start) / NS
        while book is not None and next_dec <= min(t_s, T_DECIDE_END) and next_dec < T_DECIDE_END:
            sim.decide(book, next_dec)
            next_dec += STEP_S
        if t_s >= T_CANCEL and not done_cancel:
            sim.orders.clear()
            done_cancel = True
        if forced and t_s >= T_FORCE and not done_force:
            sim.force_rebalance(T_FORCE)
            done_force = True
        if t_s > 300:
            break
        if kind == 0:
            book = applied[k]
            sim.on_book(book)
        elif t_s >= 0:
            sim.on_trade(trs[k], t_s)
    if forced and not done_force:
        sim.force_rebalance(T_FORCE)
    return summarize_sim(sim, up_won)


def summarize_sim(sim, up_won):
    nu, nd = sim.n('UP'), sim.n('DOWN')
    au, ad = sim.avg('UP'), sim.avg('DOWN')
    m = min(nu, nd)
    paired = m * (1 - (au or 0) - (ad or 0)) if m > 1e-9 else 0.0
    heavy = 'UP' if nu > nd else 'DOWN'
    res_sh = abs(nu - nd)
    hav = sim.avg(heavy) if res_sh > 1e-9 else 0.0

    def residual(up):
        if res_sh <= 1e-9:
            return 0.0
        win = (heavy == 'UP') == up
        return res_sh * ((1.0 if win else 0.0) - hav)
    net_up = paired + residual(True) - sim.fees
    net_dn = paired + residual(False) - sim.fees
    settled = None if up_won is None else (net_up if up_won else net_dn)
    kinds = {}
    for x in ('UP', 'DOWN'):
        for _, q, k, _ in sim.inv[x]:
            kinds[k] = kinds.get(k, 0.0) + q
    ff = min([(t, x, p) for x in sim.inv for p, _, _, t in sim.inv[x]], default=(None, None, None))
    first = ff[0]
    return dict(
        settled_net=_r(settled), settled_label='HYPOTHETICAL_SETTLED_INFERRED' if settled is not None else
        'AMBIGUOUS_SETTLEMENT_EXCLUDED', net_if_up=_r(net_up), net_if_down=_r(net_dn),
        paired_shares=_r(m, 2), paired_pnl=_r(paired), residual_shares=_r(res_sh, 2),
        residual_side=heavy if res_sh > 1e-9 else None,
        residual_pnl=_r(None if up_won is None else residual(up_won)),
        fees_taker_modelled=_r(sim.fees, 2), up_shares=_r(nu, 2), down_shares=_r(nd, 2), avg_up=_r(au),
        avg_down=_r(ad), pair_cost=_r((au + ad) if au is not None and ad is not None else None),
        maker_fills=sim.maker_fills, taker_fills=sim.taker_fills, shares_by_kind={k: _r(v, 2) for k, v in kinds.items()},
        max_capital=_r(sim.cash_min, 2), first_fill_s=_r(first, 1), _inv_path=sim.inv_path,
        _first_side=ff[1], _first_px=ff[2])


def _mid_grid(path, start, lo=0, hi=300):
    return np.array([_val(path, path.at(start + s * NS), path.mid) for s in range(lo, hi + 1)], float)


def price_features(path, start, first_fill_s=None, side=None, entry_px=None):
    """Derived only: window move (ticks, UP view), realized vol (sqrt of summed squared 1 s mid changes, ticks),
    and the max adverse move of the first-filled side after the first fill (ticks below its entry price)."""
    g = _mid_grid(path, start)
    ok = g[np.isfinite(g)]
    out = dict(move_ticks_up=_r((ok[-1] - ok[0]) / 0.01, 1) if len(ok) > 1 else None,
               realized_vol_ticks=_r(math.sqrt(np.nansum(np.diff(g) ** 2)) / 0.01, 2) if len(ok) > 1 else None)
    if first_fill_s is not None and side is not None and entry_px is not None:
        h = g[int(max(0, min(300, math.ceil(first_fill_s)))):]
        h = h[np.isfinite(h)]
        if len(h):
            own = h if side == 'UP' else 1 - h
            out['max_adverse_after_first_fill_ticks'] = _r(max(0.0, entry_px - own.min()) / 0.01, 1)
    return out


def losing_diag(res, path, start):
    p = res['_inv_path']
    if len(p) > 24:                      # coarse, bounded: first 12 and last 12 fill events
        p = p[:12] + [['...', len(p) - 24]] + p[-12:]
    return dict(first_fill_s=res['first_fill_s'], inventory_path=p, residual_side=res['residual_side'],
                residual_shares=res['residual_shares'], pair_cost=res['pair_cost'],
                **price_features(path, start, res['first_fill_s'], res.get('_first_side'), res.get('_first_px')))


# ------------------------------------------------------------------------------------------------ driver
def analyse_window(slug, l2_path, tr_path):
    start = S.window_start_ns(slug)
    l2 = pd.read_parquet(l2_path)
    tr = pd.read_parquet(tr_path) if tr_path else None
    audit, settle = audit_window(slug, l2, tr, start)
    applied, path, trs = tape(l2, tr, start)
    del l2, tr
    up_won = settle['up_won']
    sims, diags = {}, {}
    for s in STRATS:
        for forced in (False, True):
            key = s + ('|forced_rebalance' if forced else '|no_forced_rebalance')
            r = run_strategy(s, applied, trs, path, start, up_won, forced)
            if r['settled_net'] is not None and r['settled_net'] < 0:
                diags[key] = losing_diag(r, path, start)
            for k in ('_inv_path', '_first_side', '_first_px'):
                r.pop(k)
            sims[key] = r
    return dict(slug=slug, window_start_utc=pd.Timestamp(start, tz='UTC').isoformat(), audit=audit,
                price_features=price_features(path, start), settlement=settle, markouts=markouts(applied, path, trs, start), simulations=sims,
                losing_window_diagnostics=diags)


def _shrink(rec):
    s = json.dumps(rec, sort_keys=True, default=str)
    if len(s) <= MAX_LINE:
        return s
    for d in rec.get('losing_window_diagnostics', {}).values():
        d['inventory_path'] = d['inventory_path'][:4] + [['truncated']]
    s = json.dumps(rec, sort_keys=True, default=str)
    if len(s) <= MAX_LINE:
        return s
    rec['losing_window_diagnostics'] = {'truncated': True}
    rec['markouts'] = {k: {'n': v['n']} for k, v in rec['markouts'].items()}
    return json.dumps(rec, sort_keys=True, default=str)


def summary(recs, missing, errors):
    agg = {}
    for r in recs:
        for k, v in r['simulations'].items():
            a = agg.setdefault(k, dict(windows=0, ambiguous_excluded=0, settled_net=0.0, paired_pnl=0.0,
                                       residual_pnl=0.0, fees_taker_modelled=0.0, wins=0, losses=0, flat=0,
                                       worst=None, best=None, max_capital=0.0, traded=0))
            if v['settled_net'] is None:
                a['ambiguous_excluded'] += 1
                continue
            a['windows'] += 1
            a['settled_net'] += v['settled_net']
            a['paired_pnl'] += v['paired_pnl']
            a['residual_pnl'] += v['residual_pnl'] or 0.0
            a['fees_taker_modelled'] += v['fees_taker_modelled']
            a['max_capital'] = max(a['max_capital'], v['max_capital'])
            a['traded'] += int(v['maker_fills'] + v['taker_fills'] > 0)
            a['wins' if v['settled_net'] > 1e-9 else ('losses' if v['settled_net'] < -1e-9 else 'flat')] += 1
            if a['worst'] is None or v['settled_net'] < a['worst'][1]:
                a['worst'] = [r['slug'], v['settled_net']]
            if a['best'] is None or v['settled_net'] > a['best'][1]:
                a['best'] = [r['slug'], v['settled_net']]
    for a in agg.values():
        for k in ('settled_net', 'paired_pnl', 'residual_pnl', 'fees_taker_modelled'):
            a[k] = _r(a[k])
        a['mean_settled_net'] = _r(a['settled_net'] / a['windows']) if a['windows'] else None
    mk = {}
    for r in recs:
        for k, v in r['markouts'].items():
            m = mk.setdefault(k, dict(n=0, **{'%s_%ds' % (b, h): 0.0 for b in ('mid', 'micro') for h in HORIZONS}))
            for b in ('mid', 'micro'):
                for h in HORIZONS:
                    c = v.get('%s_%ds' % (b, h), {})
                    if c.get('n'):
                        m['%s_%ds' % (b, h)] += c['mean'] * c['n']
            m['n'] += v['n']
    for m in mk.values():
        for k in list(m):
            if k != 'n':
                m[k] = _r(m[k] / m['n']) if m['n'] else None   # trade-weighted (n at the horizon may be lower)
    return dict(
        windows=len(recs), missing_expected=missing, errors=errors,
        ambiguous_settlement=[r['slug'] for r in recs if r['settlement']['ambiguous']],
        settlement=[[r['slug'], r['settlement']['up_won'], r['settlement']['label']] for r in recs],
        strategies=agg, markouts_pooled=mk,
        params=dict(clip=CLIP, cap_clips=CAP_CLIPS, replenish_s=REPLENISH_S, latency_s=LATENCY_S,
                    taker_pair_max=TAKER_PAIR_MAX, taker_notional_max_per_order=TAKER_NOTIONAL_MAX,
                    maker_pair_max_BD=MAKER_PAIR_MAX, theta=str(THETA), decide_end_s=T_DECIDE_END,
                    forced_rebalance_s=T_FORCE, c_tilt_min=C_TILT_MIN, c_ask_max=C_ASK_MAX),
        labels=dict(pnl='HYPOTHETICAL historical replay; settlement INFERRED from tape; not realized',
                    fees='MODELLED taker fee theta*q*p*(1-p) cent-rounded per order; maker 0; no rebates/rewards',
                    fills='event-driven: real trades crossing our touch price, risk-averse queue, %.3fs latency'
                    % LATENCY_S,
                    data='derived aggregates only; no raw PMData rows emitted'))


def main(root=None, out=None, write=True):
    out = out or sys.stdout
    root = root or STATE_ROOT
    run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    files = find_windows(root)
    missing = [s for s in EXPECTED if s not in files] if any(s in files for s in EXPECTED) else \
        ([] if files else list(EXPECTED))
    recs, errors, lines = [], [], []
    for slug, (p, tp) in sorted(files.items(), key=lambda kv: S.window_start_ns(kv[0])):
        try:
            rec = analyse_window(slug, p, tp)
        except Exception as e:   # report the type only; messages could echo data
            errors.append([slug, type(e).__name__])
            continue
        recs.append(rec)
        line = _shrink(rec)
        lines.append(line)
        print('L5_PMDATA_ANALYSIS_WINDOW ' + line, file=out, flush=True)
    summ = summary(recs, missing, errors)
    summ['run_id'] = run_id
    sline = json.dumps(summ, sort_keys=True, default=str)
    if len(sline) > MAX_LINE:
        summ.pop('markouts_pooled', None)
        sline = json.dumps(summ, sort_keys=True, default=str)
    if write:
        od = os.path.join(root, 'pmdata', 'analysis', run_id)
        os.makedirs(od, exist_ok=True)
        with open(os.path.join(od, 'windows.jsonl'), 'w') as f:
            f.write(''.join(x + '\n' for x in lines))
        with open(os.path.join(od, 'summary.json'), 'w') as f:
            f.write(sline + '\n')
        summ['written_to'] = od
        sline = json.dumps(summ, sort_keys=True, default=str)
    print('L5_PMDATA_ANALYSIS_SUMMARY ' + sline, file=out, flush=True)
    return 0 if recs and not errors else 1


if __name__ == '__main__':
    sys.exit(main())
