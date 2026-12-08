# BTC5m fair-value model: comparison against the book mid (2026-12-08)

Offline only, base `c4565cbc`. No `src/` change, nothing enabled, deployed or armed. Only aggregates are recorded here. The scripts read local inputs from `$L5_ACCUM_DATA`: recorder tapes, the lane's own STEP logs and session reports. None of these are committed. `fetch.py` pulls the public, free, unauthenticated venue index and market records.

## 1. How p_up is computed today
- **Code path.** `src/l5_btc_reference.py::probability_up` produces the value, through `Reference.estimate` (runner `p_fn`). `l5_btc5m_controller.p_up_from_spot` is a separate helper and is not on this path.
- **Price source.** The venue's own settlement series: `GET /v1/asset-prices/history?assets=crypto:btc&bucket=ASSET_PRICE_BUCKET_1S`. Each value is CF Benchmarks BRTI averaged over 60 s (tickCount 60).
- **Strike.** `GET /v1/market/slug/{slug}` → `assetPriceTerms.priceToBeat`, with indexSymbol BRTI.
- **Time left.** windowEnd − 1 − bucket.
- **Vol.** Realized vol of the same index, from 1-minute changes over 900 s. It is floored at 3.5e-5 relative and multiplied by 1.25.
- **Mean.** A(t) + dA·τ'(119−τ')/120, the catch-up of the raw index over its average.
- **Late variance.** Linear-ramp late variance unless `L5_BTC_REF_LATE_VARIANCE=EXACT`.
- **Staleness.** Index age at decision: median 0.70 s, max 1.73 s (62 late STEP records).
- **p_reason.** 1200 of 1238 STEPs on 12-08 have a p_up. The other 38 are `STRIKE_NOT_FETCHED_YET`, in the opening seconds.
- **Settlement index check (owner safeguard).** The market description says it settles on BRTI, using the simple average of 60 prices in the last minute before the start and the end of the window. Across every resolved 5m market (288 on 12-04, 273 on 12-08), the venue index bucket at windowStart−1 equals `priceToBeat`, and the bucket at windowEnd−1 equals `settlementPrice`. There were 0 mismatches. **The model already reads the true settlement index. No proxy is used, so there is no basis.**
- **Reproduction.** A reimplementation fed the fetched series reproduces the logged p_up (median |Δ| 4e-5, p90 0.02 from 1 s timing).

## 2. Estimators
- **a.** existing p_up
- **b.** book mid
- **c.** clean model: a driftless normal on the 60 s-average settlement value. It keeps the averaging catch-up term (dropping it is clearly worse), uses exact late variance, and takes σ = realized index vol with no floor or inflation, scaled by k. k = 0.9 was fitted on 12-04.
- **d.** logit blend w·c + (1−w)·mid, with w fitted on train.
- **d2.** the same blend with a in place of c.

Split is chronological. Train: 12-04 STEP books plus 12-08 before 17:00Z. Holdout: 12-08 from 17:00Z. Outcomes come from the venue's settlementPrice ≥ priceToBeat.

## 3. Results
### Index only, all windows (no book needed)
| | 12-04 (train) Brier / LL | 12-08 (holdout) Brier / LL |
|---|---|---|
| a existing | 0.1380 / 0.4157 | 0.1431 / 0.4258 |
| c clean k=0.9 | 0.1356 / 0.4077 | 0.1421 / 0.4223 |

The clean model is slightly better than the existing one as a pure index forecaster.

### Against the book (rows with a mid)
| set | n steps / windows | a existing | b mid | c clean | d blend |
|---|---|---|---|---|---|
| train | 2010 / 49 | 0.1719 | **0.1606** | 0.1703 | 0.1606 (w=0) |
| holdout, all | 2288 / 33 | 0.2101 | **0.1972** | 0.2162 | 0.1972 (w=0) |
| holdout, decision STEPs | 781 / 18 | 0.2195 | **0.2051** | 0.2279 | 0.2051 |
| all 12-08 decision STEPs (README set) | 926 / 22 | 0.2033 | **0.1885** | 0.2085 | 0.1885 |

**Fitted blend weight.** The blend weight on the model is **0.00**, for both a and c. The model adds no information beyond the mid.

**Holdout paired window bootstrap**, Brier(est) − Brier(mid):
- a: +0.0129, 90% CI [+0.0068, +0.0191]
- c: +0.0189, 90% CI [+0.0087, +0.0294]

**Holdout Brier by time in the window.**

| time in window | a existing | b mid | c clean |
|---|---|---|---|
| 0–60 s | 0.258 | 0.252 | 0.266 |
| 60–150 s | 0.226 | 0.211 | 0.234 |
| 150–240 s | 0.169 | 0.156 | 0.172 |
| 240–300 s | 0.135 | 0.119 | 0.144 |

**Holdout Brier by mid price.**

| mid price | a existing | b mid | c clean |
|---|---|---|---|
| <0.2 | 0.135 | 0.104 | 0.132 |
| 0.2–0.4 | 0.265 | 0.264 | 0.280 |
| 0.4–0.6 | 0.260 | 0.248 | 0.268 |
| 0.6–0.8 | 0.237 | 0.219 | 0.243 |
| ≥0.8 | 0.079 | 0.067 | 0.075 |

Mid is best or tied in every bucket.

### Why (diagnostic only, uses future data)
This test shifts the index the model sees forward in time and compares it with mid's Brier of 0.1801:

| index shift | clean model Brier |
|---|---|
| none (real time) | 0.1947 |
| +10 s | 0.1824 |
| +30 s | 0.1618 |

**The book leads the published 60 s-average index by roughly 10–15 s.** The market prices off raw, real-time BTC. Our input is an average, published once a second, and the catch-up term recovers only part of the lag. This is an information disadvantage, not a vol or calibration bug.

**Free real-time proxies were blocked by the network policy:** api.binance.com, data-api.binance.vision, api.exchange.coinbase.com and api.kraken.com. No workaround was attempted.

### Fill-conditional value
These are calibrated at-bid fills: an order at the step best bid, filled on an at-or-through print. That is the model from `continuous_accum_20261208` (holdout 31/33). The model is applied every 5 s to both sides of 58 tape windows. "Value − price" is the realized settlement value minus the fill price.

**Holdout (≥17:00Z): 2549 fills, 33 windows.**

| | n | settle | m5 | m60 |
|---|---|---|---|---|
| all fills | 2549 | −0.0033 (se 0.009) | −0.0026 | −0.0041 |
| a: edge>0 selected | 1312 | −0.0182 | | |
| a: not selected | 1237 | +0.0126 | | |
| c: edge>0 selected | 1343 | **−0.0462** (se 0.012) | −0.0002 | −0.0133 |
| c: not selected | 1206 | **+0.0446** | | |
| c: edge>0.02 selected | | −0.0590 | | |

- **Correlation of edge with realized value:** a −0.026, c −0.093.
- **Per window, selected minus window mean:** a −0.024 (33 windows), c −0.038 (33 windows).
- **Mid.** Edge versus mid is always the half-spread, so mid selects everything.

**Train (<17:00Z).**
- c selected +0.013, not selected −0.015, per window +0.013.
- a selected +0.001, not selected −0.003, per window −0.009.
- The train-period sign of c's selection effect **reverses** on holdout.

**Live fills (225, 12-04 and 12-08, estimator at the last STEP before the fill).**
- a: selected +0.000, rejected +0.034.
- c: selected +0.008, rejected +0.020.
- All fills: +0.012.

## 4. Verdict: use mid
- No estimator beats mid on holdout.
- The model edge signal **adversely** selects fills: when the index model disagrees with the book, the book is right.
- Nothing is implemented behind a flag. The pre-registered condition (beats mid AND positive fill-conditional value) is not met.

**Implications for the controller:**
- p_up feeds the Win-Win fair band and the payoff sizer's edge (`PAYOFF_NO_QUANTITY:...negative_edge`). A FV that disagrees with the book is a lagged FV. Gating or sizing on (p_up − price) tilts toward the stale side.
- The neutral reference is the book mid. Against mid, a maker bid's edge is only the half-spread minus adverse selection. On holdout, adverse selection consumes it fully: calibrated at-bid fills settle at −0.003 and m60 is −0.004.
- Economics therefore have to come from spread capture, pair completion below cap, and credited rewards and rebates. Directional FV selection is not a source.
- If a FV is wanted, mid is the one to use. The 0.2–0.4 bucket is mildly under-priced on holdout (pred 0.315, observed 0.462), but that is not significant.
- Beating mid would need a raw real-time BRTI-constituent feed. That is blocked here, and it would be a latency race, not a model fix.
