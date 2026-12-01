# One acquisition strategy against Configuration D (1 Dec 2026)

Analysis only. No code, setting or deployment changed; production stays
locked. Follows `ACQUISITION_REWARD_ECONOMICS_20261130.md`. Labels:
**PAID** / **PENDING** = venue reward rows; **THEORETICAL** = repo scoring
of public books; **SIMULATED** = modelled fills on tape; **settled** /
**realized** = venue final price or pair cash. Intervals are 90% bootstrap
over markets.

Configuration D, final: 21 fills, 37.7 contracts, **realized -$7.15**
(10 one-sided markets, 2 won; 1 pair +$0.14), rewards PAID $0.

## Verdict

**The existing engine can do materially better than D with settings
only: pair-first, one clip unpaired, touch only, on deep-book US team
sports.** That is close to zero, not materially positive: about +$0.3 a
day [-$0.9, +$0.7] against D's -$7.15 in four hours. No reward programme
adds more than cents to it. In best-bid mode it needs one small
default-off change (see the correction below).

It merits a small bounded validation (stop $3) only as a check that the
loss mechanism is removed, not as a profit source.

## Correction after the offline check (1 Dec, later)

The offline check below changes two statements of the first version.

- **Best-bid mode has no completion logic.** It judges every bid as new
  exposure, so the residual cap alone does not give "one clip unpaired,
  opposite side still quoted": it stops the additions, and the opposite
  side stays refused. The settings list is corrected accordingly.
- **A small default-off change supplies it:** `PMUS_BEST_BID_PAIR_ADMIT`
  (commit on `dev/l5-brain-integrated`), described below. This is a
  diagnostic comparison, not a return to forced pairing: the bid is
  admitted only when it pairs held inventory inside the pair cap, it is
  never repriced toward a fill, and nothing is added to make a pair.

## Offline check: what each configuration really does

### 1. Replay on the 21 Nov and 28 Nov tapes

SIMULATED: `best_bid_ladder_replay` harness settings (production quoting
function for B; the harness model of best-bid mode for the others),
queue-position fills, 3 s latency, pauses on, NBA/NHL/CFB/CBB, 13.3 h of
tape, settled at recorded settlement. Fills are few; read the behaviour
columns, not the P&L.

Three slots:

| Configuration | Fills | Contracts | Markets | Two-sided | Pairs | Unpaired | Unpaired per pair | Settled | of which pairs | Cancels per order | Requests per hour | Median s to opposite fill |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| B earlier controller as run (RN1 trading-first, cap $5) | 3 | 6 | 2 | 1 | 2 | 2 | 1.00 | -$1.44 | +$0.15 | 0.95 | 115 | 90 |
| B with cap $1 | 4 | 6 | 2 | 2 | 3 | 0 | 0.00 | +$0.17 | +$0.17 | 0.97 | 125 | 90 |
| A best-bid touch, cap $5 | 34 | 65 | 7 | 5 | 21 | 23 | 1.10 | +$4.35 | +$1.37 | 0.94 | 122 | 423 |
| A with cap $1 (proposed first) | 26 | 41 | 7 | 5 | 15 | 11 | 0.73 | +$0.89 | +$1.12 | 0.95 | 104 | 754 |
| **A with cap $1 and pair admit** | 35 | 55 | 7 | **7** | 26 | 3 | **0.12** | +$3.22 | +$1.81 | 0.94 | 115 | 453 |
| C Configuration D as run (ladder 0-3, cap $5) | 5 | 10 | 2 | 1 | 2 | 6 | 3.00 | +$1.19 | -$0.02 | 0.96 | 127 | 1,634 |
| D' = D with pair admit | 7 | 14 | 2 | 1 | 4 | 6 | 1.50 | +$1.30 | +$0.04 | 0.96 | 125 | 1,391 |
| D with cap $1 and pair admit | 8 | 10 | 4 | 2 | 4 | 2 | 0.50 | +$0.65 | +$0.29 | 0.96 | 87 | 1,269 |

No slot limit (more markets, same tapes):

| Configuration | Fills | Markets | Two-sided | Pairs | Unpaired | Unpaired per pair | Settled | of which pairs |
|---|---|---|---|---|---|---|---|---|
| B as run | 15 | 7 | 6 (86%) | 14 | 2 | 0.14 | +$1.34 | +$0.79 |
| B with cap $1 | 19 | 10 | 8 (80%) | 12 | 5 | 0.42 | -$0.47 | +$0.66 |
| A, cap $5 | 38 | 16 | 5 (31%) | 16 | 42 | 2.62 | +$6.65 | +$1.00 |
| A, cap $1 | 26 | 17 | 3 (18%) | 8 | 25 | 3.12 | +$1.84 | +$0.84 |
| **A, cap $1, pair admit** | 40 | 16 | 10 (62%) | 27 | 11 | 0.41 | +$2.67 | +$2.60 |
| C = D as run | 26 | 14 | 0 (0%) | 0 | 49 | none paired | +$3.37 | $0.00 |
| D' | 34 | 13 | 7 (54%) | 15 | 34 | 2.27 | +$3.67 | +$1.38 |
| D, cap $1, pair admit | 23 | 15 | 7 (47%) | 11 | 13 | 1.18 | +$2.67 | +$1.38 |

What the runs show:

- **Does it quote both sides?** B does: its fills carry the `complete`
  role and the opposite side fills a median 63-90 s after the first on
  three slots. Best-bid mode (A, C) never emits a completion; every fill
  is `open` or `extend`, and D paired nothing in 14 markets.
- **Does it stop adding after one clip?** With the $1 cap, yes: the
  largest unpaired position falls from 6 contracts to 2-3 (the cap is in
  dollars, so 3 fit under 0.33). B as run already stops at 2.
- **Opposite side after a fill.** In best-bid mode the refusals are the
  fair-value guard and missing fair (150,620 and 22,914 side-decisions on
  21 Nov against 272 pair-cap refusals), the same reasons as for a flat
  market. With pair admit the two-sided share rises from 18% to 62%
  (A, cap $1) and from 0% to 54% (D).
- **Which settings express "one clip unpaired, opposite side still
  quoted"?** Either the RN1 path as it ran in the CFB campaigns
  (`PMUS_BEST_BID_MODE=0`, `PMUS_RN1_TRADING_FIRST=1`,
  `PMUS_RN1_TF_EDGE_USD=0.02`, `PMUS_RN1_TF_WEAKEN_USD=0.02`,
  `PMUS_RN1_TF_HEDGE_GIVE_USD=0.01`, `PMUS_RN1_TF_PREGAME_KALSHI_FAIR=1`),
  which fills about one tenth as often; or best-bid touch with
  `PMUS_RN1_RESIDUAL_CAP_USD=1.00` **and** `PMUS_BEST_BID_PAIR_ADMIT=1`.
  The residual cap alone does not.
- The residual P&L in these replays is positive for every best-bid
  variant; real one-sided residuals lost 32c a contract. The replay's
  residual figures are not evidence for holding unpaired inventory.
- The $1 cap does not help B in replay (-$0.47 against +$1.34, no slot
  limit): above 0.50 it cuts clips to one contract and leaves odd lots.
  For B the cap as run is the better setting.

Real engine, ladder stress harness (`flags_on_runtime.py`,
`AB_STRESS_LADDER=1`): the pair-admit flag on, alone and with the $1 cap,
ran with no cap breach (92 and 116 fills). The only error kind is the
harness's own injected submission failure, present with the flag off as
well, and the only failed checks are its scenario-coverage checks, which
also fail with the flag off. That world admits both sides on fair, so it
tests safety, not the refusal.

Today's production tape: the opposite-side trace below.

### 2. The opposite-side refusals in Configuration D

Production decisions 16:30-20:24Z, 1,798 best-bid decisions. With
unpaired inventory there were **892 decisions; the opposite side was
quoted in 12 (1.3%)**.

| Reason the lighter side was refused | Decisions | Markets | Pair cost at the touch, median | Within 0.97 at the touch |
|---|---|---|---|---|
| Fair-value guard (`intl_says_not_cheap`) | 575 | 8 | 1.000 | 35% |
| Jump pause | 99 | 6 | 1.050 | 26% |
| No slot (`max_markets`) | 65 | 7 | 0.993 | 37% |
| Volatility pause | 42 | 5 | 1.140 | 24% |
| No fair | 41 | 7 | 0.994 | 37% |
| Account risk | 19 | 10 | 0.994 | 32% |
| Pair cap | 18 | 3 | 1.085 | 0% |
| Late cutoff, meter, other | 21 | | | |

(The 1,056 figure in the earlier text counted both sides of ATP markets
with and without inventory; across ATP and WTA it is 1,325.)

- Of the 616 guard and no-fair refusals, **122 (20%) in 5 markets** had
  an opposite bid at the touch inside the pair cap and the price band,
  locking a median 4c a pair. The rest had no pair inside the cap: the
  held side had fallen and not come back.
- **What the controller evaluated:** the opposite bid as a new position,
  `fair - price - 0.01 >= 0.01`, with the guard applied to the whole
  side at the touch price.
- **What the marginal value is:** completing locks `1 - (p + q)` and
  removes the residual. Completing minus holding equals
  `(1 - q) - E[held side pays]`. If the fair is unbiased for the held
  contract, that is exactly the standalone edge of the opposite bid, so
  on its own model the controller was consistent. The model is wrong for
  held inventory: an unpaired contract settled at -32c on average in our
  record, not at fair minus cost. At that measured value, completing
  inside the cap (+4c locked) beats holding by about 36c a contract.
- **The brain.** COMPLETE / HOLD / ADD exists, but the engine's side
  check runs first: when `safety[side]` is set the side is skipped before
  any level or brain decision, and each level must still pass the fair
  inequality. With `PMUS_L5_BRAIN_ACT` the brain would not have placed
  these completions. Its pairing bid exists only for a market left to
  settle and is explicitly subject to the same checks.
- **The RN1 path already has the exemption** ("a profitable completion
  locks its pair whatever fair says, so it is exempt"). Best-bid mode
  did not carry it over.

SIMULATED effect on today's result (the opposite bid at the touch,
filled only if the later logged book shows the lighter side's ask at or
through it; outcome from settlement):

| | Completions | Change | Configuration D result |
|---|---|---|---|
| As run | | | -$7.15 |
| Pair admit, fill at the price | 5 | +$1.84 | -$5.31 |
| Pair admit, fill only through the price | 4 | +$0.92 | -$6.23 |
| Pair admit, one clip per completion | 4-5 | +$1.02 to +$1.50 | -$6.13 to -$5.65 |

Four completions help and one hurts (the held side won). The day's
largest loss (8 contracts, -$3.64) never had a pair inside the cap, so
this change does not reach it; the residual cap does.

### 3. The change (default off)

`PMUS_BEST_BID_PAIR_ADMIT=1`, in `Engine._rn1_best_bid` and
`_rn1_best_bid_ladder`:

- **Condition.** The side holds fewer contracts than the other by at
  least one whole contract, and the bid at the touch plus the held
  side's average cost is at or under `PMUS_RN1_PAIR_CAP`, inside the
  price band and not crossing.
- **What it lifts, for that one bid only:** the fair-value guard verdict,
  the missing-fair refusal and the admission inequality.
- **What it leaves:** pauses, slot and account blocks, market-type and
  depth checks, the pair-cost ceiling against resting bids, every cap,
  `final_gate`. One bid, at the touch, never larger than the unpaired
  whole contracts; a resting pairing bid larger than the unpaired
  quantity is cancelled.
- **Priority.** The pairing side is planned first, so in the same pass
  the held side's new bid is the one the pair cap refuses.
- New exposure is untouched: a flat market, the held side, and the
  opposite side once paired are judged exactly as before.
- The replay harness mirrors it as policy key `bb_pair_admit`.

Checks:

- 9 new tests (`tests/test_pmus_best_bid_pair_admit.py`).
- Flag off: `flag_off_equivalence.py` byte-identical against `33c88f338`
  in 5 configurations; the real-engine stress harness gives identical
  order, fill, quote and cancel streams before and after in three modes
  (its raw log carries wall-clock times and is not byte-comparable); the
  replay rows of every flag-off configuration are unchanged.
- Sports and brain test files: 4,395 passed and the same 8 failures as
  before the change (4,386 passed).

## What drives the result

Real fills, 22-27 Nov and 30 Nov: 51 settled markets, 222.1 contracts,
-$20.72 (-9.3c per contract [-15.5, -3.8]).

- 72.8 completed pairs at an average cost of 0.946 earned **+$3.90**
  (+5.4c per pair).
- 76.6 unpaired contracts lost **-$24.62** (-32c each).
- So the result is `+5.4c x pairs - 32c x unpaired contracts`. Break-even
  needs fewer than one unpaired contract per six pairs. 22-27 Nov ran at
  0.6 unpaired per pair; D at 17.

### What raises two-sided fills (ex-ante or controllable)

| Feature | Markets | Two-sided | Settled per contract |
|---|---|---|---|
| Earlier controller (touch / 1 back, completion logic), 22-27 Nov | 41 | 73% | -7.4c [-13.7, -2.1] |
| D ladder (levels 0-3, each side gated on its own fair edge) | 10 | 10% | -19.0c [-33.9, +1.6] |
| First fill pregame | 10 | 70% | -19.0c [-33.6, -0.6] |
| First fill live | 36 | 56% | -8.6c [-15.8, -2.2] |
| First fill under 0.35 / 0.35-0.65 / over 0.65 | 11 / 33 / 7 | 55% / 67% / 43% | -4.5c / -9.9c / -13.0c |
| NBA, CFB (1-tick spread, deep book, two references) | 3 | 100% | +2.5c |
| ATP/WTA singles | 20 | 55% | -7.9c [-20.3, +2.7] |
| Doubles | 4 | 100% | -0.9c |
| UTR / table tennis / soccer | 8 / 12 / 4 | 62% / 58% / 25% | -10.9c / -18.7c / -16.9c |

- Phase and price range do not separate the outcome. The controller
  does (73% against 10%, p = 0.001), and so does the market type.
- The median time from the first fill to the first opposite fill was
  427 s (quartiles 156 s and 2,652 s): pairing is slow, so every
  same-side fill in between adds unpaired inventory.
- D refused the opposite side on fair edge 1,056 times in ATP alone and
  kept adding to the filled side. One-sided markets held up to 9
  contracts on one side.

### The controllable lever: one clip unpaired

Replay of the real fills in time order, refusing any fill that would
lift a market's unpaired cost above the cap (the rule
`PMUS_RN1_RESIDUAL_CAP_USD` already applies, with size-down-to-fit).
Later fills are kept as they happened.

| Residual cap | Contracts | Pairs | Unpaired | Settled | Per contract |
|---|---|---|---|---|---|
| $5 (as run) | 222.1 | 72.8 | 76.6 | -$20.72 [-34.0, -7.8] | -9.3c |
| $3 | 215.3 | 72.8 | 69.8 | -$17.72 | -8.2c |
| $2 | 201.4 | 70.8 | 59.9 | -$14.21 | -7.1c |
| $1.50 | 186.4 | 65.8 | 54.9 | -$10.75 | -5.8c |
| **$1.00** | 162.7 | 56.3 | 50.1 | **-$7.77 [-13.8, -1.2]** | -4.8c |
| $0.60 | 114.9 | 39.3 | 36.3 | -$6.85 | -6.0c |
| 2 contracts (quantity rule, not an existing setting) | 171.0 | 59.3 | 52.4 | -$6.10 [-13.3, +1.1] | -3.6c |

- The same-side additions are the expensive fills: the 59 contracts the
  $1 cap removes cost $12.95, 22c each.
- D under the $1 cap: -$7.15 becomes -$3.06 [-6.7, +1.3].
- The cap was chosen after seeing the fills, so the size of the gain is
  optimistic; its direction holds at every cap from $3 down to $1.
- Still negative on the whole slate at $1. By group at $1: doubles +4.0c
  (4 markets), NBA/CFB +0.2c (3; the replay shrinks their 5-contract
  clips), soccer -4.9c, UTR -5.5c, table tennis -6.7c, ATP/WTA -8.2c
  [-16.1, -0.1].

### The regime with zero or positive trading cost in our record

Deep-book US team sports, quoted pair-first:

| Source | Markets | Contracts | Pairs | Unpaired | Realized |
|---|---|---|---|---|---|
| 22-27 Nov, NBA and CFB | 3 | 36 | 18 | 0 | +$0.89 |
| 28-29 Nov, two CFB campaigns (issue #251) | 4 | 20 | 10 | 0 | +$0.37 |
| **Total** | 7 | 56 | 28 | 0 | **+$1.26 (+2.25c per contract)** |

- 7 of 7 markets two-sided; the 95% upper bound on the one-sided share
  is 35%.
- SIMULATED, same policy on the 28 Nov tape with recording gaps removed:
  -$4.45 on 20 fills (touch model) and -$3.37 on 10 (through model), so
  the tapes do not confirm a positive figure.
- These markets pay almost no reward (see below), which is why they were
  left for D's wider slate.

## Rewards: what is verified payable

PAID at small size is verified by competition (rows of $0.01 to $3.40,
15-22 Nov, day totals under $1 PAID on 15 Nov): Setka UA $6.49, CS2
$3.26, ATP $2.84, Dota 2 $2.31, Setka MD $1.94, MLB $1.89, Serie A
$1.30, Setka CZ $1.27, WTA $0.82, CFB $0.80 (11 rows, none skipped),
WTT $0.56. Doubles and UTR have one PAID row of $0.01 each.

PAID or PENDING per dollar of settled loss, where both are known
(22-27 Nov only):

| Competition | Reward | Settled | Ratio |
|---|---|---|---|
| Doubles | PENDING $1.25 | -$0.23 | 5.4, unpaid |
| Serie A | PAID $1.30 | -$2.40 | 0.54 |
| UTR | PENDING $0.14 | -$3.26 | 0.04 |
| Setka UA | PENDING $0.19 | -$5.76 | 0.03 |
| ATP | PENDING $0.01 | -$2.87 | 0.00 |

- The 15-18 Nov rows were earned by the reward-first lane (5-contract
  clips per the heartbeat's `reward_caps`); its placement and resting
  time are not recoverable in this checkout, and its settled loss by
  competition is not known.
- Crossing $1 for a programme-day: table tennis day-of needs about 10 a
  side on 3 slots all day (one-sided exposure up to $9 per market, above
  the $5 cap); ATP live needs about 1,900 a side; NHL live about 200 a
  side. Only doubles reaches it at 2 a side, on one snapshot.
- Reward per dollar of capital-hour, THEORETICAL x 0.4, at 2 a side
  ($2 capital): table tennis day-of 0.8-2.3% per hour; ATP live 0.06%;
  NBA/NHL 0.00-0.3%. Against expected loss per hour at the $1 cap,
  table tennis day-of is $0.016-0.046 of reward for $0.068 of loss.

## Execution quality: would a tighter cancel help?

Not with any existing setting, and not on the real fills.

- D's 20 fills with a fair reading: 7 (14 contracts) filled after the
  last reading already failed admission; they settled -$0.10. The 13
  that still passed settled -$6.20. A cancel on the fair would have
  removed the harmless fills.
- SIMULATED on the 28 Nov tape: fills fall from 382 at 15 s cancel
  latency to 110 at 6 s and 34 at 0 s; the loss per remaining fill is
  unchanged (-1.3c to -2.5c at the fill). Speed removes fills, it does
  not improve them. The fill rule is pessimistic.
- The engine's latency is the loop gap (up to 5 s) and the order service
  (up to 9.6 s). Guard margin, jump pause and the fair-stability window
  change what is admitted, not how fast a cancel lands. A wider margin
  refuses the opposite side more often, which is what made D one-sided.

## Market allocation under measured inputs

- The brain's fill prior is 0.1 per contract-hour and its adverse cost
  1c. Measured: live 3.05 fills and -8.6c; pregame 0.255 and -19c (-5.5c
  at the $1 cap).
- With measured inputs a live market holding 4 contracts costs about
  $1.05 an hour and a pregame one $0.19 ($0.06 at the $1 cap), against
  THEORETICAL x 0.4 reward of $0.00-0.05 an hour. Every candidate is
  negative; the order becomes pregame deep-book first, live tennis last.
- `PMUS_L5_BRAIN_FILL_PRIOR_PER_H` is one number for both phases, so it
  cannot hold both measured rates. The brain is observe-only and learns
  its own rates after its minimum sample; no change is proposed.
- Reward discovery ranks by pool share; on today's slate it would pick
  doubles, UTR and table tennis, the groups with the worst settled
  results outside doubles.

## The strategy

| | |
|---|---|
| Markets | NBA, NHL, CFB, CBB moneylines with a 1-tick spread and both references |
| Period | Live, plus pregame only once the game is inside the engine's normal window |
| Placement | Touch only, one level per side |
| Size | 2 contracts |
| Two-sided rule | Both sides quoted; pair cap 0.97; completion logic as it exists |
| Inventory | At most one clip unpaired per market (residual cap $1.00); no same-side addition until paired; a residual is held to settlement |
| When to stop | Existing late cutoff and pauses; campaign stop $3 |
| Slots | 3 |

Existing settings that express it:

- `PMUS_TWO_SIDED_RN1=1`, `PMUS_BEST_BID_MODE=1`,
  `PMUS_BEST_BID_LEVELS=0`, `PMUS_BEST_BID_PROGRESSIVE=0`,
  `PMUS_BEST_BID_MAX_QTY=2`, `PMUS_RN1_QTY=2`
- `PMUS_RN1_RESIDUAL_CAP_USD=1.00` (production runs 5). In best-bid mode
  `best_bid_qty` already counts position plus resting bids against it,
  so it also limits the side to one level.
- `PMUS_BEST_BID_PAIR_ADMIT=1` (new, default off). Without it best-bid
  mode keeps refusing the opposite side; see the offline check.
- `PMUS_RN1_PAIR_CAP=0.97` (unchanged)
- `PMUS_TWO_SIDED_STRICT_SPORTS=1`,
  `PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=nba,nhl,cfb,cbb`
- `PMUS_RN1_PILOT_LOSS_USD=3`
- Brain observe-only as now.

At $1.00 a 2-contract clip fits up to 0.50; above that the engine sizes
down to 1 contract.

**Code change: one, default off** (`PMUS_BEST_BID_PAIR_ADMIT`, above).
The first version of this document said none was needed; the offline
check showed the residual cap alone leaves the opposite side refused.

### Expected economics per day (one US evening, about 6 h)

| | Strategy | Configuration D (as run, 4 h) |
|---|---|---|
| Fills | 10-25 contracts (20 in the two CFB campaigns, with up to 8 slots) | 37.7 contracts |
| P(market ends one-sided) | 0 of 7 observed; planning value 15%; upper bound 35% | 90% (9 of 10) |
| Settled trading | +$0.3 [-$0.9, +$0.6] | -$7.15 |
| Reward, verified-paid only | $0.00-0.07 (CFB rows; NBA and NHL have none) | $0 |
| Reward, no minimum | under $0.10 THEORETICAL x 0.4 | $0.06 |
| Reward, any $1 minimum scope | $0 | $0 |
| Net | **+$0.3 [-$0.9, +$0.7]** | **-$7.15** |
| Capital in use | about $6-8 | up to $12 per market |
| Worst market | -$1.00 unpaired plus pair cost | -$3.64 |
| Worst day | -$3 (stop) | -$15 (stop) |

- Central: +2.25c per contract on 15 contracts. Lower bound: 35% of 5
  markets one-sided, each losing 32c on a 2-contract clip, pairs at the
  observed 5.4c.
- Per contract it is +2.25c against D's -19c. It trades about half as
  much as D per hour.

### Alternative considered and rejected

Table tennis day-of at the touch with the $1 cap, 3 slots, 18 h: reward
THEORETICAL x 0.4 $0.9-2.5 a day (PAID is verified for Setka), expected
settled loss $3.7 a day (216 resting contract-hours x 0.255 x 6.7c),
net about **-$1.2 to -$2.8 a day**, and $0 of reward under a $1
programme-day minimum unless size is five times larger.

## Recommendation

**Yes to a bounded validation, small and with a plain test.**

- Scope: the settings above, 3 slots, three US evenings, total stop $3.
- Confirms: at 60 filled contracts, at least 70% of filled markets
  two-sided and settled at or above -1c per contract.
- Refutes: one-sided share above 40%, or settled below -5c per contract
  at 60 contracts, or the $3 stop.
- What it cannot do: reach the target. At +2c per contract and this
  fill rate it is tens of cents a day. Its value is a non-negative base
  on which a verified reward could later be added.

If the owner prefers no live step: the best reward-bearing configuration
is still negative (-$1.2 to -$2.8 a day), and the one result that would
change that conclusion is the PENDING doubles rows being PAID.
