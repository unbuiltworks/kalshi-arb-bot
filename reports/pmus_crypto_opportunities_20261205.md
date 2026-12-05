# Crypto markets on PMUS: is anything better than BTC5m for our maker controller? (2026-12-05)

**Contents:** the bottom line and §A answer the owner-priority request (reward-adjusted net at the touch, capacity, verdicts). §1–§6 are the original scan: listing, books, replay mechanics and the recommended confirmation.

**Status: research only, all read-only.** Nothing was deployed, configured, armed or ordered. Every request was a public unsigned GET to `gateway.polymarket.us`, paced at no more than 2 per second:
- 3,124 book reads, of which 84 were 404 at window opens;
- 106 market reads;
- about 20 listing and programme reads.

The sample is one 42-minute window, 2026-12-05 19:28–20:10Z (a Saturday). Within it:
- 5m series: 9 windows per asset;
- 15m series: 4 windows per asset;
- 1h series: 2 windows per asset;
- daily and weekly markets: partial observation only.

**Labels used throughout:**
- **BOOK** = public book state.
- **REPLAY** = a modelled controller run against public snapshots (no fill of ours).
- **MODELLED reward** = programme terms × our modelled share. **Nothing is PAID**: crypto has zero paid rewards and zero crypto fills on record.
- **LIVE** = the BTC5m lane's own settled figures.

## Bottom line (owner-priority framework: reward-adjusted net at the touch)

1. **No crypto series beats BTC5m's zero-edge baseline.** In the ranked table below:
   - no series has a reward-adjusted net per resting share-hour whose lower 90% bound is above 0 on ≥ 20 fills;
   - **no reward programme is verified.** The venue has paid us $0 for crypto, and no crypto earnings row exists.
2. **Rewards are 30× to more than 1,000× short of adverse selection wherever both are measurable.**
   - At realistic sizes (1–100 shares a side), the share of the pool rises less than linearly with our size, because our own size lengthens the walk to Target Size. So reward per share *falls* with size.
   - The best reward line on the equal-split basis is the BTC weekly strike ATM leg, at **$0.0005/share-h** (about $0.012 per share-day).
   - Even the upper reading (whole pool per leg × 0.365, a basis the rewards page contradicts) reaches only $0.018/share-h.
3. **Maker edge at the touch ≈ 0 for every up/down series with flow.** The calibrated edges and their CIs:

   | Series | Calibrated edge, c/share [90% range] |
   |---|---|
   | BTC5m (measured) | −0.58 [−1.8, +0.6] |
   | BTC15m (measured) | −0.33 [−1.4, +0.9] |
   | ETH/SOL/XRP 5m | −2.5 to −2.9 [about −10, +4.5] |
   | ETH/SOL/XRP 15m | −1.9 to +0.2 [about −8, +4.4] |
   | BTC/ETH 1h | 0 to +0.8 [about −4.5, +6] |

   **SOL 1h is the only series rejected outright:** −8.3c [−15.4, −1.2]. Its adverse selection exceeds the reward at every size even on the upper basis, and its programme never qualifies.
4. **Capacity without dominating the book.** Capacity is 10% of the median touch size, capped by 10% of the mean 5-minute traded count.
   - BTC15m $58, BTC5m $39, BTC1h $40.
   - ETH 15m/1h about $8; ETH/XRP 5m $4–7; SOL/XRP 15m/1h $1.4–2.6.
   - Ladders: about $0, because touch sizes are 0.1–57 shares and flow is nearly zero.
5. **Ranked recommendation: BTC 15m up/down, verdict "equal to BTC5m, not better in edge".**
   - Its measured maker edge (+0.12 FRONT / −0.33 BACK) is the same as BTC5m.
   - It has the largest capacity ($58).
   - In the naive replay it completes roughly twice as many pairs per window at ≤ 0.96 (§3).
   - It is already on the read-only tape with signed trades.

   It is the best place to run the *same* zero-edge controller. It is not an edge improvement, and it carries no reward.
6. **Maker rebate: none.** We are at Tier 1, below $10M maker volume. The maker fee is 0. Crypto `feeCoefficient` 0.11 is a taker rate.

**Previous framing in §3–§5** used the naive replay (pair completion and residual), anchored on BTC5m live. It is kept for the completion and residual mechanics. Where the two disagree, the calibrated touch-edge table below is the decision table.

## A. Ranked table: reward-adjusted net per resting share-hour (owner priority)

**Method:** `scripts/l5_crypto_eval/touch_edge.py` then `rank_touch.py`. Output: `touch_edge.json`, `touch_ranking.json`. The framework is `reports/evidence/queue_position_20261205/README.md` §3–4, applied to the public REST snapshots:
- one hypothetical 1-share maker BUY at the touch per market per side every ≥ 30 s;
- **FRONT** (no queue ahead) and **BACK** (behind the displayed size) queue classes;
- an order is abandoned after 300 s, or when the touch moves 2 ticks away;
- edge = mid at +60 s minus our price;
- AS = −Σ edge ÷ resting share-hours;
- 90% CIs from 2,000 bootstraps over (market, 10-minute block).

**Calibration.** A fill proxy built from 12–30 s snapshots detects fills mostly when the book moved through the order. It is biased negative:
- BTC5m: proxy −11.7c against **−0.58c measured** (own fills, dominant queue class);
- BTC15m: proxy −7.5c / −7.1c against **+0.12c / −0.33c measured** (signed tape).

Calibrated edges are therefore built as follows:

| Mode | Series | Calibrated edge |
|---|---|---|
| **cal** | 5m, 15m | Measured BTC value at the same horizon + (series proxy − BTC proxy). The range adds the proxy's CI half-width to the measured CI. |
| **anchor0** | 1h, 1d up/down | BTC edge **assumed** ≈ 0 (it is measured ≈ 0 at 5m and 15m), plus the same difference. |
| **bound** | Ladders | No reference exists. Range [proxy, proxy + 7.4c]; central is the midpoint, shown in a separate tier. |

The proxy fill rate *under*-counts fills (BTC15m: proxy 0.51–0.57 against tape 0.67–0.83), so AS magnitudes are understated.

**Reward columns.** Reward is `pmus_crypto_rewards.assess` (the venue rule) at q shares a side at the touch.
- **CENTRAL** = equal split across the programme's legs. It is not calibrated, because nothing has been paid.
- **UPPER** = whole pool per leg × 0.365.
- **Verified?** = "NO" everywhere.

**Settlement.** Every series settles on the CF Benchmarks RTI named in the Settlement column. That index is the 60-print mean in [T−60 s, T). Stamping is 13–21 s after the window end, with backlogs of up to about 11 min (§1).

**Other columns.**
- Capacity $ = 2 sides × min(10% of median touch, 10% of mean 5-min traded count) × median resting price.
- Net per $ = net per share-h ÷ median resting price.

| # | Series | Programme (pool/day, target, legs) · verified? | Touch size / traded per 5 min (shares) | P(fill) FRONT / BACK (BACK fills) | Maker edge +60 s, c/share [range] (mode) | AS $/resting share-h | Reward $/share-h at 1 share: central / upper | Net $/share-h central [range] | Net per $ per h | Capacity $ | Settlement | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | sol-updown-15m | none | 15 / 886.1 | 0.525 / 0.5 (60) | +0.16 [-3.95, 4.43] (cal) | -0.085 [-2.3522, 2.0973] | — | +0.0850 [-2.0973, 2.3522] | +0.1717 | 1.44 | SOLUSD_RTI | NOT SHOWN: edge ~0 (CI spans 0), reward negligible |
| 2 | btc-updown-15m | none | 579 / 46930.4 | 0.57 / 0.509 (58) | -0.33 [-1.39, 0.89] (cal) | 0.188 [-0.5061, 0.7904] | — | -0.1876 [-0.7904, 0.5061] | -0.3752 | 57.9 | BRTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 3 | btc-updown-5m | none | 350 / 201724.2 | 0.534 / 0.447 (46) | -0.58 [-1.8, 0.57] (cal) | 0.381 [-0.3746, 1.1829] | — | -0.3811 [-1.1829, 0.3746] | -0.6805 | 39.2 | BRTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 4 | xrp-updown-15m | none | 21 / 827.0 | 0.529 / 0.471 (57) | -1.15 [-5.88, 3.73] (cal) | 0.551 [-1.789, 2.8141] | — | -0.5508 [-2.8141, 1.789] | -1.1475 | 2.02 | XRPUSD_RTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 5 | eth-updown-15m | none | 82 / 2998.1 | 0.565 / 0.47 (54) | -1.92 [-8.1, 4.41] (cal) | 1.058 [-2.4328, 4.4605] | — | -1.0580 [-4.4605, 2.4328] | -2.0745 | 8.36 | ETHUSD_RTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 6 | sol-updown-5m | none | 22 / 1706.9 | 0.5 / 0.413 (43) | -2.50 [-9.62, 4.56] (cal) | 1.222 [-2.2257, 4.7031] | — | -1.2216 [-4.7031, 2.2257] | -2.3953 | 2.24 | SOLUSD_RTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 7 | eth-updown-5m | none | 40 / 4055.4 | 0.523 / 0.505 (55) | -2.67 [-8.78, 3.37] (cal) | 1.836 [-2.3134, 6.0328] | — | -1.8356 [-6.0328, 2.3134] | -3.6712 | 4.0 | ETHUSD_RTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 8 | xrp-updown-5m | none | 63 / 3193.2 | 0.486 / 0.468 (51) | -2.92 [-10.42, 4.51] (cal) | 1.861 [-2.8751, 6.6427] | — | -1.8615 [-6.6427, 2.8751] | -3.5798 | 6.55 | XRPUSD_RTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 9 | eth-updown-1h | $8, 1000, 1 · NO | 75 / 167.3 | 0.373 / 0.245 (25) | +0.79 [-4.46, 6.04] (anchor0) | -0.054 [-0.4148, 0.3063] | 0.00000 / 0.0000 | +0.0543 [-0.3063, 0.4148] | +0.0961 | 8.53 | ETHUSD_RTI | NOT SHOWN: edge ~0 (CI spans 0), reward negligible |
| 10 | btc-updown-1h | $25, 5000, 1 · NO | 381 / 6254.1 | 0.724 / 0.552 (64) | +0.00 [-2.59, 2.59] (anchor0) | -0.000 [-0.511, 0.511] | 0.00005 / 0.0000 | +0.0000 [-0.511, 0.511] | +0.0001 | 39.58 | BRTI | NOT SHOWN: edge ~0 (CI spans 0), reward negligible |
| 11 | xrp-updown-1d | $150, 2000, 3 · NO | 54 / 12.2 | 0.129 / 0.056 (7) | +0.00 [-2.0, 2.0] (anchor0) | -0.000 [-0.0154, 0.0154] | 0.00000 / 0.0000 | +0.0000 [-0.0154, 0.0154] | +0.0000 | 1.16 | XRPUSD_RTI | NOT SHOWN: edge ~0 (CI spans 0), reward negligible |
| 12 | xrp-updown-1h | $8, 1000, 1 · NO | 25 / 103.7 | 0.36 / 0.264 (33) | -5.88 [-17.48, 5.71] (anchor0) | 0.545 [-0.5298, 1.6199] | 0.00000 / 0.0000 | -0.5451 [-1.6199, 0.5298] | -1.1850 | 2.3 | XRPUSD_RTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size |
| 13 | sol-updown-1h | $8, 1000, 1 · NO | 27 / 93.7 | 0.358 / 0.309 (38) | -8.28 [-15.36, -1.2] (anchor0) | 1.093 [0.159, 2.026] | 0.00000 / 0.0000 | -1.0925 [-2.026, -0.159] | -2.2760 | 2.59 | SOLUSD_RTI | REJECT: adverse selection > reward at every size (even upper basis) |
| 14 | eth-strike-hourly | $10, 500, 108 · NO | 10 / 0.0 | 0.176 / 0.167 (18) | +2.11 [-1.59, 5.81] (bound) | -0.141 [-0.3873, 0.106] | 0.00000 / 0.0000 | +0.1407 [-0.106, 0.3873] | +0.3350 | 0.0 | ETHUSD_RTI | NOT SHOWN: edge ~0 (CI spans 0), reward negligible |
| 15 | eth-strike-daily | $175, 500, 77 · NO | 57 / 0.0 | 0.13 / 0.101 (25) | -1.12 [-4.82, 2.58] (bound) | 0.026 [-0.0601, 0.1123] | 0.00003 / 0.0009 | -0.0261 [-0.1123, 0.061] | -0.0705 | 0.0 | ETHUSD_RTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size |
| 16 | btc-strike-daily | $500, 1500, 100 · NO | 0 / 26.0 | 0.448 / 0.409 (103) | -0.80 [-4.5, 2.9] (bound) | 0.093 [-0.3356, 0.5208] | 0.00007 / 0.0027 | -0.0925 [-0.5207, 0.3383] | -0.1888 | 0.01 | BRTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size |
| 17 | btc-strike-hourly | none | 40 / 210.2 | 0.391 / 0.345 (38) | -2.84 [-6.54, 0.86] (bound) | 0.646 [-0.1957, 1.4881] | — | -0.6462 [-1.4881, 0.1957] | -1.4048 | 3.68 | BRTI | ~BASELINE at best: edge CI spans 0; central AS > best reward at every size (no programme) |
| 18 | btc-strike-weekly | $400, 1500, 100 · NO | 0 / 0.0 | 0.0 / 0.0 (0) | — | no fills in sample; AS <= 0.0041 $/share-h at one -4c fill | 0.00050 / 0.0183 | +0.0005 None | +0.0010 | 0.0 | BRTI | UNMEASURED: no flow; reward cents; not a candidate |
| 19 | eth-updown-1d | $150, 2000, 3 · NO | 2120 / 522.5 | 0.403 / 0.059 (7) | — | no fills in sample; AS <= 0.0043 $/share-h at one -4c fill | 0.00044 / 0.0005 | +0.0004 None | +0.0005 | 101.37 | ETHUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |
| 20 | btc-hit-weekly | $150, 1000, 16 · NO | 11 / 0.0 | 0.0 / 0.0 (0) | — | no fills in sample; AS <= 0.0074 $/share-h at one -4c fill | 0.00004 / 0.0002 | +0.0000 None | +0.0001 | 0.0 | BRTI | UNMEASURED: no flow; reward cents; not a candidate |
| 21 | btc-range-daily | $300, 1000, 101 · NO | 100 / 0.0 | 0.04 / 0.0 (0) | — | no fills in sample; AS <= 0.0045 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.0 | BRTI | UNMEASURED: no flow; reward cents; not a candidate |
| 22 | btc-range-hourly | $8, 1000, 40 · NO | 53 / 0.0 | 0.009 / 0.009 (1) | — | no fills in sample; AS <= 0.0089 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.0 | BRTI | UNMEASURED: no flow; reward cents; not a candidate |
| 23 | btc-range-weekly | $250, 1000, 101 · NO | 1 / 0.0 | 0.0 / 0.0 (0) | — | no fills in sample; AS <= 0.0044 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.0 | BRTI | UNMEASURED: no flow; reward cents; not a candidate |
| 24 | btc-updown-1d | $400, 10000, 1 · NO | 4847 / 367.5 | 0.625 / 0.067 (7) | — | no fills in sample; AS <= 0.005 $/share-h at one -4c fill | 0.00004 / 0.0000 | +0.0000 None | +0.0000 | 72.03 | BRTI | UNMEASURED: no flow; reward cents; not a candidate |
| 25 | eth-hit-weekly | $60, 500, 45 · NO | 4 / 0.0 | 0.0 / 0.0 (0) | — | no fills in sample; AS <= 0.0066 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.0 | ETHUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |
| 26 | eth-range-daily | $110, 500, 80 · NO | 54 / 0.0 | 0.0 / 0.0 (0) | — | no fills in sample; AS <= 0.0051 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.0 | ETHUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |
| 27 | eth-strike-weekly | $150, 500, 198 · NO | 5000 / 0.0 | 0.0 / 0.0 (0) | — | no fills in sample; AS <= 0.0046 $/share-h at one -4c fill | 0.00000 / 0.0003 | +0.0000 None | +0.0000 | 0.0 | ETHUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |
| 28 | sol-strike-daily | $175, 500, 77 · NO | 25 / 0.0 | 0.008 / 0.0 (0) | — | no fills in sample; AS <= 0.0088 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.0 | SOLUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |
| 29 | sol-strike-weekly | $150, 500, 198 · NO | 5000 / 0.0 | 0.0 / 0.0 (0) | — | no fills in sample; AS <= 0.0043 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.0 | SOLUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |
| 30 | sol-updown-1d | $150, 2000, 3 · NO | 544 / 2.2 | 0.056 / 0.0 (0) | — | no fills in sample; AS <= 0.0043 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.2 | SOLUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |
| 31 | xrp-strike-daily | $175, 500, 77 · NO | 26 / 0.8 | 0.111 / 0.0 (0) | — | no fills in sample; AS <= 0.0093 $/share-h at one -4c fill | 0.00000 / 0.0000 | +0.0000 None | +0.0000 | 0.12 | XRPUSD_RTI | UNMEASURED: no flow; reward cents; not a candidate |

**Reward at realistic sizes against adverse selection.** Share of pool and $ per resting share-hour at 1, 5, 25 and 100 shares a side, for the series whose book ever qualifies:

| Series | Paying seconds | Share of pool at 1 / 5 / 25 / 100 shares a side | Reward $/share-h CENTRAL at 1 / 25 / 100 | Reward $/share-h UPPER at 1 / 25 / 100 | AS $/share-h (central [range]) | Shortfall: AS ÷ best UPPER reward |
|---|---|---|---|---|---|---|
| btc-updown-1h | 0.113032 | 0.009% / 0.046% / 0.258% / 0.941% | 0.000048 / 0.000054 / 0.000049 | 0.00002 / 0.00002 / 0.00002 | -0.000 [-0.511, 0.511] | — |
| eth-strike-daily | 0.214444 | 0.066% / 0.324% / 1.624% / 6.264% | 0.000031 / 0.000031 / 0.000030 | 0.00088 / 0.00086 / 0.00083 | 0.026 [-0.0601, 0.1123] | 30× |
| btc-strike-daily | 0.110976 | 0.070% / 0.329% / 1.301% / 3.788% | 0.000073 / 0.000054 / 0.000039 | 0.00267 / 0.00198 / 0.00144 | 0.093 [-0.3356, 0.5208] | 35× |
| btc-strike-weekly | 0.825143 | 0.601% / 2.801% / 10.705% / 24.641% | 0.000501 / 0.000357 / 0.000205 | 0.01828 / 0.01302 / 0.00749 | no fills in sample; AS <= 0.0041 $/share-h at one -4c fill | — |
| eth-updown-1d | 0.889 | 0.042% / 0.210% / 1.041% / 4.019% | 0.000439 / 0.000434 / 0.000419 | 0.00048 / 0.00047 / 0.00046 | no fills in sample; AS <= 0.0043 $/share-h at one -4c fill | — |
| btc-hit-weekly | 0.047619 | 0.019% / 0.092% / 0.425% / 1.318% | 0.000037 / 0.000033 / 0.000026 | 0.00021 / 0.00019 / 0.00015 | no fills in sample; AS <= 0.0074 $/share-h at one -4c fill | — |
| btc-updown-1d | 0.048 | 0.001% / 0.003% / 0.013% / 0.052% | 0.000044 / 0.000044 / 0.000043 | 0.00002 / 0.00002 / 0.00002 | no fills in sample; AS <= 0.005 $/share-h at one -4c fill | — |
| eth-strike-weekly | 0.968429 | 0.027% / 0.136% / 0.675% / 2.619% | 0.000004 / 0.000004 / 0.000004 | 0.00031 / 0.00031 / 0.00030 | no fills in sample; AS <= 0.0046 $/share-h at one -4c fill | — |

**Verdicts:**
- **Beats BTC5m's zero-edge baseline: none.**
- **Rejected because adverse selection exceeds rewards at every realistic size:**
  - SOL 1h, strictly (even on the upper basis);
  - BTC and ETH daily strikes, centrally: reward 30–35× short even on the upper basis.
- **Not reward-eligible, baseline-equivalent at best (edge CI spans 0, no programme):** every 5m and 15m series, and the BTC hourly strike (its BTC programme is closed).
- **No measurable flow, so not a candidate** (reward ≤ $0.012 per share-day central): weekly strike, range and hit ladders; SOL/XRP daily strikes; range ladders; daily up/down after their first hours.
- **The one asymmetric case is the BTC weekly strike ATM leg.**
  - Its upper reward reading ($0.018/share-h) is above the one-fill AS bound ($0.004/share-h), but the central reading ($0.0005) is not.
  - The flow in the sample was zero, and the touch is 0.1 shares, so capacity by the 10%-of-touch rule is about $0.
  - It is worth a PAID-evidence probe only if the owner wants to settle the allocation basis. It is not a profit case.

## 1. What exists (task 1)

From `series_census.json`, `programmes.json.gz` and `updown_grid.json`. There are 63 open crypto events across 49 series. All crypto markets have tick 0.01, minimum quantity 0.01 and `feeCoefficient` 0.11.

| Family | Assets | Cadence / count | Liquidity programme (pool per day, target, max spread, DF) |
|---|---|---|---|
| Up/down 5m | BTC, ETH, SOL, XRP | 288 per day per asset. 99.7% of slots were listed, 14 Nov–28 Nov (4,054 of 4,068 per asset; gaps are maintenance) | **none** |
| Up/down 15m | BTC, ETH, SOL, XRP | 96 per day per asset | **none** |
| Up/down 1h | BTC, ETH, SOL, XRP | 24 per day per asset | BTC: $25, 5,000, 0.03, 0.3. Alts: $8 shared by 3, 1,000, 0.05, 0.3. The row is listed only about 44–59 min into the hour |
| Up/down 1d | BTC, ETH, SOL, XRP | 1 per day, 22:00Z → 22:00Z | BTC: $400, 10,000, 0.03, 0.3. Alts: $150 shared by 3, 2,000, 0.05, 0.3 |
| Above/below ("strike") hourly | BTC 159 legs, ETH 91, SOL 21, XRP 11 | 24 ladders per day | alt $10 (500, 0.05, 0.4). BTC $40: all 153 rows were **closed** |
| Range hourly | BTC 160, ETH 92, SOL 22, XRP 12 | 24 per day | BTC $8, alt $3 (1,000 / 500, 0.05, 0.4) |
| Strike daily | BTC 100, ETH 39, SOL 29, XRP 9 | 1 per day; none on Fridays (docs) | BTC $500 (1,500, 0.05, 0.4). Alt $175 across 77 legs (500) |
| Range daily | BTC 101, ETH 40, SOL 30, XRP 10 | 1 per day | BTC $300 (1,000). Alt $110 (500) |
| Strike / range weekly | BTC, ETH 100 / 101; SOL 77 / 78; XRP 21 / 22 | Fri 22:00Z | BTC $400 / $250 (1,500 / 1,000, 0.06, 0.5). Alt $150 / $90 (500) |
| One-touch weekly / monthly | all four | weekly, monthly | BTC $150 / $60. Alt $60 / $25 (0.06, 0.5) |
| Hand-listed BTC (yearly) | BTC | 41 markets | `crypto_20260924` $400, 15,000, no max spread |

- **Settlement.** Settlement uses the CF Benchmarks RTI for each asset (BRTI, ETHUSD_RTI, SOLUSD_RTI, XRPUSD_RTI). The settlement value is the mean of 60 one-second prints in [T−60 s, T), rounded.
  - Up/down: Up if the close is ≥ the open, so a flat print is Up.
  - Strike: Yes if the value is ≥ the strike.
  - Range: the inclusive bucket pays.
- **Settlement delay, measured on 64 markets.** The venue stamped the result **13–21 s after the window end** in the normal case. Two backlogs occurred:
  - the 19:30Z and 19:35Z 5m windows posted at 19:41Z;
  - the 19:40Z–19:50Z windows posted at 19:55:45Z, up to about 11 minutes late.

  The instrument expires 30 minutes after the window end.
- **Total crypto programme pools** are about **$3,270/day** (active rows). That is large next to sports, but it is spread over hundreds of legs and gated by target size.
- **The book endpoint is unavailable for about the first minute of each new 5m and 15m window.** About 50–70 s of 404s accounted for all 84 errors. This matters for the controller's open timing.

## 2. Book and flow (task 2; BOOK)

BTC5m was measured the same way, in the same 42 minutes. Snapshots were taken every 12 s for 5m/15m and every 30 s otherwise. Depth is from the best price plus 4 ticks. Venue volume is the venue's `sharesTraded` delta; it is the venue's own count.

| Series | Snaps | Spread (ticks, med) | Top qty bid / ask | 5-tick depth bid / ask | One-sided | Mid in 0.15–0.85 | Venue volume / min |
|---|---|---|---|---|---|---|---|
| btc-updown-5m | 168 | 1 | 302 / 300 | 3020 / 2896 | 0.26 | 0.49 | 39589.9 |
| eth-updown-5m | 173 | 3 | 40 / 40 | 210 / 211 | 0.20 | 0.57 | 831.6 |
| sol-updown-5m | 166 | 3.0 | 25 / 15 | 193 / 101 | 0.22 | 0.53 | 345.3 |
| xrp-updown-5m | 164 | 3 | 62 / 60 | 357 / 313 | 0.13 | 0.51 | 630.5 |
| btc-updown-15m | 179 | 1.0 | 509 / 408 | 3913 / 3705 | 0.14 | 0.72 | 9224.4 |
| eth-updown-15m | 183 | 1.0 | 61 / 124 | 618 / 581 | 0.17 | 0.80 | 583.7 |
| sol-updown-15m | 183 | 3 | 15 / 10 | 161 / 159 | 0.12 | 0.72 | 176.8 |
| xrp-updown-15m | 183 | 3.0 | 15 / 30 | 209 / 209 | 0.09 | 0.73 | 161.3 |
| btc-updown-1h | 62 | 1.0 | 202 / 395 | 2313 / 3822 | 0.13 | 0.47 | 1257.8 |
| eth-updown-1h | 62 | 4.0 | 17 / 118 | 127 / 372 | 0.35 | 0.27 | 33.4 |
| sol-updown-1h | 62 | 5 | 47 / 18 | 262 / 90 | 0.02 | 0.48 | 18.8 |
| xrp-updown-1h | 63 | 6.0 | 46 / 15 | 241 / 55 | 0.02 | 0.43 | 20.2 |
| btc-updown-1d | 63 | 1 | 4629 / 4246 | 4629 / 12863 | 0.35 | 0.00 | 74.1 |
| eth-updown-1d | 63 | 1.0 | 2119 / 2226 | 2119 / 2735 | 0.11 | 0.00 | 104.0 |
| sol-updown-1d | 63 | 9 | 449 / 1025 | 1560 / 1325 | 0.00 | 0.00 | 0.4 |
| xrp-updown-1d | 63 | 6 | 42 / 65 | 7546 / 629 | 0.00 | 0.00 | 2.4 |
| btc-strike-hourly | 55 | 7 | 30 / 47 | 762 / 762 | 0.00 | 0.96 | 42.3 |
| eth-strike-hourly | 55 | 8 | 10 / 10 | 68 / 68 | 0.04 | 0.96 | 0.0 |
| btc-range-hourly | 55 | 12 | 302 / 52 | 302 / 52 | 0.07 | 0.18 | 0.0 |
| btc-strike-daily | 126 | 2.0 | 4 / 0 | 922 / 768 | 0.00 | 1.00 | 5.3 |
| eth-strike-daily | 126 | 7 | 57 / 57 | 1215 / 3505 | 0.04 | 0.96 | 0.0 |
| sol-strike-daily | 63 | 23 | 2 / 46 | 16 / 145 | 0.00 | 1.00 | 0.0 |
| xrp-strike-daily | 63 | — | 0 / 26 | 0 / 5025 | 1.00 | 0.00 | 0.2 |
| btc-range-daily | 63 | 3 | 100 / 0 | 338 / 435 | 0.00 | 0.00 | 0.0 |
| eth-range-daily | 63 | 42 | 53 / 56 | 5053 / 5056 | 0.00 | 1.00 | 0.0 |
| btc-strike-weekly | 63 | 1 | 0 / 250 | 5 / 5272 | 0.00 | 1.00 | 0.0 |
| eth-strike-weekly | 63 | 10.0 | 5000 / 5000 | 5000 / 5000 | 0.02 | 0.98 | 0.0 |
| sol-strike-weekly | 63 | 17 | 5000 / 5000 | 5000 / 5000 | 0.00 | 1.00 | 0.0 |
| btc-range-weekly | 63 | 4 | 51 / 1 | 51 / 5001 | 0.00 | 0.00 | 0.0 |
| btc-hit-weekly | 63 | 4 | 0 / 0 | 0 / 100 | 0.44 | 0.00 | 0.0 |
| eth-hit-weekly | 63 | 11 | 0 / 3 | 0 / 18 | 0.38 | 0.00 | 0.0 |

**Reading the table.**
- **Two series have BTC5m-grade depth: BTC 15m and BTC 1h.** Both have a 1-tick spread and thousands of contracts within 5 ticks.
- **Alt 5m and 15m books are thin:** 10–60 contracts at the touch and 3-tick spreads. At our tiny size that is enough capacity, but flow is 10–100× lower than BTC.
- **Ladders have almost no flow** (0–42 contracts/min). Their near-ATM legs are often quoted 7–42 ticks wide. The 5,000-lot quotes sit far from mid.
- **Daily up/down markets were decided by 19:30Z** (mid near 0 or 1), so they are only tradeable early in their day.
- **No public trade-print endpoint exists** (`/v1/markets/<slug>/trades` and `/v1/trades` return 404). Trade frequency here is the `sharesTraded` delta, and trade direction is inferred by the tick rule (about 59% accurate per Dubach 2026). The recorder's websocket tape *does* carry signed trades for BTC15m.

## 3. Per-series economics for our controller (task 3; REPLAY, 1 contract)

**The replay.** A sequential, one-market controller:
- **While flat:** a 1-contract maker bid on UP at its best bid and on DOWN at its best bid (= 1 − UP ask), repriced each snapshot.
- **After a first leg at p:** one completion bid on the other side at min(0.96 − p, that side's touch).
- **Restrictions:** no extend, and no new first leg in the last max(30 s, 10% of the window).
- **Settlement of the residual:** at the venue outcome (SETTLED) or at the last mid (MARKED) for markets that do not resolve inside the sample.

**Two fill tests:**
- **through:** the opposite best price reaches our price. This is pessimistic: every fill is an adverse move.
- **volume:** the venue count rose and the last trade printed at or through our price. This is optimistic: it ignores the queue.

**Why only same-sample differences count.** This naive controller has none of the live lane's guards. On BTC5m it gives **−35% per $ against −1% per $ LIVE**. Its *level* is therefore not credible; only same-sample differences between series are informative.

**What the print markout measures.** It is the inferred-sign maker markout of the venue's own prints, not of our fills.

| Series | Markets (settled) | Pairs ≤ 0.96 / market | Completion rate | Fill markout 60 s (through) | Print markout 60 s (tick rule, n) | Replay net per $: through / volume | vs BTC5m same sample: through / volume |
|---|---|---|---|---|---|---|---|
| btc-updown-5m | 9 (9) | 0.67 | 0.40 | -15.0¢ | -0.4¢ (32) | -0.350 / -0.264 | 0.00 / 0.00 |
| eth-updown-5m | 9 (9) | 0.78 | 0.47 | -17.5¢ | -4.1¢ (37) | -0.275 / -0.246 | +0.07 / +0.02 |
| sol-updown-5m | 9 (9) | 0.89 | 0.50 | -15.0¢ | -0.9¢ (33) | -0.252 / -0.215 | +0.10 / +0.05 |
| xrp-updown-5m | 9 (9) | 1.00 | 0.53 | -10.3¢ | 0.5¢ (39) | -0.220 / -0.157 | +0.13 / +0.11 |
| btc-updown-15m | 4 (3) | 2.25 | 0.69 | -8.1¢ | -0.5¢ (60) | -0.069 / -0.055 | +0.28 / +0.21 |
| eth-updown-15m | 4 (3) | 1.75 | 0.70 | -11.2¢ | 0.1¢ (58) | -0.118 / -0.078 | +0.23 / +0.19 |
| sol-updown-15m | 4 (3) | 2.00 | 0.73 | -9.1¢ | -0.5¢ (49) | -0.004 / -0.042 | +0.35 / +0.22 |
| xrp-updown-15m | 4 (3) | 1.75 | 0.64 | -8.2¢ | 1.2¢ (58) | -0.141 / -0.142 | +0.21 / +0.12 |
| btc-updown-1h | 2 (1) | 1.00 | 0.50 | -4.3¢ | 0.0¢ (46) | -0.112 / -0.006 | +0.24 / +0.26 |
| eth-updown-1h | 2 (1) | 0.00 | 0.00 | -3.2¢ | 2.4¢ (15) | -0.289 / -0.006 | +0.06 / +0.26 |
| sol-updown-1h | 2 (1) | 1.50 | 1.00 | -6.5¢ | -2.8¢ (18) | 0.056 / 0.084 | +0.41 / +0.35 |
| xrp-updown-1h | 2 (1) | 1.00 | 0.67 | -1.6¢ | -3.0¢ (20) | 0.004 / 0.000 | +0.35 / +0.26 |
| btc-strike-hourly | 6 (5) | 0.33 | 0.29 | -5.4¢ | -5.9¢ (8) | -0.002 / 0.015 | +0.35 / +0.28 |
| eth-strike-hourly | 4 (3) | 0.00 | 0.00 | -20.2¢ | — (0) | 0.360 / — | +0.71 / — |
| btc-range-hourly | 5 (4) | 0.00 | 0.00 | — | — (0) | 8.091 / — | +8.44 / — |
| btc-strike-daily | 4 (0) | 1.25 | 0.56 | -3.2¢ | -2.4¢ (28) | 0.034 / -0.104 | +0.38 / +0.16 |
| eth-strike-daily | 3 (0) | 0.00 | 0.00 | -4.5¢ | — (0) | 0.013 / — | +0.36 / — |
| btc-range-daily | 3 (0) | 0.00 | 0.00 | -1.5¢ | -1.5¢ (1) | -0.017 / -0.010 | +0.33 / +0.25 |
| btc-strike-weekly | 2 (0) | 0.00 | 0.00 | — | — (0) | -0.069 / -0.069 | +0.28 / +0.20 |

Daily up/down, and the SOL, XRP and weekly ETH/SOL ladders, produced no replay fills.

**What this shows:**
- **Adverse selection falls with window length.** The fill markout at 60 s is about −15¢ on 5m (all four assets), about −9¢ on 15m, about −4¢ on 1h and about −3¢ on daily strikes. This is the BTC5m residual problem; it shrinks but never turns positive.
- **The pair-completion opportunity grows with window length.** Completed pairs per window: 0.7–1.0 on 5m, 1.75–2.25 on 15m. Completion of first legs: 40–53% on 5m, 64–73% on 15m.
- **Alt 5m offers nothing over BTC5m.** It is +0.02 to +0.13 per $ in the same windows. That is within the noise: the 5m results of all four assets moved together (same 9 windows, highly correlated outcomes).
- **15m is better than 5m on every asset.** The gap is +0.12 to +0.35 per $ on both tests. For BTC, the per-market standard errors give +0.28 ± about 0.05. This is one 42-minute regime: 4 windows against 9, and not independent.
- **The 1h, hourly-ladder and range figures rest on 1–6 fills.** The +8.09 per $ on `btc-range-hourly` is a single fill at 0.11 that won. The 1h, ladder and range rows are **not evidence**.
- **Pair economics for the ladders.** Ladder legs trade too rarely for pair completion; that is the only fill-producing path for this controller. BTC daily strike, the one ladder with flow, completed 56% of first legs.

## 4. Reward share at our size (task 3; MODELLED, nothing paid)

**Method.** Each recorded snapshot is scored with `src/pmus_crypto_rewards.assess`, which applies the venue rule:
- per second, score = DF^ticks-from-best × size;
- each side is walked to Target Size;
- each side's size-adjusted price must lie within Max Spread of the mid, otherwise the second is forfeited for everyone.

Our quote is 1 contract (or $1) on each side at the touch.

**Allocation bases:**
- **Central:** equal split of the pool across the legs carrying the programme id ("never summed per market", polymarket.us/rewards).
- **Upper:** the whole pool per leg × 0.365. 0.365 is the sports late-November ratio of venue-paid to modelled reward under that same whole-pool model; it is a **transfer assumption**. For 100-leg ladders the upper basis would imply payouts of about 100× the pool, and is implausible.

| Series | Programme: pool $/day, target, max spread, DF, legs sharing | Paying seconds (book qualifies) | Our share, 1 contract each side at touch | Central $/day, 1 contract (equal split) | Central $/day, $1 a side | Upper $/day, 1 contract (whole pool per leg × 0.365) |
|---|---|---|---|---|---|---|
| btc-updown-1h | $25, 5000, 0.03, 0.3, 1 | 0.11 | 0.009% | 0.0023 | 0.0215 | 0.001 |
| eth/sol/xrp-updown-1h | $8, 1000, 0.05, 0.3 | **0.00** | 0 | 0 | 0 | 0 |
| btc-updown-1d | $400, 10000, 0.03, 0.3, 1 | 0.05 | 0.001% | 0.0021 | 0.0440 | 0.001 |
| eth-updown-1d | $150, 2000, 0.05, 0.3, 3 | 0.89 | 0.042% | 0.0211 | 0.5435* | 0.023 |
| sol/xrp-updown-1d | $150, 2000, 0.05, 0.3, 3 | 0.00 | 0 | 0 | 0 | 0 |
| eth-strike-hourly, btc-range-hourly | $10 / $8 | 0.00 | 0 | 0 | 0 | 0 |
| btc-strike-daily | $500, 1500, 0.05, 0.4, 100 | 0.11 | 0.070% | 0.0035 | 0.0077 | 0.128 |
| eth-strike-daily | $175, 500, 0.05, 0.4, 77 | 0.21 | 0.066% | 0.0015 | 0.0041 | 0.042 |
| sol/xrp-strike-daily, btc/eth-range-daily | | 0.00 | 0 | 0 | 0 | 0 |
| **btc-strike-weekly** | $400, 1500, 0.06, 0.5, 100 | **0.83** | **0.601%** | 0.0240 | 0.0456 | **0.877** |
| eth-strike-weekly | $150, 500, 0.06, 0.5, 198 | 0.97 | 0.027% | 0.0002 | 0.0005 | 0.015 |
| btc-hit-weekly | $150, 1000, 0.06, 0.5, 16 | 0.05 | 0.019% | 0.0018 | 0.0065 | 0.010 |
| sol-strike-weekly, btc-range-weekly, eth-hit-weekly | | 0.00 | 0 | 0 | 0 | 0 |

\* ETH 1d was decided (mid about 0.02). A "$1 a side" quote there is about 50 contracts of a near-worthless side. That is a residual bet, not a reward trade.

**Points to note:**
- **Hourly programme rows are listed late.** The 19:00Z hourly up/down rows first appeared between 19:43Z and 19:59Z. The 20:00Z hourly ladder legs were **never** listed before they expired. Whether a not-yet-listed second scores is unknown (see the 28 Nov packet, §3).
- **The BTC weekly strike ATM leg is the one thin-touch book.** The best bid held 0.1 contracts, so a 1-contract quote at the touch takes about 1.2% of a side's score. It is also where flow is zero, so a resting quote is rarely filled.
- **The weekly strike quote breaks the pair rule.** Quoting both sides at a 1-tick touch is a pair at 0.99. That breaks the 0.96 rule if both fill, so a real reward quote there must be one-sided or one tick back (DF 0.5 halves the share).
- **No crypto earnings row has ever been read for our account.** Every figure above is MODELLED.

## 5. Ranking at current limits (task 4)

**How the dollar figures are built:**
- **Trading:** the live BTC5m return per $ (−0.97%: matched +$0.004 and residual about −$0.0055 a window on $0.155) applied to the capital each series can absorb at our size. That capital is at most BTC5m's $44.6/day and is capped by the venue's flow. The trading range uses r from −3% to +1% per $.
- **Reward:** the central figure is the equal split; the range runs from 0 up to the upper basis (× 0.365).
- Source: `ranking.json`.

| Rank | Series | Central $/day | Range $/day | vs BTC5m | Main uncertainty |
|---|---|---|---|---|---|
| **1** | **BTC 15m up/down** | −0.43 at a BTC5m-equal r. The replay says r is better by +0.21 to +0.28 per $ (naive controller) | −1.34 … +0.45 | **Replay: better. Calibrated maker edge (§A): equal to BTC5m (+0.12 / −0.33c measured).** The replay advantage is in completion (69% vs 40%), not in maker edge | Whether the replay gap survives the guarded live controller (the replay's level is off by about 35×). 4 windows, one regime |
| 2 | SOL / XRP / ETH 15m | −0.43 (same anchor). Replay +0.12 to +0.35 vs BTC5m | −1.34 … +0.45 | Better in replay, **unconfirmed**: thin books (10–124 at the touch, 1–3 ticks). Not on any tape | Thinness and queue position. No recording |
| 3 | BTC 1h up/down | −0.43 + reward $0.002 | −1.34 … +0.45 | Not shown: 2 windows. Programme pays in 11% of seconds at a 0.009% share | Sample size |
| 4 | SOL / XRP / ETH 1h | −0.20 … −0.43 | — | **Not better**: 4–6 tick spreads, 19–33 contracts/min, programme never qualifies | Thin; 2 windows |
| 5 | BTC strike daily / hourly | −0.43 + reward $0.004 | −1.34 … +0.57 | Not shown: flow 5–42/min, markouts −3 to −6¢, ATM leg drifts | Leg rotation; settlement not in sample |
| 6 | BTC weekly strike (reward-only, one-sided) | about −0.07 + reward $0.024 | −0.28 … +0.97 | **Not better** on the central basis. It is the only line where a reward over $0.1/day is conceivable | Allocation basis (100× range). No PAID crypto evidence. Zero flow means fills are unmeasured |
| 7 | Daily up/down (all) | about $0.00–0.02 | — | Not better: decided within hours. SOL and XRP never qualify late in the day | Only the first hours are tradeable |
| 8 | ETH/SOL 5m, XRP 5m | −0.43 | −1.34 … +0.45 | **Not better**: same −10 to −17¢ adverse markouts, 3-tick thin books, no programme | — |
| — | BTC 5m (baseline) | **−0.43** (LIVE r × $44.6) | — | — | — |
| — | Range / hit / alt weekly ladders, SOL/XRP daily strikes | $0.00 | — | Not tradeable: no flow, books do not qualify | — |

**Per $ of capital.** BTC5m holds about $0.31 resting (two bids of about $0.155). Every series above ranks the same way per $: **none is positive centrally.** The best reward line, the BTC weekly strike, is $0.024/day per about $1 resting on the central basis, against BTC5m's −$0.43/day per about $0.31 resting.

## 6. Recommended next candidate and minimal confirmation

**BTC 15m up/down.** It is not an edge or reward improvement: its measured maker edge equals BTC5m's (≈ 0), and it has no programme (§A). It is chosen because it is the only series with BTC5m-grade depth and the largest capacity ($58), and because its same-sample replay completes far more pairs per window. It also transfers to the existing controller unchanged, apart from window-length parameters such as the no-new-leg cutoff and the late cutoff.

**Minimal read-only confirmation. Describe only; nothing was changed.**
1. **No recorder change is needed.** The read-only `pmus-ws-evidence-recorder` already force-subscribes the live BTC15m window from the clock (`PMUS_WS_ROLLOVER_SECONDS=900`, `PMUS_WS_ROLLOVER_SLUG_PREFIX=cpc-btc-updown-15m-`, per `reports/pmus_sports_recorder_rewards_20261205.md`).
   - It records the book and the **signed trade** stream.
   - Retention is now about 24–43 h, so export the BTC15m slice soon.
2. **Run the BTC5m evaluation tooling on that tape:**
   - tools: `scripts/l5_btc5m_eval/` (residual, attribution, temporary vs permanent);
   - fill model: queue-aware, from the signed trades;
   - sample: at least 100 BTC15m windows (about 25 h);
   - comparison: the BTC5m lane over the same hours.
3. **Pre-register the pass condition:**
   - 15m net per $ ≥ BTC5m + 1 point;
   - residual per $ smaller;
   - both on settled outcomes.
4. **Alt 15m (rank 2) is not on any tape.** Two options:
   - a. **Recorder change.** The recorder accepts one rolling prefix. A small change to accept a comma-separated prefix list would add `cpceth-eth-updown-15m-`, `cpcsol-sol-updown-15m-` and `cpcxrp-xrp-updown-15m-`: 6 more subscriptions, small next to the 64-market add-on cap. This is a code change on the recorder branch, so it needs approval.
   - b. **Keyless poller.** Run `scripts/l5_crypto_eval/poll_books.py`, restricted to the 15m series, as a bounded keyless poller: 4 markets every 12 s, 0.33 GET/s.

**Not recommended now:**
- **Reward farming on crypto ladders.** It is cents on the central basis, and it needs PAID crypto evidence first. The 28 Nov packet's one-market evidence probe remains the only route.
- **Alt 5m.** It has the same adverse profile as BTC5m in thinner books.

## Files

**Evidence:** `reports/evidence/crypto_opportunities_20261205/` (608 KB). Its contents:
- `books.jsonl.gz`: the raw snapshots;
- `meta.jsonl.gz`: leg picks, programme reads and 1 s index prints;
- `outcomes.json`;
- `series_census.json`, `programmes.json.gz`, `updown_grid.json`;
- `series_metrics.json`, `ranking.json`;
- `touch_edge.json`, `touch_ranking.json` (the §A tables).

**Scripts:** `scripts/l5_crypto_eval/`:
- `gw.py`: paced public GET;
- `enumerate_series.py`;
- `poll_books.py`;
- `fetch_outcomes.py`;
- `analyze.py`: reproduces `series_metrics.json` byte-for-byte from the committed evidence;
- `rank.py`;
- `touch_edge.py`, `rank_touch.py`: the §A framework, calibrated to `reports/evidence/dynamic_execution_20261205/market_edge_priors.json` and `reports/evidence/queue_position_20261205/README.md`.

**Reused:**
- `src.pmus_sports_collector.http_get_json` (GET only, public);
- `src.pmus_crypto_rewards.assess` (venue reward rule);
- prior evidence: `analysis/l5/crypto_hourly/CRYPTO_REWARD_PACKET_20261128.md` (listing lag, allocation bases), `data/pmus_crypto_hourly/` (5m/1h listing completeness), and the sports calibration in `reports/l5_sports_winwin_transfer_20261205.md`.
