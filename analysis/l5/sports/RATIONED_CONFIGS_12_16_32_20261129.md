# Rationed configurations for 12, 16 and 32 markets under the $6.50 stop (29 Nov 2026)

**Not approved. Each market count and tracked ceiling is an owner limit
change.** Dollar limits are unchanged in all three: stop min($6.50, room),
$10 unpaired, $60 spend, $12 a market, clip 2, pair cap 0.97, 2c edge, maker
only, 1 signed req/s. Replay figures are OFFLINE / THEORETICAL / PRE-REWARD.

## Common to all three

```
PMUS_RN1_SCALE=1                 PMUS_TWO_SIDED_SLATE=live
PMUS_RN1_PAUSE_DEPTH=1           PMUS_RN1_SLOT_ROTATE=1
PMUS_RN1_OPEN_PACE_PER_MIN=3     PMUS_RN1_LOSS_STOP_EXACT=1
PMUS_TWO_SIDED_REQ_SCHED=1       PMUS_REQ_SCHED_ATOMIC_PLACE=1
PMUS_REQ_SCHED_ADAPTIVE=1        PMUS_TWO_SIDED_SIGNED_RPS unset (1.0)
```

The allocator hands out min(6.50 + book worst case, 10 - unpaired) x 0.9 =
$5.85 with nothing held, whatever the slot count: 6 bids at 0.47, 3 at
0.92, 14 at 0.20. More slots do not rest more bids; they give the
allocator more markets to choose the best-scoring bids from.

| | 12 markets | 16 markets | 32 markets |
|---|---|---|---|
| `PMUS_TWO_SIDED_MAX_MARKETS` / campaign file `max_markets` | 12 | 16 | 32 |
| `PMUS_TWO_SIDED_MAX_TRACKED` | 16 | 20 | 36 |
| `PMUS_TWO_SIDED_PUBLIC_RPS_MAX` | 12 | 14 | 20 |
| `PMUS_REQ_SCHED_IP_RPS` | 14 | 16 | 22 |
| `PMUS_TWO_SIDED_PRIVATE_WS` | recommended | **required** | **required** |
| `PMUS_RN1_SCALE_WATCH` | 16 (default) | 16 | 16 |
| Markets resting a bid under the stop, replay average (28 Nov / 21 Nov) | about 2.6 / 4.0 (between 8 and 16) | 3.1 / 4.4 | 4.0 / 4.5 |
| Resting opening orders, peak the room allows | 6 at mid prices | 6 | 6 |
| Replay fills an hour, 28 Nov (touch / through / queue) | between 8 and 16 | 1.58 / 0.70 / 2.63 | 1.58 / 0.88 / 2.63 |
| Signed req/s as built | about 0.85 to 0.94 (interpolated) | 0.98 to 1.03 | 1.19 to 1.24 |
| ... with the private stream | about 0.60 to 0.69 | about 0.73 to 0.78 | about 0.94 to 0.99 |
| ... with the pace doing the limiting instead (openings withheld) | 0.72 to 0.77 (about 40%) | 0.74 to 0.80 (44 to 50%) | 0.79 to 0.84 (55 to 64%) |
| Public reads a second (line through 4.7 at 4 and 7 at 8) | about 9.3 | about 11.6 | about 21 |
| Total on the shared address incl. other services (3/s configured) | about 13 (53% of 25) | about 16 (62%) | about 25 (100%) |
| **Binding constraint** | signed budget without the stream; otherwise the stop's room | **public reads on a shared address**; signed budget needs the stream | **public reads: at the documented limit before any other tenant**; signed budget even with the stream; the stop (no more fills than 16 in the replay) |
| Prerequisites | 8 markets with scheduler + atomic passed; public rate at 8 measured | 12 passed; private stream passed live; public `recent_rps` at 12 <= 10; median pass <= 10 s | see below |

Expected `scale` block at any of the three, armed with games in play:
`rest_room_usd` "5.850" falling with realized loss and held legs;
`rest_used_usd` <= room; `rest_allowed` typically 3 to 6;
`rest_denied_now` roughly (markets with an edge) - `rest_allowed`: larger at
16 and 32 by design; `error` null.

## 32 markets: readiness statement

Not ready, and not worth it under the $6.50 stop today. What prevents it:

1. **Public reads.** About 21/s from this bot alone on a line through two
   measurements, 25/s with the other services: the documented per-address
   limit, on an address shared with unknown tenants. Needed first: the
   composition at 8 to 16 (`gateway_requests.recent_by_route`) and a real
   reduction. The public feed already serves tracked markets' tops; the
   reads are 80% `bbo` (window A: 3.4/s with under one market active), i.e.
   candidate and study pricing, which can be cached or moved to the feed.
   That work is not done.
2. **Signed budget.** 1.19 to 1.24 req/s as built; about 0.94 to 0.99 with
   the stream: no margin at 1/s. Needs either the pace withholding 55 to
   64% of openings (which removes the point), or 2/s (TWO_RPS_CONFIG:
   not defensible yet on this address).
3. **It buys nothing under this stop in the replay.** 28 Nov fills an hour
   at 32 slots equal 16 slots' (1.58 / 0.88 / 2.63 against 1.58 / 0.70 /
   2.63); rationing costs about a sixth of the fills 32 would have with no
   stop; the average number of markets resting rises only from 3.1 to 4.0.
   32 becomes useful only with a larger loss allowance (replay need: about
   $23 to $28 campaign, an owner decision) or with cheaper bids.
4. **Loop time.** Stress simulation at 1/s: 36 s a pass with 16 working
   markets; 32 was not simulated and would be worse. Needs the measured
   pass time at 16 first.
5. **Evidence.** No live window above 8 exists; 12 and 16 come first.

Not a blocker at 32: the tracked ceiling (a setting), the dollar bounds
(tested at 32), the watchdog and registry (volume follows resting orders,
which the stop holds at 6 to 14), the fill list (one read covers all).
