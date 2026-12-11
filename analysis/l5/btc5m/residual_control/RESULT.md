# BTC5m residual control: attribution, gate evaluation and the $5/window arithmetic (2026-12-11)

Labels: per-window settled figures are **settlement arithmetic on venue-confirmed fills** (they agree with the logged
`settlement_pnl` in every window where that was logged). Every gate effect is **MODELLED** (fills are removed
from the tape counterfactually; nothing was replayed, and replay has not matched live).

Data: the SESSION_REPORT rows (orders, fills, by_strategy) and MIDWINDOW_SETTLEMENT / SETTLE_RECON lines of two
campaigns: deploy a36714fa (03:15–05:15Z Dec 11, 17 filled windows, +$0.0327) and deploy 9a98961f
(23:25Z Dec 10–01:05Z Dec 11, 21 filled windows, +$0.0107). 38 filled, settled windows; net +$0.0434.
The Railway log dumps are the session's saved copies (outside the repository); `ld2.py` reads them.
Scripts: `attr.py` (order tape, ACC/STRADDLE tagging by subset-sum against by_strategy),
`val.py` (FIFO pairing, so every dollar is a pair margin or a residual lot), `causes.py`, `gates.py`.

## 1. Where the residual came from (causes.py)

38 windows: matched pairs +$0.2844 on 4.32 pair-contracts ($0.066/pair, average pair cost 0.934);
residual lots −$0.2410. **21 of 21 residual lots lost (0 wins), across 16 windows.** At the prices paid, about 4.3
of those 16 windows should have gone the residual's way. P(0 of 16) ≈ 0.001. A residual is selected
adversely: it survives because the completion did not fill, and the completion fails to fill when the held side
is falling.

| cause | lots | qty | settled $ | wins |
|---|---|---|---|---|
| ACC directional add on balanced book, late (t_left < 130 s, mostly 0.03–0.22) | 9 | 1.00 | −0.0964 | 0 |
| STRADDLE opening leg, completion never filled | 2 | 0.14 | −0.0598 | 0 |
| ACC EXTEND while that side was already unmatched | 6 | 0.23 | −0.0542 | 0 |
| ACC directional add on balanced book, mid-window | 4 | 0.09 | −0.0306 | 0 |

The 03:15–05:15Z campaign alone: extend-while-unmatched −0.0460 (all 5 lots in 0350z), late directional −0.0244
(0345z, 0415z, 0455z), mid directional −0.0182 (0315z, 0405z), opening orphan −0.0150 (0410z); total −0.1036
against +0.1363 of pair margin. The 0315z residual is an ACC directional DOWN add at 0.41 after the straddle's
completion of 0.09 had already balanced the book. It is not a double-completion defect.

Why the completions never filled (the 03:15Z order rows): every completion rested at the core cap
`floor(0.96 − average held cost)`. That was 0.70 (0345z), 0.73 (0350z), 0.67 (0405z), 0.71 (0410z), 0.75 (0415z)
and 0.62 (0455z), while the completion side rallied away. Each was withdrawn by the late cutoffs (cancels at
t_left ≈ 44–150 s), and no window had a completion refused by a cap. The cause is the price cap plus adverse
movement, not the time cutoff or a cancel race.

Break-even completion (candidate b), checked where STEP books exist (0020z, 0030z, 0035z): the completion
side's ask reached break-even (1 − lot price) in 1 of 3; the other two missed by 2c. Adaptive completion,
which is already ON in the 05:50Z campaign, covers this ground (JOIN within the $0.05 budget). (b) was not
implemented: it would duplicate a live A/B that is still running.

## 2. Gate evaluation (gates.py), MODELLED, 61 guarded ACC adds, 38 windows

Δ is the change in settled net per window from removing the gated adds together with the pairs they formed.
CIs are 95% bootstraps over windows. Random thinning removes the same number of guarded adds at random
(3000 draws).

| rule | blocked | Δ $/window [95% CI] | random-thin Δ | P(random ≥ rule) |
|---|---|---|---|---|
| no extend while unmatched ≥ 0.03 | 17 | −0.00030 [−0.0025, +0.0028] | +0.00020 | 0.74 |
| no extend while unmatched ≥ 0.10 | 5 | +0.00016 [−0.0007, +0.0014] | +0.00008 | 0.45 |
| no extend while unmatched ≥ 0.12 | 3 | +0.00035 [−0.0004, +0.0015] | +0.00004 | 0.21 |
| no late (<120 s) cheap (<0.20) add on balanced book | 10 | −0.00027 [−0.0029, +0.0018] | +0.00013 | 0.75 |
| no add on balanced book with < 100 s left | 9 | +0.00015 [−0.0023, +0.0021] | +0.00012 | 0.51 |
| no 3rd+ consecutive same-side add | 2 | +0.00049 [0.0000, +0.0015] | +0.00003 | 0.05 (one window, 0350z) |

No rule is distinguishable from noise or from random thinning. The late cheap adds that failed (−0.078) are
offset by late cheap adds that formed very cheap pairs: 0030z UP 0.05 completed at 0.76 (+0.038), and 0335z
DOWN 0.13–0.14 completed at 0.62. Blocking them cuts profitable pair formation. Every effect is about 1/10000 of
the $5/window goal.

Implemented: the smallest correction, default off, for shadow or bounded A/B only.
`L5_BTC5M_DACC_RESIDUAL_EXTEND_MAX_QTY=X` makes a DACC directional add (side already ≥ the other)
`DACC_RESIDUAL_EXTEND_GATE` while the side's FILLED unmatched quantity is ≥ X. It never blocks completions;
resting orders do not count. Garbage, 0, negative or non-finite values fail closed. Unset is byte-identical.
X = 0.12 is the only setting with a non-negative point estimate. It is not evidence for arming.

## 3. $5/window arithmetic (honest, no capital change)

- Observed: 0.114 pair-contracts/window × $0.066 = $0.0075/window of pair margin; residual −$0.0063/window;
  net $0.0011/window. Fill rate 58% of 308 orders (41 post-only rejects).
- With zero residual, $5 needs 76 pairs/window (~$71 of pair cost per window). That is 665× today.
- If the residual stays in today's proportion (net $0.010/pair), it needs about 500 pairs/window (~$467 per window).
- What binds, in order:
  1. Valuation/price gate. DACC candidates were refused `DACC_SIDE_FALLING` 372× against 243 `DACC_CANDIDATE`,
     and the core entry was refused `PAYOFF_NO_QUANTITY` 353× (681 STEP lines). Earlier analysis
     (238e5109) also found Win-Win rejecting 83% of adds.
  2. Clip $0.10/order: 76 pairs at ~0.15 contracts per order is about 1000 fills a window, and the submission
     budget is 960 per campaign.
  3. Exposure $2.00 (binding_exposure_usd): 35× too small.
  4. Window loss cap $0.50 and gross ceiling $10.
  5. Book depth binds last: the median at-touch depth of min(bid, ask) is 148 shares (p10 is 8).
- The pair margin is real but tiny. Today's settled evidence cannot reach $5/window by sizing alone: it needs both
  a higher per-pair edge and two to three orders of magnitude more paired volume. Each step would need its own
  settled evidence.
