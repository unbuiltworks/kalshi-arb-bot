# Acquisition and reward economics: where could rewards exceed execution loss (30 Nov 2026)

Analysis only. Nothing was deployed, no setting was changed, no code was
changed. Labels are strict: **PAID** = reward rows the venue marked PAID;
**PENDING** = accrued, not credited; **THEORETICAL** = our scoring of a
public book with the repo's own functions; **SIMULATED** = modelled fills
on a recorded tape; **settled** = realized at the venue's final price.

## Verdict

**No configuration shows positive reward-adjusted expectancy at the size
we are allowed, on evidence we hold. It does not merit bounded live
validation now.**

- Every programme we can quote with a reference pays, per resting
  contract-hour, 20 to 1,000 times less than the measured cost of the
  fills that come with it.
- In our own record rewards never covered execution loss at account
  level: $15.75 against -$31.37 through 22 Nov (50%); 22-27 Nov PAID
  $1.30 + PENDING $1.60 against settled -$13.57 (21%); 30 Nov PAID $0
  (THEORETICAL $0.35) against -$8.75.
- One segment is above 1 in our record: **ATP doubles**, PENDING $1.25
  against settled -$0.23 (4 markets, 18.7 contracts). It is unpaid and
  the sample is tiny.
- One fact decides the next step and costs nothing: whether the 29
  PENDING rows ($1.92, of which doubles $1.36, dated 25-29 Nov, all
  day totals under $1) become PAID or SKIPPED.

## Data and method

- Programmes: public `/v1/events` (3,905 events, 14,289 markets) and
  `/v1/incentives` for the 1,548 non-futures markets starting between
  -8 h and +30 h at 23:10Z; 1,103 carry a programme (23 programme
  periods). Soccer programmes are from today's production ledger (no
  match was in the window).
- Books: two public snapshots (23:15Z and 23:55Z), 211 books, 184
  programme-period rows after empty books. "Live" here means the
  scheduled start has passed, which overstates live for tennis.
- One reward calculation: `pmus_sports_rewards.ladder_quote_estimate` /
  `resting_qualification` (walk to target size, discount ^ ticks, sides
  are independent halves, max spread where the period carries one).
  Pool rate = pool / 3 h (live) or / 6 h (day-of), as the engine assumes.
- Conservative factor 0.4 (the calibration table in force). Measured
  actual / THEORETICAL on matched rows, all PENDING: doubles 1.94
  (6 rows), Setka UA 0.33, Setka CZ 0.40, WTA doubles 0.76.
- Execution: production fills. 22-27 Nov, 134 fills, 41 settled markets;
  30 Nov, 20 fills, 9 settled markets; heartbeat resting contract-hours.
  Intervals are 90% bootstrap over markets.
- Lead-lag: recorded two-venue tapes of 21 Nov (58 markets) and 28 Nov
  (78 markets), tennis tape of 30 Nov 14:02-14:43Z (28 markets).
- Scratch scripts and snapshots are not committed (session scratch
  `acq/`: `fetch1-3.py`, `score.py`, `final.py`, `leadlag.py`).

## Measured execution cost

| Phase | Fills per resting contract-hour | Settled per filled contract | Cost per resting contract-hour |
|---|---|---|---|
| Live, lifetime | 3.05 (171.3 contracts / 56.2 h) | -10.0c [-16.9, -3.9], 35 markets | about 31c [12, 52] |
| Live, 30 Nov ladder | 4.86 (30 / 6.17 h) | -18.7c, 7 markets | about 91c |
| Pregame, lifetime | 0.255 (61.8 / 242.7 h) | -19.0c [-33.1, -1.2], 10 markets | about 4.8c [0.3, 8.4] |
| Pregame 30 Nov: touch | 4.34 (7 / 1.61 h) | -45c, 2 markets | not usable (n) |
| Pregame 30 Nov: 1 tick back | 0.65 (2 / 3.09 h) | | |
| Pregame 30 Nov: 2-3 ticks back | 0 (0 / 5.84 h; 95% upper bound 0.51) | | 0 to 9.7c |

All real fills pooled: 50 settled markets, 220 contracts, settled
-$22.32 = **-10.1c per contract [-16.3, -4.7]**. Today's -25c per
contract is 9 markets; two of them (8 and 6.8 contracts at about 0.45,
both lost) are 77% of the day's loss.

Where the loss is:

| Markets | n | Contracts | Settled | Per contract | Won |
|---|---|---|---|---|---|
| Ended one-sided | 19 | 59.7 | -$22.30 | -37.4c [-45.9, -25.7] | 2 |
| Both sides filled | 31 | 160.4 | -$0.02 | 0.0c [-3.8, +3.0] | 26 |

Two winners of 19 against about 9 expected for fair coin flips at these
prices (p = 0.0009). A market ends one-sided when the price runs through
our bid and does not return, so this is the mechanism of the loss, not a
rule that can be applied in advance.

## 1. Where could payable rewards exceed execution loss?

### Programmes (active, next 30 h)

THEORETICAL reward of a two-sided quote at the touch in books of the
PAYING period. `$ / h` is the mean over books; `c / ch` is cents per
resting contract-hour at 10 a side.

| Programme period | Pool | Target | Disc. | Max spread | Books / markets | $/h at 2 | at 10 | at 50 | at 200 | c/ch at 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| ATP/WTA live | $184 | 19,000 | 0.3 | none | 1 / 1 | 0.003 | 0.014 | 0.070 | 0.281 | 0.07 |
| ATP/WTA day-of | $40 | 19,000 | 0.3 | none | 10 / 5 (pre-match) | 0.009 | 0.042 | 0.193 | 0.614 | 0.21 |
| Doubles live | $70 | 4,000 | 0.3 | none | 2 / 1 | 1.57 | 4.81 | 9.58 | 14.1 | 24 |
| Doubles day-of | $10 | 6,000 | 0.3 | none | 6 / 3 (pre-match, wide) | 1.07 | 1.11 | 1.13 | 1.17 | 5.5 |
| ITF live | $52 | 7,500 | 0.5 | none | 20 / 12 | 0.31 (median 0.01) | 0.82 | 1.57 | 2.77 | 4.1 |
| ITF day-of | $12 | 7,500 | 0.35 | none | 9 / 8 | 0.18 | 0.35 | 0.68 | 1.07 | 1.7 |
| UTR live | $50 | 500 | 0.3 | 0.06 | 26 / 23 | 0.13 (median 0.03) | 0.54 | 1.74 | 4.98 | 2.7 |
| UTR day-of | $10 | 250 | 0.35 | 0.07 | 8 / 8 | 0.07 | 0.16 | 0.34 | 1.19 | 0.8 |
| Table tennis live | $17 | 4,800 | 0.5 | none | 9 / 6 | 0.11 (median 0.004) | 0.35 | 0.70 | 1.11 | 1.8 |
| Table tennis day-of | $5 | 3,200 | 0.5 | none | 17 / 11 | 0.11 | 0.28 | 0.51 | 0.68 | 1.4 |
| e-battles live | $6 | 2,000 | 0.5 | none | 16 / 16 | 0.38 | 0.62 | 0.88 | 1.18 | 3.1 |
| e-battles day-of | $2 | 2,000 | 0.5 | none | 8 / 8 | 0.11 | 0.16 | 0.20 | 0.24 | 0.8 |
| Esports live | $80 | 7,500 | 0.4 | none | 12 / 6 (pre-match) | 0.18 | 0.83 | 3.03 | 7.05 | 4.1 |
| Esports pre-game | $10 | 15,000 | 0.35 | none | 12 / 6 | 0.013 | 0.056 | 0.20 | 0.44 | 0.28 |
| NHL live | $350 | 8,000 | 0.3 | none | 12 / 6 (pre-match) | 0.017 | 0.086 | 0.43 | 1.63 | 0.43 |
| NHL day-of | $33 | 12,000 | 0.25 | none | 10 / 5 | 0.000 | 0.001 | 0.005 | 0.019 | 0.00 |
| NBA live | $30 | 75,000 | 0.3 | none | 14 / 7 (pre-match) | 0.000 | 0.001 | 0.004 | 0.018 | 0.00 |
| NFL live | $45 | 625,000 | 0.25 | none | 2 / 1 (pre-match) | 0.000 | 0.000 | 0.001 | 0.002 | 0.00 |
| EPL team win live | $1,600 | 10,000 | 0.3 | none | 4 / 2 (pre-match) | 0.073 | 0.37 | 1.83 | 7.22 | 1.8 |
| EPL draw live | $400 | 10,000 | 0.3 | none | 2 / 1 (pre-match) | 0.017 | 0.083 | 0.41 | 1.63 | 0.41 |
| EPL team win day-of | $80 | 10,000 | 0.3 | none | 4 / 2 | 0.002 | 0.009 | 0.046 | 0.18 | 0.05 |
| Darts live / day-of | $25 / $5 | 2,500 | 0.5 | none | 12 / 6 | 0 (no side reaches target) | | | | 0 |
| Serie A / La Liga live (ledger) | $640 | 8,000 | n/a | none | 4 markets today | measured share 0 except 27 s after a goal | | | | |

Rows marked pre-match are upper bounds for the live period: live books
are deeper. At target / 10 a side the best figures are EPL team win
$33.8 / h (1,000 a side, about $1,000 capital) and ATP live $2.57 / h
(1,900 a side, about $1,900 capital).

Other measurements of the same quantities:

- Today's production ledger, time-averaged: ATP live 0.14c per
  qualifying contract-hour at 2-3 ticks back (3.28 h, share 0.009%,
  competing depth 41,900); table tennis day-of 0.47c over levels 0-3
  (4.59 h, share 3.5%), about 1.0c at the touch; NHL and La Liga day-of
  0 qualifying of 6.3 resting hours (the touch alone reaches target, so
  nothing behind it scores).
- Morning tennis scan at 2 a side (4 passes): UTR live mean $0.56 / h
  (median 0.15, 22 observations, 11 markets); doubles live mean
  $3.53 / h (median 0.18, 3 observations, 1 market); ATP live $0.018 / h
  (25 observations, 11 markets).

Capital and exposure: a two-sided quote costs about $0.99 per contract
pair; one-sided worst case is the size times the higher price, so 10 a
side at 0.60 is $6 in one market, above the $5 residual cap and most of
the remaining loss room.

### Reward against cost, per resting contract-hour

| Programme | Reward THEORETICAL | x 0.4 | Measured cost | Reward / cost |
|---|---|---|---|---|
| ATP/WTA live | 0.07-0.45c | 0.03-0.18c | 31c | under 0.01 |
| NHL, NBA, NFL, soccer, EPL at feasible size | 0-1.8c | 0-0.7c | 31c | under 0.03 |
| Table tennis live | 1.8c (median 0.1c) | 0.7c | 31c | 0.02 |
| ITF live | 4.1c (median 0.3c) | 1.6c | 31c | 0.05 |
| UTR live | 2.7-14c | 1.1-5.6c | 31c | 0.04-0.18 |
| e-battles live | 3.1-9.5c | 1.2-3.8c | 31c (not measured there) | 0.04-0.12 |
| Doubles live | 24c (1 market) | 9.6c; 47c at the measured 1.94 | 31c; 3c at doubles' own -0.9c | 0.3 to 1.5; own record 5.4 |
| Table tennis day-of, touch | 1.0-2.9c | 0.4-1.1c | 4.8c | 0.08-0.24 |
| Table tennis day-of, 2 ticks back | 0.25-0.7c | 0.1-0.3c | 0 to 9.7c | not established |
| e-battles day-of, touch | 0.8-2.8c | 0.3-1.1c | not measured | not established |

Reward per contract-hour is highest at the smallest size and falls as
our share grows, while cost per filled contract does not fall. Larger
size therefore does not turn a negative row positive; it only makes the
$1 minimum reachable.

### The $1 minimum

THEORETICAL x 0.4 per market-period at 2 a side: table tennis day-of
$0.10-0.27; table tennis live $0.13; UTR live $0.15; ITF live $0.37
(median $0.01); e-battles $0.26 day-of + $0.46 live; doubles live $1.88
(1 market); ATP live $0.004.

| Scope assumed | What is payable at 2 a side |
|---|---|
| No minimum (rows of $0.01 are PAID) | all of the above |
| $1 per market and period | nothing, except doubles live on the one snapshot |
| $1 per programme, period and day (ledger default) | table tennis day-of with 3 slots all day ($0.9-2.5), doubles live; nothing else |
| $1 per account and day | the same |

Our rows do not settle the scope: 17 Nov has PAID $0.40 and SKIPPED
$0.48 on one day; 15 Nov PAID $0.72 in total.

### Has reward ever covered execution loss in our record?

Lifetime rows: 216; PAID $24.09 (122), PENDING $1.92 (29), SKIPPED $4.00
(65). PAID by competition: Setka UA $6.49, CS2 $3.26, ATP $2.84, Dota 2
$2.31, Setka MD $1.94, MLB $1.89, Serie A $1.30, Setka CZ $1.27, WTA
$0.82, CFB $0.80, WTT $0.56, others $0.61. Table tennis is 43%, esports
23%. Largest rows: $3.40 and $1.88 (table tennis, 18 Nov), $0.91 (CS2),
$0.78 and $0.52 (Serie A, 22 Nov).

22-27 Nov, production fills matched to reward rows of the same markets:

| Competition | Markets filled | Contracts | Settled | Reward rows | Reward / loss |
|---|---|---|---|---|---|
| ATP singles | 14 | 42.0 | -$2.87 | PENDING $0.01 | 0.00 |
| ATP doubles | 3 | 14.7 | -$0.23 | PENDING $1.25 | 5.4 (unpaid) |
| Serie A | 2 | 16.0 | -$2.40 | **PAID $1.30** | 0.54 |
| Setka UA | 10 | 41.7 | -$5.76 | PENDING $0.19 | 0.03 |
| UTR | 8 | 30.0 | -$3.26 | PENDING $0.14 | 0.04 |
| NBA, CFB | 3 | 36.0 | +$0.89 | none | |
| WTA doubles | 1 | 4.0 | +$0.06 | PENDING $0.01 | |
| **Total** | 41 | 184.4 | **-$13.57** | PAID $1.30, PENDING $1.60 | 0.21 |

30 Nov: Serie A (Lecce-Atalanta) THEORETICAL $0.32, earned in about 27
measured seconds after a goal when the stack sat several ticks behind
the best price; the one fill there settled -$0.50.

Not reconstructable: reward per resting contract-hour of the PAID rows.
The ledger that records resting time started on 30 Nov, and the
campaigns that earned the PAID rows left no resting record in this
checkout.

## 2. Is the best-bid ladder inferior to other eligible placements?

Yes for live periods; undecided for day-of periods.

- **Depth.** Score weight is discount ^ ticks: 0.25-0.5 per tick, so 2-3
  ticks back keeps 3-25% of the touch weight. Where the touch alone
  reaches target size (NHL, NBA, soccer day-of, often ATP) everything
  behind the touch scores zero.
- **Live.** Fills did not fall with depth: 2.6 and 4.8 per contract-hour
  at 2 and 3 ticks back against 3.05 lifetime. Today's ladder rested 97%
  of its live contract-hours at 2-3 ticks back (5.99 of 6.17), so it
  kept a few percent of the weight and took the fills that occur when
  the price runs through three ticks.
- **One-sided result.** 8 of today's 9 settled markets ended one-sided
  against 11 of 41 on 22-27 Nov (p = 0.001). The earlier controller
  quoted at the touch and one tick back and paired more often.
- **Day-of.** Fills fell from 4.34 at the touch to 0.65 one tick back
  and 0 at 2-3 back, while weight falls by half per tick at discount
  0.5. One tick back is the better ratio; the sample is 9 fills.
- **Size at one level against a ladder.** Score is linear in size x
  weight. Eight contracts at the touch score 8; the 4 x 2 ladder scores
  3.75 (discount 0.5) or 2.84 (0.3) with the same resting size.
- **One-sided against two-sided.** No current programme except UTR
  carries a max spread, so the sides are independent halves and a
  one-sided quote loses nothing on its own side. In UTR both sides must
  reach target inside the max spread or nothing scores.
- **Live against day-of.** Live pool rates are 6-40 times higher, but
  live books are deeper and live fills 12 times more frequent. Per
  expected fill, day-of pays more in every thin programme.
- **Quoting only when qualifying.** 50% of today's resting
  contract-seconds qualified (28,481 of 57,309); in NHL and La Liga
  day-of, none.

## 3. Do admission rules exclude profitable reward-adjusted opportunities?

They exclude almost all THEORETICAL reward and no demonstrated profit.

Snapshot, books in a paying period, 2 a side at the touch: 126 books,
$24.70 / h in total.

| Rule | Share of the THEORETICAL reward it removes | What it protects against (settled, real) |
|---|---|---|
| Select band 0.20-0.80 | 58% (41 books) | fills under 0.35: -16.8c [-30.2, +2.9], 12 markets |
| Fair-value reference required | 68% (86 books: UTR, doubles, table tennis, e-battles, darts) | table tennis -18.7c [-32.2, -2.5], 12 markets; UTR -10.9c [-30.0, +1.4], 8; doubles -0.9c [-2.9, +2.5], 4 |
| Max spread 6 ticks | 10% (17 books) | wide books are mostly empty or stale pre-match books |
| All three together | 95% (21 books pass, $0.055 / h each) | |
| 2-contract cap | 10 a side earns 2.4-5 times more | cost grows at least in proportion; the sign does not change |
| 3 slots | binds only if a market's net is positive | |
| Pair cap 0.97, residual cap $5 | none | markets that paired settled at 0.0c; one-sided ones at -37c |

- The reference does not show a better settled result where we have it:
  ATP/WTA singles with a reference -10.6c [-20.6, -1.2] (19 markets)
  against UTR without one -10.9c.
- Removing the fair requirement is still not supported. Outside doubles
  the reward it would admit is 1-6c per contract-hour against 31c of
  live cost. Lifting it costs about -11c to -19c per filled contract and
  buys at most a few cents of unverified reward per contract-hour.
- The brain's configured priors (0.1 fills per contract-hour, 1c
  adverse) are about 30 times below the measured live fill rate and 10
  times below the measured loss per contract. Its scores were already
  negative for every candidate today (-$0.065 to -$0.077 / h); with
  measured inputs they would be about -$1 / h for a live market.

## 4. Market-allocation counterfactual

What can be said from settled results:

| Group | Markets | Contracts | Settled per contract |
|---|---|---|---|
| NBA, CFB (deep book, two references) | 3 | 36.0 | +2.5c [+1.7, +3.0] |
| ATP doubles, WTA doubles | 4 | 18.7 | -0.9c [-2.9, +2.5] |
| ATP/WTA singles | 19 | 64.0 | -10.6c [-20.6, -1.2] |
| UTR | 8 | 30.0 | -10.9c [-30.0, +1.4] |
| Soccer three-way | 4 | 22.0 | -16.9c [-53.0, -1.6] |
| Table tennis | 12 | 49.4 | -18.7c [-32.2, -2.5] |

- Differences between groups are not established: 3 or 4 markets in the
  two best groups.
- The split that carries the whole result is within the market: whether
  it ends one-sided (-$22.30) or with both sides filled (-$0.02). No
  market feature known in advance predicts that, and today's
  inventory-selection study found none by side or price range.
- Reward does not separate markets either at our size: today's ledger
  total is THEORETICAL $0.35, of which $0.32 is one soccer market's 27
  seconds.
- Today's alternatives: 42 markets were selected and 23 more appeared
  in the ranking lists (table tennis 16, ATP 11, Serie A 5, NBA 4,
  WTA 3, NHL 3, La Liga 3). Holding NBA or NHL instead would have
  earned THEORETICAL reward of about 0 and, pregame, no fills (0 fills
  in 3.4 resting contract-hours today).

Not reconstructable: fills in markets we did not hold (no tape of their
books), their reward share over time, and queue position. A settlement
price alone gives no result for a two-sided maker, because the two sides
net to zero at the mid and the outcome depends on which side filled.

## 5. Does the fair-value reference predict anything?

It predicts the next 5-30 seconds of the venue mid and nothing at
settlement. A resting bid cannot collect it.

| Tape | Markets | Share of frames with gap of 1c or more | Gap closed by the venue after 5 s / 15 s / 30 s | Venue move after a gap of 1.5c or more: 5 s / 15 s / 30 s | Reference moves toward venue |
|---|---|---|---|---|---|
| 21 Nov | 58 | 18% | 25% / 59% / 76% | +1.10c / +2.56c / +3.45c | 0.3% / 1.3% / 2.5% |
| 28 Nov | 78 | 24% | 30% / 70% / 91% | +0.99c / +2.36c / +3.25c | 0.8% / 2.1% / 2.5% |
| 30 Nov tennis | 28 | 40% | 28% / 74% / 82% | +1.14c / +3.03c / +3.55c | none |

- The international book leads by about 10 seconds (half of a gap is
  closed in 10-12 s); the lead is one-directional. Intervals exclude 0
  on all three tapes.
- At settlement the reference adds nothing to the venue mid. Brier
  score, reference minus venue mid: +0.0013 [-0.0004, +0.0033] on
  21 Nov, -0.0001 [-0.0009, +0.0007] on 28 Nov. Calibration by price
  range shows no consistent bias (58 and 78 markets); the tennis tape
  has 10 settled markets and is not usable for this.
- Real fills, 30 Nov (21): bought 2.5c under the venue mid and 3.2c
  under the reference as last read 4 s earlier; marked against the
  venue mid -0.07c after 5 s, -1.2c after 120 s, -3.3c after 300 s.
  Lifetime (197 fills): -0.41c, -0.36c, -0.57c, -1.09c at 5, 30, 120
  and 300 s.
- SIMULATED on the three tapes, bids admitted with 2c of edge to the
  reference, cancel latency 0, 6 and 15 s: edge at placement +3 to +5c,
  reference minus price at the fill -1.3c to -5c at every level and
  latency. The fill rule (the ask falls to our price) is pessimistic by
  construction, so the real fills above are the better evidence.
- Why: a resting bid fills when the venue price falls to it, which is
  when the reference has already fallen. The same lead that makes the
  bid look cheap at placement selects the fills against us. The engine's
  loop gap is up to 5 s and the order service up to 9.6 s, about the
  half-life of the gap.

## Synthesis

### What the evidence supports

1. Do not rest live ladder levels 2-3 ticks behind the best bid. They
   keep 3-25% of the score weight, or none, and their fill rate is not
   lower. `PMUS_BEST_BID_LEVELS` expresses this; it reduces loss, it
   does not create a positive expectancy.
2. No reward programme pays for live quoting with a reference at any
   size we can hold.
3. The reference is short-horizon information. It is useful for
   cancelling, not for passive entry.

### The closest candidate, and why it is not ready

Doubles live, 2 a side at the touch, one market at a time, inventory
held to settlement under the existing caps. It is expressible with
existing settings (`PMUS_RN1_REWARD_LED_LEAGUES`, `_QTY`, `_MARKETS`,
`_FAIR`), but it needs the fair requirement lifted for that lane, which
the record does not justify yet.

Per day, from our own 25-27 Nov record (8 markets quoted, 3 days):

| | Per day |
|---|---|
| Reward if the PENDING rows are PAID | about $0.45 |
| Reward under a $1 per programme-day or per account-day minimum | $0 (every day total was under $1) |
| Expected fills | about 5 contracts |
| Settled loss at doubles' own -0.9c / pooled -10.1c / today's -25c | -$0.05 / -$0.50 / -$1.25 |
| Net | +$0.40 at best; -$0.05 to -$1.25 if unpaid |
| Capital | under $4 |
| Worst case | $1.84 per market one-sided at 0.92; about $9 over 5 markets |

Even the best case is cents per day against a $480 per day target and
$8 of remaining loss room.

One other programme is positive on paper only: **e-battles day-of**,
2 a side at the touch, cancelled at the start. THEORETICAL share 8-47%
of a $2 pool (8 books), pre-match traded volume median 0 contracts. It
has no reference, falls under the esports rule, has no PAID row and no
fill of ours, and its pool pacing is unknown. It is listed as a fact
about competing depth, not as a proposal.

### Recommendation

**Not for live validation.** Keep the submission lock as it is.

The single fact that would change this: the PENDING rows resolving.

- PAID: sub-$1 day totals are payable and doubles calibrates near 1.9.
  A doubles-only bounded validation then has a defined expected value
  (about +$0.4 per day) and a worst case inside the loss room; it
  becomes a question for the owner because it needs the fair requirement
  lifted for one lane.
- SKIPPED: a $1 minimum applies at programme-day or account-day scope,
  nothing at 2 a side is payable, and reward-led acquisition at this
  size is closed.

Larger permitted size would not change the answer by itself: reward per
contract-hour falls with size while the cost per filled contract does
not.
