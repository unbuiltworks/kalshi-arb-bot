# PMUS reward economics: PAID vs SKIPPED, and the MIN @ POR payout model (2 Dec 2026)

Read-only. No deploy, no Railway setting change, no order, no volume read. Labels:

| Label | Meaning |
|---|---|
| **PAID** | a venue `/v1/incentives/earnings` row with status PAID. The only reward money. |
| SKIPPED / PENDING | venue rows that are **not money** |
| MODELED | arithmetic in this document (or the bot's `REWARD_LEDGER`, which labels itself THEORETICAL). Never money, never earnings. |

Confirmed reward payments for `aec-nba-min-por-2026-12-01`: **$0.00** (no venue row for this slug in any `REWARD_CHECK` through 2 Dec 05:56Z).

Sources: `REWARD_CHECK` and `REWARD_LEDGER` log lines of service `pmus-spring-l5-probe` (deployment `54557d4e`), read 2 Dec 04:00-06:45Z, plus the earliest lines still in the log store (22 Nov 01:19Z); `account/reward_rows.csv`, `account/reward_check_summaries.jsonl.gz` and `campaigns/*/{markets,orders}.csv` on `data/l5-sports-evidence`; venue docs captured on `analysis/l5-economics-20261202` (`data/pmus_crypto_rewards_20261128/venue_docs/incentives_liquidity.md`, 28 Nov; `data/pmus/sports_incentives_2026-09-10/doc_incentives_liquidity.md`, earlier capture); the MIN @ POR reconstruction on `dev/l5-avgdown-gate`. Working CSVs: `/tmp/claude-0/-home-user-kalshi-arb-bot/dfd6c478-98b1-5b09-ba6a-de4e42bef2ef/scratchpad/rewards/` (not durable).

## 0. Answers in brief

1. **No new rule appears in the data on 27 Nov. Our earnings simply got too small.** SKIPPED is not new. At 22 Nov 01:19Z, before any row dated 27 Nov existed, the account already had 63 SKIPPED rows ($3.96) beside 120 PAID ($22.79). Every row dated 27 Nov or later is small. The largest is $0.15, and the largest ET-day total for the account is $0.67 (27 Nov). The venue documents "Rewards under $1.00 are not paid out", and every one of these rows is under $1.00 whether you count per row, per program family per day, or per account per day. That rule alone explains why all of them were SKIPPED.
2. **The exact rule that decides PAID vs SKIPPED is not identifiable from our data.** Rows carry no program id, time period or skip reason. Earlier rows under $1 were often PAID: 50 of the 52 PAID rows we can see are under $1 (as low as $0.01), and ET days with totals of $0.72 (15 Nov), $0.86 (25 Nov) and $0.37 (26 Nov) were fully or partly paid. So the minimum is not applied per row, and it is not a plain per-account-day all-or-nothing rule either (17, 25 and 26 Nov each have PAID and SKIPPED rows). Best-supported hypothesis: the documented $1 minimum applies at the venue's program × time-period grouping, which we cannot see. Section 1.4 lists what would confirm it.
3. **What did change, with evidence:**
   - Earnings per day collapsed. The 18 Nov total was $8.26, including table-tennis rows of $3.40, $1.88 and $0.74. From 25 Nov, days total $0.02-$0.86.
   - The bot's footprint was tiny: 0.2-3 contracts per order, mostly 1+ ticks behind best.
   - New programs from 25 Nov (NBA live and CFB tiers, `*_20261125`, created 24 Nov ~23:00Z) have target sizes of 4,500-103,000 contracts and produced no rows for us at all.
   - The 28 Nov capture of the venue doc adds a **Max Spread** rule that the earlier capture lacks. Seconds that fail it are forfeited for everyone. The NBA program has no max spread (`max_spread null`).
   - The timing of the SKIPPED status did not change. Rows dated 25-30 Nov sat PENDING and were all resolved together between 1 Dec 12:09Z and 2 Dec 02:47Z: 5 PAID ($1.01) and 26 SKIPPED ($1.02).
4. **MIN @ POR (MODELED).** Over the 04:13-06:05Z window we had 2,737 resting contract-seconds and 396 qualifying contract-seconds (14.5%). Our own score was 30.6 score-seconds, against about 356,000 of competing score on each second. Modeled reward is **$2e-7 to $1.5e-6**. Scaled to $25 per order it is still **$0.00005-$0.0003**. Modeled inventory cost at the same scale is $11.7 (5-minute markout) to $112 (this game's settled outcome per filled contract). Every size from $1 to $25 is **net negative**, and none comes within a factor of 3,000 of the $1 minimum.
5. **Size to clear the minimum (MODELED).** At last night's positions and times you would need about 10^6-4×10^6 times the resting size, which is no longer a real order (about $150k-$630k per order). Even sitting at the best price for the whole live period, a single side would need about 12,700 contracts resting continuously (about $7,600 at 0.60) to model $1. At the observed fill rate that size would be filled many times over.

## 1. Part 1: venue reward rows

### 1.1 Status totals over time (REWARD_CHECK `by_status`)

| First seen (UTC) | Rows | PAID n / $ | PENDING n / $ | SKIPPED n / $ |
|---|---|---|---|---|
| 22 Nov 01:19 (earliest line in the log store) | 183 | 120 / 22.79 | 0 | **63 / 3.96** |
| 22 Nov 21:08 | 185 | 120 / 22.79 | 2 / 0.04 | 63 / 3.96 |
| 23 Nov 16:47 | 187 | 120 / 22.79 | 4 / 1.34 | 63 / 3.96 |
| 28 Nov 15:50 | 197 | 122 / 24.09 | 10 / 0.86 | 65 / 4.00 |
| 28 Nov 21:36 | 214 | 122 / 24.09 | 27 / 1.90 | 65 / 4.00 |
| 1 Dec 12:09 | 218 | 122 / 24.09 | 31 / 2.03 | 65 / 4.00 |
| 2 Dec 02:47 / 04:56 / 05:56 | 218 | **127 / 25.10** | 0 | **91 / 5.02** |

The rows dated 21-22 Nov resolved by 28 Nov 15:50: the two 22 Nov rows were PAID ($1.30) and the two 21 Nov rows SKIPPED ($0.04). The 31 rows dated 25-30 Nov resolved in one batch: 5 PAID ($1.01) and 26 SKIPPED ($1.02). The verdicts in that batch were not sequential by date: rows dated 25-26 Nov were decided at the same moment as rows dated 27-30 Nov. The "2 PENDING $0.03" in the brief does not appear in any line read here. PENDING was 0 at 02:47, 04:56 and 05:56Z on 2 Dec.

**Row date = ET calendar day of the activity**, not the slug date. Examples: table-tennis slugs dated 28 Nov carry date 27 Nov, because c08 ran 28 Nov 00:25-05:15Z, which is the evening of 27 Nov ET. UTR slugs dated 24 Nov carry date 25 Nov. Days with no row (19, 20, 23, 24, 28 Nov, 1 Dec ET) are days with no qualifying score. The one exception is 1 Dec, which may still be inside the venue's "calculated within 5 business days" window.

### 1.2 Every row dated 21 Nov or later (SKIPPED from 27 Nov, plus PAID/SKIPPED for comparison)

Status as of 2 Dec 05:56Z (`REWARD_CHECK.rows_brief`, the 50 newest rows, back to 18 Nov). "Bot orders/fills" and "bot resting contract-s" come from the campaign `markets.csv`/`orders.csv` on `data/l5-sports-evidence`. Resting contract-seconds there are approximate (order placement to cancel or fill). No row is on a market the owner traded manually: the manual set from `MANUAL_FILL_STUDY`/attestations is veg-edm, duke-uconn, radtur-andche, nti-dnt, atl-mia and the atl-mia prop. Qualifying time and book position per market are **not available** for 21-29 Nov, because the bot's `REWARD_LEDGER` started on 30 Nov. Ticks from best at order placement are logged only from c13 onward.

| Date (ET) | Market | $ | Status | Family | Traded by | Campaign | Bot orders/fills | Bot resting contract-s |
|---|---|---|---|---|---|---|---|---|
| 2026-11-21 | aec-valorant-ele-tse-2026-11-21 | 0.02 | **SKIPPED** | esports | none found in bot/manual books | - | -/- | - |
| 2026-11-21 | aec-valorant-w7m-man-2026-11-21 | 0.02 | **SKIPPED** | esports | none found in bot/manual books | - | -/- | - |
| 2026-11-22 | atc-sea-bol-udi-2026-11-22-bol | 0.52 | **PAID** | soccer (Serie A) | bot | - | -/- | - |
| 2026-11-22 | atc-sea-sas-gen-2026-11-22-gen | 0.78 | **PAID** | soccer (Serie A) | bot | - | -/- | - |
| 2026-11-25 | aec-atp-jaskub-carove-2026-11-25 | 0.01 | **PAID** | tennis singles (atp_wta) | bot | c07 | 12/3 | 323.0 |
| 2026-11-25 | aec-atpdb-delanedelane-falcksuarez-2026-11-25 | 0.59 | **PAID** | tennis doubles | bot | c07 | 55/2 | 2615.0 |
| 2026-11-25 | aec-setkameua-shyole-tymole-2026-11-25 | 0.01 | **SKIPPED** | table tennis | bot | c07 | 11/1 | 3.0 |
| 2026-11-25 | aec-setkameua-slomyk-fasiva-2026-11-26 | 0.10 | **PAID** | table tennis | bot | c07 | 66/3 | 4747.0 |
| 2026-11-25 | aec-setkameua-tebyar-paryur-2026-11-26 | 0.01 | **PAID** | table tennis | bot | c07 | 16/0 | - |
| 2026-11-25 | aec-utr-boymel-gobvic-2026-11-24 | 0.02 | **SKIPPED** | tennis UTR | bot | c07 | 8/0 | - |
| 2026-11-25 | aec-utr-dolhey-monmic-2026-11-24 | 0.02 | **SKIPPED** | tennis UTR | bot | c07 | 28/3 | 47.0 |
| 2026-11-25 | aec-utr-feragu-tistom-2026-11-24 | 0.05 | **SKIPPED** | tennis UTR | bot | c07 | 11/0 | - |
| 2026-11-25 | aec-utr-kawgab-duadan-2026-11-24 | 0.01 | **SKIPPED** | tennis UTR | bot | c07 | 15/0 | - |
| 2026-11-25 | aec-utr-measof-markat-2026-11-24 | 0.04 | **SKIPPED** | tennis UTR | bot | c07 | 12/0 | - |
| 2026-11-26 | aec-atpdb-alvvalflores-alvesperez-2026-11-26 | 0.30 | **PAID** | tennis doubles | bot | c07 | 34/8 | 1133.0 |
| 2026-11-26 | aec-setkameua-hnorom-abaspa-2026-11-27 | 0.01 | **SKIPPED** | table tennis | bot | c07 | 18/0 | - |
| 2026-11-26 | aec-setkameua-kolval-volyur-2026-11-27 | 0.04 | **SKIPPED** | table tennis | bot | c07 | 21/2 | 343.0 |
| 2026-11-26 | aec-setkameua-paryur-stoole-2026-11-27 | 0.02 | **SKIPPED** | table tennis | bot | c07 | 20/6 | 183.0 |
| 2026-11-27 | aec-atpdb-alvvalflores-covatovoelzk-2026-11-27 | 0.15 | **SKIPPED** | tennis doubles | bot | c07 | 3/0 | - |
| 2026-11-27 | aec-atpdb-aregonreyvar-ambroggomez-2026-11-27 | 0.11 | **SKIPPED** | tennis doubles | bot | c08 | 6/2 | 53.0 |
| 2026-11-27 | aec-atpdb-barcamforapa-mansouneuchr-2026-11-27 | 0.08 | **SKIPPED** | tennis doubles | bot | c07 | 1/0 | - |
| 2026-11-27 | aec-atpdb-fominkrutyk-ovcharwhiteh-2026-11-27 | 0.05 | **SKIPPED** | tennis doubles | bot | c07 | 11/4 | 162.0 |
| 2026-11-27 | aec-atpdb-kalendpereir-martinnedunc-2026-11-27 | 0.04 | **SKIPPED** | tennis doubles | bot | c07 | 4/0 | - |
| 2026-11-27 | aec-atpdb-sakamosarsan-zeballzorman-2026-11-27 | 0.04 | **SKIPPED** | tennis doubles | bot | c07 | 1/0 | - |
| 2026-11-27 | aec-setkameua-bokrom-priser-2026-11-28 | 0.02 | **SKIPPED** | table tennis | bot | c08 | 46/7 | 3415.0 |
| 2026-11-27 | aec-setkameua-hairus-romiva-2026-11-28 | 0.04 | **SKIPPED** | table tennis | bot | c08 | 1/0 | - |
| 2026-11-27 | aec-setkameua-kanden-kotand-2026-11-28 | 0.04 | **SKIPPED** | table tennis | bot | c08 | 24/2 | 1020.0 |
| 2026-11-27 | aec-setkameua-lobval-gomole-2026-11-28 | 0.06 | **SKIPPED** | table tennis | bot | c08 | 6/0 | - |
| 2026-11-27 | aec-setkameua-makyar-karole-2026-11-28 | 0.01 | **SKIPPED** | table tennis | bot | c08 | 6/4 | 80.0 |
| 2026-11-27 | aec-setkameua-masyev-cherom-2026-11-28 | 0.02 | **SKIPPED** | table tennis | bot | c08 | 16/7 | 1473.0 |
| 2026-11-27 | aec-wtadb-brancaoz-mcgiffosborn-2026-11-27 | 0.01 | **SKIPPED** | tennis doubles | bot | c07 | 6/3 | 964.0 |
| 2026-11-29 | aec-nhl-min-chi-2026-11-29 | 0.01 | **SKIPPED** | NHL | bot | c12 | 90/2 | 637.0 |
| 2026-11-29 | aec-setkamecz-vanmir-dvoada-2026-11-30 | 0.01 | **SKIPPED** | table tennis | bot | c13;c14 | 187/0 | 23489.0 |
| 2026-11-30 | aec-setkamecz-skyant-akoart-2026-11-30 | 0.10 | **SKIPPED** | table tennis | bot | c13;c14 | 45/0 | 107439.0 |
| 2026-11-30 | atc-sea-lec-ata-2026-11-30-ata | 0.01 | **SKIPPED** | soccer (Serie A) | bot | c14 | 66/1 | 4575.0 |

Summary of rows dated 27 Nov or later: **17 rows, all SKIPPED, $0.80**. 27 Nov has 13 rows ($0.67: 7 tennis doubles $0.48, 6 table tennis $0.19). 29 Nov has 2 rows ($0.02). 30 Nov has 2 rows ($0.11). Largest row $0.15. All 17 are bot markets (c07, c08, c12, c13/c14). 9 of them had bot fills, and 8 had only resting orders. Every one of these markets settled normally (for example paryur-stoole, min-chi, lec-ata and kolval-volyur have `SETTLEMENT_RECORDED`/ledger settlements), so "cancelled or postponed game" does not explain them.

PAID rows by ET day and family (all 52 PAID rows we can see; 75 older PAID rows worth $12.28 are not itemised in any line still in the log store):

| Date | Family | PAID n / $ | SKIPPED n / $ | Day total (account, visible rows) |
|---|---|---|---|---|
| 15 Nov | esports / tennis singles / doubles | 2/0.60, 5/0.11, 1/0.01 | 0 | 0.72 (all PAID; day may be partly outside the visible rows) |
| 16 Nov | esports / NHL | 6/1.13, 0 | 0, 1/0.01 | 1.14 |
| 17 Nov | tennis singles / ITF / UTR / esports / doubles | 4/0.38, 1/0.01, 1/0.01, 0, 0 | 0, 0, 0, 3/0.47, 1/0.01 | 0.88 (mixed) |
| 18 Nov | table tennis / esports / ITF / tennis singles | 14/7.98, 7/0.22, 2/0.02, 2/0.04 | 0 | 8.26 (all PAID) |
| 21 Nov | esports | 0 | 2/0.04 | 0.04 (all SKIPPED) |
| 22 Nov | Serie A (bot) | 2/1.30 | 0 | 1.30 (all PAID) |
| 25 Nov | doubles / table tennis / singles / UTR | 1/0.59, 2/0.11, 1/0.01, 0 | 0, 1/0.01, 0, 5/0.14 | 0.86 (mixed) |
| 26 Nov | doubles / table tennis | 1/0.30, 0 | 0, 3/0.07 | 0.37 (mixed) |
| 27 / 29 / 30 Nov | doubles, table tennis, NHL, Serie A | 0 | 17/0.80 | 0.67 / 0.02 / 0.11 (all SKIPPED) |

### 1.3 Venue rules (verbatim, 28 Nov capture of the Liquidity Incentive Program page)

- Scoring: "Every second, a random snapshot of the order book is taken. Your score for each resting order is: `Score = Discount Factor ^ (ticks from best price) × Order Size`."
- Normalisation: "the bid side and ask side are each independently normalized to 1.0 per snapshot, provided Target Size is met on that side … Every second of the time period is weighted equally regardless of how much liquidity is on the book."
- Target size: "The exchange walks from the best price outward, accumulating orders until Target Size is reached. All orders within that range score; orders beyond it do not. If Target Size is reached before your price level, your order will not score, regardless of how close it is to the best price."
- Max Spread (absent from the earlier capture): "If either size-adjusted price sits more than the Max Spread from that midpoint … nobody is paid for that second … Forfeited seconds still count toward the time period and are not redistributed."
- Periods: "Live: From event start until settlement". Payment: "Rewards are calculated within 5 business days of each time period ending and credited to your account within 2 business days of the end of that calculation."
- **Minimum: "Is there a minimum payout? Yes. Rewards under $1.00 are not paid out."** The page does not say what the $1 is aggregated over.
- "No rewards are distributed for canceled or postponed games."

NBA program terms, from the venue incentives endpoint captured 28 Nov and confirmed by `REWARD_LEDGER`: `nba_regular_moneyline_live_20261125`, start 25 Nov 05:00Z, created 24 Nov 23:17Z, pool $30 per live period, discount factor 0.30, target size 75,000, no max spread. The other programs created the same evening were the CFB live tiers: t1 pool $30 / target 103,000 / discount factor 0.10; t2 $15 / 86,000 / 0.15; t3 $12 / 4,500 / 0.20. The tennis, table-tennis, NHL and soccer programs in the ledger are still the `*_20261018` series.

### 1.4 PAID vs SKIPPED: hypotheses tested

| Hypothesis | Verdict | Evidence |
|---|---|---|
| H1: $1 minimum per row (market × day) | **Rejected** | 50 PAID rows under $1, down to $0.01 |
| H2: $1 minimum per account per ET day, all or nothing | Fits 18, 21, 22, 27, 29 and 30 Nov; **contradicted** on 16, 17, 25 and 26 Nov | 25 Nov: $0.71 PAID + $0.15 SKIPPED (total $0.86 < $1, yet partly paid); 26 Nov: $0.30 PAID, total $0.37 |
| H3: $1 per program family per ET day | **Rejected** | 25 Nov doubles $0.59 alone PAID; 26 Nov doubles $0.30 PAID |
| H4: $1 per payout batch | **Rejected** | the 1-2 Dec batch ($2.03) was split into PAID and SKIPPED |
| H5: cancelled or postponed game | **Rejected for bot markets** | the SKIPPED bot markets settled normally |
| H6: amount threshold per row (for example <$0.01 before rounding) | **Rejected** | PAID $0.01 rows beside SKIPPED $0.05-$0.40 rows |
| H7: $1 minimum applied per venue program × time period (pre-game / day-of / live), aggregated in a way we cannot see (a row can combine several periods, and a period's pool can span markets) | **Best-supported, unconfirmed** | consistent with the documented rule, with the all-PAID large days, and with every post-27 Nov row being SKIPPED; it cannot be tested because rows have no `programId` or period |

Whatever the grouping, every row dated 27 Nov or later is below $1 at **every** grouping we can form. The largest possible group is the account ET-day of 27 Nov at $0.67. So any implementation of the documented minimum predicts exactly what happened. What would confirm the mechanism: (a) the venue's earnings UI or API exposing programId, time period or a skip reason per row; (b) asking venue support how the $1 is aggregated; (c) one deliberate day on which a single program-period is modeled above $1, followed by a check that it is PAID.

### 1.5 Accounting cross-check

`REWARD_LEDGER.venue_rows.paid_usd` = `REWARD_CHECK.by_status.PAID` = 25.10 (127 rows) on 2 Dec 06:26Z. Pending is 0 and skipped is $5.02. One reconciliation point against the ledger's own model: Serie A lec-ata on 30 Nov was projected at $0.055 against a venue row of $0.01 (SKIPPED), so the model over-projected that row by about 5.5×. The ledger is uncalibrated (`calibrated false`, 1 resolved market-day).

## 2. Part 2: MIN @ POR qualifying liquidity and payout model (all MODELED)

### 2.1 What the ledger measured

`aec-nba-min-por-2026-12-01`, `nba_regular_moneyline_live_20261125`, live, pool $30, target 75,000, discount factor 0.3. The ledger's reward day rolls at 05:00Z (midnight ET), so the window comes in two segments: reward day 1 Dec (04:13-05:00Z, line 04:56Z) and reward day 2 Dec (05:00Z onward, line 06:06Z). Per the venue doc the live period runs from event start to settlement, so for the venue this is one period. The ledger's day split is its own assumption.

| Measure | 1 Dec segment | 2 Dec segment (to 06:06Z) | Total |
|---|---|---|---|
| resting contract-s | 560.8 | 2,176.2 | **2,737.0** |
| qualifying contract-s | 134.8 | 261.5 | **396.4 (14.5%)** |
| measured s / nothing resting s | 1,123 / 1,368 | 2,050 / 1,824 | 3,173 / 3,192 |
| own score-seconds (Σ qualifying × 0.3^ticks; equals the ledger's avg_own_score × measured_s) | 5.79 | 24.76 | **30.6** |
| avg competing score excluding own, both sides | 302,122 | 385,066 | ~355,700 |
| avg competing depth excluding own, both sides | 344,720 | 421,601 | ~394,400 |
| accrued theoretical (ledger) | $0.000000 | $0.000001 | ~$1e-6 |
| minimum group | below minimum, shortfall $1.00 | below minimum, shortfall $1.00 | |

Qualifying contract-seconds by ticks from best (resting / qualifying):

| ticks | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | not in public book |
|---|---|---|---|---|---|---|---|---|---|---|---|
| contract-s | 20.4 / 20.4 | 377.8 / 19.7 | 392.2 / 21.8 | 970.2 / 66.8 | 105.9 / 43.2 | 72.2 / 47.4 | 33.4 / 33.4 | 28.0 / 28.0 | 4.4 / 4.4 | 594.8 / 84.1 | 35.8 / 0 |

Notes on this table:

- 20.4 contract-seconds at the best price produce 67% of the own score (20.4 of 30.6).
- At 1-3 ticks from best, only 3-7% of resting time qualified: the 75,000 target was usually reached before our level.
- Deep levels (4-9 ticks) sometimes "qualified" while the book was thin, but at 0.3^4 to 0.3^9 their score is negligible.
- After the window ended, resting time at 9 ticks kept accruing (06:06-06:26Z, +968 contract-s, 0 qualifying). That is excluded above.
- For comparison, the ind-cle ledger line (1 Dec) shows avg own score 0.48 against 0.0052-0.0161 here: ind-cle rested at the best price for 83 contract-seconds.

Inventory side (OBSERVED and DERIVED, from the reconstruction):

- 20 maker fills, 5.6 contracts.
- Resting from the order timeline: 4,027 contract-s. From the ledger: 2,737 contract-s.
- **Fill rate 5.0-7.4 filled contracts per resting contract-hour.**
- Quantity-weighted markout per filled contract (`FILL_MARKOUT`): 5 s -1.0c, 30 s -1.9c, 120 s -6.0c, 300 s -1.25c.
- Settled: -$0.668 on 5.6 contracts = **-$0.119 per filled contract** (pairs +$0.0506, residual -$0.7186; YES won).

### 2.2 Model

Venue formula as implemented in `src/pmus_sports_rewards.py` (`quote_estimate`): per second, our share on a side is own score / total score on that side, each side is half the pool, and the pool is paid evenly over the period's seconds. The ledger paces a live period at 3.0 h (`LIVE_HOURS_DEFAULT`), which gives a pool rate of $30 / 10,800 s = $0.00278/s.

- **Estimator A** (symmetric sides): reward = rate × own score-seconds / competing score (both sides).
- **Estimator B**: the ledger's own per-side accrual (about $1e-6, rounded to 6 decimal places, so $0.5-1.5e-6), scaled.

Scaling to a notional N per order:

- Each of the 88 orders is resized to N / price contracts, at its own price, resting time and ticks from best.
- Score scale = Σ resting time × (N/px) × 0.3^ticks ÷ the same sum at actual quantity.
- Fill scale = resting contract-seconds ratio. This assumes fills per resting contract-hour stay at last night's rate. That is an upper bound on fills, because larger orders partially fill.
- Inventory cost = modeled filled contracts × (a) the 300 s markout (1.25c), (b) the 120 s markout (6.0c), or (c) this game's settled loss per filled contract (11.9c, one outcome).
- The payout minimum is applied last.

| Notional per order | ≈ contracts per order | Own score-s | Modeled reward A | Modeled reward B (range) | Payable after $1 minimum | Modeled filled contracts | Inventory cost 300 s / 120 s / settled-style | Modeled net (best reward − cost) |
|---|---|---|---|---|---|---|---|---|
| actual (0.2-1 contract, ~$0.15) | 0.28 avg | 30.6 | $2.4e-7 | $1.0e-6 (0.5-1.5e-6) | $0 | 5.6 (observed) | $0.07 / $0.34 / $0.67 (observed) | -$0.07 to -$0.67 |
| $1 | ~1.9 | 251 | $2.0e-6 | $8.2e-6 (≤1.2e-5) | $0 | 37 | $0.47 / $2.26 / $4.46 | -$0.47 to -$4.46 |
| $2 | ~3.8 | 501 | $3.9e-6 | $1.6e-5 (≤2.5e-5) | $0 | 75 | $0.94 / $4.52 / $8.93 | -$0.94 to -$8.93 |
| $5 | ~9.4 | 1,253 | $9.8e-6 | $4.1e-5 (≤6.2e-5) | $0 | 187 | $2.34 / $11.3 / $22.3 | -$2.34 to -$22.3 |
| $10 | ~19 | 2,506 | $2.0e-5 | $8.2e-5 (≤1.2e-4) | $0 | 374 | $4.68 / $22.6 / $44.6 | -$4.68 to -$44.6 |
| $25 | ~47 | 6,264 | $4.9e-5 | $2.1e-4 (≤3.1e-4) | $0 | 936 | $11.7 / $56.5 / $111.6 | -$11.7 to -$111.6 |

Period-length sensitivity: with 2.5 h or 3.6 h, estimator A moves by +20% / -17%. No conclusion changes.

**Size needed to clear the $1 minimum (MODELED):**

- *Same positions and times as last night.* Resting size would have to scale by about 4.2×10^6 (A) or about 1×10^6 (B; 0.7-2×10^6 with rounding). That is about $150k-$630k notional per order. The scaling stops being valid long before that: 75,000 contracts (the target size, about $41k) would by themselves move the target-size walk and the best price.
- *Best-case policy.* One side at the best price for the whole 3 h live period, every second qualifying, against competing score per side ≈ 178,000: X/(X+178,000) × $15 = $1, so **X ≈ 12,700 contracts resting continuously (about $7,600 at 0.60)**. At 5-7 fills per resting contract-hour, that inventory would fill many times over. Its adverse-selection cost (≥1.25c per filled contract) would exceed $1 within minutes.
- *Aggregation across games.* This assumes the minimum pools across markets in a program-day, which is unverified (H7). At the $25 size, about $0.0003 per game means more than 3,000 NBA games a day to reach $1.

### 2.3 Confidence limits

- **One game** (one market, ~2 h, one outcome). The settled-style cost is dominated by the YES/NO outcome. The markout costs are the less outcome-dependent estimate, and they use only 20 fills.
- **Ledger estimates.** Competing scores are averages over 30-60 s samples of the public book. Own score uses the lesser of two readings and competing score the greater, so they understate our share. There are about 4 minutes unmeasured at 04:56-05:00Z and 36 contract-s "not in public book". Estimators A and B differ by about 4×. Either is 4-5 orders of magnitude below $1.
- **Unknown venue details.** The real period length (tip-off time not logged), whether the snapshot is a random second or the full second, how a row aggregates periods, how the $1 is grouped, and whether the competing book includes hidden or own-account orders.
- **Linear scaling.** Fills and adverse selection are assumed linear in size, which is an upper bound for fills. Larger orders would also change queue position, and so qualification, in ways this data cannot model.
- **Not modeled:** maker rebates. None has been credited: `5_rebates_credited_usd` is 0. The fee doc's tiered maker rebate is up to about 15% of the standard fee on a fill, and it is not assumed here.

## 3. Data gaps

- Rows older than about 15 Nov (75 PAID worth $12.28, 58 SKIPPED worth $3.47) are not itemised. The earliest `REWARD_CHECK` still in the log store is 22 Nov 01:19Z, and it logs only the 50 newest rows.
- Rows carry no `programId`, time period or skip reason, so H7 cannot be tested.
- Qualifying time and book position for the 25-29 Nov reward markets do not exist: the bot's `REWARD_LEDGER` begins 30 Nov.
- Rows for ET 1 Dec (ind-cle, min-por's first hour) and ET 2 Dec (min-por after midnight ET) may not have been calculated yet.
- The tip-off time of MIN @ POR is not in the logs, so the length of the live period is assumed to be 3 h.
