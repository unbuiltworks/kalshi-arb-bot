# Gonzaga–UCLA edge-taker campaign: arming log (owner-approved 2026-12-06)

- Approval: one bounded campaign, SHA d40c7ebc1, `aec-cbb-gnzg-ucla-2026-12-05`, 04:35:00Z–06:35:00Z, N 0.09 / CUM 0.36 / RT 0.05 / 10 trades.
- 04:00:11Z account heartbeat (`preflight_account_heartbeat.json`): R 0.3891 unchanged, live orders 0, exposure 0, unresolved 0/0, latch CLEAR, operator halt false, lifetime −79.4351 → values unchanged.
- 03:30–04:02Z probe logs: no UNREADABLE / Traceback; only XV_PAPER_ENTRY (paper), heartbeat, SHARP_STATUS.
- 04:02:14Z slug rule: game NS (tip 04:30Z), intl token unambiguous (YES = Gonzaga); PMUS 0.46 × 48,430 / 0.47 × 89,441 (spread 1c); intl 0.46/0.47 (spread 1c), age 0.34 s.
- Lock value validated locally at d40c7ebc1: `lock_window` → (04:35:00Z, 06:35:00Z), why `window_not_started`; exit SELL locked before start; `parse_pin` → {slug: None}.
- 04:03:29Z variables set in one change: PMUS_EDGE_TAKER=1, PMUS_TWO_SIDED_ALLOW_TAKER=1, PMUS_RN1_PIN=aec-cbb-gnzg-ucla-2026-12-05, PMUS_EDGE_TAKER_MAX_TRADES=10, PMUS_TWO_SIDED_SUBMISSION_LOCK=window:2026-12-06T04:35:00Z/2026-12-06T06:35:00Z. Previous values: 0, 0, aec-nba-cle-chi-2026-12-03, (20 effective), 1.
- Deployment 272779bb-9023-4f03-9e46-081a5095ece2 SUCCESS 04:04:25Z on d40c7ebc1 (≥ 10 min before window start). Rollback/disarm: the previous values above.
- 04:04:30Z EDGE_TAKER_CONFIG: inert null; locked_now new/all true (window_not_started); taker, allow_taker, taker_only, best_bid_mode, live_fair, exact_decision_fee, strict_risk, depth_match true; θ 0.11; max_trades 10; rt 0.05; cum 0.36; max_usd 0.09; thresholds frozen defaults (3c US); persisted trades 0, halt null; open_worst 0. PASS.
- In-play gate: controller slate `both`, kickoff pull 300 s / resume ≥ 120 s after start / venue-confirmed live / fresh book, before any entry; plus the lock window; plus an operator check that the venue lists the game live before 04:35Z.
- 04:35Z window opened; game in DELAY (intl `period: DELAY`, venue `live: false`). Engine KICKOFF_HOLD `not_confirmed_live` (04:32Z onward); no candidate evaluated, no order.
- 04:49:28Z venue lists the game live (H1, 0-0). 04:49:51Z engine `KICKOFF_RESUME` (held 1,488.8 s, pos 0/0). From 04:49:51Z `CANDIDATE_EVAL taker_entry` with `source live:intl`, fair age 0–0.4 s, intl spread ~2c; first evaluations rejected `edge_below_threshold` (edge −2.2c / −1.2c vs 3c threshold). In-play confirmed before any order could be sent.
