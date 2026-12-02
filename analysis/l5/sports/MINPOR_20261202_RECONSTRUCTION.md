# MIN @ POR (2026-12-01) — forensic reconstruction and averaging-down counterfactual

Market `aec-nba-min-por-2026-12-01` (YES = Timberwolves, NO = Trail Blazers). Railway service `pmus-spring-l5-probe`,
deployment `54557d4e-21f6-4ade-b082-99fca6c97d3d`, code release `a2290e996` (`src/pmus_sports_two_sided.py`,
`src/pmus_directional_alloc.py`, `src/pmus_sports_live_fair.py`). Active 2026-12-02 04:13–06:05 UTC; settlement
`SETTLEMENT_RECORDED px "1"` at 06:37:18 (**YES won**).

This was a read-only analysis. No code, settings or orders were touched, and nothing was committed. Labels used throughout:

* **OBSERVED**: read directly from a deployment log line.
* **DERIVED**: arithmetic on observed values.
* **ASSUMED**: a modelling choice. Each one is listed in §6.
* **SIMULATED**: counterfactual output. These figures are not P&L and never happened.

Working files (scratch, not durable) are in
`/tmp/claude-0/-home-user-kalshi-arb-bot/dfd6c478-98b1-5b09-ba6a-de4e42bef2ef/scratchpad/minpor/`:

* `minpor_timeline.csv` is the event timeline (190 rows: ORDER, CANCEL, FILL, REJECTED and NOT_SENT).
* `minpor_orders.csv` has one row for each of the 88 orders.
* `minpor_avgdown_decisions.csv` has the rule test for each averaging-down order.
* `variants.json` holds the counterfactual results.
* `raw.jsonl` holds the de-duplicated log lines (no `L5_LIVE_HB` lines were ever returned).
* `scripts/` holds the code that rebuilds everything above.

---

## 1. Headline

| | settled P&L (YES won) | matched-pair P&L | residual P&L | fills | YES / NO contracts | max unpaired cost (fills) | max worst-case loss, fills only | max worst-case loss, fills + resting | averaging-down orders suppressed |
|---|---|---|---|---|---|---|---|---|---|
| **ACTUAL (OBSERVED/DERIVED)** | **−0.6680** | +0.0506 | −0.7186 | 20 | 2.2 / 3.4 | 0.8295 (04:55:18) | 0.8200 (04:55:18) | 0.9870 (05:02:18) | 0/47 |
| SIM strict, R=0.00 / 0.01 / 0.02 (identical) | −0.4140 | −0.0170 | −0.3970 | 8 | 0.6 / 1.2 | 0.3970 | 0.4140 | 0.5637 / 0.4657 / 0.4657 | 37 / 42 / 44 of 47 |
| SIM strict + no-adverse-move (R=0, 0.01) | −0.4140 | −0.0170 | −0.3970 | 8 | 0.6 / 1.2 | 0.3970 | 0.4140 | 0.4320 | 47/47 |
| SIM bound-fresh, R=0.00 | −0.4600 | +0.0274 | −0.4874 | 17 | 2.0 / 2.8 | 0.8295 | 0.8200 | 0.9852 | 22/47 |
| SIM bound-fresh, R=0.01 | −0.4760 | +0.0167 | −0.4927 | 15 | 1.6 / 2.4 | 0.7166 | 0.7080 | 0.7692 | 33/47 |
| SIM bound-fresh, R=0.02 | −0.5020 | +0.0020 | −0.5040 | 11 | 1.0 / 1.8 | 0.5040 | 0.5020 | 0.5537 | 40/47 |
| SIM bound-fresh + no-adverse-move | −0.4140 | −0.0170 | −0.3970 | 8 | 0.6 / 1.2 | 0.3970 | 0.4140 | 0.4320 | 47/47 |
| *Sensitivity:* strict R=0 + hedge pair-cap at counterfactual average cost | −0.6660 | −0.0043 | −0.6617 | 7 | 0.2 / 1.2 | 0.6617 | 0.6660 | 0.8157 | 37/47 |
| *Sensitivity:* bound R=0 + hedge pair-cap | −0.9480 | +0.0269 | −0.9749 | 16 | 1.2 / 2.8 | 0.9749 | 0.9480 | 1.0977 | 22/47 |
| *Sensitivity:* bound R=0.01 + hedge pair-cap | −0.7200 | +0.0190 | −0.7390 | 14 | 1.2 / 2.4 | 0.7390 | 0.7200 | 0.7717 | 33/47 |
| *Sensitivity:* bound R=0.02 + hedge pair-cap | −1.0060 | +0.0020 | −1.0080 | 10 | 0.2 / 1.8 | 1.0080 | 1.0060 | 1.0577 | 40/47 |

Rewards are 0, fees are 0, and rebates are 0 (§2.5).

**Reading.**

1. **Every averaging-down order was on NO.** All 47 of them were NO favourite-ladder bids. The order log never records the age of the fair value it was priced from, so under the rule as written ("not logged means not fresh") all 11 averaging-down *fills* are suppressed.
2. **The settled improvement depends on how hedges are modelled, more than on the rule.**
   * If kept YES hedges fill as observed, capped at the counterfactual unpaired quantity, every variant improves settled P&L by about $0.17–0.25.
   * The real bot only placed those YES hedges at prices that passed `px + avg(NO) ≤ 0.97`. If that test is applied at the counterfactual NO average, and no replacement hedge is invented, the improvement disappears or turns into a loss: −0.666 to −1.006.
3. **What the rule does reliably is cut exposure.** In the strict variant, NO inventory falls from 3.4 to 1.2, maximum unpaired cost falls from 0.83 to 0.40, and maximum worst-case loss with resting orders falls from 0.99 to 0.56 or less. The settled sign of the change is not robust on this one game.
4. **The "no adverse fair move" variant is degenerate here.** It suppresses all 47 averaging-down orders. The fair is a band around the international mid, so a NO bid below the NO average almost always means the YES probability rose since the last NO fill. In this game it always did (§5.4).

---

## 2. Reconstruction (OBSERVED unless marked)

### 2.1 Configuration seen in the logs

* **Pricing profile.** `BEST_BID_QUOTE.acq` shows mode `favorite`, the simple profile with clip 0.20, `min_edge 0`, `pair_cap 0.97` and `fresh_fair false`. Ladder: 3 levels, offset 1 tick, recentre `move` (`BEST_BID_ACQ_LADDER`).
* **Admission and fair band.** Admission (`best_bid_admit_simple`, a2290e996) is `net = conservative fair − px − fee − AS + verified_reward ≥ min_edge`. The logged values are `fee 0E-8`, `as 0`, `min_edge 0` and `reward_verified_incremental 0` on every row. The conservative fair is `lo` of the live-fair band for YES and `1 − hi` for NO (`DA.fair_for`).
* **Live-fair formula.** From `pmus_sports_live_fair.combine`: band half-width = intl spread/2 + 0.005 + 0.001 × intl age_s + disagreement. This was checked against all 244 `LIVE_FAIR ok` lines and matches 243. The one exception was clipped at 1 − ε at 06:31. The source was always `live:intl`, confirmed by Kalshi. The maximum age is 15 s; a staler fair gives no fair, so no admission.
* **Fills.** All fills were maker fills with zero fee. Venue order fields show `commissionsBasisPoints=0`, and PILOT_PNL shows `fees_charged_usd 0`.

### 2.2 Activity counts

* **88 orders.** 79 were NO favourite-ladder bids (stages `rn1_open`/`rn1_extend`) and 9 were YES `rn1_open` bids classified as hedges (the side was in `acq.pairing`, with admission `bb_pairing_depth`/`bb_pairing`).
* **20 fills**, with no partial fills.
* **1 venue reject:** E2QR0RG015PB, `ORDER_STATE_REJECTED`.
* **67 cancels**, by reason:

  | Reason | Cancels |
  |---|---|
  | economic:admission_fails | 21 |
  | acq_ladder:off_ladder | 18 |
  | acq_ladder:cap_drop_deepest | 8 |
  | site:react | 6 |
  | safety:account_risk | 6 |
  | jump_2_ticks | 4 |
  | safety:late:Q4 | 3 |
  | safety:bb_no_fair | 1 |

* **E2RENWZG15P5:** a cancel was sent at 05:42:58.128, but the venue fill (seen 1.4 s late) had already happened.
* **Requests that never left the bot:** 7 `ORDER_NOT_SENT` (`deferred_by_request_budget`) and 3 `place_refused_account_risk` (`ACCOUNT_DRAWDOWN_UNREADABLE`, 04:54:44).
* **Favourite flips: 5.** NO→YES at 05:24:50, YES→NO at 05:32:58, NO→YES at 05:51:46, YES→NO at 05:53:20 and NO→YES at 06:01:43. The initial assignment of NO at 04:14:04 is not counted. No orders were placed while YES was the favourite. Every NO ladder order was placed while NO was the favourite.

### 2.3 Fills, positions and average cost

Book quotes come from `FILL_MARKOUT.book_before`, with their own age. p_YES is the latest `BEST_BID_QUOTE.acq.fair_p` or `LIVE_FAIR.p` at or before the fill.

| # | fill t (log) | order_id | side | px | qty | class | book before fill YES bid/ask (age s) [FILL_MARKOUT] | p_YES at fill (src, gap s) | seen_late s | pos Y/N after | avg Y / avg N after | unpaired cost after |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 04:18:02.232 | E2Q7SSR015P1 | NO | 0.6100 | 0.2 | open/ext>=avg | 0.37/0.38 (4.95) | 0.355 (11.5) | 1.2 | 0/0.2 | - / 0.6100 | 0.1220 |
| 2 | 04:22:35.732 | E2Q8NAF015P6 | YES | 0.3600 | 0.2 | HEDGE | 0.39/0.4 (3.3) | 0.385 (6.1) | 2.8 | 0.2/0.2 | 0.3600 / 0.6100 | 0.0000 |
| 3 | 04:50:10.324 | E2QNHRJG15P2 | NO | 0.6400 | 0.2 | open/ext>=avg | 0.34/0.35 (2.79) | 0.335 (3.7) | 0.9 | 0.2/0.4 | 0.3600 / 0.6250 | 0.1250 |
| 4 | 04:50:10.326 | E2QPHZ7035P2 | NO | 0.6500 | 0.2 | open/ext>=avg | 0.34/0.35 (2.74) | 0.335 (3.7) | 1.0 | 0.2/0.6 | 0.3600 / 0.6333 | 0.2533 |
| 5 | 04:53:23.599 | E2QR10NG15PB | NO | 0.6000 | 0.2 | AVG-DOWN | 0.38/0.39 (7.63) | 0.375 (9.8) | 2.2 | 0.2/0.8 | 0.3600 / 0.6250 | 0.3750 |
| 6 | 04:53:25.770 | E2QR1BNG15P1 | NO | 0.5900 | 0.2 | AVG-DOWN | 0.38/0.39 (11.28) | 0.375 (12.0) | 0.7 | 0.2/1.0 | 0.3600 / 0.6180 | 0.4944 |
| 7 | 04:55:17.538 | E2QRWHA015P8 | NO | 0.5600 | 0.2 | AVG-DOWN | 0.42/0.43 (8.91) | 0.425 (10.1) | 1.2 | 0.2/1.2 | 0.3600 / 0.6083 | 0.6083 |
| 8 | 04:55:17.592 | E2QRWVN035PB | NO | 0.5500 | 0.2 | AVG-DOWN | 0.42/0.43 (8.91) | 0.425 (10.2) | 1.3 | 0.2/1.4 | 0.3600 / 0.6000 | 0.7200 |
| 9 | 04:55:18.792 | E2QRX5WG55P4 | NO | 0.5400 | 0.2 | AVG-DOWN | 0.42/0.43 (9.74) | 0.425 (11.4) | 1.6 | 0.2/1.6 | 0.3600 / 0.5925 | 0.8295 |
| 10 | 05:04:06.610 | E2QVAQW015P5 | YES | 0.3700 | 1 | HEDGE | 0.37/0.38 (3.44) | 0.445 (17.0) | 2.3 | 1.2/1.6 | 0.3683 / 0.5925 | 0.2370 |
| 11 | 05:24:27.296 | E2QYPX7G55P4 | NO | 0.5600 | 0.2 | AVG-DOWN | 0.4/0.41 (2.53) | 0.405 (8.7) | 6.2 | 1.2/1.8 | 0.3683 / 0.5889 | 0.3533 |
| 12 | 05:24:27.354 | E2R10PV015P9 | NO | 0.5700 | 0.2 | AVG-DOWN | 0.4/0.41 (2.53) | 0.405 (8.8) | 6.2 | 1.2/2.0 | 0.3683 / 0.5870 | 0.4696 |
| 13 | 05:24:27.403 | E2R67YG015PA | NO | 0.5800 | 0.2 | AVG-DOWN | 0.4/0.41 (2.53) | 0.405 (8.8) | 6.3 | 1.2/2.2 | 0.3683 / 0.5864 | 0.5864 |
| 14 | 05:40:00.267 | E2RD7PSG15PA | NO | 0.5500 | 0.2 | AVG-DOWN | 0.41/0.43 (1.0) | 0.425 (10.6) | 4.3 | 1.2/2.4 | 0.3683 / 0.5833 | 0.7000 |
| 15 | 05:40:00.323 | E2RD85A015P2 | NO | 0.5400 | 0.2 | AVG-DOWN | 0.41/0.43 (1.37) | 0.425 (10.7) | 4.0 | 1.2/2.6 | 0.3683 / 0.5800 | 0.8120 |
| 16 | 05:42:58.009 | E2RENMP015PA | YES | 0.3900 | 1 | HEDGE | 0.39/0.4 (0.74) | 0.395 (5.4) | 4.6 | 2.2/2.6 | 0.3782 / 0.5800 | 0.2320 |
| 17 | 05:42:59.288 | E2RENWZG15P5 | NO | 0.5700 | 0.2 | AVG-DOWN | 0.39/0.4 (5.27) | 0.425 (1.2) | 1.4 | 2.2/2.8 | 0.3782 / 0.5793 | 0.3476 |
| 18 | 05:45:57.508 | E2RG19QG15PA | NO | 0.6900 | 0.2 | open/ext>=avg | 0.27/0.28 (3.37) | 0.275 (6.7) | 3.3 | 2.2/3.0 | 0.3782 / 0.5867 | 0.4693 |
| 19 | 05:45:57.559 | E2RG1NE015P7 | NO | 0.6800 | 0.2 | open/ext>=avg | 0.27/0.28 (3.95) | 0.275 (6.7) | 2.8 | 2.2/3.2 | 0.3782 / 0.5925 | 0.5925 |
| 20 | 05:45:57.606 | E2RG3A8G15P1 | NO | 0.7000 | 0.2 | open/ext>=avg | 0.27/0.28 (3.37) | 0.275 (6.8) | 3.4 | 2.2/3.4 | 0.3782 / 0.5988 | 0.7186 |

**Reconciliation (DERIVED).**

* Summing the fills gives YES 2.2 at a cost of 0.832 and NO 3.4 at a cost of 2.036. This **matches** the final `BEST_BID_QUOTE` position and cost exactly, and also matches `market_closed` (unmatched cost 0.71859) and PILOT_PNL (fills 20, spent 2.868, completed pairs 2.2).
* **Settled P&L** = 2.2 × 1 − 0.832 − 2.036 = **−0.6680**. The heartbeat field `realized_settled_usd` reads −0.6680.
* Matched pairs = min(2.2, 3.4) = 2.2. Using average costs, YES 0.37818 + NO 0.59882 = 0.97701 per pair, so **matched-pair P&L = +0.0506**. This equals PILOT_PNL `locked_pair_edge` 0.050588.
* **Residual** = 1.2 NO lost at the NO average cost = **−0.7186**.
* Convention used: the matched quantity is valued at each side's average cost.

**Exposure (DERIVED).**

* Unpaired cost is |N−Y| × the average cost of the larger side, using fills only. The maximum was **0.8295** at 04:55:18, with 1.4 unpaired NO after the three-level ladder sweep.
* Worst-case loss is the maximum over outcomes of (cost of fills + cost of resting orders that hurt in that outcome − payout).
  * Fills only: 0.8200 at 04:55:18, which matches PILOT_PNL `filled_inventory_worst −0.82`.
  * Fills plus resting orders: **0.9870** at 05:02:18, made up of 0.82 plus resting NO 0.51 × 0.12, 0.51 × 0.08 and 0.50 × 0.13.

### 2.4 Every order

Column notes:

* **tb** is `ticks_behind_best_bid`. "Side best bid (from tb)" is px + tb × 0.01. That is the venue best bid on the order's side as the ORDER line reports it, and it is the most direct book observation available at submission.
* **YES bid/ask** come from the latest `BEST_BID_QUOTE` or `jump_pause`. The gap is often large because `BEST_BID_QUOTE` is only logged when the decision key changes.
* **The fair** is from the latest `BEST_BID_QUOTE.admission.<side>.fair` (`fair_kind` conservative) with `acq.fair_p`. The bracket is the gap between that decision line and the ORDER.
* **"logged" fair age** = intl `age_s` from a `LIVE_FAIR` line written in the same pass with an identical band, plus the decision-to-submit gap. `n/l` means no age was logged.
* **"bound"** = an upper bound on age inferred from the band width (§5.2).
* **class:** AVG-DOWN means the same side was already held and px was below that side's average cost at the time.

| # | placed | order_id | side | px | qty | stage | tb | side best bid (from tb) | YES bid/ask [gap s] | fair cons. / p_YES [gap s] | fair−px | fair age at submit: logged / bound (s) | class | outcome | reason |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 04:17:43 | E2Q7R2Y015P9 | NO | 0.6100 | 0.20 | rn1_open | 1.0 | 0.6200 | 0.3600/0.3700 [13.36] | 0.6150 / 0.365 [13.364] | 0.0050 | 13.364 / 23.4 | open/ext>=avg | cancel 04:17:46 | site:react |
| 2 | 04:17:44 | E2Q7RB5015P7 | NO | 0.6000 | 0.20 | rn1_open | 2.0 | 0.6200 | 0.3600/0.3700 [14.41] | 0.6150 / 0.365 [14.406] | 0.0150 | 14.406 / 24.4 | open/ext>=avg | cancel 04:18:01 | jump_2_ticks |
| 3 | 04:17:50 | E2Q7SSR015P1 | NO | 0.6100 | 0.20 | rn1_open | 1.0 | 0.6200 | 0.3700/0.3800 [2.82] | 0.6150 / 0.375 [2.819] | 0.0050 |  / 2.8 | open/ext>=avg | FILL 04:18:02 | (cancel raced fill: jump_2_ticks) |
| 4 | 04:19:42 | E2Q8NAF015P6 | YES | 0.3600 | 0.20 | rn1_open | 1.0 | 0.3700 | 0.3700/0.3800 [1.03] | 0.3637 / 0.375 [1.034] | 0.0037 | 2.334 / 2.4 | HEDGE | FILL 04:22:35 |  |
| 5 | 04:19:44 | E2Q8NJR015P2 | NO | 0.6000 | 0.20 | rn1_extend | 2.0 | 0.6200 | 0.3700/0.3800 [2.1] | 0.6137 / 0.375 [2.099] | 0.0137 | 3.399 / 3.4 | AVG-DOWN | cancel 04:22:29 | economic:admission_fails |
| 6 | 04:19:45 | E2Q8NVK015P4 | NO | 0.5900 | 0.20 | rn1_extend | 3.0 | 0.6200 | 0.3700/0.3800 [3.19] | 0.6137 / 0.375 [3.188] | 0.0237 | 4.488 / 4.5 | AVG-DOWN | cancel 04:23:09 | acq_ladder:off_ladder |
| 7 | 04:19:46 | E2Q8P6DG15P6 | NO | 0.5800 | 0.20 | rn1_extend | 4.0 | 0.6200 | 0.3700/0.3800 [4.59] | 0.6137 / 0.375 [4.592] | 0.0337 | 5.892 / 5.9 | AVG-DOWN | cancel 04:23:09 | acq_ladder:off_ladder |
| 8 | 04:24:53 | E2QB14YG35P2 | NO | 0.6900 | 0.20 | rn1_open | 1.0 | 0.7000 | 0.2900/0.3000 [7.2] | 0.7050 / 0.285 [7.201] | 0.0150 | 7.201 / 7.2 | open/ext>=avg | cancel 04:26:03 | economic:admission_fails |
| 9 | 04:24:54 | E2QB1CCG15P7 | NO | 0.6800 | 0.20 | rn1_open | 2.0 | 0.7000 | 0.2900/0.3000 [8.24] | 0.7050 / 0.285 [8.24] | 0.0250 | 8.24 / 8.2 | open/ext>=avg | cancel 04:26:03 | economic:admission_fails |
| 10 | 04:24:55 | E2QB1PXG15P9 | NO | 0.6700 | 0.20 | rn1_open | 3.0 | 0.7000 | 0.2900/0.3000 [9.56] | 0.7050 / 0.285 [9.562] | 0.0350 | 9.562 / 9.6 | open/ext>=avg | cancel 04:26:31 | acq_ladder:off_ladder |
| 11 | 04:26:11 | E2QBM7H015P2 | NO | 0.6800 | 0.20 | rn1_open | 4.0 | 0.7200 | 0.2700/0.2800 [1.84] | 0.6900 / 0.275 [1.84] | 0.0100 |  / 26.8 | open/ext>=avg | cancel 04:26:22 | economic:admission_fails |
| 12 | 04:27:38 | E2QC9FTG15P1 | NO | 0.7000 | 0.20 | rn1_open | 1.0 | 0.7100 | 0.2800/0.2900 [39.26] | 0.7047 / 0.285 [39.264] | 0.0047 |  / 39.6 | open/ext>=avg | cancel 04:29:33 | economic:admission_fails |
| 13 | 04:27:39 | E2QC9QKG15PA | NO | 0.6900 | 0.20 | rn1_open | 2.0 | 0.7100 | 0.2800/0.2900 [40.24] | 0.7047 / 0.285 [40.244] | 0.0147 |  / 40.6 | open/ext>=avg | cancel 04:29:33 | economic:admission_fails |
| 14 | 04:27:41 | E2QCA5B015PA | NO | 0.6800 | 0.20 | rn1_open | 3.0 | 0.7100 | 0.2800/0.2900 [41.98] | 0.7047 / 0.285 [41.984] | 0.0247 |  / 42.3 | open/ext>=avg | cancel 04:30:32 | jump_2_ticks |
| 15 | 04:35:01 | E2QFNP7HB5P4 | NO | 0.7100 | 0.20 | rn1_open | 4.0 | 0.7500 | 0.2500/0.2600 [22.82] | 0.7150 / 0.255 [22.824] | 0.0050 | 22.824 / 42.8 | open/ext>=avg | cancel 04:35:10 | acq_ladder:off_ladder |
| 16 | 04:35:03 | E2QFNYQ015P4 | NO | 0.7000 | 0.20 | rn1_open | 5.0 | 0.7500 | 0.2500/0.2600 [24.0] | 0.7150 / 0.255 [24.002] | 0.0150 | 24.002 / 44.0 | open/ext>=avg | cancel 04:35:10 | acq_ladder:off_ladder |
| 17 | 04:35:04 | E2QFP7GG15P5 | NO | 0.6900 | 0.20 | rn1_open | 6.0 | 0.7500 | 0.2500/0.2600 [25.06] | 0.7150 / 0.255 [25.061] | 0.0250 | 25.061 / 45.1 | open/ext>=avg | cancel 04:35:10 | acq_ladder:off_ladder |
| 18 | 04:35:20 | E2QFT96G15PB | NO | 0.7400 | 0.20 | rn1_open | 1.0 | 0.7500 | 0.2400/0.2500 [9.44] | 0.7447 / 0.245 [9.443] | 0.0047 |  / 9.7 | open/ext>=avg | cancel 04:35:24 | site:react |
| 19 | 04:35:22 | E2QFTQHG15PA | NO | 0.7300 | 0.20 | rn1_open | 2.0 | 0.7500 | 0.2400/0.2500 [11.24] | 0.7447 / 0.245 [11.243] | 0.0147 |  / 11.5 | open/ext>=avg | cancel 04:35:25 | economic:admission_fails |
| 20 | 04:35:24 | E2QFV75015PB | NO | 0.7200 | 0.20 | rn1_open | 3.0 | 0.7500 | 0.2400/0.2500 [13.27] | 0.7447 / 0.245 [13.266] | 0.0247 |  / 13.5 | open/ext>=avg | cancel 04:40:15 | acq_ladder:off_ladder |
| 21 | 04:35:51 | E2QG1SC015P9 | NO | 0.7300 | 0.20 | rn1_open | 1.0 | 0.7400 | 0.2500/0.2600 [1.11] | 0.7349 / 0.255 [1.106] | 0.0049 |  / 1.2 | open/ext>=avg | cancel 04:40:15 | acq_ladder:off_ladder |
| 22 | 04:40:27 | E2QJ535015P8 | NO | 0.7100 | 0.20 | rn1_open | 3.0 | 0.7400 | 0.2500/0.2600 [10.91] | 0.7195 / 0.26 [10.909] | 0.0095 |  / 21.4 | open/ext>=avg | cancel 04:40:48 | site:react |
| 23 | 04:40:28 | E2QJ5DY015P5 | NO | 0.7000 | 0.20 | rn1_open | 4.0 | 0.7400 | 0.2500/0.2600 [12.31] | 0.7195 / 0.26 [12.312] | 0.0195 |  / 22.8 | open/ext>=avg | cancel 04:41:02 | site:react |
| 24 | 04:40:30 | E2QJ5XJ015P7 | NO | 0.6900 | 0.20 | rn1_open | 5.0 | 0.7400 | 0.2500/0.2600 [14.35] | 0.7195 / 0.26 [14.351] | 0.0295 |  / 24.9 | open/ext>=avg | cancel 04:41:03 | acq_ladder:off_ladder |
| 25 | 04:44:13 | E2QKWAM015P2 | NO | 0.7200 | 0.20 | rn1_open | 3.0 | 0.7500 | 0.2600/0.2700 [77.77] | 0.7250 / 0.255 [77.767] | 0.0050 |  / 87.8 | open/ext>=avg | cancel 04:44:22 | economic:admission_fails |
| 26 | 04:44:14 | E2QKWK1015P4 | NO | 0.7100 | 0.20 | rn1_open | 4.0 | 0.7500 | 0.2600/0.2700 [78.85] | 0.7250 / 0.255 [78.846] | 0.0150 |  / 88.9 | open/ext>=avg | cancel 04:44:22 | economic:admission_fails |
| 27 | 04:44:15 | E2QKWVE015P1 | NO | 0.7000 | 0.20 | rn1_open | 5.0 | 0.7500 | 0.2600/0.2700 [79.91] | 0.7250 / 0.255 [79.905] | 0.0250 |  / 89.9 | open/ext>=avg | cancel 04:44:36 | jump_2_ticks |
| 28 | 04:46:00 | E2QMPAT035P8 | NO | 0.6500 | 0.20 | rn1_open | 3.0 | 0.6800 | 0.3100/0.3200 [7.07] | 0.6550 / 0.315 [7.066] | 0.0050 |  / 27.1 | open/ext>=avg | cancel 04:46:23 | site:react |
| 29 | 04:46:01 | E2QMPMB035P7 | NO | 0.6400 | 0.20 | rn1_open | 4.0 | 0.6800 | 0.3100/0.3200 [8.29] | 0.6550 / 0.315 [8.29] | 0.0150 |  / 28.3 | open/ext>=avg | cancel 04:46:24 | economic:admission_fails |
| 30 | 04:46:02 | E2QMPYZ015P1 | NO | 0.6300 | 0.20 | rn1_open | 5.0 | 0.6800 | 0.3100/0.3200 [9.63] | 0.6550 / 0.315 [9.627] | 0.0250 |  / 29.6 | open/ext>=avg | cancel 04:50:09 | jump_2_ticks |
| 31 | 04:47:50 | E2QNHDG015P6 | NO | 0.6500 | 0.20 | rn1_open | 1.0 | 0.6600 | 0.3300/0.3400 [62.18] | 0.6537 / 0.335 [62.182] | 0.0037 |  / 63.5 | open/ext>=avg | cancel 04:49:59 | site:react |
| 32 | 04:47:52 | E2QNHRJG15P2 | NO | 0.6400 | 0.20 | rn1_open | 2.0 | 0.6600 | 0.3300/0.3400 [63.58] | 0.6537 / 0.335 [63.58] | 0.0137 |  / 64.9 | open/ext>=avg | FILL 04:50:10 | (cancel raced fill: jump_2_ticks) |
| 33 | 04:50:04 | E2QPHZ7035P2 | NO | 0.6500 | 0.20 | rn1_open | 0.0 | 0.6500 | 0.3400/0.3500 [3.83] | 0.6550 / 0.335 [3.832] | 0.0050 |  / 3.8 | open/ext>=avg | FILL 04:50:10 | (cancel raced fill: jump_2_ticks) |
| 34 | 04:53:14 | E2QR0G4G15PB | YES | 0.3300 | 0.40 | rn1_open | 5.0 | 0.3800 | 0.3800/0.3900 [1.08] | 0.3650 / 0.375 [1.085] | 0.0350 |  / 1.1 | HEDGE | cancel 04:54:49 | safety:account_risk |
| 35 | 04:53:15 | E2QR0RG015PB | NO | 0.6100 | 0.20 | rn1_extend | 0.0 | 0.6100 | 0.3800/0.3900 [2.12] | 0.6150 / 0.375 [2.119] | 0.0050 |  / 2.1 | AVG-DOWN | REJECTED | venue ORDER_STATE_REJECTED |
| 36 | 04:53:16 | E2QR10NG15PB | NO | 0.6000 | 0.20 | rn1_extend | 1.0 | 0.6100 | 0.3800/0.3900 [3.16] | 0.6150 / 0.375 [3.165] | 0.0150 |  / 3.2 | AVG-DOWN | FILL 04:53:23 |  |
| 37 | 04:53:18 | E2QR1BNG15P1 | NO | 0.5900 | 0.20 | rn1_extend | 2.0 | 0.6100 | 0.3800/0.3900 [4.56] | 0.6150 / 0.375 [4.562] | 0.0250 |  / 4.6 | AVG-DOWN | FILL 04:53:25 |  |
| 38 | 04:55:08 | E2QRW8Y035P8 | YES | 0.3500 | 0.80 | rn1_open | 7.0 | 0.4200 | 0.4200/0.4300 [1.21] | 0.4150 / 0.425 [1.211] | 0.0650 |  / 1.2 | HEDGE | cancel 05:00:02 | safety:account_risk |
| 39 | 04:55:09 | E2QRWHA015P8 | NO | 0.5600 | 0.20 | rn1_extend | 1.0 | 0.5700 | 0.4200/0.4300 [2.39] | 0.5650 / 0.425 [2.391] | 0.0050 |  / 2.4 | AVG-DOWN | FILL 04:55:17 |  |
| 40 | 04:55:11 | E2QRWVN035PB | NO | 0.5500 | 0.20 | rn1_extend | 2.0 | 0.5700 | 0.4200/0.4300 [3.75] | 0.5650 / 0.425 [3.747] | 0.0150 |  / 3.8 | AVG-DOWN | FILL 04:55:17 |  |
| 41 | 04:55:12 | E2QRX5WG55P4 | NO | 0.5400 | 0.20 | rn1_extend | 3.0 | 0.5700 | 0.4200/0.4300 [4.89] | 0.5650 / 0.425 [4.89] | 0.0250 |  / 4.9 | AVG-DOWN | FILL 04:55:18 |  |
| 42 | 04:57:33 | E2QSZMJG15P4 | NO | 0.4800 | 0.20 | rn1_extend | 2.0 | 0.5000 | 0.4900/0.5000 [9.03] | 0.4837 / 0.485 [9.027] | 0.0037 |  / 30.3 | AVG-DOWN | cancel 04:57:53 | acq_ladder:cap_drop_deepest |
| 43 | 04:57:35 | E2QT048G15PB | NO | 0.4700 | 0.14 | rn1_extend | 3.0 | 0.5000 | 0.4900/0.5000 [11.1] | 0.4837 / 0.485 [11.099] | 0.0137 |  / 32.4 | AVG-DOWN | cancel 04:57:53 | acq_ladder:cap_drop_deepest |
| 44 | 04:58:02 | E2QT6RXG15P9 | NO | 0.4900 | 0.20 | rn1_extend | 1.0 | 0.5000 | 0.4900/0.5000 [3.14] | 0.4950 / 0.485 [3.139] | 0.0050 |  / 13.2 | AVG-DOWN | cancel 04:58:47 | acq_ladder:off_ladder |
| 45 | 04:58:04 | E2QT78EG15P9 | NO | 0.4800 | 0.14 | rn1_extend | 2.0 | 0.5000 | 0.4900/0.5000 [5.11] | 0.4950 / 0.485 [5.108] | 0.0150 |  / 15.1 | AVG-DOWN | cancel 04:58:47 | acq_ladder:off_ladder |
| 46 | 04:59:50 | E2QV10FG15P1 | NO | 0.5200 | 0.20 | rn1_extend | 1.0 | 0.5300 | 0.4600/0.4700 [61.81] | 0.5238 / 0.465 [61.811] | 0.0038 | 63.011 / 63.0 | AVG-DOWN | cancel 05:00:02 | safety:account_risk |
| 47 | 04:59:51 | E2QV19J015PB | NO | 0.5100 | 0.12 | rn1_extend | 2.0 | 0.5300 | 0.4600/0.4700 [62.91] | 0.5238 / 0.465 [62.908] | 0.0138 | 64.108 / 64.1 | AVG-DOWN | cancel 05:00:02 | safety:account_risk |
| 48 | 05:00:30 | E2QVAQW015P5 | YES | 0.3700 | 1 | rn1_open | 9.0 | 0.4600 | 0.4600/0.4700 [1.18] | 0.4542 / 0.465 [1.177] | 0.0842 | 1.977 / 2.0 | HEDGE | FILL 05:04:06 |  |
| 49 | 05:00:31 | E2QVB10G15P1 | NO | 0.5200 | 0.20 | rn1_extend | 1.0 | 0.5300 | 0.4600/0.4700 [2.35] | 0.5242 / 0.465 [2.354] | 0.0042 | 3.154 / 3.2 | AVG-DOWN | cancel 05:02:13 | economic:admission_fails |
| 50 | 05:00:32 | E2QVB9R015P2 | NO | 0.5100 | 0.12 | rn1_extend | 2.0 | 0.5300 | 0.4600/0.4700 [3.43] | 0.5242 / 0.465 [3.434] | 0.0142 | 4.234 / 4.2 | AVG-DOWN | cancel 05:02:24 | acq_ladder:cap_drop_deepest |
| 51 | 05:02:16 | E2QW4PG015P8 | NO | 0.5100 | 0.08 | rn1_extend | 4.0 | 0.5500 | 0.4400/0.4500 [2.0] | 0.5200 / 0.45 [2.004] | 0.0100 |  / 22.0 | AVG-DOWN | cancel 05:02:24 | acq_ladder:cap_drop_deepest |
| 52 | 05:02:18 | E2QW56BG15PB | NO | 0.5000 | 0.13 | rn1_extend | 5.0 | 0.5500 | 0.4400/0.4500 [4.04] | 0.5200 / 0.45 [4.037] | 0.0200 |  / 24.0 | AVG-DOWN | cancel 05:02:24 | acq_ladder:cap_drop_deepest |
| 53 | 05:07:50 | E2QYPBJG35P6 | YES | 0.3700 | 0.40 | rn1_open | 3.0 | 0.4000 | 0.4000/0.4100 [1.12] | 0.3850 / 0.405 [1.115] | 0.0150 |  / 11.1 | HEDGE | cancel 05:24:44 | safety:bb_no_fair |
| 54 | 05:07:51 | E2QYPM2G15P9 | NO | 0.5700 | 0.20 | rn1_extend | 2.0 | 0.5900 | 0.4000/0.4100 [2.18] | 0.5750 / 0.405 [2.176] | 0.0050 |  / 12.2 | AVG-DOWN | cancel 05:12:46 | economic:admission_fails |
| 55 | 05:07:53 | E2QYPX7G55P4 | NO | 0.5600 | 0.20 | rn1_extend | 3.0 | 0.5900 | 0.4000/0.4100 [3.35] | 0.5750 / 0.405 [3.35] | 0.0150 |  / 13.4 | AVG-DOWN | FILL 05:24:27 |  |
| 56 | 05:07:59 | E2QYRJB035P9 | NO | 0.5800 | 0.20 | rn1_extend | 1.0 | 0.5900 | 0.4000/0.4100 [1.22] | 0.5847 / 0.405 [1.222] | 0.0047 | 1.522 / 1.5 | AVG-DOWN | cancel 05:12:46 | economic:admission_fails |
| 57 | 05:12:53 | E2R10B8G15P9 | NO | 0.5800 | 0.20 | rn1_extend | 1.0 | 0.5900 | 0.4000/0.4100 [1.05] | 0.5847 / 0.405 [1.053] | 0.0047 |  / 1.4 | AVG-DOWN | cancel 05:23:16 | economic:admission_fails |
| 58 | 05:12:55 | E2R10PV015P9 | NO | 0.5700 | 0.20 | rn1_extend | 2.0 | 0.5900 | 0.4000/0.4100 [2.53] | 0.5847 / 0.405 [2.531] | 0.0147 |  / 2.9 | AVG-DOWN | FILL 05:24:27 |  |
| 59 | 05:23:24 | E2R5TBTG15P6 | NO | 0.5800 | 0.20 | rn1_extend | 1.0 | 0.5900 | 0.4000/0.4100 [1.99] | 0.5850 / 0.405 [1.987] | 0.0050 |  / 2.0 | AVG-DOWN | cancel 05:23:47 | economic:admission_fails |
| 60 | 05:24:00 | E2R6348015P6 | NO | 0.5800 | 0.20 | rn1_extend | 2.0 | 0.6000 | 0.3900/0.4000 [1.07] | 0.5950 / 0.395 [1.069] | 0.0150 |  / 1.1 | AVG-DOWN | cancel 05:24:06 | economic:admission_fails |
| 61 | 05:24:20 | E2R67YG015PA | NO | 0.5800 | 0.20 | rn1_extend | 1.0 | 0.5900 | 0.4000/0.4100 [1.76] | 0.5850 / 0.405 [1.756] | 0.0050 |  / 1.8 | AVG-DOWN | FILL 05:24:27 |  |
| 62 | 05:36:13 | E2RBNZ9G15P7 | YES | 0.3800 | 1 | rn1_open | 3.0 | 0.4100 | 0.4100/0.4200 [1.07] | 0.4048 / 0.415 [1.065] | 0.0248 |  / 1.3 | HEDGE | cancel 05:41:10 | safety:account_risk |
| 63 | 05:36:14 | E2RBP7J015P9 | NO | 0.5700 | 0.20 | rn1_extend | 1.0 | 0.5800 | 0.4100/0.4200 [2.19] | 0.5748 / 0.415 [2.192] | 0.0048 |  / 2.4 | AVG-DOWN | cancel 05:38:49 | economic:admission_fails |
| 64 | 05:36:15 | E2RBPJMG15P2 | NO | 0.5600 | 0.20 | rn1_extend | 2.0 | 0.5800 | 0.4100/0.4200 [3.59] | 0.5748 / 0.415 [3.594] | 0.0148 |  / 3.8 | AVG-DOWN | cancel 05:38:49 | economic:admission_fails |
| 65 | 05:36:17 | E2RBQ26G55P6 | NO | 0.5500 | 0.20 | rn1_extend | 3.0 | 0.5800 | 0.4100/0.4200 [5.52] | 0.5748 / 0.415 [5.518] | 0.0248 |  / 5.7 | AVG-DOWN | cancel 05:39:12 | acq_ladder:off_ladder |
| 66 | 05:39:17 | E2RD2XP055P7 | NO | 0.5300 | 0.20 | rn1_extend | 3.0 | 0.5600 | 0.4300/0.4400 [3.94] | 0.5350 / 0.435 [3.943] | 0.0050 | 3.943 / 24.0 | AVG-DOWN | cancel 05:39:26 | acq_ladder:off_ladder |
| 67 | 05:39:19 | E2RD3DB015P1 | NO | 0.5200 | 0.20 | rn1_extend | 4.0 | 0.5600 | 0.4300/0.4400 [5.91] | 0.5350 / 0.435 [5.913] | 0.0150 | 5.913 / 25.9 | AVG-DOWN | cancel 05:39:26 | acq_ladder:off_ladder |
| 68 | 05:39:21 | E2RD3X1G15P5 | NO | 0.5100 | 0.20 | rn1_extend | 5.0 | 0.5600 | 0.4300/0.4400 [7.97] | 0.5350 / 0.435 [7.966] | 0.0250 | 7.966 / 28.0 | AVG-DOWN | cancel 05:39:26 | acq_ladder:off_ladder |
| 69 | 05:39:36 | E2RD7PSG15PA | NO | 0.5500 | 0.20 | rn1_extend | 2.0 | 0.5700 | 0.4200/0.4300 [0.97] | 0.5550 / 0.425 [0.968] | 0.0050 |  / 11.0 | AVG-DOWN | FILL 05:40:00 |  |
| 70 | 05:39:38 | E2RD85A015P2 | NO | 0.5400 | 0.20 | rn1_extend | 3.0 | 0.5700 | 0.4200/0.4300 [2.85] | 0.5550 / 0.425 [2.852] | 0.0150 |  / 12.9 | AVG-DOWN | FILL 05:40:00 |  |
| 71 | 05:42:45 | E2RENMP015PA | YES | 0.3900 | 1 | rn1_open | 1.0 | 0.4000 | 0.4000/0.4100 [1.03] | 0.3850 / 0.395 [1.033] | -0.0050 |  / 1.0 | HEDGE | FILL 05:42:58 |  |
| 72 | 05:42:46 | E2RENWZG15P5 | NO | 0.5700 | 0.20 | rn1_extend | 2.0 | 0.5900 | 0.4000/0.4100 [2.1] | 0.5950 / 0.395 [2.098] | 0.0250 |  / 2.1 | AVG-DOWN | FILL 05:42:59 | (cancel raced fill: economic:admission_fails) |
| 73 | 05:42:47 | E2REP50G15P2 | NO | 0.5600 | 0.12 | rn1_extend | 3.0 | 0.5900 | 0.4000/0.4100 [3.12] | 0.5950 / 0.395 [3.116] | 0.0350 |  / 3.1 | AVG-DOWN | cancel 05:42:58 | economic:admission_fails |
| 74 | 05:45:42 | E2RG11F035P8 | YES | 0.2700 | 0.60 | rn1_open | 0.0 | 0.2700 | 0.2700/0.2800 [1.18] | 0.2647 / 0.285 [1.178] | -0.0053 |  / 11.5 | HEDGE | cancel 05:46:37 | safety:account_risk |
| 75 | 05:45:43 | E2RG19QG15PA | NO | 0.6900 | 0.20 | rn1_extend | 3.0 | 0.7200 | 0.2700/0.2800 [2.18] | 0.6947 / 0.285 [2.181] | 0.0047 |  / 12.5 | open/ext>=avg | FILL 05:45:57 |  |
| 76 | 05:45:45 | E2RG1NE015P7 | NO | 0.6800 | 0.20 | rn1_extend | 4.0 | 0.7200 | 0.2700/0.2800 [3.68] | 0.6947 / 0.285 [3.679] | 0.0147 |  / 14.0 | open/ext>=avg | FILL 05:45:57 |  |
| 77 | 05:45:52 | E2RG3A8G15P1 | NO | 0.7000 | 0.20 | rn1_extend | 2.0 | 0.7200 | 0.2700/0.2800 [1.28] | 0.7145 / 0.275 [1.282] | 0.0145 | 1.782 / 1.8 | open/ext>=avg | FILL 05:45:57 |  |
| 78 | 05:49:12 | E2RHM8NG15P9 | NO | 0.4800 | 0.20 | rn1_extend | 1.0 | 0.4900 | 0.5000/0.5100 [39.44] | 0.4849 / 0.505 [39.445] | 0.0049 |  / 39.5 | AVG-DOWN | cancel 05:50:50 | acq_ladder:off_ladder |
| 79 | 05:49:13 | E2RHMHT015P1 | NO | 0.4700 | 0.20 | rn1_extend | 2.0 | 0.4900 | 0.5000/0.5100 [40.54] | 0.4849 / 0.505 [40.541] | 0.0149 |  / 40.6 | AVG-DOWN | cancel 05:49:19 | acq_ladder:cap_drop_deepest |
| 80 | 05:49:29 | E2RHRE8015P7 | NO | 0.4900 | 0.20 | rn1_extend | 1.0 | 0.5000 | 0.4900/0.5000 [0.96] | 0.4949 / 0.495 [0.958] | 0.0049 | 1.058 / 1.1 | AVG-DOWN | cancel 05:49:37 | economic:admission_fails |
| 81 | 05:49:31 | E2RHRXS015P8 | NO | 0.4700 | 0.11 | rn1_extend | 3.0 | 0.5000 | 0.4900/0.5000 [2.96] | 0.4949 / 0.495 [2.958] | 0.0249 | 3.058 / 3.1 | AVG-DOWN | cancel 05:49:53 | acq_ladder:cap_drop_deepest |
| 82 | 05:49:47 | E2RHWQCG15P4 | NO | 0.4700 | 0.09 | rn1_extend | 3.0 | 0.5000 | 0.4900/0.5000 [8.85] | 0.4810 / 0.495 [8.851] | 0.0110 |  / 22.9 | AVG-DOWN | cancel 05:49:53 | acq_ladder:cap_drop_deepest |
| 83 | 05:50:03 | E2RJ0NDG15P2 | NO | 0.4900 | 0.20 | rn1_extend | 0.0 | 0.4900 | 0.5000/0.5100 [0.98] | 0.4942 / 0.495 [0.978] | 0.0042 | 1.778 / 1.8 | AVG-DOWN | cancel 05:50:10 | economic:admission_fails |
| 84 | 05:50:04 | E2RJ0XHG35P5 | NO | 0.4700 | 0.11 | rn1_extend | 2.0 | 0.4900 | 0.5000/0.5100 [2.03] | 0.4942 / 0.495 [2.029] | 0.0242 | 2.829 / 2.9 | AVG-DOWN | cancel 05:50:50 | acq_ladder:off_ladder |
| 85 | 05:57:38 | E2RNFVDG15P4 | NO | 0.4900 | 0.20 | rn1_extend | 1.0 | 0.5000 | 0.4900/0.5000 [17.16] | 0.4949 / 0.495 [17.156] | 0.0049 | 17.256 / 17.3 | AVG-DOWN | cancel 06:01:03 | safety:late:Q4 |
| 86 | 05:57:40 | E2RNGASG15P9 | NO | 0.4800 | 0.20 | rn1_extend | 2.0 | 0.5000 | 0.4900/0.5000 [19.14] | 0.4949 / 0.495 [19.144] | 0.0149 | 19.244 / 19.3 | AVG-DOWN | cancel 06:01:03 | safety:late:Q4 |
| 87 | 05:57:42 | E2RNGTF015P8 | NO | 0.4700 | 0.11 | rn1_extend | 3.0 | 0.5000 | 0.4900/0.5000 [21.13] | 0.4949 / 0.495 [21.131] | 0.0249 | 21.231 / 21.3 | AVG-DOWN | cancel 06:01:03 | safety:late:Q4 |
| 88 | 05:58:11 | E2RNQX0015P5 | YES | 0.3700 | 1 | rn1_open | 10.0 | 0.4700 | 0.4700/0.4800 [3.01] | 0.4544 / 0.475 [3.012] | 0.0844 |  / 13.6 | HEDGE | cancel 06:22:21 | acq_ladder:off_ladder |

### 2.5 Rewards, depth and queue

* **Rewards are 0.**
  * The two `REWARD_CHECK` rows (04:56, 05:56) list 218 earnings rows: 127 PAID and 91 SKIPPED. The `rows_brief` sample (50 rows) contains no row for this slug.
  * `CAMPAIGN_ECONOMICS.by_market` for this slug shows `rewards_paid_usd 0`, `reward_dates []` and `reward_rows.truncated false`.
  * `REWARD_LEDGER` shows this slug as `status THEORETICAL` with `accrued_conservative_usd 0.0` and `below_minimum true`.
  * No PAID row exists for this market.
* **Book depth and queue position were not logged per quote.**
  * There are no displayed sizes, queue-ahead figures or depth reads for any order or fill.
  * Available instead:
    * the ORDER `ticks_behind_best_bid`;
    * bid and ask without sizes (`BEST_BID_QUOTE`, `jump_pause`, `FILL_MARKOUT.book_before`);
    * the heartbeat `depth_ticks` setting (1);
    * `REWARD_LEDGER` time aggregates only. These are our resting and qualifying contract-seconds by ticks from best (for example, at 05:56, tick 3 shows 829.2 s resting and 55.4 s qualifying) and `avg_competing_depth_ex_own_both_sides` of about 322k–536k contracts, averaged over the period.
  * **A queue-position fill model is therefore impossible from these logs.**

---

## 3. Rule under test (precise definition)

* **Averaging-down order.** At submission, the bot holds more than 0 of the order's side in the scenario being simulated, the order is not a hedge, and px is below that side's average cost in that scenario.
  * Hedge means the side was in `BEST_BID_QUOTE.acq.pairing` at the decision. All 9 YES orders were hedges.
  * Classification is sequential on the counterfactual inventory. Once fills are removed, a later order is judged against the new average.
* **Permitted only if both of these hold:**
  1. **FRESH:** fair age at submission ≤ 5 s.
  2. **EDGE:** conservative fair − px − fee − AS ≥ min_edge + R.
     * Fair, AS, min_edge and fee are the logged values from the decision `BEST_BID_QUOTE` (AS = 0, min_edge = 0, fee = 0 on every row).
     * R = 0.00, 0.01 or 0.02 per contract.
* **Freshness evidence.** Variant names: "S" = strict, "B" = bound-fresh.
  * **Strict (S), as specified.** Age = logged intl `age_s` from a same-pass `LIVE_FAIR` line whose band matches the admission fair to 1e-9, plus (ORDER t − decision t). If no such line exists, the order is **not fresh**.
  * **Bound-fresh (B), a sensitivity.** Where no age is logged, the formula in §2.1 gives an upper bound: age ≤ (half-width − 0.010)/0.001 s. This assumes intl spread ≥ 0.01 (every `LIVE_FAIR` intl spread before 06:02 was 0.01 or 0.02) and disagreement ≥ 0. The decision-to-submit gap is then added.
  * **"Bd" variant.** Same bound, at decision time (no gap added). It produced fills and P&L identical to B.
* **No-adverse-move variant.** An averaging-down order is also forbidden if p_YES at the decision moved against the held side since the last same-side fill in the scenario: higher p_YES for NO, lower for YES. p at the fill is the latest `BEST_BID_QUOTE.acq.fair_p` or `LIVE_FAIR.p` at or before the logged FILL time.
* **Non-averaging-down orders** (openings, extensions at or above average, hedges) are kept exactly as observed.

## 4. Simulation method (ASSUMED)

* **A1. Fill model.** A kept order fills exactly as it did in reality (same time, qty and px). A suppressed order produces no fill. No order the bot never placed is invented, and no fill is ever increased.
* **A2. Hedges.**
  * Each YES hedge fill is capped at the counterfactual unpaired quantity at that moment, min(actual fill, max(0, NO − YES)).
  * The resting size of a hedge is capped the same way at placement, for the worst-case metric.
  * Sensitivity "+hedge pair-cap": a hedge whose px + counterfactual NO average > 0.97 is treated as not placed. This is the bot's own `_bb_pairing` test with the logged `pair_cap 0.97`. No replacement hedge at a lower price is simulated.
* **A3. Resting orders** that are kept occupy the book from ORDER time until their first cancel line, their fill, or the reject.
* **A4. P&L.** Settled P&L assumes YES pays 1, NO pays 0, and fees, rebates and rewards are all 0. Matched/residual split uses average cost per side.

## 5. Results detail (SIMULATED)

### 5.1 Fills that change

* **Strict, R = 0.00, 0.01 and 0.02, and strict + no-adverse.** 13 changes:
  * 11 NO averaging-down fills removed. None of them has a logged fair age:
    * E2QR10NG15PB 0.60
    * E2QR1BNG15P1 0.59
    * E2QRWHA015P8 0.56
    * E2QRWVN035PB 0.55
    * E2QRX5WG55P4 0.54
    * E2QYPX7G55P4 0.56
    * E2R10PV015P9 0.57
    * E2R67YG015PA 0.58
    * E2RD7PSG15PA 0.55
    * E2RD85A015P2 0.54
    * E2RENWZG15P5 0.57
  * Hedge E2QVAQW015P5 YES 0.37 cut from 1.0 to 0.4.
  * Hedge E2RENMP015PA YES 0.39 cut from 1.0 to 0 (removed).
  * NO fills kept: 04:18 0.61 (opening), 04:50 0.64 and 0.65, and 05:45:57 0.69, 0.68 and 0.70. These are extensions at or above average. Their fill timing is ASSUMED unchanged.
* **Bound, R = 0.00.** 4 changes:
  * NO fills removed: E2QYPX7G55P4, E2RD7PSG15PA and E2RD85A015P2. Their bound age at submission is 13.4, 11.0 and 12.9 s.
  * E2RENMP015PA cut from 1.0 to 0.8.
* **Bound, R = 0.01.** 6 changes:
  * NO fills removed: E2QRWHA015P8, E2QYPX7G55P4, E2R67YG015PA, E2RD7PSG15PA and E2RD85A015P2.
  * E2RENMP015PA cut from 1.0 to 0.4.
* **Bound, R = 0.02.** 10 changes:
  * NO fills removed: E2QR10NG15PB, E2QRWHA015P8, E2QRWVN035PB, E2QYPX7G55P4, E2R10PV015P9, E2R67YG015PA, E2RD7PSG15PA and E2RD85A015P2.
  * E2QVAQW015P5 cut from 1.0 to 0.8.
  * E2RENMP015PA removed.
* **Pair-cap sensitivities.** Same NO removals as their base variant, except that hedges E2QVAQW015P5 and/or E2RENMP015PA are removed outright. E2QVAQW is removed in strict and B-0.02; E2RENMP is removed in all four pair-cap variants.

`minpor_avgdown_decisions.csv` lists KEEP or SUPPRESS for each of the 47 averaging-down orders under each variant, with the fair, net, gap, logged age and bound age.

### 5.2 Fair-age coverage

* Of 88 orders, **29** have a decision fair matched to a same-pass `LIVE_FAIR` line with a logged intl age. The other 59 have none.
* Of the 47 averaging-down orders, **18 have a logged age and 29 do not.** Under the strict rule those 29 are not fresh.
* Of the 11 averaging-down orders that actually filled, **0** have a logged age.
* Among the 18 with a logged age, 8 are still not fresh at submission:
  * 5 because the decision `BEST_BID_QUOTE` was 17–64 s before the ORDER. The bot placed them in a later pass whose fair was not logged.
  * 3 because they were the third ladder level, sent 5.9–8.0 s after the decision.
* `RN1_CANCEL` does log `fair_age_s` (0.0–5.3 s) and `fair_mid`, but only at cancel time, never at submission.

### 5.3 Downstream behaviour that is uncertain in every counterfactual

These are not simulated. The real bot's state would have differed.

* **Ladder caps.** The `acq_ladder:cap_drop_deepest` cancels (04:57:53, 05:02:24, 05:49:19 and 05:49:53) happened because the market residual and per-market caps were binding on the *real* inventory (about 0.83–0.99 of filled-plus-resting worst-case exposure, against the per-market and joint-residual caps; the code comment cites $12 and $1, and the live environment values were not read). With less NO inventory, deeper levels would have stayed and more ladder orders would have been sent. Their fills are not invented.
* **Ladder re-centring and top-ups.** These depended on the real fills (`recentre: move`, with a top-up at the same tick after a fill). Anchors and later prices could have differed.
* **Hedge size and price.** These were driven by the real unpaired quantity and the real NO average. See A2: the outcome is very sensitive to this.
* **Later NO extensions.** The 05:45:57 fills at 0.69, 0.68 and 0.70 were extensions at or above average in reality. Their existence and size depended on the ladder state and caps at that moment.
* **Account-level gates.** Account-risk refusals and cancels, request-budget deferrals and the late cutoff are account- or market-level. They are assumed unchanged.

### 5.4 Why the no-adverse variant suppresses everything

* For every NO averaging-down order, p_YES at the decision was higher than p_YES at the last kept NO fill:
  * reference 0.355 at 04:18:02, 0.335 at 04:50:10 and 0.275 at 05:45:57;
  * p_YES at the orders was 0.375–0.505.
* In this market the live fair tracked the international mid, so "price below my average" and "fair moved against me" were the same event.

## 6. Data completeness and assumptions

**Queries.** Railway `get-logs` on deployment 54557d4e, with the slug in the filter. Every window returned fewer than 500 lines, so none was truncated:

| Query | Window (UTC) | Lines |
|---|---|---|
| ORDER, FILL, BEST_BID_CANCEL, RN1_CANCEL, SETTLEMENT, PILOT_PNL, late_cutoff, place_refused | 04:13–06:40 | 243 |
| All slug lines except `BEST_BID_QUOTE` / heartbeat / `L5_LIVE_HB` | 04:13–04:20 | 95 |
| ″ | 04:20–04:35 | 139 |
| ″ | 04:35–04:50 | 151 |
| ″ | 04:50–05:05 | 252 |
| ″ | 05:05–05:20 | 89 |
| ″ | 05:20–05:35 | 156 |
| ″ | 05:35–05:50 | 239 |
| ″ | 05:50–06:10 | 290 |
| ″ | 06:10–06:40 | 201 |
| `BEST_BID_QUOTE` | 04:13–04:30 | 40 |
| ″ | 04:30–05:00 | 79 |
| ″ | 05:00–05:30 | 50 |
| ″ | 05:30–06:00 | 93 |
| ″ | 06:00–06:40 | 15 (cross-checked against an all-kinds query of 343 lines) |
| Global REWARD_CHECK, ACCOUNT_RISK, ws_stale, REWARD_LEDGER, CAMPAIGN_ECONOMICS (+ heartbeat) | 04:00–06:45 | 304 |

**What the logs contain and miss.**

* **Not found.** No `L5_LIVE_HB` line was returned. No line has kind `late_cutoff`; the late cutoff appears as block/cancel `late:Q4` from 06:01:03.
* **Change-logged decisions.** `BEST_BID_QUOTE` is written only when the decision key changes. The decision fair and book can therefore be stale relative to an ORDER; the gap is reported for every row.
* **Sparse fair log.** `LIVE_FAIR` is written at most once per 30 s per ok/no state. Fair age is **not** logged on ORDER lines.
* **ws_stale for this slug:** 04:21:21 (3.26 s), then only after 06:28.
* **position_mismatch_suspected:**
  * 04:55:17 (book 1.2 vs venue 1.4): transient, within the 45 s grace. `INVENTORY_RECONCILE` later reconciled it.
  * 06:36:07: after the game.
* **Book depth and queue:** not available (§2.5).

**Assumptions.** These are A1–A4 above, plus:

* the formula-derived freshness bound in variant B;
* the fill time (logged `FILL` t) used as the reference for "last same-side fill";
* average-cost matched/residual split.
