# L5 BTC5m start latency and post-window block, 2026-12-04

Read-only investigation. Service l5-btc5m-live (deployment e38cf464, SHA 99e4a7bc3); account service l5-pmus-live (f33c18287).

## 1. Why 1515z started late

### Root cause
Nothing failed and nothing retried: preflight passed on the first attempt (`preflight_attempts` = 1, `t_in_window_s` 37.58). The time went into work that runs one step after another in `Session.run()` (src/l5_btc5m_runner.py ~3073-3175) for window 1510z, **after** the 15:15:00 boundary:

1. `close()` finished at 15:14:31 (CANCEL_LEAD_S before the end).
2. `reconcile()` made one `positions()` read.
3. `settle()` (line ~2947) was called with `settle_wait_s=0`. Its deadline is `ws + WINDOW_S + 0`, which is the window **end**, not "now". When close finishes about 30s early, it keeps polling `settlement()` every SETTLE_POLL_S=15s until 15:15:00. Before the boundary this costs no start time. It does spend about 3 rate-limited reads.
4. `reconcile()` ran again with a second `positions()` read.
5. **`fees()` (~3052) dominates.** It makes one `GET /v1/order/{id}` for **every** order of the window, one after another, through the shared token bucket (PMUS_RPS=1.5, burst 4). 1510z had 44 orders, so at least 27s from rate pacing alone, and about 1s per order in practice.
6. The session report, `reconcile_pending`, `sync_reservation` and PERSISTENT_WINDOW are fast (all stamped 15:15:42.13).
7. The next loop iteration ran START/preflight.

The time from the window end to the report grows with the order count, which identifies `fees()` as the cause:

| window | orders | CLOSE | REPORT (prior) | next START logged | next t_in_window_s |
|---|---|---|---|---|---|
| 1400z | 0 | 14:04:30 | 14:05:00.4 (+0.4s) | 14:05:03 | 2.16 |
| 1405z | 30 | 14:09:30 | 14:10:21.3 (+21.3s) | 14:10:23 | 22.17 |
| 1410z | 2 | 14:14:30 | 14:15:00.5 (+0.5s) | 14:15:05 | 4.66 |
| (restart) 1505z first | - | - | - | 15:05:10 | 3.33 |
| 1505z | 28 | 15:09:30 | 15:10:22.4 (+22.4s) | 15:10:22 | 20.84 |
| 1510z | 44 | 15:14:31 | 15:15:42.1 (+42.1s) | 15:15:42 | 37.58 |
| 1515z | 9 | 15:19:30 | 15:20:10.7 (+10.7s) | 15:20:10 | 8.16 |
| 1520z | 21 | 15:24:30 | 15:25:30.7 (+30.7s) | 15:25:30 | 29.45 |

(The 1400z first start, at 109.6s, was a campaign launch partway through the window and is not latency.) Start latency runs from about 2s with 0 orders to about 38s with 44 orders, at roughly 0.8-1.0s per order. The busiest windows are delayed the most.

The logged START timestamps lag `t_in_window_s` by about 4s. stdout appears to be flushed in batches with the report line, so use `t_in_window_s` for timing.

### Proposed change (prototyped)
`Session.fees()` reuses the commission from a venue read the executor has already made. In `l5_btc5m_execution.py` ~2711-2753, the same `/v1/order` read that moves an order to FILLED/CANCELLED also stores `row["venue_fees"]` = `commissionNotionalTotalCollected`. A terminal state can only be set by such a read; grep confirms the only writer is line 2753. A terminal order's cumulative commission cannot change after that. So:

- state in TERMINAL **and** `venue_fees` is parseable and >= 0: use the stored venue value, with no new GET;
- otherwise (not terminal, no fee stated, or unreadable): read it back exactly as before.
- The report adds `venue_fees.from_terminal_read` (list of ids) for provenance.

Expected saving: almost all of the 10-42s. By the time `fees()` runs, close has already read every order to terminal. A typical window should start at about 2-5s, the same as the zero-order windows. This also frees about 20-45 rate-limiter tokens per window for the account service and the other lanes.

Not touched: close/cancel-to-terminal, both reconciles, the settlement attempt, `reconcile_pending`, the reservation sync, preflight and account attestation. Everything stays on its current path and in its current order.

### Further safe reductions (not implemented)
- `settle()` (runner ~2947): when `settle_wait_s == 0`, make exactly one attempt and do not poll until the window end. This saves about 3 venue reads per window but no start time.
- The post-settlement `reconcile()` (`recon_after`) is for the record only. It could run after the next START instead. This saves about 1 rate-limited read (~0.7s).
- Market metadata and preflight could be fetched before the boundary. Gain is small: preflight is about 2s when the previous window is cheap.

### Risks
- A venue that changes commission on an order after it reached terminal would be under-reported in `settled_net_usd`. This is reporting only: no gate reads `fees()`, and the venue's own cost attestation in pmus-live is independent.
- A terminal row whose fee field was absent is still read back, so there is no silent zero.

### Commit / tests
- Branch `dev/l5-btc5m-start-latency` in /home/user/wt-latency (off 99e4a7bc3), local commit only, not pushed.
- New test file: tests/test_l5_btc5m_start_latency.py (2 tests pass).
- Full suite: 24372 passed, 27 failed, 14 errors, 28 skipped; all 41 fail identically on unmodified 99e4a7bc3 (env-dependent: CA bundle, gemini, pmus_auth, status handoff). Zero new failures.

## 1b. Release candidate: terminal-read fee reuse (dev only, not deployed)

Branch `claude/l5-btc5m-start-latency-1796400053` (local `dev/l5-btc5m-start-latency`, base 99e4a7bc3).

### Evidence rules
- **Where the evidence comes from:** `Btc5mExecutor._read` (src/l5_btc5m_execution.py) writes `venue_fees_terminal` only when **the same read** found the order terminal (FILLED or CANCELLED) and stated a readable fee of 0 or more.
  - An explicit `"0.0000"` counts as evidence.
  - A missing, null or unparseable fee on that read removes any evidence.
  - A fee seen on an earlier non-terminal read is never promoted to evidence.
  - The value is stored in the persisted ledger, so it survives a restart.
- **Corrections:** when a later read states a different commission, it overrides `venue_fees`. The change is appended to `venue_fees_corrections` (from, to, venue_state); nothing is overwritten silently.
- **Reuse:** `Session.fees()` (src/l5_btc5m_runner.py) reuses only `venue_fees_terminal`. Every other order gets a `/v1/order` read, exactly as before.
- **Provenance:** recorded per order as `venue_fees.provenance` (`TERMINAL_ORDER_READ`, `REPORT_ORDER_READ` or `UNREADABLE`) plus the `from_terminal_read` list.
- **Downstream:** no gate reads `fees()`. The pmus-live cost attestation still reads the venue on its own.
- **Untouched:** close, reconcile, settlement, preflight and attestation.

### Tests (tests/test_l5_btc5m_start_latency.py, 8 tests)
These use the real executor and ledger file with a scripted venue:
- full fill with a stated fee;
- explicit zero fee;
- missing, null and unparseable fees (each read back);
- non-terminal order with a fee (read back);
- partial fill, then a terminal read without a fee (the stale non-terminal fee is not reused);
- CANCELLED with a partial fill and a corrected fee (the correction is logged);
- late fill during cancellation, `end_of_window` answering FILLED (the 1510z E49TRJHG15P1 pattern);
- restart: the ledger is reloaded from disk and then the report is built.

### Latency and API-call harness
tests/test_l5_btc5m_start_latency_harness.py runs the real `RateLimiter` (1.5 rps, burst 4) on a virtual clock, with a fake venue at 0.25s RTT. It includes the 4 other post-boundary GETs: reconcile, settle, recon_after and reconcile_pending.

| window | orders | before s | before /v1/order | before GETs | after s | after /v1/order | after GETs |
|---|---|---|---|---|---|---|---|
| 1405z | 30 | 20.2 | 30 | 34 | 1.0 | 0 | 4 |
| 1505z | 28 | 18.9 | 28 | 32 | 1.0 | 0 | 4 |
| 1510z | 44 | 29.6 | 44 | 48 | 1.0 | 0 | 4 |
| 1515z | 9 | 6.2 | 9 | 13 | 1.0 | 0 | 4 |
| 1520z | 21 | 14.2 | 21 | 25 | 1.0 | 0 | 4 |

Production observed more than the harness (+21s, +22s, +42s, +11s, +31s), because the process shares one limiter with the auth socket, the preflight and other reads. The "after" figure assumes every order has terminal evidence; any order without it adds about 0.67s.

### Regression
Full suite: 24379 passed, 27 failed, 14 errors, 28 skipped. Baseline 99e4a7bc3 is 24372 passed with the same 27 failed and 14 errors. The failing set is identical (diffed by test id), and the +7 passes are the new tests.

## 2. 1515z blocked 15:16:09-15:18:32 (ACCOUNT_RISK_SAYS_UNREADABLE / UNRESOLVED_COST_BASIS:1)

### Mechanism
- The account ledger in pmus-live holds a BTC5m market at the **net venue position snapshot it adopted**, priced at the $1 bound and listed in `leg_cost_basis_unknown`. Each entry there makes `account_risk` report UNREADABLE, and the BTC5m lane fails closed.
- 15:16:03 `L5_OTHER_STRATEGY_COST` for 1510z: `reason FILLS_DO_NOT_ACCOUNT_FOR_THE_POSITION, netted_refusal NET_FILLS_NE_NET_POSITION, side UP, held 0.0500, fills 0.48`. Code: `InventoryStore.attest_other_strategy_cost` / `_netted_refusal` (src/l5_live_execution.py ~6124-6369; check (2) at 6339), called from `l5_pmus_live_runner.attest_other_strategy_cost` (~6784) just before settlement (~2914).
- The 1510z fills, from the BTC5m session report: **UP 0.48 / DOWN 0.48 gross, net 0**. Our close reconcile shows `agrees: true` with no venue row. The `held` value of UP 0.05 is a **stale snapshot** from mid-window. The last DOWN fills (e.g. E49TRJHG15P1, 0.08, filled while cancelling at 15:14:31) brought the venue net to 0, and the ledger never re-read the position. Fill net 0 can never equal stale held +0.05, so the refusal is correct for the evidence it had. The evidence was out of date.
- The refusal is only cleared by the post-settlement attestor (`l5_venue_cost_attestation`). It waits SETTLE_AGE_S=120s after settlement before its first read, with 5s pacing and walk pages. It attested at 15:18:36 (`VENUE_FILLS_EQUAL_SIBLING_LEDGER`), about 153s later. That matches the BTC5m block, 15:16:09-15:18:32 (~29 blocked steps).

### Recurrence today
- 1405z: `VENUE_PRICE_DISAGREES` at 14:10:28 (crossing fill at 0.03 vs limit 0.05; the fill-price issue that rc2 already fixes). Its sibling-form retries refused at 14:12:59 and 14:23:21, and it was attested at 14:33:46. The BTC5m lane was blocked 14:10:31-14:16:15 (all of 1410z and the start of 1415z). The step lines stop after 14:16, so the rest of that episode is not visible in these logs.
- 1510z: as above, about 2.4 min blocked.
- 1505z, 1515z and 1520z had no refusal (`SIBLING_FEED_ATTESTED_AT_SETTLEMENT`).
- A new block on 1530z started at 15:30:51 (UNRESOLVED_COST_BASIS:1). Its cause is outside the pmus logs I pulled (they end at 15:29:50) and has not been diagnosed.

### Proposed safe fix (not prototyped)
Judge the netted form against a **fresh** venue position, never the adopted snapshot:
- In `l5_pmus_live_runner.attest_other_strategy_cost` (~6840, where `_h` is built from `store.state["positions"]`), read `t.positions()` for this market once, under the same rate limiter.
- Pass that read to the store as `venue_held_now`, and use it in `_netted_refusal` check (2) in place of `held`.
- If the read fails, refuse as today.
- If the row is absent, accept it as net 0 **only** when gross UP == gross DOWN (a fully matched window), and keep every other check: all feed orders read by our own credentials, terminal with leavesQuantity 0, prices stated, no own orders or fills in the market, and the activity ownership check.
- A residual window whose row has already been redeemed still refuses, which keeps it fail-closed. The existing post-settlement attestor stays as the backstop.

1510z would then have been attested at 15:16:03, with no block. Alternative: run the attestor for the just-refused market right away (bypassing SETTLE_AGE_S for markets whose feed is already complete), but that weakens the feed-catch-up guarantee. The fresh-read approach is preferred.
