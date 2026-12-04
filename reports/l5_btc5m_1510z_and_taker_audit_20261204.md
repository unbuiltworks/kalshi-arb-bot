# L5 BTC5m: 1510z reconstruction and taker/settlement audit (2026-12-04)

This is a read-only analysis. Sources are the l5-btc5m-live deploy e38cf464 logs (STEP, SESSION_REPORT, MIDWINDOW_SETTLEMENT, BLOCKED) and the l5-pmus-live logs (L5_LIVE_SETTLED, L5_VENUE_COST_ATTESTATION, L5_OTHER_STRATEGY_COST). The code was read at /home/user/wt-fix @ 99e4a7bc3. Every P&L figure below is settlement arithmetic on venue-confirmed fills at tiny size (0.0x contracts). None of it is evidence of EV.

## A. 1510z timeline (15:10:20 to 15:14:31Z)

YES quote = bid/ask. `own` = our price for that side. `t` = seconds into the window.

| t | YES b/a | p_up | why | placed (side own qty) | fills that step | payU/payD after |
|---|---|---|---|---|---|---|
| 22 | .41/.43 | n/a (strike not fetched) | STRADDLE_RESTING | UP .41 x.08, DOWN .57 x.08 (DOWN rejected: post-only would cross) | - | - |
| 32 | .44/.45 | .42 | PAYOFF_NO_QUANTITY (UP HOLD) | DOWN .55 x.08 | UP .08@.41 | +.047/-.033 |
| 37 | .28/.29 | .38 | RESTING | UP .28 x.07, DOWN .71 x.02 | DOWN .08@.55 | +.003/+.003 (first pair .96) |
| 44-57 | .32-.37 | .34-.36 | RESTING / PAYOFF_NO_QTY | small rungs | UP .07@.28, DOWN .02@.71, .05@.61, .02@.67 | -.004/+.016 |
| 63 | .39/.40 | .34 | HOLD: DOWN HEAVY_SIDE_BELOW_COST | - | UP .02@.35 | +.009/+.009 |
| 69-95 | .26 to .39 (swinging +/-10c every 7s) | .29-.38 | RESTING, requotes, 1 CANCEL_PENDING | rungs at touch each step | UP .06@.31, DOWN .02@.67 | +.037/-.004 |
| 102-143 | .19-.26 (UP side cheap) | .23-.30 | 8 steps HOLD, UP HEAVY_SIDE_BELOW_COST; DOWN .62 x.04 resting | - | DOWN .04@.62 (at 15:12:24) | +.012/+.012 |
| 148-173 | .30 to .49 (rebound) | .29-.44 | RESTING | UP .42/.39/.49, DOWN .57/.60 | UP .04@.42, DOWN .02@.57, DOWN .02@.60, UP .04@.49 | +.032/-.008 |
| 180 | .65/.66 (spike) | .59 | **COMPLETING_CROSS** | **DOWN .36 x.04 TAKER** | DOWN .04@.35 (taker) | +.018/+.018 |
| 185-192 | .54 to .65 | .63 | RESTING, then CROSS | UP .54, UP .65 (PO), **DOWN .36 x.03 TAKER** | UP .03@.54; DOWN .03@.31 (taker, 5c improvement) | +.022/+.022 |
| 199-210 | .65-.67 | .70-.75 | CROSS refused, TAKER_PAIR_NOT_PROFITABLE x3 | UP .65 (rejected), UP .67 | UP .03@.65, UP .02@.67 | +.040/-.011 |
| 215 | .82/.83 | .67 | **COMPLETING_CROSS** | **DOWN .19 x.05 TAKER** | DOWN .05@.19 (taker) | +.030/+.030 |
| 220-247 | .64 to .87 | .75-.83 | RESTING, 2 CANCEL_PENDING | small UP/DOWN rungs | - | - |
| 252 | .42/.44 (crash back) | .67 | RESTING | UP .42 x.04, DOWN .56 x.01 | UP .04@.42, DOWN .01@.56 | +.048/+.018 |
| 259-264 | .63-.71 | .72 | CROSS refused, TAKER_PAIR_NOT_PROFITABLE x2 | UP .70, UP .63 (maker) | UP .02@.70, UP .03@.63 | +.065/-.015 |
| 270 | .48/.50 | .66 | PAYOFF_NO_QTY (UP HOLD) | DOWN .50 x.08 | DOWN .08@.50 (filled during close cancel) | **+.0247/+.0247** |

The final position was UP 0.48 / DOWN 0.48. Cost was 0.4553, which is 83% of the $0.55 cap. The pair cost was 0.9485. There were 25 fills, 19 cancels, and several post-only rejects (they show up as CANCELLED / venue REJECTED). Venue fees were 0.

### What produced 1510z

1. **Market path (luck).** YES moved through roughly 0.19 to 0.87 with at least 6 reversals of 15-40c. Each side touched cheap prices more than once: UP at 0.28/0.31, DOWN at 0.19/0.31/0.35. A post-only rung resting at the touch on whichever side was cheap got filled on the next swing. Fill count is a function of the number of reversals crossing our rungs. It is not a function of quote aggressiveness, which was the same as in 1505z.
2. **Quote placement (controller).** Every RESTING step quotes at the touch on both sides: UP at the YES bid, DOWN at 1 - YES ask + 0.01. Size is small (0.02-0.08). Requotes happen every ~5-7s, about one STEP per cycle. CANCEL_PENDING costs only one cycle. Small clips plus fast replenishment let each oscillation leg fill one rung.
3. **Imbalance guard (controller).** HEAVY_SIDE_BELOW_COST held the heavy side for 8 consecutive steps (t=102-143) instead of averaging down. PAYOFF_NO_QUANTITY "HOLD: negative_edge_not_a_hedge" blocked adding the already-long side several times. So the heavy side was never extended deeply: unmatched exposure stayed at 0.08 or less throughout.
4. **Taker completions (controller + path).** All three came from STRADDLE_COMPLETING_CROSS when a spike made the light side cheap. In each case the unmatched leg plus the offer was 0.84-0.85 at the marginal leg, or less against the average basis (the execution gate `taker_completion_ok(basis_px, worst)` uses the held average). That is comfortably under COMPLETION_PAIR_COST_MAX 0.90. Five other cross attempts were refused with TAKER_PAIR_NOT_PROFITABLE when the spike was too small, so the gate worked as designed.
5. **Timing (luck).** The final balancing DOWN .08@.50 filled at 15:14:30, during the close-cancel ("filled_while_cancelling"). Without it, payD would have been -0.015 and the window would not have been win/win. One fill at the bell decided the classification.

### Contrast

- **1505z (trend down, YES 0.21 drifting to 0.01).** The cheap side was persistently UP. HEAVY_SIDE_BELOW_COST correctly held UP most of the time, but RESTING steps still re-quoted UP. The fill UP .06@.30 at t=200 (a rung placed at t=193 after a brief bounce to .39) was followed by a collapse to 0.14 then 0.01. The completing DOWN .71 x.06 never filled, because DOWN went to 0.99. Final: UP .38 / DOWN .32, payD -0.0098 (settled DOWN). The failure was a same-side add at a mid-window price on the side that was trending to zero, with no reversal afterwards to complete it.
- **1515z (not a strategy outcome).** The window was **blocked from 15:16:12 to 15:18:32 (~2m20s, ~30 BLOCKED steps)** with ACCOUNT_RISK_SAYS_UNREADABLE / UNRESOLVED_COST_BASIS:1. The cause was the 1510z cost basis: the account service refused at 15:16:03 with FILLS_DO_NOT_ACCOUNT_FOR_THE_POSITION, held 0.05 vs fills 0.48 (most likely a mid-redemption position snapshot), and only attested at 15:18:36. Trading resumed at t=217 with YES already at 0.78-0.98. It produced UP .05@.97 + DOWN .05@.02 (pair .99) and a 0.26 x 0.01 DOWN lottery residual. Settled at -0.0021. Each successful window will block the next window's first ~2.5 min, which is exactly the oscillation time 1510z used. **This is the most actionable controller-side finding.**

### Testable conditions and policies

| # | Policy / condition | Controller or luck | Test |
|---|---|---|---|
| 1 | Fill count scales with the number of YES reversals of 10c or more. 1510z had ~6, 1505z ~3 shallow ones. Gate or size entry on a realized-oscillation measure (e.g. 60s range of 15c or more and at least 2 sign changes of 5s mid moves), not on p_up. | luck, measurable | Regress fills/window and win_win on the per-window reversal count over all campaign windows. |
| 2 | Keep touch quoting with 0.02-0.08 clips and a ~5s requote. It is what turned oscillation into fills. | controller | Hold constant; it is already right. |
| 3 | Forbid same-side adds on the heavy side unless the add improves the locked floor, i.e. min(payU, payD) does not fall (1505z t=193 UP .30 broke this). Today PAYOFF_NO_QUANTITY covers this only intermittently, and RESTING steps bypass it. | controller | Replay 1505z: the UP .06@.30 rung should be refused, and the final would have been ~UP .32 / DOWN .32 with payD of about +0.008. |
| 4 | Late-window (t > 200s) rule: only rungs that complete or reduce imbalance. No new straddle rungs on the heavy side. | controller | 1505z and 1510z replay; 1510z's late UP .70/.63 fills also made payD -0.015 until the bell fill. |
| 5 | Taker completion: keep the 0.90 cap against both the marginal unmatched leg and the average basis. Today the gate uses the average basis only. | controller | Check that 1405z E48W007G15P7 (marginal pair .93+.05=.98 at limit) would be refused. |
| 6 | Do not let the account-service cost-basis attestation for window N block window N+1 when the N fills are venue-confirmed and the sibling ledger agrees. Pre-attest at close, or exclude a just-closed market from UNRESOLVED until it has redeemed. | controller/infra | 1515z lost 140s. Measure BLOCKED seconds per window across the campaign. |
| 7 | A win/win that depends on a close-time fill (1510z) is luck. Count win_win only when it holds at t of 270s or less. | measurement | Report both. |

## B. Taker (sent_post_only=false) audit, today

| window | order | side | limit (own) | venue avgPx (wire) | own exec | qty | booked cost | qty*own | venue fee | exp fee @0.07*p(1-p)*q | pair at fill (marginal / avg basis) | gate |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1405z | E48W007G15P7 | DOWN | 0.05 | 0.97 | 0.03 | 0.02 | **0.0010 (at limit) at 14:10 report** | 0.0006 | 0 | 0.00004 | .93+.03=.96 / .78+.03=.81 | completion cross (avg-basis gate) |
| 1510z | E49T2H6015PB | DOWN | 0.36 | 0.65 | 0.35 | 0.04 | 0.0140 | 0.0140 | 0 | 0.00064 | .49+.35=.84 / .37+.35=.72 | COMPLETING_CROSS, TAKER pair ok |
| 1510z | E49T5WRG15P9 | DOWN | 0.36 | 0.69 | 0.31 | 0.03 | 0.0093 | 0.0093 | 0 | 0.00045 | .54+.31=.85 / .38+.31=.69 | same |
| 1510z | E49TB3K015PB | DOWN | 0.19 | 0.81 | 0.19 | 0.05 | 0.0095 | 0.0095 | 0 | 0.00054 | ~.66+.19=.85 / .42+.19=.61 | same |

There were no takers in 1505z, 1515z or 1520z. All 1505z-campaign takers are booked at venue own price, so the 1405z limit-price booking bug does not recur at 99e4a7bc3. Venue `venue_fees` = 0.0000 and makerCommissionsBasisPoints=0 on every order. The expected fee at the 0.07 coefficient would be well under $0.01 per order, and the historical venue rows charge fees in whole cents (e.g. 0.14 on 8.84 qty), so a zero fee is consistent with rounding at 0.0x-contract size. **Do not extrapolate fees=0 to larger size.** The TAKER_PAIR_NOT_PROFITABLE_AT_VENUE_FEE check still applies.

1405z restatement: the bot booked 0.2676 / payoffs .0124/.0924. The venue cost is 0.2672 / .0128/.0928. Sequence: the account service refused at 14:10:28 (VENUE_PRICE_DISAGREES 0.03 vs 0.05) and again at 14:12:59 and 14:23:21 (ORDER_COST_DIFFERS 0.0006!=0.0010). It **attested at 14:33:46** (VENUE_FILLS_EQUAL_SIBLING_LEDGER, new_pnl 0.0128, delta +0.0128). Resolved; the venue figure is used.

## Settlement reconciliation

| window | fills | cost (report = recomputed) | U/D qty | settled side | payoff arithmetic | MIDWINDOW settled_pnl | pmus-live | attestation |
|---|---|---|---|---|---|---|---|---|
| 1405z | 15 | 0.2672 (report 0.2676, see above) | .28/.36 | UP | +0.0128 | (pre-range) | restated 0.0128 | VENUE_FILLS_EQUAL 14:33:46 |
| 1505z | 15 | 0.3298 | .38/.32 | DOWN (yes 0) | -0.0098 | -0.0098 | LIVE_SETTLED -0.0098, SIBLING_FEED_ATTESTED | confirmed 15:12:37 |
| 1510z | 25 | 0.4553 | .48/.48 | either | +0.0247 | +0.0247 (15:16:14; first attempt 15:10:57 VENUE_ERROR:HTTPError, retried) | no LIVE_SETTLED line; refusal 15:16:03 FILLS_DO_NOT_ACCOUNT_FOR_THE_POSITION | VENUE_FILLS_EQUAL 15:18:36, 0.0247 |
| 1515z | 3 | 0.0521 | .05/.31 | UP (yes 1) | -0.0021 | -0.0021 | LIVE_SETTLED -0.0021 | confirmed 15:22:38 |
| 1520z | 11 | 0.3990 | .45/.45 | DOWN | +0.0510 | (report only in range) | LIVE_SETTLED +0.0510 | confirmed 15:27:39 |

Every window matches payoff arithmetic from venue fills. The l5-pmus-live HB showed `readable: true` throughout. Campaign-window sum (1505z-1520z): -0.0098 + 0.0247 - 0.0021 + 0.0510 = **+0.0638 settled**. realized_today_after on the account went from -79.2064 to -79.1328 (the account-wide figure is dominated by earlier history).

### Discrepancies / flags

1. **UNRESOLVED_COST_BASIS:1 blocked 1515z for ~140s** after the 1510z settlement. The trigger was 1510z's attestation lag: a position snapshot of 0.05 vs fills of 0.48. Unresolved was not 0 between 15:16:03 and 15:18:36. Will recur after every window with many fills.
2. The 1405z bot SESSION_REPORT still shows the pre-restatement 0.2676 / 0.0124. It is only corrected in the account ledger.
3. The 1510z midwindow settlement first failed with VENUE_ERROR:HTTPError and succeeded on retry. Not a P&L issue.
4. The 1405z taker passed at a marginal pair of ~0.96-0.98 because the gate uses average basis. This is not a breach of the coded rule, but it is looser than the 0.90 intent suggests.
