# PMUS sports: four-market release candidate (29 Nov 2026)

Branch `dev/l5-four-market`. Base: Release C `4bf99cc6d` (live release
`010af7729` + read-only selection ranking by listing edge) + `23eb7bbe7`
(default-off `PMUS_RN1_PAUSE_SIDE`, harness slot model). **Development
only: not deployed, not a release branch, disarmed.** Every new behaviour is
OFF by default; with the new flags unset the controller behaves exactly as
the base (section 6).

**Labels.** Every P&L figure in this document is **OFFLINE / THEORETICAL /
PRE-REWARD**: recorded two-venue books, modelled maker fills (`touch` =
optimistic and queue-blind, `through` = the level must trade through), 3 s
order latency, maker fee 0, rewards not modelled, settlement from the public
PMUS market record. Nothing here is realized. The live figures quoted for
campaign 89 come from the parent session's production logs.

## 1. What changed

| Area | Change | Flag (default) |
|---|---|---|
| Economic slot rotation | When every slot is taken, one completely flat slot holder per selection pass may be released for a waiting candidate with a better edge at its touch. `Engine.rn1_slot_rotate` | `PMUS_RN1_SLOT_ROTATE` (0) |
| Opening pace | At most n NEW opening/extension orders per rolling 60 s across the account; completions, cancels and reads are never paced. `Engine.open_pace_take` | `PMUS_RN1_OPEN_PACE_PER_MIN` (0) |
| Depth-based pausing, defect fixed | With `PMUS_RN1_PAUSE_DEPTH=1` the pause depth and the pause minimum size were also applied to the COMPLETION bid of a market holding an unpaired leg (found by the new tests; the flag is not live). The completing side now keeps its ordinary price and size while paused, as the flag's own text says and as a pause behaves with the flag off. | `PMUS_RN1_PAUSE_DEPTH_COMPLETIONS` (0 = completion unchanged; 1 = the earlier behaviour) |
| Four markets | No code change: `PMUS_TWO_SIDED_MAX_MARKETS` is an env limit (code default 3, unchanged; live value 2). Tests prove the aggregate bounds at 4. | env |
| Offline harness | `econ_rotate` (+ `rot_*`), `open_pace_per_min`, `pause_completions_normal`; all default off, earlier results reproduce (baseline OOS still -1.59 / 1 fill / 267 orders). | - |
| Heartbeat | `slot_rotate` {rotations, watched, last_none} and `open_pace` {per_min, deferred}, only when their flag is on. | - |

No new module: `deploy/pmus_spring_l5/Dockerfile` and `railway.json` are
unchanged.

### 1a. Economic slot rotation: the rule

Trading-first only. Evaluated once per selection pass (every 20 s), after
the ordinary ranking. A rotation happens only if ALL of these hold:

1. Every slot is taken (`slot_claimants() >= MAX_MARKETS` or `full()`).
2. New exposure is allowed account-wide: no submission lock (including the
   completions-only grace), safety latch, total cap, daily stop, halt,
   shared halt, account-risk block, campaign loss stop (any `pilot_block`
   reason, so an unconfirmed fill anywhere blocks it), campaign-marker
   mismatch, audit failure or stale account read. **Under any of them
   nothing rotates in** and no bid is cancelled by rotation.
3. The holder is completely flat: zero contracts and zero cost on both
   sides, no open completion bid, no partly filled order, no in-flight or
   uncertain reservation, not in the meter's unconfirmed list, not in a
   kickoff hold. A market with ANY inventory or pending completion is never
   rotated out; it keeps working its completion.
4. The holder has held its slot `MIN_HOLD_S` and is not in its backoff.
5. Edge measure, the same for both markets: best side of
   `fair_side - touch_side - required edge`, with the fair from the
   read-only peek `rn1_tf_peek_fair` (it never calls `intl_fair_band`, so
   the fair-stability history is neither extended nor cleared: tested).
   A holder whose bid must rest 1-2c behind the touch to keep 2c of edge
   measures about -1c; a candidate measuring >= 0 could bid AT its touch
   with the full edge. The holder is measured on its live book, the
   candidate on its listing quote and then confirmed on its live book.
6. The candidate's measure is known, `>= MIN_EDGE_USD`, has been so at
   every pass for `PERSIST_S`, and exceeds the worst rotatable holder's by
   `MARGIN_USD` (hysteresis). An unknown edge on either side never rotates.
7. No rotation in the last `GAP_S` (account-wide), and the candidate is not
   inside its own rotation backoff.

Then: the holder's opening bids are cancelled through `_cancel_legs` (exact
ids, final state read back). Only if the market is then still flat with
nothing open is it released (`released_flat`, reselectable like any flat
release) and the candidate moved to the front of the ordinary selection
loop. A fill that raced the cancel, a cancel still pending or a cancel error
keeps the market, logs `ROTATE_KEPT` and starts its backoff; nothing rotates
in. The released market cannot be rotated IN again for `BACKOFF_S`. One
`ROTATED` event carries both edges (`out_edge`, `in_edge`), the margin, the
hold time and the count of cancelled bids. Rotation never places an order.

To know a waiting candidate's fair, the first `PMUS_RN1_SLOT_ROTATE_WATCH`
(8) candidates are followed on the international feed (public websocket; no
signed request): the 4 with the best known edge stay followed, the other 4
places cycle through the remaining candidates. Only followed candidates can
build persistence.

### 1b. Where "2" was assumed (checked)

| Place | Finding |
|---|---|
| `MAX_MARKETS` / `MAX_TRACKED` | `MAX_TRACKED` defaults to `2 x MAX_MARKETS` (8 at 4 slots) unless `PMUS_TWO_SIDED_MAX_TRACKED` is set explicitly. **Check the live value**: if it is pinned to 4 the book cannot hold four quoting markets plus inventory-only ones. |
| Campaign file | `apply_campaign` takes `min(env, file)`: a campaign file can lower the slot count but never raise it. The deployed env must be 4 AND the file's `max_markets` must be 4. Tested. |
| Slot holding under the lock | An account-wide block keeps a flat market's slot (no idle release) and withdraws its openings; nothing is selected past four; nothing rotates. Tested at 4. |
| Reselect backoff | `60 s x 2^n`, capped at 300 s, per market; independent of the slot count. Tested. |
| Request pacing | One shared budget (1 signed request/s) regardless of slots; see section 4. The fill list and the account read are one request for all markets; orders, cancels and exact reads scale with slots. |
| Watchdog registry | `registry_doc` lists every open order of every market, no count limit. Tested at 4. |
| Per-market / campaign caps | 4 x $12 = $48 < $60, so the campaign cap cannot bind from four quoting markets alone; it binds when inventory-only markets exist beyond four (up to `MAX_TRACKED`). Tested: both `per_market_spend` and `campaign_spend` refusals occur and neither bound is passed. |
| `RN1_SLOTS_COUNT_INVENTORY=1` selection | As at base, a market with an unpaired leg stops counting as a SELECTION slot, so another market can be selected and then waits blocked `max_markets`. Unchanged; `PMUS_RN1_SELECT_NO_CHURN=1` (existing, default off) stops that loop. |

## 2. Proposed configuration (exact variables)

Unchanged from the live release (keep): `PMUS_RN1_TRADING_FIRST=1`,
`PMUS_RN1_TF_EDGE_USD=0.02`, hedge at fair + 1c
(`PMUS_RN1_TF_HEDGE_GIVE_USD=0.01`), 2c weakening filter
(`PMUS_RN1_TF_WEAKEN_USD=0.02`), maker-only post-only, clip 2
(`PMUS_RN1_QTY=2`), `PMUS_RN1_PAIR_CAP=0.97`, `PMUS_RN1_PER_MARKET_USD=12`,
`PMUS_RN1_TOTAL_SPEND_USD=60`, the campaign loss stop
(`PMUS_RN1_PILOT_LOSS_USD`, counting resting bids:
`PMUS_RN1_LOSS_STOP_COUNTS_RESTING=1`), the daily stop, the account limit and
every other stop, exactly as deployed.

Safety-accounting correction (2026-11-29, default ON, tighten-only):
`PMUS_RN1_LOSS_STOP_EXACT=1`. The campaign stop "counting resting bids"
valued a resting bid by what it adds to the unpaired cost at the heavier
side's average cost; a bid dearer than the inventory held on its side was
counted for less than it can lose (one same-side bid `q @ p`, `h` held on
that side at average `a`, `m` pairs: short by `q*m*(p-a)/(h+q)`). Each
market's resting figure is now the larger of that and the exact one,
`max(NO bid $ - max(0, YES-NO), YES bid $ - max(0, NO-YES))`, so the stop
figure is never above the true worst settlement result. The account limit's
resting term uses the same figure. Completions stay exempt. `=0` restores
the earlier arithmetic (byte-identical logs on the equivalence scenario).

New for this candidate:

```
PMUS_TWO_SIDED_MAX_MARKETS=4          # owner limit (was 2); campaign file max_markets=4
PMUS_RN1_PAUSE_DEPTH=1                # existing flag
PMUS_RN1_SLOT_ROTATE=1                # new
PMUS_RN1_OPEN_PACE_PER_MIN=3          # new; request-budget guard (section 4)
PMUS_RN1_RESELECT=1                   # must already be on (released markets reselectable)
```

Left at their defaults (listed so the values are explicit):

```
PMUS_RN1_PAUSE_SIDE=0                     # not proposed (section 3)
PMUS_RN1_PAUSE_DEPTH_COMPLETIONS=0        # completion unchanged while paused
PMUS_RN1_PAUSE_MIN_SIZE=1  PMUS_RN1_PAUSE_DEPTH_EXTRA_TICKS=1
PMUS_RN1_SLOT_ROTATE_MARGIN_USD=0.02      PMUS_RN1_SLOT_ROTATE_MIN_EDGE_USD=0
PMUS_RN1_SLOT_ROTATE_MIN_HOLD_S=300       PMUS_RN1_SLOT_ROTATE_BACKOFF_S=600
PMUS_RN1_SLOT_ROTATE_GAP_S=600            PMUS_RN1_SLOT_ROTATE_PERSIST_S=600
PMUS_RN1_SLOT_ROTATE_WATCH=8
```

Optional, existing, default off, recommended with rotation on because
selection no longer returns early when the slots are full:
`PMUS_TWO_SIDED_LIVE_EVENTS_TTL_S=5` (one less public events read per pass)
and `PMUS_TWO_SIDED_ACCT_SEEDS_FILL_LIST=1` (about 180 fewer signed reads an
hour); `PMUS_RN1_SELECT_NO_CHURN=1` (see 1b).

## 3. Offline evaluation (THEORETICAL, pre-reward)

Script `analysis/l5/sports/throughput/four_market.py`; outputs
`FOUR_MARKET_EVAL_20261129.txt`, `four_market_result.json`. In-sample (IS)
21 Nov, 65 games, 3.8 h. Out-of-sample (OOS) 28 Nov 13:28-22:55Z, 84 games,
9.45 h. No newer tape exists: `rec/cross_venue_20261128_2228.jsonl` is the
last file and ends 22:55Z, so there is no extra out-of-sample set. Paired =
sum over markets traded by either policy of (variant - V0) settled P&L, with
its SE and n markets. "tw committed" = time-weighted filled cost + resting
bids across all markets.

**OOS 28 Nov**

| variant | fill model | settled P&L | fills | orders (per h) | paired vs V0 | worst market | peak unpaired $ | tw committed $ | rotations |
|---|---|---|---|---|---|---|---|---|---|
| V0 live: 2 slots | touch | -1.59 | 1 | 267 (28) | - | -1.59 | 1.59 | 2.20 | 0 |
| | through | -1.59 | 1 | 267 (28) | - | -1.59 | 1.59 | 2.20 | 0 |
| V1 4 slots | touch | -1.21 | 6 | 612 (65) | +0.39 ± 0.20 (n 3) | -1.59 | 2.24 | 5.61 | 0 |
| | through | -1.00 | 6 | 624 (66) | +0.58 ± 0.31 (n 3) | -1.59 | 2.24 | 5.52 | 0 |
| V2 4 slots + pause-depth | touch | +0.61 | 8 | 1430 (151) | +2.21 ± 1.39 (n 4) | +0.16 | 2.70 | 6.25 | 0 |
| | through | +0.58 | 5 | 1440 (152) | +2.18 ± 1.30 (n 3) | +0.23 | 2.24 | 5.34 | 0 |
| **V3 4 slots + pause-depth + rotation** | touch | +0.61 | 8 | 1386 (146) | +2.21 ± 1.39 (n 4) | +0.16 | 2.70 | 6.27 | 3 |
| | through | +0.58 | 5 | 1437 (152) | +2.18 ± 1.30 (n 3) | +0.23 | 2.24 | 5.35 | 3 |
| V4 4 slots + pause-depth + pause-side | touch | -0.82 | 13 | 1045 (110) | +0.77 ± 0.24 (n 6) | -1.59 | 3.09 | 7.92 | 0 |
| | through | -0.81 | 10 | 1012 (107) | +0.78 ± 0.32 (n 5) | -1.59 | 3.09 | 7.00 | 0 |
| V5 4 slots + pause-depth + pause-side + rotation | touch | +0.77 | 12 | 1107 (117) | +2.35 ± 1.45 (n 6) | +0.03 | 3.09 | 7.74 | 2 |
| | through | +0.95 | 11 | 1077 (114) | +2.54 ± 1.42 (n 6) | +0.07 | 3.09 | 7.02 | 3 |
| V6 4 slots + rotation, no pause-depth | touch | -1.21 | 6 | 616 (65) | +0.39 ± 0.20 (n 3) | -1.59 | 2.24 | 5.62 | 2 |
| | through | -1.00 | 6 | 628 (66) | +0.58 ± 0.31 (n 3) | -1.59 | 2.24 | 5.53 | 2 |
| **V7 = V3 + opening pace 3/min (proposed)** | touch | +0.29 | 5 | 736 (78) | +1.89 ± 1.45 (n 3) | +0.07 | 2.21 | 5.18 | 3 |
| | through | +0.23 | 3 | 721 (76) | +1.82 ± 1.37 (n 2) | +0.23 | 1.36 | 4.44 | 2 |
| V11 = V5 + opening pace 3/min | touch | +0.57 | 8 | 732 (77) | +2.17 ± 1.40 (n 4) | +0.12 | 2.70 | 6.33 | 3 |
| | through | +0.56 | 8 | 721 (76) | +2.15 ± 1.46 (n 5) | +0.07 | 2.21 | 6.01 | 2 |
| V8 2 slots + pause-depth (reference) | touch | +0.23 | 3 | 743 (79) | +1.82 ± 1.36 (n 2) | +0.23 | 1.34 | 2.78 | 0 |
| | through | 0.00 | 0 | 744 (79) | +1.59 (n 1) | 0.00 | 0.00 | 2.00 | 0 |
| V10 = V2 with completions deepened too (earlier behaviour) | touch | +0.94 | 10 | 1466 (155) | +2.52 ± 1.30 (n 4) | +0.20 | 2.70 | 6.39 | 0 |
| | through | +1.58 | 3 | 1484 (157) | +3.17 ± 0.98 (n 3) | +0.46 | 2.24 | 4.86 | 0 |

**IS 21 Nov** (touch / through where they differ)

| variant | settled P&L | fills | orders (per h) | paired vs V0 | worst market | peak unpaired $ | tw committed $ | rotations |
|---|---|---|---|---|---|---|---|---|
| V0 live: 2 slots | 0.00 | 0 | 23 (6) | - | 0.00 | 0.00 | 2.22 | 0 |
| V1 4 slots | 0.00 | 0 | 117 (31) | 0.00 (n 0) | 0.00 | 0.00 | 5.40 | 0 |
| V2 4 slots + pause-depth | 0.00 | 0 | 356 (94) | 0.00 (n 0) | 0.00 | 0.00 | 4.98 | 0 |
| V3 4 slots + pause-depth + rotation | +0.08 / +0.10 | 2 | 622 (164) | +0.08 / +0.10 (n 1) | +0.08 / +0.10 | 0.69 | 4.79 | 9 |
| V4 4 slots + pause-depth + pause-side | 0.00 | 0 | 376 (99) | 0.00 (n 0) | 0.00 | 0.00 | 5.02 | 0 |
| V5 4 slots + pause-depth + pause-side + rotation | 0.00 | 0 | 505 (133) | 0.00 (n 0) | 0.00 | 0.00 | 4.80 | 8 |
| V6 4 slots + rotation, no pause-depth | 0.00 | 0 | 259 (68) | 0.00 (n 0) | 0.00 | 0.00 | 5.04 | 10 |
| V7 = V3 + opening pace 3/min | 0.00 | 0 | 345 (91) | 0.00 (n 0) | 0.00 | 0.00 | 3.76 | 10 |
| V11 = V5 + opening pace 3/min | 0.00 | 0 | 290 (76) | 0.00 (n 0) | 0.00 | 0.00 | 4.71 | 10 |
| V10 = V2, completions deepened | 0.00 | 0 | 356 (94) | 0.00 (n 0) | 0.00 | 0.00 | 4.98 | 0 |

**Reading.**

1. **Nothing here is statistically established.** IS has 0-2 fills per
   variant; OOS has 1-13. Every OOS "+1.8 to +2.5" paired difference has an
   SE of 1.3-1.5 and is mostly one thing: the baseline's single losing fill
   (-1.59) does not happen when other markets take the slots. Only V4's
   +0.77 ± 0.24 / +0.78 ± 0.32 (and V10's through figure) exceed two SE, on
   3-6 markets; V1's +0.39 ± 0.20 / +0.58 ± 0.31 is about 1.9 SE.
2. **Four slots** raise fills (1 -> 6) and committed capital ($2.2 -> $5.6
   of $60) at the same worst market (-1.59); peak unpaired $1.59 -> $2.24.
3. **Pause-depth at four slots** is the best supported step: OOS +0.61 /
   +0.58 settled, no losing market in the sample, peak unpaired $2.70, but
   5.4x the baseline's orders (151 per hour in the model).
4. **Rotation with the tuned parameters changes nothing measurable**: 2-3
   rotations in 9.45 h OOS and V3 = V2 to the cent; 9 in 3.8 h IS for +0.08
   (2 fills, one market). It is safe and rare, not shown to add profit.
5. **Pause-side is not proposed**: without rotation (V4) it brings back the
   -1.59 market and the highest peak unpaired ($3.09); V5's better total is
   a different path through the slots, not evidence. It does cut orders by
   about a quarter (110 vs 151 per hour).
6. **The opening pace costs fills** (8 -> 5 touch, 5 -> 3 through) and
   about half the modelled gain of V3; it is in the proposal for the
   request budget (section 4), not for P&L.
7. **Completions during a pause.** V10 (the earlier behaviour: completion
   deepened and cut to size 1 while paused) scores higher than V2 in this
   sample (+0.94 / +1.58 vs +0.61 / +0.58; n 3-4 markets, inside one SE).
   The default was still set to "completion unchanged" because that is what
   the flag documents, what a pause does today with the flag off, and what
   keeps an unpaired leg from waiting longer in a moving market. The owner
   can choose the other with `PMUS_RN1_PAUSE_DEPTH_COMPLETIONS=1`.

### 3a. Rotation tuning (in-sample only)

Three grids on the 21 Nov tape only, base 4 slots + pause-depth
(`four_market_tune_grid1_result.json`, `FOUR_MARKET_TUNE_GRID2_20261129.txt`, `FOUR_MARKET_TUNE_20261129.txt` = grid 3):

* Grid 1 (36 points: margin 0.005-0.015, min edge -0.005/0, hold 60-300 s,
  backoff 300/600 s, gap 60 s): 100-190 rotations in 3.8 h and about 3x the
  orders of V2 (260-355 per hour vs 94) at every point; committed capital
  FELL ($4.98 -> $2.5-4.1).
* Grid 2 (54 points: margin 0.01-0.03, hold 120-600 s, backoff 600/1800 s,
  gap 60/300/600 s): 21-143 rotations, still 2-3.5x the orders, capital
  still lower. Cause: the best "edge at the touch" at any instant is
  usually a PMUS book that is stale for a few seconds after the
  international price moved; the fair is not settled and the edge is gone
  before a bid rests. That is the adverse case (the same reason joining the
  touch was rejected).
* Grid 3 (24 points) adds **persistence** of the candidate's edge
  (0/60/180/600 s): orders and capital improve monotonically with it
  (persist 0 -> 600 at gap 60: 304 -> 177 orders per hour, $2.57 -> $4.78
  committed, 103 -> 17 rotations).

Selection rule, fixed before grid 3 was read: order rate <= 2x V2's (the
request budget), then the larger IS paired P&L, then the larger committed
capital, then fewer rotations. Two points tied on all four (margin 0.01 and
0.02, identical results); the larger margin was taken. Result: margin 0.02,
min edge 0, hold 300 s, backoff 600 s, gap 600 s, persist 600 s (9
rotations, 164 orders per hour, $4.79 committed, +0.08 / +0.10). **IS P&L
could not discriminate (0-4 fills at every point); the parameters were in
practice chosen on order traffic and committed capital.** One OOS smoke run
at the untuned first-draft parameters was made before tuning to check the
harness; it was not used to choose anything.

## 4. Signed-request load

Budget: one signed request a second (3,600 an hour), shared
(`src/pmus_request_budget.py`). Cancels, exact order reads and the fill list
are `critical`: never delayed, they can run the bucket into deficit.

Observed, campaign 89, about 3.3 h, 2 slots, 0 signed 429s:

| route | count | per hour |
|---|---|---|
| POST /v1/orders | 158 | 48 |
| POST /v1/order/:id/cancel | 152 | 46 |
| GET /v1/order/:id | 919 | 279 |
| GET /v1/orders/open | 1,388 | 421 |
| GET /v1/portfolio/positions | 537 | 163 |
| GET /v1/portfolio/activities | 372 | 113 |
| total listed | 3,526 | 1,068 (0.30/s) |

`POST /v1/order/preview` (one per placement in the code) is not in the
counts given; it is assumed below (+48 an hour observed-equivalent).

Model (an ESTIMATE, not a measurement). Orders per hour = 48 x the
harness's OOS order ratio to V0 (the harness places 28 an hour where live
placed 48; reactive pulls are not modelled, so only the ratio is used). Per
order: 1 preview + 1 POST + 0.96 cancel + exact reads. Exact reads: LOW =
2.7 per order + 60 an hour per resting order (the 60 s refresh; about 6
resting at four slots); HIGH = the observed 5.8 per order with no split.
Fixed: the fill list at its code ceiling of one read per 4 s (900) plus the
account read's 180 = 1,080 `orders/open`; positions 163; activities 113.

| configuration | order ratio | orders/h | LOW req/h (per s) | HIGH req/h (per s) |
|---|---|---|---|---|
| live, 2 slots (observed) | 1.0 | 48 | 1,116 (0.31) | - |
| 4 slots (V1) | 2.3 | 110 | 2,340 (0.65) | 2,320 (0.64) |
| 4 slots + pause-depth (V2/V3) | 5.4 | 259 | 3,180 (0.88) | **3,620 (1.01)** |
| 4 slots + pause-depth + pause-side (V4/V5) | 4.1 | 196 | 2,830 (0.79) | 3,070 (0.85) |
| 4 slots + pause-depth, pace 3/min (cap) | - | <= 180 | <= 2,740 (0.76) | <= 2,930 (0.81) |
| same, at the harness's paced rate (2.8x) | 2.8 | 133 | 2,470 (0.69) | 2,520 (0.70) |

The task's "about 3x orders" holds for pause-depth alone; four slots AND
pause-depth multiply to about 5.4x. **Unpaced, four slots with pause-depth
is estimated at 0.9-1.0 of the whole budget, i.e. at or over it**, with
more than half the traffic in the never-delayed class. So a guard was added
rather than reported: `PMUS_RN1_OPEN_PACE_PER_MIN=3` caps new opening and
extension submissions at 180 an hour, which keeps the estimate at or under
0.81/s with every other read at its ceiling. It never delays a completion,
a cancel or a read, and an opening over the pace is simply not sent (no
reservation, nothing on the wire). Rotation adds little: at most one
rotation per 600 s is 6 an hour x (up to 2 cancels + their reads). The
followed candidates use the public international websocket and public
gateway reads, not the signed budget; with rotation on, selection reads the
public events page every pass even when the slots are full.

## 5. Tests

* `tests/test_pmus_slot_rotation.py` (38): no rotation with inventory
  (unpaired, extended, balanced), open completion, unconfirmed fill,
  in-flight or partly filled order; only the flat holder goes; hysteresis;
  minimum candidate edge; persistence; unknown edge on either side; live-
  book confirmation; minimum hold; backoff (rotated-out market cannot
  thrash back; kept market backs off); account-wide gap; lock, completions-
  only window, daily stop, latch, halt, loss stop, stale account; cancel
  confirmed before the slot is reused (ordering asserted); pending cancel,
  racing fill and cancel error keep the market; the fair-stability history
  and `intl_fair_band` are never touched; four slots never exceeded; flag
  off reaches none of the new code; opening pace.
* `tests/test_pmus_four_market.py` (26): the env knob and its unchanged
  code default; the campaign file cannot raise it; four markets quote and a
  fifth may not; $12 a market and $60 campaign through repeated
  simultaneous fills; the campaign cap binding with inventory-only markets;
  the loss stop counting resting AND reserved bids (never reaches -stop,
  then everything fills and loses and is still inside it); realized +
  unpaired at the stop blocks all four; daily stop; account drawdown limit;
  slots under the lock; reselect backoff; registry; opening pace; and
  pause-depth under trading-first: the deepened bid still needs 2c against
  the CONSERVATIVE fair (band low/high), no fair = no bid, completion
  identical paused or not, pair cap, pause-side's other side still needs
  the edge, threatened-only reactive pull keeps a deep bid while a jump
  pulls it, loss stop and loss-stop-with-resting, rotation with pause-depth.
* `tests/test_pmus_directional_backtest.py` (+7): the new offline keys.

## 6. Flag-off equivalence, regression, image

* A scripted trading-first scenario (40 selection rounds, fills, pairs,
  one-tick reactive moves, a lock interval, a volatility pause, releases
  and reselections) was run on the base tree (`git archive` of the commit
  before this work) and on this tree with the new flags unset, in six
  configurations (2/3/4 slots, pause-depth, pause-side, heartbeat): the
  normalised log and the saved book are byte-identical in all six (with
  `PMUS_RN1_PAUSE_DEPTH_COMPLETIONS=1` for the two pause-depth runs, i.e.
  the earlier completion behaviour; with it at its new default 0 a paused
  market holding a leg differs by design).
* Full suite on this tree: 26 failed, 6,467 passed, 28 skipped, 1 xfailed.
  The 26 failures are exactly the known set (`fb_f.txt`: deploy
  fall-through guard 2, orderbook, spread scanner; none in PMUS sports).
  71 tests are new (38 + 26 + 7).
* Clean image: `deploy/pmus_spring_l5/Dockerfile` (plus the local CA lines,
  not committed) built with `--no-cache`; inside it with `--network none`
  all 67 `src` modules the Dockerfile copies import; the new flags read
  off and `MAX_MARKETS` reads its unchanged default 3.

## 7. Risks

1. **Evidence is thin.** One out-of-sample day, 1-13 modelled fills, no
   NBA/NHL in the OOS tape, no Pinnacle fair in either tape. The modelled
   gain is small against the modelled worst market (-1.59) and nothing
   separates the variants beyond noise except "more slots = more fills".
2. **Request budget.** The estimate in section 4 is a model on one live
   campaign. Unpaced it reaches the budget; paced it should not. Watch
   `venue_requests.sent_rps`, `deferred`, `http_429`, `open_pace.deferred`.
3. **Rotation chases stale books** unless damped (3a). The tuned
   persistence/gap make it rare; live, persistence is observed only on the
   followed candidates (8, of which 4 are sticky), so rotation may fire
   even less often than modelled. The model assumes every waiting
   candidate's fair is known.
4. **Rotation cancels a resting bid.** Queue position at that price is
   lost; if the candidate then fails the settled-fair or weakening test it
   holds the slot idle until the 120 s idle release.
5. **Concurrency.** Four slots carry up to $48 of per-market room and, in
   the model, peak unpaired $2.24-3.09 (vs $1.59). The campaign loss stop
   counts every resting bid, so at four slots with pause-depth it can bind
   earlier and withhold openings (by design).
6. **Completions while paused** now rest at their ordinary price; the one
   sample comparison favours the earlier behaviour slightly (section 3.7).
7. **Not modelled**: reactive one-tick pulls, queue position, the request
   budget itself, the live selection ranking, rewards.

## 8. What an EXTENDED campaign (8-12 h, one full slate) needs

1. **Owner limits, all explicit**: `PMUS_TWO_SIDED_MAX_MARKETS=4`; a window
   longer than six hours needs `PMUS_TWO_SIDED_WINDOW_MAX_S` raised (default
   21600 s; a longer window is otherwise treated as LOCKED) or a runtime
   campaign file with the same bound; the campaign file's `max_markets=4`.
   $12 / $60 / pair cap 0.97 / clip 2 / 2c edge and every stop unchanged.
2. **Completions-only grace** after the window end
   (`PMUS_TWO_SIDED_WINDOW_COMPLETE_GRACE_S`, as campaign 89's two hours):
   long enough for the last games of the slate to finish; openings and
   rotation stop at the window end (tested: the grace blocks rotation).
3. **No automatic repeat**: one window, one campaign marker; after the end
   the lock is absolute and a new campaign needs a new approval. A crash is
   not relaunched into new exposure without a fresh decision.
4. **Loss stop sized for the horizon**, not raised to fit: at 8-12 h the
   same $ stop simply ends openings earlier if it is reached. The daily
   stop and the UTC day boundary fall inside a 12 h window; reconcile the
   ledger across midnight (campaign 89 note).
5. **Request budget observed first**: start with the pace at 3/min; keep
   it unless `sent_rps` stays under about 0.6 with zero 429s and zero
   deferrals for a full slate hour.
6. **Audit cadence**: the hourly account audit and inventory reconcile
   must complete every hour of the window (they run in the safety class);
   `PMUS_TWO_SIDED_AUDIT_MAX_AGE_S` blocks new exposure if one is missed.
7. **Recording**: the two-venue recorder running for the whole window (the
   28 Nov tape stops at 22:55Z, 40 minutes into campaign 89), so the
   campaign can be replayed action by action against this model; plus the
   `ROTATED` / `ROTATE_KEPT` / `ROTATE_NONE` / `OPEN_PACED` events and the
   per-route request counters in the heartbeat.
8. **Acceptance**: settled, source-accounted P&L only; pairs and residuals
   reported separately; rewards separate and only when credited; compare
   fills per slot-hour, completion rate, peak unpaired and request rate
   with campaigns 87 and 89 before any further step (frequency before size;
   no size change is proposed here).
