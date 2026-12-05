# Disarmed deploy of 8f2cbe6f6: verification record (owner Approval A, 5 Dec 2026)

| Step | Time (UTC) | Result |
|---|---|---|
| Remote tip before push | 21:08:50 | `3e261e46e2806c2b688f108a8feff71d7b2f524e` (as expected) |
| Fast-forward push | 21:08:52 | `3e261e46e..8f2cbe6f6` on `release/l5-btc5m-recovery-rc5`; no force |
| Deployment | 21:08:53 → 21:09:55 | `830a2248-c9ac-4e8d-851b-627665c1cc41`, SUCCESS, commitHash `8f2cbe6f6cdef6fc638e4ee043033ca6aa872499` (auto-deployed from the branch) |
| Variables | — | none changed. The five new variables are absent from the service (`describe-service` variable names) |
| Import and boot | 21:09:52 | no Traceback/ImportError/ModuleNotFoundError; the error filter matched only `"error": null` fields |
| Lane disarmed | 21:09:52, 21:10:07 | `L5_BTC5M_RESIDENT_DISARMED`: `can_submit` false, `latched` false, reason ENVELOPE_EXPIRED, `stored_state` MONITOR, serving registry |
| Settlements | 21:09:52 | `L5_BTC5M_SETTLEMENT_RECOVERY`: considered [], left [], exposure before/after 0 |
| Watchdog | 21:09:38, 21:09:58, 21:10:18 | `cancel_enabled` true; `open_orders` 0; `still_open` []; `overdue` []; registries all OK including `l5-btc5m-live.railway.internal:8090`; heartbeat halt false |
| Account (heartbeat 21:10:00) | 21:10:07 | `live_orders` 0; exposure $0 of $3.00; unresolved accounting 0, unresolved cost basis 0; equity-baseline room $0.4571 (baseline $293.675, equity $293.5321, max $0.60, refusal none, **not reset**); portfolio drawdown room $6.1219; daily realized room $49.8359; operator_halt false, latch CLEAR; limits unchanged (max exposure 3.00, 1 concurrent market, 6 live orders, $50 daily halt) |
| Verdict | 21:11 | **All checks passed within 10 minutes. No rollback.** Rollback target remains `3dee78d2-5aea-4200-8c60-5b6d80e4b200`. |

Pre/post account heartbeats: `account_heartbeat_predeploy.json` (21:07:58Z) and `account_heartbeat_postdeploy.json` (21:08:58Z), identical on every safety field; the 21:10:00Z heartbeat (post-deploy) shows the same values.
