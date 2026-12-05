# Guard A/B campaign btc5m-navd-ab-20261205-2200z: arming log

The owner authorized this campaign on 5 Dec for the primary block only: 22:00:00Z to 00:00:00Z, 24 windows, with no fallback, extension or rearm.

| Time (UTC) | Step | Result |
|---|---|---|
| 21:25:32 | Account heartbeat | equity-baseline room 0.4571 (not reset); live_orders 0; exposure 0 of 3.00; unresolved 0/0; operator_halt false; latch CLEAR. L = min(0.40, 0.4371) = **0.40** |
| 21:27:48 | Set built on 8f2cbe6f6 (`navd_ab_set.py`, anchor −79.36700000, no evaluator) | all local checks pass (`arm_stage1_checks.json`) |
| 21:28:27 | **Stage 1 applied** to `l5-btc5m-live` only, 32 variables (`arm_applied_stage1.json`) | redeploy `2b1febb9` of the same SHA |

## Stage 1 result (deployment 2b1febb9, boot 21:29:13Z)
- `L5_BTC5M_ARM` ok, state ARMED, nonce b5m-92b0d8ce1d1708e9b0c43033; EFFECTIVE_CONFIG `taker_completion: true`, max_side 0.30, unmatched 0.10, window loss 0.20, max completed pair cost 0.96.
- First window seen 2125z refused: `WINDOW_NOT_IN_AUTHORIZED_SET` (correct: authorized set starts 22:00Z); `transport_armed: false`.
- `L5_BTC5M_BLOCKED ACCOUNT_RISK:ACCOUNT_CUMULATIVE_LOSS_CEILING`, ceiling_allowance `ALLOWANCE_SPENT`, room −10.7056 with anchor −79.367 (fail-closed, as designed).
- Combined `lifetime_realized_usd` = **−90.47260000** (= −79.367 − 3.04 btc5m − 8.0656 venue-basis), matching the prediction. utc_day_realized −0.1641.

## Stage 2 (applied 21:35:36Z, deployment 82229067, SHA 8f2cbe6f6)
- set-variables `L5_BTC5M_CEILING_ALLOWANCE` only: anchor_lifetime_usd −90.47260000; campaign_id, allowance 0.40, issued 21:27:48Z, expires 2026-12-06T00:00:00Z unchanged.
- Expected allowance room at 22:00Z: 0.40 − (−90.4726 − −90.4726) = 0.40. No other variable changed; no baseline reset; no capital change.
