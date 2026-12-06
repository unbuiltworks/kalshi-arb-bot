# BTC5m joint opening-plan valuation: pre-registration (6 Dec 2026)

**Status.** Written and pushed BEFORE any alternative opening plan was simulated. Only the deployed plan (LIVE) has been run in the simulator, to calibrate it against what actually happened. Research only: no Railway write, deploy, arming or order.

**Labels.** Every plan figure below will be a REPLAY counterfactual (controller-in-the-loop simulation on logged books, priced at venue outcomes). It is not shadow, live or realized P&L.

## 1. Question

The deployed controller opens every window the same way: a straddle at each side's bid, clip $0.05 on the dearer leg (pair cost 0.98–0.99). Prior overlays (P1–P4) started after the first fill. This study starts **before the first order**: given what is observable before submit, which opening plan (including HOLD) has the highest value of the **whole paired plan**, including the residual and the subsequent path, and is any of them positive?

## 2. Data (actual order attempts)

- 122 current-build live windows: the 98 windows of the 131-window study from 2026-12-04 1405z (1505z and 1800z campaigns, R1 0230z–0425z, the 1500z–1655z lock-and-grow A/B; one window with no fill) plus the 24 guard A/B windows 2200z–2355z. 1,908 placed orders, 953 filled; 376 orders placed while flat, 164 filled.
- The capital/return decomposition of the same windows (net-per-dollar brief, kept as the primary metric): `reports/evidence/btc5m_net_per_dollar_20261206/decomp_out.txt`. Headline: $21.08 deployed, settled −$0.2261, **−1.07 c per $**. By role, mid markouts at fill are ≈ 0 for every class; on a sequence basis (a lot plus the completions it received), **opening sequences +0.44 c/$ [−3.6, +1.7]** and **trajectory-extension sequences −2.83 c/$ [−5.4, −1.4]** (FIFO; LIFO gives +0.22 and −2.68).

## 3. Simulator (CLS) and its calibration (done before this pre-registration)

`scripts/l5_btc5m_eval/opening_plan/cls.py`: the release controller `decide()` of `8f2cbe6f6` (read-only) is stepped on every logged STEP of each window with simulated inventory and resting orders, under the reconstructed live configuration (`ctl.py`).

Fill model, all calibrated on the actual attempts (`fillcal.py`, `open_joint.py`):
- order live from the next STEP; cancelled orders fillable for one more STEP (cancel→ack 0.17 s median);
- level CLEARED from a book that displays us → fill at our limit, except touch orders dead with the measured probability (0.497 if cleared at the next STEP, 0.386 later), deeper orders 0.064, improving orders 0;
- otherwise per-STEP hazards by queue position (touch 0.234, 1 tick behind 0.220, 2–4 behind 0.162, 5+ behind 0.021), scaled to live orders by the measured 32.5% post-only rejection;
- **opening legs are drawn JOINTLY** when one side's level cleared and the other is behind (the state of 174 of 195 opening STEPs): none 0.437 / one side 0.385 / both 0.178;
- taker (completion-only, as permitted now) at the next STEP's ask with fee 0.11·p(1−p); maker fee 0; **rewards and rebates 0** (none source-confirmed for BTC5m);
- 50 submissions per window, no decisions at t ≥ 270 s, all cancelled at t ≥ 280 s;
- common random numbers across plans (seed per window × run).

Calibration of LIVE (20 seeds, `baseline_check_out.txt`):

| | Actual | CLS |
|---|---|---|
| Net per window | −0.00185 | −0.00156 |
| Net per $ | −1.07 c | −1.03 c |
| Capital per window | 0.1728 | 0.1518 |
| Fills per window | 7.90 | 5.79 |
| Opening outcome: both / UP only / DOWN only / none | 35.2 / 42.6 / 21.3 / 0.8% | 36.3 / 31.6 / 31.1 / 1.0% |

The CLS is **optimistic by 0.00029 per window and 0.04 c per $**; that bias is subtracted in pass check 2. Per-window correlation of net with actual is 0.51.

## 4. Plans (opening only; the LIVE parameters apply as soon as anything is held)

| Plan | Opening orders |
|---|---|
| HOLD | none this window |
| LIVE | straddle at each side's bid, clip $0.05 (deployed) |
| X2 | LIVE with clip $0.10 (first leg ≤ $0.10 = the unmatched cap) |
| BELOW1 | both legs 1 tick below each side's bid (pair ≈ 0.97) |
| BELOW2 | 2 ticks below (pair ≈ 0.95) |
| BELOW2_X2 | BELOW2 with clip $0.10 |

All within the existing limits (side $0.30, unmatched $0.10, window loss $0.20, completion pair cost ≤ 0.96, completion-only taker). No limit is loosened.

**Pre-submit state:** skew = |UP mid − 0.5| at the first armed STEP with a two-sided book; cells S0 [0, 0.10), S1 [0.10, 0.25), S2 [0.25, 0.50]. Nothing observed after submit is used.

## 5. Rule (fitted on training only)

- **Training:** the first 49 of the 98 S97 windows by time (2026-12-04 1405z …).
- For each plan × cell: the **joint outcome table** (P(NONE / FAV_ONLY / DOG_ONLY / BOTH) and mean whole-window net given each outcome) and the plan's mean net per window = Σ P × V. Leg EVs are never summed separately and ex-post matched profit is not used.
- Per cell: open with the plan of highest mean net per window (ties → LIVE). HOLD only if every plan's mean is ≤ 0.
- **Test (out of time):** the other 49 S97 windows + the 24 NAVD windows (73). NAVD24 is also reported alone as the latest campaign.

## 6. Metrics

Rule vs LIVE on the same windows and random numbers: net per window (paired, window-clustered bootstrap, 5,000 draws), **net per $ deployed** (ratio, window-clustered bootstrap of the difference), capital per window, matched and residual per window. Equal-volume control: the rule's test plan mix assigned to test windows at random (200 draws).

## 7. Pass bar (all must hold, on TEST)

1. Δ net per window (rule − LIVE) > 0 with 95% CI lower bound > 0.
2. Rule net per window > 0 **and** net per $ > 0 after subtracting the CLS optimism (0.00029/window, 0.04 c/$). A plan with negative modeled EV is not promoted.
3. Not a proportional shrink: Δ net per $ > 0, and the rule beats ≥ 90% of the equal-volume controls.
4. Δ net per window ≥ 0 in both test sub-splits (S97 second half; NAVD24).
5. Robustness: with the unscaled hazards (`CLS_REJ=0`, the pessimistic fill model), Δ net per window > 0 at the point estimate.

PASS → implement the rule as ONE default-off controller option (env flag, byte-identical when unset), regression tests, parity, safety checks, and a NOT AUTHORIZED 12-window package. FAIL → report the numbers, implement nothing, list the next hypothesis.

## 8. Frozen files

SHA-256 (first 16 hex) at pre-registration: `cls.py` 31ca537bed85b34d, `ctl.py` 166cf6327f773e0f, `plans.py` 246dcd8e36da33dd, `fillcal.py` d8acd9fa6054ce93, `open_joint.py` a3fb8834b4a3b613, `baseline_check.py` d6a7443f9e550579, `net_per_dollar/data.py` 25573ae0d52842ca.

Command: `python3 -I scripts/l5_btc5m_eval/opening_plan/plans.py /home/user/wt-navd --seeds 20 --boot 5000 --ctrl 200 --json reports/evidence/btc5m_opening_plan_20261206/plans.json`; robustness: the same with `CLS_REJ=0`.
