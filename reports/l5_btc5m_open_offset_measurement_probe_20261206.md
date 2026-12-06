# BTC5m opening-offset measurement probe: package (6 Dec 2026)

**BEHAVIOUR / MEASUREMENT PROBE — ENTRY EV UNPROVEN. NOT AUTHORIZED.**

**Status.** PREPARED ONLY. No Railway write, deploy, arming or order has been made. The live lane stays on `8f2cbe6f6`, DISARMED (deployment `8ebe8d42`).

**Arming is NOT proposed.** The owner made arming conditional on the simulator under-fill being fixed or bracketed (issue #251, 01:04:59Z). Item 1 is done as a **bracket**: the CAL, LOW, HIGH and PESSIMISTIC models (`reports/l5_btc5m_extension_reallocation_20261206.md`, section 1). Whether that is acceptable is the owner's call.

**Even after acceptance**, this probe is SEQUENTIAL. It runs **after** the sports edge-taker test, on a fresh account-room read, with its own separately approved exact SHA and window (section 8).

## 1. What it is

**The 12 windows are mechanical and fill calibration ONLY. They are not economic proof.** They measure, per order, what happens to an opening leg placed 2 ticks below the bid versus at the bid:
- submit, arrival, reject, fill, partial and cancel;
- time to the first fill and time to both sides held;
- full-sequence settlement, including windows with no fill.

These measurements calibrate the CLS deep-opening fill model, which is currently extrapolated: all 378 logged flat opening attempts were at the touch. They do not test whether the offset makes money. That needs about 2,800–5,000 windows per arm (section 6).

**The one behavioural difference.** Windows alternate by slug parity:
- **T (treatment, odd 5-minute windows):** while the window holds **no inventory on either side**, each opening leg rests **2 ticks below that side's own bid**. It is never above the bid, it is post-only, and it is sized from the same dollar clip.
- **C (control, even windows):** opening legs at the touch, exactly as deployed.

Once any inventory exists, both arms are identical: extensions, completions, recovery, the guards, the lock, caps and taker do not change.

## 2. Code

**Branch.** `l5-btc5m-opening-plan` (local, not pushed). The probe build is **`dd840d06cfc0f0905ad47f0bd245f4fa0aacf5f0`**.

**It is a fast-forward of release `8f2cbe6f6`, six commits:**

| Commit | Change | Default |
|---|---|---|
| `68d9da418` | Runner `L5_BTC5M_STEP_LOG_EVAL=YES` | off, report-only |
| `6cb21dc63` | Compact `action_eval` on the STEP line | off |
| `6c7157c0c` | Split action EV between completion and new exposure | evaluation only |
| `be0bab36b` | Regression cases for the split | tests only |
| `e1ec6426c` | **The option:** `L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS` (0..3) and `L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM` (`ALTERNATE`) | off |
| `dd840d06c` | Report `flat` in both arms from the decision's inventory snapshot | off |

**Evidence.** `reports/evidence/btc5m_open_offset_20261206/`:
- `l5-btc5m-opening-plan.bundle`: `8f2cbe6f6..l5-btc5m-opening-plan`. Verify with `git bundle verify`.
- `open_offset_full_stack_8f2cbe6f6..dd840d06c.patch`: all six commits.
- `open_offset_option_only_be0bab36b..dd840d06c.patch`: the option only. Four files, +540/−1: controller +49, executor +66/−1, runner +7, tests +419.

**Option semantics.**
- **Ticks.** Only "0".."3" (after stripping whitespace) are read. Unset, empty, unreadable or out of range is 0, which is byte-identical to `8f2cbe6f6`.
- **Arm.** `ARM=ALTERNATE`: an odd window index is T, an even one is C. An unparseable slug is C, with `why` SLUG_UNPARSEABLE.
- **Arm unset with ticks > 0.** Every window is T. **This probe sets ALTERNATE.**
- **Controller.** After the book rungs are computed, when both inventories are exactly 0, each rung becomes `min(rung, floor(own_bid − k·tick))`. A price below PRICE_MIN becomes None, meaning no leg, and a None rung stays None. Nothing else in `decide()` reads the option.
- **STEP report.** Only when configured, the executor adds `open_offset_arm` with these fields: `mode`, `arm`, `on`, `ticks`, `flat`, `ticks_applied` (the value actually applied by the decision). The runner STEP line carries it. Unset or invalid configuration leaves the STEP line unchanged.

## 3. Tests and parity

**New tests.** `tests/test_l5_btc5m_open_offset.py`: **54 tests, all pass.** They cover:
- env parsing and params coercion;
- arm alternation, including an unparseable slug;
- off and invalid settings are byte-identical;
- in-position decisions are identical for every k;
- flat legs sit at bid − k, never above the bid, post-only, at notional ≤ $0.05. Worked example: 0.48/0.50 gives UP 0.46 and DOWN 0.48;
- one-sided completion unchanged;
- a deep price below the minimum is withheld;
- a touch leg is requoted down;
- caps unchanged;
- executor: off, on, control arm and in position;
- runner STEP line unchanged when off or invalid.

**Full suite.** Run on `dd840d06c`: 27 failed, 24,707 passed, 28 skipped, 1 xfailed, 14 errors (992 s). The **27 failing IDs are identical** to the opening-plan base list. The 14 collection errors are pre-existing. See `full_suite_oplan_dd840d06c.txt` and `reports/evidence/btc5m_opening_plan_20261206/full_suites.txt`.

**Byte parity.** Full `decide()` output as canonical JSON, on 12,000 replayed plus 12,000 flattened states (`parity_compare_out.txt`):

| Comparison | Result |
|---|---|
| base R2 vs new R2 | IDENTICAL |
| base R2+guard+eval vs new R2+guard+eval | IDENTICAL |
| base vs new with ticks 0 | IDENTICAL |
| base vs new with ticks 7 (out of range) | IDENTICAL |

The new tree with ticks 0 equals release `8f2cbe6f6` R2 on 12,000 states.

**What k changes, against k = 0.**
- All **11,973 in-position states are identical** for k = 1, 2 and 3.
- All 12,027 flat states change.
- At k = 2, 13,415 opening legs move exactly −2 ticks. 107 legs exist only with k and 115 only without, at price edges.
- No leg is above bid − k, none has post_only False, and none exceeds the clip notional.
- The guard and evaluator with k = 2 leave the 11,973 in-position states identical.

**CLS replay parity.** 21,875 controller decisions on logged books are digest-identical for unset, 0 and 7 (`cls_parity_out.txt`).

## 4. Arming set (template only; must be regenerated)

**Builder.** `scripts/l5_btc5m_eval/open_offset/oo_probe_set.py`. It must run **from a checkout of `dd840d06c`**; it imports the probe build's own parsers. Base: the frozen lock-and-grow set `ab_set_20261205-1500z.json`, as for the 2200z guard A/B.

**What the set contains:**

| Item | Value |
|---|---|
| Windows | 12 consecutive 5-minute windows, arms `CTCTCTCTCTCT` (6 T / 6 C) when the first window index is even. Template block: `2200z`–`2255z`, which must be re-issued for the approved window. |
| Treatment | `L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS=2`, `L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM=ALTERNATE`. These are the **only** added keys. |
| Loss | Every loss ceiling at **$0.15**: campaign halt, probe campaign `max_campaign_loss_usd`, allowance, approval and envelope daily loss. Per-window loss stays at $0.20. |
| Taker | Completion-only taker at max $0.10, unchanged. **No taker expansion.** |
| Capital | Exposure caps unchanged (aggregate $0.55; side $0.30; unmatched $0.10). Clip unchanged. **No capital increase.** |
| As 2200z | Lock-and-grow in every window (`LOCK_PRESERVE=YES`); recovery MAKER; late favorite OFF; cutoff and depth cap unset; ACTION_EVAL unset. |
| **Declared deviation from 2200z** | The no-averaging-down guard is **NOT set**. Its ALTERNATE arm has the same parity as this probe's arm, so keeping it would alias the two treatments. |

**Template.** `oo_set_template_NONCES_REDACTED.json`: nonces stripped, must be regenerated. Its local checks are in `oo_set_checks.json`, and all hold:
- envelope, campaign approval and probe-every-window are true;
- halt and allowance room are 0.15 at the first and last window;
- open_offset_ticks 2, 6 T / 6 C;
- guard off in every window, lock on in every window;
- SELF_CLOSING;
- the close set clears every added key.

**Clip and budget identity.**
- `clip_usd` is identical in both arms. Leg qty = clip ÷ price, floored, so every leg's notional is ≤ the clip in both arms.
- A deeper T leg buys slightly more shares for at most the same dollars.
- Budget is neutral: CLS capital per window is 97–99% of C's across fill models.
- Every downstream setting is identical.

## 5. Pre-registered measurement (fixed before any arming)

**Tool.** `scripts/l5_btc5m_eval/open_offset/measure.py`. It is read-only and offline, and runs on the lane's log dumps:

```
python3 -I measure.py <dumps> --first <first window> --last <last window> --ticks 2 [--cash-confirmed] --orders-csv orders.csv --json measure.json
```

**Log pulls required for every window:** `L5_BTC5M_STEP`, `L5_BTC5M_SESSION_REPORT` (per-order venue states) and the settlement lines.

**Per order.** Every order the lane placed in a probe window is recorded. An opening order is one placed on a STEP whose `open_offset_arm.flat` is true. Fields:
- arm, side, price, depth below the own bid at decision, qty;
- **SUBMIT** (window start + STEP t);
- **ARRIVAL** (venue createTime and insertTime, with latency from submit);
- **REJECT** (post-only rejection);
- **FILL / PARTIAL** (venue filled qty against qty);
- **CANCEL** (venue CANCELED, with lastTransactTime);
- time to the first fill.

**Per window**, every window in the block, including no-fill windows:
- time to the first opening fill, and to both sides held;
- opening outcome NONE, ONE or BOTH;
- matched and residual qty at the end;
- capital;
- settlement P&L, labelled SETTLED. It becomes REALIZED only once the close reconciliation confirms cash (`--cash-confirmed`). A window with no fill counts as 0.

**Per arm.**
- **M1.** Opening fill rate per arrived order, with a Wilson 95% CI, and per submitted order. Reject rate.
- **M2.** Completion, given an opening fill.
- **M3.** Net per window and per $, labelled. **Reported, not tested.**
- **M4.** Depth histogram, median time to first fill, one-sided vs both-sided.

**CLS prediction, for comparison** (`estimate_out.txt`, k = 2, all 122 windows):

| Model | Fill rate per opening leg, C → T |
|---|---|
| ORIGINAL | 0.450 → 0.531 |
| POSCAL | 0.474 → 0.540 |
| PESSIMISTIC | 0.431 → 0.506 |

**Expected behaviour change.**
- Opening legs sent per window: 2.99 → 2.64.
- Mean opening fill price: 0.484 → 0.463.
- Both-sided openings: 0.36 → 0.42.
- Capital per window: 98%.

## 6. Decision rule (pre-registered)

**F1, fidelity (`measure.py`).** It requires all of the following:
- every STEP in the block carries the arm block;
- every logged arm equals the slug arm;
- every order has a SESSION_REPORT entry.

**F1 FAIL** means the block is not usable for calibration. Report it and fix the instrumentation. Draw no inference.

**Safety, any arm.** Any of the following means **stop**: apply the close set and report.
- A T opening leg above bid − 2, or not post-only.
- `ticks_applied` ≠ 0 on an in-position STEP.
- Any C-window `ticks_applied` ≠ 0.
- A lock breach.
- A `CONTROLLER_ERROR`.
- Halt reached.
- Any order the controller would not have produced.

**F2, deep-opening fill model.** A one-sided binomial test of the T-arm fill count per arrived opening order against 0.50. The CLS predicts 0.51–0.54.
- **p < 0.05 means DEEP_OPENING_FILL_MODEL_FALSIFIED.** The k = 2 replay estimate (+0.0008 to +0.0011 per window) is **withdrawn**, and no further offset probe follows without a new hypothesis.
- **Otherwise CONSISTENT_NOT_PROVEN.** The fill model stands and nothing economic is claimed. Any next step is an owner decision on a powered design:
  - about 612 opening legs per arm for the fill rate;
  - about 2,800–5,000 windows per arm for net per window.

**Calibration use.** M1 and M4 by arm feed the CLS opening hazards as calibration, labelled as such.

**What 12 windows can resolve.** About 16 opening legs per arm. The observed fill-rate difference has a 90% range of about [−0.23, +0.38] around a true +0.07 to +0.08. The sign of the net difference is correct only 52–54% of the time. **No economic conclusion may be drawn from M3.**

## 7. Owner-approved steps (none taken; each needs its own explicit approval)

**A. Disarmed deploy of `dd840d06c`.** This needs separate owner approval of this exact SHA.
1. Pre-deploy account heartbeat. Required:
   - `operator_halt` false, latch CLEAR;
   - `live_orders` 0;
   - exposure $0;
   - unresolved accounting and unresolved cost basis 0;
   - equity-baseline refusal none.
2. Fast-forward push of `dd840d06c` to the lane's release branch, as for `8f2cbe6f6`: no force, and the remote tip must equal `8f2cbe6f6` first. The commits come from the bundle. **No variable changes.**
3. Verify within 10 minutes, as in `reports/evidence/release_8f2cbe6f6_20261205/deploy_verification_20261205T2111Z.md`:
   - SUCCESS and the commitHash;
   - no import errors;
   - `L5_BTC5M_RESIDENT_DISARMED` (`can_submit` false);
   - settlement recovery clean;
   - watchdog `open_orders` 0 and registries OK;
   - heartbeat identical on every safety field;
   - the two OPEN_OFFSET variables absent from the service.
4. **Rollback** on any failure: redeploy deployment **`8ebe8d42`** (SHA **`8f2cbe6f6`**), then verify disarmed and 0 open orders.

**B. Arming (only after the owner accepts the item-1 bracket, the edge-taker test has finished, and a separate approval names the exact window).**
1. Take a fresh heartbeat with the same requirements as A1. Compute `L = min($0.15, room − $0.02)`. **If L < $0.15, do not arm; report instead.** Never loosen.
2. Read the lane's own combined lifetime figure. This is the allowance anchor.
3. On the `dd840d06c` checkout, run `oo_probe_set.py <first window> <anchor> --loss 0.15 --out set.json`. Every local check listed in section 4 must hold, and the first window index must be even, giving `CTCT…`.
4. Apply the set in one `set-variables` call to `l5-btc5m-live` only.
5. Check the first STEPs:
   - the first C window shows `open_offset_arm.arm` C and `ticks_applied` 0;
   - the first T window, on flat STEPs, shows `ticks_applied` 2 and legs at bid − 2;
   - `L5_BTC5M_EFFECTIVE_CONFIG` shows taker_completion true, with side, unmatched and pair cost unchanged;
   - no `BLOCKED` or `ARMING_REFUSED` line other than the expected Stage 1 `ALLOWANCE_SPENT`.

   Any difference means apply the close set at once.

**C. Monitor.**
- Live: `scripts/l5_btc5m_eval/live/campaign_monitor.py --arms lockgrow --lock-grow YES --no-eval`. Its arm labels A/B are by parity (B = odd = T) and are informational only, because `--arms navd` would apply guard checks to a guard-off probe.
- `measure.py` for the arm truth, fidelity and per-order states.
- **Midpoint check after 6 windows:** F1 so far, the safety items in section 6, halt room as expected.

**D. Stop and close.**
- **Stop** at the end of the 12th window, or earlier on any safety item or halt. Apply the close set: it sets every added key to `""`, including both OPEN_OFFSET keys.
- Then verify `RESIDENT_DISARMED` and 0 open orders. **There is no automatic relaunch.**
- **Close:** settlement recovery, close reconciliation against venue rows, cash confirmation, `measure.py --cash-confirmed`, and a report by arm. Labels: SETTLED, then REALIZED only once cash is confirmed.

**E. Code rollback after the probe** (if the owner wants the release back). Redeploy `8ebe8d42` / `8f2cbe6f6`. With the OPEN_OFFSET variables unset, `dd840d06c` already behaves byte-identically.

## 8. Risk coordination (replaces the earlier concurrent option)

- **SEQUENTIAL only.** The sports edge-taker test runs first; it has the highest priority. BTC5m runs only after the edge-taker has closed and settled.
- Each test is on a **fresh account-room read**, with a separately approved exact SHA and window.
- The last recorded room is R = $0.3891 (00:01:58Z, `reports/l5_btc5m_navd_ab_campaign_close_20261206.md`). It is stale for this purpose: the edge-taker's result will change it.
- The earlier concurrent option ($0.04 edge-taker / 0.21) is **dropped**.
- No live permission is requested. No baseline reset. No capital increase. No limit is loosened.

**Expected loss.** Recent 24-window campaigns lost $0.1105 (1500z) and $0.0680 (2200z guard A/B). The CLS puts the current controller at −$0.0015 to −$0.0045 per window, which is about −$0.02 to −$0.05 for 12 windows. This is not a forecast. The $0.15 halt is the bound.

## 9. What this cannot show

- Profit, EV, or whether the offset improves net. The 12 windows are mechanical and fill calibration only.
- Fills at depth in other regimes or market states.
- Anything about extensions or completions, which are unchanged by design.
