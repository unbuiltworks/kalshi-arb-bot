# Friday reference: what would have fixed the losses? (HYPOTHETICAL counterfactuals)

**Every counterfactual figure in this file is HYPOTHETICAL.** Only the "actual" column is settled.
Script: `loss_fixes.py` → `data/loss_fixes.json`, `data/never_paired_steps.csv`.

## Ground rules

- Source: the Friday reconstruction only (`data/orders.csv`, `fills.csv`, `steps.csv`,
  `settlement.csv`). No PMData and no modelled fills.
- A counterfactual may only (i) drop or shrink a fill that really happened, (ii) add a taker buy at an
  ask a recorded step shows, inside the size displayed at that step, or (iii) for bounds only, assume
  an order that really was resting fills at its limit.
- The settled winner scores a counterfactual. It never triggers a rule.
- **The book exists only at step samples, about 5 s apart.** Nothing is interpolated. Where a rule
  needs a price between steps, the result is a range or NOT COMPUTABLE.
- Dropping a fill assumes the other real fills still happen. That ignores queue effects and any change
  in what the controller would have quoted next; it is the main weakness of every row below.
- 24 windows at $0.0x size. The earlier close report puts campaign noise at about ±$0.15 per 24
  windows. **Every difference below is inside that noise.** They show mechanism, not expected value.

## Summary

Actual settled total: **+$0.0312** (24 windows, 10 losing).

| # | Rule (HYPOTHETICAL) | Windows changed | Counterfactual total | vs actual | Losing windows |
|---|---|---|---|---|---|
| 1a | Freeze at first floor > 0; nothing outstanding fills | 18 | −$0.0474 | −$0.0786 | 4 |
| 1b | Freeze; outstanding orders that really filled still fill | 17 | −$0.0248 | −$0.0560 | 4 |
| 1c | Freeze; every outstanding order fills at its limit | 19 | −$0.0316 | −$0.0628 | 4 |
| 1d | Freeze; worst to best over every subset of outstanding orders | 19 | −$0.1080 to +$0.0290 | −$0.1392 to −$0.0022 | 4 to 5 |
| 2b | Taker-complete the opening at the first step that sees it, pair cap 1.00 | 5 | +$0.0084 to +$0.0219 | −$0.0228 to −$0.0093 | 10 to 11 |
| 2b | same, pair cap 1.05 | 8 | +$0.0309 to +$0.0537 | −$0.0003 to +$0.0225 | 10 to 11 |
| 2b | same, pair cap 1.10 | 12 | +$0.0323 to +$0.0663 | +$0.0011 to +$0.0351 | 12 to 13 |
| 2b | same, pair cap 1.15 or none | 15 | −$0.0122 to +$0.0307 | −$0.0434 to −$0.0005 | 13 to 14 |
| 2c | Half-size opening | 24 | +$0.0608 | +$0.0296 | 11 |
| 2d | Withdraw the opening quote on an adverse move before it fills | 0 | +$0.0312 | 0 | 10 |
| 3 | Strict floor guard after the opening | 17 | −$0.0190 | −$0.0502 | 4 |
| 4a | Fresh-book gate: no opening later than 120 s | 1 | +$0.0333 | +$0.0021 | 9 |
| 4b | After a decision gap > 20 s: completion only | 6 | +$0.0239 | −$0.0073 | 8 |
| 3 + 4a | combined | 17 | −$0.0190 | −$0.0502 | 4 |

Ranges in 2b: low = ask plus one tick with the 0.11 fee coefficient; high = the displayed ask with
fee 0 (the fee actually charged on Friday).

**Reading it plainly:**

- The rules that protect a secured floor (1 and 3) do remove the five post-lock losses, but they cost
  more than they save, because they also remove the cycling that produced most of the matched profit.
- The four never-paired openings could not have been prevented at a 5 s cadence, and no step ever
  offered a completion that left the floor at or above zero. They could only have been capped: a
  taker completion at the first step locks a small sure loss in place of the gamble.
- A smaller opening is the one change that helps on this sample without a price assumption, and it
  helps only because the five single-leg gambles happened to net negative.

## 1. Freeze at the first secured floor

Rule: the first time worst-case net is above zero, stop adding. "Outstanding" = orders placed before
the first step that reported the locking fill and still live after it.

| | |
|---|---|
| Windows that ever reach floor > 0 | 19 (the five single-fill windows never do and are unchanged) |
| Avoided losses | 9 windows improve, +$0.0780 in total (includes all five post-lock losses and 1515z) |
| Foregone upside | 9 windows give up −$0.1566 in total |
| Net | −$0.0786 (case 1a) |

Largest foregone amounts (actual → frozen, 1a): 1520z +0.0510 → +0.0036; 1605z +0.0278 → +0.0007;
1655z +0.0262 → +0.0036; 1510z +0.0247 → +0.0032; 1650z +0.0149 → +0.0009; 1540z +0.0133 → +0.0009.

Losses turned around (actual → frozen): 1505z −0.0098 → +0.0006; 1525z −0.0089 → +0.0028;
1615z −0.0104 → +0.0070; 1625z −0.0136 → +0.0009; 1700z −0.0138 → +0.0032; 1515z −0.0021 → +0.0005.

Cancel-race exposure:

- In 17 of the 19 windows **no other order was outstanding** when the lock was reached, so 1a to 1d
  agree and there is no race.
- 1530z and 1655z reached the lock just before an account block, and no step reported the fill
  until the block ended. Orders placed in that blind period are the exposure: 2 orders in 1530z and
  8 in 1655z (7 of the 8 really filled).
- Worst case over every fill subset: 1530z floor −$0.0308, 1655z floor −$0.0570. Settled range:
  1530z +0.0032 to +0.0092, 1655z −0.0570 to +0.0740. So the freeze does not hold a floor through a
  blind period; the guarantee is only as good as fill visibility (6–7 s on Friday, see `LATENCY.md`).
- The secured floor at the freeze is small: median $0.0009, largest $0.0296. Sum of the 19 frozen
  floors is +$0.0676, against −$0.1150 from the five single-fill windows that the rule never touches.

## 2. The four never-paired openings

### 2a. What each step offered

`data/never_paired_steps.csv` has every step. Fee-adjusted = 0.11 × p × (1 − p) per share.

| Window | Held | Rest before fill | Worst case if held | Max opposite ask for floor ≥ 0 (fee 0 / fee-adjusted) | Steps with a book after the fill | Steps offering floor ≥ 0 | First step: opposite ask × displayed size | Locked net if completed there (fee 0 / fee-adjusted) | Best step | Actual |
|---|---|---|---|---|---|---|---|---|---|---|
| 1545z | UP 0.07 @ 0.64 | 1.03 s | −0.0448 | 0.36 / 0.33 | 43 | **0** | 0.48 × 240.9 at 38 s | −0.0084 / −0.0103 | the first | −0.0448 |
| 1550z | DOWN 0.09 @ 0.51 | 2.62 s | −0.0459 | 0.49 / 0.46 | 35 | **0** | 0.54 × 1065 at 28 s | −0.0045 / −0.0070 | the first | −0.0459 |
| 1620z | UP 0.09 @ 0.52 | 0.62 s | −0.0468 | 0.48 / 0.45 | 33 | **0** | 0.58 × 16.5 at 20 s | −0.0090 / −0.0114 | the first | −0.0468 |
| 1630z | UP 0.07 @ 0.36 | 0.70 s | −0.0252 | 0.64 / 0.61 | 21 | **0** | 0.72 × 168.1 at 36 s | −0.0056 / −0.0072 | 0.70 × 330 at 42 s: −0.0042 / −0.0058 | −0.0252 |
| (1640z, won) | DOWN 0.09 @ 0.47 | 0.60 s | −0.0423 | 0.53 / 0.50 | 2 | 0 | 0.65 × 87 at 40 s | −0.0108 / −0.0131 | 0.64 at 46 s | +0.0477 |

- **Floor ≥ 0 was never on offer.** The opposite ask was already 5–12c above the break-even price at
  the first step after the fill, and it moved away from there.
- **Depth was not the constraint.** Displayed size at the opposite ask was never below 6 shares
  against 0.07–0.09 held.
- **Loss-limiting completion.** Completing at the first step would have locked a loss of
  $0.0045–$0.0090 (fee 0) in place of the $0.0252–$0.0468 actually lost. The window in which a
  completion still locked a loss of $0.02 or less (fee-adjusted) lasted:

  | Window | Steps offering locked loss ≤ $0.02 | Last such step | Steps offering ≤ $0.01 |
  |---|---|---|---|
  | 1545z | 4 | 60 s | 0 |
  | 1550z | 7 | 59 s | 3 (to 49 s) |
  | 1620z | 3 | 110 s | 0 |
  | 1630z | 13 | 99 s | 4 (to 63 s) |

- Recoverable, in that sense: the four windows lost −$0.1627; completing each at its first step
  would have locked −$0.0275 (fee 0) to −$0.0359 (fee-adjusted, before slippage).
- That is not free money. A completion at the market ask converts a gamble into a sure smaller loss.
  The same rule applied to 1640z turns +$0.0477 into about −$0.011.

### 2b. The same completion rule applied to all 24 windows

Rule: at the first step that reports the opening fill, if no opposite fill exists yet and the opposite
ask is within displayed size, buy the opening quantity there when opening price + ask ≤ cap. The real
later fills that paired the opening are removed.

| Cap | Fires in | Of the four losers, caught | Winners damaged | Total |
|---|---|---|---|---|
| 1.00 | 5 | none | 1510z, 1535z, 1655z slightly | +0.0084 to +0.0219 |
| 1.05 | 8 | 1550z | plus 1635z; 1700z gets worse | +0.0309 to +0.0537 |
| 1.10 | 12 | 1550z, 1620z, 1630z | 1610z +0.0270 → about −0.010; 1530z +0.0032 → about −0.008 | +0.0323 to +0.0663 |
| 1.15 or none | 15 | all four | also 1640z +0.0477 → about −0.012; 1520z +0.0510 → about +0.036 | −0.0122 to +0.0307 |

- A cap at or below 1.00 catches none of the four, because none was ever offered at 1.00.
- A cap wide enough to catch all four also flattens the windows that won on an unpaired or slowly
  paired opening. On this sample the best cap (1.10) is worth +$0.001 to +$0.035, and the cap was
  chosen by looking at these 24 windows.
- The price between the fill and the first step is unknown; the fill was seen 3–6 s after it happened.
  A faster reaction might have found a better or a worse ask: NOT COMPUTABLE.

### 2c. Smaller opening

Rule: halve the opening fill (rounded down to 0.01) and remove the same quantity from the earliest
opposite fills.

- Total +$0.0608 against +$0.0312.
- The whole gain comes from the five single-fill windows: −$0.1150 becomes −$0.0500 (the four
  losers lose $0.0914 less; 1640z wins $0.0265 less).
- The other 19 windows lose $0.0354 of matched profit between them (largest: 1610z −$0.0148).
- This scales the size of an unhedged bet. It helped here because that bet netted negative on Friday
  (4 losses, 1 win). It does not change the odds of the opening.

### 2d. Withdrawing the opening quote on an adverse move

| | |
|---|---|
| Opening fills | 24 |
| Time the opening quote rested before filling | 0.07 s to 4.13 s; median 0.66 s; the four losers 0.62–2.62 s |
| Decision steps between quote insert and fill | **0 in all 24 windows** |
| Openings that could have been withdrawn at the 5 s cadence | **0** |

- The quote was never resting long enough for the loop to look at the book again before it filled.
  **No opening would have been prevented**, in winners or losers.
- Whether a faster loop would have seen an adverse move before the fill is **NOT COMPUTABLE**: there
  is no book between steps.
- This separates the two questions asked: the four openings were **not preventable** by a
  withdraw rule at Friday's cadence; the fills were **partly recoverable** (loss-limiting only, 2a).

## 3. Strict floor guard after the opening

Rule: once a position exists, a fill is accepted only up to the size that keeps worst-case net ≥ 0,
or that raises a negative floor. The opening from flat is unchanged. This is the worst-case test:
each leg of a new rung must be safe on its own, since its partner may never fill.

| | |
|---|---|
| Windows changed | 17 |
| The five post-lock losses | 1505z −0.0098 → +0.0006; 1525z −0.0089 → +0.0004; 1615z −0.0104 → +0.0012; 1625z −0.0136 → +0.0009; 1700z −0.0138 → +0.0041 |
| Also | 1515z −0.0021 → 0.0000 |
| Avoided losses | 7 windows, +$0.0753 |
| Foregone upside | 10 windows, −$0.1255 |
| Total | **−$0.0190** (actual +$0.0312) |

Largest foregone: 1520z +0.0510 → +0.0170; 1605z +0.0278 → +0.0007; 1510z +0.0247 → +0.0018;
1650z +0.0149 → +0.0009; 1540z +0.0133 → 0.0000. One window improves by chance: 1655z +0.0262 → +0.0357.

- The guard works as intended on the five windows. It fails overall because a secured floor of a
  fraction of a cent admits almost no new rung (a clip costs $0.01–$0.04), so the position stops
  growing after the first pair. On Friday the $0.02 dip is what paid for the next pair.
- The four never-paired openings are untouched: their loss is the opening itself.
- This matches the live lock-and-grow A/B of 5 December, which the close report scored as noise.

## 4. Late start (1515z)

1515z was blocked until 216 s, then opened at 224 s with UP 0.05 @ 0.97 and settled −$0.0021.

| Rule | Windows changed | Result |
|---|---|---|
| 4a. No opening if the first order would be later than 120 s | 1 (1515z → 0) | +$0.0333 |
| 4b. After any decision gap over 20 s, completion only | 6 | +$0.0239 |

- 4a touches only 1515z and saves $0.0021. No other window had its first order after 44 s.
- 4b also restricts the windows that resumed after a mid-window block. It saves 1515z and 1615z
  (−0.0104 → +0.0070) but gives up more in 1655z (+0.0262 → +0.0036) and 1605z (+0.0278 → +0.0198).
- The real fix for 1515z is upstream: the 140–200 s cost-basis blocks hit eight windows
  (`REFERENCE.md` §5). That is an accounting defect, not a trading rule.

## 5. Conclusions for the owner

1. **Post-lock stranded rungs (−$0.0565): fixable in isolation, not profitably.** A strict guard or a
   freeze removes them and costs $0.05–$0.08 more in foregone pairs on the same day.
2. **Never-paired openings (−$0.1627, 74% of losses): not preventable, only cappable.** No withdraw
   was possible, no floor ≥ 0 completion was ever offered. A first-step taker completion caps each at
   about −$0.005 to −$0.012 but is a zero-edge trade that also caps the lucky ones.
3. **Opening size** is the only lever that reduces that loss without a pricing assumption, and it is
   variance control, not edge.
4. **Late start**: a 120 s opening cutoff is harmless and worth $0.0021 here.
5. None of these reaches a total that is distinguishable from +$0.0312 at this sample size. What the
   reconstruction does establish is where the loss sits: in the unhedged opening leg, which has no
   information advantage. A rule that only rearranges inventory after the opening cannot fix that.
