# BTC5m extension-budget reallocation: result (6 Dec 2026), **FAIL**

**Verdict.** FAIL. Five of the six pre-registered checks fail. Nothing is implemented, and no controller option is proposed.

**Labels.** Every figure is a REPLAY counterfactual: the controller-in-the-loop simulator (CLS) run on the logged books of the 122 current-build live windows, priced at the venue outcome. It is not shadow, live, filled, settled or realized P&L. Rewards and rebates are 0.

**Pre-registration.** `reports/l5_btc5m_extension_reallocation_preregistration_20261206.md`.
- Pushed in `734007a5c`.
- Amendments A and B, and the TRAIN tables, were pushed in `1c42b5131`.
- All of this was pushed before any policy was simulated.

**Scope.** Research only. No Railway write, deploy, arming or order.

**Evidence.** `reports/evidence/btc5m_ext_realloc_20261206/`:
- `xr_run_out.txt` and `xr_run.json`: every model, every split, RAND, the pass bar and examples;
- `xr_diag_out.txt`: the diagnostic split;
- `calib_out.txt` and `calib_train.json`: the TRAIN tables.

**Code.** `scripts/l5_btc5m_eval/ext_realloc/`:
- `calib.py`, `xr.py`, `run.py` (pre-registered);
- `diag.py` (diagnostic, not pre-registered).

**Fill model (item 1).** `scripts/l5_btc5m_eval/fillmodel/fill_diag.py` and `reports/evidence/btc5m_fillmodel_20261206/`.

## 1. Item 1: the simulator in-position under-fill, fixed for capital and bracketed for fill count

**Problem.** The opening-plan CLS produced 5.72 fills per window against 7.90 live, and 0.1515 capital per window against 0.1728.

**Diagnosis by role.** Fills per window, actual vs the original CLS:

| Role | Actual | Original CLS |
|---|---|---|
| Opening orders | 1.93 | 1.35 |
| TRAJECTORY_ADD extensions | 2.93 | 2.14 |
| WIN_WIN completions | 2.16 | 1.97 |
| Taker completions | 0.61 | 0 |

**Partial fills are not the cause.** There are 963 distinct filled orders against 964 fill events.

**Two causes.**
1. **Missing taker completion (disclosure).** The opening-plan CLS did not model the completion-only taker that every live campaign ran with, although that study's pre-registration said it was modelled. It is now emulated with the executor's gate: a held other side, worst price = max(ask + tick, limit), pair basis + worst + fee ≤ 0.99, at most $0.10 notional, and depth.
2. **In-position queue progress.** It is too slow: the hazard multiplier is 1, and dead-on-clear kills orders that live would fill.

**Named fill models.** Calibrated on CURRENT only, before any policy run:

| Model | In-position hazard × | Dead-on-clear × | Fills/window | Capital/window | Net/$ |
|---|---|---|---|---|---|
| ACTUAL (live) | | | 7.90 | 0.1728 | −1.07c |
| LOW | 1.0 | 1.0 | 5.80 | 0.1519 | −1.03c |
| **CAL (primary)** | 1.5 | 0.0 | 7.26 | 0.1791 (104%) | −1.06c |
| HIGH | 2.0 | 0.0 | 8.05 | 0.1915 | +0.41c |
| PESSIMISTIC | raw hazards | 1.0 | 5.28 | 0.1408 | −3.05c |

**What CAL matches.** CAL reproduces live capital (104%) and live net per dollar (−1.06c vs −1.07c).

**What CAL does not match.** The fill count is 7.26 vs 7.90. The remaining gap is in orders placed while flat that fill after the window is in position:
- opening orders: 1.42 vs 1.93;
- taker: 0.19 vs 0.61;
- recovery: 0.40 vs 0.17.

**Bracket.** LOW (5.80) and HIGH (8.05) bracket the fill count. PESSIMISTIC is the floor. Every item-2 result is reported under all four models.

**Caution.** HIGH turns CURRENT positive (+0.41c/$). This shows that the absolute net per dollar is sensitive to in-position fill intensity. Live sits between CAL and HIGH on fill count, but at CAL on net per dollar.

## 2. Item 2: the test as pre-registered

**Data.** 122 windows:
- TRAIN: the first 49 S97 windows, used for calibration only;
- TEST: the other 49 S97 windows plus the 24 guard A/B windows, 73 in all, used for every check;
- LATEST: the 24 guard A/B windows.

**Simulation.** 10 seeds per window, with common random numbers across policies. The confidence intervals are a window-clustered bootstrap with 5,000 resamples.

### 2.1 Primary: CAL

| Split | Policy | Net/window | Net/$ | Capital/window | Matched/window | Residual/window | Fills/window |
|---|---|---|---|---|---|---|---|
| TEST (73) | CURRENT | −0.00165 | −0.86c | 0.1909 | +0.00354 | −0.00510 | 7.84 |
| | SKIP | −0.00025 | −0.29c | 0.0862 | +0.00118 | −0.00142 | 2.72 |
| | **XR** | **−0.00187** | **−0.96c** | 0.1951 | −0.00001 | −0.00169 | 7.95 |
| LATEST (24) | CURRENT | −0.00150 | −0.80c | 0.1860 | | | |
| | SKIP | +0.00002 | +0.03c | 0.0872 | | | |
| | XR | −0.00149 | −0.82c | 0.1814 | | | |
| TRAIN (49) | CURRENT | −0.00229 | −1.42c | 0.1615 | | | |
| | SKIP | −0.00076 | −0.97c | 0.0778 | | | |
| | XR | −0.00410 | −2.49c | 0.1645 | | | |

Paired differences in net per window:

| Split | XR − CURRENT [95% CI] | XR − SKIP [95% CI] | SKIP − CURRENT |
|---|---|---|---|
| TEST | −0.00022 [−0.00166, +0.00117] | −0.00162 [−0.00317, +0.00004] | +0.00139 |
| LATEST | +0.00001 [−0.00222, +0.00252] | −0.00151 [−0.00436, +0.00220] | +0.00152 |
| TRAIN | −0.00180 [−0.00372, −0.00005] | −0.00334 [−0.00554, −0.00122] | +0.00154 |
| ALL (122) | −0.00086 [−0.00201, +0.00028] | −0.00231 [−0.00356, −0.00099] | +0.00145 |

### 2.2 Other fill models, TEST

| Model | CURRENT net/window (net/$) | SKIP | XR | XR − CURRENT [CI] | XR − SKIP [CI] | SKIP − CURRENT |
|---|---|---|---|---|---|---|
| LOW | −0.00171 (−1.07c) | −0.00024 (−0.29c) | −0.00198 (−1.19c) | −0.00027 [−0.00171, +0.00107] | −0.00174 [−0.00309, −0.00041] | +0.00147 |
| HIGH | +0.00120 (+0.59c) | +0.00014 (+0.16c) | +0.00050 (+0.24c) | −0.00070 [−0.00278, +0.00159] | +0.00036 [−0.00151, +0.00262] | −0.00106 |
| PESSIMISTIC | −0.00448 (−3.04c) | −0.00160 (−1.99c) | −0.00479 (−3.13c) | −0.00030 [−0.00154, +0.00088] | −0.00319 [−0.00441, −0.00196] | +0.00288 |

### 2.3 Equal-capital random controls (TEST, CAL, 100 draws)

XR's (XR − CURRENT) total beats **50.0%** of the RAND draws. Mean per window:
- XR − CURRENT: −0.00022;
- RAND − CURRENT: −0.00031.

Spending the withheld dollars by the rule is no better than spending them at random.

### 2.4 Pass bar

| # | Check | Result |
|---|---|---|
| 1 | TEST CAL: XR − CURRENT > 0 with CI lower bound > 0 | **FAIL** (−0.00022, lower bound −0.00166) |
| 2 | TEST CAL: XR beats SKIP on net/window and net/$ | **FAIL** (−0.00187 vs −0.00025; −0.96c vs −0.29c) |
| 3 | LATEST CAL: XR − CURRENT > 0 and XR − SKIP > 0 | **FAIL** (+0.00001; −0.00151) |
| 4 | XR beats ≥ 90% of RAND | **FAIL** (50.0%) |
| 5 | PESSIMISTIC, LOW and HIGH: XR − CURRENT > 0 and XR − SKIP > 0 | **FAIL** (XR − CURRENT is negative in all three) |
| 6 | XR capital ≤ 105% of CURRENT | pass (0.1951 vs 0.1909, 102%) |

## 3. Changed decisions (XR, CAL, per seed, all 122 windows)

**Extensions.**
- TRAJECTORY_ADD legs scored: 764.5.
- Kept: 329.5 (43%).
- **Withheld: 435.0 (57%).**

**Alternatives placed.**
- 114.2 fresh acquisitions.
- **8.3 low-cost completions.** Completions at pair cost ≤ 0.96 on the deficit side are rarely available when an extension is proposed.

**Dollars.** XR withheld $0.0582 per window and placed (reallocated) $0.0250 per window. The rest of the budget stayed unspent.

**Typical decisions.** Most extensions are small rich-side legs (0.62–0.85) placed from a balanced position. The EXT table values them below zero (EV about −0.0002 for 0.02 shares). Every alternative is also negative, so nothing is placed. For example:
- t = 29 s, inventory 0.06 / 0.06, extension DOWN 0.82 × 0.02 at EV −0.00020;
- alternatives: UP 0.17 × 0.09 at −0.00039, and DOWN 0.82 × 0.02 at −0.00024;
- result: withheld, nothing placed.

**Other models.** The decision counts under LOW, HIGH and PESSIMISTIC are in `xr_run_out.txt`; they show the same pattern.

## 4. Diagnostic (NOT pre-registered): where XR loses

XRW is XR's withholding with no reallocation. It splits XR into two parts. Results under CAL, net per window:

| Split | XR − XRW (the reallocation) | XRW − SKIP (the extensions XR kept) | SKIP − CURRENT |
|---|---|---|---|
| TEST | +0.00032 | −0.00194 | +0.00139 |
| LATEST | −0.00017 | −0.00134 | +0.00152 |
| TRAIN | −0.00132 | −0.00202 | +0.00154 |

**Reading.**
1. **The kept extensions are the main loss, and the scoring ranks extensions backwards.**
   - The extensions the TRAIN EXT cells scored above zero (kept) cost −0.00194 per window against SKIP on TEST.
   - The extensions they scored ≤ 0 (withheld) were worth +0.00054 to CURRENT on TEST (CURRENT − XRW), and +0.00049 on TRAIN. On LATEST they were worth −0.00019.
   - Path interactions make this split approximate. Even so, the cell tables do not separate good extensions from bad ones out of time. EXT is −1.25 c/$ overall on TRAIN, from 145 lots, mostly in pooled cells.
2. **The reallocation itself is about zero.** It is +0.00032 on TEST, −0.00017 on LATEST and −0.00132 on TRAIN, and it is no better than random (section 2.3).
3. **The completion value changes sign out of time.** It is +0.0582 per completed share on TRAIN and −0.0586 on TEST. This was disclosed in pre-registration section 9 before any policy run. The ACQ value moves from +1.02 c/$ (TRAIN) to −0.32 c/$ (TEST). The joint values the rule depends on are not stable across time halves at this sample size.

## 5. Observation: SKIP is a control, not a candidate

SKIP beats CURRENT on net per window under CAL (+0.00139 TEST, +0.00152 LATEST, +0.00154 TRAIN), LOW (+0.00147) and PESSIMISTIC (+0.00288). It does so at about 45% of the capital.

It does **not** beat CURRENT under HIGH (−0.00106). Its net per dollar is still ≤ 0 everywhere except LATEST under CAL (+0.03c) and HIGH (+0.16c TEST).

**Why it is not proposed.**
- SKIP mostly removes volume: fills drop from 7.84 to 2.72 per window, and matched P&L falls with it.
- It is a blanket extension ban, which the owner excluded.
- It was a control here, not a pre-registered candidate.

**What it does support.** The sequence-lens finding that extension sequences carry the loss is consistent with the CLS under three of the four fill models.

**If pursued.** Any extension-restriction candidate would need its own pre-registration, selective rather than blanket. It would have to beat SKIP in net per dollar under the fill-model bracket, which XR does not.

## 6. What this cannot show

- These are replay counterfactuals on 122 windows under a calibrated, not exact, fill model.
- The evaluator tables were fitted on 49 windows.
- Nothing here is realized.
- A FAIL of this rule does not show that no reallocation works. It shows that this pre-registered rule, with TRAIN-fitted joint path values, does not beat the current controller, the skip control or random reallocation of the same dollars.

## 7. Code changes after the pre-registration push

These changes are not to the rule:
- `run.py`: a guard that skips the RAND block when TEST is empty. This only happens with the debug `--limit` flag; the full run is unaffected.
- `xr.py`: the XRW diagnostic mode was added. It returns None at the spend step and does not alter XR.
- `diag.py`: new, diagnostic only.
