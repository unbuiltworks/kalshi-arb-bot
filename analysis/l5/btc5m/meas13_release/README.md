# BTC5m meas13 release candidate: `dev/l5-btc5m-release-meas13`

Base `8b953f75`, plus 8f7da30a4 (recorder gate retry) and 455efaeca (opt-in inventory pair cap and `entry.cap_usd` fix), plus the meas13 changes below. Offline only. Nothing here is approved for live.

## What changes by default (all flags unset)

1. **Recorder gate retry (on whenever `L5_BTC5M_RECORDER_GATE=ON`).** The gate re-checks with backoff 2/4/8/15 s until `PREFLIGHT_UNTIL_S` (90 s) into the window. It never goes past `WINDOW_S - CANCEL_LEAD_S`, and it always runs before `authorize_arming`.
   - meas13: each attempt passes `now=session.clock()` to `RG.check`, so freshness is evaluated at that attempt's time with the normal horizon.
   - meas13: `arm_through_boundary` reads `now` after the gate. A retry therefore cannot present an earlier time to `authorize_arming`, so it cannot extend `not_after`, the window bounds or the window's expiry.
   - With the gate OFF, behavior is unchanged: one check, no sleep.
2. **`entry.cap_usd` log fix.** It now reports the dollar exposure cap instead of a leaked price. The same variable also fed `recovery_plan(caps={"cap": ...})`. With `straddle_recovery_mode` ON, after a step whose completion price reached the ask, the recovery exposure bound now uses the real `max_exposure_usd`, as intended. A 672-case sweep with recovery off showed no other decision difference from `8b953f75`.
3. The completion pricing rule is otherwise unchanged. It is still `0.96 - blended held average`.

## Opt-in flags (default OFF; separate)

| flag | meaning | effect on completion price |
|---|---|---|
| `L5_BTC5M_PAIR_CAP_UNMATCHED_BASIS=ON` | **Accounting fix.** The held-side basis counts only unmatched contracts, using FIFO over fill lots that the execution layer attaches only while the flag is on. Unbooked fees are charged to the unmatched lots. Lots that are absent or inconsistent fail closed to min(blended, whole-inventory). | It can lower **or raise** the price relative to the default. It raises the price when the unmatched lot is cheaper than the matched lots. Because it is not risk-neutral, it stays off. |
| `L5_BTC5M_PAIR_CAP_BASIS=INVENTORY` (any non-empty value) | **Rigid cap.** The whole inventory's pair cost must be at most 0.96. | It only lowers the price. |
| both | min of the two | — |

Tests: `tests/test_l5_btc5m_meas13_basis_and_parity.py` covers modes, fail-closed behavior and byte parity of `decide` against `8b953f75` with the flags unset. `tests/test_l5_btc5m_recorder_gate_retry.py` covers stale data never being admitted and expiry never being extended.

## MODELED comparison (meas12 filled adds)

`completion_basis_compare.py` produces `completion_basis_compare.json`. The model assumes that a mode whose cap is below the actual completion fill does **not** complete. That is pessimistic for the tighter modes, because a lower bid might still fill. Worst case is the minimum over the two outcomes of settlement payout minus cost, in USD.

| window | add | actual completion | CURRENT | UNMATCHED | RIGID 0.96 | HOLD |
|---|---|---|---|---|---|---|
| 2335z | UP .02@.60 | .33 | cap .33, +0.0038 | cap .36, +0.0038 | cap .32 (no fill), −0.0096 | −0.0096 |
| 2345z | UP .02@.74 | .28 | cap .42, +0.0036 | cap .22 (no fill), −0.0108 | cap .22 (no fill), −0.0108 | −0.0108 |
| 0005z | DN .01@.57 | .13 | cap .55, +0.0102 | cap .39, +0.0102 | cap .79, +0.0102 | +0.0015 |
| 0015z | DN .03@.52 | .47 | cap .47, +0.0043 | cap .44 (no fill), −0.0116 | cap .44 (no fill), −0.0116 | −0.0116 |
| **sum** | | | **+0.0219** | **−0.0084** | **−0.0218** | **−0.0305** |

Reading: on these four adds the tighter caps avoided pair costs above 0.96 only by leaving the add unmatched, and that made the worst case worse. The 2345z completion at a marginal pair of 1.02 still locked +0.0036, against −0.0108 if held. This is n=4 and MODELED. It is not evidence for promoting any mode.
