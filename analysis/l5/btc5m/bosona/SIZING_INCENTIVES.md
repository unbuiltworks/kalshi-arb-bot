# Bosona / almach: 2,044-interval coverage, sizing, screenshot window, incentives (2026-12-12, OFFLINE)

**Labels.** Wallet figures are OBSERVED public activity of third-party wallets on Polymarket *international* (`bosona` 0xc2ad…40ed, `almach` 0x3725…ad88). They are not our P&L, not a verified private strategy and not a promotion gate. L5 figures are our logged live fills (lane oracle, UNVERIFIED). Every Grok figure is an unverified lead. **Units:** *total* = sum over the intervals named; */window* = total / traded windows; */share* = per contract; */fill* or */cluster* = mean per row or cluster. CIs are 95% hour-block bootstrap (B = 1000, seed 7, `extended.boot`). Nothing was deployed, armed or posted; no credentials were used; no controller code changed.

Scripts: `tools/fetch_raw.py` (time-bounded cursor pages), `tools/fetch_aux.py`, **`tools/sizing_incentives.py`** (all tables in sections 1, 2 and 5; it imports `tools/extended.py`, so the ledger rules are unchanged: FIFO per lot, merge = cash once, payout from official gamma `outcomePrices`). Hashes of every new raw page: **`RAW_MANIFEST_SIZING.json`** (8 activity manifests, 2,771 gamma/tape files, 12 incentive page/manifest files and 8 leaderboard responses); the 12-07 23:00Z to 12-12 02:30Z pages stay in `RAW_MANIFEST_EXTENDED.json`.

## 1. Coverage

| item | bosona | almach |
|---|---|---|
| new activity fetch (one day per request, 12-04 23:00Z to 12-07 23:00Z, plus 12-12 02:30-06:00Z) | 23 pages, 21,594 rows | 23 pages, 22,102 rows |
| oldest row per day request vs start | 23:00:13, 23:00:03, 23:00:05 (**every request reached its start**; last page `has_more` = false) | 23:00:07, 23:00:07, 23:00:04 |
| interval grid | **2,044 consecutive BTC5m starts, 2026-12-05 00:00Z to 12-12 01:55Z** | same |
| traded / no-trade intervals | **1,962 / 82** | **1,921 / 123** |
| incomplete intervals (unresolved outcome, or tape last page `has_more`) | **0** | **0** |
| official outcome | gamma `outcomePrices`, 2,022 of 2,022 BTC5m markets resolved | |
| REDEEM cash = remaining winners | 1,251 of 1,253 | 1,200 of 1,202 |
| row types (all markets, 12-05 to 12-12) | TRADE 35,850 (no SELL), REDEEM 4,671, MERGE 1,328, MAKER_REBATE 8, TAKER_REBATE 8, **REWARD 0** | TRADE 35,700, REDEEM 4,602, MERGE 1,320, rebates 8 + 8, REWARD 0 |
| visible taker fee rows (usdc ≠ size × price) | 303 of 24,467 BTC5m trade rows | 271 of 24,377 |

**Correction to EXTENDED.md.** On the same pages, the 12-08 00:00Z to 12-12 01:55Z range now gives Bosona **1,109 windows, +9,230 $** (EXTENDED.md: 1,101, +8,719). The per-day figures for 12-08 to 12-11 are identical. The difference is entirely in 12-12 00:00-01:55Z: the earlier run's last resolved window was 01:10Z (cumulative +8,718.7 at window 1,101), because the later gamma outcomes were not yet available. Its "01:55Z" end was nominal.

## 2. Economics over 2,044 intervals (OBSERVED)

| | bosona | almach |
|---|---|---|
| net total $ | **+10,530** [-1,622, +22,943] | **+8,216** [-5,239, +20,727] |
| net /window $ | +5.37 | +4.28 |
| capital: gross buy cost total $ / ROI | 582,643 / **+1.8%** [-0.3, +4.0] | 555,824 / +1.5% [-0.9, +3.8] |
| capital: median / max window cost $ | 157 / 4,683 | 150 / 3,893 |
| matched (FIFO) total $ | +18,653 [7,646, 29,039] | +19,429 [7,747, 30,498] |
| residual (FIFO) total $ | -7,540 [-18,541, +3,632] | -10,662 [-20,951, -547] |
| dual / one-sided windows: n, net total $ | 1,294 +19,623 / 668 -9,092 | 1,257 +14,404 / 664 -6,189 |
| matched profit /matched share; mean FIFO matched cost | 0.050; 0.950 | 0.053; 0.947 |
| matched cost p10 / p50 / p90; share > 1.00 | 0.53 / 0.98 / 1.41; **44.2%** (-37,644 $ on those pairs) | 0.52 / 0.96 / 1.42; 41.9% |
| residual recovery (payout / residual cost) | 0.967 | 0.949 |

**Daily (UTC; total $ per day):**

| day | bosona windows | net | cost | ROI | matched | residual | max window cost | almach net | almach ROI |
|---|---|---|---|---|---|---|---|---|---|
| 12-05 | 288 | **-1,977** | 185,669 | -1.1% | -8,095 | +6,460 | 4,683 | -3,105 | -1.6% |
| 12-06 | 285 | +3,216 | 70,316 | +4.6% | +4,667 | -1,398 | 1,746 | +2,522 | +3.5% |
| 12-07 | 280 | +61 | 70,806 | +0.1% | +3,118 | -2,998 | 1,918 | +738 | +1.3% |
| 12-08 | 276 | +1,584 | 66,475 | +2.4% | +5,485 | -3,853 | 1,487 | +2,888 | +4.9% |
| 12-09 | 278 | +657 | 71,391 | +0.9% | +3,528 | -2,847 | 1,994 | -330 | -0.5% |
| 12-10 | 273 | **+6,626** | 62,953 | +10.5% | +6,909 | -244 | 2,549 | +3,854 | +6.1% |
| 12-11 | 261 | +562 | 50,993 | +1.1% | +2,926 | -2,348 | 1,747 | +754 | +1.7% |
| 12-12 (to 01:55Z) | 21 | -198 | 4,039 | -4.9% | +115 | -311 | 1,110 | +895 | +19.9% |

**6-hour blocks** (bosona net total $; 29 blocks): 12-05 +1,033 / -135 / **-3,732** / +857; 12-06 +891 / +580 / +658 / +1,088; 12-07 +1,757 / -176 / -779 / -741; 12-08 -526 / +263 / -167 / +2,015; 12-09 +196 / -1,269 / +1,607 / +122; 12-10 +1,600 / +594 / +2,239 / +2,192; 12-11 -297 / +972 / +391 / -504; 12-12 00 -198. 18 of 29 positive; almach 18 of 29. 12-05 is a different size regime (2.6x the cost of any later day): matched was **-8,095** and residual +6,460, so Bosona lost on its pairs that day.

**Chronological holdout** (grid split at 2026-12-08 13:10Z; 1,022 intervals each):

| | bosona early | bosona late | almach early | almach late |
|---|---|---|---|---|
| traded windows | 1,002 | 960 | 988 | 933 |
| net total $ [CI] | **+892** [-7,733, +9,467] | **+9,639** [+307, +17,804] | +144 [-9,380, +8,946] | +8,072 [-2,271, +16,861] |
| ROI [CI] | +0.2% [-2.0, +2.6] | +4.5% [+0.2, +8.3] | 0.0% [-2.6, +2.6] | +3.9% [-1.1, +8.2] |
| matched / residual total $ | +1,645 / -290 | +17,008 / -7,250 | -296 / +877 | +19,725 / -11,539 |
| matched /share [CI] | 0.008 [-0.039, +0.052] | 0.111 [0.080, 0.140] | -0.001 [-0.046, +0.042] | 0.128 [0.086, 0.167] |
| mean FIFO matched cost | 0.992 | 0.889 | 1.001 | 0.872 |
| excursion /matched share [CI] | +0.025 [-0.008, +0.060] | +0.095 [0.066, 0.125] | +0.011 [-0.023, +0.046] | +0.121 [0.081, 0.156] |
| P(complement); t to complement median | 0.71; 98 s | 0.61; 96 s | 0.69; 88 s | 0.61; 96 s |
| median window cost $ | 199 | 118 | 202 | 113 |

**The edge does not hold out.** In the earlier half, both wallets break even. Their matched margin is about zero (pair cost about 0.99-1.00), and excursion is not distinguishable from zero. Everything that EXTENDED.md attributed to the mechanism (matched about 0.10-0.12 per share, about 85-90% of it excursion) comes from the later half, where the same behaviour (same time to complement, about 96 s) was paid. The same pattern with the same timing gives zero in one half and +4% ROI in the other. That is consistent with a regime-dependent variance trade, not a stable rule.

## 3. Sizing (fills only)

**Cluster rule.** Consecutive BUY rows of one wallet in one window with the **same outcome and the same price**, each within **3 s** of the previous row of the cluster, form one cluster. A cluster is a proxy for one resting order or event, not an order id. The count is insensitive above 3 s. Bosona: 24,467 rows -> 15,648 / 15,055 / **14,315** / 14,271 / 14,198 clusters at 0 / 1 / 3 / 5 / 10 s (almach 24,377 -> 14,152 at 3 s), so 1.7 rows per cluster.

**Grok per-price-bin means** (lead: shares 68/41/43/40/52/80, $ 1.60/3.17/6.53/12.21/26.31/67.52 over 8,392 fills). Its bins are not stated. Bins 0-.05 / .05-.10 / .10-.20 / .20-.40 / .40-.60 / .60-1 reproduce its implied mean prices (0.024 … 0.84):

| bin | Grok sh / $ | bosona last 8,392 rows: mean sh / $ | bosona all 24,467 rows: mean sh / $ (median sh / $) | bosona clusters: mean sh / $ (median) | almach last 8,392 rows |
|---|---|---|---|---|---|
| 0.00-0.05 | 68 / 1.60 | 74 / 1.59 | 79 / 1.66 (11.3 / 0.31) | 235 / 4.93 (155 / 3.19) | 65 / 1.40 |
| 0.05-0.10 | 41 / 3.17 | 36 / 2.41 | 37 / 2.38 (9.2 / 0.53) | 72 / 4.68 (15 / 1.05) | 44 / 3.02 |
| 0.10-0.20 | 43 / 6.53 | 45 / 6.24 | 39 / 5.53 (7.0 / 1.01) | 57 / 7.98 (11 / 1.50) | 46 / 6.44 |
| 0.20-0.40 | 40 / 12.21 | 39 / 11.49 | 36 / 10.60 (8.8 / 2.46) | 51 / 15.17 (13 / 3.67) | 37 / 10.73 |
| 0.40-0.60 | 52 / 26.31 | 49 / 24.30 | 52 / 26.15 (10 / 5.05) | 67 / 33.72 (14 / 6.99) | 48 / 23.49 |
| 0.60-1.00 | 80 / 67.52 | 80 / 66.97 | 59 / 49.66 (15 / 12.42) | 98 / 82.33 (29 / 22.10) | 81 / 68.38 |

The Grok means **reproduce approximately** on Bosona's last 8,392 fill rows (within about 10% except the 0.05-0.10 $ figure). Its sample is probably the latest rows. The means are dominated by a heavy right tail: medians are 7-15 shares in every bin, against means of 36-80.

**Fixed-dollar vs fixed-share vs price-dependent.** The test is OLS of log(shares) on log(price). A slope of -1 means fixed-dollar and a slope of 0 means fixed-share.

| sample | slope log px (se) | R² | full model: log px; t_rem (per min); EXTEND; COMPLETE; signed log imbalance before; log(1+cum $ before) | R² |
|---|---|---|---|---|
| bosona rows | -0.071 (0.011) | 0.002 | -0.040; -0.139; -0.66; -0.61; -0.010; +0.043 | 0.013 |
| bosona clusters | **-0.227** (0.015) | 0.016 | -0.184; **-0.193**; -0.72; -0.93; -0.049; +0.098 | 0.045 |
| bosona clusters early / late | -0.244 / -0.181 | 0.015 / 0.014 | | 0.047 / 0.047 |
| almach clusters | -0.232 (0.015) | 0.017 | -0.186; -0.222; -0.66; -1.23; -0.086; +0.129 | 0.056 |
| L5 live fills (644, 145 w) | -0.199 (0.058) | 0.018 | -0.404; +0.016; -0.78; -0.95; -5.56; +2.32 | 0.32 |

Size is **neither fixed-dollar nor price-proportional**. It is close to fixed-share with a weak tilt toward more shares at low prices (elasticity about -0.2 per cluster). Price explains under 2% of the variance. The sd of log shares (2.19) is barely smaller than the sd of log dollars (2.36), and conditioning on price leaves 2.17. Conditioning on time remaining, role and inventory adds little (R² 0.05): clusters grow toward expiry (median 15 shares with more than 240 s left, **51 with less than 60 s**), OPEN and COMPLETE clusters are larger than EXTEND (median 29 / 33 / 17 shares), and size falls slightly with existing imbalance. Most of the size variation is unexplained by price, time or inventory. Fill size is set by the counterparty that hits a resting order, so fills alone cannot identify the wallet's quote size, quote rule or cancel rule, and none is inferred here.

**Against L5.** L5's exact live config (`../replay_baseline/config_fingerprint.py`, EFFECTIVE_CONFIG in FINDINGS §6) is clip 0.05 $, exposure 2.00 $, side 1.20 $, unmatched 0.40 $, pair cap 0.96. That is **fixed-dollar by design** (shares = clip / price), with quick top-ups (EXTEND median 0.03 shares, 0.009 $, 7-22 s completion). Its live fills show slope -0.20 at row level only because of partial fills and caps. Its fills are 0.05-0.15 shares (median 0.01-0.04 $), roughly 1,000x below the wallets, and its sizing is driven by inventory caps (imbalance coefficient -5.6, R² 0.32). The wallets' sizes are essentially uncorrelated with their inventory. The wallets' cheap-bin clusters (< 0.05: median 155 shares, 3.19 $) are their largest share counts. That looks like the late longshot buys (FINDINGS §3), not the cheap-opening clip.

## 4. Screenshot window: 2026-12-11 21:30 ET = btc-updown-5m-1797042600 (02:30Z)

Bosona, every activity row (t = seconds after the window start):

| t | row | outcome | shares | price | usdc |
|---|---|---|---|---|---|
| 85 | BUY | Down | 4.65 | 0.38 | 1.767 |
| 197 | BUY | Down | 77.75 | 0.04 | 3.110 |
| 197 | BUY | Down | 6.54 | 0.04 | 0.262 |
| 281 | BUY | Down | 1.087 | 0.08 | 0.087 |
| 281 | BUY | Down | 1.087 | 0.08 | 0.087 |
| 284 | BUY | Down | 75.00 | 0.03 | 2.250 |
| 284 | BUY | Down | 6.19 | 0.03 | 0.186 |
| 334 | REDEEM | Down | 172.30 | | **0.00** |

**Exact match to the screenshot**: 7 DOWN fills, **172.30 shares, 7.75 $** (the display's 7.76 is per-fill rounding), **no UP buys**. Official outcome **UP**, so the window net is **-7.75 $** and the 172.3-share redemption pays 0. Grok's "about 570 $ across 19 trades including earlier UP buys" is **not this window**.

The 21:35 ET window (btc-updown-5m-1797042900, 02:35Z): Bosona made exactly **19 BUY rows, all UP** (11.6 @ 0.63 at 104 s, then 329 @ 0.10 at 170-172 s), **340.62 shares, 40.19 $**. Outcome **DOWN**, and the REDEEM of 340.62 shares paid **0.00** (zero redemption confirmed); net -40.19 $. almach in the same window bought DOWN 750 @ 0.80 = **600.00 $** (redeemed 750). Grok's 19 trades fit Bosona at 21:35 ET, and its ~570 $ is close to almach's 600 $ there. That suggests the two windows or wallets were conflated (INFERRED). No Bosona window near 02:30Z costs ~570 $.

## 5. Incentives

**Records** (public `data-api /v2/activity?type=…`, all pages, `has_more` false):

| type (all-time, all markets) | bosona: n, total $, first-last | almach |
|---|---|---|
| MAKER_REBATE | 193, **63,837.48**, 06-03 to 12-12 (daily ~00:45Z) | 204, 63,831.49, 05-23 to 12-12 |
| TAKER_REBATE | 180, **9,199.72**, 06-20 to 12-12 (daily ~00:10Z) | 182, 8,238.13 |
| REWARD (liquidity rewards) | 36, **4,731.62**, 06-30 to 12-02; 4,729 of it in Aug-Sep; 12-02: 0.11 | 32, 4,756.98; last 10-30 |

Every incentive row has an empty `condition_id`, `slug` and token, so there is **no market attribution**. The recipient is the queried proxy wallet. The program is identified only by the row type. Rebate rows for both wallets share the same transaction hash per day, so they are batched venue payouts (this says nothing about common ownership). Merges, redemptions and transfers are separate row types and are not counted here.

**Eligibility (as published per market by gamma, all 2,022 BTC5m markets in the sample, identical):** `feesEnabled` true, `feeType` crypto_btc_5m_15m_fees, `feeSchedule` {rate 0.05, exponent 1, takerOnly, rebateRate 0.2}, `makerRebatesFeeShareBps` 10,000, `rewardsMinSize` 50, `rewardsMaxSpread` 4.5, **`clobRewards` null**. BTC5m is therefore in the fee-funded maker-rebate program and has no liquidity-reward allocation attached in this sample. The REWARD history agrees: none of note since September. The historical program rules (docs.polymarket.com) were **not reachable from this session**: the host is outside the allowed network. The rebate formula, the payout lag and the definition of the taker rebate are therefore **unknown**. The profile shows `takerTier` 3 "Gold", so the taker rebate may be tier-based (INFERRED).

**Trading-only vs all-in, identical period.** Window 12-05 00:00Z to 12-11 23:55Z (2,016 intervals). Payments dated 12-06 to 12-12 are assumed to cover the prior UTC day. That lag is **unverified**.

| | bosona | almach |
|---|---|---|
| BTC5m trading-only net (settled, fees in cost) | **+10,728** | +7,321 |
| maker rebates paid 12-06..12-12 (all markets) | 735.96 | 712.80 |
| taker rebates paid 12-06..12-12 (all markets) | 66.25 | 75.27 |
| liquidity rewards | 0 | 0 |
| **upper bound** all-in, if every rebate dollar were BTC5m | +11,530 (+7.5%) | +8,109 (+10.8%) |

The BTC5m share of the rebates is **unknown** and is not allocated. No daily rebate is assigned to windows. Rebates were about 170 $/day on 12-05 and 12-06 (that Dec 5 day had 2.6x the volume) and about 75-110 $/day afterwards.

**Grok cumulative figures.** Each one is checked against these records:

| Grok | here | verdict |
|---|---|---|
| maker 63,763 | 63,837.48 all-time; **63,762.94 before the 12-12 00:45Z payment** | verified: Grok's snapshot predates 12-12 00:45Z |
| reward 4,732 | 4,731.62 | verified |
| taker 9,195 | 9,199.72; **9,195.39 before 12-12 00:10Z** | verified (same snapshot) |
| trade P&L 575,083; fees 57,306 | no public endpoint found that returns either. `/v2/leaderboard?timePeriod=ALL` pnl = **516,027.61** now (DAY -935, WEEK +15,577, MONTH +77,808). 575,083 - 57,306 = 517,777, within 0.3% of the leaderboard pnl | **provenance unknown**; consistent with "trade P&L" gross of fees and leaderboard pnl net of fees, but not confirmable. Whether leaderboard pnl includes rebates is undocumented here. `lb-api`, `user-pnl-api` and `polymarket.com` hosts were not reachable |
| economic 595,467 | = 575,083 + 63,763 + 4,732 + 9,195 - 57,306 exactly | arithmetic only. It is all-time and all-market, so it is **not a BTC5m figure**. If leaderboard pnl already contains rebates, adding them double-counts |

The all-time maker rebates (63.8k) are 12% of all-time pnl. For the 7 BTC5m days they are at most 7% of trading net. Neither result supports making rebates the driver.

**PMUS, independently (repo docs, `analysis/l5/PMUS_SPORTS_INCENTIVES.md` and `data/pmus/sports_incentives_2026-09-10/`).** PMUS maker rebate = 0.0125 × C × p(1-p) per leg, **credited at fill time** (reconciled to the cent on our sports fills). Liquidity programs are per contract via `gateway.polymarket.us/v1/incentives`, active-only. Our BTC5m controller assumes maker fee 0, taker 0.095 p(1-p), **no rebate**. PMUS nets a completion against the open position at fill time (no merge), so capital recycles within the window. Bosona instead funds both legs until MERGE or redemption: the 582,643 $ gross cost above is turnover, not peak capital. The international and PMUS rebate formulas are different instruments, and none of the wallets' rebate figures transfer.

## 6. Price excursion and residual economics, full 2,044 intervals (per matched share)

| | excursion | execution | 1 - mean pair cost | residual recovery | one-sided net total |
|---|---|---|---|---|---|
| bosona all [CI] | **+0.054** [0.031, 0.079] | -0.002 [-0.013, +0.009] | 0.050 | 0.967 | -9,092 |
| bosona early / late | +0.025 / +0.095 | -0.016 / +0.019 | 0.008 / 0.111 | 0.998 / 0.907 | -197 / -8,895 |
| almach all [CI] | +0.057 [0.028, 0.085] | -0.002 [-0.010, +0.006] | 0.053 | 0.949 | -6,189 |
| EXTENDED.md (12-08 to 12-12, bosona) | +0.091 | +0.017 | 0.108 | 0.896 | -10,478 |

On the longer sample the matched margin halves (0.108 -> 0.050) and execution against the tape goes to zero. Excursion remains the only positive component. It depends on regime: about 0 in Dec 5-8, about +0.10 in Dec 8-12. Residuals nearly break even in the early half and lose in the late half, so the wallets' good late stretch comes from pairs, not residuals. With 42-44% of matched shares costing more than $1, the 0.96 completion cap is the opposite of the wallets' behaviour.

## 7. Conclusions and missing evidence

* 2,044 consecutive intervals, none incomplete. Both wallets are positive (+1.5% to +1.8% ROI), but neither CI excludes zero, and the earlier half breaks even. **No accumulation, sizing or patience rule is supported for promotion.** No controller change.
* Size is near fixed-share per cluster with a weak price tilt, it grows toward expiry, and price, time and inventory explain under 6% of its variance. Quote size and cancels cannot be identified from fills.
* Incentives are wallet-wide, not market-attributed, and small relative to trading net. Liquidity rewards are absent for BTC5m in this sample.
* Still missing: the published rebate and reward rules (docs host blocked), the payout lag, the endpoint behind Grok's trade P&L and fees, placement and cancel data, and order book depth.
