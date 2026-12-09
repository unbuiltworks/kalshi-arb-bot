# Route A against Route B: offline comparison (1 Dec 2026)

Offline only. Nothing deployed, no production setting changed, every new
flag default off. All replay figures are **SIMULATED**; the residual
(unpaired) result in replay is not evidence, because real one-sided
residuals lost 32c a contract, so every table also values unpaired
contracts at -32c. Pair completion is evaluated as one action among
others; it is not the objective.

## Update, later on 1 Dec: release readiness (commit `5a561699a`)

Route B with the brain OBSERVING is the development baseline; Route A is
kept as the historical reference. This section supersedes what the rest
of the document says about the acting brain's fair-value model and its
level set. Offline only; nothing deployed.

**The acting brain can no longer undo the pairing admission.**

- The value of an unpaired contract is never built in. It is the
  operator setting `PMUS_L5_BRAIN_UNPAIRED_VALUE_USD`, else the value
  LEARNED from settled results (book key `l5_brain.unp`: one observation
  per game, by sport then all sports, era- and recency-weighted, shrunk
  to 0, steps of 2c and a bound of 50c, used from 8 effective
  observations; a POSITIVE value, the direction that holds, only on 40
  games of the current strategy).
- With no valid value the acting brain does not judge an engine-admitted
  pairing bid: it passes through, logged
  `pairing_passthrough:no_unpaired_value`. Only a valid value can decline
  one (HOLD, or ADD when adding scores higher). The policy overlay, a
  tactic hold, the loss-capacity filter and discretionary cancels never
  drop a pairing bid.
- The acting level set is the engine's `PMUS_BEST_BID_LEVELS`;
  `PMUS_L5_BRAIN_ACT_LEVELS` can only narrow it.
- Configuration check (`L5_BRAIN_CONFIG` at boot, `config` in the
  heartbeat brief): with the pairing admission on, allocation is
  downgraded to observe unless scope `inventory` is on,
  `PMUS_L5_BRAIN_PAIR_MAX >= 1` and an operator value is set. It warns on
  an unusable value, on levels the engine does not quote, on ACT without
  the brain, and when there is no value source. The engine keeps running.

**Replay rows, "B + acting brain" (SIMULATED,
`throughput/route_b_brain_replay.py`):**

| Row | Three slots: fills / pairs / unpaired / settled / at -32c | No slot limit | Markets that differ from B |
|---|---|---|---|
| B, brain off or observing | 35 / 26 / 3 / +$3.22 [+1.94, +4.93] / +$0.85 [-0.48, +2.05] | 40 / 27 / 11 / +$2.67 [-0.30, +5.29] / -$0.92 [-3.49, +1.47] | |
| B + act, no value | same | same | 0 (123 and 291 pairing bids passed through) |
| B + act, learned before each tape | same | same | 0 |
| B + act, operator -0.32 | same | same | 0 |

- Learned value before the 21 Nov tape: none (no settled game of ours is
  dated earlier). Before the 28 Nov tape: 17 games with unpaired
  inventory out of 41 settled markets, all from the earlier controller,
  so 3.2 effective observations at the era discount of 0.2: below the
  sample of 8, not used. Both tapes therefore pass through.
- Sensitivity, the same 17 games at full weight: mean -36c per unpaired
  contract, learned value -12.8c (16.2 effective observations, weight
  0.35). The result is again identical to B.
- The earlier "fair model" row (751 declined pairing bids, -$1.96) can no
  longer occur.

**Loop harness for this configuration**
(`flags_on_runtime.py`, `AB_STRESS_ROUTE_B=1`, 400 ticks): exit 0 with the
brain off, observing and acting; brain off and observing give identical
order, cancel and fill streams.

| | Off / observing | Acting, no value | Acting, -0.32 |
|---|---|---|---|
| Orders sent, all at the touch | 84 | 84 | 77 |
| Most bids open on one market side | 1 | 1 | 1 |
| Pairing bids admitted while the fair refused / filled | 14 / 8 | 7 / 6 | 5 / 3 |
| Pairs completed / both sides quoted again | 14 / 9 | 17 / 13 | 11 / 10 |
| Ticks with both sides filled at once | 4 | 4 | 4 |
| Lost answers injected | 18 | 16 | 16 |
| Cancels during a pause / during the halt | 6 / 2 | 14 / 4 | 12 / 2 |
| Orders sent during the halt | 0 | 0 | 0 |
| Campaign-stop refusals | 92 | 56 left out by the brain's filter | 4 left out |
| Peak unpaired, filled + resting + reserved + uncertain | $0.96 | $0.98 | $0.98 |
| Lowest campaign loss capacity | $0.16 | $0.05 | $0.05 |
| Violations / error kinds not injected | 0 / 0 | 0 / 0 | 0 / 0 |

Checked every tick: unpaired cost of filled + resting + reserved +
uncertain at most $1.00 per market on the engine's book and on the
venue's own record, $12 per market, campaign caps, loss capacity not
negative, no order above 2 contracts, no second bid on a side, no bid
during a pause or the halt. Also covered: crash in the middle of a send
and restart, partial fills, 3 slots in use.

**Regression, complete checkouts, serial run
(`python -m pytest -q -p no:cacheprovider`):**

| | Failed | Passed | Skipped | xfailed |
|---|---|---|---|---|
| Baseline `33c88f338` | 26 | 7,727 | 28 | 1 |
| Candidate `5a561699a` | 26 | 7,964 | 28 | 1 |

The failing sets are identical (26 names, none only on one side). One
test added after the baseline failed once under machine load, because
the brain's time budget is measured in real time; it now sets that
budget aside and checks the same decision.

- Flag-off equivalence against `33c88f338`: byte-identical in the 4
  configurations (68,805 / 101,625 / 63,238 / 77,634 bytes).
- Best-bid mode against `33c88f338`, new flags off: identical order,
  fill, quote and cancel streams in 4 modes (D ladder; D ladder with the
  $1 cap; same-market; lots).
- $1 residual cap: the 6 stress cases pass, plus 6 with the brain
  observing or acting; with the asserted bound at $0.60 all 12 fail.

**Route B, brain observing: settings for a release candidate.** These
are the settings the harness and tests ran; the rest of the production
environment is unchanged and was not read here.

```
PMUS_TWO_SIDED_RN1=1             PMUS_BEST_BID_MODE=1
PMUS_BEST_BID_LEVELS=0           PMUS_BEST_BID_PROGRESSIVE=0
PMUS_BEST_BID_MAX_QTY=2          PMUS_RN1_QTY=2
PMUS_BEST_BID_PAIR_ADMIT=1       PMUS_RN1_PAIR_CAP=0.97
PMUS_RN1_RESIDUAL_CAP_USD=1.00   PMUS_RN1_PER_MARKET_USD=12
PMUS_RN1_JOINT_EXPOSURE=1        PMUS_TWO_SIDED_MAX_MARKETS=3
PMUS_RN1_PILOT_LOSS_USD=3        PMUS_RN1_LOSS_STOP_COUNTS_RESTING=1
PMUS_TWO_SIDED_STRICT_SPORTS=1
PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=nba,nhl,cfb,cbb
PMUS_L5_BRAIN=1
# unset: PMUS_L5_BRAIN_ACT, PMUS_L5_BRAIN_ALLOC, PMUS_L5_BRAIN_ACT_LEVELS,
#        PMUS_L5_BRAIN_ACT_SCOPE, PMUS_L5_BRAIN_UNPAIRED_VALUE_USD
```

`PMUS_RN1_JOINT_EXPOSURE=1` is listed because a single-level
configuration does not switch the joint worst-case check on by itself
and every test here ran with it.

## Verdict

- **Route B's corrected execution mechanism is what carries the result.**
  Touch-only bids, a $1 residual cap and the pairing admission give 7 of
  7 markets two-sided and 3 unpaired contracts against 26 pairs on three
  slots, at about six times Route A's fill rate.
- **The brain adds nothing beyond that mechanism on these tapes.** Given
  the measured value of an unpaired contract it makes exactly the same
  decisions as Route B without it (difference $0.00, no market differs).
  On its own fair-value model it declines pairing bids and is worse by
  -$1.96 [-4.27, +0.22].
- **Route A is the safer reference and far slower:** 6 fills in 9.5
  hours of tape on three slots, all paired, +$0.49.
- At -32c per unpaired contract Route B is +$0.85 [-0.48, +2.05] and
  Route A +$0.49 [+0.30, +0.68] on three slots; the difference is not
  established (+$0.36 [-0.87, +1.64]). Without a slot limit both are
  about zero or below.

## The two routes

**Route A, reference** (settings only, same code): the RN1 trading-first
path as the CFB campaigns ran it. One bid per side one tick behind the
touch; completions exempt from the fair-value guard and priced on the
pair cap.

```
PMUS_TWO_SIDED_RN1=1            PMUS_BEST_BID_MODE=0
PMUS_RN1_TRADING_FIRST=1        PMUS_RN1_TF_EDGE_USD=0.02
PMUS_RN1_TF_WEAKEN_USD=0.02     PMUS_RN1_TF_HEDGE_GIVE_USD=0.01
PMUS_RN1_TF_PREGAME_KALSHI_FAIR=1
PMUS_RN1_DEPTH_TICKS=1          PMUS_RN1_QTY=2
PMUS_RN1_PAIR_CAP=0.97          PMUS_RN1_EXTEND_MAX_UP=0.02
PMUS_RN1_REFILL_COOLDOWN_S=10   PMUS_RN1_PER_MARKET_USD=12
PMUS_RN1_RESIDUAL_CAP_USD=5     (as run; 1.00 for the like-for-like row)
PMUS_TWO_SIDED_MAX_MARKETS=3    PMUS_RN1_PILOT_LOSS_USD=3
PMUS_TWO_SIDED_STRICT_SPORTS=1
PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=nba,nhl,cfb,cbb
```

These are the trading-first settings recorded in the campaign packet and
release documents plus today's boot line for the RN1 values. The full
campaign 89 environment is being reconstructed separately; treat this
list as the documented subset.

**Route B, development path** (flags):

```
PMUS_TWO_SIDED_RN1=1            PMUS_BEST_BID_MODE=1
PMUS_BEST_BID_LEVELS=0          PMUS_BEST_BID_PROGRESSIVE=0
PMUS_BEST_BID_MAX_QTY=2         PMUS_RN1_QTY=2
PMUS_RN1_RESIDUAL_CAP_USD=1.00  PMUS_RN1_PER_MARKET_USD=12
PMUS_RN1_PAIR_CAP=0.97          PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_TWO_SIDED_MAX_MARKETS=3    PMUS_RN1_PILOT_LOSS_USD=3
PMUS_TWO_SIDED_STRICT_SPORTS=1
PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=nba,nhl,cfb,cbb
PMUS_L5_BRAIN=1                 (observing)
# acting brain, in addition:
PMUS_L5_BRAIN_ACT=1             PMUS_L5_BRAIN_ALLOC=1
PMUS_L5_BRAIN_ACT_LEVELS=0      PMUS_L5_BRAIN_UNPAIRED_VALUE_USD=-0.32
PMUS_L5_BRAIN_REQ_COST_USD=0.0005
```

`PMUS_BEST_BID_LEVELS=1` gives one tick behind instead of the touch.
When this comparison was run, the acting brain without
`PMUS_L5_BRAIN_ACT_LEVELS` chose from levels 0-3; it now uses the
engine's levels (see the update above).

## What changed in the code (all default off)

| Flag | Effect |
|---|---|
| `PMUS_BEST_BID_PAIR_ADMIT` (earlier commit) | One bid at the touch on the side a market does not hold, no larger than the unpaired whole contracts, admitted on pair cost when only the fair value refuses it |
| `PMUS_L5_BRAIN_UNPAIRED_VALUE_USD` (new) | The operator's value of an unpaired contract for the acting brain. Edge of a pairing bid = pair value locked, `1 - (price + held average)`, minus that value; no adverse-selection cost on a locked pair. COMPLETE / HOLD / ADD is then decided by `inventory_action`; with a positive value it holds. Unset: the learned value, else the pairing bid passes through (see the update above; no longer the fair-value model) |
| `PMUS_L5_BRAIN_ACT_LEVELS` (new) | Narrows the levels of the acting brain (unset = the engine's `PMUS_BEST_BID_LEVELS`; it can no longer widen them) |

- **The pairing candidate now reaches the brain.** Before, the side was
  skipped ahead of it. One further point had to change: with
  `PMUS_L5_BRAIN=1` an older restrictive overlay re-scores every admitted
  bid on its fair edge, even when the brain only observes, and it dropped
  the pairing bid. It now scores a pairing bid on the pair it locks.
  Brain off and brain observing send the same orders (tested).
- **Hard gates stay above the brain:** pauses, slot and account blocks,
  the pair cap, every cap, `final_gate`. The brain can only drop or
  shrink what was admitted.
- **Same-side accumulation is bounded, not forbidden.** The held side is
  still quoted when the fair admits it and the residual cap has room;
  the brain's ADD decision applies under the cap and the joint worst
  case. In the stress run the acting brain chose "both" 28-50 times and
  "complete" 15-21 times.
- **Route A's three same-side rules** (bid at most side average + 2c,
  10 s refill cooldown, no add when fair fell 2c in 300 s) were **not**
  carried into best-bid mode. Our record shows that same-side additions
  are the expensive fills (22c each) but does not separate the effect of
  those three rules from the cap; the $1 cap already removes the
  additions. Adding them as fixed rules would be prohibitions the brain
  cannot weigh.
- **Placement** is a setting. See the touch against one-tick-behind rows.

## The $1 residual cap on the real engine

Exact invariant, checked after every step: **the unpaired cost of what is
filled, plus every resting, reserved and uncertain bid of that side
filling (`RN1.committed`), is at most $1.00.** There is no clip
tolerance. A 2-contract bid is sent only if it fits, which from flat
means a price of 0.50 or less; above that the engine sizes down to one
contract (tested at 0.62).

- 6 stress cases (touch, one tick behind, ladder 0-3; pairing admission
  on and off): all open orders of both sides filling in one tick, partial
  fills, touch and fair moves, replenishment, a lost answer, a crash in
  the middle of a send. The invariant, the $12 per-market cap and a
  non-negative campaign loss capacity hold at every step. A mutation of
  the bound to $0.60 fails all 6, so the cap is exercised.
- Restart on the durable book keeps the cap (tested).
- Real-engine loop harness (`flags_on_runtime.py`, `AB_STRESS_LADDER=1`)
  with the Route B flags and the acting brain, request price 0.0005: 68
  and 90 fills, 37 and 53 pairs, 2 and 1 unpaired, largest unpaired cost
  seen $0.96. Its exit code is 1 because its coverage checks require a
  four-level ladder ("never all 4 levels on both sides", "never all 8
  filled in one tick"), which a one-level configuration cannot produce;
  no cap, loss-capacity or error check failed. The only error kind is
  the harness's injected lost answer.

## Regression

| Check | Result |
|---|---|
| Full pytest, this checkout | **30 failed, 7,921 passed, 28 skipped, 1 xfailed** |
| Same at `995de01fc` | 30 failed, 7,896 passed; **identical failure set** (25 new tests account for the difference) |
| Flag-off equivalence against `33c88f338`, 4 configurations | byte-identical (68,805 / 101,625 / 63,238 / 77,634 bytes) |
| Best-bid mode against `33c88f338`, new flags off | order, fill, quote and cancel streams identical in 4 modes (D ladder; D ladder with $1 cap; same-market; lots) |
| Date-dependent ledger test | fixed |
| Equivalence harness | the book's `"date"` field is normalised |

- This checkout is sparse (no `data/`), which is the likely reason it
  shows 30 failures where the full checkout's baseline is 26. I did not
  run a full checkout. The 30 are in `test_spread_scanner` 9,
  `test_pmus_spring_probe_readiness` 6, `test_orderbook` 5,
  `test_l5_oos_append` 3, and seven others.
- The ledger test compared two figures reported rounded to 8 decimals
  with a relative tolerance of 1e-6; late in the reward day the
  projection is small and the rounding exceeds it. It now also allows
  the output quantum (1e-8). What it checks is unchanged.
- The best-bid streams are compared after removing timestamps and order
  ids; the harness log carries wall-clock durations and is not
  byte-comparable.

## Comparison

Identical data and limits: 21 Nov and 28 Nov two-venue tapes, 9.5 h in
total, NBA/NHL/CFB/CBB, queue-position
fills, 3 s latency, pauses on, 2 contracts, $12 per market, pair cap
0.97. Route A runs the production quoting function; Route B runs the
harness model of best-bid mode, to which the pairing admission and the
unpaired value were added. The harness's brain is the plan chooser only
(no allocation, sweep or `inventory_action`), and it has no campaign
loss stop. Intervals are 90% bootstrap over markets.

### Three slots

| Route | Fills | per h | Markets | Two-sided | Pairs | Unpaired | Settled | Pairs P&L | Residual | At -32c per unpaired | Worst market | Avg / peak committed | Turnover | Cancels per order | Requests per h |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A as run (cap $5) | 6 | 0.63 | 2 | 2 | 6 | 0 | +$0.49 [+0.30, +0.68] | +$0.49 | $0.00 | +$0.49 [+0.30, +0.68] | +$0.15 | $3.26 / $8.45 | $5.51 | 0.97 | 116 |
| A, cap $1 | 6 | 0.63 | 2 | 2 | 5 | 0 | +$0.42 [+0.15, +0.68] | +$0.41 | $0.00 | +$0.41 [+0.15, +0.68] | +$0.07 | $1.91 / $6.37 | $4.58 | 0.97 | 115 |
| **B, brain off or observing** | 35 | 3.69 | 7 | 7 | 26 | 3 | +$3.22 [+1.94, +4.93] | +$1.81 | +$1.41 | **+$0.85 [-0.48, +2.05]** | +$0.18 | $4.92 / $19.02 | $25.78 | 0.94 | 115 |
| B, one tick behind | 15 | 1.58 | 6 | 5 | 10 | 3 | +$2.69 [+0.82, +5.67] | +$0.99 | +$1.70 | +$0.03 [-0.87, +0.89] | +$0.05 | $3.27 / $7.97 | $10.30 | 0.95 | 82 |
| B without the pairing admission | 26 | 2.74 | 7 | 5 | 15 | 11 | +$0.89 [-2.33, +4.40] | +$1.12 | -$0.23 | -$2.40 [-4.71, -0.22] | -$0.94 | $3.02 / $16.92 | $18.11 | 0.95 | 104 |
| B + acting brain, fair model, priors | 32 | 3.38 | 7 | 5 | 20 | 9 | +$1.26 [-2.21, +4.30] | +$1.65 | -$0.39 | -$1.23 [-3.87, +1.38] | -$0.94 | $3.89 / $19.02 | $21.74 | 0.94 | 107 |
| **B + acting brain, measured -0.32, priors** | 35 | 3.69 | 7 | 7 | 26 | 3 | +$3.22 [+1.94, +4.93] | +$1.81 | +$1.41 | +$0.85 [-0.48, +2.05] | +$0.18 | $4.92 / $19.02 | $25.78 | 0.94 | 115 |
| B + acting brain, measured, learned state | 35 | 3.69 | 7 | 7 | 26 | 3 | same | same | same | same | same | same | same | 0.94 | 115 |
| B + acting brain, measured, levels 0-3 | 8 | 0.84 | 4 | 2 | 4 | 2 | +$0.65 [+0.54, +0.74] | +$0.29 | +$0.36 | -$0.35 [-1.28, +0.51] | +$0.11 | $2.47 / $7.76 | $5.35 | 0.96 | 87 |
| Configuration D as run | 5 | 0.53 | 2 | 1 | 2 | 6 | +$1.19 [+0.64, +1.74] | -$0.02 | +$1.21 | -$1.94 [-2.59, -1.28] | +$0.32 | $5.77 / $13.26 | $6.81 | 0.96 | 127 |

### No slot limit (more markets, same tapes)

| Route | Fills | Markets | Two-sided | Pairs | Unpaired | Settled | Pairs P&L | At -32c per unpaired | Worst market |
|---|---|---|---|---|---|---|---|---|---|
| A as run | 14 | 8 | 6 | 12 | 4 | +$1.59 [+0.85, +2.40] | +$0.65 | -$0.63 [-2.18, +0.84] | +$0.06 |
| A, cap $1 | 17 | 10 | 7 | 12 | 3 | +$0.35 [-1.42, +1.52] | +$0.68 | -$0.28 [-1.27, +0.66] | -$0.80 |
| B, brain off or observing | 40 | 16 | 10 | 27 | 11 | +$2.67 [-0.30, +5.29] | +$2.60 | -$0.92 [-3.49, +1.47] | -$0.83 |
| B, one tick behind | 40 | 17 | 10 | 23 | 10 | +$6.14 [+3.30, +9.62] | +$2.28 | -$0.92 [-2.96, +1.13] | +$0.04 |
| B without the pairing admission | 26 | 17 | 3 | 8 | 25 | +$1.85 [-3.39, +7.20] | +$0.84 | -$7.16 [-9.15, -4.90] | -$1.00 |
| B + acting brain, fair model | 37 | 16 | 9 | 22 | 14 | +$2.05 [-1.49, +5.60] | +$2.08 | -$2.40 [-4.88, +0.10] | -$0.86 |
| B + acting brain, measured -0.32 (priors or learned) | 40 | 16 | 10 | 27 | 11 | +$2.67 [-0.30, +5.29] | +$2.60 | -$0.92 [-3.49, +1.47] | -$0.83 |
| Configuration D as run | 26 | 14 | 0 | 0 | 49 | +$3.37 [-6.09, +13.01] | $0.00 | -$15.68 [-19.20, -12.16] | -$2.40 |

### Differences, with intervals

| Difference | Three slots, settled | Three slots, at -32c | No slot limit, at -32c |
|---|---|---|---|
| B minus A (cap $1) | +$2.81 [+1.21, +4.74] | +$0.44 [-0.77, +1.68] | -$0.64 [-3.05, +1.72] |
| B minus A as run | +$2.73 [+1.06, +4.71] | +$0.36 [-0.87, +1.64] | |
| Pairing admission (B minus B without it) | +$2.33 [-1.22, +5.49] | **+$3.26 [+0.08, +6.05]** | **+$6.24 [+4.74, +7.72]** |
| **Brain, measured value, minus B** | **$0.00, no market differs** | $0.00 | $0.00 |
| Brain, fair model, minus B | -$1.96 [-4.27, +0.22] | -$2.08 [-4.48, +0.22] | -$1.47 [-3.95, +0.90] |
| Brain with levels 0-3 minus B | -$2.58 [-4.84, -0.58] | -$1.21 [-2.62, +0.30] | |
| One tick behind minus touch | -$0.53 [-3.33, +2.40] | -$0.82 [-2.09, +0.44] | +$0.01 [-2.80, +2.66] |
| B minus Configuration D | +$2.03 [-0.41, +4.47] | **+$2.79 [+0.41, +5.63]** | |

### Where the brain differed, and the outcomes

- **Measured value (-0.32), priors or learned state:** no decision
  differed in any market. The learned state is the same as the priors
  here: the era-weighted table has one sport (CFB, 10 fills, weight 0),
  whose estimate equals the prior.
- **Fair model:** it dropped the pairing candidate 751 times on three
  slots (1,551 without a limit). Four markets differ on three slots:
  `cfb-duke-wake` -$1.15, `cfb-flatl-ecar` -$1.04, `cfb-yale-harv`
  -$0.01, `cfb-grmbst-south` +$0.23. Two-sided markets fall from 7 to 5
  and unpaired contracts rise from 3 to 9.
- **Levels 0-3:** fewer and deeper fills (8 against 35), 11 markets
  differ, 8 of them worse.

### Reward qualification

- Qualifying time in the harness (resting within 3c of the venue mid):
  Route B 5.7 contract-hours on three slots, one tick behind 23.7,
  Configuration D 69.5; Route A's model does not record it.
- THEORETICAL reward in these programmes at 2 a side is $0.000-0.017 an
  hour (NBA, NFL, NHL; first document). With calibration 0 the PAYABLE
  figure is $0 under every minimum scope, for every route.

### Today's production tape and the real fills

- Real fills replayed under the $1 cap (22-27 Nov and 30 Nov): -$20.72
  becomes -$7.77 [-13.8, -1.2]; Configuration D alone -$7.15 becomes
  -$3.06 [-6.7, +1.3].
- Pairing admission on today's logged path: 4-5 completions, +$0.92 to
  +$1.84 on D as run; with one clip per completion +$1.02 to +$1.50. The
  two together put D at roughly -$2.1 to -$1.6, not additive with
  certainty because the two replays are separate.
- Route A cannot be reconstructed on today's tape: the day's fills were
  tennis, table tennis and soccer, and no book tape of the US team
  markets exists.

## Reading the result

- The pairing admission is the one element whose effect is established
  under the measured residual valuation (+$3.26 [+0.08, +6.05] on three
  slots, +$6.24 [+4.74, +7.72] without a limit).
- Touch against one tick behind is undecided. On three slots the touch
  has more than twice the fills and pairs; without a slot limit the two
  are equal at -32c. Touch stays the default and
  `PMUS_BEST_BID_LEVELS=1` the alternative.
- Route B's replay residual (+$1.41) should not be counted. On pairs
  alone Route B earns +$1.81 on 26 pairs (7c a pair) and Route A +$0.49
  on 6 (8c a pair): the same margin per pair, at a higher rate.
- Everything here is 7 to 17 markets on two days of team-sport tapes.
