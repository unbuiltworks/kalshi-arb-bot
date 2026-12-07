# Fill-probability, joint-fill and markout calibration (BTC5m, sports) + fee / timestamp audit + calibrated controller rerun

Branch `dev/l5-fill-markout-calibration` (from `dev/l5-btc5m-hybrid-shadow` bb7f6726b).
**Offline only.** Railway was READ (log pulls); no variable, deploy or order.
No `src/` change: library code is `analysis/l5/calibration/calib_lib.py`,
tested by `tests/test_l5_calibration_lib.py` (10 tests).

| file | what |
|---|---|
| `build_dataset.py` | Railway `L5_BTC5M_STEP` + `L5_BTC5M_SESSION_REPORT` reads -> `data/btc5m_orders.jsonl.gz` (one row per venue order, joined to the step that placed it) and `data/btc5m_book_series.jsonl.gz` (per-step authenticated book with touch size, `p_up`, reference age) |
| `calibrate.py` -> `calibration_result.json` | BTC5m marginal + joint fill, out-of-sample test, markouts, fee audit, timestamp audit |
| `sports_calibrate.py` -> `sports_calibration_result.json` | the same for sports, from `origin/data/l5-sports-evidence` |
| `compare_calibrated.py` -> `comparison_calibrated.json` | the controller comparison rerun with the calibrated models |

## 0. Data actually available (and not)

| source | content | used |
|---|---|---|
| BTC5m live service, STEP lines 2026-12-04 03-04h, 15-17h, 18-20h; 12-05 03h, 15-17h, 22-24h | 4,746 decision steps, 112 windows; authenticated-socket bid/ask **with size at the touch**, `stream_age_s`, `p_up`; reference `index_age_s`/`receive_lag_s` in the last 45 s | yes |
| BTC5m SESSION_REPORT `orders` table, 2026-11-15 .. 12-06 | 2,684 venue orders: `createTime`, `lastTransactTime`, state, filled qty, `avgPx`, `sent_post_only`, `venue_fees`, `makerCommissionsBasisPoints`; 1,613 join to a STEP (book at placement) | yes |
| sports evidence branch (22-30 Nov, 12 campaigns) | 4,158 orders, 211 fills with 5/30/120/300 s markouts, reward rows, `reward_program` fields | yes |
| **BTC tape with trades** | **none exists.** No BTC recording carries prints. The Dec STEP series has top-of-book size only (no deeper levels, ~5-8 s cadence) | - |
| BTC tape with depth AND true settlement | **none.** The Dec series has depth but the log read does not contain settlement for 96 of 112 windows; the Nov-12 aligned tape has settlement but no depth | see section 6 |
| BTC15m own fills | **not analysed in this pass** (account/BTC15m service not pulled) | no |
| `LAST_TRADED_WINDOW_ORDERS` | superseded here by the SESSION_REPORT `orders` table, which carries the same lifecycle fields per order | - |

Settlement in the Dec series is a **proxy**: the last recorded UP mid at t ~ 265-270 s;
only 16 of 112 windows are decisive (mid <= 0.10 or >= 0.90).

## 1. BTC5m maker fills (our orders, venue-confirmed)

Post-only orders joined to their placement step: **1,566**. Of these **479 (30.6%, CI 28.4-32.9%) were
REJECTED by the venue as post-only**, and *every one* was non-crossing against the book the decision
used (most at offset 0, i.e. joining the bid). Accepted: 1,087; filled 760; **no partial fills**.

**Fill per attempt (incl. rejections): 0.485 [0.461, 0.510]. Fill given accepted: 0.699.**
The hybrid assumed 0.3 independent.

Time to fill (filled orders): p25 0.33 s, **median 0.93 s**, p75 2.9 s, p90 9.6 s.

P(fill within 10 s | accepted), Wilson 95%:

| offset vs own-side best bid | n | p | CI |
|---|---|---|---|
| 0 (join) | 854 | 0.724 | 0.693-0.753 |
| -1 tick | 10 | 0.70 | 0.40-0.89 |
| -2 ticks | 16 | 0.75 | 0.51-0.90 |
| <= -3 ticks | 207 | 0.246 | 0.193-0.309 |
| improving (+1..) | 0 accepted | UNSUPPORTED (all such orders were rejected) | |

| conditioning | bucket: p (n) |
|---|---|
| time to close, offset 0 | >200 s 0.732 (560); 100-200 s 0.699 (219); <=100 s 0.733 (75) |
| spread | 1 tick 0.641 (849); 2 ticks 0.614 (215); 3-4 ticks 0.52 (23) |
| queue at own-side bid (terciles, cuts 250 / 587 sh) | low 0.664; mid 0.655; high 0.580 |
| 30 s volatility (UP-mid ticks) | 0-1: 0.646 (48); 2-4: 0.667 (207); 5+: 0.629 (703) |
| side x favourite | UP dog 0.719; UP fav 0.653; DOWN fav 0.594; DOWN dog 0.572 |

Time to close and volatility carry no detectable signal; offset, queue size and side do.

### Out-of-sample (train 2026-12-04: 599 accepted orders / 56 windows; test 2026-12-05: 488 / 51)

| model, target = fill within 10 s | test Brier | test log-loss |
|---|---|---|
| logistic (offset, tte, spread, queue, vol, fav, side) | 0.2116 | 0.616 |
| binned by offset | 0.2108 | 0.614 |
| train base rate | 0.2479 | 0.690 |
| **hybrid constant 0.3** | **0.3261** | **0.857** |

Reliability on test: predicted 0.725 -> observed 0.665 (n 245); 0.823 -> 0.708 (n 144); 0.29 -> 0.18 (n 68).
The model ranks correctly but is **over-confident by ~6-11 points out of sample** (test-day fill rate
0.59 vs train 0.66): a day-level shift the features do not explain. Logistic coefficients (train):
offset +0.44/tick, spread -0.18/tick, log-queue -0.60, side UP +0.59, tte/vol/fav ~0.

## 2. Joint fill of the two legs (BTC5m)

543 steps placed UP and DOWN together.

| level | P(UP) | P(DOWN) | P(both) [CI] | P(both) if independent | ratio [window-bootstrap CI] |
|---|---|---|---|---|---|
| **per attempt (rejection = no fill)** | 0.516 | 0.368 | **0.214** [0.181, 0.250] | 0.190 | **1.125 [1.02, 1.23]** |
| both legs accepted (n 170), fill within 10 s | 0.971 | 0.700 | 0.671 [0.597, 0.737] | 0.679 | 0.987 [0.97, 1.00] |
| window: any fill on each side (107 windows) | | | 95 both, 10 one side, 2 none | | |

The legs are **positively dependent** at the attempt level (rejections co-occur: 32 both-rejected),
roughly independent once both are accepted. The hybrid's `0.3 x 0.3 = 0.09` understates P(both) by
2.4x; independence of the calibrated marginals understates it by ~11%.

## 3. Post-fill markouts (BTC5m, adverse selection)

Venue `avgPx` is **quoted in YES/UP terms for DOWN orders** (a DOWN buy at 0.58 reports `avgPx 0.4200`);
fill price for DOWN = 1 - avgPx (`calib_lib.fill_price`; all 1,262 fills are at or better than limit).
Side mid read from the step series at the first row >= fill + h (tolerance 8 s). Mean per share,
95% bootstrap over windows.

| maker fills (n 760, 107 windows) | 5 s | 15 s | 30 s | 60 s |
|---|---|---|---|---|
| mid drift since fill (adverse selection) | -0.0179 [-0.028, -0.009] | -0.0228 [-0.033, -0.013] | **-0.0233 [-0.036, -0.012]** | -0.0260 [-0.040, -0.013] |
| mid minus fill price (incl. half-spread earned) | -0.0003 [-0.007, 0.007] | -0.0057 [-0.015, 0.003] | -0.0074 [-0.018, 0.002] | -0.0092 [-0.021, 0.002] |
| train day (12-04) drift | -0.0093 | -0.0137 | -0.0156 | -0.0258 |
| test day (12-05) drift | -0.0293 | -0.0347 | -0.0329 | -0.0262 |
| underdog-side drift | -0.025 | -0.034 | -0.034 | -0.024 |
| favourite-side drift | -0.010 | -0.011 | -0.012 | -0.028 |
| settlement proxy minus price | -0.031 [-0.083, -0.000], n 94, only 14 windows (weak) |

**Adverse selection is ~2.3 c/share at 30 s, CI excluding zero, more than twice the hybrid's 0.01
allowance**, and it eats the whole half-spread: maker fills mark slightly negative at every horizon.
Our 52 taker fills (straddle completions, a different selection from taker entry) show mid drift
-0.10 to -0.15 at 5-60 s (n 26-45).

## 4. Sports (calibration only; RC3 live validation not duplicated)

4,158 orders / 189 markets / 211 fills, 22-30 Nov. Fill is far rarer than BTC5m.

| stage | n | P(fill ever) [CI] | P(fill <= 30 s) |
|---|---|---|---|
| rn1_open | 3,309 | 0.027 [0.022, 0.033] | 0.018 |
| rn1_extend | 323 | 0.077 [0.053, 0.112] | 0.065 |
| two_sided_complete (given first leg filled) | 526 | **0.137 [0.110, 0.169]** | 0.055 |

Live 0.057 vs pregame 0.028. Ticks behind best bid 0-3: 0.014-0.023 each (no gradient;
2,806 orders have it unlogged). Median time to first fill 22.6 s, p90 623 s.
Out of sample (train c02-c09, test c10-c14): binned (stage, phase, ticks) Brier 0.0209 vs base
rate 0.0221 vs constant 0.3 0.0979; but it predicts 0.066 against an observed 0.0196 [0.015, 0.026]
- **not calibrated across the time split** (regime shift between campaigns).

Joint: of 129 market-campaigns quoted on both sides, P(YES any) 0.411, P(NO any) 0.403,
**P(both) 0.333 [0.258, 0.419] vs 0.166 if independent (ratio 2.0)**. The conditional completion
probability per completion order is 0.137.

Markouts (fills.csv, mid moves in favour of our side; bootstrap over markets): all fills 30 s +0.001
[-0.006, 0.009], 300 s -0.009 [-0.026, 0.008] (n 74-76, 29 markets). Opening fills 300 s
**-0.029 [-0.050, -0.006]**; completing fills 120 s +0.040 [+0.017, +0.071]. 136 of 211 fills have
no markout fields (UNSUPPORTED for those).

Rewards: programme fields seen (`reward_program`): ATP/WTA moneyline live pool $184 / 3 h, targetSize
19,000; day-of $40 / 6 h; table tennis live $17 / 3 h (targetSize 4,800), day-of $5 / 6 h (3,200).
**maxSpread is null in all four.** Reward rows on campaign markets: 33, **all PENDING, $0 PAID**;
account-wide union: PAID $11.81 (47 rows, mostly 15 Nov markets), PENDING $2.03, SKIPPED $0.53.
Verified marginal reward per filled dollar on the calibrated campaigns: **$0 PAID** (PENDING is not
money). Fees charged on sports fills: $0 (all maker).

## 5. Fee audit

| item | finding |
|---|---|
| maker fills (1,198 BTC5m) | `venue_fees` 0.0000 on all; `makerCommissionsBasisPoints` "0" on all 1,262 fills: maker fee 0 and **no rebate**, as modelled |
| taker fills (64) | venue fee 0.0000 on every one. Sizes 0.01-0.10 shares: theta*q*p*(1-p) is $0.00003-$0.0010, which banker's-rounds to $0.00 at the cent under **both** 0.095 and 0.11. All 64 agree with the cent-rounded model at either coefficient |
| coefficient (0.095 vs 0.11) | **UNSUPPORTED by fills**: no fill large enough to distinguish them. 0.095 rests on the market object's `feeCoefficient` (pmus_fees docstring), not on a charged fee |
| rounding granularity | venue reports 4 decimals yet shows 0.0000 where the exact fee is 0.0006-0.0010, so the venue rounds to the **cent** per order (or waives); `pmus_fees._fee(cents=False)` (4 dp) would over-charge these by the full exact amount ($0.031-0.036 total). Per-fill vs per-order rounding: indistinguishable (no partial fills) |
| controller comparison (bb7f6726b) | used theta 0.11 (`fee_theta` floor); the account's Tier-1 is 0.095. Rerun below uses 0.095; at clip sizes it rounds to $0 either way |

## 6. Timestamp audit

| quantity | p50 | p90 | p99 | max |
|---|---|---|---|---|
| book `stream_age_s` at decision | 0.039 s | 0.091 | 0.29 | 0.78 (0 > 1 s) |
| reference `index_age_s` (last 45 s only, n 322) | 0.59 s | 1.31 | 1.75 | 2.12 (0 > 5 s) |
| reference `receive_lag_s` | -0.27 s | 0.33 | 0.82 | 1.00 |
| venue `createTime` minus STEP `utc` | -0.058 s | -0.031 | -0.025 | -0.022 |
| STEP `utc` to log line | 0.06 s | 0.43 | 1.03 | 9.9 |
| abs(p_up - book mid) | 0.059 | 0.147 | 0.264 | 0.449 |

* STEP `utc` is stamped **after** submission (every createTime precedes it), so decision-to-insert
  latency is **not measurable** from these logs; it is bounded above by ~60 ms + book age.
* **The book leads the reference.** Correlation of step-to-step changes: reference change at step i vs
  book change at step i-1 = **+0.27**, same step +0.48, step i+1 = -0.06. A reference that is fresh
  by its own clock (p50 0.6 s) still lags the venue book by up to one step (~5-8 s). Decisions priced
  on `p_up` therefore use a fair value that the book has often already moved past; this is the
  mechanism by which a reference-edge taker entry is adversely selected.
* 106 of 4,746 steps had no `p_up` (105 STRIKE_NOT_FETCHED_YET, 1 CLOCK_MISALIGNED).
* The 30.6% post-only rejection rate on orders that did not cross the decision book is direct evidence
  that the book moved between snapshot and insert in those cases.

## 7. Controller comparison rerun with calibrated inputs

Predeclared metrics as in `btc5m_hybrid/COMPARISON_AND_LIVE_TEST.md`: net USD per window (mean,
95% bootstrap over windows), paired difference vs the straddle, fills, windows traded, end-of-window
unmatched exposure, worst-case window. HOLD = 0. Changes vs bb7f6726b: simulator maker fill =
P(accepted) x logistic P(fill <= 10 s) **fit on 12-04 only**; same-step legs drawn jointly with
ratio 1.125; each maker fill charged the measured 0.0233/share drift (sensitivity 0.0116 / 0.0364);
engine beliefs set to the measured touch attempt fill p 0.511 and drift; theta 0.095; no rewards.
Monte Carlo 12 seeds (4 for sensitivity / tape B).

**Tape A - held-out 2026-12-05, 55 windows, depth present, MTM settlement proxy:**

| controller | net/window [CI] | paired vs straddle | E[fills] | E[windows traded] | mean end unmatched | worst window |
|---|---|---|---|---|---|---|
| straddle (current) | **-0.0158** [-0.0269, -0.0041] | - | 813 (all maker) | 54.5 | $0.045 | -$0.173 |
| hybrid, reference fair | +0.0139 [-0.0037, +0.0353] | +0.0297 [+0.011, +0.052] | 298 (65 maker) | 53.0 | $0.058 | -$0.202 |
| hybrid, maker only | -0.0001 [-0.023, +0.024] | +0.016 [-0.006, +0.039] | 229 (183 maker) | 51.4 | $0.054 | -$0.217 |
| hybrid, mid fair | 0 (holds every step) | +0.016 | 0 | 0 | 0 | 0 |
| **hybrid, reference fair, taker fills charged our measured taker drift (0.11)** | **-0.131** [-0.160, -0.103] | -0.115 | 298 | 53.0 | $0.058 | -$0.555 |

Adverse 0.0116 / 0.0364: straddle -0.0043 / -0.0282; hybrid reference fair +0.023 / +0.007;
maker only +0.020 / -0.019. Decisive-only subset (8 windows): too small to rank (all CIs span 0
except hybrid ref fair +0.040 [0.006, 0.071] and maker only +0.104 [0.011, 0.203]).

**Tape B - 2026-11-12, 187 windows, TRUE settlement, no depth (queue at training median):**

| controller | net/window [CI] | paired vs straddle | E[fills] | windows traded | mean end unmatched | mean / worst window |
|---|---|---|---|---|---|---|
| straddle | -0.0123 [-0.0231, -0.0006] | - | 3,069 | 187 | $0.056 | -0.091 / -0.170 |
| hybrid, reference fair | **+0.0117 [+0.0019, +0.0219]** | **+0.024 [+0.013, +0.036]** | 1,175 (272 maker) | 185.8 | $0.053 | -0.033 / -0.140 |
| hybrid, maker only | -0.0099 [-0.0227, +0.0049] | +0.002 [-0.011, +0.018] | 961 (779 maker) | 183 | $0.061 | -0.073 / -0.246 |
| hybrid, mid fair | +0.0007 [+0.0002, +0.0014] | +0.013 | 19 | 8 | $0.0002 | ~0 / -0.052 |

(On tape B taker fills are at recorded prices against the true outcome, so the "taker drift" arm
double-counts and is not reported as a result; it is in the JSON.)

### What this does and does not show

* With calibrated maker fills the **current straddle is negative** on both tapes (-1.2 to -1.6 c per
  window, CI below 0 at central adverse), and roughly break-even only at the low adverse bound.
* The hybrid's reference-fair arm turns positive, **but 75-80% of its fills are taker entries/completions,
  whose adverse selection is UNSUPPORTED**: the simulator draws maker fills independently of the
  path and charges an average drift, and charges taker fills nothing extra. On tape A (MTM) a taker
  drift like our own completions' flips it to -13 c/window. On tape B (true outcomes) taker fills are
  priced honestly and the arm is +1.2 c [0.2, 2.2] - but tape B has no depth, and the original
  trade-through fill rule on the same tape gave -3.9 c: **the sign is decided by the fill model's path
  conditioning, which our data measure only as an average** (no BTC trades tape).
* Maker-only hybrid: not distinguishable from HOLD or from the straddle on either tape.
* Mid-fair hybrid still abstains almost entirely (0 of 55 / 8 of 187 windows).
* Activity: hybrid trades ~as many windows as the straddle with ~1/3 of the fills and similar
  unmatched exposure (~$0.05/window); worst-case window -$0.14 to -$0.20 vs the straddle's -$0.17.

## 8. Input status (never silently 0)

| input | status |
|---|---|
| BTC5m maker P(fill) at touch / behind touch | MEASURED (n 1,087; out-of-sample over-confident by ~6-11 pts) |
| BTC5m P(fill) for prices improving the bid | UNSUPPORTED (every such order was rejected post-only) |
| post-only rejection rate | MEASURED 0.306 |
| joint fill dependence | MEASURED ratio 1.125 [1.02, 1.23] (attempt level) |
| maker adverse selection | MEASURED 0.023/share at 30 s [0.012, 0.036] |
| taker-entry adverse selection | **UNSUPPORTED** (only straddle completions: drift ~0.10, n 34-45) |
| path-conditional fill (fills given the book moved through) | **UNSUPPORTED** (no trades tape) |
| BTC depth beyond the touch | **UNSUPPORTED** (touch size only) |
| BTC settlement for the depth tape | UNSUPPORTED for 96/112 windows (MTM proxy used) |
| BTC rewards | **UNSUPPORTED**: none verified (not a measured zero) |
| taker fee coefficient | UNSUPPORTED by fills (all fees round to $0); 0.095 from market `feeCoefficient` |
| maker fee / rebate | MEASURED 0 / 0 |
| sports P(fill) by stage/phase | MEASURED, not stable across the time split |
| sports joint fill | MEASURED ratio 2.0 (market level) |
| sports verified rewards on calibrated markets | MEASURED $0 PAID (33 rows PENDING) |
| BTC15m fills / markouts | NOT ANALYSED in this pass |

Reproduce (repo root): `python analysis/l5/calibration/calibrate.py`;
`python analysis/l5/calibration/sports_calibrate.py <data/sports_evidence>`;
`python analysis/l5/calibration/compare_calibrated.py` (~20 min);
`build_dataset.py` needs the Railway log pulls (STEP jsonl.gz, SESSION_REPORT json).
