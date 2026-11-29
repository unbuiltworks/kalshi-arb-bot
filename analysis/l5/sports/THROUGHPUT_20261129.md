# PMUS sports trading-first: why so few fills, and what raises profitable throughput (29 Nov 2026)

**Labels.** Everything below is **OFFLINE / THEORETICAL / PRE-REWARD**:
recorded two-venue books (PMUS top of book + international Polymarket
book), modelled maker fills (`touch` = optimistic and queue-blind, `through`
= the level must trade through), 3 s order latency, maker fee 0, rewards not
modelled, settlement from the public PMUS market record. Nothing here is
realized. Live figures quoted for context (campaigns 87 and 89) come from the
parent session's production logs, not from this study.

**Data.** In-sample (IS): 21 Nov tape, 65 closed games (53 CFB, 8 NHL, 4 NBA),
`analysis/l5/sports_wallets/cross_venue_20261121_*.jsonl.gz`. Out-of-sample
(OOS): 28 Nov 13:28-22:55Z tape, 84 closed games in scope (44 CFB, 40 CBB; the
one AHL game is excluded by strict scope), slimmed copy committed at
`analysis/l5/sports_wallets/cross_venue_20261128_1328_2255_slim.jsonl.gz`,
outcomes in `analysis/l5/sports/directional/market_meta_20261128.json`. The
OOS tape has **no NBA/NHL**. The tapes carry no Pinnacle pre-game fair: the
independent fair is the international mid everywhere.

**Live policy as modelled** (release 010af772; `analysis/l5/sports/throughput/common.py`):
trading-first, conservative fair = settled international band (10 s, range
<= 1c; YES judged on the band low, NO on the band high), opening/extension
only if `fair_c - px >= 2c`, 2c falling-fair (weaken) filter over 300 s,
completion repriced to `fair + 1c` (never above the 0.97 pair cap), maker
only, 2-contract clip, 1 ladder level, production jump/vol pauses, $12 per
market, $60 campaign, **2 market slots** (a slot is held while a market has
inventory or a resting bid; a flat idle market releases after 120 s; a game
that ends frees its slot). Reactive one-tick pulls, the request budget, queue
position and Pinnacle are NOT modelled.

Scripts: `analysis/l5/sports/throughput/{common,decompose,levers,sports_edge}.py`;
outputs `analysis/l5/sports/throughput/*_20261129.txt` and `*_result.json`.
Harness extensions (all default off; existing results reproduce exactly,
e.g. the 21 Nov "edge 2c, hedge give 1c" row is still +2.74 / 23 fills):
`tf_conservative`, `price_mode` (join / anchor / join_anchor), `size_edge`,
`ladder_edge_min`, `pause_side`, sim `max_markets`, `campaign_usd`,
`release_balanced`, `flat_rotate_s`, `decompose`.

## 1. Where opportunity is lost (live policy, 2 slots)

Time-weighted (frame gaps capped at 5 s). "Side-h" = side-hours.

| | IS 21 Nov | OOS 28 Nov |
|---|---|---|
| market-hours open | 126.5 | 199.2 |
| with a fresh international fair | 100% | 100% |
| with a VALID (settled) conservative fair | 93% | 87% |
| market time paused by jump/vol (of valid) | 9% | 18% |
| side-h quoted by the core (pre-filter) | 171.7 | 230.8 |
| side-h where that quote passes the 2c edge | 56.6 (33%) | 74.4 (32%) |
| ... of which suppressed by a pause | 15% | 22% |
| ... of which the market had **no slot** | **87%** | **89%** |
| side-h an opening bid actually rested | 7.2 | 7.0 |
| opening/extension orders | 23 | 267 |
| orders that ever filled | 0 (0%) | 1 (0.4%) |
| median order life | 51 s | 15 s |
| fills inside the cancel latency (stale) | 0 | 1 of 1 |

The same policy with every market allowed to quote (the opportunity
universe, NOT a proposal): IS 1,562 orders -> 2 fills; OOS 2,901 orders ->
24 fills (7 of them inside the cancel latency), settled -0.37 (touch) /
-0.40 (through), matched +1.13, residual -1.50.

Where a bid AT `floor(conservative fair - 2c)` would sit vs the PMUS touch
(share of side-time with a valid fair):

| | crosses ask | inside spread | at touch | <=1c behind | 1-2c behind | 2-3c behind | >3c behind |
|---|---|---|---|---|---|---|---|
| IS all | 1.0% | 3.4% | 1.1% | 16.2% | 59.3% | 17.2% | 1.9% |
| OOS all | 1.0% | 1.1% | 1.7% | 14.8% | 66.1% | 13.2% | 2.1% |
| OOS CFB | 1.0% | 1.4% | 1.2% | 8.8% | 71.0% | 14.2% | 2.3% |
| OOS CBB | 0.9% | 0.8% | 2.3% | 22.1% | 59.9% | 12.0% | 1.9% |
| IS NBA | 0% | 0% | 0.3% | 23.1% | 54.6% | 21.9% | 0.2% |
| IS NHL | 0% | 0% | 0% | 29.6% | 40.4% | 29.8% | 0.1% |

Per sport (unlimited slots): CFB has almost all fills (IS 1/1,524 orders; OOS
9/1,764); CBB 2/1,084 (OOS); NHL 0/30 and NBA 0/7 (IS) although NHL passes the
edge on 59% and NBA on 46% of valid market-time (CFB 43%, CBB 37%).

**Reading.**
1. The fair is almost always there; the edge is not the main filter (about a
   third of quoted side-time passes it).
2. **Slot capture is the largest single loss**: ~88% of edge-passing
   side-time belongs to markets that cannot get one of the two slots,
   because the slot is held by a market whose 1-2c-behind bid rests for
   hours and never fills (IS: 7.3 resting hours of never-filled orders,
   0 fills).
3. When a bid passes, the 2c-under-conservative-fair price is 1-2c behind
   the touch two-thirds of the time and at/inside the touch only 3-6% of the
   time. The edge test therefore admits only bids that need the PMUS price
   to fall 1-2c onto them -- the adverse move -- so fills are rare and those
   that happen are frequently stale (7 of 24 unlimited OOS fills landed
   inside the cancel latency).
4. Pauses suppress 15-22% of edge-passing time.
5. NBA/NHL are fill-starved, not edge-starved: deep books never come down to
   a bid 2c under fair (see 2e).

## 2. Levers (THEORETICAL, pre-reward)

Paired = sum over markets traded by either policy of (lever - baseline)
settled P&L, +/- SE, n markets. Full tables: `LEVERS_2SLOT_20261129.txt`,
`LEVERS_UNLIMITED_20261129.txt`, `LEVERS_COMBOS_20261129.txt`.

### 2a. With the deployed 2-slot limit

IS has **zero fills for every 2-slot lever** (both fill models): the two
slots are captured by never-filling markets, so IS gives no evidence either
way at 2 slots. OOS baseline: 1 fill, -1.59 (a single losing residual).

| lever (2 slots) | OOS touch: P&L / fills / orders / paired | OOS through: P&L / fills / paired | worst mkt (touch) | peak unpaired (touch) |
|---|---|---|---|---|
| L0 live | -1.59 / 1 / 267 / - | -1.59 / 1 / - | -1.59 | 1.59 |
| a1 join touch when edge holds | -2.20 / 2 / 213 / -0.61+/-0.61 | -1.59 / 1 / 0.00 | -1.59 | 2.20 |
| a2 anchor at fair-2c | -2.88 / 5 / 373 / -1.29+/-2.73 | -2.01 / 4 / -0.42+/-2.70 | -1.68 | 2.96 |
| a3 min(touch, fair-2c) | -2.88 / 5 / 364 / -1.29+/-2.73 | -2.01 / 4 / -0.42+/-2.70 | -1.68 | 2.96 |
| b1 pause-depth (existing RN1_PAUSE_DEPTH) | +0.20 / 5 / 760 / +1.80+/-1.39 | 0.00 / 0 / +1.59 | +0.20 | 1.34 |
| b2 pull only the threatened side | +0.18 / 4 / 426 / +1.77+/-1.50 | +0.26 / 4 / +1.85+/-1.46 | +0.06 | 1.30 |
| b3 threatened side to pause-depth | +0.33 / 7 / 606 / +1.92+/-1.43 | +0.19 / 4 / +1.78+/-1.50 | +0.12 | 1.34 |
| b4 shorter pauses (5 s / 20 s) | +0.06 / 2 / 281 / +1.65+/-1.53 | +0.14 / 2 / +1.73+/-1.45 | +0.06 | 1.30 |
| c1 ladder 2, deeper edge >= 3c | -3.16 / 2 / 526 / -1.57 | -3.16 / 2 / -1.57 | -3.16 | 3.16 |
| c2 ladder 3, deeper edge >= 4c | -3.14 / 2 / 675 / -1.55 | -1.59 / 1 / 0.00 | -3.14 | 3.14 |
| c3 / c4 clip 4 when edge >= 3c / 4c | -1.59 / 1 / ~275 / 0.00 | -1.59 / 1 / 0.00 | -1.59 | 1.59 |
| d1 3 slots (caps fixed) | -1.36 / 4 / 441 / +0.23+/-0.23 | -1.36 / 4 / +0.23+/-0.23 | -1.59 | 1.59 |
| d2 4 slots (caps fixed) | -1.21 / 6 / 612 / +0.39+/-0.20 | -1.00 / 6 / +0.58+/-0.31 | -1.59 | 2.24 |
| d3 flat rotation 300 s | -1.41 / 5 / 344 / +0.18+/-0.10 | -1.41 / 5 / +0.18+/-0.10 | -1.59 | 2.38 |
| d4 flat rotation 120 s | +0.28 / 4 / 504 / +1.87+/-1.45 | +0.48 / 4 / +2.07+/-1.37 | +0.12 | 2.05 |
| d5 release balanced | = L0 | = L0 | -1.59 | 1.59 |
| d6 unlimited (ceiling) | -0.37 / 24 / 2901 / +1.22+/-0.33 | -0.40 / 19 / +1.20+/-0.42 | -1.59 | 6.07 |

Every "+1.6 to +2.1" at 2 slots is mostly the same thing: the lever changes
which markets take the two slots, and the baseline's single fill (-1.59) is
avoided. Those differences are path effects with SE ~1.4 and are not
evidence on their own.

### 2b. Price, pause and size levers with every market quoting (no slot noise)

| lever (unlimited slots) | IS touch / through paired | OOS touch: P&L, fills, paired | OOS through: P&L, fills, paired | worst mkt OOS | peak unpaired OOS (touch) | orders OOS |
|---|---|---|---|---|---|---|
| L0 live | 0 / 0 (2 fills, +0.06) | -0.37, 24, - | -0.40, 19, - | -1.59 | 6.07 | 2,901 |
| a1 join | 0.00 / 0.00 | -0.99, 25, -0.62+/-0.61 | -0.41, 19, -0.01+/-0.01 | -1.59 | 6.07 | 2,975 |
| a3 min(touch, fair-2c) | +0.55+/-0.14 / -0.48+/-0.92 | -5.44, 47, **-5.07+/-2.35** | -4.37, 31, **-3.98+/-2.12** | -1.68 | 14.49 | 4,448 |
| **b1 pause-depth** (existing flag) | **+0.14+/-0.02 / +0.15+/-0.04** | +0.66, 39, **+1.03+/-0.32** | +1.59, 22, **+1.99+/-0.86** | -1.59 | 6.77 | 8,543 |
| b2 threatened side pulled only | 0.00 / 0.00 | -0.13, 39, +0.24+/-0.49 | +0.43, 27, +0.83+/-0.44 | -1.59 | 6.51 | 4,320 |
| **b3 threatened side to pause-depth** | **+0.06 / +0.06** | +0.09, 46, +0.46+/-0.51 | +1.72, 30, **+2.11+/-0.62** | -1.59 | 6.35 | 5,983 |
| b4 shorter pauses | 0.00 / 0.00 | -0.61, 33, -0.24+/-0.75 | -0.85, 24, -0.46+/-0.69 | -1.59 | 6.51 | 3,740 |
| c1 ladder 2, deeper edge >= 3c | +0.19 / +0.19 | -0.86, 32, -0.49+/-1.74 | +0.19, 29, +0.59+/-2.13 | **-3.16** | 12.01 | 5,405 |
| c3 clip 4 when edge >= 3c | 0.00 / 0.00 | -0.10, 26, +0.27+/-0.20 | +0.21, 21, +0.61+/-0.44 | -1.59 | 7.02 | 2,969 |

### 2c-2d. Concurrency and capital

At 2 slots the time-weighted committed capital (filled cost + resting bids)
is ~$2.2 of the $60 campaign (3.7%), matching live campaign 89 (~5%). 3 slots
-> $3.9-4.0, 4 slots -> $5.4-5.6, unlimited -> $15-21; flat rotation (120 s)
-> $2.6-3.5. Per-market $12 and campaign $60 never bind below 5 slots
(worst-case 4 x $12 = $48 < $60). Worst single-market loss is -1.59 in every
slot variant (the same market); peak unpaired rises from $1.59 (2 slots) to
$2.24 (4 slots). More slots add fills but not profit per unit risk on IS (no
fills) and only +0.23 to +0.58 on OOS. MAX_MARKETS is an owner limit; it is
reported here, not changed.

### 2e. NBA/NHL (IS only; no NBA/NHL in the OOS tape)

`SPORTS_EDGE_NBA_NHL_20261129.txt`: 12 games, every market quoting.

| edge required | conservative band, touch | conservative band, through |
|---|---|---|
| 2c (live) | 0 fills (37 orders) | 0 fills |
| 1.5c | 2 fills, +0.08 | 1 fill, -0.82 |
| 1c | 2 fills, +0.08 | 1 fill, -0.82 |
| 0.5c | 2 fills, +0.08 | 1 fill, -0.82 |

Joining the touch or judging against the mid instead of the band changes
nothing material. NBA/NHL pass the 2c edge more often than CFB/CBB, but
their deep books essentially never trade down 1-2c onto a resting bid. To
trade them, the bid would have to rest AT the touch with less than 1c of edge,
where queue position (not modelled) and adverse selection decide, and the
one strict-fill result is a loss. **No lowering of the NBA/NHL edge is
supported.** Leaving them in scope costs slots (see section 1), not money.

## 3. What was implemented (default off)

* **`PMUS_RN1_PAUSE_SIDE=1`** (new, `src/pmus_sports_two_sided.py`): a
  jump or volatility pause withholds (or, together with the existing
  `PMUS_RN1_PAUSE_DEPTH=1`, deepens) only the side the move can run over. A
  falling YES mid threatens the YES bid and a rising one the NO bid. The
  direction comes from the jump itself (`move_direction`, recorded as
  `mk["jump_dir"]` in `react`) or from the VOL_WINDOW_S mid history
  (`Engine.rn1_vol_direction`). An unknown or zero direction pauses both
  sides as before. With the flag, the jump pull in `react` cancels only the
  threatened side's opening legs. The other side still passes every gate
  (trading-first edge, guard, caps, final gate). Completions are unchanged.
  The decision log `pause_depth` record carries `threatened_sides`.
  Tests: `tests/test_pmus_pause_side.py` (10).
* Harness and analysis only: `src/pmus_directional_backtest.py` (the offline
  keys listed above, plus a fix: a capital span that started at t=0 was
  reported as 0; real tapes were never affected), tests in
  `tests/test_pmus_directional_backtest.py` (+4).
* Not implemented: join (a1), anchor (a3), ladder/size by edge (c), shorter
  pauses (b4). Each is neutral or worse OOS, or worsens the worst case (c1).
  Flat-slot rotation (d4) is not implemented: its OOS gain has SE ~1.4, it
  has no IS fills, and it rests on which market wins a slot.

No new module was added, so the Dockerfile and railway.json are unchanged.

## 4. Recommendation

For a next campaign, with no limit changes and so no new owner authorization
for limits (each still needs the usual release approval):

1. **`PMUS_RN1_PAUSE_DEPTH=1`** (existing flag). It is the only lever that
   is positive on both sets and both fill models with every market quoting:
   IS +0.14/+0.15, OOS +1.03+/-0.32 (touch) and +1.99+/-0.86 (through). The
   worst market is unchanged (-1.59). Peak unpaired rises slightly ($6.07 ->
   $6.77 unlimited; $1.59 -> $1.34 at 2 slots). Cost: about 3x the order
   count (2,901 -> 8,543 unlimited; 267 -> 760 at 2 slots), which must fit
   the request budget (see REQUEST_AUDIT_20261128.md).
2. Alternative with fewer orders: **`PMUS_RN1_PAUSE_SIDE=1` +
   `PMUS_RN1_PAUSE_DEPTH=1`** (b3). IS +0.06, OOS +0.46+/-0.51 (touch) and
   +2.11+/-0.62 (through), worst unchanged, about 2x the orders. Choose (1)
   if the request budget allows it, otherwise (2).
3. Keep the 2c edge, the conservative band, the weaken filter and the hedge
   at fair + 1c. Do not join, anchor, ladder or upsize. Do not lower the
   NBA/NHL edge.

The following change limits or allocation and need the owner:

* MAX_MARKETS 3-4 (caps fixed). OOS +0.23 to +0.58 at the same worst case,
  peak unpaired up to $2.24, committed capital $2.2 -> $5.5, IS unproven.
* A flat-slot rotation rule (d4): a new allocation behaviour, unproven.
* Any NBA/NHL de-scoping. It frees slots, but it is a scope change.

**Expected effect (THEORETICAL, pre-reward, do not read as a forecast).**
At 2 slots, recommendation 1 gives OOS 1 -> 5 fills (touch) over ~9.5
recorded hours and committed capital ~$2.2 -> ~$3.1 (about 5% of the $60
campaign). The binding constraint stays slot capture plus a fair-2c price
that sits 1-2c behind the touch. **Capital use cannot rise materially without
more concurrency (owner limit) or a lower edge, and the evidence supports
neither now.** The pause levers recover the 15-22% of edge-passing time lost
to pauses. They do not change the basic economics: under this policy the
modelled profit per fill is small and the residual P&L (one market) dominates
every total.

**Caveats.** The fill counts are tiny: IS has 0-5 fills per policy and OOS
1-46. No difference here is significant beyond the noted SEs. Reactive
one-tick pulls, queue position, the request budget, Pinnacle pre-game fair
and the live selection ranking are not modelled. The 28 Nov tape stops at
22:55Z, so it covers campaign 87 but only the first 40 minutes of campaign 89.
