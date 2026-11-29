# PMUS sports trading-first: why so few fills, and what raises profitable throughput (29 Nov 2026)

> **CORRECTION, 29 Nov 2026 (owner: "Missing data must never generate
> simulated fills").** The 28 Nov recording has a hole from 14:13Z to 17:58Z
> (3 h 45 min) and 25 shorter per-market holes; the 21 Nov recording has one
> 1.7-minute hole and 34 per-market holes. The replay let a bid placed
> before a hole "rest" through it and fill at the first frame after. The
> harness now voids resting bids at any hole longer than 60 s by default
> (`max_gap_s`, `src/pmus_directional_backtest.py`), holes are excluded from
> every time-weighted figure, and **every table below was re-run and
> overwritten on 29 Nov**. What changed: out of sample, every market
> quoting, live policy 24 / 19 fills and -0.37 / -0.40 became **13 / 7
> fills and -0.80 / -2.00**; pause-depth +1.03 +/- 0.32 / +1.99 +/- 0.86
> became **+0.19 +/- 0.58 / +0.98 +/- 0.51**; three and four slots no
> longer add any fill out of sample (they had shown 4 and 6). In-sample
> results are unchanged to the cent. The 28 Nov tape is 5.71 recorded hours
> (span 9.46 h); per-hour figures use recorded hours.

**Labels.** Everything below is **OFFLINE / THEORETICAL / PRE-REWARD**:
recorded two-venue books (PMUS top of book + international Polymarket
book), modelled maker fills (`touch` = optimistic and queue-blind, `through`
= the level must trade through), 3 s order latency, maker fee 0, rewards not
modelled, settlement from the public PMUS market record. Nothing here is
realized. Live figures quoted for context (campaigns 87 and 89) come from the
parent session's production logs, not from this study.

**Data.** In-sample (IS): 21 Nov tape, 65 closed games (53 CFB, 8 NHL, 4 NBA),
`analysis/l5/sports_wallets/cross_venue_20261121_*.jsonl.gz`. Out-of-sample
(OOS): 28 Nov 13:28-14:13Z and 17:58-22:55Z tape (5.71 recorded hours), 84 closed games in scope (44 CFB, 40 CBB; the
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
| with a VALID (settled) conservative fair | 92% | 87% |
| market time paused by jump/vol (of valid) | 9% | 18% |
| side-h quoted by the core (pre-filter) | 171.6 | 230.8 |
| side-h where that quote passes the 2c edge | 56.6 (33%) | 74.4 (32%) |
| ... of which suppressed by a pause | 15% | 22% |
| ... of which the market had **no slot** | **87%** | **89%** |
| side-h an opening bid actually rested | 7.2 | 6.6 |
| opening/extension orders | 25 | 302 |
| orders that ever filled | 0 (0%) | 1 (0.3%) |
| median order life | 72 s | 15 s |
| fills inside the cancel latency (stale) | 0 | 1 of 1 |

The same policy with every market allowed to quote (the opportunity
universe, NOT a proposal): IS 1,573 orders -> 2 fills; OOS 2,952 orders ->
13 fills (6 of them inside the cancel latency), settled -0.80 (touch) /
-2.00 (through, 7 fills), matched +0.56, residual -1.36.

Where a bid AT `floor(conservative fair - 2c)` would sit vs the PMUS touch
(share of side-time with a valid fair):

| | crosses ask | inside spread | at touch | <=1c behind | 1-2c behind | 2-3c behind | >3c behind |
|---|---|---|---|---|---|---|---|
| IS all | 1.0% | 3.4% | 1.1% | 16.2% | 59.3% | 17.1% | 1.9% |
| OOS all | 1.0% | 1.1% | 1.7% | 14.8% | 66.1% | 13.2% | 2.1% |
| OOS CFB | 1.0% | 1.4% | 1.2% | 8.8% | 71.0% | 14.2% | 2.3% |
| OOS CBB | 0.9% | 0.8% | 2.3% | 22.1% | 60.0% | 12.0% | 1.9% |
| IS NBA | 0% | 0% | 0.3% | 23.1% | 54.6% | 21.9% | 0.2% |
| IS NHL | 0% | 0% | 0% | 29.6% | 40.4% | 29.8% | 0.1% |

Per sport (unlimited slots, orders that ever filled): CFB IS 1 of 1,531,
OOS 6 of 1,846; CBB 1 of 1,086 (OOS); NHL 0 of 34 and NBA 0 of 7 (IS),
although NHL passes the edge on 59% and NBA on 46% of valid market-time
(CFB 43-49%, CBB 37-38%).

**Reading.**
1. The fair is almost always there; the edge is not the main filter (about a
   third of quoted side-time passes it).
2. **Slot capture is the largest single loss**: ~88% of edge-passing
   side-time belongs to markets that cannot get one of the two slots,
   because the slot is held by a market whose 1-2c-behind bid rests for
   hours and never fills (IS: 11.2 resting hours of never-filled orders,
   0 fills).
3. When a bid passes, the 2c-under-conservative-fair price is 1-2c behind
   the touch two-thirds of the time and at/inside the touch only 3-6% of the
   time. The edge test therefore admits only bids that need the PMUS price
   to fall 1-2c onto them -- the adverse move -- so fills are rare and those
   that happen are frequently stale (6 of 13 unlimited OOS fills landed
   inside the cancel latency).
4. Pauses suppress 15-22% of edge-passing time.
5. NBA/NHL are fill-starved, not edge-starved: deep books never come down to
   a bid 2c under fair (see 2e).

## 2. Levers (THEORETICAL, pre-reward; corrected 29 Nov)

Paired = sum over markets traded by either policy of (lever - baseline)
settled P&L, +/- SE, n markets. Full tables: `LEVERS_2SLOT_20261129.txt`,
`LEVERS_UNLIMITED_20261129.txt`, `LEVERS_COMBOS_20261129.txt` (all re-run).

### 2a. With the deployed 2-slot limit

IS has **zero fills for every 2-slot lever** (both fill models): the two
slots are captured by never-filling markets, so IS gives no evidence either
way at 2 slots. OOS baseline: 1 fill, -1.59 (a single losing residual).

| lever (2 slots) | OOS touch: P&L / fills / orders / paired | OOS through: P&L / fills / paired | worst mkt (touch) | peak unpaired (touch) |
|---|---|---|---|---|
| L0 live | -1.59 / 1 / 302 / - | -1.59 / 1 / - | -1.59 | 1.59 |
| a1 join touch when edge holds | -2.20 / 2 / 244 / -0.61+/-0.61 | -1.59 / 1 / 0.00 | -1.59 | 2.20 |
| a2 anchor at fair-2c | +0.10 / 4 / 440 / +1.69+/-1.54 | -0.15 / 3 / +1.44+/-1.68 | +0.04 | 0.65 |
| a3 min(touch, fair-2c) | +0.10 / 4 / 450 / +1.69+/-1.54 | -0.15 / 3 / +1.44+/-1.68 | +0.04 | 0.65 |
| b1 pause-depth (existing RN1_PAUSE_DEPTH) | +0.20 / 5 / 759 / +1.80+/-1.39 | 0.00 / 0 / +1.59 | +0.20 | 1.34 |
| b2 pull only the threatened side | +0.18 / 4 / 427 / +1.77+/-1.50 | +0.26 / 4 / +1.85+/-1.46 | +0.06 | 1.30 |
| b3 threatened side to pause-depth | +0.33 / 7 / 606 / +1.92+/-1.43 | +0.19 / 4 / +1.78+/-1.50 | +0.12 | 1.34 |
| b4 shorter pauses (5 s / 20 s) | +0.06 / 2 / 281 / +1.65+/-1.53 | +0.14 / 2 / +1.73+/-1.45 | +0.06 | 1.30 |
| c1 ladder 2, deeper edge >= 3c | -3.16 / 2 / 596 / -1.57 | -3.16 / 2 / -1.57 | -3.16 | 3.16 |
| c2 ladder 3, deeper edge >= 4c | -3.14 / 2 / 755 / -1.55 | -1.59 / 1 / 0.00 | -3.14 | 3.14 |
| c3 / c4 clip 4 when edge >= 3c / 4c | -1.59 / 1 / ~308 / 0.00 | -1.59 / 1 / 0.00 | -1.59 | 1.59 |
| d1 3 slots (caps fixed) | -1.59 / 1 / 445 / 0.00 | -1.59 / 1 / 0.00 | -1.59 | 1.59 |
| d2 4 slots (caps fixed) | -1.59 / 1 / 589 / 0.00 | -1.59 / 1 / 0.00 | -1.59 | 1.59 |
| d3 flat rotation 300 s | -1.52 / 3 / 341 / +0.07+/-0.07 | -1.59 / 1 / 0.00 | -1.59 | 1.59 |
| d4 flat rotation 120 s | +0.42 / 2 / 520 / +2.02+/-1.38 | +0.20 / 1 / +1.79+/-1.40 | +0.20 | 2.58 |
| d5 release balanced | = L0 | = L0 | -1.59 | 1.59 |
| d6 unlimited (ceiling) | -0.80 / 13 / 2952 / +0.79+/-0.23 | -2.00 / 7 / -0.42+/-1.02 | -1.59 | 3.36 |

Every "+1.6 to +2.0" at 2 slots is the same thing: the lever changes which
markets take the two slots, and the baseline's single fill (-1.59) is
avoided. Those differences are path effects with SE ~1.4 and are not
evidence on their own. **Corrected:** three and four slots add no fill out
of sample (the 4 and 6 fills reported before were fills across the
recording hole); the anchor levers no longer lose at 2 slots, but lose with
every market quoting (2b).

### 2b. Price, pause and size levers with every market quoting (no slot noise)

| lever (unlimited slots) | IS touch / through paired | OOS touch: P&L, fills, paired | OOS through: P&L, fills, paired | worst mkt OOS | peak unpaired OOS (touch) | orders OOS |
|---|---|---|---|---|---|---|
| L0 live | 0 / 0 (2 fills, +0.06) | -0.80, 13, - | -2.00, 7, - | -1.59 | 3.36 | 2,952 |
| a1 join | 0.00 / 0.00 | -1.42, 14, -0.62+/-0.61 | -2.02, 7, -0.01+/-0.01 | -1.59 | 3.97 | 3,027 |
| a3 min(touch, fair-2c) | +0.55+/-0.14 / -0.48+/-0.92 | -4.42, 30, **-3.62+/-2.12** | -3.66, 13, -1.66+/-1.73 | -1.68 | 10.66 | 6,068 |
| **b1 pause-depth** (existing flag) | **+0.14+/-0.02 / +0.15+/-0.04** | -0.61, 27, +0.19+/-0.58 | -1.02, 12, **+0.98+/-0.51** | -1.59 | 6.39 | 8,711 |
| b2 threatened side pulled only | 0.00 / 0.00 | +0.08, 29, +0.88+/-0.79 | -0.54, 16, **+1.47+/-0.68** | -1.59 | 4.05 | 4,421 |
| b3 threatened side to pause-depth | +0.06 / +0.06 | -0.86, 35, -0.06+/-0.74 | -0.24, 19, **+1.76+/-0.55** | -1.59 | 4.22 | 6,031 |
| b4 shorter pauses | 0.00 / 0.00 | -1.04, 22, -0.24+/-0.77 | -2.46, 12, -0.46+/-0.70 | -1.59 | 4.02 | 3,810 |
| c1 ladder 2, deeper edge >= 3c | +0.19 / +0.19 | -2.09, 18, -1.29+/-1.63 | -3.37, 10, -1.36+/-1.64 | **-3.16** | 4.93 | 5,740 |
| c3 clip 4 when edge >= 3c | 0.00 / 0.00 | -0.53, 15, +0.27+/-0.19 | -1.40, 9, +0.61+/-0.42 | -1.59 | 3.36 | 3,018 |

### 2c-2d. Concurrency and capital

At 2 slots the time-weighted committed capital (filled cost + resting bids)
is $1.9 (OOS) to $2.2 (IS) of the $60 campaign (3 to 4%). 3 slots -> $2.5
to $3.9, 4 slots -> $3.2 to $5.4, unlimited -> $15 to $20; flat rotation
(120 s) -> $2.6. Per-market $12 and campaign $60 never bind below 5 slots
(worst-case 4 x $12 = $48 < $60). Worst single-market loss is -1.59 in every
slot variant (the same market); peak unpaired is $1.59 at 2, 3 and 4 slots.
**More slots add no fills at 3 or 4 on either tape** (IS 0 fills, OOS the
same single fill); only with every market quoting do fills appear (IS 2, OOS
13 / 7). MAX_MARKETS is an owner limit; it is reported here, not changed.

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
their deep books essentially never trade down 1-2c onto a resting bid, and
the one strict-fill result below 2c is a loss. **No lowering of the NBA/NHL edge is supported.** Leaving them in scope
costs slots (see section 1), not money.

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

## 4. Recommendation (corrected 29 Nov)

1. **`PMUS_RN1_PAUSE_DEPTH=1`** (existing flag; live in the authorized
   four-market campaign). After the correction it is **still not negative
   anywhere, but its out-of-sample support is weaker than first reported**:
   IS +0.14 +/- 0.02 (touch) / +0.15 +/- 0.04 (through) on 2 markets; OOS
   +0.19 +/- 0.58 (touch, a third of an SE) and +0.98 +/- 0.51 (through,
   1.9 SE). It was +1.03 +/- 0.32 and +1.99 +/- 0.86 before. It doubles
   fills out of sample (13 -> 27 touch, 7 -> 12 through), the worst market
   is unchanged (-1.59), peak unpaired rises from $3.36 to $6.39 with every
   market quoting ($1.59 -> $1.34 at 2 slots), and it places 3x the orders
   (2,952 -> 8,711). Verdict: supported as "more fills at no measured
   cost", not as a demonstrated gain.
2. `PMUS_RN1_PAUSE_SIDE=1` + `PMUS_RN1_PAUSE_DEPTH=1` (b3): IS +0.06, OOS
   -0.06 +/- 0.74 (touch) and +1.76 +/- 0.55 (through), about 2x the orders.
   Pulling only the threatened side (b2, no depth) is +0.88 +/- 0.79 /
   +1.47 +/- 0.68 OOS and 0.00 IS.
3. Keep the 2c edge, the conservative band, the weaken filter and the hedge
   at fair + 1c. Do not join, anchor, ladder or upsize. Do not lower the
   NBA/NHL edge.

The following change limits or allocation and need the owner:

* MAX_MARKETS 3-4 (caps fixed). **Corrected: no modelled gain** (the same
  single fill out of sample, none in sample); committed capital $1.9 ->
  $3.2. Its case rests on live fills per slot, not on this replay.
* A flat-slot rotation rule (d4): a new allocation behaviour, unproven.
* Any NBA/NHL de-scoping. It frees slots, but it is a scope change.

**Expected effect (THEORETICAL, pre-reward, do not read as a forecast).**
At 2 slots, recommendation 1 gives OOS 1 -> 5 fills (touch) and 1 -> 0
(through) over 5.71 recorded hours. The binding constraint stays slot
capture plus a fair-2c price that sits 1-2c behind the touch. The replay
gives 5 to 10 times fewer fills than the two live campaigns did (18 fills in
6 h at 2 slots), so its counts are a floor and its signs are the usable
part.

**Caveats.** The fill counts are tiny: IS has 0-5 fills per policy and OOS
1-46. No difference here is significant beyond the noted SEs. Reactive
one-tick pulls, queue position, the request budget, Pinnacle pre-game fair
and the live selection ranking are not modelled. The 28 Nov tape stops at
22:55Z and has no data between 14:13Z and 17:58Z (5.71 recorded hours).
