# BTC5m dynamic execution: capability audit and an action evaluator (2026-12-05)

**Status.**
- Research plus one **evaluation-only, default-off** controller change: `c1ec6a58c` (on top of the guard release candidate `084fbd031`).
- Nothing is deployed or armed.
- No limit, cap, taker permission or authorization gate is changed.

**Labels.** Replay and model figures are expected values under a stated model. They are not settled and not realized P&L.

**Evidence:** `reports/evidence/dynamic_execution_20261205/`.

**Scripts:** `scripts/l5_btc5m_eval/dynamic/`.

## 1. The question

The owner asked for an active controller. It should search, at every state, for the most profitable executable next action on either side, rather than only blocking bad actions. It should:

- choose side, quantity, maximum price, and whether to quote, take, reprice, reduce or hold;
- value outcomes on the whole-position settlement payoff over every fill combination of the outstanding orders;
- include fees, depth, conditional fill probability and calibrated rewards;
- not force equal inventory, completion, or "cheaper is better".

The first step was to find which of these capabilities already exist and why they do not produce profitable decisions.

## 2. What already exists

| Capability | Where | What it optimises | Why it does not produce profit |
|---|---|---|---|
| **Whole-position payoff, every fill state** | `_ww_outcomes`, `trajectory_quantity` (vertex enumeration) | The **worst** settlement outcome | It is a risk bound, not a value. It never asks whether a buy is worth its price. |
| **Lock-and-grow** (`..._LOCK_PRESERVE`, dip $0.02) | `trajectory_floor` | Never let the worst outcome drop more than one dip; protect a lock | Same: it sizes against the worst case only. |
| **Last-fill guard**, late cutoff | `_no_avg_down`, `084fbd031` | Remove extensions that measured negative | Subtractive only. Under guard + cutoff the replay is about +$0.001/window (economic blocker report §4). |
| **Pair caps** (0.96 completion and trajectory) | sizing, completion | Lock pairs cheaply | A fixed threshold, not a value. |
| **Recovery**, taker completion ($0.10 max, fee floor 0.11) | recovery path | Cap the worst window | Insurance at 6–16 c/contract (blocker report §1 #2). |
| **Measured fill model** | `straddle_fill_model_measured` | Fill probability per rung | Used for pacing, not for value. |
| **`p_up` index model** | runner reference | Fair value | **Worse than the mid** from minute 1 (Brier 0.073 vs 0.059 at minute 3). Taking toward it loses −0.8 to −4.3 c/share at gaps ≥ 5 c (CIs include 0). |
| Reward measurement | sports lane only | | **BTC5m has no measured reward or rebate input.** |

**The missing piece was the value of an action.** Every existing rule is either a worst-case bound or a fixed threshold. None of them ranks the candidate actions on expected value.

## 3. The evaluator (`c1ec6a58c`, evaluation only)

`src/l5_action_value.py` is pure stdlib with no side effects. At each step it enumerates:

- **HOLD**;
- **MAKER BUY** of either side, at three kinds of price:
  - one tick inside a spread of at least 2 ticks;
  - at the bid;
  - 1, 2, 5 or 10 ticks below the bid;
  - each over a quantity grid of 0.01–0.20.
- **TAKER BUY** at the ask plus one tick of slippage, within 75% of displayed depth, paying fee 0.11·p(1−p);
- **REDUCE**: sell the unmatched excess at the bid. It is reported only, and never feasible, because selling is not supported.

Every candidate gets:

- **EV** = P(fill) × qty × (edge + calibrated reward − fee);
- **the whole-position worst outcome**, over every fill state of all working orders plus the candidate.

**Hard limits** decide feasibility:
- the $0.30 side cap;
- the $0.10 unmatched cap;
- the $0.20 window-loss cap.

**Static rules** are only *labelled*:
- the pair cap;
- the lock-and-grow floor;
- the last-fill guard;
- the 180 s cutoff;
- the fixed clip.

This way the log shows which positive-EV actions each rule prevents and what they are worth.

**Wiring.**
- `Params.action_eval` (env `L5_BTC5M_ACTION_EVAL=SHADOW`, exact spelling) adds `evaluation["action_eval"]` and a compact `STEP` report key.
- It **never changes an order.** Tests pin both directions over 300 random states with the guard and cutoff mixed in:
  - off is byte-identical to today;
  - on is identical except for the evaluation key.
- A failure inside the evaluator is reported, never raised.
- Tests: 10 new. The 146 related tests pass.

**The default model** is what the live evidence supports:
- fair value = the mid;
- maker edge = 0;
- no reward.

Measured on 1,348 maker orders at the bid in the current build: 47% filled, priced 0.6 c below mid, **+60 s markout −0.0 c**. The 0.6 c discount is exactly paid back in adverse selection.

## 4. Replay: every armed step of the current build

98 windows, 3,443 armed steps (`action_eval_replay.txt`).

For each step the replay rebuilds:
- the inventory;
- the book;
- the guard's anchors from the fills so far;
- the lock-and-grow floor.

Then it scores every candidate under six value models.

**About the figures.** "Best-EV summed" adds the best action's EV over all steps. The same order is re-offered every step, so the sum is an **upper bound and a ranking device**, not dollars per window.

| Model | Feasible positive-EV action exists | Best EV, all static rules respected | Pair cap relaxed | Floor relaxed | Guard relaxed | Cutoff relaxed | Clip relaxed | All rules relaxed |
|---|---|---|---|---|---|---|---|---|
| **ZERO** (evidence: mid fair, 0 edge) | **0 of 3,443 steps: HOLD everywhere** | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| MARKOUT (measured +60 s markout by depth) | 3,438 | 0.44 | 1.49 | 0.66 | 0.63 | 0.47 | 0.78 | 9.24 |
| SETTLED (measured settled value by depth; noisy) | 3,443 | 1.34 | 5.17 | 2.45 | 1.87 | 1.44 | 2.20 | 32.98 |
| REWARD 0.5 c/share (hypothetical) | 3,443 | 0.09 | 0.25 | 0.14 | 0.12 | 0.10 | 0.17 | 1.62 |
| REWARD 1 c/share (hypothetical) | 3,443 | 0.19 | 0.51 | 0.29 | 0.23 | 0.20 | 0.34 | 3.23 |
| REWARD 2 c/share (hypothetical) | 3,443 | 0.37 | 1.01 | 0.58 | 0.47 | 0.39 | 0.68 | 6.47 |

What this shows:

1. **Under the evidence-supported model, no feasible action has positive EV, at any step.**
   - No static rule is blocking money. There is nothing to unblock.
   - The controller's own placements are EV ≈ 0 under that model, which matches the live result: settled ≈ 0 per window.
   - Matched-pair margin and residual loss are the two halves of zero edge:
     - matched pairs **+$0.363**;
     - residual **−$0.327**.
   - Locking a pair reduces variance. It does not create EV once adverse selection is counted.
2. **The MARKOUT and SETTLED models are not evidence of an edge.** Their positives come from the deeper-quote buckets:
   - "4–9 c below" has a +2.0 c markout on 83 orders;
   - "2–3 c below" has a +5.6 c settled value on 35 orders;
   - deeper is clearly worse: ≥ 10 c below settles at −20.9 c/contract.

   These are small, state-selected samples whose CIs include 0 (`edge_by_state.txt`). They show what the rules would cost **if** such an edge were real.
3. **If an edge or reward existed, the binding rules would be, in order:**
   - **the pair cap**: ×2.7 the compliant EV;
   - **the fixed clip**: ×1.8;
   - **the lock-and-grow floor**: ×1.6;
   - then the guard and the cutoff.

   Relaxing all of them together is worth ×17, but that figure is mostly **size**. Linear EV with only the hard caps always wants the largest quantity the caps allow.

   So a dynamic controller in a reward market must replace the fixed clip and pair cap with EV-based quantity **under the hard caps**. That is exactly what the evaluator computes.
4. **Taker actions are never positive** at mid-fair. Taker fee plus one tick of slippage plus half the spread is 1.5–3 c/share against zero edge. Selective taking needs a fair-value input that beats the mid, and `p_up` does not.

## 5. What this means for profit

**BTC5m on its own cannot reach the target at the current limits, whatever the controller does.**

- The side caps hold about 0.6 contracts per side at mid prices.
- Even a real 2 c/share edge on every contract gives about **$0.024/window**, or about **$7/day** over 288 windows.
- The measured edge is 0.
- **$480/day** therefore needs a market with real, source-confirmed edge or credited rewards, *and* more capital or concurrency. Both are owner decisions.

The dynamic layer is the right architecture. Its inputs decide whether it makes money:
- **Calibrated fair value.** The BTC5m calibration and taker-economics study is running. It looks for anomalies by price, time and favourite/longshot that a calibrated fair could exploit.
- **Calibrated rewards and rebates.** The sports recorder work and the crypto reward-eligibility scan are both running.

## 6. Smallest high-impact changes: done and next

**Done.**
- The evaluator, in `c1ec6a58c`. It reuses the payoff engine's vertex method, the existing limits, the guard anchors, the lock floor and the cutoff. It is not a new controller.
- With `L5_BTC5M_ACTION_EVAL=SHADOW` on a later authorized run, every `STEP` logs:
  - the best action and its EV;
  - the lock-growing action, if any;
  - which positive-EV actions each rule prevented.

  This is pure logging with no order change. It still needs the same deploy authorization as any code change.

**Next, in order of expected $ impact:**
1. **Feed the evaluator a real edge input where one exists.** This is the only path to positive EV, so it is the largest item.
   - Reward-eligible markets: sports, and longer crypto if the scan confirms eligibility.
   - Any calibrated fair-value anomaly from the calibration study.

   The model table is per market: `fill_prob`, `maker_edge`, `reward_per_share`.
2. **Decision mode for reward markets.** Behind the same hard limits, let the evaluator choose quantity and rung in place of the fixed clip and pair cap.
   - Default off, and tested so it only selects among feasible actions.
   - Proposed only when (1) gives a positive input with a CI that excludes 0, or a credited reward.
3. **BTC5m stays on the guard (+ cutoff) path** as the cheapest bounded learning lane. Its live value is execution fidelity and pooled evidence, not profit.

## 7. Guard validation (prepared independently)

- The release candidate moves to **`084fbd0312989f3d7cf067e25644aaa64b0f268c`**, the late-cutoff rename that keeps the executor free of `_late`.
- Patch: `reports/evidence/economic_blocker_20261205/release_3e261e46e_to_084fbd031.patch`.
- `c1ec6a58c` (this evaluator) is **not** part of that release. It would only enter a later, separately authorized release.
