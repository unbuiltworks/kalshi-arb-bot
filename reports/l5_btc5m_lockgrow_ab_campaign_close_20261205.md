# BTC5m lock-and-grow A/B campaign: close and results by arm (2026-12-05, 15:00–17:00Z)

**State at close:** `l5-btc5m-live` is DISARMED on deployment `3dee78d2` (SHA `3e261e46e2806c2b688f108a8feff71d7b2f524e`). Every money-capable document expired at 17:00:00Z. The close set is applied: submission pause, shadow-only, experimental and recovery settings cleared. There are 0 open orders and 0 unresolved settlements.

**Result:** 24/24 windows traded. **Realized (cash-confirmed): −$0.1105.** Every limit held and nothing was blocked. The pre-registered acceptance condition (0 arm-B O6 violations) **PASSED**.

- Arm A (control, R1 floor): −$0.0421.
- Arm B (lock-and-grow ON): −$0.0684.

The difference between the arms is noise. It is also driven by recovery-leg outcomes, not by lock-and-grow (§4).

Authorization: owner message about 14:02Z (quoted in `reports/l5_btc5m_lockgrow_deploy_and_ab_authorization_20261205.md` §7). The identical authorization was re-sent about 17:12Z, after the campaign had ended. **It was not acted on.** The window had passed, and the message itself forbids any additional campaign, extension or re-arming.

## 1. Close sequence

| Time (Z) | Event | Evidence |
|---|---|---|
| 16:59:30 | Last window closed | `L5_BTC5M_CLOSE 1655z {cancelled:[], still_open:[]}` |
| 17:00:08 | Envelope expired, lane disarmed itself | `PERSISTENT_GATE {ok:false, reason:ENVELOPE_EXPIRED}` → `DISARMED_STATE ARMED→MONITOR` → `RESIDENT_DISARMED {can_submit:false}`. This repeats every 15 s until redeploy. |
| 17:00:10 | 1655z pending at the venue | `PERSISTENT_WINDOW {pending:[1655z VENUE_SETTLEMENT_NOT_SEEN]}`, reserved $0.1356 |
| about 17:04 | Close set applied | Frozen `ab_close_set.json` (sha256 `625c42b2…890`): `L5_SUBMIT_PAUSE=1`, `L5_SHADOW_ONLY=1`, approval/envelope/probe/recovery/lock-grow/taker variables cleared, plus `L5_BTC5M_CEILING_ALLOWANCE=""` (tightening only). No equity-baseline reset. No capital or limit change. |
| 17:10:37 | Deployment `3dee78d2` SUCCESS | same SHA `3e261e46e` |
| 17:11:25 | Boot | `SETTLEMENT_RECOVERY` (GET-only) booked 1655z: `up_won:true`, settlement_pnl −0.0156, exposure 0.1356 → 0. Then `ARM {armed:false, ENVELOPE_EXPIRED}`, `NOT_ARMED`, `RESIDENT_DISARMED {can_submit:false}`. |
| 17:11:25 | Effective configuration | `campaign_loss_halt NOT_SET`, `taker_completion false`, `behaviour_probe_campaign_document_set false` |
| 17:12 | Watchdog | `open_orders 0`; all 3 registries OK |
| 17:12:33 | Account heartbeat | `live_orders 0`, unresolved 0/0, exposure 0, `reconciled:true` |

Two lane-side stops also fired independently of the documents' expiry: no window after 16:55Z was authorized, and `NOT_AFTER` was 17:00:00Z.

## 2. Cash reconciliation

| | Start (14:46Z) | Close (17:12:33Z) | Delta |
|---|---|---|---|
| Available cash | $293.6426 | $293.5321 | **−$0.1105** |
| Account lifetime realized | −79.2565 | −79.3670 | **−$0.1105** |
| UTC-day realized | −0.0536 (R1, before the campaign) | −0.1641 | **−$0.1105** |
| Equity-baseline room (max $0.60) | $0.5676 | $0.4571 | −$0.1105 |
| Sum of the lane's 24 settled windows | | | **−$0.1105** |

All four agree to the cent. No other trading lane acted on the account in the interval. **The campaign result is REALIZED: −$0.1105.** The venue-basis REPORT is unchanged at −8.0656.

## 3. Limits and acceptance

| Check | Result |
|---|---|
| **O6, frozen checker** (`o6_check.py --floor lockgrow`, sha256 `46edd294…3da57`, re-verified) | 24 windows, 295 locked intervals, **0 violations**, 0 leakage → **acceptance PASS** |
| O1 per-side ≤ 0.30, aggregate ≤ 0.55, window loss ≤ 0.20; O2 recovery side/count; O3 pair cost ≤ 0.96 | 0 violations (`ab_check_result.txt`) |
| Worst window | −$0.0208 (1555z) against the $0.20 cap |
| Campaign loss | $0.1105 against the $0.5676 binding equity-baseline room |
| Recovery locked loss (mirror) | $0.1081 against the $0.20 recovery limit. `CAMPAIGN_LOCKED_LOSS_LIMIT` was never hit. |
| Completion takers (non-post-only) | 8 orders, all completions. Each was 0.01–0.03 shares; the largest notional was $0.0105, against the $0.10 cap. Venue fees: 0. |
| Taker recovery | none (maker-only) |
| Late favourite | never acted. `late.candidates` at 15:24, 16:04 and 16:54 were the straddle controller's own post-only orders (logging only). |
| Stop strings (`CAMPAIGN_LOCKED_LOSS_LIMIT`, `RECOVERY_ERROR`, `HISTORY_UNREADABLE`, `CAMPAIGN_LOSS_HALT_TRIPPED`, `LOSS_ROOM_EXHAUSTED`, `ACCOUNT_RISK:*`, `UNATTRIBUTED`, `Traceback`) | none |
| BLOCKED / halted / arming refusals during the campaign | none |

## 4. Results by arm

Arm assignment is by slug parity, identical in the lane (`lock_grow_arm`) and in the frozen O6 checker. 15:00 is index 180 (even), so it is A; the sequence is ABAB…AB.

- **A** is the control: the R1 trajectory floor.
- **B** is lock-and-grow: once the floor reaches M ≥ $0.01, no new commitment may lower it.

The STEP log does not carry the per-window arm flag. The arm is a pure function of the slug, and `LOCK_PRESERVE=ALTERNATE` / `LOCK_MIN_USD=0.01` were verified in the applied set (`ab_arm_applied_stage1.json`).

| | **A (control)** | **B (lock-and-grow)** |
|---|---|---|
| Windows traded | 12 | 12 |
| Fills | 108 | 74 |
| Capital (filled cost) | $2.3608 | $1.7684 |
| **Realized P&L** | **−$0.0421** | **−$0.0684** |
| Winning / losing windows | 4 / 8 | 4 / 8 |
| Best / worst window | +0.0279 / −0.0198 | +0.0140 / −0.0208 |
| Windows whose floor ever exceeded 0 | 10 | 10 |
| Windows reaching M ≥ $0.01 | 5 | 2 |
| …of which settled positive | 3 | 2 |
| Give-back after reaching M ≥ $0.01 (sum / max) | $0.0483 / $0.0198 | **$0 / $0** |
| Matched-pair P&L | +$0.1034 | +$0.0252 |
| Residual (unmatched) P&L | −$0.1455 | −$0.0936 |
| Windows ending unbalanced / heavy side won | 8 / 0 | 5 / 0 |
| Maker recovery legs filled | 3 (1550, 1610, 1630) | 5 (1535, 1555, 1605, 1625, 1655) |
| Recovery-leg P&L (vs. not recovering) | **−$0.1268** | **+$0.0587** |
| P&L excluding recovery legs | +$0.0847 | −$0.1271 |
| O6 violations | 0 | 0 |

### Reading

1. **Lock-and-grow did what it was built to do.** B gave back nothing after locking: 1505z held $0.0140 and 1525z held $0.0113 to settlement. A gave back $0.0483 across 5 locked windows:
   - 1500z: from +0.0126 to −0.0072;
   - 1510z: from +0.0172 to +0.0056;
   - 1620z: from +0.0100 to −0.0056.

   Each give-back came from same-side extension after the lock, and in every case that extension lost.
2. **But B reached a lock less often:** 2/12 windows against 5/12, with 30% fewer fills and 25% less capital. With n = 12 per arm this cannot be separated from chance or from market regime (B windows are interleaved, not identical).
3. **The arms' P&L difference (−$0.0263) is noise.** Per-window σ is about $0.013, so the SE of the 12-window sum difference is about $0.064. The difference is also confounded by recovery: A's two recoveries at 0.68 lost (−$0.1268 together), while B's five recoveries mostly won (+$0.0587). Recovery runs the same rule in both arms; it is not the treatment. Without recovery legs the ordering reverses: A +$0.0847, B −$0.1271.
4. **The heavy side lost in all 13 unbalanced windows.**
   - The winner is identified from each window's lane-settled P&L, which equals exactly one of two distinct payoffs and is cash-confirmed in aggregate. The last observed book in each window independently agrees.
   - At the heavy sides' average fill prices, fair pricing implies about 4.1 wins out of 13. The chance of 0 wins is about 0.5%.
   - The excess side is the one bought cheap as its price fell (maker bids fill into a falling side). That is adverse selection on the residual, not neutral exposure.
   - This matches the operating model's "residual directional exposure has no demonstrated predictive skill", but here it is negative.
   - **Matched-pair economics were positive in both arms (+$0.1286 combined). The residual (−$0.2391) is what lost.**
5. Lock-and-grow addresses only give-back after a lock. The larger losses come from:
   - the residual in unbalanced windows that never locked;
   - recovery completions above $1 pair cost (1535, 1550, 1555, 1605, 1610, 1625, 1630, 1655).

## 5. Per-window record

| Window | Arm | UP / DOWN qty | Pair cost | Winner | Heavy side | Peak floor M | Settled (realized) |
|---|---|---|---|---|---|---|---|
| 1500z | A | 0.35 / 0.24 | 0.859 | DOWN | UP (lost) | 0.0126 | −0.0072 |
| 1505z | B | 0.10 / 0.10 | 0.860 | DOWN | = | 0.0140 | +0.0140 |
| 1510z | A | 0.34 / 0.30 | 0.934 | DOWN | UP (lost) | 0.0172 | +0.0056 |
| 1515z | B | 0.17 / 0.34 | 0.869 | UP | DOWN (lost) | 0.0053 | +0.0036 |
| 1520z | A | 0.24 / 0.24 | 0.945 | UP | = | 0.0131 | +0.0131 |
| 1525z | B | 0.33 / 0.33 | 0.966 | UP | = | 0.0113 | +0.0113 |
| 1530z | A | 0.13 / 0.12 | 0.968 | DOWN | UP (lost) | 0.0036 | −0.0002 |
| 1535z | B | 0.14 / 0.14 | 1.070 (recovery) | DOWN | = | 0.0035 | −0.0098 |
| 1540z | A | 0.16 / 0.37 | 0.773 | UP | DOWN (lost) | 0.0083 | +0.0015 |
| 1545z | B | 0.21 / 0.14 | 0.860 | DOWN | UP (lost) | 0.0050 | −0.0100 |
| 1550z | A | 0.09 / 0.09 | 1.220 (recovery) | DOWN | = | −0.0198 | −0.0198 |
| 1555z | B | 0.08 / 0.08 | 1.260 (recovery) | DOWN | = | −0.0208 | −0.0208 |
| 1600z | A | 0.32 / 0.45 | 0.909 | UP | DOWN (lost) | 0.0292 | +0.0279 |
| 1605z | B | 0.08 / 0.08 | 1.120 (recovery) | DOWN | = | −0.0096 | −0.0096 |
| 1610z | A | 0.19 / 0.19 | 1.061 (recovery) | DOWN | = | 0.0044 | −0.0116 |
| 1615z | B | 0.07 / 0.32 | 0.936 | UP | DOWN (lost) | 0.0009 | −0.0066 |
| 1620z | A | 0.25 / 0.28 | 0.963 | UP | DOWN (lost) | 0.0100 | −0.0056 |
| 1625z | B | 0.17 / 0.17 | 1.075 (recovery) | DOWN | = | 0.0022 | −0.0128 |
| 1630z | A | 0.10 / 0.10 | 1.180 (recovery) | DOWN | = | −0.0180 | −0.0180 |
| 1635z | B | 0.08 / 0.16 | 0.910 | UP | DOWN (lost) | 0.0032 | −0.0168 |
| 1640z | A | 0.09 / 0.13 | 0.999 | UP | DOWN (lost) | 0.0009 | −0.0183 |
| 1645z | B | 0.22 / 0.24 | 0.932 | UP | DOWN (lost) | 0.0087 | +0.0047 |
| 1650z | A | 0.26 / 0.22 | 0.966 | DOWN | UP (lost) | 0.0081 | −0.0095 |
| 1655z | B | 0.12 / 0.12 | 1.130 (recovery) | UP | = | 0.0032 | −0.0156 |
| **Total** | | | | | | | **−0.1105** |

Notes on the measurements:

- Quantities are from the lane's SESSION_REPORT.
- Peak floor M and the pair/residual split are rebuilt from STEP fills. That mirror missed one 0.13-share DOWN fill at $0.01 in 1600z, a $0.0013 difference. The split in §4 includes it.
- Settled values are the lane's venue-sourced settlement P&L, cash-confirmed in total.

## 6. What this means for the next step (no action taken)

- **Do not scale lock-and-grow on this evidence.** It passed its safety acceptance (O6) and eliminated give-back where it locked, but n = 12 per arm cannot show a P&L effect. The loss came from the residual and from recovery, not from the lock rule.
- **The research question this campaign raised: why are the residual fills adversely selected?** The heavy side lost 13/13 against about 4.1 expected. This belongs in the existing replay/shadow harness first, specifically the fill-conditional value of resting the cheap side after the price has started to fall. It does not need a new live campaign.
- **No additional campaign, extension or re-arming is authorized or proposed here.**

## 7. Evidence (`reports/evidence/lockgrow_20261205/`)

| File | What it holds |
|---|---|
| `ab_campaign_lane_logs_1459z-1714z.jsonl.gz` | Merged, deduplicated lane logs, 14:59:30–17:14Z, including the 17:11 boot |
| `ab_check.py` | O1–O3/O5 checks, settlement booking (now also from SESSION_REPORT and SETTLEMENT_RECOVERY), per-arm summary. Input: a list of Railway get-logs JSON files. |
| `ab_check_result.txt` | Full output |
| `ab_o6_lockgrow_result.txt` | Frozen O6 checker output |
| `ab_outcomes.json`, `ab_outcomes_builder.py` | Window winners, inferred from lane-settled P&L against payoffs |
| `ab_mreach.py` | Peak floor M and give-back by arm |
| `ab_pair_residual_decomp.py` | Matched-pair vs residual split |
| `ab_close_account_heartbeat_1712z.txt` | Account heartbeat summary used for the cash reconciliation |
