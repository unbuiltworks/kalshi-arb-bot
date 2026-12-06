"""Per-window audit + coverage + settlement inference for downloaded PMData BTC5m market-days. Read-only.

For every data/pmdata/l2/{date}/{slug}.parquet (and its trades file):
  * pmus_event_audit.audit (time stats, invalid/crossed/one-sided books, trade values, duplicates, states);
  * hbt_adapter report over the window span [start - 120 s, start + 330 s] (applied/crossed/locked/one-sided rows,
    non-OPEN states and seconds, off-tick, clamps, trade side/intent conflicts, trades outside the touch);
  * coverage: first / last OPEN valid book and first / last trade relative to the window start (s), the largest gap
    between OPEN book rows inside [0, 300) s, receive lag (local - exchange) p50 / p99 in ms;
  * settlement inference (hbt_benchmark.infer_settlement): up_won, label (INFERRED_FINAL_BOOK or AMBIGUOUS_*),
    final OPEN mid and its time; plus the last-trade price as a cross-check.
Writes windows.csv (one row per market-day, the consumer-facing index) and audit.jsonl (full dicts).
usage: python3 -I pmdata_summary.py [--dir data/pmdata] [--out reports/evidence/pmdata_20261206]
"""
import argparse
import csv
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
sys.path.insert(0, HERE)
import hbt_adapter as A  # noqa: E402
import hbt_benchmark as B  # noqa: E402
import pmus_event_audit as AU  # noqa: E402

NS = A.NS


def window_start_ns(slug):
    return pd.Timestamp('%sT%s:%s:00Z' % (slug[-16:-6], slug[-5:-3], slug[-3:-1])).value


def _win(path, start):
    t = np.clip((path.t - start) / NS, 0, 300)
    dur = np.diff(np.r_[t, 300.0])
    one = ~(np.isfinite(path.bb) & np.isfinite(path.ba))
    return t, dur, one


def _one_sided(path, start):
    if not len(path.t):
        return None
    t, dur, one = _win(path, start)
    return float(dur[one].sum())


def _first_one_sided(path, start):
    if not len(path.t):
        return None
    t, dur, one = _win(path, start)
    k = np.where(one & (t > 0) & (dur > 0))[0]
    return float(t[k[0]]) if len(k) else None


def summarize(slug, l2, tr):
    start = window_start_ns(slug)
    row = dict(slug=slug, date=slug[-16:-6], window_start_utc=pd.Timestamp(start, tz='UTC').isoformat())
    try:
        au = AU.audit(l2, tr if tr is not None else pd.DataFrame(columns=list(l2.columns[:4]) + [
            'price', 'quantity', 'trade_id', 'maker_side', 'maker_intent', 'taker_side', 'taker_intent']))
    except Exception as e:  # report, never hide
        au = dict(error='%s: %s' % (type(e).__name__, e))
    ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * NS, t_to_ns=start + 330 * NS)
    path = B.Path(applied)
    ltp = float(tr.sort_values('timestamp', kind='stable').price.iloc[-1]) if tr is not None and len(tr) else None
    up, lab = B.infer_settlement(path, start, ltp)
    rel = lambda ns: (ns - start) / NS
    ok = applied
    ts = np.array([b['exch'] for b in ok], dtype=np.int64)
    inwin = ts[(ts >= start) & (ts < start + 300 * NS)]
    gaps = np.diff(np.concatenate([[start], inwin, [start + 300 * NS]])) / NS if len(inwin) else np.array([300.0])
    lag = (A._ns(l2['local_timestamp']) - A._ns(l2['timestamp'])) / 1e6
    lag_open = lag[(l2.state == A.OPEN).to_numpy()]
    i_end = path.at(start + int((B.T_END + 60) * NS))
    row.update(
        l2_rows=len(l2), trades=0 if tr is None else len(tr),
        first_open_book_s=rel(ts[0]) if len(ts) else None, last_open_book_s=rel(ts[-1]) if len(ts) else None,
        max_book_gap_in_window_s=float(gaps.max()),
        first_trade_s=rel(A._ns(tr['timestamp']).min()) if tr is not None and len(tr) else None,
        last_trade_s=rel(A._ns(tr['timestamp']).max()) if tr is not None and len(tr) else None,
        last_trade_px=float(tr.sort_values('timestamp', kind='stable').price.iloc[-1]) if tr is not None and len(tr) else None,
        recv_lag_open_ms_p50=float(np.median(lag_open)) if len(lag_open) else None,
        recv_lag_open_ms_p99=float(np.quantile(lag_open, .99)) if len(lag_open) else None,
        recv_lag_open_ms_min=float(lag_open.min()) if len(lag_open) else None,
        settle_up_won=up, settle_label=lab, ambiguous=up is None,
        final_open_mid=float(path.mid[i_end]) if i_end is not None and i_end >= 0 else None,
        final_best_bid=float(path.bb[i_end]) if i_end is not None and i_end >= 0 else None,
        final_best_ask=float(path.ba[i_end]) if i_end is not None and i_end >= 0 else None,
        final_open_mid_s=rel(path.t[i_end]) if i_end is not None and i_end >= 0 else None,
        one_sided_s_in_window=_one_sided(path, start),
        first_one_sided_s=_first_one_sided(path, start),
        median_spread_ticks=float(np.nanmedian((path.ba - path.bb)[(path.t >= start) & (path.t < start + 300 * NS)]) / 0.01)
        if len(path.t) else None,
        median_touch_size=float(np.nanmedian(np.r_[path.bq, path.aq])) if len(path.t) else None,
        **{'ad_' + k: (json.dumps(v) if isinstance(v, dict) else v) for k, v in rep.items()})
    return row, dict(audit=au, adapter=rep)


def files(d):
    for p in sorted(glob.glob(os.path.join(d, 'l2', '*', '*.parquet'))):
        date, slug = p.split(os.sep)[-2], os.path.basename(p)[:-8]
        tp = os.path.join(d, 'trades', date, slug + '.parquet')
        yield slug, p, tp if os.path.exists(tp) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', default=os.path.join(ROOT, 'data', 'pmdata'))
    ap.add_argument('--out', default=os.path.join(ROOT, 'reports', 'evidence', 'pmdata_20261206'))
    a = ap.parse_args()
    rows, full = [], []
    for slug, p, tp in files(a.dir):
        l2 = pd.read_parquet(p)
        tr = pd.read_parquet(tp) if tp else None
        r, f = summarize(slug, l2, tr)
        rows.append(r)
        full.append(dict(slug=slug, l2=os.path.relpath(p, ROOT), trades=tp and os.path.relpath(tp, ROOT), **f))
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, 'windows.csv'), 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(a.out, 'audit.jsonl'), 'w') as fh:
        for f in full:
            fh.write(json.dumps(f, default=str) + '\n')
    df = pd.DataFrame(rows)
    num = ['l2_rows', 'trades', 'first_open_book_s', 'last_open_book_s', 'max_book_gap_in_window_s', 'first_trade_s',
           'last_trade_s', 'recv_lag_open_ms_p50', 'recv_lag_open_ms_p99', 'one_sided_s_in_window', 'first_one_sided_s', 'median_spread_ticks', 'median_touch_size',
           'final_open_mid_s']
    print('market-days %d, dates %s' % (len(df), dict(df.date.value_counts().sort_index())))
    print(df[num].describe(percentiles=[.1, .5, .9]).T.round(3).to_string())
    print('settlement labels:', dict(df.settle_label.str.replace(r'(_\d\.\d+|_nan)+$', '', regex=True).value_counts()),
          '| up_won:', dict(df.settle_up_won.value_counts(dropna=False)))
    for k in ('ad_crossed_rows', 'ad_locked_rows', 'ad_one_sided_rows', 'ad_empty_rows', 'ad_invalid_rows',
              'ad_off_tick_prices', 'ad_exch_ts_clamped', 'ad_negative_lag_clamped', 'ad_trades_side_intent_mismatch',
              'ad_trades_maker_taker_same_side', 'ad_trades_no_side', 'ad_trades_outside_touch',
              'ad_trades_book_lags_trade', 'ad_trades_in_range',
              'ad_trades_while_not_open', 'ad_local_reordered', 'ad_crossed_or_locked_seconds', 'ad_non_open_seconds'):
        print('  %-36s total %10.2f  windows>0 %d' % (k, df[k].sum(), int((df[k] > 0).sum())))
    print('  non-OPEN states:', json.dumps(
        {s: int(sum(json.loads(x).get(s, 0) for x in df.ad_non_open_states)) for s in
         sorted({k for x in df.ad_non_open_states for k in json.loads(x)})}))


if __name__ == '__main__':
    main()
