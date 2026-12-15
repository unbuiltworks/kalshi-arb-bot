# BTC5m opening: avoiding the first leg bought just before an adverse move (OFFLINE; SIMULATED/REPLAY)

**Everything here is SIMULATED/REPLAY on recorded public book + trade tape. No live parity has been shown for this
replay (CLAUDE.md: offline replay failed parity with live). Nothing is a fill, realized P&L, or evidence of an edge.**
No venue, Railway, credential or network use. The worktree at c2c8bb95 was read only.

## Verdict

**No pre-fill-observable rule survives.** Across about 40 features and about 25 rule arms, nothing reduces the one-leg
rate or improves simulated net beyond noise, in either fill model, in either half of the data.

- The few arms with a positive point estimate (QUIET nchg10, QUIET ntr10, CANCEL k=1) gain $0.03 to $0.21 per 91
  windows, their intervals include zero, and they do not win in all six wake phases.
- Three families are reliably **worse** than the baseline and should not be tried live: quoting deeper (bid-3, bid-4),
  delaying the first tick, and withholding or deepening one "pressured" leg.
- I recommend **no opening filter**. The only thing worth adding is default-off **logging** of two fields (section 6).

## 1. Data and model

- Data: `/tmp/claude-0/s/528723647497/scratchpad/calib_dl` (depth top-5 + public trades), 2026-12-10 23:25Z to
  2026-12-11 06:55Z, 91 complete windows (44 UP, 47 DOWN). This is the same set as `open_admission_v2`.
- Resolution: I re-loaded it at event level (about 9 book snapshots/s, about 900 trades/min) instead of the 1 s grid,
  so sub-second fills and pre-placement features can be measured (`ev.py`).
- **No BTC spot / underlying feed is recorded for these windows.** Spot momentum could not be tested. The
  market's own mid, trade flow and trade-price range are used as proxies.
- Taker side is not recorded; signed flow is inferred from trade price versus the mid, which is weak.
- Opening model (`sim.py`), opening only, 0.5 shares a side:
  - Decision ticks every 6 s (the live lane's observed step cadence), first tick at 2..7 s. Every arm is run for all
    six phases and averaged, which removes most of the start-time lottery.
  - At the first tick up to 60 s with both mids in [0.40, 0.60]: buy UP and DOWN post-only at best bid - 2 ticks,
    pair shaded to 0.96. The order is live 0.2 s after the decision.
  - THROUGH: fills on a public trade strictly through our price, or the book crossing it. QUEUE: THROUGH, or volume
    at our price exceeding the displayed size at that level plus ours.
  - After the first fill the light leg keeps resting. From +1 s to opening +120 s a taker completes when heavy price +
    light ask + fee is within **0.98 all-in** and the loss is within $0.10. The band and cap are unchanged everywhere.
  - Otherwise the window is ONE_LEG and settles on the recorded outcome.
- Labels: **ADV10 / ADV30** = pair not completed (maker, or taker within 0.98) within 10 / 30 s of the first fill.
  **ONE_LEG** = never completed.
- Out of scope: the accumulation phase after the opening, ladders, the 16:25Z hand-over bug.

## 2. Base rates (question 1)

Policy baseline, one opening per window, mean over 6 phases:

| fill model | opened /91 | first leg filled | completed | ONE_LEG | ADV10 | ADV30 | net $ /91 windows |
|---|---|---|---|---|---|---|---|
| THROUGH | 70.3 | 69.8 | 88% | 8.3 (12%) | 56% | 32% | -0.44 |
| QUEUE | 70.3 | 69.8 | 88% | 8.2 (12%) | 54% | 31% | -0.39 |

Pooled sample for the signal study: baseline openings forced at t = 4, 9, ..., 59 s when in band. That gives 440
openings in 71 windows, 437 with a first fill. They are not independent: 6 per window on average.

| fill model | ADV10 | ADV30 | ONE_LEG | mean P&L per opening | mean ONE_LEG P&L | mean completed P&L | first fill < 0.3 s | < 1 s |
|---|---|---|---|---|---|---|---|---|
| THROUGH | 56.5% | 35.2% | 14.9% | -0.015 | -0.237 | +0.024 | 14% | 45% |
| QUEUE | 55.6% | 35.0% | 14.6% | -0.014 | -0.237 | +0.024 | 14% | 45% |

- **A first leg fills in 99% of openings**, usually within 2 s. At bid-2 in this market the opening is not selective
  about whether it fills. It only decides which side fills first, and that is the side that ticked down.
- With +0.024 on completion and -0.237 on a one-leg, break-even completion is about 91%. Observed is 85-88%.
- ADV10 is a poor label: the median time to complete is 10-13 s, so over half of normal completions count as adverse.
  ADV30 and ONE_LEG are the useful ones.
- The two fill models are nearly identical here because almost every fill is a THROUGH fill.

**Fill speed is not a pick-off signal in this replay** (THROUGH; QUEUE is the same within 1 point):

| first-fill delay after the order is live | n | ADV30 | ONE_LEG | mean P&L |
|---|---|---|---|---|
| < 0.3 s | 62 | 32% | 13% | -0.010 |
| 0.3-1 s | 133 | 29% | 8% | +0.002 |
| 1-3 s | 157 | 37% | 17% | -0.020 |
| 3-10 s | 73 | 47% | 23% | -0.036 |
| >= 10 s | 12 | 25% | 17% | -0.026 |

Instant fills are, if anything, slightly better than slow ones. The 16:25Z pattern (fill < 0.3 s, then the light ask
at least 5 ticks away 1 s later) is 17 of 437 fills (3.9%), with a one-leg rate of 29%.

## 3. Pre-fill signals (question 2)

AUC of each feature for separating adverse from benign, among openings with a first fill. 0.5 is no information.
Intervals are window-cluster bootstraps. About 40 features and 2 targets were scanned, so several AUCs near 0.56-0.58
are expected by chance alone.

Opening level, top 6 by distance from 0.5, THROUGH (QUEUE is within 0.01):

```
target ADV30
  nchg10         AUC 0.435 [0.370, 0.493]  half1 0.403 half2 0.445  odd 0.409 even 0.457
  cush_min       AUC 0.446 [0.389, 0.505]  half1 0.438 half2 0.466  odd 0.485 even 0.420
  nchg1          AUC 0.447 [0.393, 0.502]  half1 0.426 half2 0.449  odd 0.451 even 0.440
  vol1           AUC 0.447 [0.393, 0.502]  half1 0.456 half2 0.439  odd 0.442 even 0.447
  ntr2           AUC 0.448 [0.396, 0.499]  half1 0.436 half2 0.457  odd 0.459 even 0.438
  skew           AUC 0.451 [0.390, 0.511]  half1 0.427 half2 0.479  odd 0.438 even 0.458
target ONE_LEG
  abs_imb        AUC 0.422 [0.362, 0.491]  half1 0.422 half2 0.426  odd 0.413 even 0.446
  skew           AUC 0.432 [0.362, 0.520]  half1 0.383 half2 0.505  odd 0.384 even 0.477
  range10        AUC 0.566 [0.499, 0.635]  half1 0.567 half2 0.572  odd 0.562 even 0.568
  t_stable       AUC 0.434 [0.370, 0.495]  half1 0.390 half2 0.503  odd 0.453 even 0.446
  trng1          AUC 0.558 [0.480, 0.635]  half1 0.589 half2 0.515  odd 0.497 even 0.616
  range5         AUC 0.557 [0.492, 0.618]  half1 0.570 half2 0.531  odd 0.511 even 0.597
```

Leg level (signed feature oriented against the leg; does pressure against a leg predict that leg's adverse fill?):

```
target ADV30
  imb        AUC 0.567 [0.515, 0.620]  half1 0.540 half2 0.590
  flow10     AUC 0.435 [0.373, 0.498]  half1 0.438 half2 0.427
  micro      AUC 0.559 [0.503, 0.623]  half1 0.519 half2 0.598
  imb3       AUC 0.556 [0.507, 0.611]  half1 0.561 half2 0.557
  mom10      AUC 0.545 [0.469, 0.610]  half1 0.581 half2 0.515
  vwapdev10  AUC 0.462 [0.399, 0.533]  half1 0.441 half2 0.482
target ONE_LEG
  mom10      AUC 0.570 [0.468, 0.672]  half1 0.633 half2 0.489
  flow10     AUC 0.430 [0.353, 0.509]  half1 0.407 half2 0.454
  flow2      AUC 0.449 [0.378, 0.525]  half1 0.444 half2 0.456
  vwapdev10  AUC 0.449 [0.359, 0.523]  half1 0.397 half2 0.518
  flow5      AUC 0.456 [0.383, 0.534]  half1 0.445 half2 0.466
  flow1      AUC 0.463 [0.390, 0.544]  half1 0.434 half2 0.502
```

Feature names: `nchgN` BBO changes in the last N s; `rangeN` mid range; `trngN` trade-price range (touch-eating);
`ntrN` / `volN` trade count / volume; `flowN` signed volume; `momN` mid change; `imb` touch size imbalance; `imb3`
3-level imbalance; `micro` microprice minus mid; `cush_min` displayed size ahead of our bid-2 on the thinner side;
`t_stable` seconds since the BBO last changed; `skew` distance of mid from 0.50; `dust` tiny-size touch levels.

- **No AUC is more than 0.08 from 0.5, and the intervals touch or nearly touch 0.5.** Nothing is usable.
- Several point the "wrong" way: more recent BBO changes and a longer-unstable book go with slightly fewer adverse
  fills (nchg10 0.435 for ADV30, t_stable 0.434 for ONE_LEG). Waiting for calm does not help. The QUIET nchg10 rule in
  section 4 nevertheless shows a small positive d, which is itself a sign that both are noise.
- Touch imbalance has the textbook sign at leg level (thin own-side touch, more adverse fills on that leg; AUC 0.57,
  both halves). It is too weak to pay for itself: the ASYM and SEQ arms built on it lose (section 4).
- Short-horizon momentum (1-10 s) is 0.51-0.57 and flips between halves.
- Full output for both models: `signals.txt`, `signals.json`.

**Why nothing works.** A bid-2 quote in a market that moves several ticks per second is hit by ordinary noise within
about 2 s. The filled side is by construction the side that just fell 3 ticks, and completion needs a reversal of
about 4-5 ticks. That is a first-passage outcome of a near-driftless price, which book state before placement does
not predict. The 16:25Z loss looks like the unlucky tail of this, not a detectable pick-off.

## 4. Rules (question 3)

Columns: participation = opened /91; completion and one-leg as a share of filled openings; net = simulated $ per 91
windows (phase mean); d = net minus baseline with a paired window bootstrap; splits are first/second half of the
recording and odd/even windows; "phases d>0" = wake phases (of 6) in which the arm beat the baseline.
The quiet thresholds were frozen on half 1 only ({'ntr10': 157.0, 'range10': 13.0, 'nchg10': 46.0, 'vol5': 2363.0, 'trng1': 4.0}); every other
threshold is a round number chosen in advance, not tuned.

### THROUGH

| rule | opened /91 | filled | completion of filled | one-leg | ADV30 | net $/91w | net half1 / half2 | d vs base [95% boot] | d half1 / half2 | d odd / even | phases d>0 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| BASE bid-2 | 70.3 | 69.8 | 88% | 8.3 (12%) | 32% | -0.44 | -0.18 / -0.26 | +0.00 [+0.00, +0.00] | +0.00 / +0.00 | +0.00 / +0.00 | 0/6 |
| TICKS bid-3 | 70.3 | 70.2 | 86% | 9.7 (14%) | 36% | -1.15 | -0.56 / -0.58 | -0.71 [-1.06, -0.39] | -0.38 / -0.32 | -0.31 / -0.40 | 0/6 |
| TICKS bid-4 | 70.3 | 70.2 | 85% | 10.5 (15%) | 38% | -1.55 | -0.76 / -0.80 | -1.12 [-1.58, -0.70] | -0.58 / -0.54 | -0.64 / -0.48 | 0/6 |
| DUST_REF bid-2 off >=25sh touch | 70.3 | 70.0 | 87% | 9.0 (13%) | 33% | -0.58 | -0.25 / -0.33 | -0.14 [-0.34, +0.01] | -0.08 / -0.07 | -0.11 / -0.03 | 1/6 |
| START first tick +6s | 65.0 | 64.8 | 83% | 11.2 (17%) | 35% | -1.39 | -0.63 / -0.76 | -0.95 [-1.91, -0.11] | -0.45 / -0.50 | -0.52 / -0.43 | 0/6 |
| STABLE BBO unchanged >=1s | 19.8 | 19.7 | 85% | 3.0 (15%) | 42% | -0.33 | -0.20 / -0.13 | +0.10 [-0.78, +1.11] | -0.03 / +0.13 | +0.31 / -0.21 | 3/6 |
| STABLE BBO unchanged >=2s | 2.8 | 2.8 | 76% | 0.7 (24%) | 59% | -0.12 | -0.03 / -0.10 | +0.31 [-0.64, +1.38] | +0.15 / +0.16 | +0.45 / -0.14 | 5/6 |
| QUIET range10<=p75 | 68.7 | 68.2 | 87% | 9.2 (13%) | 33% | -0.68 | -0.39 / -0.29 | -0.24 [-0.58, +0.06] | -0.21 / -0.03 | -0.14 / -0.10 | 2/6 |
| QUIET nchg10<=p75 | 69.0 | 68.5 | 89% | 7.5 (11%) | 30% | -0.23 | -0.13 / -0.10 | +0.21 [-0.01, +0.49] | +0.05 / +0.16 | +0.21 / -0.00 | 3/6 |
| QUIET ntr10<=p75 | 68.5 | 68.0 | 88% | 7.8 (12%) | 30% | -0.32 | -0.08 / -0.25 | +0.11 [-0.14, +0.42] | +0.10 / +0.01 | +0.13 / -0.02 | 4/6 |
| QUIET trng1<=p75 (touch-eating) | 69.2 | 68.8 | 88% | 8.0 (12%) | 32% | -0.34 | -0.14 / -0.20 | +0.10 [-0.22, +0.41] | +0.04 / +0.06 | +0.17 / -0.07 | 4/6 |
| SPREAD==1 | 68.8 | 68.5 | 87% | 9.2 (13%) | 34% | -0.83 | -0.53 / -0.30 | -0.39 [-0.94, +0.09] | -0.35 / -0.04 | -0.11 / -0.28 | 1/6 |
| IMB touch in [0.2,0.8] | 62.7 | 62.5 | 86% | 8.7 (14%) | 32% | -0.70 | -0.59 / -0.10 | -0.26 [-0.84, +0.31] | -0.42 / +0.16 | -0.21 / -0.05 | 2/6 |
| CUSH_MIN>=300sh | 70.0 | 69.7 | 88% | 8.2 (12%) | 31% | -0.42 | -0.21 / -0.21 | +0.02 [-0.13, +0.16] | -0.03 / +0.05 | +0.05 / -0.03 | 4/6 |
| CUSH_MIN>=600sh | 69.0 | 68.7 | 87% | 8.7 (13%) | 32% | -0.58 | -0.37 / -0.21 | -0.14 [-0.52, +0.11] | -0.20 / +0.05 | +0.02 / -0.17 | 2/6 |
| MOM |mom2|<1 (fast-move family; reference only) | 41.7 | 41.3 | 85% | 6.3 (15%) | 37% | -0.58 | -0.54 / -0.03 | -0.14 [-0.93, +0.67] | -0.37 / +0.23 | +0.11 / -0.25 | 3/6 |
| CANCEL-BOTH k=1 tick pre-fill | 70.3 | 53.3 | 88% | 6.5 (12%) | 30% | -0.41 | -0.20 / -0.21 | +0.03 [-0.53, +0.58] | -0.02 / +0.05 | +0.16 / -0.14 | 2/6 |
| CANCEL-BOTH k=2 ticks pre-fill | 70.3 | 65.3 | 88% | 8.2 (12%) | 31% | -0.60 | -0.38 / -0.22 | -0.16 [-0.77, +0.40] | -0.21 / +0.04 | +0.11 / -0.28 | 2/6 |
| CANCEL-BOTH k=3 ticks pre-fill | 70.3 | 70.0 | 88% | 8.3 (12%) | 32% | -0.52 | -0.30 / -0.23 | -0.09 [-0.35, +0.15] | -0.12 / +0.03 | +0.02 / -0.11 | 4/6 |
| SEQ withhold mom1-pressured leg until 2s stable | 70.3 | 65.3 | 84% | 10.7 (16%) | 38% | -1.55 | -0.74 / -0.81 | -1.11 [-1.88, -0.30] | -0.56 / -0.55 | -0.47 / -0.64 | 0/6 |
| SEQ withhold thin-touch leg (imb<0.2) until 2s stable | 70.3 | 67.5 | 84% | 10.8 (16%) | 36% | -1.30 | -0.88 / -0.42 | -0.87 [-1.48, -0.31] | -0.70 / -0.16 | -0.58 / -0.29 | 1/6 |
| ASYM mom1-pressured leg bid-4 | 70.3 | 69.8 | 87% | 9.0 (13%) | 36% | -0.90 | -0.36 / -0.53 | -0.46 [-0.77, -0.18] | -0.19 / -0.27 | -0.13 / -0.33 | 0/6 |
| ASYM thin-touch leg (imb<0.2) bid-4 | 70.3 | 70.0 | 87% | 9.3 (13%) | 35% | -0.84 | -0.40 / -0.44 | -0.40 [-0.69, -0.15] | -0.22 / -0.18 | -0.29 / -0.11 | 0/6 |
| ASYM thin-touch leg (imb<0.35) bid-3 | 70.3 | 70.0 | 86% | 9.7 (14%) | 35% | -0.68 | -0.34 / -0.34 | -0.25 [-0.51, -0.03] | -0.16 / -0.08 | -0.17 / -0.08 | 1/6 |
| BASE lat=0.5s (sensitivity) | 70.3 | 69.0 | 87% | 8.7 (13%) | 33% | -0.46 | -0.27 / -0.19 | -0.02 [-0.35, +0.33] | -0.10 / +0.07 | +0.03 / -0.06 | 4/6 |
| BASE 1s grid (sensitivity) | 73.2 | 72.3 | 89% | 7.8 (11%) | 33% | -0.25 | -0.17 / -0.08 | +0.19 [-0.16, +0.57] | +0.00 / +0.18 | +0.18 / +0.01 | 5/6 |
| TICKS bid-1 (shaded to 0.96 pair) | 70.3 | 69.7 | 89% | 7.3 (11%) | 26% | -0.50 | -0.07 [-0.37, +0.26] | -0.03 / -0.04 | 2/6 |
| TICKS bid-0 join touch (shaded to 0.96 pair) | 70.3 | 69.7 | 89% | 7.8 (11%) | 28% | -0.60 | -0.16 [-0.59, +0.29] | -0.11 / -0.05 | 2/6 |

### QUEUE

| rule | opened /91 | filled | completion of filled | one-leg | ADV30 | net $/91w | net half1 / half2 | d vs base [95% boot] | d half1 / half2 | d odd / even | phases d>0 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| BASE bid-2 | 70.3 | 69.8 | 88% | 8.2 (12%) | 31% | -0.39 | -0.14 / -0.26 | +0.00 [+0.00, +0.00] | +0.00 / +0.00 | +0.00 / +0.00 | 0/6 |
| TICKS bid-3 | 70.3 | 70.2 | 87% | 9.3 (13%) | 35% | -1.03 | -0.50 / -0.53 | -0.64 [-0.97, -0.32] | -0.36 / -0.27 | -0.30 / -0.34 | 0/6 |
| TICKS bid-4 | 70.3 | 70.2 | 86% | 10.0 (14%) | 37% | -1.41 | -0.75 / -0.66 | -1.02 [-1.47, -0.61] | -0.61 / -0.41 | -0.54 / -0.47 | 0/6 |
| DUST_REF bid-2 off >=25sh touch | 70.3 | 70.0 | 87% | 9.0 (13%) | 33% | -0.56 | -0.24 / -0.32 | -0.17 [-0.37, +0.01] | -0.11 / -0.06 | -0.14 / -0.02 | 1/6 |
| START first tick +6s | 65.0 | 64.8 | 84% | 10.5 (16%) | 34% | -1.20 | -0.59 / -0.61 | -0.81 [-1.72, -0.02] | -0.45 / -0.36 | -0.38 / -0.43 | 0/6 |
| STABLE BBO unchanged >=1s | 19.8 | 19.7 | 85% | 3.0 (15%) | 40% | -0.33 | -0.20 / -0.13 | +0.06 [-0.83, +0.99] | -0.07 / +0.13 | +0.27 / -0.21 | 3/6 |
| STABLE BBO unchanged >=2s | 2.8 | 2.8 | 76% | 0.7 (24%) | 59% | -0.12 | -0.03 / -0.10 | +0.27 [-0.64, +1.33] | +0.11 / +0.16 | +0.41 / -0.14 | 4/6 |
| QUIET range10<=p75 | 68.7 | 68.2 | 87% | 8.8 (13%) | 32% | -0.57 | -0.39 / -0.18 | -0.18 [-0.55, +0.16] | -0.25 / +0.07 | -0.08 / -0.10 | 4/6 |
| QUIET nchg10<=p75 | 69.0 | 68.5 | 89% | 7.5 (11%) | 30% | -0.23 | -0.13 / -0.10 | +0.17 [-0.01, +0.42] | +0.01 / +0.16 | +0.17 / -0.00 | 3/6 |
| QUIET ntr10<=p75 | 68.5 | 68.0 | 89% | 7.7 (11%) | 30% | -0.28 | -0.04 / -0.24 | +0.11 [-0.15, +0.43] | +0.10 / +0.01 | +0.13 / -0.02 | 4/6 |
| QUIET trng1<=p75 (touch-eating) | 69.2 | 68.8 | 89% | 7.8 (11%) | 32% | -0.30 | -0.10 / -0.20 | +0.10 [-0.21, +0.42] | +0.04 / +0.05 | +0.17 / -0.07 | 4/6 |
| SPREAD==1 | 68.8 | 68.5 | 87% | 8.8 (13%) | 34% | -0.73 | -0.49 / -0.24 | -0.34 [-0.89, +0.14] | -0.35 / +0.01 | -0.06 / -0.28 | 1/6 |
| IMB touch in [0.2,0.8] | 62.7 | 62.5 | 86% | 8.7 (14%) | 31% | -0.70 | -0.59 / -0.10 | -0.30 [-0.90, +0.30] | -0.46 / +0.15 | -0.25 / -0.05 | 2/6 |
| CUSH_MIN>=300sh | 70.0 | 69.7 | 89% | 8.0 (11%) | 31% | -0.37 | -0.17 / -0.21 | +0.02 [-0.14, +0.17] | -0.03 / +0.05 | +0.05 / -0.03 | 4/6 |
| CUSH_MIN>=600sh | 69.0 | 68.7 | 88% | 8.5 (12%) | 32% | -0.53 | -0.33 / -0.20 | -0.14 [-0.51, +0.12] | -0.20 / +0.05 | +0.02 / -0.16 | 2/6 |
| MOM |mom2|<1 (fast-move family; reference only) | 41.7 | 41.5 | 85% | 6.3 (15%) | 37% | -0.57 | -0.54 / -0.03 | -0.18 [-0.94, +0.62] | -0.40 / +0.23 | +0.07 / -0.25 | 3/6 |
| CANCEL-BOTH k=1 tick pre-fill | 70.3 | 54.0 | 89% | 6.2 (11%) | 29% | -0.31 | -0.15 / -0.16 | +0.09 [-0.42, +0.63] | -0.01 / +0.10 | +0.18 / -0.10 | 3/6 |
| CANCEL-BOTH k=2 ticks pre-fill | 70.3 | 65.8 | 88% | 8.2 (12%) | 31% | -0.58 | -0.37 / -0.20 | -0.19 [-0.80, +0.42] | -0.24 / +0.05 | +0.13 / -0.32 | 2/6 |
| CANCEL-BOTH k=3 ticks pre-fill | 70.3 | 70.0 | 88% | 8.2 (12%) | 31% | -0.48 | -0.26 / -0.22 | -0.09 [-0.34, +0.16] | -0.12 / +0.03 | +0.02 / -0.11 | 4/6 |
| SEQ withhold mom1-pressured leg until 2s stable | 70.3 | 65.5 | 84% | 10.7 (16%) | 38% | -1.53 | -0.73 / -0.80 | -1.14 [-1.93, -0.36] | -0.60 / -0.55 | -0.50 / -0.64 | 0/6 |
| SEQ withhold thin-touch leg (imb<0.2) until 2s stable | 70.3 | 67.5 | 84% | 10.8 (16%) | 36% | -1.32 | -0.89 / -0.42 | -0.92 [-1.50, -0.32] | -0.76 / -0.17 | -0.62 / -0.31 | 1/6 |
| ASYM mom1-pressured leg bid-4 | 70.3 | 69.8 | 88% | 8.7 (12%) | 35% | -0.77 | -0.31 / -0.46 | -0.37 [-0.68, -0.10] | -0.17 / -0.21 | -0.08 / -0.30 | 0/6 |
| ASYM thin-touch leg (imb<0.2) bid-4 | 70.3 | 70.0 | 87% | 9.2 (13%) | 33% | -0.78 | -0.40 / -0.38 | -0.39 [-0.73, -0.10] | -0.26 / -0.13 | -0.28 / -0.11 | 0/6 |
| ASYM thin-touch leg (imb<0.35) bid-3 | 70.3 | 70.0 | 86% | 9.7 (14%) | 34% | -0.68 | -0.33 / -0.34 | -0.28 [-0.56, -0.05] | -0.20 / -0.09 | -0.21 / -0.07 | 0/6 |
| BASE lat=0.5s (sensitivity) | 70.3 | 69.0 | 88% | 8.5 (12%) | 32% | -0.41 | -0.23 / -0.18 | -0.02 [-0.35, +0.32] | -0.09 / +0.08 | +0.04 / -0.06 | 4/6 |
| BASE 1s grid (sensitivity) | 73.2 | 72.3 | 89% | 7.8 (11%) | 32% | -0.25 | -0.17 / -0.08 | +0.14 [-0.27, +0.53] | -0.04 / +0.18 | +0.14 / +0.01 | 5/6 |
| TICKS bid-1 (shaded to 0.96 pair) | 70.3 | 69.7 | 90% | 7.0 (10%) | 26% | -0.43 | -0.03 [-0.34, +0.32] | -0.03 / -0.01 | 2/6 |
| TICKS bid-0 join touch (shaded to 0.96 pair) | 70.3 | 69.7 | 90% | 7.2 (10%) | 27% | -0.41 | -0.02 [-0.46, +0.46] | -0.06 / +0.04 | 3/6 |

(The last two rows of each table, bid-1 and bid-0, come from `rules_extra.py`; their half split is "d half1 / half2"
and they have no odd/even column.)

Reading, by family:

- **Distance from the touch.** Deeper is reliably worse: bid-3 is -0.64 to -0.71 and bid-4 is -1.02 to -1.12, with
  intervals excluding zero, in both halves and 0/6 phases. Deeper quotes still fill (99%) but only after a larger
  move, so more one-legs (8.3 to 10.5) and more 0.98 taker completions. Closer (bid-1, bid-0, still shaded to 0.96)
  is indistinguishable from the baseline.
- **Delay / stability.** Skipping the first tick is worse (-0.81 to -0.95). "BBO unchanged for 1 s / 2 s" cuts
  participation to 20 / 3 of 91 windows and the one-leg share rises to 15% / 24%; the small positive d is only
  from trading less. This fails the participation constraint and shows no quality gain.
- **Quiet-tape filters** (BBO changes, trade count, trade-price range): participation 68-69 of 91, d +0.10 to +0.21,
  intervals include zero, 3-4 of 6 phases. Noise. QUIET range10 points the other way.
- **Depth / imbalance / spread / dust admission:** all within noise, mostly slightly negative.
- **Momentum admission** (the fast-move family, shown for reference only): participation 42 of 91, d -0.14 to -0.18.
  Consistent with the earlier "noise" verdict.
- **Cancel-both if the mid moves k ticks before any fill:** k=1 removes 16 of 70 fills for d +0.03 to +0.09; k=2 is
  negative; k=3 almost never triggers before the fill. Noise, and optimistic: it assumes continuous monitoring and
  a 0.2 s cancel. It cannot help an order filled 0.19 s after placement.
- **Sequencing / asymmetric legs:** withholding or deepening the pressured leg is reliably worse (-0.25 to -1.14,
  most intervals exclude zero). The withheld leg is usually the one that would have completed the pair.
- **Sensitivities:** 0.5 s latency changes nothing (-0.02). A 1 s decision grid is +0.14 to +0.19, within noise.

Sample size: about 8 one-leg windows per arm decide everything. One window is worth about $0.24, so every d inside
+/-0.5 is one or two windows. The split is two halves of a single 7.5-hour session (only 7 windows fall on Dec 10),
not two independent days.

## 5. What is informative, but only after the fill

The light ask's run-away right after the first fill does separate outcomes (`postfill.py`, THROUGH; QUEUE the same):

| light ask vs decision, 1 s after first fill | n | ONE_LEG | mean P&L |
|---|---|---|---|
| <= +2 ticks | 180 | 4% | +0.012 |
| +3 to +4 | 118 | 14% | -0.013 |
| +5 to +7 | 98 | 23% | -0.037 |
| >= +8 | 41 | 44% | -0.084 |

AUC for ONE_LEG is 0.66 at 0.2 s, 0.76 at 1 s, 0.81 at 5 s, similar in both halves. Two cautions:

- It is partly mechanical: a light side that has run away is the definition of not completing.
- It does not avoid the fill, and with the band and the 0.98 cap fixed there is no permitted action it would trigger.
  I did not simulate exiting the heavy leg; that is a different policy question and was not asked.

## 6. Recommendation (question 4)

1. **Do not add an opening filter, a deeper quote, a start delay, or leg sequencing.** None survives; three are
   reliably harmful in replay.
2. **Optional, logging only (no decision change):** record in the opening trace
   - the placement-to-fill delay of the first leg, and
   - the light-side ask at +1 s and +5 s after the first fill, relative to the ask at the decision.
   Where: `src/l5_btc5m_execution.py`, the maker-hybrid step that already writes the opening rows to the STEP log
   (`Btc5mExecutor._mh_propose` and the fill handling around `_mh_fallback_step`). Prices stay in
   `opening_prices_bid` in `src/l5_btc5m_maker_hybrid.py`, which needs no change.
   What it would confirm: whether live one-legs concentrate in instant fills (replay says no) and how often the
   run-away table in section 5 holds on our own fills. About 100 live openings would give about 12 one-legs, still
   thin; this is for measurement, not for a rule.
3. If a pre-fill signal is to be pursued further, the one untested input is **BTC spot / index lead** recorded
   alongside the book at sub-second resolution. That needs the recorder to capture it for the same windows first.

## 7. What I could not measure

- BTC spot / underlying momentum: no feed recorded for these windows.
- True taker side, our real queue position, and real placement / cancel latency.
- Whether replay fills match live fills. The THROUGH rule counts any print through our price, including 0.01-share
  prints, so it probably overstates how fast and how often we fill.
- The full controller after the opening (accumulation, ladders, fallback hand-over). Net here is the opening only, so
  the numbers differ from the `open_admission_v2` full-controller table (-3.7 to -4.0 for BASE).
- Independence across days: one overnight session only.

## Files (all under /tmp/claude-0/s/528723647497/scratchpad/acq_quality/)

- `ev.py` event-level loader; `sim.py` opening simulator, features, policy runner
- `signals.py` -> `signals.txt`, `signals.json` (base rates, fill speed, AUCs)
- `rules.py` -> `rules.txt`, `rules.json`; `rules_extra.py` -> `rules_extra.txt`, `rules_extra.json`
- `postfill.py` -> `postfill.txt`; `base.py` an early single-phase sanity run (first tick at 4 s)
