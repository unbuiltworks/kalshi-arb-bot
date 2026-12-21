# Combined mode: which adds are admitted, which fill, and what they change (757ab0d33)

MODELED. Simulated venue, through-only fill model on top-of-book rows. Not fill evidence, not realized
profit. Fees: crossing fills at ceil_cent(0.11 x q x p x (1 - p)); maker fills 0; no rebate or reward credited.
Script: `tests/research_combined_add_classes.py` (no source change; the arm filter wraps the gate in-process).
Raw rows: `add_classes_757ab0d33.json`. Recorded windows need the local `bench_rows.json` (not committed).

## Classification at proposal time (owner #251 7919042730)

The recovery reports `WAITING_MAKER` whenever its trigger is false, even when its plan is refused. Splitting
by trigger AND plan:

| Class | Trigger | Plan | Recovery outcome string |
|---|---|---|---|
| wait_ok | false | ok | WAITING_MAKER |
| wait_blocked | false | refused (price / loss) | WAITING_MAKER |
| due_price_cap | true | refused on price / loss (LIGHT_ABOVE_CAP, LOSS_ABOVE_MAX, PAIR_ABOVE_CEILING_ALL_IN) | NO_CROSS:* |
| due_other | true | refused for any other reason | NO_CROSS:* |

No unreadable-plan reason (STATE, BOOK_UNREADABLE, ...) occurred on any path run here, so that class is
untested by this comparison.

## Result

Payoffs are (if UP, if DOWN) in dollars; deltas are against recovery alone on the identical path.

| Path | Opening | Arm | Adds filled | Crossing | Fees | Payoff | Extra outlay | Payoff delta |
|---|---|---|---|---|---|---|---|---|
| reversal | default | recovery alone | - | .46 x 0.50 | 0.02 | +0.0250 / +0.0250 | - | - |
| reversal | default | wait_ok or wait_blocked only | none | .46 x 0.50 | 0.02 | +0.0250 / +0.0250 | 0 | 0 / 0 |
| reversal | default | due_price_cap (= all) | 0.12 @ .19 | .46 x 0.62 | 0.02 | +0.0369 / +0.1069 | +0.1081 | +0.0119 / +0.0819 |
| reversal | at bid | recovery alone | - | .46 x 0.50 | 0.02 | +0.0050 / +0.0050 | - | - |
| reversal | at bid | due_price_cap (= all) | 0.12 @ .19 | .46 x 0.62 | 0.02 | +0.0236 / +0.0836 | +0.1014 | +0.0186 / +0.0786 |
| partial reversal | default | recovery alone | - | .61 x 0.50 | 0.02 | -0.0500 / -0.0500 | - | - |
| partial reversal | default | due_price_cap (= all) | 0.12 @ .19 | .61 x 0.62 | 0.02 | -0.0260 / -0.0260 | +0.0960 | +0.0240 / +0.0240 |
| partial reversal | at bid | recovery alone | - | .56 x 0.50 | 0.02 | -0.0450 / -0.0450 | - | - |
| partial reversal | at bid | due_price_cap (= all) | 0.12 @ .19 | .56 x 0.62 | 0.02 | -0.0150 / -0.0150 | +0.0900 | +0.0300 / +0.0300 |
| no reversal | default | recovery alone | - | none | 0 | +0.2750 / -0.2250 | - | - |
| no reversal | default | due_price_cap (= all) | 0.24 (.19, .10) | none | 0 | +0.4802 / -0.2598 | +0.0348 | +0.2052 / -0.0348 |
| no reversal | at bid | recovery alone | - | none | 0 | +0.2550 / -0.2450 | - | - |
| no reversal | at bid | due_price_cap (= all) | 0.24 (.19, .10) | none | 0 | +0.4602 / -0.2798 | +0.0348 | +0.2052 / -0.0348 |
| late reversal (at 150 s) | both | every arm | as no reversal | none | 0 | as no reversal | +0.0348 | +0.2052 / -0.0348 |
| recorded 15:00 | both | every arm | none | none | 0 | identical to recovery alone | 0 | 0 / 0 |
| recorded 15:15 | both | every arm | none | none | 0 | identical to recovery alone | 0 | 0 / 0 |
| recorded 15:20 | both | every arm | none | none | 0 | identical to recovery alone | 0 | 0 / 0 |

## Reading

1. On every scripted path the adds that fill are all `due_price_cap`: the recovery was due and refused on
   price. The `wait_ok` and `wait_blocked` arms admit nothing there and equal recovery alone exactly. The whole
   modeled difference between combined and recovery alone comes from price-cap-blocked adds.
2. The classification issue is real on recorded data: in 15:15 and 15:20, `WAITING_MAKER` steps include
   refused plans (LOSS_ABOVE_MAX, PAIR_ABOVE_CEILING_ALL_IN, LIGHT_ABOVE_CAP). True `wait_ok` proposals occur
   only in 15:00 and 15:15 (default opening).
3. No add filled in any recorded window in any arm, under the through-only fill model.
4. Where the price comes back within the cap, price-cap-blocked adds lower the average cost and improved both
   payoffs here. Where it does not, they add downside equal to their cost (-0.0348 here).
5. Incremental fees were zero on these paths: the larger crossing rounded to the same cent of fee.

Nothing here distinguishes the combined mode from recovery alone on recorded market data.
