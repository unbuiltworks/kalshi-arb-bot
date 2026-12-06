# BTC5m campaign activation (repeatable, ~8 minutes)

Deployed release: `152beda90` (disarmed, `can_submit=false`). Builder:
`analysis/l5/btc5m/arm_campaign_v2.py` (tests: `tests/test_l5_btc5m_arm_campaign_v2.py`).

Why no hidden value is needed: the builder writes its own deployment label
(`L5_DEPLOYMENT_ID`) and names it in the envelope; every other variable is left
untouched, because Railway's set-variables overwrites only the names given.
The armed boot's `L5_BTC5M_EFFECTIVE_CONFIG` line proves the untouched caps
before the first window.

## Before (any time, read-only)
1. Owner approval names the window start, count, loss stop and taker cap. If
   the terms differ from the builder's constants, update and re-test first.

## T-15 to T-7 minutes
2. Preflight (read-only, from logs):
   - lane: latest `L5_BTC5M_RESIDENT_DISARMED` with `can_submit=false`, state MONITOR, not latched;
   - last `L5_BTC5M_SETTLEMENT_RECOVERY` / session report: exposure $0, nothing unresolved;
   - watchdog `L5_WATCHDOG_SWEEP`: halt false, 0 open orders, all registries OK;
   - risk room >= $0.17 (account limit capacity on the lane / sports heartbeat).
   Any failure: stop, stay disarmed, report.
3. `python3 analysis/l5/btc5m/arm_campaign_v2.py <first window ISO>` -> must print `"ok": true`.

## T-7 minutes
4. Install the printed `set` in ONE set-variables call on `l5-btc5m-live`
   (redeploys the same pinned SHA; measured < 1 minute).

## T-5 to T-1 minutes
5. Verify on the new deployment: commit `152beda90`; `L5_BTC5M_ARM armed=true`;
   `L5_BTC5M_EFFECTIVE_CONFIG` equal to the frozen values below except
   `taker_completion=true` and `campaign_loss_halt` set; watchdog OK.
   Mismatch: install `disarm_after` immediately and report.

Frozen values (boot 2026-12-06 15:36Z): account_cap 10.00, max_exposure 5.00,
clip 0.05, max_side 0.30, max_unmatched 0.10, max_window_loss 0.20,
max_completed_pair_cost 0.96, pair_ceiling 0.99, completion_pair_cost 0.90,
requote_ticks 2, leg_max_age 240 s, max_resting_entries 4.

## After the last window
6. Install `disarm_after`; confirm `can_submit=false`; reconcile from the
   session reports and settlements.
