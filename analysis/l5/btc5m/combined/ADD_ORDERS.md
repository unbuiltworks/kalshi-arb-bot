# Combined mode: per-order attribution of adds (offline, modeled)

Issue #251 comment 7919481865. Code under test: `757ab0d33` (unchanged). Script:
`tests/research_combined_add_orders.py`; data: `add_orders_757ab0d33.json` (deterministic over two runs).

**Labels.** Simulated venue, through-only fill model on top-of-book rows. Nothing here is fill evidence or
realized profit. Taker fee `ceil_cent(0.11 q p (1-p))`, maker 0, no rebate or reward credited.

One row per resting order (the earlier file counted steps). Each add carries the recovery plan's refusal
reason at the step it was sent, seconds remaining, and whether it was sent before, at, or after the crossing.

## Filled adds, by reason

| scenario | opening | crossing | add (reason at send) | sent, s left | modeled fill |
|---|---|---|---|---|---|
| reversal | default | 65 s, timely | UP .19 x 0.12 (LIGHT_ABOVE_CAP) | 15 s, 285 | 0.12 at 35 s |
| reversal | at bid | 65 s, timely | UP .19 x 0.12 (LIGHT_ABOVE_CAP) | 20 s, 280 | 0.12 at 35 s |
| partial reversal | default | 65 s, timely | UP .19 x 0.12 (LIGHT_ABOVE_CAP) | 15 s, 285 | 0.12 at 35 s |
| partial reversal | at bid | 95 s, timely | UP .19 x 0.12 (LIGHT_ABOVE_CAP) | 20 s, 280 | 0.12 at 35 s |
| late reversal | both | none | UP .19 and .10 x 0.12 (LIGHT_ABOVE_CAP) | 15-35 s | 0.24 by 65 s |
| no reversal | both | none | UP .19 and .10 x 0.12 (LIGHT_ABOVE_CAP) | 15-35 s | 0.24 by 65 s |

- **Every filled add was admitted under LIGHT_ABOVE_CAP.**
- **LOSS_ABOVE_MAX**: one add in the synthetic paths (at-bid partial reversal, UP .18 x 0.09 at 70 s, 230 s
  left); it did not fill and was withdrawn at the crossing. Contribution to inventory and payoff: zero.
- **PAIR_ABOVE_CEILING_ALL_IN**: appears only on the recorded windows (15:15 and 15:20); none filled.
- Recorded 15:15 / 15:20: 7 adds each per opening, across all three reasons; none filled under the
  through-only model. Recorded 15:00 completed as a pair, so its later orders are not pre-pair adds.

## Inventory by source

| scenario (at bid) | opening | adds before crossing | crossing | after crossing | final |
|---|---|---|---|---|---|
| reversal | 0.50 UP | 0.12 UP (LIGHT_ABOVE_CAP) | 0.62 DOWN @ .46 | 0.06 DOWN maker @ .39 | 0.62 UP / 0.68 DOWN |
| partial reversal | 0.50 UP | 0.12 UP (LIGHT_ABOVE_CAP) | 0.62 DOWN @ .56 | none | 0.62 UP / 0.62 DOWN |
| late reversal | 0.50 UP | 0.24 UP (LIGHT_ABOVE_CAP) | none | n/a | 0.74 UP / 0 DOWN |
| no reversal | 0.50 UP | 0.24 UP (LIGHT_ABOVE_CAP) | none | n/a | 0.74 UP / 0 DOWN |

The 0.06 DOWN in the full reversal (0.07 @ .43 with the default opening) is a maker order sent at the
crossing step and filled at 95 s. It is not a pre-pair add and is the whole reason DOWN improves more than UP
there (+0.0786 vs +0.0186 at bid).

## Late vs timely

A crossing happened only when the light side became affordable by 65-95 s. With the reversal at 150 s no
crossing was sent in either arm, so the late reversal is the no-reversal outcome: the two adds cost 0.0348 and
only pay if UP wins.

## Not established here

How often these states occur and whether such orders would really fill. That needs the recorder's public
trade and depth rows (`calib/btc5m_*.jsonl`: trade rows carry venue `event_time` and local `recv_t`; depth
rows carry `recv_t` only). Those files exist only on the recorder volume; there is no export path to the
research environment and the venue serves no historical prints.
