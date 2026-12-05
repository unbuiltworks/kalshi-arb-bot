# Guard A/B campaign btc5m-navd-ab-20261205-2200z: arming log

The owner authorized this campaign on 5 Dec for the primary block only: 22:00:00Z to 00:00:00Z, 24 windows, with no fallback, extension or rearm.

| Time (UTC) | Step | Result |
|---|---|---|
| 21:25:32 | Account heartbeat | equity-baseline room 0.4571 (not reset); live_orders 0; exposure 0 of 3.00; unresolved 0/0; operator_halt false; latch CLEAR. L = min(0.40, 0.4371) = **0.40** |
| 21:27:48 | Set built on 8f2cbe6f6 (`navd_ab_set.py`, anchor −79.36700000, no evaluator) | all local checks pass (`arm_stage1_checks.json`) |
| 21:28:27 | **Stage 1 applied** to `l5-btc5m-live` only, 32 variables (`arm_applied_stage1.json`) | redeploy `2b1febb9` of the same SHA |

## Stage 1 result (deployment 2b1febb9, boot 21:29:13Z)
- `L5_BTC5M_ARM` ok, state ARMED, nonce b5m-92b0d8ce1d1708e9b0c43033; EFFECTIVE_CONFIG `taker_completion: true`, max_side 0.30, unmatched 0.10, window loss 0.20, max completed pair cost 0.96.
- First window seen 2125z refused: `WINDOW_NOT_IN_AUTHORIZED_SET` (correct: authorized set starts 22:00Z); `transport_armed: false`.
- `L5_BTC5M_BLOCKED ACCOUNT_RISK:ACCOUNT_CUMULATIVE_LOSS_CEILING`, ceiling_allowance `ALLOWANCE_SPENT`, room −10.7056 with anchor −79.367 (fail-closed, as designed).
- Combined `lifetime_realized_usd` = **−90.47260000** (= −79.367 − 3.04 btc5m − 8.0656 venue-basis), matching the prediction. utc_day_realized −0.1641.

## Stage 2 (applied 21:35:36Z, deployment 82229067, SHA 8f2cbe6f6)
- set-variables `L5_BTC5M_CEILING_ALLOWANCE` only: anchor_lifetime_usd −90.47260000; campaign_id, allowance 0.40, issued 21:27:48Z, expires 2026-12-06T00:00:00Z unchanged.
- Expected allowance room at 22:00Z: 0.40 − (−90.4726 − −90.4726) = 0.40. No other variable changed; no baseline reset; no capital change.

## Stage 2 verification (21:37Z, deployment 82229067 SUCCESS)
- `L5_BTC5M_ARM` already=true ARMED, same nonce/digest. `L5_BTC5M_START` 2135z: preflight PASSED, arm_error WINDOW_NOT_IN_AUTHORIZED_SET (correct, pre-campaign), transport_armed false.
- No `L5_BTC5M_BLOCKED`, no Traceback. STEP `binding_exposure_usd` 0.40000000 = allowance room (Stage 2 anchor accepted).
- 2135z STEPs (G-arm index) carry `sizing.no_avg_down {on: true, tol: "0"}`; no cutoff / depth-cap keys.
- SETTLEMENT_RECOVERY: nothing outstanding, exposure 0.
- Watchdog c3720459 sweep 21:37:08Z: cancel_enabled true, open_orders 0, registries 3/3 OK (incl. l5-btc5m-live:8090), halt false.
- Ready for first authorized window 22:00:00Z.

## First window 2200z (C arm) — 22:01:30Z check
- `L5_BTC5M_START` 22:00:03Z: arm_error null, preflight PASSED, **transport_armed true**; submission budget OPEN 150 / COMPLETE 450 / REPLACE 900.
- STEPs: arming_refusal null; behaviour_probe ok (PAYOFF_AWARE_BOUNDED, taker_completion_only); binding_exposure 0.40; entry room 0.2483 (position held); `sizing` has NO `no_avg_down` key (C arm, correct); no cutoff/depth-cap keys; DOWN refused HEAVY_SIDE_BELOW_COST.
- No BLOCKED since Stage 2 took over (the 21:36:13/18Z BLOCKED lines carry anchor −79.367: old Stage 1 instance during handover).
- Watchdog 22:01:34Z: open_orders 1, not_ours [], unverified [], registries 3/3 OK, cancel_enabled true.
- Verdict: campaign running as authorized; no close-set action.

## First G-arm window 2205z — 22:06:52Z check
- STEP `sizing.no_avg_down`: on true, tol "0", anchor/threshold UP 0.38 / DOWN 0.45 (both sides held), withheld/trimmed/cancelled empty at this step. Payoff sizing HOLD (negative_edge_not_a_hedge), TRAJECTORY_NO_ROOM_ABOVE_FLOOR.
- binding_exposure 0.3849 (campaign-loss reservation now counts 2200z pending worst case). No BLOCKED / HALTED.
- Arms confirmed alternating as pre-registered (2200z C without guard key; 2205z G with guard).

## 22:31Z safety check
- No `L5_BTC5M_BLOCKED` / `PERSISTENT_HALTED` / `CAMPAIGN_ENDED` / Traceback after 21:36:18Z (last BLOCKED = old Stage 1 instance during handover).
- PERSISTENT_WINDOW 2200z–2225z: each closed window pending 1 (VENUE_SETTLEMENT_NOT_SEEN at close), earlier ones no longer pending; reservation ok; reserved_usd 0.1151 / 0.0747 / 0.0952 / 0.2038 / 0.1627 / 0.0904.
- Campaign continues unchanged.

## Midpoint (12 windows, 2200z–2255z), checked 23:01–23:10Z — SETTLED, not cash-confirmed
Source: get-logs pulls A (STEP/CLOSE per window) + B (settlement; transcribed to `pullB_settled_2200_2255_transcribed.json`) + C (safety: none). Monitor output `midpoint_monitor_2300z.txt`.

| arm | windows | fills | capital | settled P&L | matched-pair | residual | locked q ≤0.96 | completions >$1 q |
|---|---|---|---|---|---|---|---|---|
| C | 6 | 30 | 0.7810 | −0.0310 | +0.0241 | −0.0551 | 0.32 | 0.43 |
| G | 6 | 32 | 0.8400 | +0.0000 | +0.0096 | −0.0096 | 0.67 | 0.17 |
| total | 12 | 62 | 1.6210 | **−0.0310** | +0.0337 | −0.0647 | | |

- Per-window settled (venue MIDWINDOW_SETTLEMENT): 2200z C −0.0151, 2205z G +0.0153, 2210z C −0.0152, 2215z G −0.0138, 2220z C −0.0127, 2225z G −0.0104, 2230z C −0.0140, 2235z G +0.0114, 2240z C +0.0089, 2245z G −0.0068, 2250z C +0.0171, 2255z G +0.0043.
- Safety: no BLOCKED / HALTED / CAMPAIGN_ENDED since Stage 2. Campaign loss halt far away (−0.031 of 0.40). Arm integrity OK both arms.
- **H3 (G-arm averaging-down extending contracts): 0 → PASS.** The live monitor first showed 0.10 in 2235z (UP 0.10 @0.19 vs anchor 0.21). Root cause was the MONITOR mirror, not the guard: at the 2235z t=84 s STEP the executor polled a 0.02 UP completion fill @0.19 and then placed the 0.10 UP extension @0.19 = new anchor (tol 0, allowed by the frozen rule "below our last same-side fill at placement"). The mirror excluded same-STEP fills (`ts < order ts`); fixed to `<=` (fills on the placing STEP precede the decision). 1500z reproduction unchanged to the cent; monitor tests ALL PASS. The frozen `navd_ab_eval.py` remains authoritative at close.
- Guard behaviour in 2235z: withheld UP@0.18 (t=52, balanced → extension below anchor 0.21) and DOWN@0.79 (t=84, extension below 0.81); deficit-side completions at 0.18/0.14/0.12 were allowed (completions unaffected, as pre-registered).
- Underpowered: 6 windows/arm; H1 not assessable (needs ~1,100/arm). No change to the running campaign.

## 23:31Z safety check
- No BLOCKED / HALTED / CAMPAIGN_ENDED / Traceback since 23:01Z.
- Settled (venue, not cash-confirmed): 2300z C +0.0116, 2305z G +0.0062, 2310z C −0.0120, 2315z G −0.0174, 2320z C −0.0120, 2325z G +0.0180 → −0.0056. Cumulative 18 windows −0.0366 (C −0.0434, G +0.0068).
