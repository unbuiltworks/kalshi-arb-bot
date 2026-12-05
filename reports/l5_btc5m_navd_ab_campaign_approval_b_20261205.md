# BTC5m guard-only A/B campaign: Approval B (5 Dec 2026)

**Status: PREPARED, NOT ARMED.** The lane runs 8f2cbe6f6 disarmed (deployment `830a2248`, verified 21:11Z; `reports/evidence/release_8f2cbe6f6_20261205/deploy_verification_20261205T2111Z.md`). No variable has been changed.

## 1. What runs

| Item | Value |
|---|---|
| Campaign | `btc5m-navd-ab-20261205-2200z`: 24 windows, `cpc-btc-updown-5m-2026-12-05-2200z` … `-2355z`. NOT_AFTER `2026-12-06T00:00:00Z`. If approval arrives too late to arm at least 10 minutes before 22:00Z, the block shifts to the first 5-minute boundary at least 15 minutes after approval. The builder takes the start as an argument; nothing else changes. |
| Code | `8f2cbe6f6cdef6fc638e4ee043033ca6aa872499`, already deployed. No redeploy of code. |
| Arms | `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL=0`, `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM=ALTERNATE`. Odd 5-minute windows are **G** (guard on); even windows are **C** (guard off). For 2200z–2355z that is `CGCG…CG`: 12 G and 12 C. **The guard is the only behavioural difference between the arms.** |
| Held constant in both arms | R2 with lock-and-grow in every window (`..._TRAJECTORY_LOCK_PRESERVE=YES`, lock min $0.01, dip $0.02); completion pair cost 0.96; side $0.30; unmatched $0.10; window loss $0.20; recovery MAKER; taker completion YES at max $0.10 (fee floor 0.11, margin 0.01, slippage 1 tick, all unchanged); `L5_LATE_FAVORITE=OFF`; exposure caps unchanged (aggregate $0.55). |
| Not active | `L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S` and `L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS` are **unset**. |
| Evaluator | `L5_BTC5M_ACTION_EVAL=SHADOW`, recommended, in both arms. It records decisions only. On 12,000 states it changed no order, and p99 latency was ≤ 9.5 ms against steps about 5 s apart. It can be omitted with no other change. |

## 2. Loss bound: fits the actual remaining equity-baseline room, no reset

- **Equity-baseline room is $0.4571.** Baseline $293.675, equity $293.5321, max $0.60. This reading was taken after the deploy, at 21:10:00Z. The baseline is not reset.
- **Every loss ceiling in the set is tightened from $0.60 to $0.40:**
  - campaign loss halt `max_loss_usd`;
  - probe campaign `max_campaign_loss_usd`;
  - ceiling allowance `allowance_usd`;
  - campaign approval `max_daily_loss_usd`;
  - envelope `max_daily_loss_usd`.

  Exposure caps are not changed. Per-window loss stays at $0.20.
- **The $0.40 is a hard bound, not a settled-only one.** The executor caps each reservation at the halt's room minus the worst case of every window still awaiting settlement (`pending_worst_case_usd`). Open exposure therefore counts against the $0.40 before it settles.
- **The account's own equity-baseline gate stays in force independently** and refuses at its own room ($0.457 now).
- **At arming the ceiling is re-derived:** `L = min($0.40, room_at_arm − $0.02)`, rounded down to the cent.
  - If `L` is below $0.20 (one window's maximum loss), do **not** arm. Report instead.

## 3. Arming procedure (only after Approval B)

1. Refresh the account heartbeat. Required:
   - `operator_halt` false, latch CLEAR;
   - `live_orders` 0;
   - exposure $0;
   - unresolved accounting and unresolved cost basis both 0;
   - equity-baseline refusal none.

   Compute `L` and record the room.
2. Read the lane's own combined lifetime figure. This is the allowance anchor, the same as for the 1500z A/B.
3. Build the set on a checkout of 8f2cbe6f6:
   `python3 scripts/l5_btc5m_eval/navd_ab_set.py <first window> <anchor> --loss <L> --eval --out <set.json>`

   Every local check must hold:
   - envelope, campaign approval and probe-every-window are `true`;
   - halt and allowance room equal `L` at the first and last window;
   - guard_tol `0`;
   - cutoff and depth cap `null`;
   - lock-and-grow on in every window;
   - 12 G / 12 C;
   - `SELF_CLOSING`;
   - the close set clears every added key.

   The template is `reports/evidence/navd_ab_20261205/navd_set_2200z_template.json`, with nonces stripped. Its checks are in `checks_2200z_eval.json` and `checks_2200z_noeval.json`.
4. Apply the set in one `set-variables` call to `l5-btc5m-live` only, then check the first STEPs.

   **Corrected 21:25Z.** On 8f2cbe6f6 the runner's STEP log does not carry `no_avg_down_arm`, `lock_grow` or `action_eval`: the executor puts them at the top level of its report, and the runner logs only `sizing` (`sizing_eval`). See `src/l5_btc5m_runner.py` around lines 2926–2985 and `src/l5_btc5m_execution.py` at 4186–4190 and 4255–4280. The 1500z A/B had the same limitation. The checks that can actually be made are:
   - **Arm:** from slug parity (odd window index is G). The first **G** window's STEPs carry `sizing.no_avg_down`, with `tol` "0" and `on` true. The first **C** window's STEPs do not.
   - **Lock-and-grow, guard settings and evaluator flag:** from the applied variable set, which is built and checked by `navd_ab_set.py` and applied verbatim. The service's variable names must include exactly the added keys.
   - **Cutoff and depth cap:** STEP `sizing` has no `late_extend_cutoff` and no `completion_depth_cap` key.
   - **Gates:** `L5_BTC5M_EFFECTIVE_CONFIG` shows `taker_completion` true and the side, unmatched and pair-cost values unchanged. There is no `BLOCKED` or `ARMING_REFUSED` line other than the expected Stage 1 `ALLOWANCE_SPENT`.
   - **Watchdog:** registry OK.

   If any of these differ, apply the close set at once.

   **Evaluator.** Its output is computed in the executor but never written to any log on this release. Setting `L5_BTC5M_ACTION_EVAL=SHADOW` therefore records nothing; it only adds about 2 ms per step and never changes orders (§1). Observation is done offline instead: `scripts/l5_btc5m_eval/live/campaign_monitor.py` recomputes the evaluator's recommendation from each logged STEP state with the same `src/l5_action_value.py`, labelled MODELED/REPLAYED. **Recommendation: leave the variable unset for this campaign.** The guard stays the only behavioural difference either way. Logging `action_eval` from the runner is a code change for a later release.
5. **Midpoint check after 12 windows:**
   - 0 lock breaches;
   - no `CONTROLLER_ERROR`;
   - G-window averaging-down ≤ 0.01 contracts (H3);
   - recovery orders untouched by the guard;
   - halt room as expected.
6. **Stop.** At the end of 2355z, or earlier on any halt, safety failure or H3 failure, apply the close set. That is `ab_close_set.json` plus `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL`, `..._NO_AVG_DOWN_ARM` and `L5_BTC5M_ACTION_EVAL` set to `""`. Then verify `RESIDENT_DISARMED` and 0 open orders. **There is no automatic relaunch.**
7. **Close:**
   - settlement recovery;
   - close reconciliation against venue rows;
   - cash confirmation;
   - the frozen `scripts/l5_btc5m_eval/residual_paths/navd_ab_eval.py`;
   - a report by arm.

   P&L labels: settled → realized only once cash is confirmed.

## 4. What this campaign can and cannot show

- **It can show:**
  - H3 implementation fidelity in G windows;
  - safety O1–O6;
  - 0 lock breaches;
  - completions unaffected;
  - the halt not reached;
  - evaluator neutrality on live data.
- **It cannot show profit.** Twelve windows per arm is far below the pre-registered 48 per arm needed before a harm look, and the 1,100 needed for the final look.
- **Expected loss.** The 1500z A/B lost −$0.1105 (realized, cash-confirmed) over 24 windows. That is the honest expectation for this campaign, and is not a forecast.

## 5. Declared deviations from the frozen pre-registration

The file `reports/l5_btc5m_no_avg_down_preregistration_20261205.md` is not edited.

1. The code is 8f2cbe6f6, not abbac799c. abbac799c has the in-flight cancel bug fixed in dc7173e1b. The guard's decisions match 084fbd031 in all 12,000 states.
2. The evaluator does not record anything live on this release, so it is left unset (§3 step 4). Its recommendations are recomputed offline from logged STEP states and labelled MODELED.
3. The campaign loss halt is **$0.40**, not $0.60. The owner directed this on 5 Dec so the campaign fits the remaining equity-baseline room. This only tightens. The pre-registered harm stop (cumulative G − C < −$0.30 at ≥ 48 windows per arm) and the decision rules are unchanged.

## 6. Owner approval line

> **Approval B.** I approve one 24-window guard-only A/B campaign on `l5-btc5m-live` (code 8f2cbe6f6, already deployed), windows `2200z`–`2355z` on 2026-12-05 (or the first 5-minute boundary at least 15 minutes after this approval, for 24 windows), as specified in §1–§3:
> - guard tol 0 and ALTERNATE as the only difference between arms;
> - lock-and-grow YES in both arms;
> - evaluator variable unset; its recommendations recomputed offline (§3 step 4);
> - cutoff and depth cap unset;
> - every loss ceiling at `min($0.40, account room − $0.02)`, with no arming below $0.20;
> - no baseline reset;
> - hard stop and disarm after the 24th window;
> - no automatic relaunch.

## 7. Final arming authorization: exact times and refreshed preflight (21:18Z)

**Production at 21:16Z.**
- Deployment `830a2248` is SUCCESS on SHA `8f2cbe6f6cdef6fc638e4ee043033ca6aa872499`, which is also the `release/l5-btc5m-recovery-rc5` tip.
- The lane reports `RESIDENT_DISARMED` with `can_submit` false, ENVELOPE_EXPIRED, not latched.
- Watchdog (21:15:44Z, 21:16:05Z): cancel enabled, `open_orders` 0, 3/3 registries OK.
- Account heartbeat (21:10:00Z):
  - `live_orders` 0; exposure $0 of $3.00;
  - unresolved accounting 0, unresolved cost basis 0;
  - equity-baseline room **$0.4571** (not reset);
  - portfolio drawdown room $6.12; daily realized room $49.84;
  - `operator_halt` false, latch CLEAR.

**Times (UTC).**

| | Primary | Fallback (if the arming approval arrives after 21:40Z and by 22:10Z) |
|---|---|---|
| Stage 1 arm (fail-closed anchor) | 21:40Z | 22:10Z |
| Stage 2 (exact anchor) and first-STEP check | by 21:50Z | by 22:20Z |
| First window | `cpc-btc-updown-5m-2026-12-05-2200z`, 22:00:00Z | `…-2230z`, 22:30:00Z |
| Last window | `…-2355z`, ends 00:00:00Z 6 Dec | `cpc-btc-updown-5m-2026-12-06-0025z`, ends 00:30:00Z |
| Hard expiry (NOT_AFTER, envelope, approval, probe, allowance) | **2026-12-06T00:00:00Z** | 2026-12-06T00:30:00Z |
| Loss-halt document expiry | 00:30:00Z | 01:00:00Z |

**Loss ceiling.** `L = min(0.40, 0.4571 − 0.02)` = **$0.40**. It is applied to the halt, the probe campaign, the allowance, the approval daily loss and the envelope daily loss. It is re-derived from a fresh heartbeat at Stage 1. If `L` falls below $0.20, I do not arm.

**Anchor (two-step, as verified twice before).** A low anchor would loosen the allowance (room = allowance − (anchor − lifetime)), so the anchor is set in two steps:
- **Stage 1** uses the account-only lifetime, −79.36700000. It can only fail closed, because the lane's additions are losses. The lane then logs `ALLOWANCE_SPENT` with its combined `lifetime_realized_usd`.
- **Stage 2** sets that exact figure. The expected value is about −90.4726: −79.367 − 3.04 − 8.0656. No window is open during either stage.

**Refreshed preflight** (`reports/evidence/navd_ab_20261205/preflight_2200z_refreshed.json`, run 21:17:18Z with the release's own parsers on a checkout of 8f2cbe6f6):
- **Gates:** envelope ok; campaign approval ok; probe ok in all 24 windows and refused after the last.
- **Room:** loss halt 0.40 at the first and last window; allowance room 0.40 at the first and last window, EXPIRED at NOT_AFTER.
- **Permissions:**
  - recovery MAKER;
  - recovery taker false;
  - taker completion only, at the existing max $0.10 and fee floor 0.11;
  - late favourite disabled.
- **New options:**
  - guard tol 0, arms `CGCG…CG` (12 G / 12 C);
  - lock-and-grow on in all 24 windows;
  - cutoff `null`, depth cap `null`;
  - evaluator: SHADOW passed the check, but it is left unset because this release does not log it (§3 step 4). The no-evaluator set passes identically: `checks_2200z_noeval.json`.
- **Expiry and close:** self-closing (SELF_CLOSING at the standard grace and at grace 0); the close set clears every added key.

**Exposure and inventory limits (unchanged):**
- side $0.30, unmatched $0.10, window loss $0.20;
- aggregate $0.55;
- account $3.00 and one concurrent market.

**Independent protections still in force:**
- the shared watchdog (cancels any order older than 300 s and reads this lane's registry);
- the account equity-baseline gate ($0.457);
- the daily $50 halt;
- the campaign halt counts unsettled windows at their worst case.

**Not included:** no additional capital, no baseline reset, no taker entries, no code change, and no automatic relaunch.

> **Final arming approval.** I approve arming `l5-btc5m-live` for the guard-only A/B campaign `btc5m-navd-ab-20261205-2200z`, 22:00:00Z–00:00:00Z on 2026-12-06 (24 windows; the fallback block 22:30:00Z–00:30:00Z if armed after 21:40Z), exactly as in §1–§3 and §7, with the evaluator variable unset, loss ceiling `L` ≤ $0.40, the two-step anchor, hard expiry at NOT_AFTER, and no automatic relaunch.
