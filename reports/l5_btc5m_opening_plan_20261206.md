# BTC5m smarter acquisition: evaluator correction, capital/return per dollar, and the joint opening-plan test (6 Dec 2026)

**Status.**
- Research and local branches only. No Railway write, deploy, arming or order. Nothing pushed except to `claude/l5-dynamic-inventory-payoff-bh8snk`.
- **Verdict: FAIL** against the pre-registration (`reports/l5_btc5m_opening_plan_preregistration_20261206.md`, pushed in `eb511d27a` before any alternative plan was simulated). Check 3 fails: the rule beats only 76% of equal-volume controls (bar 90%).
- **Nothing is integrated into the controller, and no live validation is proposed** (`reports/l5_btc5m_opening_plan_live_package_20261206.md` records why).
- The evaluator correction (`ee62b4f79` + tests `35e652c45`) is **verified correct** and cherry-picked onto a local branch from the evaluator-logging tip.

**Labels.** Decomposition figures are SETTLED leg sums of actual venue-confirmed fills (the two campaign totals are cash-confirmed). Every plan figure is a REPLAY counterfactual from the controller-in-the-loop simulator. None of it is realized P&L.

## 1. Evaluator correction (owner task 1)

**What changed.** Before the fix, `evaluate()` gave `completion_edge` to the whole maker buy whenever the side was light. That included any quantity that flipped into new exposure. The fix splits each candidate into `completed_qty = min(q, deficit)` and `excess = q − completed`. Each part is valued at its own edge, and continuation is credited only to the excess.

**Hand check** (`scripts/l5_btc5m_eval/opening_plan/hand_check_split.py`; output `evidence/.../hand_check_split_out.txt`). Model: P(fill) 0.5, completion edge +0.02, opening edge −0.03, continuation 0.4 × 0.05.

| State | Release 8f2cbe6f6 | Corrected | By hand |
|---|---|---|---|
| Deficit-only buy (DOWN 0.02 against an UP deficit of 0.05) | 0.0002 | 0.0002 | 0.0002 |
| **Buy overshooting the deficit (DOWN 0.08, deficit 0.05)** | **0.0008 (wrong)** | **0.00005** | 0.5·(0.05·0.02 − 0.03·0.03) = 0.00005 |
| Heavy-side buy (UP 0.05 while UP is heavy) | −0.00075 | −0.00075 | −0.00075 |
| No deficit, balanced book | −0.00075 | −0.00075 | −0.00075 |
| Flat, no inventory | −0.00075 | −0.00075 | −0.00075 |

Continuation is unchanged in every case and matches the hand value. **The correction is right**, and it changes only the overshooting case, as intended. Taker candidates are unaffected, as before: `completion_edge` applies to maker legs only.

**Tests.**
- Targeted tests on the dev branch: 19 passed (4 new + 15 existing `l5_action_value`). Base 8f2cbe6f6: 15 passed.
- Full suites: §6.
- **Cherry-pick.** New local branch `l5-btc5m-opening-plan` in `/home/user/wt-oplan`, from `6cb21dc63` (`l5-btc5m-next`, which stays untouched). It holds `6c7157c0c` (fix) and `be0bab36b` (tests). The targeted tests there (action value, split inventory, STEP-log eval) pass: 46.
- Bundle and patch: `reports/evidence/btc5m_opening_plan_20261206/l5-btc5m-opening-plan.{bundle,patch}`.

## 2. Where the dollars go: capital and return per dollar (primary metric)

`scripts/l5_btc5m_eval/net_per_dollar/decomp.py`. Data: 121 current-build windows with fills (97 from the 131-window study, from 12-04 1405z, plus the 24 guard A/B windows). 964 fills.

**Total: $21.08 deployed, settled −$0.2261, −1.07 c per $** (−$0.00187 per window).

| Role (fill split against the FIFO unmatched book) | $ deployed | Share | Settled per $ [95% CI, window-clustered] | Mid at fill per $ | Mid +60 s per $ |
|---|---|---|---|---|---|
| Opening leg | 5.41 | 25.7% | −4.7 c [−19.1, +10.0] | −0.2 c | +2.8 c [−3.4, +9.2] |
| Same-side extend | 5.46 | 25.9% | +6.7 c [−9.1, +22.5] | −0.1 c | +0.4 c |
| Completion, pair ≤ 0.96 | 4.74 | 22.5% | −1.4 c [−19.0, +15.0] | +0.9 c | +1.7 c |
| Completion above the cap | 3.52 | 16.7% | −9.7 c [−27.2, +6.2] | −0.4 c | **−7.8 c [−15.8, −0.6]** |
| Recovery / taker | 1.95 | 9.2% | +3.6 c [−15.1, +24.2] | −2.0 c | −2.7 c |

**By time, 180–240 s:** −16.4 c settled [−32.1, −1.8], −17.5 c at +60 s, on 5.4% of $.

**By price:**
- below 0.20: −21 c settled, −18.5 c at +60 s, on 2.8% of $;
- 0.80–1.00: +7.0 c [−0.3, +12.4] settled.

**Sequence lens** (each extending lot together with the completions it later received). This is the lens that values a decision, not a single leg.

| Sequence | Per $ (FIFO) | 95% CI | Per $ (LIFO) |
|---|---|---|---|
| **Opening sequences** | **+0.44 c** | [−3.6, +1.7] | +0.22 c |
| **Trajectory-extension sequences** | **−2.83 c** | [−5.4, −1.4] | −2.68 c |

The extension result is negative in both time halves and in NAVD24.

**Reading.**
- Fill-time edge is ≈ 0 in every role.
- Dollars earn least in late fills and in completions above the cap.
- The extension sequences are the robust loser.
- Opening sequences are the only class that is not negative.

This is why the opening plan was the place to look. Evidence: `reports/evidence/btc5m_net_per_dollar_20261206/`.

## 3. Joint opening-plan valuation (owner task 2)

**Data.**
- 122 windows (121 plus one no-fill window).
- 1,908 actual order attempts, 378 of them placed while flat, all at the touch.

**Simulator.** The release `decide()` is stepped on every logged STEP. The fill model is calibrated on those attempts:
- dead or post-only-rejected touch orders;
- queue hazards by distance from the touch;
- a **joint** opening-leg draw (none 0.437 / one 0.385 / both 0.178 when one side clears);
- measured cancel latency;
- completion-only taker at fee 0.11;
- rewards and rebates 0.

**Calibration of the live plan before any alternative was run:**

| | Actual | Simulated |
|---|---|---|
| Net per $ | −1.07 c | −1.03 c |
| Net per window | −0.00185 | −0.00156 |
| Both opening legs fill | 35.2% | 36.3% |

**Rule (fitted on the first 49 S97 windows only).** The state is the skew |UP mid − 0.5| at the first armed STEP. Per cell, the rule takes the plan with the highest joint EV (Σ P(outcome) × V(whole window | outcome)):

| Cell | Plan |
|---|---|
| S0 (balanced, < 0.10) | **BELOW2_X2**: both legs 2 ticks below the bid, clip $0.10 |
| S1 (0.10–0.25) | **HOLD**: every plan's EV was negative |
| S2 (≥ 0.25) | BELOW2 |

**Results, out of time (73 test windows: the S97 second half plus NAVD24):**

| | Rule | LIVE | Δ | Check |
|---|---|---|---|---|
| Net per window | **+0.00112** | −0.00175 | **+0.00287 [+0.00126, +0.00434]** | 1 ✓ |
| Net per $ | **+0.71 c** | −1.11 c | +1.82 c [+0.82, +2.78] | 2 ✓ (+0.67 c after the simulator's 0.04 c optimism; +0.00083/window after 0.00029) |
| Capital per window | 0.1573 | 0.1581 | 100% | not a shrink |
| Matched / residual per window | +0.0077 / −0.0065 | +0.0054 / −0.0072 | | |
| **Equal-volume control** (the rule's plan mix assigned to test windows at random, 200 draws) | beats **76.0%** | | | **3 ✗ (bar 90%)** |
| S97 second half / NAVD24 | Δ +0.00334 / +0.00191 | | | 4 ✓ |
| Pessimistic fills (unscaled hazards) | Δ +0.00254 [+0.00047, +0.00445]; the rule's own net −0.00175/window, −1.16 c/$ | | | 5 ✓ (Δ), but absolute EV < 0 |

**Pre-registered verdict: FAIL** (check 3).

**Why it fails.**
1. **The state does not carry the gain.**
   - Opening every test window with BELOW2_X2 regardless of state gives Δ +0.00290/window, the same as the rule.
   - Random assignment of the rule's plans does nearly as well, so the skew-conditioned choice adds nothing measurable.
   - What carries the modeled gain is **a deeper and larger opening** (pair ≈ 0.95, $0.10 clip).
   - That plan used **136%** of LIVE's capital. The rule only kept capital at 100% by holding the 20 S1 windows.
2. **The deeper plans are not identified by actual attempts.** All 378 flat attempts were at the touch. Fills of 2-ticks-below openings come from the queue/trade-through model, calibrated mostly on in-position orders. The joint-leg draw was measured on touch legs.
3. **Positive absolute EV depends on the fill model.**
   - Under the pessimistic hazards, the rule's net is −1.16 c/$.
   - BELOW2_X2 alone is −1.18 c/$.
   - LIVE is −2.93 c/$.
   - So every plan's "positive EV" depends on the optimistic, calibrated fill model. The owner's rule "do not promote a plan whose EV is negative" cannot be satisfied with confidence.

**Every fixed plan on TEST** (Δ net per window vs LIVE; net per $; capital vs LIVE):

| Plan | Calibrated model | Pessimistic model | Capital |
|---|---|---|---|
| X2 | −0.00094; −1.20 c | −0.00102 | 142% |
| BELOW1 | +0.00018; −1.00 c | +0.00044 | 100% |
| BELOW2 | +0.00103; −0.47 c | +0.00102 | 96% |
| BELOW2_X2 | +0.00290; +0.54 c | +0.00190 | 136% |
| HOLD | +0.00175; 0 | | 0 |

- **Larger clips alone lose.** X2 is worse than LIVE.
- **Deeper openings help in both fill models** and are capital-neutral (BELOW2).

## 4. Changed acquisition decisions (owner task 3, replay)

On the 73 test windows, the rule changed **every** opening decision:

| Rule decision | Windows |
|---|---|
| BELOW2_X2 (legs 2 ticks lower, clip doubled) | 49 |
| HOLD | 20 |
| BELOW2 | 4 |

- Example, S0 cell, training joint table:
  - LIVE: BOTH 0.38 × +0.0038, FAV_ONLY 0.33 × −0.0044, DOG_ONLY 0.27 × −0.0019 → EV −0.00051.
  - BELOW2_X2: BOTH 0.36 × +0.0111, FAV_ONLY 0.36 × −0.0040, DOG_ONLY 0.26 × +0.0014 → EV +0.00300.
- Full tables: `plans_out.txt`.

**Because the pre-registered bar failed, none of this is integrated.** Tasks 3–5 (controller option, regression/parity/safety, live package) were not carried out for a failing rule.

## 5. Next-best hypothesis (not run)

**"Deeper opening, budget-neutral".** Open with legs 2 ticks below each side's bid at the current clip (BELOW2: Δ +0.00103/window in both fill models, 96% capital), and reallocate the trajectory-extension budget (the −2.8 c/$ sequences of §2) to the opening. The opening-depth effect is consistent across both fill models; the reallocation leg is untested.

It was selected on these 122 windows, so it needs **new data**: deep opening fills have never been attempted while flat. The honest next test is a pre-registered forward study on windows not yet seen, with BELOW2 opening attempts recorded:
- shadow-logged decisions now;
- live attempts only under a separately authorized bounded probe.

Before any of that, the simulator's in-position under-fill should be fixed: 5.8 vs 7.9 fills per window.

## 6. Tests (`evidence/.../full_suites.txt`)

| Tree | Result |
|---|---|
| Release `8f2cbe6f6` | 28 failed, 24,621 passed, 14 errors |
| Dev `35e652c45` (fix + tests) | 27 failed, 24,626 passed, 14 errors |
| Local `l5-btc5m-opening-plan` `be0bab36b` | 27 failed, 24,653 passed, 14 errors |

- The failing IDs are **identical** across dev and the local branch.
- Base has the same 27 plus `test_the_real_btc15m_tape_refuses`. That test hit a JSONDecodeError on a shared tape file while the runs were concurrent, and it passes in isolation on both base and dev.
- **No new failure.** The 14 setup errors are pre-existing and the same in all three trees.

## 7. Files

| Path | What |
|---|---|
| `reports/l5_btc5m_opening_plan_preregistration_20261206.md` | Pre-registration (`eb511d27a`) |
| `scripts/l5_btc5m_eval/net_per_dollar/{data,decomp,sequence_lens}.py` | Decomposition |
| `scripts/l5_btc5m_eval/opening_plan/{ctl,cls,fillcal,open_joint,baseline_check,validate,plans,hand_check_split}.py` | Simulator, calibration, rule, hand check |
| `reports/evidence/btc5m_net_per_dollar_20261206/` | Decomposition outputs |
| `reports/evidence/btc5m_opening_plan_20261206/` | Calibration, joint table, plan results (`plans_out.txt`, `plans_rej0_out.txt`, JSON), hand check, suites, bundle and patch |
