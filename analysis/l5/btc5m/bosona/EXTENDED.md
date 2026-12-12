# Bosona and almach: extended BTC5m reconstruction (2026-12-12, OFFLINE)

**Labels.** Wallet figures are OBSERVED public activity of third-party wallets on Polymarket *international* (`bosona` 0xc2ad…40ed, `almach` 0x3725…ad88). They are not our P&L, not a verified private strategy and not a promotion gate. L5 figures are our logged live fills, settled by the **lane oracle (UNVERIFIED)**. Bootstrap CIs are 95% percentile intervals over **hour blocks** (12 consecutive windows per block, B = 1000, seed 7). Units are stated per row: **total** = sum over the windows named; **/window** = total / windows; **/share** = per contract. Nothing was deployed, armed or posted, and no credentials were used.

## 1. Coverage and data integrity

| item | bosona | almach |
|---|---|---|
| activity fetch (`/v2/activity`, cursor) | 2026-12-07 23:00Z to 2026-12-12 02:30Z, 21 pages, 20,322 rows | same range, 20 pages, 19,583 rows |
| oldest row returned / range start | 23:00:35Z / 23:00:00Z (**reached the start; not truncated**) | 23:00:33Z |
| last page `has_more` | false | false |
| analysis windows (start 12-08 00:00Z to 12-12 01:55Z; 1,172 possible) | **1,101 traded, all resolved** | **1,075 traded, all resolved** |
| windows with a lot in the 1 h pre-range buffer | none can be cut: a window's fills, merges and redeems fall at or after its start, and the fetch runs 35 min past the last window's close | same |
| market tapes (`/v2/trades?condition=`) | 1,141 conditions, 1 to 5 pages each, **0 with has_more on the last page** | (shared) |
| row types in range (all markets) | BUY 17,112; REDEEM 2,579; MERGE 621; MAKER_REBATE 5; TAKER_REBATE 5; **no SELL** | BUY 16,434; REDEEM 2,502; MERGE 637; rebates 5 + 5; no SELL |
| REDEEM cash = remaining winning shares | 645 of 647 windows | 615 of 617 |
| re-fetch vs first fetch (12-10 00:00Z to 12-12 02:00Z) | every first-fetch row present; 26 rows new (late indexing near the old end) | 30 new |
| first block (12-11 14:00-17:25Z, 41 windows) re-computed | **-301.18, identical** to FINDINGS §2 | |

Settlement uses the **official gamma `outcomePrices`** of each closed market (1,141 of 1,141 resolved; `feeType = crypto_btc_5m_15m_fees`, `feesEnabled = true`, maker rebate share 10,000 bps for every window).

**Fees are visible.** On 91 of 11,241 Bosona BTC5m trade rows (87 of 10,937 almach) `usdc_size` exceeds `size x price` by exactly **0.05 x q x p(1-p)**, which is a taker fee included in the row's cash. These fees ($127.14 Bosona, $128.08 almach) are already in cost. The other 99.2% of rows carry no fee, which is consistent with maker fills (INFERRED). **Rebates** are wallet-wide rows with no market id. Over 4.1 days in all markets: Bosona maker $475.87 and taker $22.88; almach maker $443.46 and taker $20.95. They are **not added** to any window P&L below.

Raw pages are kept in the session scratchpad. The sha256 of every page (40 activity pages and 3,401 gamma/tape files) is in `RAW_MANIFEST_EXTENDED.json`. Scripts: `tools/fetch_raw.py`, `tools/fetch_aux.py`, **`tools/extended.py`** (all tables), **`tools/reconcile_grok.py`** (section 6), `tools/l5_compare.py`. The ledger rules are unchanged from FINDINGS §1 (FIFO per lot, merge = cash once, payout from the official outcome).

## 2. Headline economics (OBSERVED; total over all windows, 95% CI)

| | bosona (1,101 w) | almach (1,075 w) | both, 1,036 common windows: bosona / almach |
|---|---|---|---|
| net total $ | **+8,719** [-1,294, +19,219] | **+7,262** [-2,931, +16,074] | +8,456 / +7,599 |
| net /window $ | +7.92 [-1.17, +17.35] | +6.76 [-2.72, +14.89] | +8.16 / +7.34 |
| cost total $ / ROI | 254,697 / **+3.4%** [-0.5, +7.3] | 235,913 / **+3.1%** [-1.2, +6.9] | +3.4% / +3.3% |
| matched (FIFO) total $ | +18,580 [13,084, 24,097] | +20,799 [13,601, 27,361] | +18,213 / +20,582 |
| residual (FIFO) total $ | -9,734 [-17,090, -1,423] | -13,409 [-20,015, -7,212] | -9,629 / -12,851 |
| dual windows: n / net total | 675 / **+19,197** [11,297, 27,772] | 656 / **+16,107** [6,482, 24,771] | |
| one-sided windows: n / net total | 426 / **-10,478** [-16,256, -5,166] | 419 / **-8,846** [-13,311, -4,194] | |
| per day (net $, ROI) | 12-08 +1,584 (2.4%); 12-09 +657 (0.9%); **12-10 +6,626 (10.5%)**; 12-11 +562 (1.1%) | 12-08 +2,888; 12-09 -330; 12-10 +3,854; 12-11 +754 | |

Both wallets are positive over 4 days, but **neither total excludes zero** under hour-block bootstrap: a single day (12-10) contributes 76% of Bosona's total. One-sided windows lose and dual windows win, in every sub-sample.

## 3. Mechanism metrics (per share unless stated; 95% CI)

| metric | bosona | almach | L5 live (145 w) |
|---|---|---|---|
| matched profit /matched share | **0.104** [0.074, 0.134] | **0.119** [0.082, 0.155] | 0.069 [0.059, 0.078] |
| FIFO matched cost, q-wtd mean | 0.896 | 0.881 | 0.931 |
| matched fraction (2 x matched / shares bought) | 0.532 [0.502, 0.561] | 0.553 [0.517, 0.583] | 0.833 [0.745, 0.911] |
| matched fraction by $ | 0.631 | 0.651 | 0.930 |
| residual cost recovery (payout / residual cost) | **0.896** [0.805, 0.986] | 0.837 [0.747, 0.916] | **0.000** (0 of 50 residual windows won) |
| P(complementary fill in window) | 0.613 [0.576, 0.648] | 0.610 [0.573, 0.646] | 0.910 [0.864, 0.954] |
| time to first complementary fill, median | 97 s | 95 s [86, 102] | 14 s [11, 24] |
| FIFO completion lag, q-wtd median | 99 s | 92 s | 16 s |
| median opening price / median window cost $ | 0.44 / 120 | 0.44 / 112 | 0.41 / 0.11 |

**Unconditional settlement value** = (1 if the lot's side won, else 0) minus price, q-weighted over **every** lot in the class. It does not condition on later completion.

| lot class | bosona: /share [CI]; total $; avg px | almach | L5 |
|---|---|---|---|
| first lot of window (OPEN) | **-0.039** [-0.085, +0.009]; -4,372; 0.449 | +0.003 [-0.042, +0.039]; +292; 0.419 | +0.044 [-0.023, +0.116]; px 0.419 |
| opening burst (first side, < 5 s from first lot) | -0.011 [-0.046, +0.027]; -1,919 | +0.013 [-0.022, +0.044]; +2,104 | = OPEN |
| replenishment (same-side lot to the heavy side, after the burst) | **+0.026** [+0.002, +0.052]; +6,864; 0.309 | +0.016 [-0.008, +0.042]; +3,716; 0.314 | +0.010 [-0.074, +0.101]; 0.234 |
| COMPLETE (lot to the light side) | +0.016 [-0.000, +0.036]; +3,901; 0.419 | +0.007 [-0.020, +0.032]; +1,570; 0.410 | **-0.031** [-0.131, +0.058]; **0.562** |

Opening lots have **no positive unconditional value** for either wallet. By opening-price bucket, every bucket from 0.00 to 0.70 has a negative opening-lot edge for Bosona (0.45-0.55: -0.119, n = 163). Only 0.70+ is positive (+0.077, n = 137). The wallets' value comes from what follows the open, not from picking the open.

**Matched cost distribution** (FIFO, q-weighted):

| | p10 | p25 | p50 | p75 | p90 | <= 0.96 | > 1.00 | $ lost on > 1.00 pairs |
|---|---|---|---|---|---|---|---|---|
| bosona | 0.48 | 0.68 | 0.94 | 1.05 | 1.29 | 52.8% | **38.9%** | -13,253 |
| almach | 0.43 | 0.70 | 0.92 | 1.03 | 1.29 | 55.6% | 35.2% | -11,683 |
| L5 live | 0.86 | 0.90 | 0.95 | 0.96 | 0.98 | 79.8% | 5.1% | -0.07 |

**Price excursion vs execution** (per matched share; 1 - pair cost = excursion + execution, exactly; tape coverage 98% / 97.5% of matched shares):

| | excursion | execution (completion px vs tape consensus) | sum = 1 - mean cost |
|---|---|---|---|
| bosona all | **+0.091** [0.064, 0.121] | +0.017 [0.010, 0.024] | 0.108 |
| almach all | **+0.112** [0.078, 0.145] | +0.012 [0.006, 0.018] | 0.124 |
| bosona, first block (FINDINGS §4) | +0.125 | +0.014 | 0.139 |

The 41-window finding holds on 1,101 windows: **about 85-90% of the matched margin is price excursion** (open early, wait about 95 s, complete the side that fell), and about 15% is execution against the tape.

**Size** (Bosona window-cost quintiles; almach is similar): ROI -31% / -5% / +3% / +10% / +2%, and P(dual) 0.20 / 0.49 / 0.71 / 0.77 / 0.90. Small windows are mostly abandoned one-sided opens. Size is set after the fact by whether completion happens, so it is **not identifiable as a cause** from fills.

## 4. Same windows as L5 (L5 live campaigns 12-10 23:25Z to 12-11 22:10Z)

| | L5 live (130 w with Bosona) | bosona, same 130 | L5 (127 w with almach) | almach, same 127 |
|---|---|---|---|---|
| net total $ | +0.013 [-0.96, +1.08] | +1,742 [-1,279, +4,423] | +0.257 | +1,464 [-681, +3,617] |
| ROI | +0.1% [-4.3, +4.3] | **+6.1%** [-4.6, +17.2] | +1.1% | +5.8% [-2.3, +14.9] |
| matched /matched share | 0.070 | 0.142 | 0.071 | 0.122 |
| matched fraction by $ | 0.930 | 0.638 | 0.940 | 0.667 |
| residual recovery | 0.00 | 0.88 | 0.00 | 0.90 |
| P(complement) / median time | 0.92 / 16 s | 0.65 / 91 s | 0.93 / 17 s | 0.62 / 104 s |
| OPEN unconditional value /share | +0.058 | +0.037 | +0.064 | -0.004 |
| COMPLETE unconditional value /share; px | -0.046; 0.570 | +0.019; 0.391 | -0.037; 0.565 | +0.007; 0.452 |
| excursion / execution | n/a (no tape for PMUS) | +0.116 / +0.027 | | +0.120 / +0.007 |

L5 output of `tools/l5_compare.py` on the 7 sanitized campaigns is unchanged from FINDINGS §5 (matched cost 0.92-0.95, completion lag p50 7-22 s). L5 total over 145 windows: -0.0243 (it matches the sum of the 7 campaign totals).

## 5. What explains the L5 gap (fills only; no private rules inferred)

ROI decomposes exactly as `f x m + (1 - f) x (r - 1)`: f = matched fraction by $, m = matched profit per $ of matched cost, r = residual recovery. On the same windows: Bosona f 0.638, m 0.166, r 0.877 -> 6.1%; L5 f 0.930, m 0.076, r 0.000 -> 0.1%. Each component of L5 is replaced by the wallet's value, one at a time:

| hypothesis | test | L5 ROI with the wallet's value (Bosona / almach) | verdict |
|---|---|---|---|
| **acquisition price at completion** (matched margin) | m: 0.076 -> 0.166 | **+8.5% / +7.1%** | **explains the gap.** L5 completes at 0.56-0.57, the wallets at 0.39-0.45, after about 95 s of excursion |
| **completion probability** | f: 0.93 -> 0.64 | -31% / -28% | **does not explain it.** L5 completes more often (0.92 vs 0.62), and with r = 0 less completion would be worse |
| residual recovery | r: 0 -> 0.88 | +6.2% / +6.5% | arithmetically closes the gap, but L5's residual is small (7% of $), and 0/50 wins is partly structural: PMUS nets opposite fills, and CLOSE-line fills are not in the baseline. Treat as unverified |
| **opening selection** | OPEN unconditional value | L5 +0.044 to +0.064, wallets -0.039 to +0.003; Bosona open-lot edge negative in every bucket below 0.70 | **does not explain it.** The wallets have no opening edge |
| **size** | ROI by cost quintile | confounded with completion (P(dual) 0.20 -> 0.90); L5 is about 1,000x smaller | **not identifiable** from fills |
| **venue / incentives** | visible fees and rebates | wallet taker fees $127 (0.05 x q x p(1-p) on 0.8% of rows); maker rebates $476 wallet-wide over 4 days, at most 5.5% of Bosona's BTC5m net even if all were BTC5m. PMUS: maker 0, no rebate assumed, no merge, one-sided netting | **a small share** of the wallets' result; settlement-source and netting differences remain unquantified |

Reading (INFERRED from aggregates only): the wallets' edge is the margin of patiently completed pairs. That margin is mostly price excursion and comes with a fat right tail of > $1 pairs (35-39% of matched shares) and losing one-sided windows. L5 completes quickly at about 0.93, so it keeps the floor but captures half the margin. Copying the wait would also import the variance that produced the -301 $ block and the 4.1-day CI that includes zero. **No controller change follows from this.** The 0.96 completion discipline and the "no proven accumulation rule" status stand.

## 6. Reconciliation with the #251 Grok figures (unverified leads)

| lead | this reconstruction | agree? |
|---|---|---|
| Bosona 400 windows: +6,070 total, matched +6,248, residual -177, 164 one-sided -3,384, 236 dual +9,454 | **last 400** (12-10 22:05Z to 12-12 01:50Z): +4,725; matched +6,501 (avg-cost split +6,485); residual -1,739; **167 one-sided -3,757; 233 dual +8,482**. First 400: +294. No contiguous 400-window slice reproduces Grok's numbers (closest: +5,907 / one-sided 153 -3,589 / dual 247 +9,496) | counts and matched agree within 5%; **residual and total do not** (-177 vs -1,739) |
| identity 145 x 83.62 - 249 x 49.41 = -177.19 (residual-win windows x mean - losing x mean) | last 400: 383 residual windows, **134 win x 61.71 - 249 lose x 40.19 = -1,739**. The 249 losing count matches exactly; the winning count (145 vs 134) and **both means differ** | the arithmetic is internally consistent, but its winning-residual mean is about 22 $ too high. Likely an average-cost or merge-lot error on winning residuals (merged shares counted as residual payout); not confirmable |
| almach 400: +5,947; matched +7,948; residual -2,001; one-sided -2,405; dual +8,352 | last 400: +3,282; matched +6,403; residual -3,101; one-sided (172) -3,422; dual (228) +6,704. First 400: +2,953. Closest contiguous slice: +5,597 | **not reproduced** |
| almach identity 152 x 70.43 - 238 x 53.39 = -2,006 | last 400: 146 win x 49.02 - 246 lose x 41.70 = -3,101 | not reproduced |
| expanded: Bosona 850 (506 dual / 344 one-sided) | **last 850: 507 dual / 343 one-sided**; net +7,516; matched +13,469; residual -5,873 | **counts agree** (one window shift) |
| almach 854 (511 dual) | last 850: 509 dual / 341 one-sided; net +4,936 | counts agree |
| Bosona 182 of 506 dual windows with simple pair cost > 1 | 181 of 507 | agree |
| median opening price 0.49 | 0.44 (row level and window level) | **disagree** |
| median inter-fill gap 11 s; 73% same-side; ~50% underweight | per activity row: 0 s, 90%, 34%. Grouped into (second, side) events: **14 s, 74%, 44%** | agree once rows are grouped into events. The underweight share is not a preference: FINDINGS §3 opportunity baseline is 54% |

Fees: Grok's figures do not state fees. Here, the 0.8% of rows with a visible taker fee have it in cost; the rest show none. Sampling: the expanded counts match our latest 850 windows, so Grok's sample is probably chronological (not selected). Its 400-window P&L split does not reproduce.

## 7. Missing evidence

* Placement times, cancels, a per-fill maker flag (inferred only from fee absence and tape attribution), and the order book before fills.
* Per-market attribution of rebates (wallet-wide rows only).
* Longer history: the API reached the requested start, but 4.1 days is dominated by one day (12-10). More days would tighten CIs. The API showed no paging limit in this range.
* Venue-verified settlement for most L5 windows, CLOSE-line fills, and PMUS index vs Chainlink equivalence.
