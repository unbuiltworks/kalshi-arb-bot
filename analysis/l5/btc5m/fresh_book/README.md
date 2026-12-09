# BTC5m fresh-book recheck (DEFAULT OFF) — 2026-12-08 forensics and offline benchmark

OFFLINE engineering. Nothing deployed, armed or approved. Aggregates only; raw logs and order ids are not committed.
Base: `7c53618e`. Flag: `L5_BTC5M_FRESH_BOOK_CHECK` (only `1` enables), `L5_BTC5M_FRESH_BOOK_MAX_AGE_MS` (default 250).
Results: `results_20261208.json`. Reproduce: `bench.py` (inputs listed in its docstring).

## Why openings were rejected (16 of 67 openings, plus 1 of 39 completions)
- The venue gives **no reason text**. The order row is `ORDER_STATE_REJECTED`, with insert equal to lastTransact, 1-4 ms after create. That is consistent with a post-only reject at insert.
- 16 of the 17 rejected rows were **post-only would-cross after the book moved**, as seen on the lane's own authenticated WS book re-read at the end of the step. 10 were UP rejects where the UP ask fell onto our bid. 6 were DOWN rejects where the UP bid rose onto 1 minus our bid. The limit moved a median of 2 ticks (range 1-7).
- 1 was **unexplained**: no cross was visible on the lane's book.
- 0 were rejected for crossing at decision, for price band, for a closed market, for size, for a rate limit or for a duplicate. All were in `MARKET_STATE_OPEN`, and the same sizes were accepted elsewhere.
- Book source: the in-memory authenticated WS book on every order. There is no REST book in the pricing path. Stream age at decision: rejected median 31 ms, accepted median 47 ms. **Staleness at decision is not the cause.**
- Decision to venue create, measured as window start plus `t_in_window_s` to `createTime` (2105z only): rejected median 452 ms, accepted median 500 ms. Create to insert (venue ack): about 2 ms in both groups. The ~0.45 s between decision and send is where the book moves, typically 3-5 WS updates. Where that time is spent (the account REST read, the claim, the ledger) is not yet instrumented.

## Mechanism
After `account_exposure()` and before the single-use claim, the reservation and the ledger row, the lane re-reads `ws_book.snapshot(market)`. This is a dict read under the feed lock, with no venue call. It then refuses with `FRESH_BOOK_WOULD_CROSS`, `FRESH_BOOK_STALE` (when the stream age exceeds the maximum) or `FRESH_BOOK_UNREADABLE`, and logs `fresh_book` in the STEP line. It **never reprices**, in line with `auth_post_only_guard`. When the flag is off, the path is never entered. Tests show that sends, refusals and reports are identical with the flag off.

## Benchmark
- Added latency: median 3.2 µs, p99 11 µs.
- Projected acceptance of submitted openings: baseline 76.1%. This can only be bracketed. Lower bound: the check sees the decision book, catches 0, and acceptance stays 76.1%. Upper bound: the check sees the book at venue time, skips 15, and acceptance is 98.1%. The proxy would wrongly skip 0 of 30 accepted 2105z orders. The real figure depends on how much of the ~0.45 s precedes the check, which is unmeasured.
- Skip-only creates **no new fills**. It converts venue rejects into local skips, and the skipped opportunities are exactly the orders the venue would have rejected. The lane re-decides on the next step.
- Reprice counterfactual (not implemented): re-quote 1 tick inside the fresh limit, a median of 1 tick lower. Under the tape fill model, 11 of 16 fill. Settlement value per share: mean −0.261 (n=11), against −0.174 for baseline real opening fills (n=37). 60 s markout: −0.033 against −0.044. Small n, and settlement is dominated by outcome. There is no evidence that repricing improves value, and some indication that repriced fills are adverse (they buy into the move). Not recommended.
- The recorder tape is an independent service with weak sub-second alignment. It shows a cross at decision for 7 of 16 rejected orders and 5 of 51 accepted ones, so it is not usable as a gate.
