# L5 BTC5m release package — 2026-12-04 (prepared, NOT deployed, NOT armed)

## Frozen candidates
| Component | Branch | Full SHA | Base |
|---|---|---|---|
| BTC5m lane: fee-lookup / start-latency fix (accepted) | claude/l5-btc5m-start-latency-1796400053 | 1f46df986213fb56996db7ead9939dc3168d0320 | 99e4a7bc3 (live rc2) |
| Account service: fresh-position attestation + single-worker guard | claude/l5-acct-fresh-position-1796400636 | d696a02b6569634d0b609d4f76f052c5397547d3 | f33c18287 (live) |
| D' whole-position controller (research only, flag OFF, not released) | claude/l5-btc5m-whole-position-1796399132 | 66a8ba7d51b32596645dd64052fc34f444377b7d | — |

Account-service commits over f33c18287: cd2e86522, 0549f3e24, d696a02b6 (3 files, +706/−4).

## Regression
- BTC5m fee-lookup: 24379 passed / 27F / 14E — identical failing set to base.
- Account service (d696a02b6): 22025 passed / 37F / 14E / 28 skipped / 1 xfailed; `comm -23` of failing ids vs base = empty (no new failures). Fresh-position test file: 24/24 pass.

## Account-service boundedness (d696a02b6)
- Process-wide non-blocking lock: at most one fresh-position worker alive; a second attempt while a timed-out worker lives returns FRESH_POSITION_WORKER_BUSY (fail closed, no new thread, no new request).
- The worker releases the lock itself when its HTTP read returns; HTTP read is capped by the transport's 15 s urlopen timeout, so the lock cannot be held indefinitely.
- Per-call result box: a timed-out worker's late result is never read by a later attempt.
- Order re-reads: 60 s budget (FRESH_REREAD_BUDGET_EXCEEDED), each read behind the shared 1.5 rps limiter and 15 s timeout.
- Test: 5 consecutive timeouts → 1 position request, thread count ≤ base+1; after release, next attempt reads afresh.
- Ownership, reconciliation and sports-parity checks unchanged.

## Campaign btc5m-campaign-20261204-1505z — closed
- Self-disarmed 17:05:10 UTC (CAMPAIGN_ENDED); disarm redeploy 685bae88 SUCCESS on 99e4a7bc3; lane logs RESIDENT_DISARMED can_submit=false (ENVELOPE_EXPIRED).
- Watchdog sweeps through 17:15 UTC: open_orders 0, halted null, all registries OK.
- Venue-settled net, 24 windows 1505z–1700z: **+0.0312** (settled; realized once cash credit is confirmed).
- Open reconciliation item: A-variant replay venue total +0.0420 (25 windows incl. 1405z) vs per-window sum +0.0440 (0.0312 + 1405z 0.0128); 0.0020 unexplained, not material to the recommendation.

## Next-campaign measurement plan (unchanged limits)
Boundary latency (window open → controller ready), time to first order, API calls saved (fee/order reads per window vs rc2), active quoting time per window, fills (maker/taker), account-service blocks (count/duration; expected ≈0 vs ~9.5 min today), settled net P&L per window.
