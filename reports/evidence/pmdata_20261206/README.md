# PMData BTC5m event tape (Polymarket US): how to consume it

These are 40 BTC5m market-days, 2026-11-08 to 2026-11-14. Six per day on Nov 8–12, five per day on Nov 13–14. The windows were picked outcome-blind and round-robin by `manifest_btc5m_20261108_14.json`.

Each market-day has two files, an L2 book file and a trades file, so the set is 80 downloads. The download ledger is `download_ledger.jsonl`. It holds the HTTP status and sha256 of every request and never the key.

None of these windows contain our orders. Every P&L built on this tape is simulated. It is never realized.

## Files

Raw parquet lives locally and is not committed: `data/pmdata/{l2,trades}/{YYYY-MM-DD}/{slug}.parquet` (8.3 MB in total).
- The raw files were LOST (untracked folder, container restart). Do not use the old re-fetch command: it is superseded by the cache-first, quota-bucketed `pmdata_fetch.py`. See `scripts/l5_btc5m_eval/event_data/PMDATA_CACHE.md`.
- That command costs nothing for files already in the ledger whose sha256 still matches.

Index: `windows.csv`, one row per market-day.
- `window_start_utc`: the slug time is the window START, and the window runs 300 s.
- `settle_up_won`, `settle_label`, `ambiguous`: see the settlement section below.
- Coverage relative to the window start: `first_open_book_s`, `last_open_book_s`, `first_trade_s`, `last_trade_s`, `max_book_gap_in_window_s`.
- Book state: `one_sided_s_in_window`, `first_one_sided_s`.
- Receive lag over OPEN rows: `recv_lag_open_ms_p50` and `_p99`.
- `ad_*` columns hold the adapter's quality counters.

Full audit dicts: `audit.jsonl`. The summary is `audit_summary_out.txt`, produced by `pmdata_summary.py`.

## Settlement: inferred, with ambiguity flags

The tape has no settlement field. `hbt_benchmark.infer_settlement(path, start_ns, last_trade_px)` uses the last OPEN book after t = 290 s and applies these rules:
- **Two-sided book:** Up if mid ≥ 0.85, Down if mid ≤ 0.15.
- **Bid-only book:** Up if the best bid ≥ 0.85.
- **Ask-only book:** Down if the best ask ≤ 0.15.
- **Anything else:** `AMBIGUOUS_*`.
- **Conflict:** if the last trade price sits on the other side of 0.5, the label is `AMBIGUOUS_CONFLICT_LAST_TRADE`.

All 40 windows are unambiguous: 18 Up and 22 Down. In every one, the final book is one-sided at about 299 s (bids up to 0.99 with no asks, or the reverse), and the last trade agrees.

Use rows with `ambiguous == False` only. The labels say `INFERRED`, because this is not a venue settlement record.

## Adapter API (`scripts/l5_btc5m_eval/event_data/hbt_adapter.py`)

```python
import pandas as pd, sys; sys.path.insert(0, 'scripts/l5_btc5m_eval/event_data')
import hbt_adapter as A, hbt_benchmark as B
l2 = pd.read_parquet('data/pmdata/l2/2026-11-10/cpc-btc-updown-5m-2026-11-10-1100z.parquet')
tr = pd.read_parquet('data/pmdata/trades/2026-11-10/cpc-btc-updown-5m-2026-11-10-1100z.parquet')
start = pd.Timestamp('2026-11-10T11:00:00Z').value
ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * A.NS, t_to_ns=start + 330 * A.NS)
# ev: hftbacktest event array; rep: quality counters; applied: list of dict(exch, local, bids{px: qty}, asks, flag)
books, _ = A.book_frame(l2, 'DOWN', levels=5)   # top-N frame in the DOWN (complement) view
trades = A.normalize_trades(tr, 'UP')            # dict(exch, local, px, qty, aggr=+1 buy-initiated / -1 sell)
path = B.Path(applied)                           # UP-view top of book over time; path.own_mid(ns, 'DOWN') etc.
up_won, label = B.infer_settlement(path, start, float(tr.price.iloc[-1]))
steps = B.step_rows(path, start)                 # STEP-like rows at the lane's decision clock (3.5 + 5.5k s)
```

Every iterator over the downloaded set is `B.pmdata_windows('data/pmdata')`, which yields `(slug, l2, trades, None)`.

## Semantics and data caveats

- **Prices.** Prices are for the long outcome. Long = Yes = Up. The DOWN view is 1−p with bids and asks swapped.
- **File order.** Every L2 row is a full book, and the file order is the replay order. Do not re-sort.
- **One book per market.** A DOWN buy rests in the same queue as a long sell.
- **Coverage.**
  - The book starts at the window open: the first OPEN book arrives at a median of 0.14 s.
  - The exception is **2026-11-08-1800z**, where the book starts at 47.6 s while trades start at about 1 s. Exclude it, or start that window at 48 s.
  - The last OPEN book is at 299.2–300.0 s. After that the state goes CLOSED, then EXPIRED.
- **Late books are one-sided.** One-sided books cover a median of 53 s per window (range 11–135 s), and the first one-sided row comes at a median of 244 s (earliest 165 s).
  - On one-sided books our controller's book check (0 < bid < ask < 1) holds, so it stays out, as it does live.
- **Book messages lag trades.** About 3.2% of trades (3,938 of 121,283) print outside the prevailing touch, but agree with the NEXT book row, which arrives within 250 ms.
  - Book transactTime lags the trade by roughly 10–80 ms, for example a new level posted and taken at once.
  - Another 1.4% (1,676) are outside both the prevailing and the next book.
  - Both counts appear in the adapter report.
- **Receive lag** (PMData, AWS us-east-1), OPEN rows, median across windows: p50 31 ms and p99 108 ms (worst window p99 284 ms). No negative lags and no exchange-time reversals.
- **Clean rows.** No crossed, locked, invalid or off-tick books. No trade side/intent conflicts. Intents are often `ORDER_INTENT_UNDEFINED`, so the aggressor comes from `taker_side`.
- **Depth.** The books are deep. The median touch size is 653 contracts, and resting ladders hold 400+ contracts per level. Our orders are 0.07 contracts, so queue position at the touch is essentially at the back.

## Derived outputs in this directory

| File | Contents |
|---|---|
| `hbt_pmdata_{controller,simple}.json` / `_out.txt` | hftbacktest × {RA, POW2, POW3, LOG} × {FAST, OBS, SLOW} vs CLS {LOW, CAL, HIGH, PESSIMISTIC, HAZARD} on the same tape; the queue table; our attempts vs the tape (Kaplan-Meier) |
| `virtual_touch_by_window.csv`, `fill_mechanism_by_window_out.txt` | Virtual touch-order fill mechanism (queue consumed vs price through) per window, with bootstrap CIs |
| `microprice_ofi_pmdata.json` / `_out.txt` | Microprice and OFI, tested out of sample (train Nov 8–12, test Nov 13–14) |
| `microprice_ofi_steps.json` | The same tests on our own STEP books (train ≤ Dec 4, test Dec 5) |
| `hbt_smoke_*` | Synthetic smoke runs: plumbing only |


## Re-acquisition plan (2026-12-07, dry run only, NOT executed)

Nothing below was downloaded. Owner decision needed after checking the PMData dashboard quota. The ledger holds 361
status-200 rows (not 80), so about 239 free downloads may remain, not the estimated 519 (unverified).

- First set (ledger rows 1-81, 40 market-days): **80 counted refetches** to btc5m_hist (the one re-downloaded file
  belongs to the later Nov 13-14 batch, so none of the first 80 is cached).
- All lost (180 market-days): 359 counted refetches needed; refused at the btc5m_hist cap of 160.
- New stratified set: 80 market-days = 160 counted downloads (`reports/evidence/pmdata_cache_20261207/btc5m_hist_candidates.json`).

```
=== reacq_original80 
non-planned log lines: 40 ['l2     2026-11-08 cpc-btc-updown-5m-2026-11-08-2235z -> REFETCH_BLOCKED', 'l2     2026-11-09 cpc-btc-updown-5m-2026-11-09-0320z -> REFETCH_BLOCKED']
{'bucket': 'btc5m_hist', 'dry_run': True, 'refetch_blocked': 40}
btc5m_hist after: {'cap': 160, 'used': 0, 'left': 160} global_used 0 hist200 361
=== reacq_original80 --allow-refetch
non-planned log lines: 0 []
{'bucket': 'btc5m_hist', 'dry_run': True, 'planned_refetch': 80, 'counted_planned': 80}
btc5m_hist after: {'cap': 160, 'used': 80, 'left': 80} global_used 80 hist200 361
=== reacq_all_lost 
non-planned log lines: 180 ['l2     2026-11-08 cpc-btc-updown-5m-2026-11-08-2235z -> REFETCH_BLOCKED', 'l2     2026-11-09 cpc-btc-updown-5m-2026-11-09-0320z -> REFETCH_BLOCKED']
{'bucket': 'btc5m_hist', 'dry_run': True, 'refetch_blocked': 180}
btc5m_hist after: {'cap': 160, 'used': 0, 'left': 160} global_used 0 hist200 361
=== reacq_all_lost --allow-refetch
non-planned log lines: 1 ['l2     2026-11-13 cpc-btc-updown-5m-2026-11-13-2105z -> QUOTA_REFUSED:BUCKET_CAP']
{'bucket': 'btc5m_hist', 'dry_run': True, 'planned_refetch': 160, 'refused': 1, 'stop': 'QUOTA_REFUSED:BUCKET_CAP', 'counted_planned': 160}
btc5m_hist after: {'cap': 160, 'used': 160, 'left': 0} global_used 160 hist200 361
=== btc5m_hist_candidates 
non-planned log lines: 0 []
{'bucket': 'btc5m_hist', 'dry_run': True, 'planned_new': 160, 'counted_planned': 160}
btc5m_hist after: {'cap': 160, 'used': 160, 'left': 0} global_used 160 hist200 361
```
