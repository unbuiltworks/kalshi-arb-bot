# BTC5m extension-budget reallocation: pre-registration (6 Dec 2026)

**Status.** Written and pushed BEFORE the calibration tables were computed and BEFORE any reallocation, skip or control policy was simulated. The only simulations run so far are of the deployed controller (CURRENT), to calibrate the fill model (section 3). Research only: no Railway write, deploy, arming or order.

**Labels.** Every policy figure will be a REPLAY counterfactual (controller-in-the-loop simulation on logged books, priced at the venue outcome). It is not shadow, live or realized P&L. Rewards and rebates are 0 (none source-confirmed for BTC5m).

## 1. Question and hypothesis

The 121-window decomposition (`reports/evidence/btc5m_net_per_dollar_20261206/sequence_lens_out.txt`) splits the deployed controller's capital by the sequence each lot belongs to (a lot plus the completions it later received):
- opening sequences +0.44 c/$ [−3.6, +1.7] (break-even);
- same-side trajectory-extension sequences **−2.83 c/$ [−5.4, −1.4]** (FIFO; LIFO −2.68).

**Hypothesis (owner, 6 Dec).** Capital the controller spends on same-side extension sequences, redirected at equal total capital toward (a) fresh economically justified acquisition or (b) low-cost completion (pair cost ≤ 0.96, at the touch or deeper), raises net $ per $ deployed and net per window. The decision is made with joint path values: the split-inventory evaluator (`src/l5_action_value.py` with the completion/excess split of `ee62b4f79`) and the payoff engine, on the full window trajectory. Standalone fill returns are not used. This is not an extension ban: it must beat a pure skip.

## 2. Data and splits

- The same 122 current-build live windows as the opening-plan study (98 S97 windows from 2026-12-04 1405z, plus the 24 guard A/B windows 2200z–2355z).
- **TRAIN** (calibration only): the first 49 S97 windows by time.
- **TEST** (every pass check): the other 49 S97 windows plus the 24 guard A/B windows = 73 windows. This is the out-of-time half.
- **LATEST CAMPAIGN**: the 24 guard A/B windows, reported separately.

## 3. Simulator and fill models (fixed before this file)

The controller-in-the-loop simulator `scripts/l5_btc5m_eval/opening_plan/cls.py` steps the controller of the option tree. With the option unset, that tree is byte-identical to release `8f2cbe6f6` on 24,000 states. It runs on every logged STEP with the deployed parameters (`ctl.py`), now **including the completion-only taker** every live campaign ran with (`ctl.TAKER_KW`, with the executor's taker gate emulated in `cls.py`). The opening-plan CLS lacked it.

By role (fills/window, actual vs CAL): opening orders 1.93 vs 1.42, extensions (TRAJECTORY_ADD) 2.93 vs 3.16, payoff completions (WIN_WIN) 2.16 vs 2.09, taker completions 0.61 vs 0.19, recovery 0.17 vs 0.40. CAL fixes capital (104%) and net/$ (−1.06c vs −1.07c); the remaining fill-count gap (7.26 vs 7.90) sits in orders placed while flat that fill after the window is in position, and LOW/HIGH bracket it.

In-position under-fill, diagnosed by role in `scripts/l5_btc5m_eval/fillmodel/fill_diag.py` (`reports/evidence/btc5m_fillmodel_20261206/`), all calibrated on CURRENT only. Every result is reported under all five models:

| Model | In-position queue hazard × | Dead-on-clear × | Fills/window | Capital/window | Net/$ | Role |
|---|---|---|---|---|---|---|
| ACTUAL | | | 7.90 | 0.1728 | −1.07c | |
| LOW | 1.0 | 1.0 | 5.80 | 0.1519 | −1.03c | lower bracket (under-fills) |
| CAL | 1.5 | 0.0 | 7.26 | 0.1791 | −1.06c | primary: closest on capital and net/$ |
| HIGH | 2.0 | 0.0 | 8.05 | 0.1915 | +0.41c | upper bracket (over-fills) |
| PESSIMISTIC | 1.0 (hazards not rescaled for post-only rejection) | 1.0 | 5.28 | 0.1408 | −3.05c | pessimistic |

## 4. Joint path values (the evaluator's model, fitted on TRAIN only)

`scripts/l5_btc5m_eval/ext_realloc/calib.py` builds the model on TRAIN actual fills, with FIFO lots as in the sequence lens.

**Lot classes.** A lot is the unmatched remainder of a fill.
- **ACQ**: created when the window held no excess, either flat or balanced.
- **EXT**: created on the side that already held at least as much as the other side, while in position.

**Sequence value per share of a lot** = [Σ matched n·(1 − pair cost) + unmatched·(won − p)] / lot qty. This is the lot plus every completion it later received.

**Cells.** Minute of the window (0–4) × price class (cheap < 0.40 ≤ mid ≤ 0.60 < rich).
- A cell with fewer than 10 TRAIN lots takes its class's pooled mean.
- Each class's table is entered into the evaluator as its `continuation` term: `p_complete` 1, `edge` = cell value. `maker_edge` is 0 at every depth, so the excess value is exactly the measured sequence value.

**Completion value per completed share** = the TRAIN mean of (won_side − px) over completing pieces with pair cost ≤ 0.96. This is the joint marginal value of completing: the open lot's value changes from (won_o − p_o) to (1 − p_o − px), a difference of (won_s − px). It is entered as `completion_edge`.

**Other model settings.**
- Fill probability by depth: the evaluator's default table, which is calibrated on the current build's live maker orders.
- Fee: taker 0.11·p(1−p), maker 0.
- Hard limits as live: side $0.30, unmatched $0.10, window loss $0.20.

The evaluator is called with the EXT table when the candidate adds excess on a side already at least even. It is called with the ACQ table when the position is balanced. A buy that completes and then overshoots splits at the deficit (the `ee62b4f79` rule). Its overshoot is valued with the EXT table.

## 5. Policies

All policies run the same controller and the same parameters. They differ only in what they do with legs the controller sizes as **TRAJECTORY_ADD** while in position: the same-side extension, as reported in its `payoff_sizing`.

**CURRENT.** The deployed controller, unchanged.

**SKIP.** Every TRAJECTORY_ADD leg is withheld. Nothing replaces it.

**XR (the rule).** At each in-position STEP:
1. For each TRAJECTORY_ADD leg, compute its joint value EV_ext with the evaluator, at its own side, price and qty.
2. Enumerate the alternatives for the window budget B plus this leg's notional:
   - **(b) LOW-COST COMPLETION.** A maker buy on the deficit side at depth 0, 1 or 2 ticks below that side's bid. It must have pair cost (held average + price) ≤ 0.96. Qty is at most the deficit not already covered by working buys on that side, and at most the budget ÷ price.
   - **(a) FRESH ACQUISITION.** Only when balanced (|UP − DOWN| < 0.01) and t < 240 s: a straddle pair, one maker buy per side at its bid. Qty is the budget ÷ the pair price. Its joint value is EV_UP + EV_DOWN.
3. Decide:
   - If the best alternative has EV > 0 and EV > EV_ext, withhold the extension (B += its notional) and place the alternative (B −= its notional).
   - Otherwise, if EV_ext ≤ 0, withhold the extension (B += its notional).
   - Otherwise keep the extension.
4. On a STEP with no extension and B > 0, the same alternatives are scored and the best with EV > 0 is placed.

**Constraints on XR.**
- B is per window and never exceeds the dollars withheld, so XR never deploys more than CURRENT would have committed.
- XR orders are post-only, tagged so the controller never requotes them.
- An XR order is cancelled at age 240 s (the live leg age). Its unfilled notional returns to B.
- Every hard cap applies: the evaluator's hard blocks, and the controller counts XR orders as resting exposure.
- No taker is added, no limit is loosened, and the clip is unchanged.

**RAND (equal-capital controls).**
- RAND withholds exactly the extensions XR would withhold, using the same criterion.
- At each eligible STEP, with probability 0.3, it spends on an alternative chosen **uniformly at random** from the eligible (a)/(b) set, ignoring EV.
- Its total spend per window and seed is capped at the dollars XR actually spent there, so it reallocates the same dollars at random.
- 100 draws on TEST under CAL.

## 6. Metric

**Primary.**
- Net $ per $ deployed (capital = filled cost plus fees).
- Net per window.

Both are on TEST, paired by window, with a window-clustered bootstrap (5,000) for the confidence intervals. CAL is the primary fill model. Simulations use 10 seeds per window, with common random numbers across policies.

**Also reported.**
- TRAIN.
- LATEST CAMPAIGN.
- All five fill models.
- Capital per window.
- Matched and residual P&L.
- Changed decisions:
  - extensions kept and withheld;
  - completions and acquisitions placed;
  - B left unspent;
  - examples.

## 7. Pass bar (all must hold; otherwise FAIL, reported with numbers)

1. **TEST, CAL.** XR − CURRENT net per window > 0, with the 95% CI lower bound > 0.
2. **TEST, CAL.** XR beats SKIP on net per window and on net per $, both as point estimates.
3. **LATEST CAMPAIGN, CAL.** XR − CURRENT > 0 and XR − SKIP > 0 on net per window, as point estimates.
4. **Equal-capital controls (TEST, CAL).** XR's (XR − CURRENT) total beats at least **90%** of the 100 RAND draws.
5. **Every other fill model (PESSIMISTIC, LOW, HIGH), TEST.** XR − CURRENT > 0 and XR − SKIP > 0 on net per window.
6. **Equal capital.** XR capital per window ≤ 105% of CURRENT's on TEST under CAL.

**If it passes:** implement XR as ONE default-off controller option, with parity and safety tests and a full suite against base.

**If it fails:** report FAIL with every number. Nothing is implemented.

## 8. What this cannot show

- A replay pass is not live evidence. The fill model is calibrated, not exact (section 3).
- The evaluator's tables are fitted on 49 windows.
- Nothing here is realized profit.

## 9. Amendments (made after the TRAIN tables were first computed, BEFORE any policy was simulated)

**A. Lot classes.**
- **Problem.** Run as first written, section 4 put almost every extension lot in ACQ (TRAIN: ACQ 201, EXT 12). The controller's TRAJECTORY_ADD extensions are mostly placed from a balanced position, and "balanced" was tested first.
- **Change.** That contradicts section 1, which quotes the sequence lens, and section 5, which identifies extensions by TRAJECTORY_ADD. The classes now follow the sequence lens:
  - **EXT** = a lot from a fill sized TRAJECTORY_ADD (not an opening order, not recovery or crossing);
  - **ACQ** = a lot from an opening order, or opened at balance otherwise;
  - anything else is OTHER and is not used.
- **Evaluator tables.** The extension under test and the completion alternative use the EXT table; the acquisition alternative uses the ACQ table.

**B. Fresh acquisition.**
- **Change.** It is now ONE maker buy at a side's bid (whichever side has the higher joint value), valued with the ACQ table.
- **Reason.** That is exactly how ACQ lots are measured: a lot opened at balance plus the completions it later received. Valuing a two-leg pair as two ACQ lots would count the pair's matched profit twice.

**Disclosure.**
- While checking amendment A, the class values were also printed for all 122 windows and for TEST: EXT −5.42 and −8.70 c/$; ACQ +0.23 and −0.32 c/$; completion value per completed share −0.0083 and **−0.0586**. The TRAIN completion value is **+0.0582**.
- No policy had been simulated. The rule's tables remain TRAIN-only and were not changed by this.
- It is stated here because the completion value changes sign out of time, which is directly relevant to the outcome.

**TRAIN tables** (amendment A): `reports/evidence/btc5m_ext_realloc_20261206/calib_out.txt`.
- EXT −1.25 c/$ (145 lots);
- ACQ +1.02 c/$ (84 lots);
- completion +0.0582 per completed share (111 pieces).
