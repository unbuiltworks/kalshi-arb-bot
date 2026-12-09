# Campaign request: eight markets, rationed under the $6.50 stop (Option A)

**Request for owner approval. Not approved, not deployed, disarmed.**
Supersedes CAMPAIGN_PACKET_8MKT_DRAFT_20261129.md (arithmetic and replay
tables are there). Replay figures are OFFLINE / THEORETICAL / PRE-REWARD.

## 1. Release

| Path | Image | Request limiter |
|---|---|---|
| **A1 (preferred)** | new head of `dev/l5-sports-scale` (`6497b2347` or later) after review | `PMUS_TWO_SIDED_REQ_SCHED=1`, `PMUS_REQ_SCHED_ATOMIC_PLACE=1`, 1 req/s |
| A2 (no new release before the window) | deployed `4a70bb96f` | scheduler **unset** (plain budget, as the four-market campaign ran) |

Do not run `4a70bb96f` with `PMUS_TWO_SIDED_REQ_SCHED=1` alone: its openings
starve (0.18 to 0.32 placements a pass, 285 to 538 wasted previews per 100
passes in simulation). If the scheduler must be used on `4a70bb96f`, add
`PMUS_REQ_SCHED_OPENING_WAIT_S=1.5` (2.30 placements a pass, 1.3 wasted).

## 2. Variables

```
# changed (owner approval required: both are limit changes)
PMUS_TWO_SIDED_MAX_MARKETS=8          # was 4
PMUS_TWO_SIDED_MAX_TRACKED=12         # was 6
campaign file: max_markets=8          # was 4
# added (not limits)
PMUS_RN1_SCALE=1                      # the rationing: resting-exposure budget by score
PMUS_TWO_SIDED_SLATE=live             # confirm; no pre-game opening
# A1 only
PMUS_TWO_SIDED_REQ_SCHED=1
PMUS_REQ_SCHED_ATOMIC_PLACE=1
# unchanged, stated for the record
PMUS_TWO_SIDED_SIGNED_RPS=1.0         PMUS_RN1_PAUSE_DEPTH=1
PMUS_RN1_SLOT_ROTATE=1                PMUS_RN1_OPEN_PACE_PER_MIN=3
PMUS_RN1_LOSS_STOP_EXACT=1
# not set
PMUS_TWO_SIDED_PRIVATE_WS, PMUS_TWO_SIDED_BATCH, PMUS_TWO_SIDED_BATCH_CANCEL,
PMUS_TWO_SIDED_SKIP_PREVIEW, PMUS_RN1_TF_INSIDE, PMUS_RN1_PAIR_REOPEN,
PMUS_REQ_SCHED_EMERGENCY_RPS, PMUS_REQ_SCHED_ADAPTIVE, any rate above 1
```

## 3. Limits: unchanged

clip 2; pair cap 0.97; $12 a market; $60 campaign spend; $10 aggregate
unpaired; $5 residual; daily stop $10; drawdown $20; maker only; 2c edge
against the conservative settled fair; hedge at fair + 1c.
**Campaign stop = min($6.50, lifetime room) = $6.50** (room now $7.39; if the
room is below $6.50 at arming, the room is the stop). The stop counts
resting bids at the exact valuation. No extra allowance.

What rationing means: the allocator hands out min(6.50 + book worst case,
10 - unpaired) x 0.9 = $5.85 of resting exposure with nothing held (six
one-sided bids at 0.47, or three at 0.92, or fourteen at 0.20), best score
first; the rest of the eight sit armed with no order and no signed request.

## 4. What the owner must explicitly approve

1. Concurrent markets 4 -> 8 (`MAX_MARKETS`, campaign-file `max_markets`).
2. Tracked ceiling 6 -> 12 (8 quoting or armed + up to 4 carrying inventory
   to completion). Every tracked market counts in every dollar limit.
3. First live use of `PMUS_RN1_SCALE=1` (and, on A1, the scheduler with
   atomic placement).
4. The window (section 8) and that a crash or completion is not relaunched.

## 5. Preflight (disarmed, on the release to be used)

| Check | Pass |
|---|---|
| boot, flags as section 2 | heartbeat `scale.on: true`, `max_tracked` 12, `campaign_status.in_force.max_markets` 8; no `batch`, no `private_ws` key |
| allocator | `scale.rest_room_usd` = min(6.50 + worst case, 10 - unpaired) x 0.9; armed markets hold no order |
| A1: scheduler | `venue_requests.scheduler: true`, `rate_now` 1.0, `overdraft.cancel` 0, `sequences` 0 while disarmed, no `deferred_by_priority` except `research` |
| account | audit + inventory reconcile clean; no unrelated residual; lifetime room read and >= the stop to be armed |
| watchdog | attestation fresh (< 20 s sweeps); halt channel reachable |
| requests | 15 min disarmed: `http_429` 0 |
| slate | >= 8 eligible moneyline games in play or starting inside 30 min |

## 6. Checks during the window (each heartbeat / hourly)

* `rest_used_usd` <= `rest_room_usd`; worst case + resting > -$6.50.
* tracked <= 12; quoting or armed <= 8; unpaired <= $10; spend <= $60.
* `http_429` 0; `sent_rps` <= 0.85 over any hour; `overdraft.cancel` 0.
* A1: `sequence_deferred / sequences` < 25%; every `sequence_tokens` pair
  ends in an order (`sequence_returned` only after a venue-refused preview).
* hourly audit and reconcile clean; every fill has an exact read.

Stop the window (submission lock) on: any safety latch or watchdog action;
a 429 burst (>= 3 in 5 min); `rest_used_usd` above `rest_room_usd`; a fill
first seen by the hourly audit; cancel latency above 5 s twice.

## 7. Success criteria and rollback

Success (all): no safety event; bounds of section 6 held at every heartbeat;
zero signed 429; fills per slot-hour >= half the four-market campaign's;
settled, source-accounted net per fill not below zero with >= 20 fills
(fewer = "no evidence", not a pass); allocator released nothing holding
inventory or a resting bid. Rewards separate, only when credited.

Rollback: submission lock at once (openings stop, completions continue,
bids cancelled by exact id). Then `MAX_MARKETS=4`, `MAX_TRACKED=6`,
campaign file 4; `PMUS_RN1_SCALE` unset; A1: `PMUS_REQ_SCHED_ATOMIC_PLACE`
and `PMUS_TWO_SIDED_REQ_SCHED` unset. Each flag off is the base behaviour
(equivalence 8/8 identical). Markets beyond four keep working completions.

## 8. Candidate windows (public gateway events, read 29 Nov ~22Z)

"Eligible" = listed full-game-winner moneyline (`aec-...`) with a start
time, in a league the tapes show the controller quoting. Not checked: that
each has an international fair band at game time (without one it is not
quoted). In play = start to start + 2.1 h (CBB), 2.4 (NBA), 2.6 (NHL),
3.2 (NFL). Women's CBB listed separately (not in the recorded tapes).

| Best 6 h window | Eligible games in play in the window | of which | Time with >= 8 / >= 4 in play | Peak in play | + women's CBB |
|---|---|---|---|---|---|
| **Tue 1 Dec 23:30Z - Wed 05:30Z** (18:30-00:30 ET) | **68** | CBB 51, NHL 9, NBA 8 | 4.7 h / 6.0 h | 54 | 13 |
| Mon 30 Nov 23:30Z - Tue 05:30Z (18:30-00:30 ET) | 23 | CBB 10, NBA 7, NHL 5, NFL 1 (CAR @ TB, 01:15Z) | 2.7 h / 4.2 h | 20 | 15 |

Moving either window by +/- 30 min changes the game-hours by under 3%.
Monday's daytime has one NHL game (18:00Z); Tuesday's has two CBB.

**Recommendation: Tuesday.** The replay's fills at a 2c edge come from
college games (CBB about a third of the CFB rate; none on NBA or NHL on the
recorded slates), and Tuesday has 51 CBB against 10 and eight or more games
in play for 4.7 h against 2.7 h. Monday is usable as the disarmed preflight
plus, if wanted, a four-market window on the A1 release to prove the
scheduler before eight markets ride on it.

## 9. Not verified

Nothing was run against the venue. Scheduler figures are from a traffic
simulation of the budget only (`throughput/scheduler_sim.py`), not the
engine. `PMUS_RN1_SCALE` has never run live. Eligibility counts do not check
the fair band. The room figure ($7.39) is from the request.
