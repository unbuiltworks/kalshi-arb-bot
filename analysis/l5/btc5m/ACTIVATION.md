# BTC5m campaign activation (repeatable, ~8 minutes)

Deployed release: `152beda90` (disarmed, `can_submit=false`). Builder:
`analysis/l5/btc5m/arm_campaign_v2.py` (tests: `tests/test_l5_btc5m_arm_campaign_v2.py`).

Why no hidden value is needed: the builder writes its own deployment label
(`L5_DEPLOYMENT_ID`) and names it in the envelope; every other variable is left
untouched, because Railway's set-variables overwrites only the names given.
The armed boot's `L5_BTC5M_EFFECTIVE_CONFIG` line proves the untouched caps
before any order can be sent (phase 1 is paused).

Limits: the envelope's `max_daily_loss_usd` is $0.15, the authorization.
`may_submit` refuses any order whose realized loss + all cost at risk + the
order exceeds it, so at most $0.15 of cost can be open at once. The campaign
loss halt (settled losses) also stops at $0.15. Exposure ceiling $0.60.
`L5_DEPLOYMENT_ID` is read only by the envelope binding; ledgers, registry,
reconciliation and the watchdog do not use it.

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

## T-9 minutes: phase 1 (paused)
4. Install `phase1_set_paused` in ONE set-variables call on `l5-btc5m-live`
   (redeploys the same pinned SHA; < 1 minute). It carries
   `L5_SUBMIT_PAUSE=1`: `btc5m_authorization` refuses every order
   (`SUBMISSION_PAUSED_FOR_DEPLOY`) until phase 2. `L5_LIVE_HALT` is never
   written: an engaged operator halt stays engaged and refuses orders.

## T-7 to T-3 minutes: verify, then phase 2
5. Verify on the new deployment: commit `152beda90`; `L5_BTC5M_ARM armed=true`;
   `L5_BTC5M_EFFECTIVE_CONFIG` equal to the frozen values below except
   `taker_completion=true` and `campaign_loss_halt` set; watchdog OK.
   Mismatch: install `disarm_after` and report. Nothing was sent.
6. Only then install `phase2_release_after_verification`
   (`L5_SUBMIT_PAUSE=0`; one more redeploy, < 1 minute). Confirm the
   watchdog sees the lane before the first window.

Frozen values (boot 2026-12-06 15:36Z): account_cap 10.00, max_exposure 5.00,
clip 0.05, max_side 0.30, max_unmatched 0.10, max_window_loss 0.20,
max_completed_pair_cost 0.96, pair_ceiling 0.99, completion_pair_cost 0.90,
requote_ticks 2, leg_max_age 240 s, max_resting_entries 4.

## After the last window
7. Install `disarm_after`; confirm `can_submit=false`; reconcile from the
   session reports and settlements.
