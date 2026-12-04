# L5 BTC5m release package — 2026-12-04 (prepared; NOT deployed, NOT armed)

Strategy development is frozen for this release. The next campaign runs production's existing trading
decisions, accumulation, dynamic sizing and completion logic. The only changes are the fee-lookup
optimization and the account-service fresh-position correction. D' stays on its research branch.

## Exact release SHAs
| Service | Deploy branch to create on authorization | Deploy SHA | Content | Live now |
|---|---|---|---|---|
| l5-btc5m-live (09271601) | `release/l5-btc5m-fee-lookup-rc3` | `84c1f1adf15f7c068b3c48b2be794d3b50b3a74a` | `1f46df986213fb56996db7ead9939dc3168d0320` (fee-lookup, accepted) + one DEPLOY_TRIGGER line | `99e4a7bc3` on `release/l5-btc5m-fill-price-rc2` |
| l5-pmus-live account service (87f1834e) | `release/l5-pmus-live-acct-fresh-rc2` | `d696a02b6569634d0b609d4f76f052c5397547d3` | cd2e86522 + 0549f3e24 + d696a02b6 over live f33c18287 | `f33c18287` on `release/l5-pmus-live-acct-netted-rc1` |
| D' (not released) | — | `66a8ba7d51b32596645dd64052fc34f444377b7d` | research only, flag OFF | — |

- The commits are pushed to `claude/l5-btc5m-release-rc3-1796404949` (84c1f1adf) and `claude/l5-acct-fresh-position-1796400636` (d696a02b6).
- `99e4a7bc3..84c1f1adf` touches 5 files: `src/l5_btc5m_execution.py`, `src/l5_btc5m_runner.py`, two test files and DEPLOY_TRIGGER. There are no controller or sizing changes.
- `f33c18287..d696a02b6` touches 3 files: `src/l5_live_execution.py`, `src/l5_pmus_live_runner.py` and one test file.
- Neither release tree contains `l5_whole_position`.

## Preflight
| Check | Result |
|---|---|
| Release worktrees clean at exact SHAs | PASS |
| BTC5m targeted suite (fee-lookup + 40 btc5m test files) at 1f46df986 | 1515 passed |
| BTC5m full regression vs base | 24379 passed / 27F / 14E; failing set identical to base |
| Account fresh-position + pmus-live + live-execution tests at d696a02b6 | 66 passed / 1 failed. The failure (`test_removing_any_closure_module_fails_the_check`) also fails on base: `_distutils_hack` comes from this container's Python, not the code. The other 5 image-closure checks pass. |
| Account full regression vs base | 22025 passed / 37F / 14E; `comm -23` vs base empty (no new failures) |
| Arming set dry run (`arm_next.py`, arm A, 24 windows, run against the release code) | all local checks PASS. Every limit and every non-time variable is identical to the 1505z set. |
| Campaign 1505z disarmed | redeploy 685bae88 SUCCESS; lane `can_submit=false` (ENVELOPE_EXPIRED) |
| Outstanding orders | watchdog through 17:15Z: open_orders 0, halted null, all 3 registries OK |

Limits (unchanged):
- $0.55 aggregate / per market;
- $0.60 daily, campaign and allowance (anchor −90.3022);
- $0.20 window loss;
- $0.30 per side;
- $0.10 unmatched;
- 0.02 trajectory dip;
- taker completion only: $0.10 max, 0.01 min margin, 1 tick slippage, fee floor 0.11, pair-cost 0.96 (code cap 0.90 on taker completion);
- 24 windows, hard stop at end, no rearm.

## Settlement reconciliation (resolved)
- Every 1505z window is settled at the venue, and the window figures sum to +0.0312.
- The eval's "A on venue figures +0.0420" mixed venue P&L with replay values for windows that had no MIDWINDOW line. Two of those replay values carried a modelled taker fee and a limit-price cost:

| window | eval | venue / cash | Δ |
|---|---|---|---|
| 1405z | 0.0123 | 0.0128 | 0.0005 |
| 1605z | 0.0263 | 0.0278 | 0.0015 |

- The venue printed zero commission on every fill. 0.0128 + 0.0312 = **0.0440**, and 0.0440 − 0.0420 = 0.0020: fully explained.
- 1405z: the bot report said 0.0124 against the venue's 0.0128. Order E48W007G15P7 (0.02 shares) had a 0.05 limit and filled at 0.03, a 0.0004 price improvement. The venue cost attestation at 14:33:46Z gives new_pnl 0.01280000.

## Payout credits (cash, separate from settlement arithmetic)
Source: account service `L5_LIVE_CASH` (`/v1/account/balances`).
- **1405z:** cash was 293.6897 at 14:04:17Z and 293.7025 from 14:08:27Z → **+0.0128 credited**.
- **1505z campaign:** cash was 293.7025 at 15:04:52Z and 293.7337 at 17:06:05Z, unchanged through 17:16:25Z → **+0.0312 credited**. The unexplained difference against the settled sum is 0.0000.
- **Day:** +0.0440 credited, so it is **REALIZED**.
- **Rewards / rebates:** none in the logs. The cash deltas equal the settlement arithmetic exactly, so nothing extra was credited.

## Baseline for the comparison (1505z, rc2 99e4a7bc3)
Computed by `scripts/l5_btc5m_campaign_metrics.py`; full table in `l5_btc5m_campaign_1505z_baseline_metrics.md`.

| Metric | 1505z baseline |
|---|---|
| Window open → START (mean) | 15.0 s (3.6–37.9) |
| Window open → first working order (mean / max) | 27.1 s / 224.0 s |
| Time lost to account-risk blocks | 627 s in 5 windows (1515z, 1530z, 1555z, 1600z, 1605z) |
| Post-only rejects | 120 of 379 submissions |
| Active quoting time | 2402 s = 33.4% of 7200 s |
| Capital used / utilization vs $0.20 × 24 | $3.9788 / 0.829 |
| Fills maker / taker | 175 / 19 |
| Win/win (profitable completion) windows | 11 / 24 |
| Matched-pair profit | +0.2735 |
| Residual P&L | −0.2423 |
| Venue fees | 0.0000 |
| Settled net | +0.0312 (10 losing windows; worst −0.0468) |
| Payout credited (cash) | +0.0312 |
| Rewards / rebates | none evidenced |

## Next campaign: measurement
- **Before arming:** record the cash balance.
- **After the end:** pull the lane and account logs: START, STEP, BLOCKED, CLOSE and SESSION_REPORT, plus MIDWINDOW_SETTLEMENT, L5_LIVE_SETTLED and L5_LIVE_CASH. Use one filtered query per label so nothing is truncated.
- **Run** `scripts/l5_btc5m_campaign_metrics.py LOGS --start HH:MM --end HH:MM --json new.json`.
- **Compare** with `--compare reports/l5_btc5m_campaign_1505z_baseline_metrics.json new.json`.
- **Payout credits** are confirmed only by a cash delta equal to the settled sum.

Expected effects, to be verified rather than assumed:
- START ≈ 1 s, down from the 15 s mean (fee-lookup fix);
- account-risk blocked time ≈ 0, down from 627 s (fresh-position fix).

Trading decisions are unchanged.

## Deployment / arming sequence (only after explicit authorization)
1. Create `release/l5-btc5m-fee-lookup-rc3` at 84c1f1adf and `release/l5-pmus-live-acct-fresh-rc2` at d696a02b6. Point each service's source branch at them, deploying **disarmed**. Verify SUCCESS, the deployed commit hashes, RESIDENT_DISARMED, the account service's L5_LIVE_CASH read_ok, watchdog registries OK and open_orders 0.
2. Generate the arming set with `arm_next.py <first window> 24 A <new campaign id> -90.3022` and confirm the local checks.
3. Apply it ~10 min before the first window.
4. Hard stop at the end, followed by `disarm_after` and `L5_SUBMIT_PAUSE=1`. No extension and no rearm.

## Deployment record (2026-12-04, disarmed, owner-authorized SHAs)
| Service | Deployment | Running commit | Source | Status |
|---|---|---|---|---|
| l5-pmus-live | b69d17b1 (17:25:12Z) | d696a02b6569634d0b609d4f76f052c5397547d3 | release/l5-pmus-live-acct-fresh-rc2, pinned to that commit | SUCCESS |
| l5-btc5m-live | a3641471 (17:28:37Z) | 1f46df986213fb56996db7ead9939dc3168d0320 | release/l5-btc5m-fee-lookup-rc3, pinned to that commit | SUCCESS |

- The first BTC5m deployment (3e5e5c5f) was SKIPPED. The service's watch pattern only deployed commits touching `deploy/l5_btc5m_live/DEPLOY_TRIGGER`.
- The watch pattern was cleared; it is redundant once the source is pinned to a commit. Deployment 3e5e5c5f was then redeployed as a3641471, a full 48-step build of 1f46df986.
- The trigger commit 84c1f1adf was not used.

Post-deploy checks:
- **BTC5m lane:** RESIDENT_DISARMED `can_submit=false` (ENVELOPE_EXPIRED); L5_BTC5M_ARM armed=false; settlement recovery exposure 0; taker_completion false.
- **Account service:** L5_LIVE_DISARMED (L5_SUBMIT_PAUSE=1); submission_gate blocked (SHADOW_ONLY_LOCK); live_orders 0; cash 293.7337 read_ok; unresolved_accounting 0; reconcile reconciled=true. The only drift is on two October 15m markets, and it was present before this deploy.
- **Watchdog:** at 17:28:40Z and 17:29:01Z, open_orders 0, halted null, all 3 registries OK.
