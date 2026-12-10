# BTC5m: calibration on our ACTUAL venue-confirmed fills, and a bounded live measurement design

Branch `dev/l5-btc5m-dynamic-accum`. OFFLINE only. Railway: log reads only. Nothing was deployed, armed or changed. Labels follow CLAUDE.md. Per-row "value" = settlement arithmetic per contract (win − price paid). These are not P&L claims. CIs: 95 % window-clustered bootstrap. Format: point [lo, hi], n rows / n windows.

- Script: `fill_calibration.py` (reads the four venue tables of the Friday reference)
- Output: `FILL_CALIBRATION_RESULT.json`. Per-order rows: `data/friday_order_rows.jsonl`. Venue order ids are dropped and rows are keyed by window + seq.
- Reproduce: `git show dev/l5-btc5m-friday-reference:analysis/l5/btc5m/friday_reference/data/{orders,fills,steps,settlement}.csv` into a directory, then run `fill_calibration.py --src <dir> --out FILL_CALIBRATION_RESULT.json --rows data/friday_order_rows.jsonl`

## 0. Dataset and its limits

| source | orders | filled | outcome | ingested |
|---|---|---|---|---|
| Friday `btc5m-campaign-20261204-1505z` (24 windows) | 379 (359 maker, 20 taker) | 194 | VENUE_SETTLEMENT_PNL winner | **yes**: full order/fill/quote-time step join |
| meas12 `btc5m-meas12-20261209-2320z` accumulation adds | 5 placed, 4 filled | 4 | only 0015z known from the session report (UP; that add was DOWN @0.52, value −0.52) | listed only, n too small |
| 12-09 `btc5m-accum-20261209-1415z` and meas12 core orders | about 140 submitted | about 70 | terminal book; venue settlement not seen at pause | **not ingested** |

The 12-09 rows exist in the lane logs as SUBMIT_EVIDENCE (quote-time book, side, price, reason, step_id) joined to SESSION_REPORT (venue state, fill time). A STEP join is needed for q. The log tool returns at most 500 lines per call into context and does not write to disk, so these were not bulk-extracted here. `accum_campaign_20261209/reconcile.py` takes log dumps, and running it on a dump is the follow-up. This data would add about 50 % more rows, still across only about 20 windows.

**The main limit is outcomes, not rows.** The 24 Friday windows have 24 binary outcomes. Every settlement-value CI below is therefore about ±0.03–0.15 per contract. Quote-time features are taken from the STEP that placed each order: yes bid/ask, p_up (= controller q), same-side depth, t_in_window. Order age = last_transact − insert. Role is set from inventory just before the fill (or the insert, if unfilled): **ACQUIRE** when the side was ≥ the other side (OPEN/EXTEND), **COMPLETE** otherwise.

## 1. Results on our actual fills (Friday, maker orders)

| slice | value win − px | win − q | q − mid | n / windows |
|---|---|---|---|---|
| filled, all | **+0.011 [−0.022, +0.039]** | −0.000 [−0.038, +0.042] | −0.008 [−0.024, +0.004] | 175 / 24 |
| unfilled, all (would-be) | +0.040 [−0.013, +0.097] | +0.010 [−0.054, +0.074] | −0.001 | 184 / 24 |
| filled ACQUIRE | +0.064 [−0.096, +0.189] | +0.056 [−0.105, +0.184] | +0.001 | 101 / 24 |
| unfilled ACQUIRE | −0.005 [−0.045, +0.039] | +0.006 | −0.001 | 118 / 20 |
| filled COMPLETE | −0.060 [−0.229, +0.104] | −0.071 | −0.019 | 74 / 18 |
| taker fills | +0.017 [−0.18, +0.33] | −0.063 | +0.084 [0.034, 0.170] | 19 / 10 |

Mid markout from the fill price (mid at t+h − px), filled maker:

| role | +10 s | +30 s | +60 s |
|---|---|---|---|
| ACQUIRE (n 101) | +0.005 [−0.013, +0.020] | **−0.010 [−0.046, +0.020]** | −0.014 [−0.067, +0.035] |
| COMPLETE (n 74) | −0.003 | −0.018 [−0.046, +0.014] | −0.003 |

The SD of the per-fill 30 s markout is 0.144. Maker fill rate is 0.49 [0.44, 0.52]. It is 0.46 for ACQUIRE and 0.53 for COMPLETE. Joining at or inside the bid fills 0.48 of the time and resting below the bid fills 0.55 (n 53). There were 4.2 ACQUIRE maker fills per window.

Reading:
- The live conditional-on-fill value is **not** the proxy's −0.042. The point estimate is +0.011 for all maker fills and +0.064 for acquisition fills, but every CI spans 0. The acquisition CI [−0.096, +0.189] is too wide to establish an edge or to rule one out. The owner's objection holds: **the proxy (−0.042) and the unconditional figure (−0.002) are not bounds on the true conditional-fill return.** Live data sits above the proxy and is not distinguishable from 0.
- Live adverse selection on acquisition fills is −0.010 at 30 s. The proxy predicted −0.039 from mid. The live CI [−0.046, +0.020] includes both values, so the data cannot yet reject the proxy.
- Filled versus unfilled: unfilled orders would have been worth more (+0.040 against +0.011), the expected direction of fill selection, but the difference is within noise.

## 2. Chronological holdout (train windows 1–14, test windows 15–24, maker rows with q)

Predictors: market mid, the live model q (p_up), Platt(q) (a = 1.40, b = −0.05, fit on train), isotonic(q) fit on train, and mid + the train fill shift (win − mid on train fills = −0.018).

| test slice | metric | mid | q | Platt q | isotonic q | mid + fill shift |
|---|---|---|---|---|---|---|
| all (100 / 10) | Brier | **0.244** | 0.276 | 0.284 | 0.310 | 0.245 |
| filled (50 / 8) | Brier | **0.249** | 0.276 | 0.282 | 0.297 | 0.249 |
| filled | bias win − pred | +0.000 [−0.06, +0.06] | +0.015 | +0.023 | +0.006 | +0.018 |
| filled ACQUIRE (28 / 8) | Brier | **0.263** | 0.309 | 0.323 | 0.333 | 0.266 |
| filled ACQUIRE | bias | +0.090 [−0.07, +0.21] | +0.109 | +0.119 | +0.104 | +0.108 |
| unfilled (50 / 10) | Brier | **0.240** | 0.277 | 0.285 | 0.322 | 0.241 |

The mid has the best Brier score in every slice. Calibrating q on 14 windows makes it worse: there are too few outcomes and the fit overfits. The fill-conditioned shift is indistinguishable from the mid. There is no evidence that any q beats the mid. This agrees with the offline result in `accum_selection` §6.

Reliability (all windows, filled maker, by q bucket, win − q): the buckets are 0–.2 −0.02, .2–.35 +0.11, .35–.5 −0.11, .5–.65 +0.08, .65–.8 −0.03, .8–1 −0.08. Every bucket CI is about ±0.2–0.4 and spans 0, and there is no monotone pattern. By side, UP is +0.05 and DOWN −0.06. By time, 0–60 s is −0.03, 60–150 s +0.01 and 150–300 s +0.02. Leader is +0.03 and underdog −0.03. None of these differ from 0.

## 3. Reconciling "0.116 / ct q overconfidence" (291b1dd4c, DIAGNOSIS §1)

What was computed (`edge_decomposition.py`, `comp(adm)["calibration_gap_q_minus_qcal"]`):
- **Rows**: 1,777 held-out (438 test windows, 2026-11-17..20) COUNTERFACTUAL side-evaluations that the controller rule would admit: `q − 0.04·(1+4q(1−q))/2 − bid ≥ 0.01`. The set covers filled-proxy and unfilled rows alike.
- **Which q**: the offline BRTI-proxy model probability from `accum_selection/calibrated_ev.py`. It is **not** the live controller's p_up.
- **Comparison**: mean(q − q_cal), where q_cal is the logistic "blend" calibrator (q, mid, t) fit on 655 train windows. This is a model-versus-model gap, **not** model versus outcome.

Corrections:
1. Against realised outcomes, the overconfidence on the same 1,777 rows is **q − win = 0.108 [0.083, 0.134]**. On the 1,463 fill-proxy rows it is 0.148 [0.122, 0.173].
2. It is **selection-conditional** (winner's curse). The rows were chosen because q − bid was large. On all 4,057 fill-proxy rows, q − q_cal = 0.005 and q − win = 0.049. It is not a property of q in general.
3. It does **not transfer to the live q**. On the Friday live maker fills, q − mid = −0.008 [−0.024, +0.004] and q − win = +0.000 [−0.042, +0.038]. On the meas12 admitted adds, q − px was about 0.05, not 0.11.
4. The DIAGNOSIS sentence "0.116 of the 0.106" (the gap larger than the raw edge) is arithmetically right for those rows, but it describes offline-model selection bias. It should not be quoted as live-controller overconfidence. DIAGNOSIS §1 now points here.

## 4. Acquisition, completion and incentives are separate

| component | evidence | per contract |
|---|---|---|
| acquisition (ACQUIRE fills, settlement value vs price paid) | live Friday, n 101 / 24 | +0.064 [−0.096, +0.189]. Not established. |
| completion (COMPLETE fills) | live Friday, n 74 / 18 | −0.060 [−0.229, +0.104] |
| matched-pair economics | Friday windows.csv / 12-09 reports | locked at pair cost < 1. Settled Friday total +$0.0312 over 24 windows |
| verified incentives | venue fees 0 bp maker on every order; no reward or rebate row in any session report or repo ledger | **$0 credited (confirmed)** |

Per-leg values from one window are negatively correlated, because the pair sums to a locked amount. The ACQUIRE/COMPLETE split is an attribution, and the two lines should not be added as independent edges.

## 5. Decision: (b) a bounded live measurement design (no acquisition-code change)

(a) is not supported. No predictor beats the mid on the holdout, and the live acquisition value CI spans 0. A default-off correction cannot be justified by evidence, so none was written.

**Question it resolves.** Is the adverse selection on our maker acquisition fills (i) about 0, as the live point estimate −0.010 suggests, or (ii) about −0.039, as the trade-through proxy suggests? This settles whether the offline −0.042 penalty should be charged in sizing. It is **not** a profitability test. Settlement value per contract has a clustered SD of about 0.5. Detecting +0.02 per contract at 80 % power would take about 4,900 fills, which is infeasible under these limits, and that is stated as such.

**Placed.** No new order types and no limit changes. Orders are the current SHA's maker-only core straddle (OPEN/EXTEND/COMPLETE) and its accumulation adds, as configured now: window loss 0.0807, campaign stopped at the fresh loss room (about 0.24), existing clip, side and unmatched caps, one market, one outstanding order per side, no taker, post-only. A new owner approval for the exact SHA is needed. This document is not an approval.

**Measured per order, from existing logs (no code needed):**
- SUBMIT_EVIDENCE: side, price, qty, reason, quote-time bid/ask/shares, which gives queue ahead (bid_shares when joining the bid), and t_send.
- SESSION_REPORT: venue state, filled_qty, insert and last-transact times, giving time to fill and order age.
- STEP: p_up and mid at the fill +10/30/60 s, using `fill_calibration.py` markout definitions; the role comes from inventory before the fill.
- Settlement: MIDWINDOW_SETTLEMENT plus the venue resolution.
- Unfilled orders: the same features and would-be markout, for fill selection.

**Sample size.** Primary metric: the mean 30 s mid markout from px on ACQUIRE maker fills, with a window-clustered CI. The effective per-fill SD is 0.169, back-solved from the Friday CI. Separating 0 from −0.039 at α = 0.05 two-sided with 80 % power needs n = (2.8 × 0.169 / 0.039)² ≈ **150 acquisition fills**. At the Friday rate of 4.2 per window that is about **36 windows**. At half that rate, about 72. **Stop** at 150 ACQUIRE fills, at 75 windows, or when the campaign loss room is exhausted, whichever comes first, with no automatic relaunch. The worst-case loss is bounded by the existing caps: ≤ 0.0807 per window and ≤ about 0.24 per campaign. Several campaigns would be needed, each approved separately.

**Pre-registered decision.**
- If the CI lower bound is > −0.039, the proxy penalty is rejected. Charge the measured markout instead and rerun the offline sizing with it. This is still not an edge claim.
- If the CI upper bound is < 0, adverse selection is confirmed and the robust penalties stand.
- Otherwise the result is inconclusive and nothing changes.

Secondary (descriptive only): settlement value by role, and filled versus unfilled.

No BRTI lead-lag sweep was rerun.
