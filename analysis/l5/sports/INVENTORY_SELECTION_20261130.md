# Inventory selection by the brain: evidence and what was built (30 Nov 2026)

Development only. Nothing is deployed; every flag below is off by default.
Simulated figures are labelled; nothing here is realized P&L of the brain.
Scripts: `throughput/inventory_selection.py` (tables; result
`inventory_selection_result.json`, public settlements cached in
`inventory_selection_settle.json`) and `throughput/brain_counterfactual.py`
(the real engine code on today's tape; variants `selection`,
`selection_state_prior`). Tests: `tests/test_l5_brain_inventory_selection.py`.

## Verdict

**Selection quality did not improve. The brain still only trades less.**

- Today's tape (out-of-sample, 16:30Z on): with the three new inputs at
  their defaults the brain makes exactly the decisions of the complete
  brain of this morning: 362 of D's 683 orders, **-$4.90 against D's
  -$6.95 (SIMULATED)**, and per settled contract it is worse than D
  (-45c against -25c; 0 of 2 settled markets won against 2 of 7).
- The history before 16:30Z does not support the rule the day suggested
  ("do not buy the side that is falling"). Fills on a deteriorating side
  are common (67 of 166 simulated fills; 10 of 21 today) but they did not
  settle worse; removing them made the settled result per contract worse
  in all four sets.
- Favourites (> 0.65) settled better than the other ranges in four of the
  five sets, but no difference by price range is established (pooled
  favourite minus mid-range: +11c per contract, 90% interval -4c .. +25c,
  31 against 61 markets).
- So no cost is conditioned by hand. The brain now CAN learn a cost by
  price range and by side state from its own results, and can add to the
  side it holds; none of that has data yet.

## What was built (all default off, each needs `PMUS_L5_BRAIN=1`)

| Flag | What it adds to the brain's score |
|---|---|
| `PMUS_L5_BRAIN_PRICE_SCORE` | settled loss per contract by sport x price range (lt35 / 35to65 / gt65) of the inventory actually bought: one observation per game and range, era-weighted, prior 0, k = 30, minimum effective n 8, steps of 0.5c, bounds +-5c; a credit needs 40 games of the current strategy. Subtracted from the level's edge in the score |
| `PMUS_L5_BRAIN_SIDE_STATE` | each side strengthening / stable / deteriorating at the decision, from the fair value read on earlier passes (a 660 s ring in memory) and the venue mid the markout history already keeps (720 s); 30 s / 2 min / 10 min, a move counts from 2 ticks and 1.5 sizes of the path's own noise. The learned adverse-selection cost may then differ by state (buckets `st|<state>` against `st|all`, same sample rules; a cheaper state needs 40 current fills). A resting bid whose state-conditioned cost exceeds its edge is a discretionary cancel (`brain:side_<state>`) |
| `PMUS_L5_BRAIN_ACCUMULATE` | one-sided inventory: ADD to the side held is its own decision next to COMPLETE; both are sent when each is positive after costs |
| `PMUS_L5_BRAIN_STATE_AS_USD` | optional prior cost for a deteriorating side; **0** (see below) |

Orders change only with `PMUS_L5_BRAIN_ACT` (scopes `plan`, `cancel`,
`inventory`). Admission, the fair-value guard, `final_gate`, caps and
limits are untouched and read none of this. Five price ranges were not
used: 22-27 Nov gave 12 / 35 / 10 settled markets in the three ranges in
five days, so five ranges would leave most cells below the minimum for
weeks.

Not changed, on the evidence: the sweep term (a jump is as likely to be
adverse and as large for a favourite as for a mid-range side, table C3;
the term has no price in it, tested), and the adverse-selection prior by
price range, side state or phase.

Left as it is, stated plainly: with `PMUS_L5_BRAIN_ALLOC` the inventory
risk charge is per unpaired DOLLAR, so a 0.72 bid is charged 2.6 times a
0.28 bid (0.4c .. 2.2c against 0.2c .. 0.8c per contract as loss room
goes from full to empty). It prices the room under the loss stop, which
is in dollars. It is not evidence-based either way; it was not changed.

## Method

- Sets. `IS_21nov` (in-sample) and `HIST_28nov`: recorded two-venue
  tapes, D ladder replayed with no slot limit, SIMULATED queue fills,
  recorded settlement (CFB / CBB / NBA / NHL, all in play).
  `TENNIS_30nov`: recorded tennis tape 14:02-14:43Z, modelled through-fills
  of D-admissible levels, public settlement. `REAL_22_27nov`: 134
  production fills, public settlement, no price path (price range and
  phase only). `OOS_30nov`: the 21 production fills from 16:30Z.
- Information safety. A fill's side state uses readings up to 5 s before
  the fill only (the last decision before it). Today's tape has no fair
  path, so its states come from the venue mid alone.
- Pre-registration. The classifier's parameters were fixed from first
  principles before any table was run and were not changed afterwards.
  Nothing was fitted on today's fills. The decision rule (condition a
  cost only if the difference excludes 0 in-sample AND pooled over the
  sets before 16:30Z, and the settled result does not contradict it) was
  written after the per-set tables had been seen; it is the stricter
  reading and it changes no default.
- Uncertainty. Contract-weighted means; 90% intervals by bootstrap over
  MARKETS (m), not fills (n). 73 differences were tested; 18 exclude 0,
  about 7 would by chance. Single cells are not findings.

## C. Markout and settled result of the inventory acquired

Cents per contract; `[90% interval] n fills / m markets`.

C1. By price range.

| Set | Range | Markout 120 s | Markout 300 s | SETTLED | Hit |
|---|---|---|---|---|---|
| IS_21nov (sim) | lt35 | +3.9 [-1.4, +8.8] 10/4 | +4.2 [+0.1, +6.8] | +46.2 [+3.5, +68.1] | 78% |
| | 35to65 | +2.4 [+0.6, +3.5] 44/9 | +2.2 [-0.2, +3.8] | -6.7 [-29.4, +12.0] | 42% |
| | gt65 | +4.0 [+1.1, +7.7] 12/7 | +3.6 [-2.2, +6.8] | +10.5 [-7.9, +19.8] | 92% |
| HIST_28nov (sim) | lt35 | -0.3 [-1.3, +0.7] 3/3 | -6.3 [-8.8, -3.8] | -25.8 [-28.2, -23.5] | 0% |
| | 35to65 | +1.9 [-0.4, +3.8] 36/14 | +1.3 [-2.9, +4.8] | -0.7 [-22.0, +21.6] | 47% |
| | gt65 | -1.0 [-3.8, +2.1] 17/9 | -2.7 [-7.0, +0.8] | +4.2 [-23.5, +25.3] | 82% |
| TENNIS_30nov (sim) | lt35 | +4.2 [+0.3, +6.5] 10/6 | +3.0 [-2.0, +5.8] | -20.0 [-23.3, -18.1] | 0% |
| | 35to65 | -3.0 [-9.6, -1.2] 16/3 | +9.3 [+2.7, +24.1] | -4.4 [-44.0, +16.4] | 44% |
| | gt65 | -1.7 [-3.9, +0.3] 18/5 | -3.2 [-8.4, +0.6] | +9.3 [-18.5, +20.1] | 89% |
| REAL_22_27nov | lt35 | | | -16.8 [-30.2, +2.9] 18/12 | 12% |
| | 35to65 | | | -6.6 [-13.6, -0.4] 102/35 | 42% |
| | gt65 | | | -0.8 [-27.9, +30.3] 14/10 | 68% |
| **Pooled before 16:30Z** | lt35 | +3.5 [+0.4, +5.7] 23/13 | +2.2 [-1.1, +4.5] | -3.4 [-19.5, +14.5] 44/25 | 23% |
| | 35to65 | +1.3 [-0.2, +2.6] 96/26 | +2.9 [+0.5, +5.2] | -5.1 [-13.9, +3.0] 198/61 | 43% |
| | gt65 | -0.0 [-1.6, +1.8] 47/21 | -1.2 [-3.8, +1.4] | +6.3 [-7.0, +16.7] 61/31 | 84% |
| OOS_30nov (real) | lt35 | +7.1 [-2.1, +22.7] 8/6 | -1.6 [-5.1, +1.4] | +6.3 [-26.3, +39.0] 3/3 | 33% |
| | 35to65 | -9.8 [-27.0, -0.1] 11/4 | -5.1 [-9.4, -0.0] | -47.6 [-54.1, -45.4] 11/4 | 0% |
| | gt65 | +4.0 2/1 | -2.0 | +27.5 2/1 | 100% |

Pooled differences before 16:30Z: gt65 - 35to65 settled +11.5
[-4.1, +24.7]; gt65 - lt35 settled +9.7 [-13.4, +30.0]; lt35 - 35to65
settled +1.8 [-17.1, +21.2]; markout 300 s gt65 - 35to65 -4.1
[-7.6, -0.4] (the favourites' markout is WORSE while their settled result
is better: the two do not agree). Not established -> no prior by price
range; the scorecard (A) learns it.

C2. By side state at the last decision before the fill.

| Set | State | Markout 120 s | Markout 300 s | SETTLED | Hit |
|---|---|---|---|---|---|
| IS_21nov (sim) | deteriorating | +1.3 [-3.0, +3.2] 25/6 | +2.0 [-1.0, +3.5] | +23.1 [-13.8, +55.0] | 67% |
| | stable | +3.1 [+0.8, +6.6] 10/6 | +3.7 [-0.4, +6.6] | -6.3 [-34.3, +12.0] | 60% |
| | strengthening | +4.2 [+2.8, +5.6] 31/11 | +3.1 [-0.2, +5.9] | -8.0 [-33.9, +21.2] | 47% |
| HIST_28nov (sim) | deteriorating | +1.7 [-0.4, +3.3] 26/13 | -0.3 [-5.0, +3.6] | +0.7 [-23.8, +21.3] | 54% |
| | stable | -2.0 [-6.1, +4.4] 10/5 | -3.4 [-10.2, +7.4] | -31.0 [-61.0, +8.2] | 30% |
| | strengthening | +1.2 [-2.0, +3.5] 20/10 | +1.2 [-4.0, +5.2] | +13.1 [-4.0, +36.4] | 70% |
| TENNIS_30nov (sim) | deteriorating | -4.0 [-6.9, -0.1] 16/4 | +6.7 [+4.5, +9.8] | +2.6 [-40.4, +42.1] | 56% |
| | stable | +3.5 [-0.5, +7.5] 2/2 | -9.5 [-23.5, +4.5] | -1.5 [-19.0, +16.0] | 50% |
| | strengthening | +1.0 [-1.9, +4.9] 25/7 | +1.1 [-2.0, +5.8] | -6.1 [-19.0, +4.7] | 46% |
| **Pooled before 16:30Z** | deteriorating | +0.2 [-2.0, +2.0] 67/23 | +2.1 [-0.4, +4.0] | +9.3 [-10.3, +27.2] | 59% |
| | stable | +0.8 [-2.1, +4.2] 22/13 | -0.7 [-5.8, +4.3] | -17.1 [-39.7, +3.2] | 45% |
| | strengthening | +2.4 [+0.8, +3.9] 76/28 | +1.9 [-0.4, +4.1] | -1.9 [-13.9, +11.3] | 53% |
| OOS_30nov (real, venue mid only) | deteriorating | +1.2 [-6.6, +19.0] 10/6 | -6.4 [-9.0, -1.9] | -23.3 [-41.8, +23.0] 7/4 | 14% |
| | stable | +1.4 [-0.1, +4.0] 7/2 | +1.0 [-0.1, +3.0] | -45.3 5/1 | 0% |
| | strengthening | -14.3 [-51.0, +4.0] 3/2 | -2.0 2/1 | -3.0 [-64.0, +27.5] 3/2 | 67% |

Deteriorating minus (stable + strengthening):

| Set | Markout 120 s | Markout 300 s | SETTLED | Markets |
|---|---|---|---|---|
| IS_21nov | **-2.7 [-7.2, -0.4]** | -1.3 [-5.2, +1.7] | +30.7 [-8.5, +68.5] | 6 / 14 |
| HIST_28nov | +1.6 [-1.8, +4.7] | +0.0 [-5.9, +5.5] | +2.3 [-31.2, +30.9] | 13 / 13 |
| TENNIS_30nov | **-5.2 [-10.1, -0.3]** | **+6.5 [+1.4, +10.4]** | +8.4 [-33.5, +50.0] | 4 / 7 |
| Pooled before 16:30Z | -1.9 [-4.3, +0.4] | +0.8 [-2.1, +3.5] | +14.6 [-7.8, +35.4] | 23 / 34 |
| OOS_30nov | +5.5 [-7.3, +29.6] | **-6.6 [-9.7, -1.8]** | +2.2 [-46.2, +69.7] | 6 / 4 |

Two sets show a worse 120 s markout on a deteriorating side, one does
not, the tennis set reverses by 300 s, the pooled interval includes 0,
and the SETTLED result points the other way in every set. Not
established -> the prior is the same for every side state
(`PMUS_L5_BRAIN_STATE_AS_USD` = 0); the learned buckets condition it once
the brain's own fills show a difference.

Price range x side state (per set, in the result file): no cell has more
than 8 markets. Phase: every replay and tennis fill was in play; the real
fills of 22-27 Nov settled -7.1 [-14.1, -1.8] in play (88/34) against
-15.7 [-35.2, +16.3] before the start (26/8), difference +8.5
[-21.4, +28.2]. Not established -> no further conditioning by phase (the
learned buckets are already per sport and phase).

C3. Jumps (>= 2 ticks and >= 2c between two frames), by the side a bid
would buy. Sweep-risk scaling.

| Set | Side | Jumps / markets | P(adverse) | Mean adverse size | Expected adverse per jump |
|---|---|---|---|---|---|
| IS_21nov | lt35 | 708 / 39 | 0.48 [0.45, 0.52] | 4.3c [3.9, 4.7] | 2.1c |
| | 35to65 | 1006 / 21 | 0.50 | 5.1c [4.7, 5.6] | 2.6c |
| | gt65 | 708 / 39 | 0.52 [0.49, 0.55] | 5.1c [4.5, 6.0] | 2.6c |
| HIST_28nov | lt35 | 2166 / 77 | 0.52 [0.50, 0.54] | 3.9c [3.7, 4.0] | 2.0c |
| | 35to65 | 2812 / 53 | 0.50 | 4.7c [4.5, 5.0] | 2.4c |
| | gt65 | 2166 / 77 | 0.48 [0.46, 0.50] | 4.3c [4.1, 4.5] | 2.1c |
| IS_21nov | side deteriorating before the jump | 1013 / 38 | 0.50 [0.47, 0.53] | 4.9c | |
| HIST_28nov | side deteriorating before the jump | 2991 / 76 | 0.49 [0.48, 0.51] | 4.3c | |

A favourite's adverse jump is as frequent and as large as a mid-range
side's; the engine already measures jump sizes per market, in ticks. The
sweep term is not mis-scaled for high-priced favourites: unchanged. A
side that has been falling is no more likely to jump down again (0.50 /
0.49): no direction in the sweep term either.

## E. Selection quality, D against the brain on the same decision points

E1. Today (OOS). The real engine code on the tape; a variant holds a
fill of D or it does not. SIMULATED for the brain. Trade count is the
`Orders` column only.

| | Orders | Settled contracts | Cost | Settled P&L | Per contract [90%] | Return on cost | Hit: contracts / markets | Winners forgone | Losers avoided |
|---|---|---|---|---|---|---|---|---|---|
| D (actual) | 683 | 27.7 | $12.95 | -$6.95 | -25.1c [-41.1, -1.6] | -54% | 22% / 2 of 7 | | |
| brain, complete (this morning) | 362 | 10.8 | $4.90 | -$4.90 | -45.4c | -100% | 0% / 0 of 2 | 2 ($1.24) | 4 ($3.29) |
| **brain + selection, defaults** | 362 | 10.8 | $4.90 | -$4.90 | -45.4c | -100% | 0% / 0 of 2 | 2 ($1.24) | 4 ($3.29) |
| brain + selection, state prior 2c (NOT the default) | 357 | 10.8 | $4.90 | -$4.90 | -45.4c | -100% | 0% / 0 of 2 | 2 ($1.24) | 4 ($3.29) |

Share of capital (cost of all fills) by side state: D 44% deteriorating,
26% stable, 28% strengthening; the brain 34% deteriorating, 66% stable,
0% strengthening (it declined the one strengthening favourite, ATP
willei-dieflo NO @0.72-0.73, +$1.10: edge within 1c of the admission
minimum, tipped out by the sweep cost; that is unchanged, see C3).
By price range the brain's settled inventory is all 35to65 (-45c);
D's was lt35 +6c (3 markets), 35to65 -48c (4), gt65 +28c (1).

Why the defaults change nothing today: nothing learned reached its
sample (price ranges: 2 settled games; side states: 5 clustered fills,
minimum 8), every prior is equal, and the one-sided inventory choice was
ADD at all nine such decisions with and without the new flag. At the
jesflo event the engine did classify YES as deteriorating at the decision
(-24 ticks over 2 min); with a 2c prior it still keeps the two levels it
kept before, whose logged edges were 4.4c and 5.4c.

E2. The side-state rule itself ("hold no fill on a side that was
deteriorating at the last decision"), applied to D's fills. This is the
rule the day suggested; it is NOT what the brain does by default.

| Set | Policy | Contracts | Settled P&L | Per contract [90%] | Hit: contracts / markets | Winners forgone | Losers avoided |
|---|---|---|---|---|---|---|---|
| IS_21nov (sim) | D | 128 | +$5.08 | +4.0c [-8.3, +15.8] | 56% / 75% | | |
| | filter | 80 | -$6.03 | -7.5c [-28.2, +13.6] | 50% / 57% | 5 ($16.34) | 0 |
| HIST_28nov (sim) | D | 112 | -$0.63 | -0.6c [-17.6, +15.8] | 55% / 64% | | |
| | filter | 60 | -$0.98 | -1.6c [-21.6, +22.4] | 57% / 69% | 8 ($9.00) | 4 ($7.71) |
| TENNIS_30nov (sim) | D | 94 | -$3.24 | -3.5c [-19.5, +8.1] | 49% / 43% | | |
| | filter | 62 | -$4.06 | -6.6c [-17.4, +1.6] | 45% / 29% | 2 ($6.12) | 1 ($6.18) |
| OOS_30nov (real fills) | D | 27.7 | -$6.95 | -25.1c [-41.1, -1.6] | 22% / 29% | | |
| | filter | 13.7 | -$3.69 | -26.9c [-54.1, +13.6] | 29% / 25% | 1 ($1.42) | 3 ($4.68) |

Today the rule would have avoided jesflo-patalv (-$3.64), darkho-jespon
and lec-ata, and given up the YES leg of fedcar-fedzeb (+$1.42); it
would not have touched the largest loss it kept (mylmat-mardom, -$3.08,
stable). In every set the per-contract result is no better with the
rule, and in the three sets before 16:30Z it is worse in dollars too.

## G. In-sample against out-of-sample

| Question | In-sample (21 Nov) | Independent, before 16:30Z | Out-of-sample (today) |
|---|---|---|---|
| Deteriorating side: worse 120 s markout? | yes, -2.7c [-7.2, -0.4] | 28 Nov no (+1.6c); tennis yes (-5.2c) but +6.5c at 300 s; pooled -1.9c [-4.3, +0.4] | no at 120 s (+5.5c [-7.3, +29.6]); -6.6c at 300 s |
| Deteriorating side: worse SETTLED? | no (+30.7c [-8.5, +68.5]) | no (+2.3c, +8.4c; pooled +14.6c [-7.8, +35.4]) | no (+2.2c [-46.2, +69.7]) |
| Favourites settle better than underdogs? | no (-35.7c [-66.0, +13.5], 4 underdog markets) | 28 Nov yes (+30.0c [+0.8, +51.5]); tennis yes (+29.3c [+3.8, +41.0]); real 22-27 +16.0c [-14.9, +50.0]; pooled +9.7c [-13.4, +30.0] | one favourite market (+27.5c) |
| Side-state rule improves the settled result per contract? | no (+4.0c -> -7.5c) | no (-0.6c -> -1.6c; -3.5c -> -6.6c) | no (-25.1c -> -26.9c) |
| Brain with the new inputs selects better than D? | not reconstructible (the replay harness is not the engine) | not reconstructible | **no**: identical to the complete brain; fewer trades, worse per contract |

## Limits

- Small samples everywhere: 16 to 26 markets with fills per replay set,
  7 in the tennis tape, 10 today (7 settled). Replay fills are simulated
  and the replays are other sports than today's tennis / table tennis /
  soccer.
- Allocation switches, and anything the brain would have bid that D did
  not send, are not in the counterfactual (as this morning).
- The market-allocation score does not read the new inputs.
- One observation per game and range is taken when the game's first
  market settles; later markets of the same game do not add to it.
- The side state learned for a fill after a restart is the one tagged
  when its order was placed (the paths are memory only).
