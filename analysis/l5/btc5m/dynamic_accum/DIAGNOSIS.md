# BTC5m dynamic accumulation: why robust sizing zeroes every add, and whether any edge exists

Branch `dev/l5-btc5m-dynamic-accum`, based on `8b953f75`. This work is offline only. Nothing was deployed, armed or changed on Railway. Labels follow CLAUDE.md. Every number here is MODELED or COUNTERFACTUAL. None of it is realized.

- Script: `edge_decomposition.py`
- Output: `EDGE_DECOMPOSITION_RESULT.json`
- Data: the 1,093-window set of BRTI 1 s data and recorder 2 s quotes (2026-11-17..20). It uses the same loader and the same chronological 60/40 split as `accum_selection/calibrated_ev.py`, and only the **438 test windows** are scored. Each evaluation (t = 30..240 s) and side is a hypothetical maker BUY at that side's bid. That gives 5,253 side-evaluations.
- CIs: 95 % window-bootstrap. They are written as point [lo, hi].

## 1. Penalty decomposition

The robust edge in dynamic sizing (`src/l5_btc5m_dynamic_sizing.py`) is:

`robust = (q − px) − maker fee (0) − adverse 0.02 − 0.10·sqrt(q(1−q))`

The controller admits an add (`_accumulate`) when:

`q_fill − px ≥ 0.01`, where `q_fill = q − 0.04·(1+4q(1−q))/2`

**meas12 placed adds** (ADD_AUDIT §6): the uncertainty term is about 0.045–0.048 per contract and the adverse term is 0.02, so the two together cost about 0.066–0.068 per contract. The controller's own haircut is 0.036–0.038 per contract. The raw edge q − px on the 5 adds was 0.05–0.06. So robust edge = raw edge (≈0.05) − 0.067 ≈ −0.016..+0.0002, which reproduces the audit. Time factor, inventory factor, depth and loss room were not the binding stages. The edge ratio clamped to 0 first.

**Overlap.** The controller haircut (≈0.036) and dynamic sizing's adverse + uncertainty terms (≈0.065) are two proxies for the same thing: q overstating the true probability on the rows where it fires. They are not independent costs. Stacked on the same order they would charge about 0.10 per contract. Dynamic sizing applies its own terms to raw q, not to q_fill, so the live path does not actually stack them. The fee is 0 (maker, venue-confirmed). The inventory and risk terms are multiplicative and did not bind.

**Measured on held-out data: are the penalties too large?** No. They are too small. On the 1,777 test rows the controller would admit (EV ≥ 0.01):

| component (per contract) | point [95 % CI] |
|---|---|
| raw edge q − px | +0.106 [0.103, 0.109] |
| controller haircut | 0.036 |
| adverse + uncertainty (dynamic sizing) | 0.020 + 0.0445 |
| robust edge (model) | +0.0415 [0.039, 0.044] |
| calibration gap q − q_cal (blend calibrator fitted on train) | **0.116** [0.113, 0.120] |
| half-spread mid − bid (genuine maker capture) | 0.006 |
| **realised value, unconditional (win − px)** | **−0.002 [−0.029, +0.024]** |
| **realised value, conditional on fill-proxy** (n=1,463) | **−0.042 [−0.067, −0.016]** |
| 30 s mid markout, conditional on fill | −0.039 [−0.046, −0.031] |
| model error, win − q, conditional on fill | −0.148 [−0.173, −0.122] |

**Correction (see FILL_CALIBRATION.md §3):** 0.116 is mean(q − q_cal) on the 1,777 admitted offline rows, a model-vs-calibrator gap of the offline BRTI-proxy q under selection; vs outcome it is q − win = 0.108 [0.083, 0.134]. It is not a measured overconfidence of the live controller q (Friday live fills: q − win = 0.000 [−0.042, +0.038]), and the fill-proxy figures are not bounds on true conditional-fill value.

The raw "edge" that admits these rows is almost entirely model miscalibration: 0.116 of the 0.106. The calibrated q is essentially the market mid (see accum_selection §6). Once that is removed, the only genuine source of edge is the 0.006 half-spread. Conditioning on a fill then takes away about 0.04 more, which is adverse selection. The penalties are not double-counted against a real edge. Together they are still smaller than the measured shortfall: about 0.065 charged against about 0.15 between q and the realised outcome among filled rows.

**Fill-proxy caveat.** A "filled" row here is one where the bid traded through within 30 s. By construction that selects downward moves, so the conditional figure is pessimistic. The true conditional-on-fill value lies between the unconditional −0.002 and the proxy's −0.042. **Neither bound is positive.** The live meas12 fills agree in direction: 2 of the 4 fills were negative at fill on the controller's own measure, and the marginal add contribution was +$0.0043 MODELED over 4 fills.

## 2. Is there any held-out positive conditional-on-fill edge? (filled rows, value per contract)

| slice | point [95 % CI], n |
|---|---|
| robust edge > 0 | −0.042 [−0.070, −0.012], 1,173 |
| controller EV ≥ 0.01 | −0.042 [−0.067, −0.016], 1,463 |
| controller EV + guard (mid ≥ 0.35) | −0.045 [−0.081, −0.010], 488 |
| calibrated EV > 0.01 | −0.043 [−0.077, −0.009], 1,726 |
| leader (mid ≥ 0.5) | −0.033 [−0.063, −0.002], 1,915 |
| underdog (mid < 0.5) | −0.045 [−0.073, −0.018], 2,142 |
| robust edge 0.05+ (top bucket) | −0.027 [−0.068, +0.018], 508 |
| mid 0.65–0.8 / 0.8–1 | −0.020 [−0.067, +0.028] / −0.019 [−0.064, +0.025] |
| time 0–90 / 90–150 / 150–240 s | −0.034 / −0.035 / −0.047, all CIs < 0 |

No bucket of any ex-ante score has a point estimate above zero. Higher model edge does not mean higher realised value: the buckets are not monotone.

**Verdict: there is no credible positive conditional-on-fill acquisition edge.** This holds for raw, robust, calibrated and guard-filtered selection. Robust sizing returns zero because it is roughly correct: the conservative terms are, if anything, too small.

## 3. Underdog guard vs a marginal-portfolio-EV criterion

On filled rows, the guard-admitted adds score −0.045 [−0.081, −0.010]. The calibrated-EV adds score −0.043 [−0.077, −0.009]. In the earlier held-out test (`accum_selection` §6), calibrated EV − guard was [−13.96, +5.13] in total. Held-out evidence does **not** show better economics from replacing the guard, so it was **not replaced**. The guard stays as loss reduction, not as a profit rule.

## 4. Implementation decision

Task 3 was conditional on a credible positive edge. That edge does not exist, so **no dynamic OPEN/EXTEND/COMPLETE sizing code was written**, and no controller code changed on this branch. Turning on larger, repeated same-side adds now would be relabelling a −0.002..−0.04 per contract acquisition as "dynamic accumulation".

**Blocker:** we have no ex-ante signal that predicts BTC5m outcomes beyond the market mid. A maker bid at the touch earns about 0.006 of half-spread and then loses about 0.04 to adverse selection when it fills. The only measured positive component of the system is locked pair economics, meaning completion at a pair cost ≤ 0.96, of +$0.003–0.01 per window on meas12. That is pair trading, and it should be reported as pair trading.

What would unblock it, each item needing new evidence and not a rerun:
1. A predictor that beats the mid on held-out Brier score (for example order-flow or cross-venue lead). BRTI lead-lag has already been tested and rejected.
2. Credited liquidity rewards or rebates large enough to cover about 0.04 per contract conditional on a fill. Today $0 is credited.
3. Queue-position evidence that our fills are better than the trade-through proxy. This needs live fill tapes with queue data, which are not in the repo.

## 5. Risk limits for a $10 gross acquisition budget per window (PROPOSAL only, not approved, not applied)

These limits would apply only if one of the unblockers above changes the verdict. They should be measured against a pair-only control.

| limit | proposal |
|---|---|
| gross acquisition per window (fills + resting commitments + fees) | $10.00 |
| clip per order | $0.50 (≤ 5 % of budget; frequency before size) |
| max same-side adds per window | 6 |
| max residual / unmatched notional at any time | $2.00 |
| worst-case settlement loss per window (window loss) | $1.50 |
| campaign loss (stop, no auto-relaunch) | $4.50 (3 × window loss) |
| live orders | 2, maker-only, no taker |
| no new add after | t = 240 s; stale p/book > 10 s → zero size |

**Recommendation: a live accumulation campaign is not justified on the current evidence.**
