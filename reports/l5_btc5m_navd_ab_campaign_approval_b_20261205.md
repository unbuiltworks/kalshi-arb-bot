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
4. Apply the set in one `set-variables` call to `l5-btc5m-live` only, then read the first STEP. It must show:
   - the arm block with `mode: ALTERNATE`, the expected arm, `tol 0`;
   - `lock_grow` `mode: YES`;
   - `action_eval` present (if SHADOW);
   - no `extend_cutoff` or `completion_depth` keys;
   - watchdog registry OK.

   If anything differs, apply the close set at once.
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
2. The evaluator records in both arms. It is order-neutral.
3. The campaign loss halt is **$0.40**, not $0.60. The owner directed this on 5 Dec so the campaign fits the remaining equity-baseline room. This only tightens. The pre-registered harm stop (cumulative G − C < −$0.30 at ≥ 48 windows per arm) and the decision rules are unchanged.

## 6. Owner approval line

> **Approval B.** I approve one 24-window guard-only A/B campaign on `l5-btc5m-live` (code 8f2cbe6f6, already deployed), windows `2200z`–`2355z` on 2026-12-05 (or the first 5-minute boundary at least 15 minutes after this approval, for 24 windows), as specified in §1–§3:
> - guard tol 0 and ALTERNATE as the only difference between arms;
> - lock-and-grow YES in both arms;
> - evaluator `SHADOW`;
> - cutoff and depth cap unset;
> - every loss ceiling at `min($0.40, account room − $0.02)`, with no arming below $0.20;
> - no baseline reset;
> - hard stop and disarm after the 24th window;
> - no automatic relaunch.
