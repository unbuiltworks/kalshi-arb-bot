# BTC5m profit A/B/C: REDUCED package (lower campaign loss budget). NOT APPROVED, NOT APPLIED

* **Release SHA:** `fcd52313046a13c622b013c69ce99b22c08851df`.
* **What stays the same as `PACKAGE_FULL.md`:** the A/B/C rotation, clip sizes, strategy variables (§3B–§3E there), exposure 2.00, daily 5.00, the gates, the deploy sequence and the boot config check.
* **The only change:** a lower campaign loss budget L, and the per-window limits that the generator forces to stay at or below L. Lowering a limit is a tightening. No limit is raised and no control is weakened.

## 1. The budget

From one fresh RECONCILED snapshot (the same figures as PACKAGE_FULL §1):

```
L  =  floor_to_cent( H  -  E  -  R  -  margin )
      H      = headroom.new_exposure_usd (already net of the unresolved reserve; do not subtract it twice)
      E      = open exposure outside this campaign (must be 0.00 by gate 2)
      R      = other lanes' reservations (must be 0.00)
      margin = 0.50  (the conservative overshoot: one unsettled prior window at the window-loss cap; see PREARM_VERIFICATION §4)
constraints:  0.15 <= L <= 2.00
```

Then L + 0.50 + E + R ≤ H. This is the same inequality as the full package, with L in place of 2.00, so the campaign stops before it can exceed verified headroom.

| L range | window loss w | unmatched | stop rule | effect on strategy |
|---|---|---|---|---|
| 0.50 ≤ L ≤ 2.00 | 0.50 | 0.40 | K=3 at 0.15 | none: the executor config is identical to the full package; only the halt binds earlier |
| 0.15 ≤ L < 0.50 | **L** (the generator refuses w > L) | min(0.40, L) | K=3 at 0.15 (≤ w) | per-window caps tighten for **all arms equally**. This is no longer the exact fcvab24 executor config; record it as such |
| L < 0.15 | n/a | n/a | n/a | **do not run.** Stop threshold 0.15 > w is refused, and the budget is below one stop-rule window |

The daily limit stays 5.00. The generator requires daily ≥ L + exposure, and 5.00 ≥ 2.00 + 2.00 holds for every L ≤ 2.00.

## 2. Exact generator command

```
python3 scripts/l5_btc5m_arming_package.py \
  --t0 <T0> --hard-expiry <T0 + 120 min> \
  --campaign-id btc5m-pabc24r-<YYYYMMDD>-<HHMM>z \
  --deployment <L5_DEPLOYMENT_ID> \
  --windows 24 --live-max-windows 24 \
  --maker-only --accumulation-all --dynamic-accum --hybrid C \
  --adaptive-completion ON --ac-budget-usd 0.05 \
  --exposure-usd 2.00 --daily-loss-usd 5.00 \
  --campaign-loss-usd <L> \
  --window-loss-usd <min(0.50, L)> \
  --unmatched-usd <min(0.40, L)> \
  --stop-consecutive-losses 3 --stop-loss-per-window-usd 0.15 \
  --day-realized-usd <publisher day_realized now> \
  --profit-abc
```

Dry runs on 2026-12-12 (placeholder T0 and deployment):

| L | w | unmatched | validation |
|---|---|---|---|
| 0.75 | 0.50 | 0.40 | ok, no failures |
| 0.30 | 0.30 | 0.30 | ok, no failures |
| 0.30 | 0.50 | 0.40 | **refused**: "window-loss-usd must be … at most 0.30" |

So the generator enforces window loss ≤ campaign loss.

* Variables: as PACKAGE_FULL §3, with the generated L, w and unmatched values.
* Fresh nonces come from this run.
* The campaign id carries an `r` so that a reduced campaign can never be mistaken for the full one.

## 3. Consistency with the controls (checked in code)

* **Campaign loss halt** (`campaign_loss_verdict`): room = L − gross losses, and the remaining room also caps the reservation. When the room reaches 0 the campaign latches `CAMPAIGN_LOSS_EXHAUSTED` (terminal: submit pause and exact-id cancel). A smaller L simply binds sooner.
* **Window loss:** the generator caps w ≤ min(L, 0.50), and the lane ceiling is set equal to the document's.
* **Stop rule:** the generator caps stop_usd ≤ w. K=3 is unchanged.
* **Headroom gate:** the code gate (H > 0) is necessary but not sufficient. The operator check L + margin + E + R ≤ H is what makes the reduced package safe, and it is recorded in the arming request.
* **Exposure 2.00 > L** is harmless: new exposure is capped by the halt room, not by the envelope alone.

## 4. Windows-to-stop and A/B/C balance

* The approved windows stay at 24, a multiple of 6. The campaign ends **earlier** only through the halt or the stop rule.
* At w = 0.50, the halt can bind after as few as ⌈L / 0.50⌉ losing windows: L = 0.75 gives at least 2 losing windows. The stop rule can bind after 3 consecutive windows each ≤ −0.15.

Arm counts after n windows (consecutive slots; the order of A/B/C depends on T0's slot mod 3):

| n | per arm (max−min) | min FCV x ABC cell | balanced? |
|---|---|---|---|
| 1–2 | 1 | 0 | no |
| 3 | 1/1/1 | 0 | arms yes, cells no |
| 4–5 | off by 1 | 0 | no |
| 6 | 2/2/2 | 1 | **yes (all 6 cells)** |
| 9 | 3/3/3 | 1 (max 2) | arms yes, cells no |
| 12 | 4/4/4 | 2 | **yes** |
| 18 | 6/6/6 | 3 | **yes** |
| 24 | 8/8/8 | 4 | **yes** |
| other n | arms off by exactly 1 | — | no |

* **Multiple of 3:** balances the three arms. **Multiple of 6:** also balances every FCV x ABC cell (slot mod 6 runs through all six pairs, by CRT).
* **An early stop is outcome-driven.** The window that triggers it belongs to some arm, so the stopping point is not chosen independently of results. The stop therefore cannot be "rounded" to a multiple of 3 or 6 without running more windows after a stop, and that is forbidden.

Pre-registered analysis for an early stop:

1. Primary: all completed windows, per-window means per arm, stratified by 6-slot block (block fixed effect).
2. Sensitivity: truncate to the last **complete 6-block** (balanced by construction) and report both. A difference between them is evidence of stopping-point influence, not of an arm effect.
3. Report the triggering window and its arm explicitly.

## 5. Boot check, nonces, relaunch

* Identical to PACKAGE_FULL §6. The EFFECTIVE_CONFIG `straddle_max_window_loss_usd` and `straddle_max_unmatched_usd` show the reduced w and unmatched when L < 0.50, and `L5_BTC5M_PLAN` shows 24 slugs.
* Fresh nonces for every package.
* **No automatic relaunch.** The chained handover stays OFF.
