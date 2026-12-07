# Friday reference: why losing windows differed from winning windows

Campaign `btc5m-campaign-20261204-1505z`, 24 windows. Settled figures are venue-settled; everything
else is reconstructed from the 194 venue-confirmed fills and the 866 logged decision steps
(`data/windows.json`, `data/win_vs_loss.json`, `data/window_states.csv`). Sample size is 14 wins and
10 losses at $0.0x size: these are descriptions of one campaign, not estimates of an edge.

## 1. The answer in one table

Every window falls in one of three classes, decided by the inventory it held at the close.

| Class at the close | Windows | Settled sum | Outcome |
|---|---|---|---|
| Win-Win (profit ≥ 0 under both outcomes) | 11 | **+$0.1621** | all 11 won, whichever side settled |
| Not Win-Win, larger side won | 3 (1605z, 1640z, 1650z) | +$0.0904 | directional luck |
| Not Win-Win, larger side lost | 10 | **−$0.2213** | all 10 losses |
| Total | 24 | +$0.0312 | |

- No window that ended Win-Win lost. No losing window ended Win-Win.
- Among the 13 windows that ended unbalanced, the larger side won only 3 times. The unmatched
  leg had no directional skill; it was adversely selected.
- Campaign P&L therefore splits as matched-pair profit +$0.2735 and residual P&L −$0.2423.

## 2. The ten losses are two kinds

| Kind | Windows | Settled sum | What happened |
|---|---|---|---|
| A. Opening leg never paired | 1545z, 1550z, 1620z, 1630z | **−$0.1627** (74% of all losses) | one maker fill of 0.07–0.09 shares, then the other side moved away and never came back |
| B. Win-Win reached, then a new rung filled on one side only | 1505z, 1525z, 1615z, 1625z, 1700z | −$0.0565 | a fresh two-sided rung was posted from a balanced position; one leg filled, its partner did not |
| C. Late start after an account block | 1515z | −$0.0021 | first fill at 254 s at 0.97, then 0.26 DOWN at 0.01 |

Kind A, fill by fill:

| Window | Opening fill | Side's mid 30 s later | Worst mid afterwards | Best taker pair cost seen afterwards | Settled |
|---|---|---|---|---|---|
| 1545z | UP 0.07 @ 0.64 at 33 s | −0.26 | −0.63 | 1.12 | −0.0448 |
| 1550z | DOWN 0.09 @ 0.51 at 25 s | −0.12 | −0.50 | 1.05 | −0.0459 |
| 1620z | UP 0.09 @ 0.52 at 14 s | −0.275 | −0.515 | 1.10 | −0.0468 |
| 1630z | UP 0.07 @ 0.36 at 30 s | −0.095 | −0.35 | 1.06 | −0.0252 |

- In each, the controller rested one completion order on the other side and held the filled side
  (`HEAVY_SIDE_BELOW_COST` for 20–42 consecutive steps). It never crossed, because no pair at or
  under 0.90 was ever on offer. It did not force a pair.
- The opening fill is the only fill the floor guard does not bound. It lowered the worst case by
  $0.039 on average (up to $0.0495). Every later floor-lowering fill was held to $0.02 or less.
- 1640z is the same shape (DOWN 0.09 @ 0.47, never paired) and won +$0.0477 because DOWN settled.
  Five single-leg windows: one won, four lost, net −$0.1150.

Kind B, the fill that ended the Win-Win:

| Window | Peak floor before | Breaking fill (state: balanced) | Time | Fills after it | Settled |
|---|---|---|---|---|---|
| 1505z | +0.0082 | UP 0.06 @ 0.30 | 193 s | 0 | −0.0098 |
| 1525z | +0.0100 | UP 0.09 @ 0.21 | 260 s | 0 | −0.0089 |
| 1615z | +0.0070 | UP 0.06 @ 0.29 | 218 s | 0 | −0.0104 |
| 1625z | +0.0050 | DOWN 0.06 @ 0.31 | 116 s | 0 | −0.0136 |
| 1700z | +0.0070 | UP 0.04 @ 0.48 | 74 s | 0 | −0.0138 |

- Each loss is inside the $0.02 dip the controller allows per cycle. The guard worked as built;
  the dip was simply not recovered because the partner leg never filled.
- In four of the five, the best taker pair cost seen after the break was 1.06–1.11. In 1625z one
  step sample showed 0.85 against the marginal leg at 124 s and no completion was sent; the live
  gate prices against the held average basis with slippage and fee, and this was not investigated further.
- Three of the five breaks came at 193 s or later, with little time left for the partner to fill.

## 3. Winners and losers, feature by feature

Median unless stated. W = 14 winning windows, L = 10 losing windows.

| Feature | Winners | Losers | Separates them? |
|---|---|---|---|
| First fill time | 24.2 s | 26.9 s | no |
| First-leg price | 0.48 (6 of 14 at ≥ 0.50) | 0.485 (5 of 10 at ≥ 0.50) | no |
| First-leg side went on to settle as winner | 10 of 14 | 3 of 10 | yes, but known only afterwards |
| First-leg side's mid 30 s after the fill | +0.005 | −0.040 | yes |
| Worst later mid of the first-leg side | −0.17 | −0.24 | weakly |
| Second side filled at all | 13 of 14 | 6 of 10 | **yes** |
| Time single-sided (windows that paired) | 4.9 s | 5.5 s | no |
| Maximum imbalance during the window | 0.085 shares | 0.09 shares | no |
| **Imbalance at the close** | 0.02 shares | 0.07 shares | **yes** |
| Matched quantity (mean) | 0.20 shares | 0.10 shares | yes |
| Average matched pair cost | 0.9404 | 0.9511 | weakly |
| Matched profit (mean) | +0.0174 | +0.0079 | yes |
| Maker fills (mean) | 8.8 | 5.2 | yes |
| **Taker completions** | 18 fills in 9 windows | 1 fill in 1 window | **yes** |
| Win-Win reached at some point | 13 of 14 | 6 of 10 | yes |
| Time of first Win-Win | 30.2 s | 33.0 s | no |
| YES mid range over the window | 0.53 | 0.52 | no |
| Reversals of 10c or more | 3 | 2 | no |
| Steps spent holding the heavy side | 7.5 | 29.5 | yes (a symptom) |

What this says:

1. **Entry timing and first-leg price did not differ.** Winners and losers opened at the same time
   and the same prices. Nothing visible at entry separated them in this sample.
2. **The imbalance path looked the same until the end.** Maximum imbalance was one clip in both
   groups. The difference is whether the last open cycle closed: 0.02 shares left over against 0.07.
3. **Completion is the separator.** Winners got the second side (13 of 14) and kept getting it.
   Losers either never got it (4) or failed to get it on their last cycle (5).
4. **Taker use tracks winning but did not cause it.** A taker completion fires only when the
   lighter side becomes cheap enough for a pair at or under 0.90. That happens when the price swings
   back, which is the same event that lets maker completions fill. All 19 taker fills bought the
   lighter side and all 19 raised the floor.
5. **Price movement.** The size of the move (range, reversals) was the same. What differed was its
   direction relative to the leg just filled: in losers the filled side fell 4c in the next 30 s
   and kept going; in the four single-leg losses it fell 10–28c in 30 s.

## 4. Did later trades improve or destroy the Win-Win?

- 19 of 24 windows reached Win-Win, first at a median of 30 s into the window.
- The controller then keeps cycling: from a balanced position it posts a new rung on both sides.
  The first leg to fill lowers the floor (by at most $0.02); the partner raises it again.
- Counted over the campaign: 63 fills took a position out of Win-Win. **55 of those were restored**,
  median 10.5 s later (90th percentile 38 s). 8 were not, one per window, and those 8 windows
  ended not Win-Win (5 lost, 1515z lost, 1605z and 1650z won on direction).
- By inventory state when the fill arrived:

  | State at fill | Fills | Sum of floor change |
  |---|---|---|
  | Flat (opening) | 24 | −$0.9465 |
  | Balanced (new rung) | 72 | −$1.1165 |
  | Adds to larger side | 5 | −$0.0783 |
  | Buys lighter side | 93 | **+$2.0025** |

- So later trades did both, by design. Cycling after the first Win-Win produced most of the matched
  profit and also the five kind-B losses.
- Hindsight arithmetic on the realized fills (not a tested rule): freezing each window the first time
  it is Win-Win after 150 s would have settled +$0.0618 instead of +$0.0312; freezing at the very
  first Win-Win would have settled −$0.0474, because it gives up the cycling profit and keeps the
  opening-leg losses. Both differences are far inside the campaign noise (about ±$0.15 per 24
  windows in the close report).

## 5. What PMData should be asked, given these differences

The PMData replay (10 November windows, hypothetical fills, inferred settlement; figures as reported
to this task, the replay itself was not located in git) said: FRIDAY −3.31 (paired −2.81), pure
maker −0.97, maker + capped selective completion +0.26 (paired +7.90, residual −7.41), taker-led
variants negative, uncapped taker worst, residual inventory drives losses.

| Friday finding | PMData statement | Consistent? | Specific question for PMData |
|---|---|---|---|
| Losses are the unmatched residual (−0.2423), not the pairs (+0.2735) | residual drives losses | yes | none |
| Completion-only taker, capped, always raised the floor | capped selective completion is the best arm; uncapped taker the worst | yes | none |
| Matched pairs cost 0.9288 on average and earned money | the replay's FRIDAY arm has **paired −2.81** | **no** | The replay's FRIDAY arm is not reproducing the live pair economics. Check it against invariants R2, R4, R6 and R9 in `REFERENCE.md` (post-open floor drop ≤ $0.02, almost no adds to the larger side, taker pair ≤ 0.90, average pair cost under the 0.96 cap) before using its verdict. |
| 74% of losses are opening legs that never paired; entry time and price did not predict them | — | open | After a touch fill that rested under a second, how often is the other side fillable at pair ≤ 0.96 within 30 s, by pre-fill book state (depth at the touch on each side, last trade direction)? This needs the trade-and-depth tape, which the step log does not have. |
| Kind-B losses are new rungs opened from Win-Win, three of five at 193 s or later | — | open | Does stopping new rungs late in the window keep the pair profit while removing late unpaired legs? Replay the Friday ledger rules on PMData windows with and without a cutoff; Friday alone cannot decide it. |

These are narrow checks on the reference controller. None of them is a redesign.

Already tested live after Friday, so not re-proposed here (reports on `origin/release/pmdata-analysis-oneshot`):

- **Lock-and-grow** (do not let a new rung lower an existing lock; the direct remedy for kind B):
  A/B on 2026-12-05, control −$0.0421 against lock-and-grow −$0.0684 over 24 windows; the report
  calls the difference noise (`reports/l5_btc5m_lockgrow_ab_campaign_close_20261205.md`).
- **No averaging down**: A/B on 2026-12-05/06, guard off −$0.0418 against guard on −$0.0263;
  within noise (`reports/l5_btc5m_navd_ab_campaign_close_20261206.md`).

The lock-and-grow campaign also had the opt-in recovery legs active (its report attributes the arm
difference to them), so it was not a clean repeat of the frozen Friday configuration. That is one
more reason to hold the reference fixed when comparing.
