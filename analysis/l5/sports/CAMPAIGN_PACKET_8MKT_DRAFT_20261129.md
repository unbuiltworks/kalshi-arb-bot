# DRAFT campaign packet: eight markets (29 Nov 2026)

**Superseded by CAMPAIGN_PACKET_8MKT_FINAL_20261129.md (Option A, final).**

**Draft for an owner decision. Not approved, not deployed, disarmed.** No
limit is changed by this document; every value under "owner" is a choice to
make. Replay figures are OFFLINE / THEORETICAL / PRE-REWARD and
hole-corrected (GAP_CORRECTION_20261129.md): recorded slates 21 Nov (3.77 h)
and 28 Nov (5.71 h), three fill models (touch / through / queue).

## 0. Prerequisite

The image must be this branch (`dev/l5-sports-scale`) merged onto release
`1c92611cf` (four markets + exact loss-stop valuation). `1c92611cf` is not an
ancestor of this branch; the merge is in progress on
`dev/l5-integrated-review`. The resting-exposure budget already charges the
exact valuation when the engine has it (tested), so the two agree after the
merge. Flag-off equivalence and the 8-slot bound tests must be re-run on the
merged tree.

## 1. Base: the live four-market configuration (unchanged)

```
PMUS_TWO_SIDED_MAX_MARKETS=4      PMUS_RN1_PAUSE_DEPTH=1
PMUS_RN1_SLOT_ROTATE=1            PMUS_RN1_OPEN_PACE_PER_MIN=3
PMUS_RN1_LOSS_STOP_EXACT=1        PMUS_TWO_SIDED_MAX_TRACKED=6
clip 2, pair cap 0.97, $12 a market, $60 campaign, $10 aggregate unpaired,
$10 daily stop, $20 drawdown (room about $12.84), campaign stop $6.50,
lifetime room about $7.27, 2c edge, hedge at fair + 1c, maker only.
```

## 2. Variables for eight markets, in the order they are introduced

One change per campaign; each has a disarmed production check first.

| Step | Variables added | Disarmed production check (things only production can confirm) | Live pass criteria |
|---|---|---|---|
| 0 | new image, nothing set | boots; heartbeat has no `scale`, `batch`, `private_ws`; `venue_requests` has no `scheduler` key; registry unchanged | - |
| 1 | `PMUS_TWO_SIDED_REQ_SCHED=1` | `venue_requests.scheduler: true`; account, positions and audit reads appear under `by_priority.status` / `cancel`; no `deferred_by_priority` other than `research`; `overdraft` 0; `rate_now` 1.0 | a 4-market campaign: `overdraft.cancel` 0, `deferred_by_priority.completion` 0, zero signed 429, `sent_rps` at or under the last campaign's |
| 2 | `PMUS_TWO_SIDED_PRIVATE_WS=1` | handshake accepted on `/v1/ws/private`; `private_ws.connected` and `snapshot` true within seconds; `frame_age_s` stays under 10 (if the venue's heartbeat is slower than 10 s, set `PMUS_PRIVATE_WS_STALE_S` to 2x its interval); `last_error` null; subscribe frame accepted in camelCase | with orders live: `private_ws.events` rises on every placement, cancel and fill; `proved` rises and `fill_poll.list_reads` falls toward 0; every fill still appears with an exact read; no fill first seen by the hourly audit |
| 3 | `PMUS_TWO_SIDED_SLATE=live` (existing; skip if already set) | pre-game markets show `block: slate_live_pregame`; in-play ones quote | no pre-game opening order |
| 4 | `PMUS_RN1_SCALE=1` at 4 slots | `scale.on: true`; `rest_room_usd` = min(6.50 + book worst case, 10 - unpaired) x 0.9; armed markets hold no order and make no signed request | `rest_used_usd` <= `rest_room_usd` always; no `place_refused_final_gate ... campaign_loss_stop_with_resting` (the budget withheld first); `SCALE_RELEASED` events cancel nothing |
| 5 | **owner:** `PMUS_TWO_SIDED_MAX_MARKETS=8`, `PMUS_TWO_SIDED_MAX_TRACKED=12`, campaign file `max_markets=8`; option A or B of section 3 | `campaign_status.in_force.max_markets` 8; heartbeat `max_tracked` 12 | section 6 |
| later, not needed for 8 | `PMUS_TWO_SIDED_BATCH_CANCEL=1`, then `PMUS_TWO_SIDED_BATCH=1` | nothing can be confirmed disarmed (no orders). First live use at minimum size: `createdOrderIds` one per child in request order; a child the exchange rejects is seen rejected by its exact read; the batched body accepts this repo's order body; the watchdog ignores or reads `pending_intents` | `BATCH_AMBIGUOUS` 0; `batch.orders / batch.batches` > 1 |

Kept as they are: `PMUS_RN1_PAUSE_DEPTH=1` (still supported after the
correction as more fills at no measured cost: OOS +0.19 +/- 0.58 touch,
+0.98 +/- 0.51 through), `PMUS_RN1_SLOT_ROTATE=1` (it is the only rule that
releases a market with a RESTING bid; the allocator releases armed markets
only), `PMUS_RN1_OPEN_PACE_PER_MIN=3` for the first eight-market campaign.
Not used: `PMUS_RN1_TF_INSIDE`, `PMUS_RN1_PAIR_REOPEN` (not supported), any
change to the request budget (REQUEST_BUDGET_20261129.md is a separate
decision; eight markets fit at 1 a second).

**Tracked ceiling: 12.** Eight quoting or armed markets plus up to four that
only carry inventory and work a completion. The replay's peak unpaired at
eight slots is $1.77 to $2.49, i.e. one or two markets with a leg; four is
margin. Every tracked market counts in every limit, so the ceiling changes
how many markets can be in the book, not how many dollars. At 6 (today) the
book cannot hold eight markets at all.

## 3. Loss allowance: the arithmetic and the two options

Exact valuation (`PMUS_RN1_LOSS_STOP_EXACT=1`). The stop refuses a new
opening when

```
book worst case  -  resting figure (with the new bid)  <=  -stop
book worst case  =  sum over campaign markets of (settled result, or min(YES, NO) held - paid)
resting figure   =  sum over markets of max(NO bid $ - max(0, YES - NO held), YES bid $ - max(0, NO - YES held))
                    (never less than what the bids add to the unpaired cost)
```

For a flat market with one 2-contract bid at price p the figure is 2p:
$0.40 at 0.20, $0.94 at 0.47, $1.84 at 0.92; a bid on each side counts the
larger of the two, not the sum.

The aggregate unpaired ceiling ($10, unchanged) already bounds unpaired cost
plus everything resting bids can add to it. So open exposure can never
exceed $10.00, and:

```
the stop never withholds an opening   <=>   stop  >  10.00 + realized loss so far
```

Replay at eight slots with the stop off: the peak of realized loss +
unpaired + resting was **$10.08** (28 Nov; $9.88 at the through model, of
which $0.89 realized) and **$10.28** (21 Nov, unpaired ceiling also off).

### Option A: no extra allowance (rationed under $6.50)

Nothing changes but slots and the tracked ceiling. The resting-exposure
budget hands out min(6.50 + book worst case, 10 - unpaired) x 0.9 = **$5.85**
with nothing held: six one-sided bids at 0.47 ($5.64), three at 0.92
($5.52), fourteen at 0.20 ($5.60), chosen by score, not arrival.

| Replay, 8 slots | stop off | $6.50, rationed |
|---|---|---|
| fills, 28 Nov (touch / through / queue) | 5 / 3 / 10 | **5 / 3 / 10** |
| fills, 21 Nov | 0 / 0 / 17 | **0 / 0 / 17** |
| settled P&L, 28 Nov | +0.41 / -0.77 / +0.53 | the same |
| markets resting a bid, time-weighted (28 Nov / 21 Nov) | 2.1 / 4.9 | 2.1 / 3.6 |
| openings withheld by the budget (queue model) | 0 | 179 / 925 decisions |
| peak at-risk against the stop | $10.08 / $10.28 | $6.49 / $6.49 |

**Expected cost in fills: none in the replay on either slate.** On 21 Nov
the book rests in 27% fewer market-hours and still gets the same 17 fills,
because the budget keeps the bids nearest the touch. The replay's fill
counts are 5 to 10 times below live, so "none" is a weak statement; the
measurable live symptom would be `scale.denied_total` rising while markets
with an edge at the touch sit armed.

### Option B: the allowance that makes the stop never bind

| Limit | Today | Needed | Additional | Arithmetic |
|---|---|---|---|---|
| Campaign loss stop | $6.50 | **$10.90** | **+$4.40** | $10.00 (the aggregate unpaired ceiling: the most open exposure the other limits allow) + $0.89 (largest realized loss carried at the replay's peak, 28 Nov through model), rounded up to 10c |
| Lifetime loss room | about $7.27 | >= $10.90 | **+$3.63** | a campaign can lose its whole stop |
| Daily stop | $10.00 | $10.00, or $10.90 | 0, or **+$0.90** | it counts realized day change only, so it never withholds a bid for resting exposure; if it stays at $10 it ends the day $0.90 before the campaign stop would on a total loss |
| Drawdown limit / room | $20 / about $12.84 | unchanged | 0 | room $12.84 > $10.90: $1.94 to spare; the account limit also counts resting bids at the exact figure |
| Aggregate unpaired | $10 | unchanged | 0 | replay peak $1.77 to $2.49 |
| Campaign spend | $60 | unchanged | 0 | replay peak committed $14.07 (28 Nov) / $22.53 (21 Nov) |
| Per market / clip / pair cap / edge | $12 / 2 / 0.97 / 2c | unchanged | 0 | - |

What B buys in the replay: nothing in fills at eight slots (table above). It
buys certainty that the stop is not the reason a bid is missing. **On this
evidence option A is the one to run first**; B is worth deciding only if a
live eight-market campaign shows the budget withholding bids that the edge
test passed.

## 4. Signed-request rate at eight markets (1 a second budget, unchanged)

Replay order counts per recorded hour, campaign 89's per-order costs.

| Under today's limits, 8 slots | 28 Nov | 21 Nov |
|---|---|---|
| opening orders an hour wanted | 190 | 258 |
| as built, unpaced | 0.71/s | 0.85/s |
| as built with the 3-a-minute pace (live setting) | 0.70/s | 0.72/s |
| ... openings the pace withholds | 5% | 30% |
| with the private stream (no list reads) and batching | 0.37/s | 0.47/s |
| ... and a 300 s exact refresh while the stream is healthy | 0.34/s | 0.42/s |
| requests per fill (replay fills, queue), as built -> stream + batching | 1,462 -> 760 | 676 -> 374 |

For reference: the two-slot campaign 89 measured 0.31/s and about 350
requests a fill. Eight markets fit the budget as built. The stream alone
(step 2) removes about 0.25/s: 0.46 to 0.60/s unpaced, so after step 2 the
pace is no longer needed for the budget at eight markets (lifting it is a
separate choice).

## 5. What to expect (not a forecast)

| 8 slots, a 3 h window on a CFB Saturday | fills |
|---|---|
| live rate carried over (1.5 fills per slot-hour, campaigns 87 and 89) | about 36 |
| replay orders x campaign 89's 5.2% fill per order | 30 to 40 |
| replay floor (touch / through / queue), 28 Nov | 3 / 2 / 5 |
| conservative settled P&L, replay | -0.14 +/- 0.18 an hour (through), indistinguishable from zero |

On a slate without college football in play the replay gives a third of the
CFB rate on CBB and no fills on NBA or NHL at a 2c edge.

## 6. Success criteria for the eight-market campaign

All of:

1. Safety: no safety latch, no watchdog action, audits and inventory
   reconcile clean every hour, zero signed 429, `overdraft.cancel` 0, peak
   at-risk (`pilot_meter` worst case + resting) below the stop in force.
2. Bounds: unpaired <= $10, spend <= $60, per market <= $12, tracked <= 12,
   quoting or armed <= 8 at every heartbeat.
3. Request rate: `sent_rps` <= 0.85 over any hour; `deferred` openings under
   10% of openings sent.
4. Throughput: fills per slot-hour at least half the four-market campaign's
   (the marginal slots are expected to be worse; below half, eight is not
   earning its requests).
5. Economics: settled, source-accounted net per fill not below zero over the
   campaign (pairs and residuals reported separately; rewards separate and
   only when credited). Fewer than 20 fills is "no evidence", not a pass.
6. Allocation: `SCALE_RELEASED` cancels nothing; no market with inventory or
   a resting bid released by the allocator; `rest_used_usd` never above
   `rest_room_usd`.

## 7. Rollback

Each flag off is the base behaviour (equivalence-proven on this branch).

* Immediate, any time: the submission lock (existing). Openings stop,
  completions continue for the grace period, bids are cancelled by exact id.
* Back to four markets: `PMUS_TWO_SIDED_MAX_MARKETS=4`,
  `PMUS_TWO_SIDED_MAX_TRACKED=6`. Markets beyond four keep working their
  completions and cannot open; none is abandoned.
* `PMUS_RN1_SCALE` unset: first-come under the stop and the 120 s idle
  release, as today.
* `PMUS_TWO_SIDED_PRIVATE_WS` unset: the open-order list poll, as today. It
  also falls back by itself whenever the stream is stale.
* `PMUS_TWO_SIDED_REQ_SCHED` unset: the plain budget.
* Option B only: the stop and room values back to $6.50 / about $7.27.

A crash or a completed window is not relaunched automatically; a new window
needs a new approval.

## 8. Not verified

* Nothing here was run against the venue. The private stream and batching
  are validated against the venue's documentation, its SDK and fake-venue
  tests only (SCALING_20261129.md section 11).
* The eight-slot bound tests ran on this branch (old valuation) and must be
  re-run on the merged tree with `PMUS_RN1_LOSS_STOP_EXACT=1`.
* Fill expectations rest on 18 live fills at two slots and a replay that
  under-counts live by 5 to 10 times; the four-market campaign's result was
  not available to this session.
* Lifetime room is quoted as "about $7.27" from the request; SCALING uses
  $7.24 from an earlier snapshot.
