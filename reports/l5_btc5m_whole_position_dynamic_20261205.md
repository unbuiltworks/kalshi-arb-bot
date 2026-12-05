# BTC5m whole-position dynamic management: can the existing evaluator and payoff engine cut the residual without giving up matched profit? (5 Dec 2026)

**Status.**
- **L5 fidelity:** unchanged. Nothing here alters the controller.
- **Execution:** research only. No order, deploy, variable or release change. The release checkout `/home/user/wt-navd` (8f2cbe6f6) was only read: its engines were imported with bytecode writing disabled.
- **Accounting:** every policy figure is a **REPLAY counterfactual** on logged books and venue-confirmed fills, priced at venue outcomes. Replay ≠ shadow ≠ live ≠ realized. The baseline figures are SETTLED leg sums of actual fills (not all cash-confirmed).
- **Pre-registration:** `reports/l5_btc5m_whole_position_dynamic_preregistration_20261205.md`, committed and pushed (`6f86111a6`) **before** any policy outcome was computed.

## Verdict

**FAIL for all four policies.** No dynamic policy built from the existing evaluator or payoff engine preserves matched profit while reducing the residual. **Nothing was implemented** (no `wt-wpm` worktree or branch was created), and **no live validation is proposed**.

- Every hedge policy does cut the residual. But it does so by turning residual losses into matched pairs bought above $1 and paying spread, fees and fill-time adverse selection on the way. Matched P&L falls by more than the residual improves.
- The one subtractive policy (P4, adaptive sizing) is net-positive at the point estimate only by trading less: 44% of volume. It is identical to a non-selective ban on extensions.
- The engines' timing is never better than random timing; it is worse in every case.

## 1. Sales on this lane: a capability gap with no economic content

1. **Not supported by the release.**
   - `src/l5_btc5m_execution.py` `_order_fault` refuses any order whose intent is not `BUY` (`ONLY_MAKER_BUY_SENT`).
   - A crossing order that is not a pair completion keeps `TAKER_NEVER_SENT`.
   - The legacy controller's `EXIT_OR_FLIP` SELL is therefore never sent.
   - The evaluator's `REDUCE` candidate is hard-blocked with `SELL_NOT_SUPPORTED`.
2. **Economically the same order as buying the other side.**
   - PMUS is one signed instrument per market. Selling q UP at b is the same as buying q DOWN at 1 − b: the same payoffs, the same symmetric fee θ·p(1−p), and the venue nets the pair to cash.
   - Prior reports found this equivalence too: escape hatch §2 (maximum payoff difference 0 over 1,376 states) and the unified evaluation §5.
3. **How sales were evaluated here.** "Sell the excess" and "buy the opposite when that is better than selling" are one action, a hedge of the excess:
   - a **taker** hedge is a market sale (P1, P2);
   - a **maker** hedge at the short side's touch is a resting sale (P3).
4. **Building a bot SELL would add no economic action.**
   - The only difference is bookkeeping: a sale would not use side-cap room.
   - The side cap binds in about 3% of sized fills (audit v2).
   - A bot SELL would also be a new permission. It is **not proposed.**

## 2. Method (as pre-registered)

**Population.**
- The 97 current-build windows with fills, 2026-12-04 1405z to 2026-12-05 1655z.
- The identity replay reproduces the committed baseline exactly. Over all 97 windows:

  | Settled | Matched | Residual | Pairs above $1 |
  |---|---|---|---|
  | −$0.1580 | +$0.9413 | −$1.0993 | −$0.3114 |

- **Per day at 288 windows:** −0.47 / +2.79 / −3.26.

**Simulator** (`scripts/l5_btc5m_eval/whole_position/wpm_sim.py`).
- Each window is replayed STEP by STEP (about 5.5 s) from the logged book (top of book with displayed sizes) and our logged fills.
- A policy adds at most one overlay order, or one taker fill, per decision step. Decision steps are armed, two-sided, t < 270 s, and after the first fill.

**Fill model.**
- **Maker overlay fills (conservative):** a later STEP's side ask strictly below our price, meaning the level was traded through.
- **Optimistic sensitivity:** ask ≤ our price, with the queue ignored.
- **Taker fills:**
  - price: ask + 1 tick;
  - size: ≤ 0.75 × displayed size, ≤ $0.10;
  - fee: 0.11·p(1−p)·q, the executor floor;
  - fee sensitivities: 0.0695, and 0, which is what the venue actually charged on our tiny takers;
  - pessimistic latency: max(ask now, ask at the next step) + 1 tick.
- **Cancel latency:** measured live at 0.171 s median, 0.302 s p99, over 185 acknowledged cancels (`cancel_latency.txt`). An order replaced at step k+1 can still fill through the k+1 snapshot, and not after.

**What is not observable, and how it is bounded.** Once the overlay changes the position, how the live controller would have reacted cannot be observed. Three bounds are reported:

| Bound | Rule | Role |
|---|---|---|
| **COUPLED** | Logged completions shrink to the counterfactual deficit, net of the overlay's working quantity on that side. Logged extensions are kept. | Primary |
| **ADDITIVE** | Every logged fill is kept. | Robustness |
| **FREEZE** | Nothing logged after the first overlay fill. | Volume lower bound |

Further limits:
- Queue position and fills without a visible trade-through are not observable. The snapshot book has no trade tape.
- That is why the optimistic model and a LIVE-VALUE bound are reported for maker legs (§4, P3).

**Statistics.**
- $/day is the per-window mean × 288.
- 95% CIs come from a window-clustered bootstrap (5,000 draws) on paired per-window differences.
- Halves: H1 is the first 48 windows, H2 the last 49.
- Controls (200 seeds each):
  - **random-timing:** the same hedge count, quantities and action form, at random eligible steps;
  - **equal-volume random drop**, for P4.

## 3. Results (COUPLED, conservative fills, fee 0.11; Δ vs the logged baseline, $/day at 288 windows)

| Policy (existing engine) | Δ residual | Δ matched | Δ net settled | Δ net H1 / H2 | Δ pairs above $1 | Δ fees | Contracts / matched (vs base) | Overlay fills | vs random timing | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| **P1** Escape hatch (registered 12-04): first mark ≤ −$0.01, max-worst taker hedge, once | **+1.06** [+0.39, +1.80] | −1.35 [−1.84, −0.90] | **−0.29** [−0.89, +0.27] | −0.16 / −0.43 | −1.22 | +0.14 | 103% / 106% | 42 (2.98 ct) | control −0.04; beats 2% | **FAIL** (2, 3, 4, 6) |
| P1, fresh 12-05 windows only (n = 48) | +0.15 [−0.18, +0.57] | −0.59 [−1.07, −0.15] | −0.43 [−0.97, +0.02] | | −0.58 | +0.16 | 100% / 101% | 22 | | FAIL |
| **P2** Payoff engine `buy_plan` taker hedge every step (risk 0.25, hedge_max_cost 0.05) | **+2.01** [+1.11, +2.93] | −3.40 [−4.13, −2.68] | **−1.40** [−2.40, −0.35] | −1.70 / −1.10 | −1.51 | +1.02 | 106% / 114% | 336 (14.81 ct) | control −1.27; beats 22% | **FAIL** (2, 3, 4, 6) |
| **P3** Evaluator `best` / `best_guarantee` maker hedge every step (risk tiebreak, tol 0; hold/cancel/replace) | +0.80 [−0.10, +1.74] | −3.06 [−3.90, −2.26] | **−2.25** [−3.24, −1.31] | −1.68 / −2.81 | −1.50 | 0 | 101% / 103% | 365 (13.03 ct) | control −1.11; beats 0% | **FAIL** (1–4, 6) |
| **P4** Payoff engine sizing of accumulation (edge 0, risk 0.25) | +2.66 [+1.88, +3.42] | −2.21 [−3.04, −1.42] | +0.45 [−0.36, +1.21] | −0.13 / +1.02 | +0.53 | 0 | **44% / 47%** | — | ties its control (50%) | **FAIL** (2–5) |
| *Oracle: best single taker hedge per window, in hindsight (bound, not a policy)* | +3.07 | −0.46 | +2.61 [+2.13, +3.11] | +2.77 / +2.46 | +0.04 | +0.24 | 107% / 116% | 78 | | reference |

**Pass-rule checks** (numbers as in the preregistration):
1. Δresidual ≥ +0.50/day with CI > 0.
2. Δmatched CI low > −0.50.
3. Net > 0 in both halves.
4. Net ≥ the 90th percentile of the random controls.
5. Volume ≥ 80%.
6. Under ADDITIVE: net > 0 and Δresidual > 0.

**Capital.** Baseline filled capital is $17.85 over 97 windows ($0.184/window).
- P1–P3 raise it by 6–15%, because hedges use cash.
- P4 lowers it to $8.37 (47%), which is trading less.

**Sensitivities.** None of them changes a verdict.

| Policy | Fee 0.0695 | Fee 0 | Pessimistic latency | ADDITIVE | FREEZE |
|---|---|---|---|---|---|
| P1 | −0.24 | −0.16 | −0.41 | −0.33 | −0.51 |
| P2 | −1.19 | −0.52 | −2.62 | −2.67 | −0.36 (48% volume) |
| P3 | | | | −3.13 | −1.05 (63% volume) |
| P4 | | | | +0.14 (75% volume) | |

- **P3, optimistic fills:** −2.31.
- **P3, LIVE-VALUE bound:** the overlay maker legs revalued at the live-measured settled value of our touch completions, −3.8 c/ct [−11.1, +3.9]. That gives **−0.48** central, with bounds −3.31 / +2.50.
- **The engine's own default refuses taker hedges.** Under the engine default `hedge_max_cost` = 0.02, P2 produces 1,891 `hedge_too_expensive` against 3 hedges (`p2_default_hedge_cost.txt`). A taker hedge's measured cost (half-spread, plus a tick, plus fee) exceeds the engine's own hedge budget.

## 4. Why each fails (mechanism, COUPLED)

**P1 / P2: taker hedges ≡ market sales of the excess.**
- **Expected cost, model-free from the logged book.** The hedge legs are worth −0.27/day (P1) and −1.72/day (P2) at the step mid. That is spread plus tick plus fee.
- **What they actually settled:** −0.33 and −2.11/day.
- **Side effect on later fills:** the hedges displace later logged completions that would have come cheaper, adding +0.04 and +0.71/day.
- **Net effect:** the residual becomes pairs above $1 (−1.22 and −1.51/day), so the matched column absorbs more than the residual gains.
- **Timing:**
  - P1's trigger (mark ≤ −0.01) is worse than hedging the same quantity at random times: −0.29 against −0.04, beating 2% of controls.
  - The 12-04 in-sample realized gain (+0.122 over 19 windows, P = 0.12) does **not** replicate: on the fresh 12-05 windows the result is −0.43/day.
  - Hedging after deterioration locks in losses on positions that then recover about as often as their mid says.

**P3: maker hedges at the touch ≡ resting sales.**
- A maker hedge fills when the short side is being sold down, that is, when the excess side is recovering. This is the adverse selection already measured on touch completions.
- The hedge legs settle at −3.24/day (−8.4 c/ct under the snapshot fill model).
- Revalued at the live-measured −3.8 c/ct, the policy is still −0.48/day.
- Only the +3.9 c/ct upper bound of that CI makes it positive. The pre-registered rule does not let a bound rescue a FAIL, and its timing still beats 0% of random-timing controls under the same fill model.
- **Order management** (hold, cancel, replenish) ran as designed: 1,431 placements, 1,012 replaces, 6 cancels and 365 fills.

**P4: adaptive sizing.**
- At the measured zero fill-time edge, the payoff objective J = q·e + risk·min(outcomes) has slope −risk·p for any buy beyond balance. So for every risk > 0 it sizes **every** post-opening extension to 0 (13.26 of 13.26 candidate contracts).
- It is therefore identical to a static ban on extensions. Its equal-volume random control is the rule itself (200/200 ties).
- The +0.45/day point estimate (H1 −0.13) comes with 44% of volume and 47% of matched contracts. This is the "trading less" result of the prior lock-preserve and stop-at-lock studies, reached through the engine.

**Oracle.**
- A hindsight-perfect single hedge per window would add +2.61/day. That is about the size of the residual, and it is the bound on what perfect foresight about the winner is worth.
- Every real-time policy above captures none of it. This is consistent with the established finding that the residual mirrors zero edge at fill time: its sign is not knowable when the hedge decision is made.

## 5. What this adds to prior work, and what remains

**New in this study:**
1. The first complete-trajectory test of dynamic whole-position management with the **existing** engines. It covers taker and maker hedges, re-decided every step with cancel and replace, measured cancel latency, partial-fill bounds, and three divergence bounds.
2. The out-of-sample result of the 12-04 escape-hatch pre-registration: **FAIL** on fresh windows.
3. The finding that the payoff engine's adaptive sizing at the measured zero edge collapses to a static ban (P4 ≡ its control).

**Not repeated:** the extend cutoff, depth cap, adverse-move cancel, post-only hold-off, momentum gate, queue position, lock-preserve variants and profit-funded accumulation. The no-avg-down live A/B (22:00–00:00Z) was not touched or prejudged.

**What would change the verdict.** A positive measured fill-time input on BTC5m, such as a reward, a rebate or a fair value better than the mid. With one, the same engines (`buy_plan` with e > 0, `evaluate` with a measured edge table) would size accumulation and hedges differently, and this simulator can re-run them unchanged.

At zero edge, whole-position management can only trade expected value for variance. This study measures that trade as net-negative, before any fee, for every engine-native form.

## 6. Files

| File | What it holds |
|---|---|
| `reports/l5_btc5m_whole_position_dynamic_preregistration_20261205.md` | Pre-registration (`6f86111a6`) |
| `scripts/l5_btc5m_eval/whole_position/wpm_sim.py` | Simulator, policies, controls, oracle |
| `scripts/l5_btc5m_eval/whole_position/cancel_lat.py` | Live cancel→ack latency |
| `scripts/l5_btc5m_eval/whole_position/p2_default_hedge_cost.py` | P2 under the engine default hedge cost |
| `reports/evidence/whole_position_dynamic_20261205/wpm_sim_output.txt` | Full output |
| `reports/evidence/whole_position_dynamic_20261205/wpm_results.json` | Per-policy rows |
| `reports/evidence/whole_position_dynamic_20261205/cancel_latency.txt` | Cancel latency |
| `reports/evidence/whole_position_dynamic_20261205/p2_default_hedge_cost.txt` | P2 under the default hedge cost |

**Reproduce:**
```
python3 -I scripts/l5_btc5m_eval/whole_position/wpm_sim.py --release /home/user/wt-navd --seeds 200 --boot 5000
```
It runs in about 40 s. Inputs are `reports/evidence/residual_paths_20261205/{fills131.pkl.gz, steps_131.csv.gz}`.
