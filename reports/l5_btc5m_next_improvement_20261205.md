# BTC5m: largest remaining economic blocker and the next tested improvement (5 Dec 2026)

**Status.** Research. One default-off, report-only commit is on the local branch `l5-btc5m-next` (`68d9da418`, off `8f2cbe6f6`). It is not pushed or deployed. **No economic improvement passed, so none is implemented.**

**Labels.**
- Settled = leg sums of venue-confirmed fills at window outcomes. It is realized only where a campaign close cash-confirmed it.
- MODELED = counterfactual fills.

## 1. The blocker, from settled campaign history

**Population.** Current build, 97 windows with fills (2026-12-04 14:05Z → 2026-12-05 17:00Z, including the 1500z A/B), from `reports/evidence/residual_paths_20261205/fills131.pkl.gz`.

**Method.**
- Matched pair = min(qU, qD) × (1 − avgU − avgD), per window.
- Residual = settled − matched.
- 95% CIs from a window bootstrap (5,000 draws).
- $/day assumes trading every 5-minute window (288/day) at current size and caps.

| Component | Total | Per window | **$/day at 288 windows** |
|---|---|---|---|
| Settled net (actual fills) | −$0.158 | −$0.0016 [−0.0052, +0.0021] | **−$0.47 [−1.51, +0.61]** |
| Matched-pair P&L | +$0.941 | +$0.0097 [+0.0065, +0.0130] | +$2.79 [+1.88, +3.75] |
| **Residual (unmatched) P&L** | **−$1.099** | **−$0.0113 [−0.0144, −0.0082]** | **−$3.26 [−4.15, −2.36]** |
| … pairs completed above $1 (part of matched) | −$0.218 | −$0.0023 [−0.0034, −0.0012] | −$0.65 [−0.98, −0.35] |
| … one-sided windows | −$0.148 | −$0.0015 [−0.0037, +0.0004] | −$0.44 [−1.07, +0.12] |

**The single largest blocker is the residual: −$3.26/day [−4.15, −2.36].** These are excess legs (OPEN and TRAJECTORY_ADD, per the path attribution) that are never completed and lose at settlement.

**It is not a separable defect. It is the mirror of zero fill-time edge.**
- Our maker fills settle at −0.82 c [−1.82, +0.18] (calibration report).
- The heavy side wins as often as its end-state mid.
- The matched gain and the residual loss are the two halves of about zero edge.
- Every subtractive rule that exists already removes the worst of it: the guard, the cutoff, the depth cap and lock-and-grow. Together they are about +$1.6/day in replay.

## 2. Candidates

| Owner candidate | Evidence | Verdict |
|---|---|---|
| Dynamic profitable acquisition | Evaluator replay: no feasible action has positive EV at any of 3,443 steps under measured inputs (audit v1/v2). | Rejected (prior) |
| Continuous replenishment | Same-side refills within 30 s: −1.1 c [−3.1, +0.7] (audit v2 §3). | Rejected (prior) |
| Capital recycling | Not binding: settlement within 5 min. The monitor measures 89% of deployed capital redeployed from freed capital in the 1500z A/B. | Not a blocker |
| Growing win-win positions | Lock-and-grow A/B: no give-back after lock, but fewer locks. P&L difference is noise (n = 12/arm). | Running (guard A/B carries lock-and-grow in both arms) |
| Economically justified asymmetric inventory | The heavy side loses at its fair rate or worse (13/13 lost in the A/B; z +0.7 to +2.0 on 97 windows). No exit edge. | No justification found |
| Selective maker/taker completion | Taker completion at any pair cap loses $0.01–0.23 (economic blocker report). **New today, post-only rejection analysis** (`reports/l5_btc5m_postonly_rejections_20261205.md`): see below. | Rejected |

**Post-only rejection analysis (owner priority).**
- 32.5% of post-only orders are rejected, because the book moves onto our join during 0.5–2 s of sequential submission.
- Those orders, rested one tick back, would have filled at **−6.7 c/contract [−10.2, −3.3]** settled and −6.1 c at +30 s. Modeled, that is **−$4.93/day [−8.24, −1.52]**.
- So rejections remove adverse fills, and a clamp, reprice or latency fix would add them back.
- **Pre-registered post-reject hold-off: FAIL.** Primary difference +0.9 c [−6.3, +8.4]; the halves have opposite signs; it beats 1.9% of random drops.

## 3. Verdict

**Nothing passes.**

The blocker is the residual, −$3.26/day [−4.15, −2.36] at 288 windows/day. It is the settlement cost of adverse selection on excess-creating maker fills. The BTC5m action set at current limits has no positive measured input that could pay for it:
- no maker edge;
- no calibrated taker mispricing;
- no reward;
- no predictive book, index or related-market signal that survives a time split.

The best measured BTC5m outcome is about +$1.6/day (subtractive rules, replay). **The $480/day target is not reachable from BTC5m execution changes.** That needs a market with a positive measured input, and then frequency, size and concurrency under separate authorization.

## 4. What was built

- **`scripts/l5_btc5m_eval/live/campaign_monitor.py`** (committed `76622424f`): the live per-window/per-arm fill analyzer for the 2200z guard A/B.
- **`scripts/l5_btc5m_eval/live/postonly_rejections.py`** and **`reject_holdoff_test.py`**, with the pre-registration.
- **`l5-btc5m-next` `68d9da418`:** `L5_BTC5M_STEP_LOG_EVAL=YES` puts `action_eval`, `no_avg_down_arm` and `lock_grow` on the STEP line.
  - Default off; changes no decision.
  - 20 tests; 12,000-state `decide()` parity byte-identical in 4 configurations.
  - Patch in `reports/evidence/next_improvement_20261205/`.

  **Risk change:** none (report only).

  **Live validation:** variables only, on a release containing it. Set `L5_BTC5M_STEP_LOG_EVAL=YES` alongside `L5_BTC5M_ACTION_EVAL=SHADOW`. Pass: the blocks are present on every STEP, and the monitor's LOGGED and REPLAYED evaluator agreement agree. There is no expected $/day: it is observability.
