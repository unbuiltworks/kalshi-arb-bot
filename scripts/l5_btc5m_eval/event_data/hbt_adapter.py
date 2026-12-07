"""PMData Polymarket US L2 + trades -> hftbacktest event arrays (and normalized book frames). Read-only research.

Semantics (PMData schema https://pmdata.dev/docs/schemas/polymarket-us/):
  * One PMUS market = one contract and ONE order book, priced in the LONG outcome (catalog yes_outcome; for
    BTC Up/Down the long outcome is Up: our execution sends UP as ORDER_SIDE_BUY + ORDER_INTENT_BUY_LONG and DOWN
    as ORDER_SIDE_SELL + ORDER_INTENT_BUY_SHORT, src/l5_live_execution.py). side='UP' keeps the book as is;
    side='DOWN' is the complement view: price p -> 1-p, bids <-> asks, trade aggressor flips. A DOWN buy rests in
    the SAME physical queue as a long sell, so a backtest of both legs uses ONE asset (UP view) with DOWN buys
    submitted as long sells at 1-p (see hbt_benchmark.py); the DOWN view is for features and diagnostics.
  * Every L2 row is a complete book. File row order is the replay order (exchange time, then receive time) and
    is never re-sorted. The first applied OPEN row (and the first after any non-OPEN interval) becomes
    DEPTH_CLEAR (both sides) + DEPTH_SNAPSHOT events; every later row becomes DEPTH_EVENT diffs against the last
    APPLIED book (qty 0 = level removed), which keeps hftbacktest's queue-position estimates alive. mode='snapshot'
    instead clears and re-snapshots on every row (resets queue estimates; for comparison only).
  * Market state: only MARKET_STATE_OPEN rows are applied. Leaving OPEN emits clears on both sides (no book, so
    no quoting and no fills); the count and duration of non-OPEN rows are reported.
  * Crossed / locked / one-sided / invalid / off-tick books are COUNTED in the report. Default crossed='skip'
    does not apply a crossed or locked row (the next valid row diffs against the last applied book);
    crossed='apply' applies it. Invalid rows (unsorted, NaN, negative size) are never applied. Off-tick prices
    are snapped to the 0.01 tick and counted.
  * Quantities stay fractional (contracts; our orders are fractional, e.g. 0.07). Default lot 0.01.
  * Timestamps: exch_ts = PMData `timestamp` (venue transactTime / tradeTime), local_ts = `local_timestamp`
    (PMData receive time, AWS us-east-1). Within each file exchange time is made non-decreasing (cumulative max;
    clamps counted); a negative receive lag is clamped to 0 (counted). L2 and trades are merged by exchange time,
    a trade before a book row at the same instant (the row then shows the post-trade book). Exchange and local
    orderings are reconciled with hftbacktest's correct_event_order (EXCH/LOCAL flags), then validated.
  * Trades: aggressor = taker_side (ORDER_SIDE_BUY -> BUY_EVENT). Consistency with taker_intent
    (BUY side <-> BUY_LONG / SELL_SHORT; SELL side <-> SELL_LONG / BUY_SHORT) and maker_side (opposite) is
    counted; when taker_side is missing the intent decides. Non-NEW trade states are counted, still applied.

The same interface accepts our own recorder tape (src/pmus_ws_evidence_recorder.py rows
{"kind": "ws", "t": <receive iso>, "msg": <raw venue message>}) via recorder_to_pmdata().
"""
import json
import math

import numpy as np
import pandas as pd

TICK = 0.01
LOT = 0.01
OPEN = 'MARKET_STATE_OPEN'
NS = 1_000_000_000

try:
    from hftbacktest import (DEPTH_EVENT, TRADE_EVENT, DEPTH_CLEAR_EVENT, DEPTH_SNAPSHOT_EVENT, BUY_EVENT,
                             SELL_EVENT, EXCH_EVENT, LOCAL_EVENT)
    from hftbacktest.binding import event_dtype
except Exception:  # pragma: no cover - hftbacktest is optional for the frame functions
    DEPTH_EVENT, TRADE_EVENT, DEPTH_CLEAR_EVENT, DEPTH_SNAPSHOT_EVENT = 1, 2, 3, 4
    EXCH_EVENT, LOCAL_EVENT, BUY_EVENT, SELL_EVENT = 1 << 31, 1 << 30, 1 << 29, 1 << 28
    event_dtype = np.dtype([('ev', 'u8'), ('exch_ts', 'i8'), ('local_ts', 'i8'), ('px', 'f8'), ('qty', 'f8'),
                            ('order_id', 'u8'), ('ival', 'i8'), ('fval', 'f8')], align=True)

BUY_SIDE_INTENTS = {'ORDER_INTENT_BUY_LONG', 'ORDER_INTENT_SELL_SHORT'}
SELL_SIDE_INTENTS = {'ORDER_INTENT_SELL_LONG', 'ORDER_INTENT_BUY_SHORT'}


def _ns(series):
    """-> int64 NANOSECONDS since epoch, whatever the column's stored resolution. pandas >= 2 keeps a parquet
    column's own unit (datetime64[us] / [ms]) and pandas 3 parses strings to [us]; a bare astype('int64') then
    returns micro/milliseconds, which every caller here compares against nanosecond window bounds."""
    return pd.to_datetime(series, utc=True).dt.as_unit('ns').astype('int64').to_numpy()


def _snap(p, tick):
    return round(round(p / tick) * tick, 6)


def _levels(prices, sizes, tick, rep):
    """-> dict price->qty (snapped), or None if the side is invalid."""
    prices = list(prices) if prices is not None else []
    sizes = list(sizes) if sizes is not None else []
    if len(prices) != len(sizes):
        return None
    out = {}
    for p, q in zip(prices, sizes):
        p, q = float(p), float(q)
        if not (math.isfinite(p) and math.isfinite(q)) or not 0 <= p <= 1 or q < 0:
            return None
        s = _snap(p, tick)
        if abs(s - p) > 1e-9:
            rep['off_tick_prices'] += 1
        if q > 0:
            out[s] = out.get(s, 0.0) + q
    return out


def _sorted_ok(prices, desc):
    prices = list(prices) if prices is not None else []
    return prices == sorted(set(prices), reverse=desc)


def new_report():
    return dict(l2_rows=0, l2_in_range=0, applied_rows=0, open_rows=0, non_open_rows=0, non_open_states={},
                non_open_seconds=0.0, open_intervals=0, invalid_rows=0, crossed_rows=0, locked_rows=0,
                crossed_or_locked_skipped=0, crossed_or_locked_seconds=0.0, one_sided_rows=0, empty_rows=0,
                off_tick_prices=0, exch_ts_clamped=0, negative_lag_clamped=0, trades=0, trades_in_range=0,
                trades_buy_aggr=0, trades_sell_aggr=0, trades_side_intent_mismatch=0,
                trades_maker_taker_same_side=0, trades_no_side=0, trades_non_new_state={},
                trades_while_not_open=0, trades_outside_touch=0, trades_book_lags_trade=0, events=0, local_reordered=0)


def normalize_books(l2, side='UP', tick=TICK, rep=None):
    """-> list of dict(exch, local, state, bids, asks, flag) in FILE order (complement for side='DOWN').
    flag in {'OK', 'CROSSED', 'LOCKED', 'ONE_SIDED', 'EMPTY', 'INVALID', 'NOT_OPEN'}."""
    rep = rep if rep is not None else new_report()
    if len(l2) == 0:
        return []
    ex = _ns(l2['timestamp'])
    lo = _ns(l2['local_timestamp'])
    exm = np.maximum.accumulate(ex)
    rep['exch_ts_clamped'] += int((exm != ex).sum())
    lom = np.maximum(lo, exm)
    rep['negative_lag_clamped'] += int((lo < exm).sum())
    out = []
    cols = [l2[c].to_numpy() for c in ('bid_prices', 'bid_sizes', 'offer_prices', 'offer_sizes', 'state')]
    for i in range(len(l2)):
        bp, bs, ap, as_, st = (c[i] for c in cols)
        rep['l2_rows'] += 1
        r = dict(exch=int(exm[i]), local=int(lom[i]), state=st, bids=None, asks=None, row=i)   # row = file position
        if st != OPEN:
            r['flag'] = 'NOT_OPEN'
            out.append(r)
            continue
        if not (_sorted_ok(bp, True) and _sorted_ok(ap, False)):
            r['flag'] = 'INVALID'
            out.append(r)
            continue
        b = _levels(bp, bs, tick, rep)
        a = _levels(ap, as_, tick, rep)
        if b is None or a is None:
            r['flag'] = 'INVALID'
            out.append(r)
            continue
        if side == 'DOWN':
            b, a = ({_snap(1 - p, tick): q for p, q in a.items()}, {_snap(1 - p, tick): q for p, q in b.items()})
        r['bids'], r['asks'] = b, a
        if b and a:
            bb, ba = max(b), min(a)
            r['flag'] = 'CROSSED' if bb > ba + 1e-9 else ('LOCKED' if abs(bb - ba) < 1e-9 else 'OK')
        else:
            r['flag'] = 'EMPTY' if not b and not a else 'ONE_SIDED'
        out.append(r)
    return out


def normalize_trades(trades, side='UP', tick=TICK, rep=None):
    """-> list of dict(exch, local, px, qty, aggr (+1 buy-initiated in the chosen view, -1 sell), state, row)."""
    rep = rep if rep is not None else new_report()
    if trades is None or len(trades) == 0:
        return []
    ex = _ns(trades['timestamp'])
    lo = _ns(trades['local_timestamp'])
    exm = np.maximum.accumulate(ex)
    rep['exch_ts_clamped'] += int((exm != ex).sum())
    rep['negative_lag_clamped'] += int((lo < exm).sum())
    lom = np.maximum(lo, exm)
    out = []
    for i, r in enumerate(trades.to_dict('records')):
        rep['trades'] += 1
        ts, ti = r.get('taker_side'), r.get('taker_intent')
        ms = r.get('maker_side')
        by_side = 1 if ts == 'ORDER_SIDE_BUY' else (-1 if ts == 'ORDER_SIDE_SELL' else 0)
        by_int = 1 if ti in BUY_SIDE_INTENTS else (-1 if ti in SELL_SIDE_INTENTS else 0)
        if by_side and by_int and by_side != by_int:
            rep['trades_side_intent_mismatch'] += 1
        if ms is not None and ms == ts:
            rep['trades_maker_taker_same_side'] += 1
        aggr = by_side or by_int
        if aggr == 0:
            rep['trades_no_side'] += 1
        st = r.get('state') or 'MISSING'
        if st != 'TRADE_STATE_NEW':
            rep['trades_non_new_state'][st] = rep['trades_non_new_state'].get(st, 0) + 1
        px = _snap(float(r['price']), tick)
        if side == 'DOWN':
            px, aggr = _snap(1 - px, tick), -aggr
        out.append(dict(exch=int(exm[i]), local=int(lom[i]), px=px, qty=float(r['quantity']), aggr=aggr,
                        state=st, row=i))
    return out


def _depth_events(prev, new, flag_side, ts, lts, out, snapshot):
    if snapshot:
        for p in sorted(new):
            out.append((DEPTH_SNAPSHOT_EVENT | flag_side, ts, lts, p, new[p]))
        return
    for p in sorted(set(prev) | set(new)):
        q0, q1 = prev.get(p, 0.0), new.get(p, 0.0)
        if abs(q0 - q1) > 1e-12:
            out.append((DEPTH_EVENT | flag_side, ts, lts, p, q1))


def build_events(l2, trades=None, side='UP', t_from_ns=None, t_to_ns=None, crossed='skip', mode='diff',
                 tick=TICK, correct_order=True):
    """-> (hftbacktest event ndarray, report dict, applied-book list). Books before t_from_ns only seed the
    initial snapshot (the last OPEN valid row before t_from_ns)."""
    assert crossed in ('skip', 'apply') and mode in ('diff', 'snapshot') and side in ('UP', 'DOWN')
    rep = new_report()
    books = normalize_books(l2, side, tick, rep)
    trs = normalize_trades(trades, side, tick, rep)
    lo_t = -2 ** 62 if t_from_ns is None else t_from_ns
    hi_t = 2 ** 62 if t_to_ns is None else t_to_ns
    # seed: last OPEN valid (non-crossed unless apply) row before lo_t
    start = 0
    for i, b in enumerate(books):
        if b['exch'] >= lo_t:
            start = i
            break
    else:
        start = len(books)
    seed = None
    for j in range(start - 1, -1, -1):
        b = books[j]
        if b['flag'] == 'NOT_OPEN':
            break
        if b['flag'] in ('OK', 'ONE_SIDED') or (crossed == 'apply' and b['flag'] in ('CROSSED', 'LOCKED')):
            seed = b
            break
    raw = []           # (ev, exch, local, px, qty, rank, seq)
    cur = None         # last applied (bids, asks) or None when no book
    seq = 0
    last_ts = None
    last_flag = None
    applied = []

    def emit_clear(ts, lts):
        nonlocal seq
        raw.append((DEPTH_CLEAR_EVENT | BUY_EVENT, ts, lts, 0.0, 0.0, 1, seq))
        raw.append((DEPTH_CLEAR_EVENT | SELL_EVENT, ts, lts, 1.0, 0.0, 1, seq + 1))
        seq += 2

    rows = ([seed] if seed is not None else []) + [b for b in books[start:] if b['exch'] <= hi_t]
    for b in rows:
        rep['l2_in_range'] += 1
        ts, lts = b['exch'], b['local']
        if last_ts is not None and last_flag in ('NOT_OPEN', 'CROSSED', 'LOCKED'):
            dur = (ts - last_ts) / NS
            if last_flag == 'NOT_OPEN':
                rep['non_open_seconds'] += dur
            else:
                rep['crossed_or_locked_seconds'] += dur
        last_ts, last_flag = ts, b['flag']
        f = b['flag']
        if f == 'NOT_OPEN':
            rep['non_open_rows'] += 1
            rep['non_open_states'][b['state']] = rep['non_open_states'].get(b['state'], 0) + 1
            if cur is not None:
                emit_clear(ts, lts)
                cur = None
            continue
        rep['open_rows'] += 1
        if f == 'INVALID':
            rep['invalid_rows'] += 1
            continue
        if f == 'CROSSED':
            rep['crossed_rows'] += 1
        elif f == 'LOCKED':
            rep['locked_rows'] += 1
        elif f == 'ONE_SIDED':
            rep['one_sided_rows'] += 1
        elif f == 'EMPTY':
            rep['empty_rows'] += 1
        if f in ('CROSSED', 'LOCKED') and crossed == 'skip':
            rep['crossed_or_locked_skipped'] += 1
            continue
        out = []
        snap = cur is None or mode == 'snapshot'
        if snap:
            if cur is None:
                rep['open_intervals'] += 1
            emit_clear(ts, lts)
            _depth_events({}, b['bids'], BUY_EVENT, ts, lts, out, True)
            _depth_events({}, b['asks'], SELL_EVENT, ts, lts, out, True)
        else:
            _depth_events(cur[0], b['bids'], BUY_EVENT, ts, lts, out, False)
            _depth_events(cur[1], b['asks'], SELL_EVENT, ts, lts, out, False)
        for e in out:
            raw.append(e + (1, seq))
            seq += 1
        cur = (b['bids'], b['asks'])
        rep['applied_rows'] += 1
        applied.append(b)
    # trades in range, with the book state they arrived in (diagnostics)
    bi = 0
    open_now = None
    for t in trs:
        if not lo_t <= t['exch'] <= hi_t:
            continue
        rep['trades_in_range'] += 1
        while bi < len(applied) and applied[bi]['exch'] < t['exch']:
            bi += 1
        prev = applied[bi - 1] if bi > 0 else None

        def outside(b):
            return ((t['aggr'] > 0 and b['asks'] and t['px'] < min(b['asks']) - 1e-9) or
                    (t['aggr'] < 0 and b['bids'] and t['px'] > max(b['bids']) + 1e-9))
        if prev is None:
            rep['trades_while_not_open'] += 1
        elif outside(prev):
            # the venue's book message often carries a transactTime a few tens of ms AFTER the trade it reflects
            # (a new level posted and taken at once): count separately when the NEXT book (<= 250 ms) agrees
            nxt = applied[bi] if bi < len(applied) else None
            if nxt is not None and nxt['exch'] - t['exch'] <= 250_000_000 and not outside(nxt):
                rep['trades_book_lags_trade'] += 1
            else:
                rep['trades_outside_touch'] += 1
        if t['aggr'] > 0:
            rep['trades_buy_aggr'] += 1
            flag = BUY_EVENT
        elif t['aggr'] < 0:
            rep['trades_sell_aggr'] += 1
            flag = SELL_EVENT
        else:
            flag = 0
        raw.append((TRADE_EVENT | flag, t['exch'], t['local'], t['px'], t['qty'], 0, seq))
        seq += 1
    raw.sort(key=lambda e: (e[1], e[5], e[6]))
    ev = np.zeros(len(raw), event_dtype)
    for i, e in enumerate(raw):
        ev[i]['ev'], ev[i]['exch_ts'], ev[i]['local_ts'], ev[i]['px'], ev[i]['qty'] = e[0], e[1], e[2], e[3], e[4]
    if not correct_order or len(ev) == 0:
        ev['ev'] |= EXCH_EVENT | LOCAL_EVENT
    else:
        ev = dual_order(ev, rep)
    rep['events'] = int(len(ev))
    return ev, rep, applied


def dual_order(ev, rep=None):
    """Give events EXCH/LOCAL flags. If receive order already equals exchange order both flags are set on every
    row; otherwise hftbacktest's correct_event_order splits rows so each stream is in its own time order."""
    loc = ev['local_ts']
    if len(ev) < 2 or np.all(np.diff(loc) >= 0):
        ev = ev.copy()
        ev['ev'] |= EXCH_EVENT | LOCAL_EVENT
        return ev
    from hftbacktest.data import correct_event_order, validate_event_order
    si = np.arange(len(ev))
    li = np.argsort(loc, kind='stable')
    if rep is not None:
        rep['local_reordered'] = int((li != si).sum())
    out = correct_event_order(ev, si, li)
    validate_event_order(out)
    return out


def book_frame(l2, side='UP', tick=TICK, levels=5, open_only=True):
    """Normalized top-of-book frame in file order: exch_ns, local_ns, flag, bb, ba, bq, aq, and bpx_i/bq_i/apx_i/aq_i
    for i < levels (NaN-padded). Crossed/locked rows are kept and flagged (callers decide)."""
    rep = new_report()
    rows = []
    for b in normalize_books(l2, side, tick, rep):
        if open_only and b['flag'] in ('NOT_OPEN', 'INVALID'):
            continue
        r = dict(exch_ns=b['exch'], local_ns=b['local'], flag=b['flag'])
        bids = sorted((b['bids'] or {}).items(), reverse=True)
        asks = sorted((b['asks'] or {}).items())
        for i in range(levels):
            r['bpx%d' % i], r['bq%d' % i] = bids[i] if i < len(bids) else (np.nan, np.nan)
            r['apx%d' % i], r['aq%d' % i] = asks[i] if i < len(asks) else (np.nan, np.nan)
        rows.append(r)
    df = pd.DataFrame(rows)
    if len(df):
        df['bb'], df['ba'], df['bq'], df['aq'] = df.bpx0, df.apx0, df.bq0, df.aq0
    return df, rep


def trade_frame(trades, side='UP', tick=TICK):
    rep = new_report()
    return pd.DataFrame(normalize_trades(trades, side, tick, rep)), rep


# ------------------------------------------------------------------ our recorder's tape -> PMData schema
def _val(x):
    if isinstance(x, dict):
        x = x.get('value', x.get('px'))
    return None if x is None else float(x)


def _walk(msg, kinds, out):
    if isinstance(msg, list):
        for m in msg:
            _walk(m, kinds, out)
        return
    if not isinstance(msg, dict):
        return
    for k in kinds:
        if isinstance(msg.get(k), dict):
            out.append((k, msg[k]))
    for v in msg.values():
        if isinstance(v, (dict, list)):
            _walk(v, kinds, out)


def recorder_to_pmdata(rows, slug=None):
    """Our pmus-ws-evidence-recorder JSONL rows -> (l2 DataFrame, trades DataFrame) in the PMData schema.
    Exchange time = marketData.transactTime / trade.tradeTime; local time = the recorder's receive time `t`.
    Field names follow the venue WS schema PMData documents (bids[].px.value, bids[].qty, offers, state,
    trade.price.value, trade.quantity.value, maker/taker side+intent, id, state). Rows lacking an exchange time
    are dropped and counted in the returned frames' attrs['dropped_no_exch_ts']."""
    L, T = [], []
    dropped = 0
    for row in rows:
        if isinstance(row, str):
            row = json.loads(row)
        if row.get('kind') != 'ws':
            continue
        found = []
        _walk(row.get('msg'), ('marketData', 'trade'), found)
        for kind, m in found:
            s = m.get('marketSlug') or m.get('market_slug')
            if slug and s != slug:
                continue
            if kind == 'marketData':
                ts = m.get('transactTime') or m.get('transact_time')
                if not ts:
                    dropped += 1
                    continue
                bids = m.get('bids') or []
                offers = m.get('offers') or m.get('asks') or []
                L.append(dict(market_slug=s, timestamp=pd.Timestamp(ts), local_timestamp=pd.Timestamp(row['t']),
                              event_type='marketData',
                              bid_prices=[_val(x.get('px')) for x in bids], bid_sizes=[_val(x.get('qty')) for x in bids],
                              offer_prices=[_val(x.get('px')) for x in offers],
                              offer_sizes=[_val(x.get('qty')) for x in offers], state=m.get('state')))
            else:
                ts = m.get('tradeTime') or m.get('trade_time')
                if not ts:
                    dropped += 1
                    continue
                mk, tk = m.get('maker') or {}, m.get('taker') or {}
                T.append(dict(market_slug=s, timestamp=pd.Timestamp(ts), local_timestamp=pd.Timestamp(row['t']),
                              event_type='trade', price=_val(m.get('price')), quantity=_val(m.get('quantity')),
                              maker_side=mk.get('side'), maker_intent=mk.get('intent'), taker_side=tk.get('side'),
                              taker_intent=tk.get('intent'), trade_id=m.get('id'), state=m.get('state')))
    l2, tr = pd.DataFrame(L), pd.DataFrame(T)
    # recorder rows are in receive order; PMData files are in exchange order -> stable sort by exchange time
    if len(l2):
        l2 = l2.sort_values(['timestamp', 'local_timestamp'], kind='stable').reset_index(drop=True)
    if len(tr):
        tr = tr.sort_values(['timestamp', 'local_timestamp'], kind='stable').reset_index(drop=True)
    l2.attrs['dropped_no_exch_ts'] = tr.attrs['dropped_no_exch_ts'] = dropped
    return l2, tr


def load_pmdata(l2_path, trades_path=None):
    l2 = pd.read_parquet(l2_path)
    tr = pd.read_parquet(trades_path) if trades_path else None
    return l2, tr
