# Sports live validation 2: selective price-capped taker completion

**Proposal only. Replay, not realized. Not deployed, not armed, not
approved.** A live run needs the owner's explicit approval, in their own
words, for the exact SHA below, and a **separate** taker authorization
(section 9). This file is neither, and it adds no deploy trigger.

Evidence and reasoning:
`analysis/l5/sports/taker_completion/TAKER_COMPLETION_REPLAY_20261208.md`.

## 1. What it is

One addition to the Sports engine: when the market holds unpaired
inventory, and only then, the engine may buy the missing side at the ask,
if the completed pair is price-capped net of the taker fee and the whole
position's worst-case settlement floor rises. Everything else is unchanged.

**It is a measurement, not a profit claim.** In replay at the approved
envelope, per-contract trading economics are negative on both days in every
configuration (baseline −2.5c and −4.6c; with the taker −2.3c and −3.6c).

## 2. Exact SHA

- **Code: `d21c49631dedb0a112a82f99d64231cd57a5021f`** on `dev/sports-taker-completion`. This file is
  added by the following commit, which changes no code.
- Base: `dev/sports-accumulator-corrections` c244d3010 (code 8809da2d).
  The running Sports commit a6d32227 is an ancestor of this SHA; the base
  is 19 commits ahead of it, so a deploy would carry those as well.
- Full `tests/` suite at this SHA: **9188 passed, 27 skipped, 1 xfailed, 0 failed**
- Not done: image build and exact-image smoke test of this SHA; regression
  against the running commit a6d32227. Both are needed before approval.

## 3. Flags and values

New. All default off; the three marked required have no default.

| Variable | Value | Effect |
|---|---|---|
| `SPORTS_ACC_ENABLED` | `YES` | master switch of the accumulator config |
| `SPORTS_ACC_ORDER_GATE` | `1` | the engine consults the accumulator |
| `SPORTS_ACC_TAKER_COMPLETE` | `1` | the taker completion pass runs |
| `SPORTS_ACC_TAKER_PAIR_CAP` | `1.00` | required. Ceiling 1.00: a completion above par cannot be configured |
| `SPORTS_ACC_TAKER_MIN_MARGIN` | `0.01` | other side's average + limit + fee per contract ≤ cap − margin = 0.99. Default 0.01, must be above 0 |
| `SPORTS_ACC_TAKER_MAX_USD` | `1.00` | required. One taker order, fee included. Ceiling 1.00 |
| `SPORTS_ACC_TAKER_MAX_COUNT` | `5` | required. Taker orders sent per campaign. Ceiling 20 |
| `SPORTS_ACC_TAKER_MIN_GAIN_USD` | `0.01` | the worst-case floor must rise by at least this. Default |
| `SPORTS_ACC_TAKER_SLIPPAGE_TICKS` | `0` | limit = the ask. Default; ceiling 2 |

The separate taker authorization, existing switch:

| Variable | Value | Effect |
|---|---|---|
| `PMUS_TWO_SIDED_ALLOW_TAKER` | `1` | without it the pass logs `taker_not_authorized` and nothing non-post-only can leave the process |

Leave as they are: `PMUS_EDGE_TAKER=0`, recovery taker off, exit
`max_taker_qty` 0, and every limit in section 5. Leave unset:
`SPORTS_ACC_TAKER` (the older floor-only arm, not wired; setting it refuses
all new exposure), `SPORTS_ACC_SKEW`, `SPORTS_ACC_EXEC`.

Optional, a separate choice: the reward-eligible opening gate of validation
1 (`SPORTS_ACC_REWARD_SELECT=1`, `SPORTS_ACC_REWARD_MAX_TARGET=10000`). In
replay the taker fired 1 and 0 times with it on, so a campaign with the
gate measures the gate, not the taker. **This proposal is the taker
completion without the reward gate.**

A missing, unparsable or out-of-range `SPORTS_ACC_TAKER_*` value is a
configuration error: no taker and no new exposure.

Read-back at boot, in the safeguards log:

- `acc_taker_complete: {flag: true, allow_taker: true, config_error: null,
  armed: true, stage: "two_sided_complete_taker"}`
- `acc_order_gate.taker_complete: {pair_cap: "1.00", min_margin: "0.01",
  max_usd: "1.00", max_count: 5, min_gain_usd: "0.01", slippage_ticks: 0}`

`armed: false` or a `config_error` means no taker will be sent.

## 4. Behaviour

- Only in the best-bid pass, only for a market with unequal YES and NO
  holdings, only on the side held less of, for at most the unpaired
  quantity and one clip.
- Taken only if, at the limit price and with the gross taker fee:
  pair cost all-in ≤ 0.99; limit + other average ≤ the engine's pair cap
  (0.97 running); the market's all-in cost stays within the per-market cap;
  the worst-case floor of the whole inventory, with every resting order
  assumed filled, rises by ≥ $0.01; marginal locked payoff > 0.
- No reward or rebate is counted. Displayed size unknown, or a depth read
  of another touch, is a refusal.
- Declined during a volatility or jump pause, under the lock, a latch or a
  shared halt, and after `MAX_COUNT` orders.
- The order is a normal `Engine.place` with stage
  `two_sided_complete_taker`. Writer lease, safety latch, shared halt,
  submission lock, stale-account completion check, completion sizing,
  `final_gate` (taker authorization, clip, pair cap), spec check,
  reservation, write-ahead and pre-send fence all apply. A refusal by any
  of them means nothing is sent, and the pass waits 60 s.
- A resting maker bid on the same side is cancelled by exact id first.
  The taker's own unfilled remainder is cancelled by exact id on the next
  pass. The same unfilled opportunity is not retried.
- Not forcing a pair: when the price is not there the maker completion
  rests as before, and an opener is never conditional on a pair.
- The lock treats it as new exposure: no taker outside the submission
  window, and none in a completions-only grace.
- Flags off: orders, book and log are unchanged; a regression test asserts
  it, with the taker authorization on and off.

Not established: that no other non-post-only sender wakes up when
`PMUS_TWO_SIDED_ALLOW_TAKER=1`. By code, the edge taker needs
`PMUS_EDGE_TAKER=1` and the older exit path needs its own taker settings
(boot shows recovery taker false, `max_taker_qty` 0). Confirm at boot: any
non-post-only order with a stage other than `two_sided_complete_taker`
ends the campaign.

## 5. Actual running limits, with sources

The 7 Dec request and `SPORTS_LIVE_VALIDATION_1.md` said 2 contracts, $6
per market, $3 stop. **Those were never the running values.** The last
approved and currently running envelope is 1 contract, $5, $2.

Sources:
- **A** = issue #251 comment 7501015157 (00:43Z 8 Dec), the consolidated
  approval package. The owner's approving words are not in the issue;
  comments 7502752281 (02:02Z, "already approved sports campaign") and
  7504869748 (03:33Z, "armed ... with the approved limits unchanged")
  record it.
- **B** = the Sports service's own `boot` log line, 04:16:03Z 8 Dec,
  deployment e883475f, commit a6d32227 (deployment metadata).
- **C** = its `PILOT_PNL` line, 14:21Z 8 Dec.
- **D** = its `heartbeat` line, 14:32Z 8 Dec.
- **R** = `PROBE_APPROVAL_REQUEST_20261207.md` (a request, not run).

| Limit | Running | Source | 7 Dec request (R) |
|---|---|---|---|
| Contracts per order (`rn1.qty`, pregame, live) | **1** | A, B | 2 |
| Per-market spend | **$5** | A, B | $6 |
| Per-market unpaired (residual cap) | $1.00 | A, B | $1.00 |
| Pair cap | **0.97** | A, B | 0.96 |
| Campaign spend | **$10** | A, B | $15 |
| Campaign unpaired | **$1.00** | A, B | $2 |
| Campaign loss stop, counting resting orders | **$2.00** | A, C | $3 |
| At-risk budget | $3 | A, B | not stated |
| Unmatched halt | $2 | A, B | not stated |
| Daily loss halt | $15 | B | $50 stated |
| Markets | 1 | A, B | 1 |
| Price band | 0.20–0.92 | B | not stated |
| Sports allowed | atp, cbb, cfb, nba, nhl, setkamecz, wcbb | B | NBA, NHL, CFB, CBB, ATP Challenger |
| Window, grace | 2 h, 0 s | A, D (window ended 05:35Z, completions locked) | 4 h, 2 h |
| Taker | off: `ALLOW_TAKER` 0 in A; recovery taker false and `max_taker_qty` 0 in B | A, B | off |
| Lock now | locked, `window_ended` | D | |
| Account limit now | enforce; **not ok: `VENUE_AUTHORITATIVE:CASH_STALE`**, would block new exposure | D | |

Inferred, not read: `PMUS_TWO_SIDED_ALLOW_TAKER` is not printed by the
running commit (B shows the consequences only). Not read: lifetime room,
drawdown capacity, lane cap. Variable values were taken from log lines
only.

Last campaign under these limits (03:35–05:35Z 8 Dec): 7 markets, 0 fills,
$0 (C).

## 6. Campaign bounds (no increase)

| Bound | Value |
|---|---|
| Envelope | section 5, every running value unchanged |
| Duration | one 2 h submission window, grace 0 s, then locked |
| Re-arm | none. No automatic repeat after completion or crash |
| Taker | completion only, ≤ 1 contract and ≤ $1.00 per order, ≤ 5 orders in the campaign, all-in pair cost ≤ 0.99 |
| Capital | ≤ $10 spent in the campaign, ≤ $5 in one market |

**Maximum loss: $2.00**, the existing campaign stop, plus at most **$0.10**
of taker fees. The pre-trade stop works on the book, and the book records a
fill at its price without the taker fee (≤ $0.02 on one contract, five
orders at most). The realized meter does count fees the venue charged. A
taker completion cannot lower the floor: it is taken only when the floor
rises net of the fee.

Replay expectation at this size: about 5% of filled contracts are taker
completions (29 of 595, 11 of 210). With 0 fills in the last 2 h campaign,
a window with no taker completion at all is the likely outcome.

Before approval, re-verify read-only: account limit OK (it is not now),
lifetime room and drawdown capacity (the $2 stop must fit both), cash, flat
positions and no carried orders, campaign marker and loss latch, running
SHA, every variable in section 5.

## 7. Stop conditions

Existing, unchanged: campaign stop; unmatched halt; any reconcile mismatch;
any 429 cool-down; watchdog halt.

Added. Each ends the campaign (lock back to `1`):

- any non-post-only order whose stage is not `two_sided_complete_taker`;
- any taker fill on the side the market held more of, or larger than the
  unpaired quantity;
- any taker completion whose venue-reported pair cost with the fee charged
  is above 0.99;
- a sixth taker order;
- `config_error` or `armed: false` in the boot log;
- any limit in section 5 reading back different from its running value.

Not a failure: a window with no taker completion.

## 8. What a live run would measure

Settled and source-accounted only. Rewards and rebates are reported
separately and count only when credited.

1. **Taker completions:** count, and per completion the decision line
   (`ACC_TAKER_COMPLETE`: ask, limit, estimated fee, pair cost, floor before
   and after) against the venue fill and the fee actually charged.
2. **IOC behaviour:** share of taker orders that filled, partial fills,
   time from decision to fill, cancels of the remainder. Replay assumes a
   fill 3 s later if the ask is still there.
3. **Settled result per filled contract**, split into matched (pair cost
   all-in) and residual, against replay: −2.3c to −3.6c.
4. **Floor per market** at the end of the window, and how many markets
   reached a floor ≥ 0.
5. **Maker fill rate:** the last campaign had 0 fills; without maker fills
   there is nothing to complete.
6. **Taker fee rebate, if any, as credited by the venue.** Not counted in
   any decision.

Pre-stated reading: one 2 h campaign at 1 contract cannot establish
profitability. It can show whether the taker path executes as decided and
what a completion really costs.

## 9. The separate taker authorization

Maker-only has been a condition of every Sports approval so far. This
change needs the owner to say, in their own words and for the exact SHA,
both:

1. the campaign approval (SHA, window, limits of section 5 unchanged);
2. **the taker authorization:** `PMUS_TWO_SIDED_ALLOW_TAKER=1` for that
   window, for taker completions only, within the values of section 3.

Either one without the other sends no taker. A GitHub comment, a scheduled
message or this file is not that approval.

## 10. Rollback

1. `PMUS_TWO_SIDED_SUBMISSION_LOCK=1`. Nothing new is sent; exact-order
   cancels and reconciliation continue.
2. `PMUS_TWO_SIDED_ALLOW_TAKER=0`. No taker can be sent by any path.
3. Unset `SPORTS_ACC_TAKER_COMPLETE` (or `SPORTS_ACC_ORDER_GATE`). The
   engine then sends exactly what it sent before this commit.
4. If the code must go: redeploy a6d32227. The pass writes two small
   `acc_taker` records into the book (per market and per campaign). The
   book is a plain JSON record and the older code does not read them;
   this was not tested against a6d32227.

Held inventory is not sold on rollback. It settles and is audited as usual.
