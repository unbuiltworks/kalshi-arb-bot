# C1–C3 study 3: calibrated C4 baseline, validated p, Arm A, Arm B × retention, held-out protocol

Date: 2026-12-13. Offline. 120 BTC5m windows.

**Labels.** Books, prints and settlement are MEASURED. Orders are SIMULATED, using the same execution model as studies 1–2:

- an order rests 0.2 s after the decision (2 s as a stress test);
- queue ahead = the displayed size at placement;
- fills come only from at-price prints beyond the queue, or from prints strictly through our price;
- no fills at the touch without print evidence.

Not fills, not P&L.

**Chronological split.** Parameters are tuned on the first 72 windows (12-12 19:00z to 12-13 00:55z: C1 and the start of C2). Everything is reported on the **held-out 48 windows** (12-13 01:00z to 04:55z: the rest of C2, all of C3, and the late hours), which were never used for selection.

**Files:**

- `study3_final_table.csv`: every finalist with the full metric set for tune / hold / all, plus 2 s latency and 0.01 fee sensitivities.
- `study3_adverse_selection_by_tag.csv`
- `study3_p_estimator_calibration.json`
- `study3_grid_tuning_selection.csv`: 900 configurations, tune / hold / all.

## 0. Reconciling with the code audit of 9cc8cdf2

- **Studies 1–2 did not apply the add cap.** Their "C4-style" baseline had **no adds** (one set only), so the add cap S(1−c0)/(2·p_max) was never applied. Study 2's "retention never bound" referred to my Arm B floor-retention, a different mechanism from C4's size cap.
- **Study 3's `C4` model follows the audit:**
  - seed 0.5 per side, shaded to a pair <= T(t), where T rises from 0.90 at t=0 to 0.98 at 210 s;
  - the heavy side is not quoted until the pair is matched;
  - completion at <= T(t) − heavy average;
  - **adds sized S(1−c0)/(2·p_max)**: after a 0.5/0.5 pair at 0.90 the first add is 0.05 per side, and simulated adds were 0.04–0.07;
  - one set at a time; completion only after 210 s; effective loss cap 0.40.
- **`BASE2`** is the study-1/2 baseline: seed shaded to a pair <= 0.96, cut by unmatched 0.40 to about 0.72; heavy remainder keeps resting; light leg at min(bid, 1−d(t)−avg, mid); no adds.
- **In the B runs, R-A strict retention never bound.** R-A and R-B produced identical results in every configuration.

## 1. Validating p before using it

Calibration was measured at t = 15, 30, …, 285 s per window. The 0.5-constant Brier score is 0.25. Windows inside a split are correlated, so the effective n is the number of windows.

| estimator | Brier tune | Brier hold | ECE tune | ECE hold |
|---|---|---|---|---|
| book mid | 0.178 | 0.164 | 0.042 | 0.088 |
| microprice | 0.178 | 0.164 | 0.038 | 0.089 |
| index model Φ((a−K)/(σ√τ)) from calib | 0.169 | **0.149** | 0.045 | 0.099 |
| 50/50 blend | 0.181 | 0.165 | 0.062 | 0.114 |

- **Skill vs calibration.** All estimators have skill, mostly late in the window. All are **mis-calibrated on the held-out split**: in the middle bins the realized UP frequency exceeds p by 5–17 points. That split had more UP outcomes, which is regime drift rather than a stable bias.
- **Latency.** The cross-correlation of Δindex-model p with Δbook-mid is positive only at **negative** lags (−1 to −15 s, r ≈ 0.06–0.10) and about 0 at positive lags. **The book reprices before the calib index model**, so the model is stale relative to the book and offers no fair-value latency edge.
- **Fill-conditional bias of the mid** (tuning split, B probe with no haircut), measured as p_mid at fill − win:
  - speculative buys **+0.028**: they win 2.8 points less often than the mid implies (adverse selection);
  - risk-reducing buys **−0.040**;
  - seed fills **+0.050**.
- **Verdict.** No estimator is reliable enough to justify buying because p exceeds the price. Mid-implied EV at a maker bid is just the half-spread, and post-fill adverse selection (about 2.8c) exceeds it. Speculative buys were therefore gated with the mid minus a tuning-measured 0.028 haircut (0.04 also tested). An earlier pooled haircut of 0.0016 is reported too, as the naive variant. **p is never used as an accumulation ceiling for risk-reducing buys**: those are judged on portfolio payoff only.

## 2. Buy classes

**Definitions:**

- **Risk-reducing (RR):** the buy raises min(payoff-if-UP, payoff-if-DOWN) and is fee-safe (q + fee + other side's average <= rr_cap, 0.98 or 1.00). It is judged on portfolio payoff.
- **Speculative:** the buy lowers the minimum. It is admitted only if p_mid − haircut − q − fee >= margin, and if retention and the hard limits hold. The hard limits are: worst-case floor >= −0.50 over all subsets of outstanding orders, unmatched <= 0.40, exposure <= 2.00.

**Retention variants:**

- **R-A:** floor >= 0.5 × high-water locked profit for every buy.
- **R-B:** RR buys exempt.
- **R-C:** RR buys exempt; speculative buys get a floor of 0.5 × high-water − budget, with budget 0.10, 0.20 or 0.40.

**Settled P&L by class, full sample, finalists:**

| config | seed and completion | RR adds | speculative adds |
|---|---|---|---|
| B R-B, RR only | −3.04 | +1.83 | n/a |
| B R-B, speculative with naive haircut 0.0016 | −3.04 | +2.22 | −0.08 |
| B R-C 0.10, speculative with naive haircut | −2.98 | −1.99 | +3.49 |
| B R-C 0.20, speculative with naive haircut | −3.04 | +3.98 | −0.97 |
| B, speculative with honest haircut 0.028 (all retentions) | −3.04 | +1.77…+1.93 | −0.07…+0.01 (1–43 fills in total) |
| C4, calibrated | +1.16 | c4add −0.56, add completions +0.17 | n/a |

With the honest haircut, **speculative adds almost never qualify**. Where they do qualify (naive haircut), their P&L is noise-level, positive or negative depending on the variant. **Disabling speculative adds costs nothing.**

## 3. Final table

Total net; worst window, loss/win windows and the loss/win ratio are over all 120 windows.

| configuration | tune net (72) | **held-out net (48) ± SE** | all net ± SE | worst window | loss / win windows (L/W $ ratio) | held-out @2 s latency | held-out @0.01 fee |
|---|---|---|---|---|---|---|---|
| C4 calibrated | 0.14 | **+0.63 ± 0.51** | 0.77 ± 0.91 | −0.28 | 16 / 104 (0.80) | +0.37 | +0.13 |
| C4 + filter 0.07 | 0.34 | +0.63 ± 0.50 | 0.97 ± 0.85 | −0.28 | 17 / 103 (0.75) | +0.10 | +0.34 |
| BASE2 (seed 0.86, cut to about 0.72) | 2.78 | −0.55 ± 1.40 | 2.24 ± 2.06 | −0.40 | 27 / 93 (0.79) | −1.66 | −0.75 |
| **BASE2 + filter 0.07** | 3.32 | **+1.41 ± 1.21** | 4.73 ± 1.82 | −0.40 | 23 / 97 (0.57) | +0.07 | +0.47 |
| Arm A (s 0.86, cap 0.96, k 0.15, cutoff 210) | 0.85 | +0.27 ± 0.92 | 1.11 ± 1.42 | −0.40 | 16 / 104 (0.82) | +0.12 | −0.52 |
| Arm A + filter 0.07 | 1.18 | +0.62 ± 0.88 | 1.81 ± 1.31 | −0.40 | 15 / 105 (0.70) | +0.24 | +0.39 |
| B R-A = R-B = R-C, RR only (s 0.86, k 0.05, rr 1.00, cutoff 285) | −0.28 | −0.93 ± 0.92 | −1.21 ± 1.43 | −0.40 | 27 / 93 (1.27) | −2.22 | −1.47 |
| B RR only + filter 0.07 | 1.07 | −0.14 ± 0.91 | 0.93 ± 1.25 | −0.40 | 25 / 95 (0.81) | −0.93 | −0.50 |
| B R-A/R-B, speculative, h 0.028 | −0.28 | −0.90 ± 0.87 | −1.18 ± 1.24 | −0.40 | 38 / 82 (1.37) | −1.80 | −1.57 |
| B R-A/R-B, speculative, h 0.028 + filter | 0.94 | −0.35 ± 0.83 | 0.59 ± 1.11 | −0.40 | 36 / 84 (0.84) | −1.24 | −0.65 |
| B R-C 0.10/0.20, speculative, h 0.028 | −0.24 | −1.02 ± 0.92 | −1.25 ± 1.43 | −0.40 | 28 / 92 (1.29) | −2.23 | −1.58 |
| B R-C 0.10/0.20, speculative, h 0.028 + filter | 1.11 | −0.23 ± 0.91 | 0.88 ± 1.25 | −0.40 | 27 / 93 (0.82) | −0.94 | −0.63 |
| B R-C 0.40, speculative, h 0.028 + filter | 1.10 | −0.25 ± 0.92 | 0.85 | −0.40 | 27 / 93 | −0.95 | −0.64 |
| B R-C 0.20, speculative, naive h 0.0016 + filter | 1.12 | +0.48 ± 2.33 | 1.60 ± 3.09 | −0.40 | 69 / 51 (0.88) | −3.30 | −0.94 |
| B R-C 0.10, speculative, naive h + filter 0.10 | 0.14 | −1.56 ± 1.13 | −1.41 ± 2.25 | −0.40 | 75 / 44 (1.17) | −3.73 | −2.32 |

**Other metrics** (all 120 windows; full set in the CSV):

| configuration | net excl. largest favourable residual | seed / accumulation P&L | mean / median per window | profitable adds per window | capital utilisation (of 2.00) | residual losses | max drawdown | max asymmetry (shares) |
|---|---|---|---|---|---|---|---|---|
| C4 | 0.77 | +1.16 / −0.39 | +0.006 / +0.031 | 2.9 | 28% | −4.36 | −0.60 | 0.50 |
| BASE2 + filter | 4.67 | +4.73 / 0 | +0.039 / +0.121 | 0 | 27% | −6.28 | −1.34 | 0.83 |
| B RR only + filter | 0.92 | +1.15 / −0.22 | +0.008 / +0.030 | 6.1 | 31% | −5.06 | −0.98 | 0.83 |
| B R-C 0.20, speculative naive + filter | 0.50 | +1.15 / +0.45 | +0.013 / −0.060 | 7.4 | 68% | −22.3 | −2.88 | 1.82 |

**Adverse selection by add type** (drift of the filled side's mid at +30 s; p_mid − win):

| add type | drift +30 s | p_mid − win |
|---|---|---|
| C4 adds | −0.013 | +0.018 |
| Arm A adds | −0.037 (with filter) | |
| speculative adds, tuning probe | −0.012 | +0.028 |
| RR buys | +0.004 to +0.022 | −0.03 to +0.01 |

## 4. Opening fast-move filter under the held-out protocol

- **Threshold chosen on tuning only:** 0.07 for every family (0.10 for one B variant).
- **Held-out paired improvement (filter − no filter):**

| family | held-out improvement |
|---|---|
| BASE2 | **+1.96 ± 1.21** |
| B RR only | +0.78 ± 0.51 |
| B R-C 0.10, honest haircut | +0.79 ± 0.51 |
| B R-C 0.20, naive haircut | +1.67 ± 1.19 |
| Arm A | +0.36 ± 0.50 |
| C4 | +0.00 ± 0.28 (C4's 0.90 opening target already avoids most fast-move opens) |

- **Verdict.** The filter generalises out of sample, with a positive held-out effect in 5 of 6 families. Each effect is still only about 1–1.6σ.
- **Combined with B, risk-reducing only:** the filter lifts every retention variant (R-A, R-B and R-C are identical when only RR buys are allowed), but **B stays negative held-out** (−0.14 ± 0.91).

## 5. In-sample vs out-of-sample gap

- Across the 900-configuration grid, mean net per window is −0.015 on tune and −0.025 held-out. The correlation of tune and held-out per-window net is 0.41.
- **BASE2 without the filter shows the gap clearly:** +2.78 tune vs −0.55 held-out.
- **B speculative variants chosen on tuning** (e.g. R-C 0.40: +1.25 tune) are all negative held-out (−1.55).
- The B finalists' tuning gains do not survive.

## 6. Recommendation (selected on held-out results; for owner decision; arms nothing)

**Held-out best: BASE2 + opening filter 0.07** (+1.41 ± 1.21 over 48 held-out windows).

- **Configuration:**
  - pair-first seed shaded to <= 0.96;
  - size up to 0.86, which the unmatched 0.40 cap cuts to about 0.72;
  - heavy remainder keeps resting;
  - light leg at min(bid, 1−d(t)−avg, mid);
  - join best bid;
  - no adds;
  - **no open or refresh while |Δmid over 15 s| > 0.07**.
- **Caveats:**
  - It is only about 1.2σ held-out.
  - It falls to +0.07 at 2 s latency and +0.47 at a 0.01 fee.
  - Choosing among 26 finalists on held-out results also leaks selection bias into the held-out set.
- **Most robust alternative: calibrated C4** (+0.63 ± 0.51 held-out; positive under 2 s latency and a 0.01 fee; worst window −0.28; 16 losing windows), but its total is small.
- **Do not deploy Arm B** in any retention configuration:
  - risk-reducing only, it is negative held-out with and without the filter;
  - speculative adds need a p the data cannot provide, and with an honest haircut they vanish;
  - with a naive haircut they triple capital use and drawdown for noise-level P&L.
- **Do not deploy Arm A beyond the seed.** Natural pairs <= 0.96 are rare and its adds are adversely selected (drift −0.037).

**Is the strategy constrained by pair-first logic?** It is constrained in how many opportunities it captures (study 2). But on held-out data, removing pair-first logic does not add settled net, because buys away from the pair are adversely selected, and no available p estimator corrects for that.

Simulator code is not committed (task scope).
