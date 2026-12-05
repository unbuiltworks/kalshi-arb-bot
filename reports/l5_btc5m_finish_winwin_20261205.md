# BTC5m win-win: finishing the existing strategy (2026-12-05)

**Scope.** This report covers the four objectives: more frequent win-win, profitable accumulation after win-win, preservation of guaranteed profit, and smaller residual losses. Every finding is tied to a controller code path in the live SHA 7468d1866 (worktree candidate 6743a6acf).

**Data.**
- 107 live windows, all venue-confirmed fills.
- Three chronological splits:
  - EARLY (33): before 2026-12-04 1405z.
  - OOS (60): 2026-12-04 1405z to 2026-12-05 0315z, including the first 10 R1 windows.
  - FRESH (14): R1 0320z–0425z. These windows were never used in any earlier evaluation.

**Replay rules (unchanged).** Fills are subset-only: they may be dropped or truncated, but never invented. Taker fills count only at the displayed ask +1 tick, with depth and the full fee. Every rule is compared with a same-size random-drop placebo, which separates "better decisions" from "trading less".

**Labels.**
- "Settled" means lane `settlement_pnl`, venue-recomputed. In R1 it is also realized and cash-confirmed.
- Replay numbers are counterfactual and are **not** P&L.

Scripts are in `scripts/l5_btc5m_eval/`. Outputs are in `reports/evidence/finish_20261205/`.

## Bottom line

1. **Win-win is already reached in most windows: 88/106 windows with fills, and 66/74 in the current build.** The problem is not reaching win-win but keeping it.
   - 49 locked windows ended negative: −$0.265 settled, after a combined peak floor of +$0.285.
   - In R1, 22 of 24 windows locked and **13 of those 22 ended below zero**.
2. **Lost locks come from a deliberate controller allowance, not from execution leakage.**
   - Of the 309 fills that lowered a locked floor, 257 ($1.72 of $1.98 gross floor reduction) were `TRAJECTORY_ADD` orders placed *while locked*. `trajectory_floor` allows each leg to take the worst outcome to *lock − $0.02*.
   - Stale orders, cancel races and late fills together were 8 fills ($0.051, 2.6%). `_lock_protect` works.
3. **After a lock, further accumulation currently has no measurable value.**
   - Stopping at the first lock changes settled P&L by +$0.065 over 107 windows (t ≈ 0.5).
   - A same-size random drop does exactly as well.
   - Continuing to trade uses 2.4× the capital and turns most locks into small losses.
4. **The settled loss comes from residual inventory, and the residual is systematically the losing side.**
   - Matched pairs earned **+$1.013**; residual cost **−$1.203** (106 windows).
   - The residual contracts' purchase prices imply 1.86 winning contracts, but only 0.66 won (z = −3.2), with the same sign in every split.
   - The market mid at 240 s is calibrated for those contracts (0.087 vs 0.106 win rate). So we buy a falling side that keeps falling. A fair-value input would not fix this; not buying it, or not dipping for it, would.
5. **Never-locked windows in the current build had no executable fix.** 8 of 74 lost −$0.188. In every one, the opening leg filled on a move that never reversed, and no executable completion under about 1.00 ever appeared.
   - Taker completion could not have helped.
   - Wider openings do not help either: a static straddle loses at every width from 0.99 to 0.89.
6. **The smallest correction with live-relevant support is the existing default-off lock-preserve switch** (6743a6acf, 13 tests).
   - **R1 replay:** −$0.054 → +$0.024; losing windows 15 → 2; loss sum −$0.170 → −$0.041; capital $4.75 → $1.96.
   - It is "trading less" in the strict sense, because it equals the placebo.
   - What it removes is an activity with no measured value, roughly 2.4× capital and nearly all of the lock destruction. That is exactly objective 3.
   - **Recommended next bounded live validation: R2 = R1 configuration + lock-preserve, one variable changed.**

## R1 review: what worked, what failed, what is unfinished

| | Evidence |
|---|---|
| **Worked** | **Mechanics, safety and accounting:** 24/24 windows were armed with 0 reconciliation downtime. O1–O5 had 0 violations. Settlement matched in 24/24 windows and to the cent in cash. |
| | **Recovery:** it was always on the lower-payoff side and post-only with d_worst > 0, and filled 8 of 10. |
| | **Win-win was reached in 22 of 24 windows.** |
| **Failed** | **13 of 22 locks ended negative.** In R1 alone, 78 `TRAJECTORY_ADD` fills placed while locked accounted for $0.547 of gross floor reduction, and 10 `WIN_WIN` fills for $0.044. |
| | **Settled −$0.054** is the same "matched earns, residual loses" pattern as before. |
| | **Recovery's +$0.080 was directional luck.** It is EV ≈ 0 at the mid; 8/8 winning legs had probability ≈ 0.3. |
| **Unfinished** | **Profitable accumulation after a lock (objective 2).** |
| | **Never-locked opening legs (objective 1/4).** |
| | **The operator close was applied 8 h late** after a worker restart. The lane had already self-disarmed at the end of the campaign, and `can_submit` was false throughout. That self-disarm is the protection that worked; the operator step is not a controller issue. |

## Issue table (behavior → impact → smallest correction → validation)

| # | Obj | Exact controller behavior | Financial impact (107 windows unless stated) | Smallest useful correction | Validation |
|---|---|---|---|---|---|
| I1 | 3 | **The trajectory dip allowance.** `trajectory_floor` (src/l5_btc5m_controller.py ~L1568) returns `w − straddle_trajectory_dip_usd` (0.02) from any lock w ≥ 0. `_lock_protect` then holds resting and new orders only to that lower floor, so `trajectory_quantity` places one-sided `TRAJECTORY_ADD` legs that spend the lock. | 257/309 lock-lowering fills; $1.72 gross floor reduction. 49 locked windows ended negative (−$0.265). R1: 13/22 locks lost; −$0.054 live vs +$0.024 lock-preserve replay. | **Existing** `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES` (6743a6acf): once locked (w ≥ 0 with inventory), the trajectory floor is w itself. No new code. | **Replay:** keep@0 on EARLY/OOS/FRESH gives −0.013 / +0.074 / +0.004, with loss sums −0.287 / −0.236 / 0.000 vs base −0.466 / −0.515 / −0.066 and about half the capital. **Live:** R2 (below). Pass if no fill from an order *placed while locked* lowers a floor. |
| I2 | 3 | **Execution leakage at lock time:** fills on orders already cancelled (4), a pre-lock order still resting (1), late venue fills after the last step (3). | 8 fills, $0.051 (2.6%). | None. `_lock_protect` is already doing its job. Add an R2 stop condition (O6) so a regression is caught. | Count per window in R2 logs. Expect ≤ 3% of locked windows. |
| I3 | 2 | **Post-lock accumulation.** From a *balanced* lock, any single maker leg lowers one outcome, so the only accumulation path is a dip. Repair rate falls from 0.80 (dip <60 s) to about 0.5 after 180 s. | EV ≈ 0: stop-at-first-lock delta +$0.065 (t ≈ 0.5), equal to placebo. 2.4× capital. | **None supported yet.** Every timing or side rule tested is noise or fails a split: late-lock T=60 is −$0.004 on FRESH (placebo +$0.038); zero-floor@T fails; blocking underdog extensions after 60 s pools to +$0.087 (t = 0.39, P(≤0) = 0.31). The next candidate for objective 2 is a **cushion-funded add** (dip ≤ current lock), which needs locks larger than one minimum leg. That needs R2 data on lock sizes first. | R2 measures the lock-size distribution and how much accumulation the switch forgoes. Do not tune on replay. |
| I4 | 1, 4 | **Opening single-leg adverse fill.** `STRADDLE_RESTING` joins both bids at a combined 0.99. One side fills on a move that never reverses. | Current build: 8/74 windows, −$0.188. 11/18 never-locked windows had a single fill. 0 of the 8 current-build windows ever had an executable completion ≤ 0.96. | **None supported.** Taker completion has nothing to take. Wider openings do not help (static straddle at 0.99 → 0.89: −$0.097 → −$0.091 per contract, t ≈ −3). PRE features were rejected earlier. This is the cost of the opening. | Track the never-locked rate and loss in R2. Revisit only with a new ex-ante signal. |
| I5 | 4 | **Residual on the falling side.** Passive bids fill as a side falls, and the controller (mostly `TRAJECTORY_ADD` at 60–180 s) keeps buying it. | Residual −$1.203 vs matched +$1.013. Of the LIFO residual (−$0.739), $0.529 came from `TRAJECTORY_ADD`. In locked-then-lost windows the residual was −$0.686. | I1 removes the locked-then-lost part. The never-locked part is I4. Recovery (R1) reduces variance, not mean: keep it constant for comparability. | R2 residual per window vs R1 (−$0.0124/window residual in the 14 FRESH R1 windows). |
| I6 | 1 | **Repeat same-side `STRADDLE_RESTING` extension** after the first fill. | 62 fills, 30 s mark-out −$0.084 per contract. EARLY only. | **Already fixed** in the current lineage: 0 occurrences in OOS and FRESH. | n/a |

Rejected again, now including FRESH data:
- fair-value guard and cut (the market is calibrated at fill time; the loss is drift);
- extra taker completion;
- opening width;
- late-lock T=60;
- side and time extension filters.

Each either failed a split or failed its placebo.

## Next bounded live-validation candidate: R2 (not authorized; nothing has been changed)

**What changes:** one variable.
- **Code:** 6743a6acf = 7468d1866 + opt-in lock-preserve. The diff contains only the `Params` field, the env reader and the `trajectory_floor` branch, plus 13 tests. The rest of the BTC5m suite is unchanged. The patch is in `reports/evidence/btc5m_lock_preserve.patch` and was verified identical to the worktree commit.
- **Config:** the R1 campaign set unchanged, plus `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES`.
  - Same clip, caps, 24 windows, and $0.60 campaign loss halt.
  - Same maker recovery with the pair-cap exemption for recovery only.
  - Same close set at the end, with the new flag cleared too.

**Needs explicit authorization:**
1. **Push 6743a6acf to a deployable branch.** The lane source branch is `claude/l5-btc5m-recovery-activation-checks-1796429500`, where this would be a fast-forward, or use a new candidate branch. This session may push only to its own branch.
2. **Deploy disarmed and verify** that the effective config shows `straddle_trajectory_lock_preserve: true`.
3. **Arm a 24-window campaign window you choose.**

**Pre-registered pass/fail.** Mechanical criteria decide the result; P&L sign does not. With 24 windows, the P&L noise σ is about $0.10.

| Check | Criterion |
|---|---|
| O1–O5 | Same as R1: 0 violations. |
| **O6 (new hard stop)** | Any fill from an order *placed while the position was locked* that lowers the floor means disarm. That would be a bug. |
| Lock retention | Locked windows ending negative ≤ the number with cancel-race or late fills. R1 had 13/22. |
| Capital | Filled notional per window well below R1's $0.198 (replay ≈ $0.08). |
| Report | Never-locked count and loss; lock size distribution; residual per window; matched per window; realized cash-confirmed P&L vs R1 and vs replay (+$0.024 on R1 windows). |

**What R2 cannot show:** whether post-lock accumulation can be made profitable (I3). That is the next step after R2, using R2's lock-size data.

## Reproduce

Point both environment variables at the dataset rebuilt with `scripts/l5_btc5m_opening_dataset.py`. It is included here as `reports/evidence/finish_20261205/windows_107.csv.gz`; the step file is rebuilt by the dataset script. Then run:

```
export L5_OPENING_STUDY_DIR=<dataset>/ L5_EVAL_SCRATCH=<dir with logs/ and r1_logfiles.txt>/
python3 scripts/l5_btc5m_eval/{mech,classes,residual,residual2,legs,floorpolicy,extrule,neverlocked,openwidth,r1_lockpreserve}.py
```
