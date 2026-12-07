# Sports Win-Win bounded probe: approval request (7 Dec 2026)

This is an approval request only. Nothing is armed or deployed, and no taker
or risk setting changes. The shadow first stage (RC5 34c98d376, deployed
disarmed by owner approval) must pass its exit criteria first.

## Candidate

- **Code:** the HEAD commit of `dev/pmus-sports-baseline-recovery-rc5` that
  carries this file. It is RC5 + `PMUS_RC4_FV_RANK` + the shutdown settlement
  fallback bound. A deploy trigger line is added only when this request is
  approved.
- **Parity:** real Engine.run on the simulated venue (D ladder, expanded
  limits, pace 12, 400 steps), every RC4/RC5 flag on including FV_RANK. It
  gives 176 orders and worst case -$8.67 with 0 violations, the same as
  e6a3f662b. The only difference is shadow log lines.
- **Tests:** full suite **24 failed / 8742 passed**. That is the 26 known
  failures minus the 2 shutdown-settlement failures resolved here; there are
  no new failures.

## Behaviour (Friday BTC5m reference, 99e4a7bc3)

- **Maker accumulation at the touch.** Small clips with fast
  replenishment. In sports this is best-bid mode, touch level only.
- **Floor guard.** A same-side add is admitted only while the market's
  unpaired cost stays within $1.00, one clip (`PMUS_RN1_RESIDUAL_CAP_USD=1`
  plus pair admit).
- **No forced pairing.** An unmatched leg rides to settlement.
- **Taker completion: NOT included.** Friday used taker completion at <= 0.90.
  It needs separate taker authorization and an order-path change. The replay
  below shows its value.
- **Excluded:** D' whole-position completion.

## Economics (offline; SIMULATED except AS-RUN)

`floor_completion_replay.py` on the venue-settled real fills 22-30 Nov:
69 settled markets, 211 fills, all maker. Touch observations exist for 35 of
69 markets, 7 of 39 for 22-27 Nov.

| Scope | AS-RUN (venue) | Floor guard | FG + completion <= 0.96 | FG + completion <= 0.90 |
|---|---|---|---|---|
| 22-27 Nov, 39 mkts | -11.17 (-6.6c/ct) | -4.97 [-9.96, 0.00] | -4.31 [-8.95, +0.26] | -4.08 [-8.79, +0.50] |
| 22-30 Nov, 69 mkts | -18.65 (-6.9c/ct) | -8.50 [-15.5, -1.6] | -4.73 [-11.2, +1.75] | -5.72 [-12.3, +0.86] |

Notes on the replay:
- Brackets are 90% bootstrap intervals over markets.
- The taker fee is 0.0695·p(1-p); the 70% API rebate is not counted.
- Worst market falls from -$4.12 to -$1.00 under the floor guard.
- Rewards: PAID $0 on campaign markets; PENDING $2.14, which is not money.

Maker-only with the floor guard, which is what this probe can run without
taker authorization, is still negative: about -3.6c per contract. **The probe
is a mechanism check (loss bounded, floor guard live), not a profit claim.**

## Settlement-test resolution

The 2 pre-existing `test_shutdown_settlement_liveness` failures came from
634b76d95, the owner's change to a 24-market shutdown drain; its tests were
never updated. They exposed a real request bound: with no shared activity
walk, each of the 24 markets walks the account feed itself (600 signed pages
per cycle, the 13-14 Oct 429 storm shape). The fallback now audits 5 markets
(the pre-change cost), and the shared-walk path keeps 24. This is a
read-only path with 2 new tests; the 2 old tests now pass.

## Envelope (unchanged from the RC5 packet, section 7)

- **Markets:** one market at a time; supported fair only (NBA, NHL, CFB, CBB,
  or ATP Challenger with a fresh Kalshi fair).
- **Orders:** maker only, touch level only, 2 contracts per order.
- **Per market:** spend $6, unpaired $1.00, pair cap 0.96.
- **Campaign:** spend $15, unpaired $2, stop $3 counting resting orders.
- **Window:** 4 h, completion grace 2 h, no re-arm.

## Re-verify read-only before approval

- Lifetime realized against the $85 ceiling (last read: about $8 room, 1 Dec).
- Drawdown capacity against the $25 limit (last read: $10.82, 1 Dec).
- Sports lane cap $30 and daily halt $50: current usage.
- Cash and venue positions: flat, with no carried orders (watchdog: 3 registries OK, 0 open orders).
- Campaign marker and loss latch state, so there is no reset.
- Running SHA and every variable read back. The submission lock is the only arming change.
- The $3 stop must be <= min(lifetime room, drawdown capacity).
