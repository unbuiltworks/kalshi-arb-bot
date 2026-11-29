# Activation ladder: the smallest live step that gives a pass / fail per improvement (29 Nov 2026)

Not approved; every armed step needs the owner's approval of that step.
Limits are unchanged in every step (stop min($6.50, room), $10 unpaired,
$60 spend, $12 a market, clip 2, pair cap 0.97, 2c edge, maker only, 1
signed req/s) unless a row says "owner limit change".

## 0. What a variable change does to a running window (from code)

Every variable change redeploys: about 1 min down, then about 4 min until
the post-boot audit allows openings.

| At the restart | What happens | Source |
|---|---|---|
| Resting bids | **All cancelled by exact id at SIGTERM, completions included** (own thread, retried inside the cancel budget; the loop's exit cancel repeats it). Nothing is meant to rest across a restart. | `Engine.on_sigterm`, `cancel_all_own` |
| A bid whose cancel failed (429 at shutdown) | On boot the open-order read adopts it into the book and cancels it by id; until then the watchdog's age limit covers it. | `orphan_sweep`; note in `cancel_all_own` |
| Unpaired inventory | Kept: positions, costs and reservations are written to the book before any request and survive. The campaign keeps its original start, so the stop and the spend count carry over. | `Book.save`, `self.since = act["start"]` |
| After boot | No new exposure until a fresh account read (`require_fresh_account`) and, with `PMUS_TWO_SIDED_AUDIT_MAX_AGE_S` set, a completed audit ("audit_stale" blocks new exposure only). **Completions and cancels are not blocked by the audit**: an unpaired leg gets its maker completion bid back on the first passes after the account read. | `run`, `audit_blocks` |
| A reservation unresolved at the restart | Blocks that market's new orders (`reservation_unresolved_after_restart`) until the venue's orders and positions reconcile. | `place` gate |
| Watchdog | The registry document is rewritten from the durable book on boot (orders believed live + reservations). During the gap it goes stale and the watchdog acts on its own age rules. The watchdog's code is not in this branch; its treatment of the gap was not re-read here. | `registry_doc` |

**So a mid-window flag change is acceptable, at a known cost:** every bid
loses its queue position, an unpaired leg has no completion bid for about
1 to 2 minutes, and openings stop for about 5. Rules: at most ONE change
per 60-minute window; never while unpaired exposure is above $5 or a game
in the book is inside its last five minutes; never for a variable whose
effect cannot be seen in the heartbeat within 10 minutes. A step that needs
a new image (not just a variable) is a redeploy anyway and should start a
window, not interrupt one.

## 1. The ladder

"Disarmed" = submission lock on, the flag set, read the heartbeat / logs.
"Armed" = the bounded live step. Rollback is always: submission lock, then
unset the variable (one redeploy). Each flag off is the base behaviour
(equivalence 8/8).

| # | Improvement (commit) | Disarmed check (minutes; must be seen) | Armed step | Pass | Fail = roll back | Rollback variable |
|---|---|---|---|---|---|---|
| A | Allocator fail-closed (`28f63e4cd`) | 5 min: heartbeat `scale.error` null, `fail_closed` false, `errors` 0 | rides any window with `PMUS_RN1_SCALE=1`; 30 min, 8 markets | `error` null throughout; `rest_used_usd` <= `rest_room_usd`; openings happen | any `scale_error` log lasting > 10 s with games in play; any `SCALE_ERROR` | `PMUS_RN1_SCALE` |
| B | Scheduler + atomic (`6497b2347`) + adaptive (`21b8c75f5`) | 10 min: `venue_requests.scheduler` true, `rate_now` 1.0, `overdraft.cancel` 0, `sequences` 0, no deferral except `research`, `adaptive_ceiling_rps` null | 45 min inside an authorized window, 4 markets (8 if A passed at 8) | `sequence_deferred / sequences` < 25%; `overdraft.cancel` 0; zero 429; every completion placed within 5 s of its trigger; placements per hour >= 80% of the same window's plain-budget half | a completion deferred > 10 s; cancel latency > 5 s; openings per hour < half | `PMUS_TWO_SIDED_REQ_SCHED` (and `PMUS_REQ_SCHED_ATOMIC_PLACE`, `PMUS_REQ_SCHED_ADAPTIVE`) |
| C | Private order stream (`8d79af48a`) | 10 min: logs `private_ws_connected`, `private_ws_subscribe_sent` x2, `private_ws_frame_shape` with `orderSubscriptionSnapshot`; heartbeat `snapshot` true, `healthy` true, `errors` 0, `pongs` rising about 12 a minute | 30 min, 4 markets | `private_ws.events` rises on every placement, cancel and fill; `proved` rises; list reads fall; every fill has an exact read; no fill first seen by the hourly audit; `sent_rps` lower by about 0.2 | a fill the stream "proved unchanged" through; `healthy` false > 20% of heartbeats (harmless: it polls, but no pass) | `PMUS_TWO_SIDED_PRIVATE_WS` |
| D | Public-read guard (`d53912fe2`) | 10 min with `PMUS_TWO_SIDED_PUBLIC_RPS_MAX=50` (meter only): read `gateway_requests.recent_rps`, `recent_by_route` | 30 min at the window's market count with the value at 1.5x the measured rate, then one 30 min step at 0.8x to see it act | at 1.5x: `select_paused` 0. At 0.8x: `select_paused` rises, `recent_rps` falls to the cap, tracked markets keep stepping, completions unaffected | a tracked market missing its step; a completion delayed | `PMUS_TWO_SIDED_PUBLIC_RPS_MAX` |
| E | Batched cancel | nothing observable disarmed | 30 min, 4 markets, `PMUS_TWO_SIDED_BATCH_CANCEL=1` | every batched cancel followed by a final-state read per leg; no leg left open; no fallback to single cancels | a leg open after its final read; any `orphan` adoption | `PMUS_TWO_SIDED_BATCH_CANCEL` |
| F | Batch create (`d8f301e7a`) | nothing observable disarmed | **not recommended** (BATCH_ECONOMICS_20261129.md: about 1% saving). If wanted: 30 min, 2 markets, minimum size | `batch.verified` = `batch.orders`; `unverified` 0; `BATCH_AMBIGUOUS` 0 | any `BATCH_ID_ORDER_UNVERIFIED` (it latches by itself) | `PMUS_TWO_SIDED_BATCH` |
| G | Refresh tolerance / inventory logic (from `dev/l5-inventory-queue`, when it lands) | per its own flags: boots, heartbeat block present, no order change disarmed | 60 min, 4 markets; compare cancels per order and fills per order against the previous window | cancels per order down; fills per order not down; completion time not up; no bound touched | unpaired age or residual up against the previous window | its flag |
| H | 4-contract size at >= 3c edge (same branch; **owner limit change**: clip) | per-market and stop arithmetic re-run at clip 4 (a 4-contract bid at 0.47 charges $1.88 of the $5.85) | standalone 60 min, 4 markets, at most 2 markets at clip 4 | every clip-4 order had >= 3c edge at placement; worst case + resting > -stop; net per fill not below the clip-2 fills' | any clip-4 order under 3c; stop within $1 | its flag |
| I | Spreads / totals probe (from `dev/l5-sports-markets`; scope change) | shadow only for a full slate: quotes logged, fair band present, nothing placed | standalone 60 min, 2 markets, clip 2, one market type | fair band present for every quote; settlement rule read from the venue record for each market; net per fill not below zero with >= 10 fills (fewer = no evidence) | a market settled differently from the modelled rule | its flag |

## 2. What may share a step, and what may not

Stackable (independent code paths, each with its own heartbeat block):

* **A + D-meter**: both only observe unless something is wrong.
* **B + C** only after each has passed alone: together they change both
  how requests are ordered and how many are made, and a slow completion
  could not be attributed.
* **C + E**: the stream reads, the batched cancel writes; `private_ws` and
  `batch` blocks are separate.
* **A + (any one of B, C, E)**: A has no effect unless the allocation
  fails.

Never together:

* **B with a rate above 1/s**: scheduler first at 1/s.
* **A market-count increase with any of B, C, E, G, H**: the count changes
  every rate the others are judged by.
* **G with H**: both change fills per order and inventory.
* **H or I with anything**: owner limit / scope changes stand alone.
* **F with E in their first step**: two new mutation routes.

## 3. Suggested order and time

| Step | Content | Length | Markets |
|---|---|---|---|
| 1 | new image, disarmed checks for A, B, C, D-meter in one boot | 15 min | 0 |
| 2 | A + D-meter, riding the next authorized window | 30 min | 8 |
| 3 | B | 45 min | 4, or 8 if step 2 passed at 8 |
| 4 | C | 30 min | same |
| 5 | B + C together, then D at 0.8x | 60 min | 8 |
| 6 | 12 markets (owner limit change), then 16 | 60 min each | 12, 16 |
| later | E; G; H; I, each alone | 30 to 60 min | 2 to 4 |

Steps 3 and 4 fit one two-hour authorized window with one mid-window
change between them (section 0), instead of two six-hour campaigns.
A 30 to 45 minute step yields about 5 to 15 fills at 4 to 8 markets
(1.5 fills a slot-hour live): enough for the mechanical pass / fail above,
**not** for an economics verdict; net per fill is judged over the steps
together, at 20 fills or more.

## 4. Not verified

The restart facts are read from this branch's code, not observed in
production. The watchdog's behaviour during the gap was not re-read.
Rows G, H, I depend on branches this session has not seen.
