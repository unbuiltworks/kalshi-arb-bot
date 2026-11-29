# Batch create and cancel after the read-back: is it still worth arming? (29 Nov 2026)

OFFLINE / THEORETICAL. `throughput/batch_economics.py` replays both recorded
slates under today's limits (stop $6.50, allocator on, queue fill model: the
most orders) and counts what every market step places and cancels.
The fill poll's own reads of an order are the same in every variant and are
left out.

## 1. Requests per placement step

| Children N in one step | single: preview + order | batch: 1 create + N read-backs | batch + ONE list read | single, no preview |
|---|---|---|---|---|
| 1 | 2 | 2 | 2 | 1 |
| 2 | 4 | 3 | 2 | 2 |
| 3 | 6 | 4 | 2 | 3 |
| 4 | 8 | 5 | 2 | 4 |

Batched cancel of C legs: single 2C (cancel + final-state read each),
batched 1 + C. **Break-even is N = 2 (C = 2): at one child a batch costs
exactly what a single order does and adds a latch path; it saves N - 1
requests a step from two children up.** Against single orders without the
preview, batch + read-back never wins.

## 2. How often a step has two or more children (replay)

| Slate | Slots | Orders | Steps placing 1 / 2 / 3+ | Orders a step | Placement requests: single -> batch + read-back | Cancels | Steps cancelling 1 / 2 / 3+ | Cancel requests: single -> batched |
|---|---|---|---|---|---|---|---|---|
| 28 Nov | 4 | 564 | 552 / 6 / 0 | 1.01 | 1,128 -> 1,122 (-1%) | 554 | 536 / 9 / 0 | 1,108 -> 1,099 (-1%) |
| 28 Nov | 8 | 1,085 | 1,055 / 15 / 0 | 1.01 | 2,170 -> 2,155 (-1%) | 1,066 | 1,040 / 13 / 0 | 2,132 -> 2,119 (-1%) |
| 28 Nov | 16 | 2,074 | 1,982 / 46 / 0 | 1.02 | 4,148 -> 4,102 (-1%) | 2,052 | 1,972 / 40 / 0 | 4,104 -> 4,064 (-1%) |
| 21 Nov | 4 | 482 | 456 / 13 / 0 | 1.03 | 964 -> 951 (-1%) | 464 | 426 / 19 / 0 | 928 -> 909 (-2%) |
| 21 Nov | 8 | 975 | 915 / 30 / 0 | 1.03 | 1,950 -> 1,920 (-2%) | 948 | 866 / 41 / 0 | 1,896 -> 1,855 (-2%) |
| 21 Nov | 16 | 1,299 | 1,245 / 27 / 0 | 1.02 | 2,598 -> 2,571 (-1%) | 1,267 | 1,187 / 40 / 0 | 2,534 -> 2,494 (-2%) |

97 to 99% of placing steps place ONE order. The trading-first filter
usually leaves one side with an edge; the ladder is one level
(`RN1_LADDER_LEVELS=1`); no step in either slate placed a completion and
an opening together; none placed three. Batching across markets in one pass
would not change this: eight markets place 190 orders an hour over 720
passes, 0.26 a pass.

## 3. Per placement and per fill

| 8 slots, 28 Nov | single | batch + read-back | batch + one list read | scheduler + atomic (same requests as single, none wasted) | + private stream |
|---|---|---|---|---|---|
| requests per placement | 2.00 | 1.99 | 1.97 | 2.00 | 2.00 |
| placement requests per fill, replay (10 fills) | 217 | 216 | 214 | 217 | 217 |
| placement requests per fill at the live 5.2% fill per order | 38.5 | 38.2 | 37.9 | 38.5 | 38.5 |
| signed req/s, whole bot (REQUEST model) | 0.71 | 0.71 | 0.71 | 0.71 | about 0.46 (900 list reads an hour gone) |

The earlier "stream + batching 0.37" row assumed a batch needs no preview
and no read-back and that the replay's place steps batch; with the
read-back the batching part of that saving is about 0.005 req/s at eight
markets. Nearly all of it was the stream (and dropping the preview).

## 4. Verdict

* **Batch create does not earn its risk at 8, 16 or (by the same mix) 32
  moneyline markets: about 1% of placement requests, for a new mutation
  route with a latch path. Do not arm it.** It becomes worth revisiting only
  if the order mix changes to two or more children a step as a rule:
  two-sided quoting in every market, ladders of two or more levels, or
  spreads / totals quoted beside the moneyline of the same game.
* **Batched cancel: the same answer (1 to 2%).** Its one real use is the
  safety path that pulls everything at once (latch, lock, shutdown): with 6
  to 14 bids resting that is 1 request instead of 6 to 14 inside the
  cancel reserve. Worth a separate, later activation for that path only.
* **What does pay:** the private stream (about 0.25 req/s at any size) and
  scheduler + atomic (no saving in count; it removes wasted previews and
  bounds completion latency). Dropping the preview halves placement
  requests but gives up the venue's pre-send validation; not proposed.

## 5. A cheaper read-back, should batching ever be armed (design only)

Same fail-closed rule in each: an id is booked only when a venue record
shows that child's market, side, wire price and quantity; anything else is
cancel all returned ids, latch, never re-send.

1. **One open-order list read for the whole batch** (1 + 1 a step). After
   the create, read `GET /v1/orders/open` once; every returned id found
   there is checked with `record_matches` against its child (the rows carry
   id, marketSlug, outcomeSide, price, quantity). An id NOT in the list is
   not assumed anything: it gets the exact read (it was rejected, or filled
   or expired at once). A paged list that does not reach its end = exact
   reads for all. Cost: 2 a step whatever N, and the list read doubles as
   the fill poll's proof for that pass.
2. **The private stream's order events, once proven** (1 + 0). Children are
   post-only, so each accepted child produces an order event carrying the
   same fields. Wait at most 2 s on a HEALTHY stream (snapshot fresh, pong
   fresh) for an event for every returned id and check each with
   `record_matches`; any id without a matching event in time, or a stream
   that is not healthy at any point in the wait, falls back to the exact
   read for that id. The stream never books anything by itself.

Neither is implemented: with 1.01 to 1.03 orders a step there is nothing
to save yet.
