# Guard A/B campaign btc5m-navd-ab-20261205-2200z: arming log

The owner authorized this campaign on 5 Dec for the primary block only: 22:00:00Z to 00:00:00Z, 24 windows, with no fallback, extension or rearm.

| Time (UTC) | Step | Result |
|---|---|---|
| 21:25:32 | Account heartbeat | equity-baseline room 0.4571 (not reset); live_orders 0; exposure 0 of 3.00; unresolved 0/0; operator_halt false; latch CLEAR. L = min(0.40, 0.4371) = **0.40** |
| 21:27:48 | Set built on 8f2cbe6f6 (`navd_ab_set.py`, anchor −79.36700000, no evaluator) | all local checks pass (`arm_stage1_checks.json`) |
| 21:28:27 | **Stage 1 applied** to `l5-btc5m-live` only, 32 variables (`arm_applied_stage1.json`) | redeploy `2b1febb9` of the same SHA |
