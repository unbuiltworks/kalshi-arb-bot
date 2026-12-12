# Bosona reference reconstruction and positive-campaign recovery (2026-12-12, OFFLINE)

**Labels.** Bosona figures are OBSERVED public activity of a third-party wallet on Polymarket *international* (Polygon CTF, Chainlink 60 s TWAP settlement). They are not our P&L, not a verified private strategy and not a promotion gate. Our figures are **lane-oracle UNVERIFIED** settlement of logged live fills unless stated; replay figures are MODELLED. Units: *total* = sum over the windows named; *per window* = total / windows. Nothing was deployed, armed or posted. The #251 Grok figures are unverified leads.

Inputs: public `data-api.polymarket.com/v2/activity` (Bosona 8,975 rows, almach 9,043 rows, 2026-12-10 00:00Z to 2026-12-12 02:00Z), gamma `markets?slug=&closed=true` and `data-api /v2/trades?condition=` for 43 windows. Raw pages stay in the scratchpad; sha256 per page in `RAW_MANIFEST.json`. `/trades` v1 and CLOB `prices-history` return 410 (retired); no host was blocked. Scripts: `tools/fetch_raw.py`, `tools/fetch_aux.py`, `tools/reconstruct.py` (re-run is byte-identical), `tools/summarize.py` (-> `TABLES.md`), `tools/l5_compare.py`. Almach was fetched and hashed but not reconstructed.

## 0. Update 2: 2,044 intervals, sizing, incentives (see `SIZING_INCENTIVES.md`)

* Coverage: **2,044 consecutive BTC5m intervals** (2026-12-05 00:00Z to 12-12 01:55Z), Bosona 1,962 traded and 82 no-trade, almach 1,921 and 123, 0 incomplete, official outcomes. Bosona **+10,530 $ total** (+5.37 $/window, ROI +1.8%, CI -1,622 to +22,943); almach +8,216 (ROI +1.5%). Matched +18,653 / residual -7,540 (Bosona). 12-08 to 12-12 now reads 1,109 windows / +9,230: EXTENDED.md's run stopped at 01:10Z.
* **Chronological holdout fails.** In the earlier half (to 12-08 13:10Z), Bosona +892 (ROI +0.2%, matched 0.008/share, excursion +0.025) and almach +144. In the later half, +9,639 / +8,072 (matched 0.11-0.13/share). On the full sample, excursion +0.054 and execution about 0. The same timing (about 96 s to complement) is unpaid in one half.
* Sizing: clusters (same side and price, gaps of 3 s or less) are near **fixed-share** (log-shares on log-price slope -0.23, R² 0.02, with time, role and inventory R² 0.05). They are larger near expiry. This is neither fixed-dollar (L5's design) nor identifiable as a quote rule. Grok's bin means reproduce approximately on the last 8,392 rows; medians are only 7-15 shares.
* Screenshot window 02:30Z: exactly 7 DOWN fills, 172.30 sh / 7.75 $, UP won, zero redemption. Grok's 19 trades fit Bosona's 02:35Z window (19 UP rows, 40.19 $, zero redemption); its ~570 $ is close to almach's 600 $ there.
* Incentives: Grok's maker 63,763 / reward 4,732 / taker 9,195 are verified as all-time wallet-wide totals before the 12-12 payouts. Trade P&L 575,083 and fees 57,306 have no public endpoint here: the leaderboard all-time pnl is 516,028, about 575,083 - 57,306. There is no market attribution. BTC5m has the maker rebate program and `clobRewards` null (no liquidity rewards since September). The 7-day all-in upper bound is +7.5% above trading-only. No controller change.

## 0a. Update: extended sample (see `EXTENDED.md`)

The 41-window block below was a **losing stretch** within a longer, positive record. All BTC5m windows from 2026-12-08 00:00Z to 2026-12-12 01:55Z were reconstructed with no truncation: Bosona traded 1,101 and almach 1,075, all resolved from the official gamma outcome. The block re-computes identically (-301.18).

* Bosona: **+8,719 $ total** (+7.92 $/window, ROI +3.4%, hour-block 95% CI -1,294 to +19,219). Matched +18,580, residual -9,734; 675 dual windows +19,197, 426 one-sided -10,478. almach: +7,262 $ total (ROI +3.1%, CI includes zero).
* The mechanism is unchanged at 25x the sample. 1 - pair cost = **excursion +0.091 / execution +0.017** per matched share (almach +0.112 / +0.012). The median complementary fill comes after 97 s. 39% of matched shares cost > $1. Opening lots have no positive unconditional settlement value (Bosona -0.039 per share).
* Fees are **visible** on 0.8% of rows (taker, 0.05 x q x p(1-p), already in cost). Rebates are wallet-wide rows and are not added.
* Gap to L5 on the same 130 windows: it is explained by the **completion acquisition price** (matched margin 0.166 vs 0.076 per $). It is not explained by completion probability (L5 completes more often), opening selection (the wallets have no opening edge) or visible incentives. Size cannot be identified from fills.
* Grok #251: the expanded-sample counts reproduce (507/343 vs 506/344; 181 vs 182 pairs > 1). The 400-window P&L split does not (Bosona last 400: +4,725 with residual -1,739, vs Grok +6,070 / -177).
* No controller change.

## 1. Sample (no survivor selection)

All 42 consecutive BTC 5m windows 2026-12-11 14:00-17:25Z (41 traded by Bosona), plus the 18:35Z window quoted in #251. This is the **same clock time as our dsab24/dsob24 campaigns**. Per-window ledger: `TABLES.md`.

Ledger rules: one activity TRADE row = one lot at its own price; FIFO pairing of each new lot against the oldest unpaired lots of the other side (pair cost = UP lot + DOWN lot price; no averaging, no proportional removal); MERGE = cash once, never profit; payout = remaining winning shares (gamma outcome); REDEEM rows are a cross-check only (they equal the payout in every window that redeemed in range); fees are **not visible** in activity rows. No SELL rows.

## 2. Bosona in the block (OBSERVED; totals over 41 traded windows)

| | value |
|---|---|
| buys / two-sided / one-sided / merged windows | 398 / 25 / 16 / 8 |
| net (merge + payout - cost) | **-301.18 $ total**, -7.35 $ per traded window; cost 8,875 $ (ROI -3.4%) |
| matched (FIFO) / residual (FIFO) | +850.42 / -1,151.55 |
| winning / losing windows | 19 / 22 |
| with the 18:35Z window (42) | +21.40 total (+0.51 per window) |

Bosona lost money in this 3.5 h block: matched profit is real, but one-sided and heavy residuals lost more. (901b3ac4 found +2.1% ROI over 14 days; short blocks can lose.)

## 3. Claim checks (#251 leads)

| lead | reconstruction | verdict |
|---|---|---|
| 1289 UP @ .353 + 1500 DOWN @ .481, "pair cost .91" | window 18:35Z (13:35 ET): 1289.3 @ 0.353 / 1499.9 @ 0.481; simple sum **0.834**; exact FIFO matched cost **0.828**; merged 1289.3; residual 210.5 DOWN won; net +322.59 | quantities verified; .91 is wrong |
| 400 UP @ .022 + 400 DOWN @ .723 (09:45 ET) | window 14:45Z: 400.09 @ 0.022 / 400.12 @ 0.723; simple and FIFO **0.745**; fully merged; net +102.11 | verified (chronology below) |
| 25 windows / 826 buys; 24 two-sided, mean simple sum .744 (median .763), 18/24 < .90 | consecutive block: 41 windows / 398 buys; 25 two-sided, mean **0.899**, median **0.906**, 12/25 < .90 | **not reproduced**; the lead's set is unknown and looks selected |
| 16/25 merged; first buy DOWN 18/25 | 8/41 merged; first DOWN 19/41 | not reproduced |
| 41.3% of later buys to the underweight side; lag < 70 s | 37.1% by count (35.0% by $), 43.7% with 18:35Z. **Opportunity baseline**: 53.9% of other traders' $ volume in the same windows was on the wallet's light side. FIFO completion lag (qty-weighted) median **132 s** (p25 21, p90 197) | no light-side preference once opportunity is conditioned; lag ~2 min |
| simple averages after merges are not exact matched costs | agreed; all costs here are FIFO per lot | |

Chronology of the 09:45 ET example (fills grouped within 10 s; `cons` = tape median of the bought side over the prior 10 s): DOWN 24.7 @ 0.439 (1-13 s), DOWN 15 @ 0.517 (66-70 s), DOWN 36 @ 0.457 (84-87 s), DOWN 18.9 @ 0.470 (171 s), UP 10.1 @ 0.210 (196 s), **DOWN 305.5 @ 0.803 (225-244 s, cons 0.81)**, **UP 390 @ 0.017 (258-268 s, cons 0.06)**. The .745 comes from a late heavy buy of the favourite at ~0.80 plus a near-expiry longshot at ~1.7c, not from a cheap early pair. The 18:35Z window has the same shape: UP 750 @ 0.60 (103 s), DOWN 1,500 @ 0.481 in 75 lots (130-144 s), UP 539 @ 0.010 (264-265 s).

## 4. Why the pair cost is low (OBSERVED decomposition; INFERRED reading)

Per matched share, `1 - pair cost = excursion + completion edge`: excursion = first side's consensus at completion minus the first lot's price; completion edge = consensus minus price of the completing lot. Block, 6,098 matched shares: **excursion +0.125, completion edge +0.014** (sum = 1 - 0.861 mean FIFO cost). FIFO matched cost, qty-weighted: p10 0.34, p25 0.61, **p50 0.94**, p75 1.05, p90 1.47; 70.3% of matched shares <= 0.96, **25.9% > 1.00**.

So the low average cost is mainly **price excursion**: an early lot, a ~2-minute wait, then completion on the side that has fallen (COMPLETE lots: bought side fell 0.16 in the prior 60 s). The same mechanism produces the large residual losses when the move goes the other way, and a quarter of matched shares cost more than $1.

Information / queue: Bosona's lots are almost certainly **maker fills** (INFERRED: 486 of its transactions appear in the public tape under another wallet; in 191 of 212 exact time/side/price matches the tape row is another wallet *selling* that outcome). Markouts (consensus 5 s / 30 s after the fill minus fill price, qty-weighted): OPEN +0.017 / +0.054, COMPLETE +0.008 / +0.027, EXTEND +0.004 / -0.001. OPEN and COMPLETE are not adversely selected in this sample; EXTEND is flat. This is consistent with better queue position, faster information, or quoting at the right moment; fills cannot separate these and do not prove a faster feed.

Replenishment after fills (fill-to-fill gaps; placement time is not observable): same-side re-buys are mostly **bursts < 5 s** (264 lots, 3,094 $, markout30 +0.015; typically one resting order hit by several takers) or **patient > 20 s**. Re-buys **5-20 s** after the previous same-side lot are rare (15 lots, 407 $, 4.6% of $) and **adverse** (markout30 -0.036), like ours. 20-60 s: 27 lots, -0.009; > 60 s: 16 lots, -0.005.

## 5. Same FIFO ledger on our live fills (lane-oracle UNVERIFIED; STEP book mid)

| campaign | FIFO matched cost q-wtd mean (p10 / p50 / p90) | <= 0.96 | completion lag p50 | COMPLETE markout30 | EXTEND (quote age 5-20 s) markout30 |
|---|---|---|---|---|---|
| larger24 (+) | 0.940 (0.83 / 0.96 / 1.00) | 82% | 12 s | +0.022 | -0.021 |
| acab24 (+) | 0.926 (0.79 / 0.95 / 0.98) | 78% | 18 s | -0.036 | -0.001 |
| fcvab24 (+) | 0.925 (0.85 / 0.94 / 0.97) | 88% | 21 s | -0.009 | +0.111 |
| dsab24 (-) | 0.933 (0.89 / 0.95 / 0.98) | 88% | 22 s | -0.050 | +0.010 |
| dsob24 1605 (-) | 0.920 (0.85 / 0.95 / 0.98) | 73% | 11 s | -0.004 | -0.006 |
| dsob24 1830 (-) | 0.946 (0.89 / 0.96 / 0.97) | 79% | 11 s | +0.004 | -0.016 |
| integ24 (-) | 0.939 (0.88 / 0.96 / 1.00) | 70% | 7 s | -0.008 | -0.062 |

Our matched cost is tight (0.92-0.95) because completion is capped near 0.96 and happens 7-22 s after the first lot; Bosona's is wide (0.34-1.47, mean 0.86) because it waits ~2 min and accepts > $1 pairs. Our markout uses the first STEP mid >= 30 s later (book, not tape): levels are only roughly comparable. Nearly all our live fills land 5-20 s after placement because quotes are refreshed every few steps, so in live data that bucket is the base rate, not a distinct adverse group: the replay's "5-20 s adverse replenishment" should be read as "replenishment", not as a quote-age effect.

## 6. Positive campaigns: configs, SHAs, economics (logged live fills; lane-oracle UNVERIFIED unless venue)

SHAs from Railway list-deployments (read-only; variable values not read). The straddle EFFECTIVE_CONFIG is **identical** in every campaign (clip 0.05, exposure 2.00, side 1.20, unmatched 0.40, window loss 0.50, completed pair cap 0.96, pair ceiling 0.99, requote 2 ticks, leg max age 240 s, no entry after 270 s, taker off). The differences are code SHA and feature arms (STEP-logged; `../replay_baseline/config_fingerprint.py`). Fees are 0 in every campaign.

| campaign | SHA | arms | windows | net total | matched | residual | net / window | settle source |
|---|---|---|---|---|---|---|---|---|
| larger24-20261210-2325z | 49df6654 | accumulation ALL, open-offset ALTERNATE | 21 | **+0.0107** | +0.2265 | -0.2158 | +0.0005 | 20 own, 1 venue |
| acab24-20261211-0315z | ccd2b79e | + adaptive completion ALTERNATE (per APPROVAL_QUEUE; not in STEP) | 17 | **+0.0327** (A -0.0077 / B +0.0404) | +0.2021 | -0.1694 | +0.0019 | 17 own |
| fcvab24-20261211-0550z | bd3bfbe9 | + AC ON, FCV ALTERNATE | 23 | **+0.1338** (A +0.0097 / B +0.1241) | +0.2673 | -0.1335 | +0.0058 | 19 own, 4 venue |
| dsab24-20261211-1400z | 72f1a2a8 | + FCV ON, **DYN_SIZE ALTERNATE** (post-lock replenish) | 23 | -0.0255 | +0.3358 | -0.3613 | -0.0011 | 22 own, 1 venue |
| dsob24-20261211-1605z | a6c3a24e | same | 24 | -0.0314 | +0.6765 | -0.7079 | -0.0013 | own |
| dsob24-20261211-1830z | a6c3a24e | same | 24 | -0.0685 | +0.3064 | -0.3749 | -0.0029 | own |
| integ24-20261211-2110z | e8fe8226 | DYN_SIZE ON, MAKER_EXEC FACTORIAL | 13 | -0.0761 | +0.0861 | -0.1622 | -0.0059 | own |

These totals match the venue figures recorded in APPROVAL_QUEUE (larger24 +0.0107; acab24 -0.0077/+0.0404; fcvab24 +0.0133/+0.1267 with one window then pending). Positive three: +0.1772 total over 61 windows (+0.0029 per window). Later four: -0.2015 over 84 windows (-0.0024 per window). Residual per window doubled (-0.0085 -> -0.0203 on the ds campaigns); matched per window rose less (+0.0114 -> +0.0186). **The config change that matters is dynamic sizing / post-lock replenishment**: in the ds campaigns DYN_SIZE arm B settled -0.1194 over 36 windows (-0.0033 per window) vs arm A -0.0060 over 35 windows (-0.0002 per window). Live (lane-oracle), small, unverified, but in the same direction as the modelled replenishment finding.

## 7. PMUS vs Polymarket international (no parity assumed)

* Settlement: international BTC up/down resolves on Chainlink Data Streams 60 s TWAP. Our lane's SETTLE_RECON compares its own oracle with the venue strike, and most windows are UNVERIFIED (venue unreadable). Equivalence of the PMUS index with Chainlink is **not established**.
* Netting: PMUS has one instrument per market and one side at a time; a completion fill cashes out against the open position immediately (repo: `wallet_reconstruction_20261208/README.md` section 8, from PMUS docs). No merge, and "both sides held" cannot exist, so Bosona's late longshot buys would simply reduce our position at fill time. Capital: PMUS margins resting bids at the worse side; Bosona funds both legs until merge.
* Fees/incentives: our controller costs PMUS taker fees at 0.095*p*(1-p), maker 0, no rebate assumed (`src/l5_btc5m_controller.py`). Bosona's fees are invisible; its rebates are wallet-wide and not attributable.
* Scale: Bosona's median window cost is ~$180 against our $0.05 clip and $2 cap; queue and depth effects do not scale linearly.

## 8. Controller correction: **not implemented**

1. Bosona's 5-20 s re-buys are adverse too, but there are 15 lots in one block. That confirms the known finding; it adds no new acquisition rule.
2. Patient excursion completion is what lowers Bosona's pair cost, and it is also what produced its -301 $ block loss through residuals. It is a variance trade, not a demonstrated edge, and adopting it would mean loosening the 0.96 completion discipline, which is ruled out.
3. The replay harness has **no parity with live** on the same windows (logged placements replay at -1.71 vs live +0.18 over 61 windows; `../replay_baseline/README.md`). A correction validated on it would not be evidence.

`src/l5_btc5m_accum_ctrl.py` is unchanged. The strongest available signal is the live DYN_SIZE A/B: keep post-lock replenishment OFF and measure further with live or shadow data, not replay.

## 9. Missing evidence

* Bosona order placement times, cancels, a per-fill maker/taker flag (only inferred from tape attribution), and fees.
* Order book depth before each Bosona fill (only the public trade tape is available).
* A longer unselected sample (this is 42 windows); almach not yet reconstructed.
* Venue-verified settlement for most of our windows; CLOSE-line fills in the baseline; hybridcycle20/dom20 not re-exported.
* A replay with demonstrated live parity.
