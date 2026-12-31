# Paper test: achievable touch share

Read-only. Nothing is placed, signed or sent except a websocket subscription to Polymarket's public
CLOB market channel. No credentials are used. This is the measurement the replay simulator needs:
its one free parameter, `fill_share`, is the share of favorite-side touch flow a resting 500-token
order captures, and that depends on latency and queue position, which no historical file can tell us.

## What it does

`touch_share.py` subscribes to the live BTC 5-minute Up/Down window, keeps the Up-token book from
`book` snapshots and `price_change` events, and runs one paper order per latency lane:

* Strategy: mo-money's favorite-side rule. Post a 500 clip at the favorite touch (Up bid if mid > 0.5,
  Up ask i.e. buy Down otherwise), replace on every touch move, stop at 270 s. Uncapped by default so
  the measurement is capacity, not his inventory rule (`--max_inv 2000` reproduces his cap).
* Latency lane: a decision made on the book now lands `lat_ms` later (replace-in-flight queue).
  A placement whose price would cross the far touch when it lands is rejected, as a post-only order
  would be.
* Fill model: FIFO price-time priority. Queue ahead = visible size at the price at landing. Prints
  (`last_trade_price`, both tokens converted to Up terms) at our exact price consume the queue
  first, then fill us. Cancels ahead of us (level shrinking without a print) shorten the queue.
  Prints through our price are recorded as a diagnostic and NOT counted as fills: Up and Down are
  separate books whose prints are not exact mirrors.
* Denominator: all favorite-side touch prints in the window before 270 s, the same definition used
  for mo-money's measured 3.3% (Dec 4) and 0.5% (Jul 15) in the main README.

Per window it writes one JSON line: favorite and underdog touch flow, touch-move count, feed latency
(local receive minus event timestamp, clock skew included), and per lane: tokens filled, placements,
post-only rejects, fraction of the window posted, share of favorite flow.

## Run

```
pip install websockets
python3 touch_share.py --windows 24 --lanes 0,50,100,250,500,1000 --out results/touch_share.jsonl
python3 summarize.py results/touch_share.jsonl
```

## Reading the result

The lane whose share matches mo-money's measured share tells you his effective latency and queue
priority. The lane that matches what your own stack can achieve round-trip (feed latency plus order
placement) is the `fill_share` to plug into `scripts/sim2.py`. Results are in `results/`.

### First results, 2026-12-31 18:50–19:35 UTC (BTC 5m, 500 clip, uncapped, stop 270 s)

Favorite-side touch flow was 9.6k–22.6k tokens per window (median ~15k), the touch moved 640–1,100
times per window, feed latency p50 was 52 ms one-way. Share of favorite-side touch flow captured,
pooled across windows:

| One-way latency | Optimistic queue (5 windows) | Pessimistic queue (2 windows) |
|---|---:|---:|
| 0 ms | 33.5% | 28.0% |
| 50 ms | 16.8% | 11.7% |
| 100 ms | 15.4% | 9.3% |
| 250 ms | 12.3% | 7.2% |
| 500 ms | 10.2% | 3.8% |
| 1000 ms | 5.6% | 2.2% |

mo-money's measured share was 3.3% of favorite-side touch prints on Dec 4 and 0.5% on Jul 15, with
an inventory cap of 2,000 that these lanes do not have. Under the pessimistic model he sits at the
500 ms lane; under the optimistic one he is slower than every lane, which is not credible for a bot,
so the pessimistic column is the better guide. A stack with 100–250 ms round-trip should expect
roughly 7–12% of favorite touch flow uncapped, i.e. `fill_share` 0.07–0.12 in `scripts/sim2.py`,
versus the 0.08–0.09 that matched his December volume. Preliminary: the 24-window runs were still
going when this was written; rerun `summarize.py` on the two files in `results/` for the full set.

## Caveats

* FIFO priority is assumed. If the matching engine gives any other priority, at-price shares are
  upper bounds.
* `--queue_mode optimistic` (default) treats a shrinking level as cancels ahead of us; `pessimistic`
  assumes they were behind us and only prints shorten the queue. Run both: they bracket the truth.
* Feed latency is one-way server-to-here and includes clock skew; placement latency is not measured
  here, it is the lane parameter.
* Stale-price placements that land inside the spread are placed (they become the new touch with no
  queue ahead); the ones that would cross are rejected. Both are realistic for a post-only chaser.
