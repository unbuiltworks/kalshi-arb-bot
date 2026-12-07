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
- prints `L5_PMDATA_ANALYSIS_WINDOW {...}` lines (two per window: section "core" and section
  "lock_experiment") and `L5_PMDATA_ANALYSIS_SUMMARY {...}` lines (section "core", then section
  "lock_experiment" once per split ALL / TRAIN / HELDOUT). Every line carries schema_version.

SCHEMA pmdata-analysis-v2 SUPERSEDES the unversioned v1 output (release a54490611 and earlier). v1 numbers must
not be compared or pooled with v2:
  * v1 sorted a book BEFORE a trade at equal exchange timestamps although the adapter contract is trade first,
    then the post-trade book; the tied trade was then subtracted from the queue twice (optimistic maker fills).
    v2 uses an authoritative sequence field when both files carry one, else reports the conservative order
    (trade first) as primary and the optimistic order (book first) as a bound, with per-window tie counts.
  * v1 pooled markouts divided every horizon by the trade count; v2 divides by the per-horizon finite count.
  * v2 markouts add the PRE-trade mid reference, censoring (window close, stale books, NaN mids) with counts,
    price / time-to-expiry buckets and window-equal-weighted pooled means.
  * v2 adds the BTC5m maker-to-profit-locking-taker experiment (lock_experiment.py + l5_payoff_optimizer.py).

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

import copy  # noqa: E402
import datetime as dt  # noqa: E402
import glob  # noqa: E402
import importlib.util  # noqa: E402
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


def _load(name):
    """Load a pure helper module by file (works under `python3 -I`; keeps src/ off sys.path)."""
    for d in (os.path.join(HERE, 'event_data'), HERE, os.path.join(HERE, '..', '..', 'src')):
        f = os.path.join(d, name + '.py')
        if os.path.isfile(f):
            spec = importlib.util.spec_from_file_location(name, f)
            m = importlib.util.module_from_spec(spec)
            sys.modules[name] = m
            spec.loader.exec_module(m)
            return m
    raise ImportError(name)


O = _load('l5_payoff_optimizer')   # pure stdlib payoff/price/quantity optimizer
X = _load('lock_experiment')       # pure replay of the maker-to-profit-locking-taker experiment

SCHEMA_VERSION = 'pmdata-analysis-v2'
SUPERSEDES = 'unversioned v1 (<= a54490611): tie double-count, pooled markout denominators'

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
STALE_S = 3.0               # markouts: a reference book older than this is censored
SEQ_COLS = ('sequence', 'sequence_number', 'seq', 'seq_num', 'seqnum', 'update_id')
LOCK_PARAMS = dict(clip=CLIP, cap_clips=CAP_CLIPS, replenish_s=REPLENISH_S, latency_s=LATENCY_S, theta=str(THETA),
                   decide_end_s=int(T_DECIDE_END), friday_notional=TAKER_NOTIONAL_MAX,
                   friday_pair_max=TAKER_PAIR_MAX, stale_s=STALE_S)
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
def _seq_col(l2, tr):
    """A numeric, gap-free column of the same name in BOTH files is taken as the venue's authoritative order."""
    if tr is None or not len(tr):
        return None
    for c in SEQ_COLS:
        if c in l2 and c in tr and pd.api.types.is_numeric_dtype(l2[c]) and pd.api.types.is_numeric_dtype(tr[c]) \
                and not l2[c].isna().any() and not tr[c].isna().any():
            return c
    return None


def tape(l2, tr, start):
    """-> (applied books, Path, trades, tie dict). tie['evs'] = {'CONS': events, 'OPT': events}: the merged
    book/trade order under the conservative (trade first at equal exchange timestamps = adapter contract) and
    optimistic (book first) tie rule; identical when an authoritative sequence field decides."""
    if tr is not None and len(tr):
        tr = (tr.drop_duplicates('trade_id', keep='first') if 'trade_id' in tr else tr).reset_index(drop=True)
    ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * NS, t_to_ns=start + 330 * NS)
    path = B.Path(applied)
    trs = [t for t in A.normalize_trades(tr, 'UP') if start - 120 * NS <= t['exch'] <= start + 330 * NS] \
        if tr is not None and len(tr) else []
    col = _seq_col(l2, tr)
    bs = ts_ = None
    if col is not None:
        lv, tv = l2[col].to_numpy(), tr[col].to_numpy()
        bs, ts_ = [float(lv[b['row']]) for b in applied], [float(tv[t['row']]) for t in trs]
    end = start + 300 * NS
    bt = {b['exch'] for b in applied}
    inw = [t['exch'] for t in trs if start <= t['exch'] < end]
    tied = [x for x in inw if x in bt]
    tie = dict(order_source=('sequence:' + col) if col else 'none:conservative_and_optimistic_bounds',
               primary='SEQUENCE' if col else 'CONS', trades_in_window=len(inw), trades_tied_with_book=len(tied),
               tied_timestamps=len(set(tied)), tied_trade_share=_r(len(tied) / len(inw)) if inw else None,
               evs={k: X.order_events(applied, trs, k, bs, ts_) for k in ('CONS', 'OPT')})
    return applied, path, trs, tie


def _val(path, i, arr):
    return arr[i] if i is not None and i >= 0 and np.isfinite(arr[i]) else np.nan


def _px_bucket(p):
    return 'px_lt20' if p < 0.2 else 'px_20_40' if p < 0.4 else 'px_40_60' if p < 0.6 else \
        'px_60_80' if p < 0.8 else 'px_ge80'


def _tte_bucket(s):
    return 'tte_gt180' if s > 180 else ('tte_60_180' if s > 60 else 'tte_le60')


def markouts(applied, path, trs, start):
    """Trades AT the touch (a maker buy at our hypothetical touch would have been hit). Sell-aggressor at the
    best bid = an UP-bid fill; buy-aggressor at the best ask = a DOWN-bid fill (sold UP at the ask). Markout in
    the filled side's terms (positive = good for the maker):
      mid_Hs / micro_Hs  future mid / microprice minus the FILL price (includes the half-spread earned);
      pre_Hs             future mid minus the PRE-trade mid (half-spread removed: pure adverse selection).
    Buckets: depth ahead, pre-trade own-side price, time to expiry. Censored (counted, never imputed): a trade
    whose pre-trade book is older than STALE_S; a horizon at/after the window close (300 s); a horizon whose
    latest book is older than STALE_S; a horizon / pre-trade book with a one-sided (NaN) mid.
    -> (markouts dict, censoring counts)."""
    res = {}
    end = start + 300 * NS
    cen = dict(trades_with_side=0, trades_at_touch=0, pre_book_stale=0, pre_mid_nan=0, horizon_crosses_close=0,
               horizon_book_stale=0, horizon_mid_nan=0, horizon_obs_kept=0)
    for t in trs:
        if not start <= t['exch'] < end or t['aggr'] == 0:
            continue
        cen['trades_with_side'] += 1
        i = path.at(t['exch'] - 1)       # book strictly before the trade
        if i is None:
            continue
        if t['exch'] - path.t[i] > STALE_S * NS:
            cen['pre_book_stale'] += 1
            continue
        if t['aggr'] < 0:
            px_touch, depth, side = path.bb[i], path.bq[i], 'UP_BID_hit_by_sell'
        else:
            px_touch, depth, side = path.ba[i], path.aq[i], 'DOWN_BID_hit_by_buy'
        if not np.isfinite(px_touch) or abs(t['px'] - px_touch) > 1e-9:
            continue
        cen['trades_at_touch'] += 1
        sgn = 1 if t['aggr'] < 0 else -1
        pre = path.mid[i]
        if not np.isfinite(pre):
            cen['pre_mid_nan'] += 1
        vals = {}
        for h in HORIZONS:
            tgt = t['exch'] + h * NS
            if tgt >= end:
                cen['horizon_crosses_close'] += 1
                continue
            j = path.at(tgt)
            if tgt - path.t[j] > STALE_S * NS:
                cen['horizon_book_stale'] += 1
                continue
            m = path.mid[j]
            if not np.isfinite(m):
                cen['horizon_mid_nan'] += 1
                continue
            cen['horizon_obs_kept'] += 1
            vals['mid_%ds' % h] = sgn * (m - t['px'])
            vals['micro_%ds' % h] = sgn * (path.micro[j] - t['px'])
            if np.isfinite(pre):
                vals['pre_%ds' % h] = sgn * (m - pre)
        own = t['px'] if t['aggr'] < 0 else 1 - t['px']
        db = 'depth_lt50' if depth < 50 else ('depth_50_200' if depth < 200 else 'depth_ge200')
        for key in (side + '|all', side + '|' + db, side + '|' + _px_bucket(own),
                    side + '|' + _tte_bucket((end - t['exch']) / NS)):
            d = res.setdefault(key, {})
            for name, v in vals.items():
                d.setdefault(name, []).append(v)
            d.setdefault('_q', []).append(t['qty'])
    out = {}
    for k, d in res.items():
        q = d.pop('_q')
        full = k.endswith('|all') or '|depth_' in k
        o = dict(n=len(q), shares=_r(sum(q), 2))
        for name, v in sorted(d.items()):
            if not full and name.startswith('micro_'):
                continue
            o[name] = dict(mean=_r(np.mean(v)), n=len(v), **(dict(p50=_r(np.median(v))) if full else {}))
        out[k] = o
    return out, cen


def pool_markouts(recs):
    """Pooled markouts. mean = trade-weighted over the per-horizon FINITE count (v1 divided by the trade count);
    window_mean = equal weight per window that has the horizon."""
    mk = {}
    for r in recs:
        for k, v in r['markouts'].items():
            m = mk.setdefault(k, dict(n=0, windows=0))
            m['n'] += v['n']
            m['windows'] += 1
            for name, c in v.items():
                if not isinstance(c, dict) or not c.get('n') or c.get('mean') is None:
                    continue
                a = m.setdefault(name, dict(sum=0.0, n=0, wsum=0.0, windows=0))
                a['sum'] += c['mean'] * c['n']
                a['n'] += c['n']
                a['wsum'] += c['mean']
                a['windows'] += 1
    for m in mk.values():
        for name, a in m.items():
            if isinstance(a, dict):
                m[name] = dict(mean=_r(a['sum'] / a['n']), n=a['n'], window_mean=_r(a['wsum'] / a['windows']),
                               windows=a['windows'])
    return mk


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


def run_strategy(strat, applied, trs, path, start, up_won, forced, evs=None):
    """evs: merged (ts, kind 0 book / 1 trade, index) order. Default = the adapter contract (trade first, then
    the post-trade book at an equal exchange timestamp). v1 sorted the tied book first: on_book then shrank
    `ahead` to the post-trade size and on_trade subtracted the same trade again."""
    sim = Sim(strat, start, path)
    if evs is None:
        evs = X.order_events(applied, trs, 'CONS')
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
    """-> (core record, lock-experiment record)."""
    start = S.window_start_ns(slug)
    l2 = pd.read_parquet(l2_path)
    tr = pd.read_parquet(tr_path) if tr_path else None
    audit, settle = audit_window(slug, l2, tr, start)
    applied, path, trs, tie = tape(l2, tr, start)
    del l2, tr
    evs = tie.pop('evs')
    up_won = settle['up_won']
    sims, diags, sens = {}, {}, {}
    for s in STRATS:
        for forced in (False, True):
            key = s + ('|forced_rebalance' if forced else '|no_forced_rebalance')
            r = run_strategy(s, applied, trs, path, start, up_won, forced, evs['CONS'])   # primary
            opt = run_strategy(s, applied, trs, path, start, up_won, forced, evs['OPT'])
            sens[key] = dict(maker_fills=[r['maker_fills'], opt['maker_fills']],
                             maker_shares=[r['shares_by_kind'].get('maker', 0.0),
                                           opt['shares_by_kind'].get('maker', 0.0)],
                             settled_net=[r['settled_net'], opt['settled_net']])
            if r['settled_net'] is not None and r['settled_net'] < 0:
                diags[key] = losing_diag(r, path, start)
            for k in ('_inv_path', '_first_side', '_first_px'):
                r.pop(k)
            sims[key] = r
    mk, cen = markouts(applied, path, trs, start)
    head = dict(schema_version=SCHEMA_VERSION, slug=slug, window_start_utc=pd.Timestamp(start, tz='UTC').isoformat(),
                settlement=settle, tie=tie)
    core = dict(head, section='core', audit=audit, price_features=price_features(path, start), markouts=mk,
                markout_censoring=cen, simulations=sims, tie_sensitivity_cons_vs_opt=sens,
                losing_window_diagnostics=diags)
    lock = dict(head, section='lock_experiment', date=pd.Timestamp(start, tz='UTC').strftime('%Y-%m-%d'),
                arms=X.run_window(applied, trs, evs, start, up_won, X.Params(**LOCK_PARAMS)))
    return core, lock


def _shrink(rec):
    s = json.dumps(rec, sort_keys=True, default=str)
    if len(s) <= MAX_LINE:
        return s
    rec = copy.deepcopy(rec)             # never mutate the record the summary pools from
    if 'arms' in rec:                    # lock-experiment record: drop the sensitivity arms' detail first
        for k, v in rec['arms'].items():
            if '|lat' in k or '|theta' in k:
                rec['arms'][k] = dict(payoff=v['payoff'], truncated=True)
        return json.dumps(rec, sort_keys=True, default=str)
    rec['markouts'] = {k: v for k, v in rec['markouts'].items() if k.endswith('|all') or '|depth_' in k}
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
    rec.pop('tie_sensitivity_cons_vs_opt', None)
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
    mk = pool_markouts(recs)
    cen = {}
    for r in recs:
        for k, v in r['markout_censoring'].items():
            cen[k] = cen.get(k, 0) + v
    ties = dict(trades_in_window=sum(r['tie']['trades_in_window'] for r in recs),
                trades_tied_with_book=sum(r['tie']['trades_tied_with_book'] for r in recs),
                tied_timestamps=sum(r['tie']['tied_timestamps'] for r in recs),
                order_source=sorted({r['tie']['order_source'] for r in recs}), by_strategy={})
    for r in recs:
        for k, v in r['tie_sensitivity_cons_vs_opt'].items():
            a = ties['by_strategy'].setdefault(k, dict(maker_fills=[0, 0], maker_shares=[0.0, 0.0],
                                                       settled_net=[0.0, 0.0]))
            for f in ('maker_fills', 'maker_shares', 'settled_net'):
                for i in (0, 1):
                    a[f][i] = round(a[f][i] + (v[f][i] or 0), 4)
    return dict(
        schema_version=SCHEMA_VERSION, supersedes=SUPERSEDES, section='core',
        windows=len(recs), missing_expected=missing, errors=errors,
        ambiguous_settlement=[r['slug'] for r in recs if r['settlement']['ambiguous']],
        settlement=[[r['slug'], r['settlement']['up_won'], r['settlement']['label']] for r in recs],
        strategies=agg, markouts_pooled=mk, markout_censoring=cen, tie_sensitivity_cons_vs_opt=ties,
        params=dict(clip=CLIP, cap_clips=CAP_CLIPS, replenish_s=REPLENISH_S, latency_s=LATENCY_S,
                    taker_pair_max=TAKER_PAIR_MAX, taker_notional_max_per_order=TAKER_NOTIONAL_MAX,
                    maker_pair_max_BD=MAKER_PAIR_MAX, theta=str(THETA), decide_end_s=T_DECIDE_END,
                    forced_rebalance_s=T_FORCE, c_tilt_min=C_TILT_MIN, c_ask_max=C_ASK_MAX,
                    markout_stale_book_s=STALE_S),
        labels=dict(pnl='HYPOTHETICAL historical replay; settlement INFERRED from tape; not realized',
                    fees='MODELLED taker fee theta*q*p*(1-p) cent-rounded per order; maker 0; no rebates/rewards',
                    fills='event-driven: real trades crossing our touch price, risk-averse queue, %.3fs latency; '
                    'strategies = primary tie order (sequence field, else trade-before-book); '
                    'tie_sensitivity lists [conservative, optimistic book-before-trade]' % LATENCY_S,
                    markouts='mid_/micro_ vs fill price; pre_ vs PRE-trade mid; mean = trade-weighted over the '
                    'per-horizon finite count; window_mean = equal weight per window; censored obs are dropped',
                    data='derived aggregates only; no raw PMData rows emitted'))


def lock_summaries(locks):
    """-> one summary dict per split (ALL, and TRAIN / HELDOUT by window date when >= 2 dates are present)."""
    held = set(X.holdout_dates([r['date'] for r in locks]))
    env = os.environ.get('L5_PMDATA_HOLDOUT_FROM')          # optional YYYY-MM-DD: dates >= this are held out
    if env:
        held = {r['date'] for r in locks if r['date'] >= env}
    splits = [('ALL', locks)]
    if held and len(held) < len({r['date'] for r in locks}):
        splits += [('TRAIN', [r for r in locks if r['date'] not in held]),
                   ('HELDOUT', [r for r in locks if r['date'] in held])]
    P = X.Params(**LOCK_PARAMS)
    out = []
    for name, rs in splits:
        arms = {k: X.pool([r['arms'][k] for r in rs]) for k, _ in X.arms(P)} if rs else {}
        cmpr = {}
        for k, a in arms.items():
            if '|TAKER_LOCK_ADAPTIVE|' in k and k.count('|') == 2:
                f, m = arms[k.replace('ADAPTIVE', 'FIXED')], arms[k.replace('TAKER_LOCK_ADAPTIVE', 'MAKER_ONLY')]
                cmpr[k] = {('adaptive_minus_' + nm): {x: round(a[x] - o[x], 4) for x in (
                    'settled_net_inferred', 'worst_case_all_windows', 'locks', 'windows_locked_at_close',
                    'taker_shares', 'fees_taker_modelled')} for nm, o in (('fixed', f), ('maker_only', m))}
        out.append(dict(
            schema_version=SCHEMA_VERSION, supersedes=SUPERSEDES, section='lock_experiment', split=name,
            windows=len(rs), dates=sorted({r['date'] for r in rs}), heldout_dates=sorted(held),
            arms=arms, fixed_caps_vs_adaptive_quantities=cmpr,
            params=dict(LOCK_PARAMS, increment=P.increment, depth_levels=P.depth_levels,
                        latency_sens=list(P.latency_sens), theta_sens=list(P.theta_sens), window_marks=P.window_s),
            labels=dict(
                pnl='HYPOTHETICAL historical replay; settlement INFERRED from tape; not submitted/filled/realized',
                hypothetical_opportunities='one-second marks where the visible book offered a positive-floor '
                'completion for the arm\'s stranded inventory; NO execution claimed',
                executable_modeled_fills='fills produced by the latency/queue/depth model (CONS and OPT bounds)',
                floor='guaranteed only GIVEN the modeled fills; never includes EV, rebates or rewards',
                fees='MODELLED taker theta*sum(q*p*(1-p)) cent-rounded per order; maker 0',
                split='nothing is fitted: TRAIN/HELDOUT is a reporting split by window date',
                arm_key='T<ticks below best bid>|<mode>|<queue+tie bound>[|lat<s>|theta<x> sensitivity]')))
    return out


def main(root=None, out=None, write=True):
    out = out or sys.stdout
    root = root or STATE_ROOT
    run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    files = find_windows(root)
    missing = [s for s in EXPECTED if s not in files] if any(s in files for s in EXPECTED) else \
        ([] if files else list(EXPECTED))
    recs, locks, errors, lines = [], [], [], []
    for slug, (p, tp) in sorted(files.items(), key=lambda kv: S.window_start_ns(kv[0])):
        try:
            rec, lock = analyse_window(slug, p, tp)
        except Exception as e:   # report the type only; messages could echo data
            errors.append([slug, type(e).__name__])
            continue
        recs.append(rec)
        locks.append(lock)
        for r in (rec, lock):
            line = _shrink(r)
            lines.append(line)
            print('L5_PMDATA_ANALYSIS_WINDOW ' + line, file=out, flush=True)
    summ = summary(recs, missing, errors)
    summs = [summ] + lock_summaries(locks)
    od = os.path.join(root, 'pmdata', 'analysis', run_id)
    for sm in summs:
        sm['run_id'] = run_id
        if write:
            sm['written_to'] = od
    if write:
        os.makedirs(od, exist_ok=True)
        with open(os.path.join(od, 'windows.jsonl'), 'w') as f:
            f.write(''.join(x + '\n' for x in lines))
        with open(os.path.join(od, 'summary.json'), 'w') as f:
            f.write(json.dumps(dict(schema_version=SCHEMA_VERSION, run_id=run_id, sections=summs), sort_keys=True,
                               default=str) + '\n')
    for sm in summs:
        sline = json.dumps(sm, sort_keys=True, default=str)
        if len(sline) > MAX_LINE:
            sm = {k: v for k, v in sm.items() if k not in ('markouts_pooled', 'fixed_caps_vs_adaptive_quantities')}
            sm['truncated_for_line_limit'] = True
            sline = json.dumps(sm, sort_keys=True, default=str)
        print('L5_PMDATA_ANALYSIS_SUMMARY ' + sline, file=out, flush=True)
    return 0 if recs and not errors else 1


if __name__ == '__main__':
    sys.exit(main())
