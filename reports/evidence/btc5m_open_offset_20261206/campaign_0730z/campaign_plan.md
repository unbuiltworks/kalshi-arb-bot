# BTC5m opening-offset calibration campaign 0730z: plan (owner Approvals A + B, 2026-12-06)

Owner approvals: A = disarmed deploy of dd840d06cfc0f0905ad47f0bd245f4fa0aacf5f0 to l5-btc5m-live; B = one 12-window
calibration campaign 2026-12-06T07:30:00Z–08:30:00Z (CTCTCTCTCTCT), max campaign loss $0.15, completion-only taker ≤ $0.10/order,
existing capital limits, lock-and-grow on, no averaging-down guard in either arm. Execution calibration, not proof of profitability.
No fallback window, capital increase, baseline reset or automatic rearm. Package: reports/l5_btc5m_open_offset_measurement_probe_20261206.md.

## Gate 0 (sports first): nothing on l5-btc5m-live until ALL hold
- Sports edge-taker closed: lock 1, taker off (close set applied ≥ 06:45Z), EDGE_TAKER_CONFIG/heartbeat confirm.
- Sports fully settled + reconciled: no edge-taker position, or any held position settled and venue-reconciled.
- Account heartbeat: exposure 0, live_orders 0, unresolved 0/0, latch CLEAR, operator halt false, refusal none.
- Watchdog: open_orders 0, registries OK, cancel_enabled true, halt false.
- Fresh equity-baseline room ≥ $0.17 (L = min(0.15, room − 0.02) must equal 0.15).
Any failure → remain disarmed; no fallback window.

## Timeline (latest times; earlier is fine)
| By | Step |
|---|---|
| 06:45Z | Sports close set; verify; reconcile. |
| 06:55Z | A1 pre-deploy heartbeat → A2 fast-forward push dd840d06c to release/l5-btc5m-recovery-rc5 (remote tip must be 8f2cbe6f6; no force) → auto-deploy. |
| 07:05Z | A3 verify ≤10 min: SUCCESS + commitHash, no import errors, RESIDENT_DISARMED can_submit false, settlement recovery clean, watchdog OK, heartbeat safety fields identical, OPEN_OFFSET vars absent. Rollback on failure: redeploy 8ebe8d42 (8f2cbe6f6). |
| 07:10Z | B1 fresh heartbeat (room ≥ 0.17) → B3 build set on dd840d06c checkout with anchor = last known lane combined lifetime → all local checks (issued ≤ 3 h before expiry) → B4 Stage 1 set-variables (l5-btc5m-live only). |
| 07:18Z | Read lane's own combined `lifetime_realized_usd` from the Stage 1 BLOCKED/ALLOWANCE line → Stage 2: set `L5_BTC5M_CEILING_ALLOWANCE` anchor only. Verify binding_exposure 0.15, no BLOCKED. |
| 07:30Z | First window (C). If Stage 2 is not verified before 07:30:00Z → apply close set, remain disarmed (missed start). |
| 07:31/07:36Z | B5 first-STEP checks (C: ticks_applied 0; T: flat legs at bid − 2, post-only), EFFECTIVE_CONFIG. Any deviation → close set. |
| 08:00Z | Midpoint (6 windows): F1 fidelity, safety items, halt room. |
| 08:30Z | Close set (all added keys ""), verify RESIDENT_DISARMED + 0 open orders; settlement recovery; venue reconciliation; measure.py; report by arm (SETTLED → REALIZED only when cash-confirmed). |

Dry run (built 05:25Z, anchor placeholder −90.4726): arms CTCTCTCTCTCT, 6T/6C, envelope/approval/probe OK, halt 0.15 first/last,
guard off every window, lock on every window, SELF_CLOSING, close set clears added keys. Allowance check passes when issued at
07:05Z (room 0.15 first/last); at 05:25Z it is DATES_INCOHERENT only because the allowance life would exceed 3 h.
