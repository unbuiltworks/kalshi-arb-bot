# Sixteen markets under the $6.50 stop: readiness and the path from eight (29 Nov 2026)

Not approved, not deployed. Replay figures are OFFLINE / THEORETICAL /
PRE-REWARD, hole-corrected (28 Nov 5.71 recorded h, 21 Nov 3.77 h). The
scheduler figures are a budget-only traffic simulation. Nothing was run
against the venue. No limit's default is changed by this branch.

## 1. What must hold at 16

| # | Requirement | Value / evidence | Status |
|---|---|---|---|
| 1 | Tracked ceiling | `PMUS_TWO_SIDED_MAX_TRACKED=20`: 16 quoting or armed + 4 carrying inventory to completion (replay peak unpaired at 16 slots is 1 to 2 markets; same margin as 12 at eight). Every tracked market counts in every dollar limit. | setting; owner approval (limit change) |
| 2 | Dollar limits | unchanged: stop min($6.50, room), $10 unpaired, $60 spend, $12 a market, clip 2, pair cap 0.97, 2c edge. Bound tests run the engine at 8 / 16 / 32 (`tests/test_pmus_sports_scale.py`, and the integrated review's worst-case test at 8 / 16 / 32 with crypto). | holds in tests |
| 3 | Signed rate at 1/s | as built 0.98 to 1.03 req/s at 16 (333 / 321 opening orders an hour): **does not fit** the 0.85 working ceiling. With the private stream alone about 0.73 to 0.78 (the 900 list reads an hour go); stream + batching 0.57 to 0.62; with a 300 s exact refresh 0.50 to 0.51. The 3-a-minute pace fits it too (0.74 to 0.80) but withholds 44 to 50% of openings. | **needs the private stream proven in production** (pending the disarmed re-check of `8d79af48a`) |
| 4 | Scheduler | scheduler + atomic at 1/s. Stress simulation (every working market wants to re-price a third of passes): the budget is saturated at 6 working markets already (sent 1.00/s), completion latency stays 2.15 / 2.4 s median / p90 and cancel + read 0.48 / 1.0 s at 16, because completions and cancels are served first; what gives is openings (4.75 placements a pass wanted, 402 deferrals per 100 passes) and the pass time. The plain budget at 16 in the same stress: completion p90 **71.75 s**. | **needs scheduler + atomic proven live at 8 first** |
| 5 | Loop time | stress simulation, signed work only: 14 s a pass with 6 working markets, 36 s with 16, at 1/s (5 s target). Under rationing about 3 to 4.5 markets rest at a time, so the realistic figure is nearer the first; the realtime market feed handles touch changes between passes. Must be measured at 8: if the median pass at 8 is above 10 s, 16 is not ready at 1/s. | measure tonight |
| 6 | Allocator when ~6 of 16 may rest | room $5.85 with nothing held = 6 bids at 0.47 / 3 at 0.92 / 14 at 0.20, by score per dollar, with hysteresis. Replay at 16 slots under the stop: 3.1 (28 Nov) / 4.4 (21 Nov) markets resting on average; fills 9 / 4 / 15 (touch / through / queue) against 6 / 4 / 15 with no stop: **rationing costs no replay fills at 16**. Against 8 slots: 28 Nov 0.88 / 0.53 / 1.75 fills an hour at 8, 1.58 / 0.70 / 2.63 at 16. Armed markets hold no order and make no signed request. `PMUS_RN1_SCALE_WATCH` (default 16) is the number of waiting candidates followed on the public feed; leave it. | implemented; first live use is tonight at 8 |
| 7 | Watchdog / registry | the registry lists resting orders + reservations: at most about 14 rows under the stop (14 bids at 0.20) whatever the slot count; the watchdog reads `GET /v1/orders/open` once per 20 s sweep regardless of markets. Volume does not grow with 16. With batching on, `pending_intents` adds one row per unanswered child. | no change needed |
| 8 | Public reads against 25/s per address | production: 4.7/s at 4 markets, 7/s at 8 (plus the crypto feed). Linear: +0.58/s a market -> **about 11.6/s at 16**, 21/s at 32. Add signed 1/s, the other services' configured worst case (about 3/s) and the crypto feed: **about 16/s at 16 = two thirds of the documented limit, on an address that may be shared**. This, not dollars, is the tightest constraint at 16. | **new: meter + selection pause (below); composition must be read at 8** |
| 9 | Fill reads | 16 open-order proofs ride on one list read per 4 s (existing test `test_signed_reads_for_sixteen_markets`). | holds |

## 2. Implemented for 16 in this round (all default off)

| Item | Flag | What |
|---|---|---|
| Public-read meter and brake | `PMUS_TWO_SIDED_PUBLIC_RPS_MAX=<n>` | heartbeat `gateway_requests.recent_rps`, `recent_by_route` (last 60 s), `select_paused`. While the rate is above n, selection pauses (no new market ranked or taken); tracked markets keep every read, step, completion and cancel. It only removes requests. 4 tests. |
| Batch id order verified | with `PMUS_TWO_SIDED_BATCH=1` | per-child exact read before booking; mismatch = cancel all children, latch, never re-send (`d8f301e7a`). |
| Adaptive 429 ceiling | `PMUS_REQ_SCHED_ADAPTIVE=1` | `21b8c75f5`. |
| Atomic placement | `PMUS_REQ_SCHED_ATOMIC_PLACE=1` | `6497b2347`. |
| Allocator error visible | - | heartbeat `scale.error` when the allocation could not be computed (only on this branch; not in `4a70bb96f`). |

Not implemented, and why: a governor that sheds individual public reads.
Which routes make up the 7/s is not known from here; shedding the wrong one
(a held market's top of book) would be a safety regression. Read
`gateway_requests.by_route` at 8 first.

## 3. Staged path 8 -> 16

One change per window; each stage needs the previous one's pass.

| Stage | Change | Pass before the next |
|---|---|---|
| 0 (tonight, authorized) | 8 markets, `PMUS_RN1_SCALE=1`, `4a70bb96f`, plain budget | no safety event; `rest_used_usd` <= `rest_room_usd`; zero signed 429; record `sent_rps`, median pass time, `gateway_requests.by_route` and rate |
| 1 | new release; disarmed: private stream check (`8d79af48a`), scheduler boot | `private_ws.snapshot` true, `errors` 0, `healthy` true for 30 min |
| 2 | 8 markets + `PMUS_TWO_SIDED_REQ_SCHED=1`, `PMUS_REQ_SCHED_ATOMIC_PLACE=1`, `PMUS_REQ_SCHED_ADAPTIVE=1` | `overdraft.cancel` 0, `sequence_deferred / sequences` < 25%, zero 429, completion placed within 5 s of its trigger |
| 3 | 8 markets + `PMUS_TWO_SIDED_PRIVATE_WS=1` live | `proved` rising, list reads falling, every fill has an exact read, none first seen by the hourly audit; `sent_rps` down by about 0.25 |
| 4 | 12 markets, tracked 16, `PMUS_TWO_SIDED_PUBLIC_RPS_MAX=12` | `sent_rps` <= 0.85; public `recent_rps` <= 10; pass median <= 10 s; fills per slot-hour >= half of stage 3 |
| 5 | **16 markets, tracked 20** (packet below) | section 4 |
| later | batching (`PMUS_TWO_SIDED_BATCH_CANCEL=1`, then `PMUS_TWO_SIDED_BATCH=1`) at minimum size; any rate above 1/s only per SHARED_IP_LIMITS_20261129.md | - |

Stop conditions at every stage: the eight-market packet's (section 6 of
CAMPAIGN_PACKET_8MKT_FINAL_20261129.md) plus: public `recent_rps` above 14
for 5 minutes; pass median above 15 s.

## 4. Packet text for stage 5 (sixteen markets, rationed, no extra allowance)

**Request for owner approval. Not approved, not deployed, disarmed.**

```
# changed (limit changes: owner approval)
PMUS_TWO_SIDED_MAX_MARKETS=16         # was 8 (12 at stage 4)
PMUS_TWO_SIDED_MAX_TRACKED=20         # was 12 (16 at stage 4)
campaign file: max_markets=16
# carried from stages 0-4 (each already proven live)
PMUS_RN1_SCALE=1                      PMUS_TWO_SIDED_SLATE=live
PMUS_TWO_SIDED_REQ_SCHED=1            PMUS_REQ_SCHED_ATOMIC_PLACE=1
PMUS_REQ_SCHED_ADAPTIVE=1             PMUS_TWO_SIDED_PRIVATE_WS=1
PMUS_TWO_SIDED_PUBLIC_RPS_MAX=12
# unchanged
PMUS_TWO_SIDED_SIGNED_RPS=1.0         PMUS_RN1_PAUSE_DEPTH=1
PMUS_RN1_SLOT_ROTATE=1                PMUS_RN1_OPEN_PACE_PER_MIN=3
PMUS_RN1_LOSS_STOP_EXACT=1
```

Limits unchanged: campaign stop min($6.50, lifetime room); $10 aggregate
unpaired; $60 spend; $12 a market; clip 2; pair cap 0.97; $5 residual; daily
$10; drawdown $20; maker only; 2c edge; hedge at fair + 1c.

Owner approves: 16 concurrent markets; tracked ceiling 20; the window.

Preflight (disarmed): heartbeat `campaign_status.in_force.max_markets` 16,
`max_tracked` 20, `scale.on` true, `venue_requests.scheduler` true with
`rate_now` 1.0, `private_ws.healthy` true, `gateway_requests.rps_max` 12;
audit and reconcile clean; room >= stop; watchdog fresh; 15 min with zero
429; at least 16 eligible games in play or starting within 30 min (a
Tuesday or Saturday college slate: 1 Dec has 54 in play at peak).

In-window checks: `rest_used_usd` <= `rest_room_usd`; tracked <= 20;
quoting or armed <= 16; `sent_rps` <= 0.85 an hour; public `recent_rps`
<= 12 and `select_paused` not rising for more than 5 min at a time; zero
429; `overdraft.cancel` 0; `private_ws.healthy` true at least 95% of
heartbeats; pass median <= 10 s; hourly audit clean.

Success: no safety event; all bounds held; zero 429; fills per slot-hour at
least half the eight-market campaign's; settled, source-accounted net per
fill not below zero with at least 20 fills (fewer = no evidence); rewards
separate and only when credited.

Expectation (not a forecast): the replay gives 1.6 / 0.7 / 2.6 fills an hour
at 16 against 0.9 / 0.5 / 1.75 at 8 on a CFB Saturday, P&L indistinguishable
from zero (-0.41 +/- 0.26 an hour at the through model); live fill counts
have run 5 to 10 times the replay's.

Rollback: submission lock; then `MAX_MARKETS=8`, `MAX_TRACKED=12`, campaign
file 8. Markets beyond eight keep working completions; none is abandoned.
Each flag off is the base behaviour. No automatic relaunch.

## 5. Not verified

Public-read growth is a two-point line (4 and 8 markets) of unknown
composition. Loop time at 16 is simulated, signed work only. The private
stream has not yet returned a snapshot in production. `PMUS_RN1_SCALE` has
not yet run armed.
