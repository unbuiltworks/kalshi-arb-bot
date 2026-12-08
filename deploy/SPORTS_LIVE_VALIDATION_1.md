# Sports live validation 1: reward-eligible opening gate

**Proposal only. Not deployed, not armed, not approved.** A live run needs
the owner's explicit approval, in their own words, for the exact SHA below
(CLAUDE.md "Authority"). This file is not an approval, and it adds no deploy
trigger.

Evidence and reasoning:
`analysis/l5/sports/accumulator_corrections/DECOMPOSITION_AND_VALIDATION_20261208.md`.

## 1. What it is

One refuse-only check on the opening leg of the Sports engine. A
new-exposure bid is admitted only in a market that has a liquidity programme
with a target size of 10,000 contracts or less. Everything else about the
engine is unchanged.

**It is a measurement, not a profit claim.** In replay, per-contract trading
economics are negative on the held-out day for this configuration and for
every other one (reward selection −5.9c per contract, baseline −3.0c). The
gate removes about 92% of the loss-making volume and leaves the markets
where a credited reward, $0 in every replay row, can be measured.

## 2. Exact SHA

- **Code: `8809da2d1d45b11e077b88ffdc7156628af13ff1`** on
  `dev/sports-accumulator-corrections`. This file is added by the following
  commit, which changes no code.
- Base: `dev/sports-shadow-rc1` 35ce335e, plus d20edc9a (pure controller).
- Full `tests/` suite at 8809da2d: **9153 passed, 27 skipped, 1 xfailed,
  0 failed.**
- Not established here: which SHA is running now. Read it back before any
  approval.

## 3. Flags and values

New, all default off:

| Variable | Value | Effect |
|---|---|---|
| `SPORTS_ACC_ENABLED` | `YES` | master switch of the accumulator config |
| `SPORTS_ACC_ORDER_GATE` | `1` | the engine consults the gate. Without it the `SPORTS_ACC_*` flags stay log-only, as at d20edc9a |
| `SPORTS_ACC_REWARD_SELECT` | `1` | the reward-eligibility check |
| `SPORTS_ACC_REWARD_MAX_TARGET` | `10000` | programme target size bound, fixed a priori, not tuned. Required: missing or 0 refuses all new exposure |

Leave unset:

| Variable | Why |
|---|---|
| `SPORTS_ACC_OPEN_SELECT`, `SPORTS_ACC_OPEN_MIN_EDGE_TICKS` | the engine's own fair admission is already stricter. Setting them adds a second fair check that can only refuse more |
| `SPORTS_ACC_TAKER` | **no taker is wired.** A taker completion needs its own order path and a separate taker authorization. If set, the gate refuses all new exposure |
| `SPORTS_ACC_SKEW`, `SPORTS_ACC_EXEC` | not wired, not supported out of sample. If set, the gate refuses all new exposure |
| `SPORTS_ACC_REWARD_MIN_SHARE`, `SPORTS_ACC_OPEN_MIN_DEPTH`, other `SPORTS_ACC_OPEN_*` | not checkable in the order path. If set, the gate refuses all new exposure |

`SPORTS_ACC_QTY`, `_MAX_QTY`, `_PER_MARKET_USD`, `_MAX_UNPAIRED_USD` and
`_PAIR_CAP` are not read by the order path. They size nothing.

Arming is the existing switch only:
`PMUS_TWO_SIDED_SUBMISSION_LOCK=window:<start>/<start+4h>`.

Read-back at boot: the engine's safeguards log carries
`acc_order_gate: {on, refuse_only: true, taker: false, reward_select: true,
reward_max_target: "10000", ...}`. A `config_error` field there means no new
exposure will be sent.

## 4. Behaviour

- Per side, per pass: if the side would add new exposure (it does not hold
  less than the other side), the gate looks up the market's programme from
  memory. No programme known, programme not paying, unknown target, or
  target above the bound: the side is withheld with reason `acc_open:<why>`.
- A resting opener is cancelled by the existing exact-order cancel when its
  market stops being eligible (`safety:acc_open:...`).
- The side that completes held inventory is never gated.
- The gate cannot place, reprice, resize or cross. With an eligible
  programme the engine sends exactly the order it sends with the flags off.
- `Engine.place` applies the same check as a backstop to every sports
  opening stage (`place_refused_acc_open`). Crypto-lane stages are not
  touched.
- Any error, unparsable value or unwired flag is a refusal.
- No programme discovery data in memory means every opener is refused. The
  campaign then sends nothing. Reward discovery must be running as it does
  in the current shadow; this file changes no discovery setting.

## 5. Unchanged limits

The gate reads none of these and no value is changed. Values are the 7 Dec
probe request (`analysis/l5/sports/winwin/PROBE_APPROVAL_REQUEST_20261207.md`
and RC5 packet section 7). Read every one back from the running service
before approval.

| Limit | Value |
|---|---|
| Markets | one at a time (`PMUS_TWO_SIDED_MAX_MARKETS=1`) |
| Scope | NBA, NHL, CFB, CBB moneylines with a fresh independent fair. No scope change: table tennis and ITF stay excluded |
| Mode | maker only, post-only, best-bid touch level (`PMUS_BEST_BID_LEVELS=0`), pair admit on, brain act off |
| Taker | off (`PMUS_TWO_SIDED_ALLOW_TAKER=0`, `PMUS_EDGE_TAKER=0`) |
| Order size | 2 contracts (`PMUS_RN1_QTY`, `PMUS_BEST_BID_MAX_QTY`), one resting order per side |
| Per market | spend $6, unpaired $1.00, pair cap 0.96 |
| Campaign | spend $15, total unpaired $2, loss stop $3 counting resting orders |
| Account | lifetime ceiling $85, drawdown limit $25, sports lane cap $30, daily halt $50 |
| Fair | engine admission: conservative fair − price − fee − $0.01 ≥ $0.01; no fair, nothing new; fair quarantine and intl guard as they are |
| Safety | watchdog, durable reconciliation, account ownership and reservation, exact-order cancel, writer lease, safety latch, shared halt, `final_gate`, preflight |

Inside this scope the bound admits NHL (live target 8,000 in the 28 Nov
snapshot) and small-programme CFB (4,500). It refuses NBA (75,000), large
CFB (86,000–103,000) and CBB (no programme). Programme terms change; the
engine uses what discovery holds at the time.

## 6. Campaign bounds

| Bound | Value |
|---|---|
| Duration | one 4 h submission window, completion grace 2 h, then locked |
| Re-arm | none. No automatic repeat after completion or crash |
| Maximum loss | **$3.00** (the existing campaign stop, counting resting orders) |
| Capital | at most $15 spent in the campaign, $6 in one market |
| Markets | sequential, one at a time |

Replay expectation at this size: a trading loss between a few tens of cents
and about $2. The credited reward is unknown and may be $0.

Before approval, re-verify read-only: lifetime room and drawdown capacity
(the $3 stop must be ≤ both), lane cap usage, cash, flat positions with no
carried orders, campaign marker and loss latch state, running SHA, every
variable.

## 7. Stop conditions

Existing, unchanged: campaign stop; 2 one-sided settlements in a row; any
reconcile mismatch; any 429 cool-down; watchdog halt.

Added for this validation. Each ends the campaign (lock back to `1`):

- any order submitted in a market whose logged programme target is above
  10,000 or absent (a gate breach);
- any taker fill;
- `config_error` in the boot log, or any `acc_open:error:` line;
- any limit in section 5 reading back different from its listed value.

Not a failure: a window with no eligible market. Nothing is sent, the result
is $0, and the window is not extended.

## 8. What is measured

Settled and source-accounted only. Rewards are reported separately and
count only when credited.

1. **Reward credited** ($, venue earnings record) per eligible market, per
   contract-hour rested and per filled contract. Pending is not money.
2. **Settled trading result per filled contract**, split into matched
   (pair cost) and residual. Replay reference: −3c to −6c.
3. **Fill rate**: orders, fills, order lifetime, ticks from touch at cancel.
   The strict replay has no queue fills; the 7 Dec probe had 58 orders and
   0 fills.
4. **Gate log**: `ACC_OPEN_GATE` reasons by market, eligible time per market,
   withdrawn openers.
5. **Execution quality**: maker share (must be 100%), cancels, refusals,
   worst-case floor per market.

Pre-stated reading:

- credited reward ≥ trading loss, per filled contract: request one repeat at
  the same size;
- credited reward $0 once the earnings record has posted: the
  reward-eligibility thesis fails at this size on these programmes; no
  repeat;
- anything between: report the numbers; the owner decides.

One campaign cannot establish profitability.

## 9. Rollback

1. `PMUS_TWO_SIDED_SUBMISSION_LOCK=1`. Nothing new is sent; exact-order
   cancels and reconciliation continue.
2. Unset `SPORTS_ACC_ORDER_GATE` (or `SPORTS_ACC_ENABLED`). The engine then
   sends exactly what it sent before this commit; a regression test asserts
   it.
3. If the code itself must go: redeploy the previously running SHA. The gate
   writes nothing to the state volume, so there is no state to migrate.

Held inventory is not sold on rollback. It settles and is audited as usual.
