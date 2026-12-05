# BTC5m lock-and-grow: evidence, controller change and 24-window A/B authorization package (2026-12-05)

**Status:** prepared, not deployed, not armed. Nothing on Railway was changed.

**Candidate:** `3e261e46e2806c2b688f108a8feff71d7b2f524e`.
- It is 7468d1866 (R1's deployed SHA) + 6743a6acf (lock-preserve) + two commits: the lock-and-grow threshold, the per-window A/B arm and the self-closing campaign check, then slug parsing without `re` to keep the execution module's pinned stdlib import surface.
- Every switch is **default OFF**.
- Patch: `reports/evidence/lockgrow_20261205/lockgrow_candidate_7468d1866..3e261e46e.patch`.

**Labels.**
- Replay numbers are counterfactual subset replays of venue-confirmed fills (drop or truncate only, never add). They are not P&L.
- "Guarantee" means the minimum settlement payoff of the held inventory while it is ≥ 0.

## Bottom line

1. **Of the guaranteed profit we built on the 93-window dataset, we gave back $0.348.**
   - First locks summed to $0.213; peaks reached $0.693; the guarantee left at the end was $0.345.
   - The same fills also created $0.580 of exposure below zero.
   - By mechanism, gross floor decreases while locked were:
     - dip allowance: $1.277 (85%);
     - other orders placed while locked: $0.181 (12%);
     - outstanding orders (resting from before the lock, cancel races, late fills): $0.051 (3%).
2. **Strict lock-preserve would have prevented $0.102 of that give-back, but forgone $0.230 of guarantee growth.**
   - Its end guarantee is lower ($0.217 vs $0.345).
   - Settled P&L on locked windows would have been better (+$0.237 vs +$0.175), with 37 → 0 losing locked windows.
   - Of that, 24 windows did better under the live rule by $0.490 and 45 did better under preserve by $0.552.
   - **It is lock-and-stop.** Strict growth after the first lock totals only +$0.004 across 74 locked windows.
3. **A balanced lock cannot grow with maker orders without putting the current guarantee at risk.** This is arithmetic, not a tuning problem.
   - Any buy of x at price k lowers the other outcome by k·x, and either resting order can fill alone.
   - Growth that keeps the guarantee comes only from slack. With asymmetric inventory, a buy on the lower-payoff side raises the minimum. The controller already sizes that, and keeps sizing it after the lock.
   - Historically, guarantee growth came from dips that went below zero and were then repaired at a higher floor ($2.10 of below-zero dip extension on the 93 windows).
4. **Lock-and-grow therefore means grow first, then protect.**
   - While the guarantee is below a threshold M, the live trajectory rule applies, so growth continues unchanged.
   - Once the guarantee reaches M, it becomes the floor for every new, resting and pending-cancel order, at every combination of partial fills.
   - The rule is stateless: once the guarantee can no longer fall, the current guarantee is the peak. It survives restarts.
   - **M = $0.01 is frozen.** It is the only threshold that ends with *more* guaranteed profit than the live rule ($0.530 vs $0.459 over 107 windows) and has a non-negative settled delta in all three chronological splits (+$0.003 / +$0.014 / +$0.001).
   - Settled differences are noise at this sample size. The A/B is exploratory, not proof.
5. **The administrative close needs no session**, and that is now a checked precondition: `self_closing()` in the campaign preflight. The R1 set passes it.
6. **The A/B protocol and evaluator are frozen in this commit.**
   - Evaluator: `scripts/l5_btc5m_eval/ab_lockgrow_eval.py`, sha256 `102c5c9c…1bfb3e`.
   - The pre-registered acceptance is mechanical (zero arm-B violations).
   - Dry-run on R1's live-rule windows: it correctly reports violations (FAIL 9) and recovery P&L reconciles to R1's +$0.0803.

## Items 1–3: give-back and what lock-preserve prevents

From `scripts/l5_btc5m_eval/giveback.py`; output in `reports/evidence/lockgrow_20261205/giveback.txt`.

| 93 windows (74 locked; 42 of those ended below zero) | $ |
|---|---|
| first-lock guarantee (sum) | 0.2126 |
| peak guarantee (sum) | 0.6932 |
| guarantee left at end (≥0 part) | 0.3448 |
| **guaranteed profit given back** | **0.3484** |
| exposure created below zero after a lock | 0.5795 |
| gross floor decrease while locked: dip allowance (`TRAJECTORY_ADD` placed while locked) | 1.2768 (85%) |
| … other orders placed while locked (`WIN_WIN`, `STRADDLE_RESTING`, `SIDE_CAP`) | 0.1812 (12%) |
| … outstanding orders (pre-lock resting, filled after cancel sent, late venue fill) | 0.0511 (3%) |
| strict lock-preserve: give-back prevented | 0.1016 |
| strict lock-preserve: guarantee growth forgone | 0.2298 |
| strict lock-preserve: settled, locked windows (live +0.1753) | +0.2366 |
| windows better under preserve / better under live (accumulation forgone) | 45 (+0.5515) / 24 (+0.4902) |

The 14 fresh R1 windows show the same shape:
- dip allowance 94% of floor decreases;
- give-back $0.065;
- preserve prevents $0.022 and forgoes $0.084 of growth.

## Items 4–7: what the controller does after win-win

- **It keeps evaluating every step (item 4).**
  - Below M, `trajectory_quantity` sizes growth exactly as live.
  - Above M, `trajectory_quantity` and `payoff_quantity` still run every step; they size only legs whose every fill vertex keeps the guarantee.
  - Test: `test_floor_safe_growth_on_the_lower_payoff_side_is_still_sized`.
- **Every combination of outstanding and partial fills is checked (item 5).**
  - `_lock_protect` enumerates all 2ⁿ fill states of resting orders and pending cancels, plus each new order. Outcomes are linear in each fill fraction, so the minimum over any partial fill lies at a vertex.
  - Above `WW_MAX_RESTING` (8) it fails closed: every resting order is cancelled.
  - New randomized property test: 40 seeds × (all vertices + 200 random interior partial fills). Whatever `_lock_protect` keeps never takes the worst outcome below the floor.
  - A cancel already sent that could still break the floor cannot be un-sent. It is reported (`pending_risk`) and counted as leakage; live, that was 4 of 309 fills.
- **Dynamic sizing and growth (item 6).** From a balanced lock, no maker size grows the position without exposing the current guarantee. Replays of every "protect a fraction" ratchet (ρ·peak, first + β·growth) collapse to lock-and-stop for that reason.

  | rule (107 windows) | settled Δ vs live | losing windows | guarantee kept at end | capital |
  |---|---|---|---|---|
  | live | 0 | 59 | 0.459 | 22.00 |
  | strict preserve (M = 0) | +0.065 | 15 | 0.269 | 10.30 |
  | M = 0.003 | +0.103 | 29 | 0.388 | 14.46 |
  | M = 0.005 | +0.037 | 40 | 0.452 | 16.88 |
  | **M = 0.01 (frozen)** | **+0.018** | **52** | **0.530** | **19.84** |
  | M = 0.015 | +0.001 | 57 | 0.504 | 21.00 |

  Thresholds trade loss frequency against guarantee kept. Every settled Δ is |t| < 1; no threshold beats a same-size random-drop placebo consistently (`growthreshold.txt`).

  M = 0.01 was chosen by the pre-stated objective: grow, then never give back an earned guarantee. That means the largest end guarantee with no split negative, not the best settled P&L. M = 0.003 has the best settled replay and fewer losing windows but keeps less guarantee; it is a reasonable second experiment, not this one.
- **Asymmetric inventory (item 7).** Nothing forces balance.
  - The executor is buy-only.
  - A locked asymmetric inventory keeps its surplus. Only legs that keep the minimum ≥ the floor are sized.
  - The `WIN_WIN` path converts slack into guarantee only when a maker bid on the lower side actually fills, at a price the controller judged.

## Item 8: recovery stays a separate capability

- Recovery acts only when the worst outcome is below zero, so it never touches a locked window.
- It runs identically in both arms (R1 settings).
- The evaluator reports recovery legs' settled P&L separately (`recovery_pnl`). In R1 that was +$0.0803 = $0.0630 (A windows) + $0.0173 (B windows).
- **R1's +$0.080 is not evidence of edge.** Each leg was EV ≈ 0 at the mid, and 8/8 winning legs had probability ≈ 0.3.

## Item 9: frozen 24-window alternating A/B

| | |
|---|---|
| design | 24 consecutive BTC5m windows. Arm by window: 5-minute index since 00:00Z, odd = **B** (lock-and-grow), even = **A** (live rule). That gives 12/12 interleaved, so time-of-day and BTC regime are balanced. |
| assignment | Pure function of the market slug (`lock_grow_arm`), decided before any market data, unaffected by restarts. An unparseable slug falls back to A. Every STEP logs `lock_grow {mode, arm, on, min_usd, dip_usd}`. |
| only difference between arms | `straddle_trajectory_lock_preserve` (on in B). Threshold M = $0.01 in both (inert in A). |
| identical limits | Exactly R1's campaign set: clip, side $0.30, aggregate $0.55, unmatched $0.10, window loss $0.20, campaign loss halt $0.60, completion and trajectory pair cost 0.96, dip $0.02, taker completion ≤ $0.10 with margin 0.01, recovery MAKER with pair-cap exemption for recovery only. No capital or limit change. |
| recorders | The lane's own STEP / SESSION_REPORT / settlement logs plus `l5-btc5m-public-recorder` (running; BTC5m quotes every ~2 s), both unchanged. Optional, needs authorization: pin `pmus-ws-evidence-recorder` to `cpc-btc-updown-5m-` for the campaign (authenticated depth and trade tape; it currently follows BTC15m). |
| per-window attribution | `ab_lockgrow_eval.py` reports, per window: arm; first, peak and end guarantee; give-back after reaching M; violations; leakage; settled P&L; recovery P&L; matched; residual; capital. Inputs: the dataset rebuilt by `scripts/l5_btc5m_opening_dataset.py` and the lane STEP logs. |
| **pre-registered acceptance** | **Arm B violations == 0.** A violation is a fill that lowered a guarantee ≥ M from an order *placed while* the guarantee was ≥ M. Leakage (cancel race, pre-threshold resting order, late venue fill) is reported separately and does not fail. |
| exploratory only (n = 12 + 12) | Settled P&L per arm, losing windows, end guarantee, give-back, reached-M count, matched / residual, capital, never-locked count, recovery. No profitability claim, and no threshold tuning on this sample. |
| stop conditions | R1's O1–O5 unchanged. O6, violations in B, is a mechanical acceptance check. The controller enforces it by construction and the tests cover it. Safety does not depend on anyone watching: every R1 limit still binds every window. |
| next decision | Pass → propose a longer A/B or a B-only stage. Fail → disarm stays, root-cause the violation. Profitability is judged only on a larger sample. |

## Item 10: the close no longer depends on a Claude session

What happened in R1:
1. At **04:30Z** the lane's own `L5_BTC5M_NOT_AFTER` returned it to MONITOR (`CAMPAIGN_ENDED`, `can_submit:false`).
2. Every authorizing document expired by itself (envelope 04:31, allowance 04:31, approval 04:35).
3. The watchdog kept sweeping (0 open orders).

Nothing could trade before the late variable cleanup at 12:35Z.

The new piece turns that from habit into a precondition:
- `l5_btc5m_campaign_preflight.self_closing(variables)` returns **BLOCKED** for any campaign set in which an authorizing document has no expiry, an unreadable one, or one later than NOT_AFTER + 15 min, or in which a listed window ends after NOT_AFTER.
- The loss-halt limit is deliberately excluded: it can only remove permission.
- The proposed A/B set must pass it before it is applied.
- The close-time variable reset (pause, shadow, clearing flags) is then hygiene with no safety role; whoever does it next, whenever, the lane was already closed.
- The independent watchdog (`l5-halt-watchdog`) remains the actor for any unmanaged resting order.
- This adds no new service.

## Deployment SHA, configuration, regression

- **SHA:** `3e261e46e2806c2b688f108a8feff71d7b2f524e`. Parent chain: 6743a6acf → 7468d1866 (deployed in R1).
- **Changed files vs 7468d1866:**
  - `src/l5_btc5m_controller.py` (Params fields, `trajectory_floor`);
  - `src/l5_btc5m_execution.py` (env readers, `lock_grow_arm`, per-window override, `lock_grow` report);
  - `src/l5_btc5m_campaign_preflight.py` (`self_closing`);
  - tests: `test_l5_btc5m_trajectory_lock_preserve.py`, `test_l5_btc5m_lock_and_grow.py`, `test_l5_btc5m_self_closing_campaign.py`.
- **Configuration (A/B campaign):** R1's campaign set with new times, plus:
  - `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=ALTERNATE`
  - `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD=0.01`
  - close set: R1's close set, plus clearing these two.
- **Regression on 3e261e46e:** `pytest tests/ -k "btc5m or preflight or watchdog"` gives **3304 passed, 0 failed** (154 s).
  - That includes 73 lock-and-grow tests, 5 self-closing tests and 13 lock-preserve tests.
  - The one failure on 57f737d1b was the execution module's stdlib import contract (`import re`). 3e261e46e fixes it by parsing slugs with plain string checks.
  - Earlier runs: 2489/2489 BTC5m on 6743a6acf.
- **Campaign set:** `python3 scripts/l5_btc5m_eval/ab_campaign_set.py <start>Z` builds it from R1's applied set and checks it with `self_closing`. Example: `reports/evidence/lockgrow_20261205/ab_set_example_20261206-0230z.json`, verdict SELF_CLOSING, NOT_AFTER 04:30Z. `FILL_AT_ARM` markers (nonce, lifetime anchor, issue time) are filled at arming.

## Authorization request

Each item is separate; nothing proceeds without your explicit yes.
1. **Push** `3e261e46e` to the lane's source branch `claude/l5-btc5m-recovery-activation-checks-1796429500` (a fast-forward from 7468d1866), or to a new candidate branch you name. This session may push only to its own branch.
2. **Deploy disarmed** to `l5-btc5m-live`. Verify the effective config, that `lock_grow` is absent with the flag unset, and `can_submit:false`.
3. **Arm the 24-window A/B** at a start time you choose, with the configuration above. The set must pass `self_closing` first.
4. *(Optional)* Pin `pmus-ws-evidence-recorder` to BTC5m for the campaign window, then restore it.
