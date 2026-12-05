# BTC5m lock-and-grow: evidence, controller change and 24-window A/B authorization package (2026-12-05)

**Status:** prepared, not pushed, not deployed, not armed. Nothing on Railway was changed (read-only log reads only).

## Release preparation, second pass (latest request)

### Push: verified, and stopped on the stated condition

- **Commit verified.** `3e261e46e2806c2b688f108a8feff71d7b2f524e` is a strict fast-forward of the lane's source branch.
  - The remote `release/l5-btc5m-recovery-rc5` is at `7468d1866` (R1's deployed SHA, deployment `a74d9a66`).
  - The candidate is 3 commits ahead: 6 files, +657 lines, every switch default OFF.
- **Deploy trigger verified.** `l5-btc5m-live` (service `09271601…`) tracks `release/l5-btc5m-recovery-rc5` with auto-deploy on push.
  - Its deploy history is a series of push-triggered builds.
  - Dockerfile `deploy/l5_btc5m_live/Dockerfile`, start `python3 -u -m src.l5_5m_fleet`, restart policy NEVER.
  - **A push therefore immediately builds and starts a new deployment of the money-capable lane.** *(Correction, 13:54Z: the authorized push did NOT auto-deploy. The deploy was made by re-attaching the branch. See `l5_btc5m_lockgrow_deploy_and_ab_authorization_20261205.md`.)*
- **Why it would come up disarmed.**
  - Its envelope is expired; the current log reads `L5_BTC5M_RESIDENT_DISARMED {can_submit:false, reason:ENVELOPE_EXPIRED, stored_state:MONITOR}`.
  - It would be constructed with no transport.
- **The condition still applies.** The authorization said: if pushing would trigger a money-capable production deployment, stop and request separate authorization. The deployment would be disarmed, but it is still a production deployment of the money-capable lane, so **the push was not made.**
- **The earlier text named the wrong branch.** It gave `claude/l5-btc5m-recovery-activation-checks-1796429500`; the lane's source branch is `release/l5-btc5m-recovery-rc5`.

### Metrics requested (REPLAY of the real fill tape; 107 settled windows; M = $0.01 frozen)

Script: `scripts/l5_btc5m_eval/lockgrow_metrics.py`. Output: `reports/evidence/lockgrow_20261205/lockgrow_metrics.txt`. Per window: `lockgrow_metrics_per_window.json.gz`.

**How to read the replay.**
- LIVE = every real fill. Its net reconciles exactly to the recorded settled P&L: −$0.1902 vs −$0.1902.
- LG = lock-and-grow subset replay. It can only drop or truncate real fills; it never adds fills, so the extra growth lock-and-grow allows is not modelled.
- Guarantee w = min(UP wins, DOWN wins), fees excluded.
- The arm is the candidate's slug parity. These windows were not run as an A/B; the arm split only shows how the same tape divides.

| | LIVE (all 107) | LG (all 107) | arm A windows (52), LIVE | arm B windows (55), LG |
|---|---|---|---|---|
| windows reaching **any positive floor** | 82.2% | 82.2% | 76.9% | 87.3% |
| windows reaching the **$0.01 protected floor** | 30.8% (33) | 30.8% | 30.8% | 30.9% |
| **profit lost before the threshold** (positive guarantee given back before first w ≥ M) | $0.930 | $0.930 (unchanged by design) | $0.445 | $0.485 |
| guarantee given back **after** reaching M | $1.050 | **$0.000** | $0.575 | **$0.000** |
| guarantee at first reaching M (sum over windows that reached it) | $0.470 | $0.470 | $0.242 | $0.227 |
| **retained** at the end (same windows) | $0.332 (71%) | **$0.470 (100%)** | $0.202 | $0.227 |
| peak after M (same windows) | $0.637 | $0.470 | $0.340 | $0.227 |
| **additional accumulation after M** | 5.39 contracts / $2.158 bought, net guarantee −$0.138 | 0 (subset replay cannot add) | 3.06 / $1.201 | 0 |
| losing windows / their settled loss | 59 / −$1.047 | 52 / −$1.010 | 25 / −$0.450 | 30 / −$0.574 |
| losing windows that had reached M | 7 / −$0.037 | **0** | 3 / −$0.014 | **0** |
| losing windows that reached a positive floor only below M | 37 / −$0.487 | 37 / −$0.487 | 14 / −$0.171 | 23 / −$0.316 |
| losing windows that never reached a positive floor | 15 / −$0.523 | 15 / −$0.523 | 8 / −$0.265 | 7 / −$0.258 |
| residual (unmatched contracts at the end) | 6.21 | 4.86 | 3.00 | 2.60 |
| recovery legs: fills / notional / settled P&L | 8 / $0.530 / +$0.0803 | same, kept unchanged | 4 / $0.257 / +$0.0630 | 4 / $0.273 / +$0.0173 |
| **capital** (notional bought) | $22.00 | $19.84 | $10.06 | $10.98 |
| **settled net P&L** (LG fees pro-rated to notional kept) | −$0.1902 | −$0.1723 | +$0.0104 | −$0.1533 |

**What the table says.**
- **Most give-back happens after M, not before.** Before the threshold, $0.930 is given back, untouched by the rule because growth below M is the live rule. After M, the live rule gives back $1.050 gross. On the windows that reached M it ends with 71% of the guarantee it had at M, even after buying $2.16 more.
- **Lock-and-grow keeps 100% of the guarantee at M,** and no window that reached M settles at a loss (7 → 0). It costs no capital: $19.84 vs $22.00.
- **The residual loss is outside the rule's reach.** 52 losing windows, $1.010, all from windows that never reached M: 37 reached a positive floor only below M, and 15 never reached one.
- **Recovery** is +$0.080 on 8 legs in R1, all in windows below zero, and is identical under both policies. It is not evidence of edge (see Item 8).
- **As the campaign would run it** (A windows LIVE, B windows LG): net −$0.1429, capital $21.04, 55 losing windows, vs −$0.1902 / $22.00 / 59 for all-live.
  - Every settled difference is noise at this n.
  - Arm B's windows are the harder half of this tape (−$0.20 LIVE vs +$0.01 for arm A), so an arm-level P&L comparison at n = 12 + 12 will be dominated by which windows land in which arm.
  - **The pre-registered acceptance is the floor check, not P&L.**

### Recovery cannot bypass the protected floor (verified on 3e261e46e)

- **New recovery orders need a trigger that cannot fire while locked.** A new order is placed only when `triggered`: held, t < stop, and the whole-position mark at mid ≤ −0.01.
  - The mark is mid·UPwins + (1−mid)·DOWNwins, which is ≥ w.
  - So with w ≥ 0 recovery can only cancel or drop places, never place.
  - The trigger is a fixed Param; no environment reader exists.
- **An existing recovery order is protected like any other order.** One still working when the window locks sits in `rest`. `_lock_protect` runs **before** `recovery_plan` in the step and certifies it at every fill state: under arm B it is cancelled if any fill could take the floor below w.
- **Tests on the exact candidate:** `candidate_tests/test_lockgrow_recovery_cannot_bypass.py`, **5 passed**.
  - 4000 random locked states with every resting, pending-cancel and want mix produce no recovery PLACE.
  - Control: the same generator does place recovery when w < 0.
  - The trigger is not an environment input.
  - A working recovery order is cancelled at the arm-B floor and kept at the live floor.
  - Recovery runs after `_lock_protect`.
- **Executor property test:** `candidate_tests/test_lockgrow_candidate_invariants.py`, **4 passed**. It runs the real executor with partial fills, cancel races and restarts over 40 windows per case.

  | arm | recovery | locked steps | certified breaches | windows reaching M | …still ≥ M at end |
  |---|---|---|---|---|---|
  | B | on | 1656 | 0 | 37 | 37 |
  | A | on | 1363 | 0 | 37 | 26 |
  | B | off | 1742 | 0 | 39 | 39 |
  | A | off | 1437 | 0 | 39 | 28 |

  Its synthetic windows never reached a recovery trigger (0 recovery orders sent), which is why the controller-boundary test above exists.
- **The one order path appended after `_lock_protect` is pinned off.** That path is the late favourite. Its deployed value is redacted and no lane log reports the switch, so the A/B set now **sets `L5_LATE_FAVORITE=OFF`** rather than assuming it. This removes a path and adds none; it never placed in R1 (0 log lines). The close set keeps it OFF.

### Money-capable permissions expire at the campaign end, not after it

- **R1's set left authority open briefly.** The envelope and ceiling allowance expired at NOT_AFTER + 1 min, and the owner approval at NOT_AFTER + 5 min.
- **The A/B set builder now sets `expires_utc = NOT_AFTER` on all four money-capable documents:** envelope, owner approval, ceiling allowance and probe campaign.
- **It verifies the result twice:**
  - `self_closing` passes at the standard grace;
  - `self_closing(grace_s=0)` passes too, so every document expires **at** NOT_AFTER.
- **Trading in the last window is unaffected.**
  - Every validator refuses at `now >= expires_utc`: envelope `ENVELOPE_EXPIRED`, allowance `EXPIRED`, approval `approval_expired` / `CAMPAIGN_EXPIRED`.
  - The approval's last window start (04:25) is before expiry, as its validator requires.
  - The probe campaign already required expiry = last window end.
  - The last window's final step is before 04:30:00.
- **Settlement after NOT_AFTER needs no authority.** `recover_settlements` is GET-only, and the resident monitor has no transport.
- **The loss halt keeps +30 min.** It can only stop trading, never permit it.
- **Administrative cleanup may happen later.** It has no safety role.

Example: `reports/evidence/lockgrow_20261205/ab_set_example_20261206-0230z.json` (builder output `ab_set_builder_output.txt`). Close set: `ab_close_set.json`, which is the R2 close set plus clearing `LOCK_MIN_USD` and `L5_LATE_FAVORITE=OFF`.

### Acceptance check: O6 with the lock-and-grow floor (supersedes the frozen evaluator's violation column)

- **Why replace it.** The frozen `ab_lockgrow_eval.py` defines a violation as "placed while ≥ M". That can fire on an intra-interval rise then fall, and it can miss an order placed before the threshold that a locked step left working.
- **The pre-campaign proposal.** `o6_check.py --floor lockgrow` is the pre-registered acceptance.
  - It takes the arm from the slug exactly as the candidate does.
  - It certifies tf = w when arm B and w ≥ 0.01, else w − 0.02.
  - Acceptance: **0 O6 violations in arm B**. Cancel-race, pending-cancel, pre-lock and unmanaged fills are reported as leakage.
  - The frozen evaluator is unchanged and still produces the per-window table.
- **Tests:** 14 pass (4 new).
- **Validation on R1, where every window ran the live rule:**
  - floor=live: 0 / 302 intervals;
  - floor=lockgrow: **8 violations in 6 arm-B windows**, exactly the live-rule give-back below M that arm B forbids;
  - floor=preserve: 79.

  So the check fires on what lock-and-grow must prevent and is clean on the rule that actually ran.
- **Mode on 3e261e46e logs.** They lack `unified_lock` / `cancel_fills`, so O6 runs in RECON mode (fees excluded) with the stale-decision fallback for races.

### Earliest feasible 24-window A/B

- **Sequence:** separate authorization → push (auto-deploys **disarmed**) → about 15 min of verification → apply the arm set (redeploy) → first window.
- **Earliest start:** T_auth + ~45 min, rounded up to a 5-minute boundary.
- **Arm balance:** 24 consecutive windows always split 12/12 by parity.
- **Build the set** at arm time with `python3 scripts/l5_btc5m_eval/ab_campaign_set.py <start>Z`; it must print SELF_CLOSING at grace 0.
- **Pre-arm checks:**
  1. effective config shows `lock_grow` absent with the flag unset;
  2. `can_submit:false` before arming;
  3. `L5_LATE_FAVORITE=OFF` is in the applied set;
  4. the watchdog is healthy with 0 open orders.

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
| **pre-registered acceptance** | **Arm B O6 violations == 0** under `o6_check.py --floor lockgrow` (see "Acceptance check" above; it supersedes the original "placed while ≥ M" definition). Leakage (cancel race, pending cancel, pre-lock, unmanaged) is reported separately and does not fail. |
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
  - `L5_LATE_FAVORITE=OFF` (pins the one path not floor-checked);
  - all four money-capable documents expire at NOT_AFTER;
  - close set: `reports/evidence/lockgrow_20261205/ab_close_set.json`.
- **Regression on 3e261e46e:** `pytest tests/ -k "btc5m or preflight or watchdog"` gives **3304 passed, 0 failed** (154 s).
  - That includes 73 lock-and-grow tests, 5 self-closing tests and 13 lock-preserve tests.
  - The one failure on 57f737d1b was the execution module's stdlib import contract (`import re`). 3e261e46e fixes it by parsing slugs with plain string checks.
  - Earlier runs: 2489/2489 BTC5m on 6743a6acf.
- **Campaign set:** `python3 scripts/l5_btc5m_eval/ab_campaign_set.py <start>Z` builds it from R1's applied set and checks it with `self_closing`. Example: `reports/evidence/lockgrow_20261205/ab_set_example_20261206-0230z.json`, verdict SELF_CLOSING, NOT_AFTER 04:30Z. `FILL_AT_ARM` markers (nonce, lifetime anchor, issue time) are filled at arming.

## Authorization request

Each item is separate; nothing proceeds without your explicit yes.
1. **Push and disarmed deploy, one authorization.** Push `3e261e46e2806c2b688f108a8feff71d7b2f524e` to `release/l5-btc5m-recovery-rc5` as a fast-forward from 7468d1866. This **auto-deploys** `l5-btc5m-live`. It comes up disarmed (`ENVELOPE_EXPIRED`, `can_submit:false`, no transport). Rollback is a redeploy of `a74d9a66` / 7468d1866.
2. **Verify** the deployment: effective config, `lock_grow` absent with the flag unset, `can_submit:false`, watchdog healthy. This is read-only.
3. **Arm the 24-window A/B** at a start time you choose, with the configuration above. The set must pass `self_closing` first.
4. *(Optional)* Pin `pmus-ws-evidence-recorder` to BTC5m for the campaign window, then restore it.
