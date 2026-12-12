# DRAFT: minimal live-validation package for the BTC5m profit lock (NOT APPROVED, NOT APPLIED)

**Status: DRAFT, not approved.** No nonce has been generated and no document has been produced or applied. No Railway variable has been read or set. This is a description for the owner to review. It is not an authorization. GitHub comments, scheduled messages and other sessions are not approval.

## Gates. All must hold before anything below is generated.

1. **Lifetime headroom must be positive.** It is currently **−9.18**. The pre-arm headroom gate (`L5_BTC5M_PREARM_HEADROOM_GATE`, default ON) refuses arming while headroom ≤ 0. Do not disable that gate.
2. **The account must be RECONCILED.** Durable reconciliation must show no UNCERTAIN orders and no foreign or unreconciled exposure. The previous campaign's settlement must be audited, and the watchdog must be live (deploy-sequencing runbook: watchdog first).
3. **The owner must approve, in their own words:** the exact commit SHA of `dev/l5-btc5m-profit-lock` to deploy, the exact 24 window starts (T0 and hard expiry), and the limits below.

## Proposed shape. Every value is subject to owner change.

* **Code:** the `dev/l5-btc5m-profit-lock` HEAD. It is the fcvab24 strategy config (bd3bfbe9) plus the safety-only commits plus the profit lock. The exact SHA goes in the approval request.
* **Scope:** one market at a time (BTC5m lane), **maker-only** (taker grant OFF, `--maker-only`), 24 consecutive windows, with no automatic repeat or relaunch after completion or a crash.
* **Limits:** the **existing caps, unchanged**: account_cap 2.00, max_exposure 2.00, clip 0.05, live_order_bound 2, max_completed_pair_cost 0.96, max_side 1.20, max_unmatched 0.40, max_window_loss 0.50, plus the campaign-loss halt. No cap or limit is raised.
* **Strategy flags:** as fcvab24 (`L5_BTC5M_WINWIN_FCV=ALTERNATE`, accumulation ALL, adaptive completion ON with budget 0.05, straddle repeat on, DYN_SIZE not present), plus:
  * `L5_BTC5M_PROFIT_LOCK=ON`
  * `L5_BTC5M_PROFIT_LOCK_PARAMS={"retain_frac": 1.0}`. This is one retain_frac. The offline arms did not separate 0.5/0.75/0.9/1.0, so the default (the strictest) is proposed. The owner may choose another value.
* **Generation (later, only after the gates hold):**
  ```
  python3 scripts/l5_btc5m_arming_package.py \
    --t0 <owner T0> --campaign-id btc5m-plock24-<date>-<hhmm>z \
    --windows 24 --maker-only --hard-expiry <owner end = T0 + 24x5 min> \
    --live-max-windows 24 \
    --campaign-loss-usd <fresh remaining loss room> \
    --day-realized-usd <publisher day_realized.utc_day_realized_usd> \
    --profit-lock-retain 1.0
  ```
  `--profit-lock-retain` emits `L5_BTC5M_PROFIT_LOCK=ON` and `L5_BTC5M_PROFIT_LOCK_PARAMS` in the `also` block. Without it, neither variable is emitted.
* **Measurement:**
  * Per window: settled net, split into matched and residual. Fees go in once. Rewards and rebates are separate and counted only when credited.
  * The `profit_lock` step trace (hw, floor before and after, refusals).
  * The maker/taker mix, cancels and refusals.
  * A settlement audit against the venue (`VENUE_SETTLEMENT_PX`).
  * Use settlement-only realized labels.

## Recommended candidate (2026-12-12): B = veto only

* `--profit-lock-retain 1.0`, and **no** `--profit-accum`. Without that flag, `L5_BTC5M_PROFIT_ACCUM` is not emitted, so the feature stays OFF.
* Configuration C (active accumulation) is **not** proposed for live. In the A/B/C replay it was indistinguishable from A, its FLOOR_RAISING fills were negative on the DYN_SIZE holdout, and its new orders rely on the fill model (RESULT.md §5).
* If the owner chooses C anyway, the package would add `--profit-accum --profit-accum-upside-spend 0` (FLOOR_RAISING only), and the gates below are unchanged.

## Not included

There is no two-sided opening arm, no active accumulation (C), no DYN_SIZE replenishment, no taker completion, and no change to the opening or completion logic.
