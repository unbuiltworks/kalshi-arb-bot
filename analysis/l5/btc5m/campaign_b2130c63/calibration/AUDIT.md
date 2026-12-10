# BTC5m settlement-index alignment and fill-calibration audit (OFFLINE, read-only)
Code: /home/user/wt-allwin @ b2130c63. Scripts: `cal/ext.py` (log parse, 344 deduped rows), `cal/cal.py` (reuses cf.py's fill join), output in `cal/cal_out.txt`.

## 1. Index, strike and timestamp alignment
- **Index**: the venue's own 1-s series `asset-prices/history … BUCKET_1S`. Each value is already the BRTI 60-s average, and only candles with `tickCount==60` are accepted (`src/l5_btc_reference.py:424-462`). The series registry maps BTC5m to BRTI (`src/l5_series_registry.py:105`). There is no exchange proxy and no basis.
- **Strike**: `GET /v1/market/slug/{slug}` → `assetPriceTerms.priceToBeat`. It is checked against `indexSymbol`, `windowStart` (±0.5 s) and the window length (`:167-216`). It is fetched once per market, and the last three are cached (`:464-484`). It was verified only once, on a **15m** market (2026-11-10, `:14-15`). It has never been checked on a 5m market.
- **Settlement bucket**: `settle_bucket = window_end − 1` and `tau = settle_bucket − bucket` (`:324-325`). No code or log compares this bucket with the venue's settled value. **Unverified for 5m.**
- **Timestamps**: `age = now − (bucket+1)` assumes the stamp marks the **start** of the bucket (`:319`). The logged `receive_lag_s` (receipt − (bucket+1)) has a median of **−0.21 s**, p10 −0.70 and min −0.96 (n=299). Buckets mostly arrive *before* their supposed end: either the stamp marks the bucket **end** or the host clock lags the venue by 0.2–1 s, so `tau`/`age` are biased by ≤1 s. `MAX_AGE_S=3`, `CLOCK_SKEW_S=2` (`:73-74`). The bias is small for tau≥60 but not negligible in the last minute, where the sd shrinks to ~0.
- **Model** (`:241-259`, `:300-357`). mean = A + dA·τ′(119−τ′)/120, i.e. a **drift term** of ≈0.49·(R(t)−R(t−60)) for τ≥60. sd = σ·√(τ−34.5). σ is the RMS of 1-s changes in A over 15 min, floored at 3.5e-5·A and **inflated ×1.25** (`:78-79`, `:337`). Docstring/`WINDOW_S=900` still describe 15m; the 5m runner passes 300 (`:378`).

## 2. Probability decomposition
The fill and step tables carry `p_up` but **not** distance, σ or dA. Those appear only in the log `late` blocks: 299 rows, all τ<60, ~3 per window. So the split uses z=Φ⁻¹(q), which already contains distance, drift and vol.
- **Vol scale**: across all 750 decision steps (32 windows), logit(y)~z has slope 2.07 (≈1.7 means calibrated), so unconditionally the model is slightly *under*-confident, consistent with the ×1.25 inflation. On fills the slope is 1.53, close to calibrated. **Vol is not the main error.**
- **Time left**: the model loses to mid in every bucket. The gap is largest at τ<60 s (Brier 0.199 vs 0.151, n=20), where the timestamp and averaging issues in §1 matter most.
- **Disagreement with mid** (fills, own side) is where the error is:

| q−mid | n | mean q | mid | win rate |
|---|---|---|---|---|
| < −0.05 | 48 | .522 | .635 | .646 |
| 0…+0.05 | 51 | .449 | .422 | .333 |
| > +0.10 | 27 | .426 | .248 | **.148** |

When the model is most bullish relative to the book on the side we are buying, it is most wrong. The book already priced what the model thinks it knows. This is adverse selection; the drift term and ≤1 s staleness are plausible sources. Mid has a fill slope of 0.99: it is calibrated on fills.

## 3. Chronological held-out comparison
Expanding window: fit on all earlier windows, score the next one, first 8 windows burn-in. L2 logistic with λ=1 shrinking toward p=mid, fixed in advance and not tuned. Features: logit(mid); z; time left and z·√(τ/300); signed book imbalance (top-of-book shares). 95% CIs from a window-cluster bootstrap.

**Fills** (n=120 test / 21 windows):

| predictor | Brier | LL | ΔBrier vs mid [CI] |
|---|---|---|---|
| mid | .2320 | .665 | – |
| model | .2528 | .715 | +.021 [+.004,+.048] |
| logit(mid) recal | .2469 | .740 | +.015 [−.006,+.041] |
| mid+z | .2506 | .748 | +.019 [−.005,+.047] |
| mid+z+time | .2510 | .753 | +.019 [−.005,+.049] |
| mid+z+time+imb | .2534 | .766 | +.022 [−.006,+.054] |
| mid+imb | .2494 | .752 | +.017 [−.008,+.047] |

**All steps** (n=518 / 24 windows): mid .1657. Model +.011 [−.004,+.023]. mid+z+time +.018 [+.002,+.036], significantly *worse*. The other candidates are +.015 to +.018.

**Verdict: nothing beats the midpoint.** The live model is significantly worse than mid on fills. Every regularized candidate, including plain recalibration of mid, is also worse out of sample. No feature adds information over mid.

## 4. Missing data and proposed collection
On 21 windows the SE of ΔBrier is ≈0.013. Detecting a real gain of 0.01 (80% power, α=.05) needs ≈**280 windows**; a gain of 0.005 needs ≈**1,100**. Live fills come at ~6/window, so a fill-conditional sample needs ~1,700–6,600 fills. Bounded probes cannot supply that; the public trade tape can stand in (a resting bid fills when a taker sells into it).

**Proposal: read-only, no credentials, extending the existing recorder service and nothing that trades.** Run 24/7 on every BTC5m window, 288 windows/day, so **4 days ≈ 1,100 windows**. Per window and per second, log:
1. The index candle (timestamp, close, tickCount) with local receive time and RTT, plus a venue server `Date` header to settle the start-vs-end stamp question.
2. The strike record (`priceToBeat`, windowStart/End, indexSymbol, fetch time).
3. The top-5 book with sizes and the venue sequence/timestamp.
4. Public trades (price, size, aggressor side, venue timestamp).
5. The full estimate: distance, dA, σ, σ_used, sd, z, τ, p_up, p_up_corrected.
6. After close, the venue's **settled value and outcome**, so A(window_end−1) can be checked against it exactly.

Pre-register now: same expanding-window logistic, mid baseline, trade-conditional rows. No model change until (6) confirms the settlement bucket and a candidate beats mid with a CI excluding 0.
