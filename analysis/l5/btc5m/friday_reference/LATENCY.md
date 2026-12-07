# Friday reference: live latency from existing telemetry

Campaign `btc5m-campaign-20261204-1505z`, deployment `e38cf464-…`, commit `99e4a7bc3`. Read-only:
existing Railway logs only, no instrumentation added. Script: `latency.py` (needs the raw log exports,
which are not committed). All times in seconds. The recorder was not used; nothing below needs it.

## 1. What the clocks are

| Timestamp | Clock | Where | Meaning |
|---|---|---|---|
| STEP `utc` | ours (container) | every `L5_BTC5M_STEP` | written at the **end** of the step, after its orders were sent. The venue `createTime` of the last order of a step precedes it by 0.034 s (p50). It is not the decision time. |
| `stream_age_s` | ours, one clock | STEP `pricing` / `depth_at_decision` | time since the last frame of any kind on the authenticated book socket when the book was read. It is not exchange event lag: the lane's own health record says a push stream sends nothing when nothing changes. |
| `cancel_sent_at` | ours | order record | when our cancel was sent |
| `createTime`, `insertTime` | venue | order record | order received / entered the book (2 ms apart) |
| `lastTransactTime` | venue | order record | last state change. For a filled order it is the last execution; one value per order, so a second execution on the same order is not visible. |

Limits that apply to everything below:

- **No send timestamp and no ack timestamp exist** for order placement. Our side logs only the end of the step.
- **Clock skew between our container and the venue is unmeasured.** Any figure that subtracts one
  clock from the other carries it. Causality bounds it loosely: in 104 of 104 single-order steps the
  venue `createTime` falls inside our own step interval, which is 0.3–0.5 s wide, so the skew is
  smaller than that. It cannot be bounded tighter from these logs.
- **The loop sleeps a fixed 5.0 s between steps** (`STEP_S = 5.0`, `src/l5_btc5m_runner.py:60`).
  Step-to-step cadence was 5.17 p50, 7.04 p95, 9.88 p99 (blocked gaps excluded). The lane looks at
  the book once per step, so nothing that happens between steps can be acted on sooner.
- Figures are for one two-hour campaign at one size.

## 2. Results

`n`, p50 / p95 / p99 / max. "ours" = both stamps on our clock; "venue" = both on the venue clock;
"mixed" = one of each, includes skew.

### (a) Book age at decision

| Metric | Clocks | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| Socket frame age when the pricing book was read, all steps with a book | ours | 695 | 0.034 | 0.092 | 0.101 | 0.262 |
| Same, steps that placed an order | ours | 242 | 0.034 | 0.092 | 0.100 | 0.130 |
| Same, `depth_at_decision` (all steps) | ours | 866 | 0.039 | 0.101 | 0.266 | 0.595 |
| Age of the exchange event behind that book (venue transact time to our read) | — | — | **NOT MEASURABLE** | | | |

Reason: the step record keeps the socket frame age, not the venue timestamp of the book it priced from.

### (b) Decision to send

**NOT MEASURABLE** directly: neither the decision instant nor the send instant is stamped.

What can be measured is the whole step on our own clock, as cadence minus the 5.0 s sleep:

| Step work time (read + decide + send + ack + bookkeeping) | Clocks | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| Step that placed nothing | ours | 622 | 0.154 | 0.318 | 0.520 | 0.762 |
| Step that placed one order | ours | 104 | 0.475 | 1.801 | 6.000 | 6.173 |
| — of which one maker order | ours | 87 | 0.482 | 1.940 | 6.114 | 6.173 |
| — of which one taker order | ours | 17 | 0.423 | 0.787 | 1.435 | 1.597 |
| Step that placed two orders | ours | 109 | 1.933 | 2.362 | 2.596 | 7.127 |

Upper bound for "book read to order at the venue" on single-order steps (step start to venue
`createTime`; step start is taken as the previous step's stamp plus 5.0 s):

| | Clocks | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| Maker, single-order steps | mixed | 87 | 0.447 | 1.848 | 6.075 | 6.129 |
| Taker, single-order steps | mixed | 17 | 0.396 | 0.744 | 1.392 | 1.554 |
| Taker, plus book frame age | mixed | 17 | 0.425 | 0.760 | 1.410 | 1.572 |

When a step places two orders they go out one after the other. The venue `createTime` gap between
them (venue clock, n = 137) was 1.487 p50, 1.555 p95, 1.634 p99, 1.684 max. So the second order of
a step reaches the venue about 1.5 s after the first, on a book that is by then about 2 s old.

### (c) Send to ack

**NOT MEASURABLE**: no send stamp and no ack stamp.

Related quantities that are measurable:

| Metric | Clocks | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| Venue `createTime` to our end-of-step stamp (return leg + bookkeeping + skew), last order of the step | mixed | 242 | 0.034 | 0.049 | 0.066 | 1.385 |
| Venue receive to book insert (`insertTime − createTime`), maker | venue | 359 | 0.002 | 0.003 | 0.003 | 0.004 |
| Same, taker | venue | 20 | 0.002 | 0.003 | 0.003 | 0.003 |
| Our cancel sent to venue cancel time, unfilled cancelled orders | mixed | 65 | 0.155 | 0.228 | 0.499 | 0.749 |

The cancel row is the only place an "our send" stamp exists. It gives outbound time plus venue
processing plus skew for a cancel: about 0.16 s. One of the 65 is negative (−5.2 s: the venue
cancelled before our stamp), so the minimum is not meaningful.

### (d) Send to fill

| Metric | Clocks | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| **Taker**: venue insert to fill (`lastTransactTime − insertTime`) | venue | 19 | 0.000 | 0.058 | 0.354 | 0.428 |
| Maker: time resting before the fill | venue | 175 | 0.946 | 19.044 | 68.403 | 172.977 |
| Taker: our send to fill | — | — | **NOT MEASURABLE** (no send stamp) | | | |

- 16 of the 19 taker orders filled at the same venue timestamp they were inserted; the other three
  took 0.001, 0.017 and 0.428 s.
- Maker fills are not a latency: they are waiting time. 14 of 175 filled within 0.1 s of insert,
  89 within 1 s and 154 within one step (5.2 s).
- One taker order (of 20 sent) did not fill.

**Stranded-side completion (the 19 taker fills).** "Condition observable" is a proxy computed from
the step record: the order's side is the lighter side, and held average cost + that side's ask + one
tick ≤ 0.90, in an unbroken run of steps up to the send. Step granularity is 5 s, so the true first
moment is up to one step earlier than shown.

| From the first step where the proxy held | Clocks | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| to the step that sent the cross | ours | 19 | 5.418 | 17.909 | 32.304 | 35.902 |
| to the order at the venue | mixed | 19 | 5.389 | 17.879 | 32.267 | 35.865 |
| to the fill | mixed | 19 | 5.391 | 18.266 | 32.347 | 35.867 |

Broken down by what the lane did in the earlier steps:

| Case | Orders | Delay from first observable step to send |
|---|---|---|
| Crossed in the first step the proxy held | 8 | 0 steps (the order was at the venue about 0.03 s before that step's end stamp) |
| Rested a maker completion first, crossed on the next step | 6 | one step, 5.3–5.6 s |
| Live gate refused the cross (`TAKER_PAIR_NOT_PROFITABLE`) for 1–7 steps while the proxy held, then admitted it | 5 | 5.3, 12.4, 15.6, 15.9 and 35.9 s |

- In the last group the delay is the gate, not latency: the live test (slippage, minimum margin, fee
  floor, depth) is stricter than the proxy and said no until the price improved.
- By the live gate's own verdict, 13 of 19 crosses went out in the first step that admitted them and
  6 went out one step (about 5.4 s) after a maker attempt.
- How long the condition had existed **before** the first step that saw it is **NOT MEASURABLE**
  (no book between steps); it is between 0 and one cadence, about 5.2 s.

### (e) End to end

| Metric | Clocks | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| Taker: book read to fill, upper bound, single-order steps (step start → venue create, + insert-to-fill) | mixed | 17 | about 0.40 | about 0.80 | — | about 1.6 |
| Taker: end-of-step stamp to fill | mixed | 19 | −0.030 | 0.033 | 0.328 | 0.401 |
| Maker: end-of-step stamp to fill | mixed | 175 | 0.590 | 19.014 | 68.368 | 172.941 |
| Fill at the venue to the first step that reported it, maker | mixed | 168 | 5.764 | 8.073 | 8.467 | 8.755 |
| Same, taker | mixed | 18 | 6.934 | 7.079 | 7.079 | 7.079 |
| Market event to our order at the venue | — | — | **NOT MEASURABLE** | | | |

- The negative taker p50 means the fill happened before our end-of-step stamp, as expected.
- The fill-to-seen rows matter for inventory: a fill is not in the controller's inventory until a
  later step, about 6–7 s after it happened (taker 5.5–7.1 s; 8 fills were never seen by a step
  because they came after the last one). Decisions in between run on stale inventory.
- A true end-to-end figure needs the venue timestamp of the triggering book change, which is not logged.
  A structural estimate, not a measurement: an event waits between 0 and one cadence (5.2 s) for the
  next step, then about 0.4 s to reach the venue.

## 3. Summary table

| Stage | Maker | Taker (19 fills) | Status |
|---|---|---|---|
| (a) Book socket frame age at read | p50 0.034, p95 0.092, p99 0.100, max 0.130 (n 242, order-placing steps) | same steps | measured, our clock |
| (a) Exchange event age of that book | — | — | NOT MEASURABLE |
| (b) Decision to send | — | — | NOT MEASURABLE; step start → venue ≤ 0.447 p50 / 1.848 p95 / 6.129 max (n 87) maker, ≤ 0.396 p50 / 0.744 p95 / 1.554 max (n 17) taker |
| (b) Second order of a two-order step | +1.487 p50, +1.555 p95, +1.684 max (n 137) | 3 taker orders were second | measured, venue clock |
| (c) Send to ack | — | — | NOT MEASURABLE; venue receive → our end stamp 0.034 p50 / 0.049 p95 / 0.066 p99 (n 242, includes skew) |
| (d) At venue to fill | resting time: 0.946 p50, 19.0 p95, 68.4 p99, 173 max (n 175) | 0.000 p50, 0.058 p95, 0.354 p99, 0.428 max (n 19) | measured, venue clock |
| (d) Completion observable → send | — | 5.4 p50, 17.9 p95, 32.3 p99, 35.9 max (n 19); 0 for 8, one step for 6, gate-refused for 5 | measured at 5 s granularity |
| (d) Completion observable → fill | — | 5.4 p50, 18.3 p95, 32.3 p99, 35.9 max (n 19) | measured, mixed clocks |
| (e) Book read → fill | not a latency (resting) | ≤ about 0.4 p50, ≤ about 1.6 max (n 17) | upper bound |
| (e) Market event → order at venue | — | — | NOT MEASURABLE; structurally 0–5.2 s wait + about 0.4 s |
| Fill → visible to the controller | 5.8 p50, 8.1 p95, 8.8 max (n 168) | 6.9 p50, 7.1 max (n 18) | measured, mixed clocks |

## 4. Which simulated latency does this resemble?

It depends on which latency the simulation means, and the two answers differ.

- **Wire and venue latency once an order is sent: closest to 0.05 s.** Book frames were 0.03 s old
  when read, the venue stamped the order 0.03 s before our end-of-step stamp, and a marketable order
  filled in the same venue millisecond in 16 of 19 cases. This rests on mixed-clock differences with
  unknown skew, so "closest to 0.05 s" is an inference, not a measurement. Our own cancel stamp to the
  venue's cancel time was 0.16 s p50, which sits between 0.05 and 0.5.
- **Reaction latency, from something changing in the market to our order reaching the venue: slower
  than 0.5 s.** The lane acts once per 5.17 s step and needs about 0.4 s inside the step. An event at
  a random time therefore waits about 2.6 s on average and up to about 5.6 s; the second order of a
  step adds 1.5 s; and six of the nineteen completions deliberately waited one more step behind a
  maker attempt. None of the three simulated values (0.05 s, the PMData lock experiment's default,
  0.5 s) describes this. A simulation that reacts to every book update with a fixed small delay
  overstates how quickly the Friday controller could take a completion.
- The PMData lock experiment's default value was not found in this branch, so it is not placed
  relative to the other two here.

If a single number has to be used to mimic Friday in a per-event simulator, the evidence supports
"decide only on a 5.2 s grid, then about 0.4 s to the venue" rather than any constant latency.
