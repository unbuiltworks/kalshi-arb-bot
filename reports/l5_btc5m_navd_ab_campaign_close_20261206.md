# BTC5m no-averaging-down (guard) A/B campaign: close and results by arm (2026-12-05 22:00Z – 2026-12-06 00:00Z)

**State at close:** `l5-btc5m-live` is **DISARMED** on deployment `8ebe8d42` (SHA `8f2cbe6f6`, unchanged release).
- The close set is applied: `SHADOW_ONLY=1`, `SUBMIT_PAUSE=1`, every campaign document cleared, the envelope expired.
- The watchdog sees `open_orders` 0.
- The account heartbeat shows `live_orders` 0, exposure 0 and unresolved 0/0.
- There was no baseline reset, no capital or limit change and no rearm.

**Result:** 24 of 24 windows traded and settled.
- **Realized net (cash-checked): −$0.0681.** The lane ledger and the account lifetime agree exactly. The cash balance moved −$0.0680; the $0.0001 difference is unexplained and is reported, not absorbed (§2).
- **Arm C (guard off): −$0.0418. Arm G (guard on): −$0.0263.** The difference is within noise.
- **Frozen evaluator** (`navd_ab_eval.py`, unedited; `reports/evidence/navd_ab_20261205/frozen_eval/`). The dataset P&L equals the venue values in all 24 windows.
  - **H1** G − C = +$0.00129 per window. Welch t +0.21, one-sided p 0.418; permutation p 0.424; approximate 95% CI [−0.0117, +0.0143]. Underpowered, no claim. The harm stop is not applicable below 48 windows per arm.
  - **H2** (C-arm replay vs price-matched control): the rule beats 72% of controls. Descriptive only; replication needs 250 C windows.
  - **H3, frozen output: 0.10 contracts** (one fill, 2235z, UP 0.10 @0.19 vs anchor 0.21). That is above the 0.01 mark, so it was investigated as the pre-registration requires.
    - The order was placed on the same STEP that reported an UP fill @0.19. The lane logged `no_avg_down.anchor.UP = 0.1900`, tol 0, so 0.19 is not below the anchor.
    - The frozen script builds its anchor from fills strictly before placement time and misses that same-STEP fill.
    - A separately labelled sensitivity script (`h3_sensitivity.py`) gives H3 = 0 with either the same-STEP fill or the lane's logged anchor. That matches the live monitor.
  - **Verdict: no guard violation.** The frozen H3 figure stays on record as 0.10, with this explanation attached.
- The live monitor's H3 mirror is **0 (PASS)**, and arm integrity is OK in both arms.
- No `BLOCKED`, `HALTED` or `CAMPAIGN_ENDED` event occurred after arming. Every limit held.

Authorization: the owner's campaign approval for SHA 8f2cbe6f6, 22:00–00:00Z, 24 windows, max loss $0.40. Arming is in `reports/evidence/navd_ab_20261205/arming_log.md`. Close: "Finish the BTC5m campaign, disarm and reconcile all venue cashflows."

## 1. Close sequence

| Time (Z) | Event | Evidence |
|---|---|---|
| 23:59:30 | Last STEP of 2355z | merged STEP log |
| 00:00:00 | Every money-capable document expired (`NOT_AFTER`, approval, envelope, probe) | arming set |
| 00:00:10 | 2355z pending at the venue | `PERSISTENT_WINDOW {pending:[2355z VENUE_SETTLEMENT_NOT_SEEN]}`, reserved 0.1538 |
| 00:00:20 | Close set applied (18 keys from `arm_stage1_full.json["close"]`) | set-variables on `09271601`, not staged |
| 00:01:17 | Deployment `8ebe8d42` boots (same SHA) | `SETTLEMENT_RECOVERY` (GET-only) books 2355z: `up_won:true`, `settlement_pnl` +0.0062, exposure 0.1538 → 0. Then `ARM {armed:false, ENVELOPE_EXPIRED}`, `NOT_ARMED`, `PERSISTENT_GATE {exit:true}`, `RESIDENT_DISARMED {can_submit:false}` |
| 00:01:17 | Effective configuration | `campaign_loss_halt NOT_SET`, `taker_completion false`, `behaviour_probe_campaign_document_set false` |
| 00:01:24 | Watchdog sweep | `open_orders 0`, registries 3/3 OK, `cancel_enabled true`, halt false |
| 00:01:58 | Account heartbeat | `live_orders 0`, exposure 0, unresolved 0/0, `submission_gate.blocked true` (shadow lock), latch CLEAR |

Last traded window (2355z) order audit, from `LAST_TRADED_WINDOW_ORDERS`:
- 14 orders: 8 filled, 2 cancelled by us, 4 post-only rejected.
- `still_open` is empty. No order outlived the window.

## 2. Cash reconciliation

| | Before (21:21Z) | Close (00:01:58Z) | Delta |
|---|---|---|---|
| Available cash (`/v1/account/balances`) | $293.5321 | $293.4641 | **−$0.0680** |
| Account lifetime realized (reconciled basis) | −79.3670 | −79.4351 | **−$0.0681** |
| Equity-baseline room (max $0.60, baseline $293.675, not reset) | $0.4571 | **$0.3891** | −$0.0680 |
| Sum of the lane's 24 settled windows | | | **−$0.0681** |
| UTC-day split | 5 Dec: −$0.0743 (2200z–2350z) | 6 Dec: +$0.0062 (2355z) | |

- The ledger, the account lifetime and the lane agree to the hundredth of a cent.
- Cash is **$0.0001 better** than the ledger. No other lane traded the account in the interval:
  - `l5-pmus-live` is shadow-locked;
  - `pmus-spring-l5-probe` showed 0 orders in every watchdog sweep;
  - no fill carried a venue fee (`venue_fees 0.0000`).
- The $0.0001 is unattributed. It is not counted as trading profit.
- **Realized result: −$0.0681.** This is the more conservative of the two figures.
- The venue-basis REPORT (−8.0656) is unchanged.

## 3. Results by arm

All P&L is settled at the venue and cash-checked in total. Fill-level splits are mirrored from the STEP logs by `campaign_monitor.py`.

| | Arm C (guard off) | Arm G (guard on) | Total |
|---|---|---|---|
| Windows | 12 | 12 | 24 |
| Fills | 69 | 64 | 133 |
| Capital deployed (filled cost) | $1.6718 | $1.5563 | $3.2281 |
| **Realized net** | **−$0.0418** | **−$0.0263** | **−$0.0681** |
| Mean per window (95% CI) | −0.0035 [−0.0103, +0.0033] | −0.0022 [−0.0124, +0.0080] | |
| **Matched-pair P&L** | **+$0.0766** | **+$0.0480** | **+$0.1246** |
| **Residual (unmatched) P&L** | **−$0.1184** | **−$0.0743** | **−$0.1927** |
| Pairs locked at cost ≤ 0.96 (qty / value locked) | 0.97 / +0.1143 | 1.28 / +0.1246 | 2.25 / +0.2389 |
| Completions above $1 (qty / cost) | 0.66 / 0.0448 | 0.25 / 0.0295 | 0.91 / 0.0743 |
| Fills that lowered the guaranteed payoff | 34 | 33 | 67 |
| Windows ending win-win (both outcomes ≥ $0) | 5 | 7 | 12 |
| Return on capital deployed | −2.5% | −1.7% | −2.1% |

**The economic picture is unchanged.**
- Matched pairs make money: +$0.1246, all at maker prices.
- The unmatched residual loses more: −$0.1927.
- The residual is the whole loss.

Compared with the 15:00–17:00Z lock-and-grow campaign (matched +$0.1286, residual −$0.2378, net −$0.1105), the residual loss fell by $0.045 on a similar matched result. That comparison is across campaigns and across BTC regimes, so it is not evidence about the guard.

**Per window (settled):** C / G alternate starting with C at 2200z.

| | :00 | :05 | :10 | :15 | :20 | :25 | :30 | :35 | :40 | :45 | :50 | :55 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 22h | −0.0151 | +0.0153 | −0.0152 | −0.0138 | −0.0127 | −0.0104 | −0.0140 | +0.0114 | +0.0089 | −0.0068 | +0.0171 | +0.0043 |
| 23h | +0.0116 | +0.0062 | −0.0120 | −0.0174 | −0.0120 | +0.0180 | +0.0060 | +0.0071 | −0.0090 | **−0.0464** | +0.0046 | +0.0062 |

- 2345z (G) is the worst window: −$0.0464.
- It had a single fill (the opening leg, cost $0.0464), never completed, and that side lost.
- The guard withheld nothing in that window. An unpaired opening leg is exactly the residual this controller cannot remove.

## 4. Guard effectiveness

- **Fidelity (H3).** The live mirror finds **0** extending contracts in G windows bought below our last same-side fill at placement; the pass mark is ≤ 0.01.
  - It counts the frozen rule's anchor including fills logged on the placing STEP. Those fills were polled before the decision, so they are the anchor (the mirror fix from 23:00Z).
  - The guard key is present on all 451 G-arm STEPs and on none of the C-arm STEPs.
- **Activity.** The guard withheld an order on **79** G-arm steps. It trimmed and cancelled none.
- **Economics (H1).** G − C = +$0.0155 over 12 windows per arm. Both arms' 95% CIs straddle zero, and the per-window SD (≈ $0.016) is larger than the difference.
  - Frozen evaluator: H1 per-window difference +0.0013, p ≈ 0.42; H2 72% of controls beaten.
  - At this N no economic effect can be claimed in either direction. The evidence also gives no sign that the guard costs money.
- **Mechanism.** G kept fewer above-$1 completions (0.25 vs 0.66 qty) and lost less on residual (−0.074 vs −0.118). It also matched less (+0.048 vs +0.077). That is consistent with the guard stopping cheap-side averaging, which shrinks both the eventual pairs and the stranded residual, but the sample cannot separate it from noise.

## 5. Missed opportunities (MODELED, not P&L)

| | C | G |
|---|---|---|
| STEPs where the book moved through our side with no working buy | 323 | 291 |
| …of which a clip at the prior bid would have raised the guarantee or completed at ≤ 0.96 | 42 | 27 |
| Forgone guarantee if every one of those had filled at the prior bid | +0.4644 | +0.6298 |
| Evaluator guarantee-raising buy not placed (steps) | 219 | 125 |

- These assume a fill at the prior bid, ignoring queue position and adverse selection. They are an upper bound on what a faster controller could reach, not money left on the table.
- The earlier whole-position study found that the hindsight bound (+$2.61/day) is not capturable by any of P1–P4.
- Post-only rejections were 4 of 14 orders in 2355z. The investigation already showed they are protective, and per the owner's instruction they are not being optimized.

## 6. Capital utilization

- Filled cost: $3.2281 over 2 h. Peak per-window reservation: $0.2220 (2310z). Average reservation: about $0.13 per window.
- Capital is recycled every window, because settlement frees the reservation within about 40 s of the next window starting. The monitor's "redeployed from freed capital" reads 0% only because each window's reservation is released before the next window's fills.
- The capital cap ($0.55 aggregate) never bound.
- Net per dollar deployed: −2.1 c.

## 7. Limits

| Limit | Value | Peak / outcome |
|---|---|---|
| Campaign loss halt | $0.40 | worst-case binding exposure never above $0.40; realized −$0.0681 |
| Per window loss | $0.20 | worst window −$0.0464 |
| Aggregate exposure | $0.55 | peak reservation $0.2220 |
| Equity-baseline room | $0.60 from $293.675 | $0.4571 → **$0.3891** (not reset) |
| Halt / block events | — | none after arming |

## 8. What changes next

- **Nothing about the running system changes.** The lane stays disarmed. There is no automatic rearm, extension or fallback.
- **BTC5m economics.** Profitable matched pairs are swamped by the unmatched residual.
  - The next controller improvement must reduce the residual without starving the pairs.
  - The whole-position study found no static or dynamic policy that does this out of sample (P1–P4 FAIL), so no new BTC5m live campaign is proposed from this result.
  - The guard is a fidelity-clean, cost-neutral-so-far option. It stays default-off until H1/H2 from the frozen evaluator and more windows justify it.
- **Remaining room** for the edge-taker probe package: **R = $0.3891** (fresh heartbeat, 00:01:58Z, after BTC5m closed with no open exposure).

## 9. Evidence

All under `reports/evidence/navd_ab_20261205/`:

| File | What it is |
|---|---|
| `navd_campaign_merged.jsonl.gz` | Merged STEP/CLOSE logs for 2200z–2355z |
| `pullB_settled_2200_2255_transcribed.json` | Venue settlement lines, as transcribed |
| `pullB_settled_2300_2355_transcribed.json` | Venue settlement lines, as transcribed; includes the 2355z `SETTLEMENT_RECOVERY` |
| `close_monitor_settled.txt` | Monitor output (SETTLED labels, every window settled) |
| `close_monitor.json` | Monitor output as JSON |
| `account_heartbeat_close.json` | Account heartbeat at close, `hb.py` summary |
| `arming_log.md` | Full arming, midpoint and close log |
| `frozen_eval/` | Frozen-evaluator inputs, outputs, README and H3 sensitivity (commit 641ec7b32) |
