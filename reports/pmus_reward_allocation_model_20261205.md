# PMUS liquidity-reward allocation model: expected reward from time-aligned score (5 Dec 2026)

Issue #251, review comment 7446946379.

**Status, in the order the operating model requires:**
- **L5 fidelity:** not applicable. This is the reward-economics component around the RN1 × Bonereaper hybrid.
- **Execution:** none. No orders, deploys or Railway changes. Railway logs were read read-only. Public data came from keyless GETs.
- **Accounting:** **expected reward ≠ credited reward.** The only reward money is a venue `/v1/incentives/earnings` row with status PAID: $25.10 lifetime, none since 26 Nov. **Modelled net ≠ realized P&L.**

## Verdict

1. **The new model replaces the proxy κ.** It computes EXPECTED reward under the venue rule, using the actual length of each time period and our own time-aligned book reads.
   - On 63 venue rows (14–18 Nov, $15.19 computed), venue ÷ forecast is **1.23** in aggregate. The 90% CI is [0.56, 3.26] with UTC days as clusters, and [0.61, 3.13] with markets as clusters.
   - The old proxy had basis-B κ = 0.29 and basis-A κ = 0.72. It was fitted on today's books against November payments.
   - **On the 33 rows both models cover:**

     | Model | Median per-row error | Rows within 3× |
     |---|---|---|
     | New | 0.31 dex (2.0×) | 55% |
     | Old | 0.93 dex (8.4×) | 27% |

   - Rank correlation of forecast against venue amount across the 63 rows: Spearman 0.63.
2. **Per-market error is still large.** The median absolute error is 0.47 dex (3×), and only 46% of rows fall within 2×.
   - The worst rows are short table-tennis matches. A 11–27 minute match had only 1–2 book reads at the bot's 60 s logging cadence.
   - The per-second rule needs per-second books. Logged 60 s samples are the binding limitation, not the rule.
3. **Allocation reading (the split of the pool across markets).**
   - The pool assigned **per event** fits our rows. For these single-market moneyline events, that is the same as per market.
   - A **programme-wide** split under-forecasts by 2× (aggregate 1.95). Its market count is a lower bound, so the true programme split would under-forecast by more. The programme-wide split is rejected again.
   - **The actual period length matters.** The bot assumed a 3 h live period. That worsens the per-row error from 0.47 to 0.61 dex and halves the table-tennis forecasts.
   - The **$1 minimum grouping** was re-checked against the forecast: account × UTC period-end day, no carry-over. The forecast predicts the PAID/SKIPPED status of **4 of 5** UTC days correctly. It misses 16 Nov: forecast $0.22, venue $1.13 PAID.
4. **Ranking.**
   - Conservative net $/capital-hour is now available in `pmus_sports_opportunity_rank.rank(by="net_per_capital_hour")`, default off.
   - On the 23:15Z slate (60 programme markets with books), **no market is positive at the conservative bound.**
   - Esports carries the largest EXPECTED reward ($2.4–3.2/h for a two-sided 1-share quote) but has no tape, so its net is unknown (§5).

## 5. Fresh opportunities ranked by conservative net $/capital-hour (slate at 23:02–23:16Z)

**Inputs**
- Keyless discovery found 473 markets in 385 events that were live or starting within 6 h. Of these, 263 carry a liquidity programme and 258 have a period paying now.
- Books were read for the 60 markets with the highest pool.
- Evidence: `reports/evidence/pmus_reward_allocation_20261205/fresh_slate_incentives_books_2315Z.jsonl.gz`, `fresh_opportunities_ranked_2315Z.json`, `slate_discovery_2302Z.json.gz`.

**Per-market reward term**
- EXPECTED reward of a 1-share bid at each touch, computed by `pmus_reward_allocation`.
- Budget = pool ÷ actual period length.
  - Live periods use the family's median live length from our own rows, for example 102 min for doubles and 144 min for ATP.
  - The pool is divided by the markets of the event in the programme.
- The result is multiplied by the INV-R policy's resting side-hours per operated hour.

**Per-family trading terms**
- Source: the 5 Dec whole-position replay, `inventory_policy.json`, `INV-R|full`:
  - matched-pair $/h;
  - residual $/h, which is the adverse selection and inventory cost;
  - fees $0, as measured.
- Capital = $1 resting collateral + the family's maximum residual.

**Conservative net**
- Reward at ×0.56, and only if this market's own period clears $1 at that bound. Live work is one market at a time, so other markets are not assumed to help.
- Plus the trading net's 90% CI lower bound.
- Where the family has fewer than 8 markets in the replay, the worse of the family bound and the pooled all-sports bound is used.

**Result:**
- **No market is positive at the conservative bound.**
- 26 of 60 markets have trading economics; the rest have no tape.
- Ranked by conservative net $ per capital-hour (EXPECTED ≠ credited; modelled ≠ realized):

| # | Market | Family | Period (pool $, target, DF) | Bid/ask | Our share b/a (1 sh at touch) | EXPECTED reward $/h, 2-sided 1 sh | Reward lower $/h per operated h | Matched − adverse $/h (INV-R family) | Trading lower bound $/h (basis) | Capital $ | Central net $/cap-h | **Conservative net $/cap-h** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `aec-itfwo-tiames-vidjan-2026-12-06` | tennis ITF | day_of (10, 7500, 0.35) | 0.95/0.96 | 0.4835/0.0001 | 0.4031 | 0.0943 | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.011 | **-0.142** |
| 2 | `aec-utr-mosdev-gupsaa-2026-12-05` | tennis UTR | live (30, 500, 0.3) | 0.93/0.95 | 0.0013/0.0051 | 0.0386 | 0.0000 (floor not cleared → 0) | -0.183 | -0.286 (family) | 2.00 | -0.085 | **-0.143** |
| 3 | `aec-utr-baoden-conluc-2026-12-05` | tennis UTR | live (30, 500, 0.3) | 0.62/0.63 | 0.0017/0.0019 | 0.0219 | 0.0000 (floor not cleared → 0) | -0.183 | -0.286 (family) | 2.00 | -0.088 | **-0.143** |
| 4 | `aec-utr-nawmin-niemar-2026-12-05` | tennis UTR | live (30, 500, 0.3) | 0.05/0.28 | 0.0000/0.0000 | 0.0000 | 0.0000 (floor not cleared → 0) | -0.183 | -0.286 (family) | 2.00 | -0.092 | **-0.143** |
| 5 | `aec-utr-hanluc-kormic-2026-12-05` | tennis UTR | live (30, 500, 0.3) | 0.41/0.50 | 0.0000/0.0000 | 0.0000 | 0.0000 (floor not cleared → 0) | -0.183 | -0.286 (family) | 2.00 | -0.092 | **-0.143** |
| 6 | `aec-itfwo-nanono-sukim-2026-12-06` | tennis ITF | day_of (10, 7500, 0.35) | 0.59/0.60 | 0.0014/0.2731 | 0.2287 | 0.0000 (floor not cleared → 0) | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.035 | **-0.173** |
| 7 | `aec-itfwo-yerhon-kelche-2026-12-06` | tennis ITF | day_of (10, 7500, 0.35) | 0.95/0.96 | 0.0515/0.0002 | 0.0431 | 0.0000 (floor not cleared → 0) | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.061 | **-0.173** |
| 8 | `aec-itfwo-saryos-tanyon-2026-12-06` | tennis ITF | day_of (10, 7500, 0.35) | 0.71/0.82 | 0.0228/0.0011 | 0.0199 | 0.0000 (floor not cleared → 0) | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.064 | **-0.173** |
| 9 | `aec-itfwo-zaybak-eloswa-2026-12-05` | tennis ITF | day_of (10, 7500, 0.35) | 0.79/0.80 | 0.0132/0.0093 | 0.0187 | 0.0000 (floor not cleared → 0) | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.064 | **-0.173** |
| 10 | `aec-itfwo-niybha-samshr-2026-12-06` | tennis ITF | day_of (10, 7500, 0.35) | 0.51/0.52 | 0.0019/0.0144 | 0.0136 | 0.0000 (floor not cleared → 0) | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.065 | **-0.173** |
| 11 | `aec-itfwo-sunha-viedee-2026-12-06` | tennis ITF | day_of (10, 7500, 0.35) | 0.24/0.85 | 0.0015/0.0111 | 0.0105 | 0.0000 (floor not cleared → 0) | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.065 | **-0.173** |
| 12 | `aec-itfwo-peilee-saitha-2026-12-06` | tennis ITF | day_of (10, 7500, 0.35) | 0.75/0.76 | 0.0048/0.0023 | 0.0059 | 0.0000 (floor not cleared → 0) | -0.200 | -0.522 (pooled, family n<8) | 3.01 | -0.066 | **-0.173** |

Unknown trading economics (no tape) -- ranked after every known row; shown with the adverse selection at which they would break even:

| Market | Family | Period (pool $) | Bid/ask | Our share b/a | EXPECTED reward $/h, 2-sided 1 sh | Break-even adverse selection $/h (reward x0.56) | Period reward lower $ |
|---|---|---|---|---|---|---|---|
| `aec-valorant-feo-bbb-2026-12-05` | aec-valorant | live (64) | 0.64/0.65 | 0.218/0.046 | 3.225 | 1.806 | 4.74 |
| `aec-cs2-bst-agx-2026-12-05` | aec-cs2 | live (64) | 0.40/0.41 | 0.016/0.169 | 2.447 | 1.370 | 3.32 |
| `aec-cs2-bsta-quin-2026-12-05` | aec-cs2 | live (64) | 0.33/0.34 | 0.059/0.122 | 2.400 | 1.344 | 3.26 |
| `aec-valorant-ele-maf-2026-12-05` | aec-valorant | live (64) | 0.77/0.78 | 0.048/0.084 | 1.610 | 0.901 | 2.37 |
| `aec-valorant-nv-srb-2026-12-05` | aec-valorant | live (64) | 0.53/0.57 | 0.003/0.076 | 0.968 | 0.542 | 1.42 |
| `aec-cod-obm-van-2026-12-05` | aec-cod | live (64) | 0.81/0.82 | 0.025/0.017 | 0.544 | 0.304 | 0.76 |
| `aec-cs2-pcy-lco-2026-12-05` | aec-cs2 | live (64) | 0.60/0.61 | 0.008/0.029 | 0.479 | 0.268 | 0.65 |
| `aec-cod-tex-riyf-2026-12-05` | aec-cod | live (64) | 0.82/0.84 | 0.017/0.012 | 0.361 | 0.202 | 0.51 |
| `aec-cs2-bar-isg-2026-12-05` | aec-cs2 | live (64) | 0.66/0.67 | 0.004/0.019 | 0.305 | 0.171 | 0.41 |
| `aec-cs2-gls-alka-2026-12-05` | aec-cs2 | live (64) | 0.62/0.63 | 0.008/0.002 | 0.126 | 0.071 | 0.17 |

**The only positive central value is the doubles market `aec-atpdb-ariascarou-dickersarsan-2026-12-05`.**

| Measure | Value |
|---|---|
| EXPECTED reward, two-sided 1 share | $1.31/h |
| Lower-bound period reward | $1.25, which clears $1 alone |
| Central net | +0.155 $/capital-h |
| Conservative net | **−0.200 $/capital-h** |

- Its family's trading terms rest on **one market and 1.4 operated hours**. Under the pooled trading bound (−0.52 $/h) it is negative.
- The refresh report already classed doubles as BLOCKED by market count.

**Esports** is the family where the new model moves the answer most.
- The top three live markets carry EXPECTED reward of $2.4–3.2/h for a two-sided 1-share quote.
- At the 0.56 bound, they would break even at adverse selection up to **$1.3–1.8/h**. At esports' own lower bound of 0.28, the figure is $0.7–0.9/h.
- For comparison, the tennis two-sided q=1 loss is $0.4–1.3/h.
- There is **no esports tape**, so the net is unknown, and the ranking puts these markets after every known row.
- In November, esports was over-forecast (venue ÷ forecast 0.61).

### Smallest next step (document only, nothing armed)

Nothing is positive at the conservative bound, so **no live integration is proposed**. The ranking flag stays off.

If owner-approved, the smallest step that could change this is a **shadow-only** measurement of esports adverse selection:
1. Add the esports leagues (cs2, valorant, cod, dota2) to the read-only recorder's book/trade filter. This is the recorder change already proposed in `reports/pmus_sports_coverage_ranking_20261205.md`, and it needs owner approval.
2. Offline, run `pmus_reward_allocation.expected_reward` on the recorded per-second books with a hypothetical 1-share touch quote. Run `queue_position_tape.py` for fills and the 60 s markout.
3. Pre-registered pass rule:
   - conservative net > 0, using reward × 0.28 (esports' own lower bound) and the adverse-selection 90% upper bound;
   - at least 8 markets;
   - both halves positive.
4. Only after a pass, `rank(by="net_per_capital_hour")` would be enabled in a **shadow** selector log.

Rewards stay out of every trading EV, gate and size. Any money step remains a separate owner approval, one market at a time, with no automatic rearm.

## 1. The rule (official docs, read 5 Dec 2026)

Sources:
- `docs.polymarket.us/incentives/liquidity`, fetched successfully.
- `polymarket.us/rewards`, fetched successfully. It showed 200 programmes covering 69,853 markets.
- The venue's `/v1/incentives` time periods (`rewardPool`, `discountFactor`, `targetSize`, `maxSpread`, `period`, `start`, `end`), as already used by `src/pmus_sports_rewards.py`.

| Element | Rule |
|---|---|
| Eligible orders | Resting limit orders only. Market orders do not qualify. |
| Sampling | Every second, a random snapshot of the book is taken. Every second of the time period weighs the same, whatever the liquidity on the book. |
| Score | `discountFactor ^ (ticks from best) × size`, per order, per side. A tick is the market's minimum increment. |
| Qualifying size (Target Size) | Per side, the exchange walks from the best price outward, one whole level at a time, accumulating raw size across all participants until Target Size is reached.<br>• Orders inside the walk score; orders beyond it score 0.<br>• A side that never reaches Target Size does not qualify.<br>• There is no per-trader minimum and no cap. |
| Normalization across makers | Bid and ask are each normalised to 1.0 per qualifying snapshot. Our share of a side = our score ÷ total score in that side's walk, so each side carries half of the second's budget. |
| Qualifying spread (Max Spread, optional) | The size-adjusted price is the level where a side's walk reaches Target Size.<br>• Both sides must reach Target Size, and their size-adjusted prices must be within 2 × maxSpread of each other. Otherwise nobody is paid that second.<br>• Without Max Spread, each side stands alone. |
| Forfeits | A failed second still counts toward the period. Its budget is not redistributed. |
| Budget sharing | The pool is "the total amount paid out for a time period, shared across the program's markets — never summed per market".<br>• The split is **not published**.<br>• Our rows support per event; the programme-wide split is rejected (§3). |
| Time periods | **early:** listing → event start − 6 h.<br>**day-of:** event start − 6 h → event start.<br>**live:** event start → settlement.<br>**daily (per event):** 00–24 ET.<br>The per-second budget is pool ÷ **actual** period seconds. |
| Minimum payout | Rewards under $1.00 are not paid. The grouping is **account × UTC day on which the period ends**, all programmes pooled, no carry-over. This was verified on all 116 bot-era rows on 2 Dec, and matches 4 of 5 days of this forecast. |
| Payout cadence | Rewards are calculated within 5 business days of the period's end, then credited within 2 business days. |
| Cancelled or postponed games | No reward is paid. |

## 2. Code

| File | Change |
|---|---|
| `src/pmus_reward_allocation.py` (new, 457 lines) | Pure, no network. Provides:<br>• `ProgramTerms` and `period_seconds()` for actual live, early, day_of and daily periods. A length is never guessed.<br>• `side_walk()` and `snapshot_allocation()`: the venue walk with whole boundary level, the discount factor, own-order dedup, size-adjusted price, the Max Spread book test and forfeits.<br>• `expected_reward()` over a trajectory of snapshots, with measured and unmeasured seconds (central vs lower) and a time-varying sharing divisor.<br>• `sharing_divisor()` (market / event / program) and `budget_per_side_second()`.<br>• `payable_by_period_end_day()`, the verified $1 grouping.<br>• `compare_to_venue()` and `cluster_bootstrap_ratio()`: forecast vs venue computed rows, with PAID kept separate.<br>• `conservative_net_per_capital_hour()`.<br>All outputs carry `LABEL_EXPECTED`. |
| `src/pmus_sports_opportunity_rank.py` | `rank(rows, by=None)`:<br>• default `flow`, which is unchanged;<br>• `by="net_per_capital_hour"`, or env `PMUS_RANK_NET_PER_CAPITAL_HOUR=1` (**default off**).<br>`net_per_capital_hour()` computes (reward_expected × 0.56 [only if `reward_floor_cleared`] + matched-pair − adverse selection − fees) ÷ capital. Unknown economics or capital ≤ 0 give None, and those rows rank after every known row. Eligibility gates are unchanged. |
| `scripts/l5_sports_eval/reward_allocation_backtest.py` | Backtest against venue rows (§3). |
| `scripts/l5_sports_eval/reward_opportunity_rank.py` | Fresh-slate fetch (keyless) and rank (§5). |
| `tests/test_pmus_reward_allocation.py` (19 tests) | Hand-computed cases:<br>• two makers, plus the dedup and NO-leg orientation;<br>• budget sharing: market, event, program and a per-snapshot divisor;<br>• actual period length;<br>• below Target Size, and the $1 floor grouping by UTC period-end day;<br>• wide-spread forfeit, including the exact 2 × maxSpread limit and a size-adjusted price set by depth rather than a small touch order;<br>• order beyond the walk, whole boundary level, and a better price moving the best;<br>• hold and unmeasured seconds;<br>• logged-share inversion;<br>• comparison and bootstrap;<br>• conservative net. |
| `tests/test_sports_opportunity_rank.py` (+5 tests) | Off by default with flow order unchanged; net ordering with unknown rows last; reward only when the floor clears; gates kept and an unknown mode rejected; capital 0 or None gives None. |

**Test result:**
- Relevant suites: 17 files covering reward scoring, adjusted, calibration, advisory, frontier, threshold, unknown terms, qualification scope, ledger, reward-led, rn1 reward-aware, payoff ×3, sports inventory, the ranking, and the rank callers' shadow breadth, boundary preflight and execution shadow.
- **Branch: 470 passed. Base 16e295579: 446 passed.** The difference is the 24 new tests; nothing regressed.

## 3. Backtest: forecast vs our venue rows (replaces κ)

**Data**
- Venue rows: `rows_116.csv`, every bot-era `/v1/incentives/earnings` row (PAID/SKIPPED), with our resting contract-minutes, mean order size and the market's start and end.
- **Time-aligned competition:** the sports bot's own `reward_program` log lines (Railway get-logs, read-only), 14–18 Nov.
  - 2,325 lines, one public-book read per quoted market about every 60 s.
  - Each line gives the venue-rule share of a 10-lot probe at each touch, the touch, and our ladder price.
  - Saved to `reports/evidence/pmus_reward_allocation_20261205/railway_reward_program_est_20261114_18.jsonl.gz`.
- From 25 Nov the bot logged no such line, so later rows cannot be forecast from time-aligned books.

**Method (per row)**
1. Invert each logged share s of a probe q into the competing walk score: C = q(1/s − 1).
2. Our score = DF^k × Q, where k is the ticks our quote sat behind the touch in that sample and Q is our mean order size.
3. Our share x = ours ÷ (C + ours).
4. EXPECTED = (pool ÷ actual period seconds ÷ sharing ÷ 2) × our order-seconds × mean x.
5. The comparison is with the venue's **computed** amount. PAID and SKIPPED are both the venue's calculation before the floor; **only PAID is money.**

**Coverage**
- 63 of 116 final rows, $15.19 of $19.61.
- 35 rows from 25–30 Nov have no time-aligned book log.
- 18 rows from 14–18 Nov have no sample or no programme terms; these are mainly CFB, whose tier is unknown.

| Variant | Forecast $ | Venue $ (computed) | Venue ÷ forecast [90% CI, market clusters] | Median log10(venue ÷ forecast) | Median abs error (dex) | Within 2× | Within 3× |
|---|---|---|---|---|---|---|---|
| **central: actual period, per-market/event pool, probe 10** | 12.36 | 15.19 | **1.23 [0.61, 3.13]**; day clusters [0.56, 3.26] | +0.30 | **0.47** | 46% | 52% |
| lower (order behind touch excluded when C ≥ Target) | 12.36 | 15.19 | 1.23 | +0.30 | 0.47 | 46% | 52% |
| upper (our order already inside C) | 16.00 | 15.19 | 0.95 [0.48, 2.33] | +0.30 | 0.46 | 48% | 51% |
| bot's assumed 3 h live period | 9.10 | 15.19 | 1.67 [0.74, 8.52] | +0.60 | 0.61 | 35% | 35% |
| programme split (count = programme markets the bot saw within ±15 min; a lower bound on the count) | 7.77 | 15.19 | 1.95 [0.79, 10.0] | +0.60 | 0.60 | 32% | 41% |
| probe size 5 instead of 10 (sensitivity) | 19.89 | 15.19 | 0.76 [0.37, 1.97] | +0.30 | 0.31 | 46% | 59% |

The lower variant equals the central one because the walk-exclusion condition never triggered: November books were thin.

**By family (central)**

| Family | Rows | Forecast $ | Venue $ | Venue ÷ forecast [90% CI] |
|---|---|---|---|---|
| Esports moneyline | 30 | 9.63 | 5.86 | 0.61 [0.28, 2.24] |
| Table-tennis moneyline | 17 | 2.58 | 8.79 | 3.41 [1.49, 6.63] |
| ATP/WTA | 10 | 0.06 | 0.48 | 8.5 [3.0, 27] |
| Doubles / ITF / UTR | 6 | 0.10 | 0.06 | — |

Reading the families:
- Table tennis and ATP are **under**-forecast. In table tennis this comes from the 1–2 samples per short match; the 18 rows with fewer than 5 samples have an aggregate ratio of 3.1.
- Esports is over-forecast, driven by `cs2-brute-eid` (forecast $5.36 vs $0.56) and `cs2-all-nvo` (forecast $2.00 vs $0.34). These are long markets where we rested 10-lots for hours but only 5 and 53 samples were logged.

**$1 grouping check, by UTC day of period end**

| UTC day | Forecast, covered rows | Venue, covered rows | Predicted status | Venue status |
|---|---|---|---|---|
| 14 Nov | 3.04 | 2.10 | PAID | PAID ($2.76) ✓ |
| 15 Nov | 6.26 | 2.94 | PAID | PAID ($3.20) ✓ |
| 16 Nov | 0.22 | 1.13 | SKIPPED | **PAID ($1.13) ✗** |
| 17 Nov | 0.19 | 0.48 | SKIPPED | SKIPPED ($0.49) ✓ |
| 18 Nov | 2.65 | 8.54 | PAID | PAID ($8.66) ✓ |

**Forecast vs paid per market**

These are the 20 largest venue rows. All 63 rows under every variant are in `reports/evidence/pmus_reward_allocation_20261205/backtest_rows.csv`, and the summary is in `backtest_summary.json`.

| Market | Period ends (UTC day) | Venue status | Venue $ computed | Forecast $ central [upper] | Forecast with the bot's 3 h period | Samples | Live period, min | Venue ÷ forecast |
|---|---|---|---|---|---|---|---|---|
| `setkameua-khevse-helval-2026-11-18` | 11-18 | PAID | 3.40 | 0.249 [0.333] | 0.029 | 2 | 21 | 13.7 |
| `setkamemd-ciumir-melvla-2026-11-18` | 11-18 | PAID | 1.88 | 0.278 [0.358] | 0.018 | 2 | 11 | 6.8 |
| `dota2-tsea-all-2026-11-14` | 11-14 | PAID | 1.72 | 0.897 [1.232] | 0.569 | 48 | 114 | 1.9 |
| `cs2-ep-ytigeres-2026-11-16` | 11-16 | PAID | 0.91 | 0.081 [0.082] | 0.030 | 36 | 66 | 11.2 |
| `setkameua-skhser-konvas-2026-11-15` | 11-15 | PAID | 0.77 | 0.000 [0.000] | 0.000 | 8 | 33 | 154.0 |
| `setkameua-zhavit-sukiho-2026-11-18` | 11-18 | PAID | 0.74 | 0.483 [0.753] | 0.040 | 1 | 15 | 1.5 |
| `cs2-brute-eid-2026-11-15` | 11-15 | PAID | 0.56 | 5.358 [6.620] | 4.756 | 5 | 160 | 0.1 |
| `setkameua-kotand-lipole-2026-11-18` | 11-18 | PAID | 0.47 | 0.066 [0.097] | 0.010 | 2 | 27 | 7.2 |
| `wtt-ricwal-joesey-2026-11-18` | 11-18 | PAID | 0.43 | 0.126 [0.154] | 0.046 | 21 | 65 | 3.4 |
| `dota2-xe-ch-2026-11-17` | 11-17 | SKIPPED | 0.40 | 0.101 [0.109] | 0.067 | 13 | 119 | 3.9 |
| `setkameua-stemak-yakste-2026-11-18` | 11-18 | PAID | 0.37 | 0.682 [1.195] | 0.048 | 1 | 13 | 0.5 |
| `cs2-btf-ht-2026-11-15` | 11-15 | PAID | 0.36 | 0.029 [0.029] | 0.022 | 79 | 140 | 12.6 |
| `dota2-fro-leg-2026-11-15` | 11-15 | PAID | 0.35 | 0.295 [0.350] | 0.245 | 48 | 149 | 1.2 |
| `cs2-all-nvo-2026-11-14` | 11-14 | PAID | 0.34 | 2.004 [2.503] | 2.470 | 53 | 222 | 0.2 |
| `setkameua-zaiboh-popedu-2026-11-18` | 11-18 | PAID | 0.25 | 0.327 [0.389] | 0.027 | 1 | 15 | 0.8 |
| `cs2-btf-baks-2026-11-15` | 11-15 | PAID | 0.24 | 0.256 [0.335] | 0.178 | 56 | 125 | 0.9 |
| `atp-edwwin-enzagu-2026-11-17` | 11-18 | PAID | 0.23 | 0.011 [0.012] | 0.011 | 130 | 176 | 20.3 |
| `cs2-mzp-aces-2026-11-15` | 11-15 | PAID | 0.19 | 0.162 [0.198] | 0.105 | 56 | 116 | 1.2 |
| `setkameua-hreiur-chaboh-2026-11-18` | 11-18 | PAID | 0.16 | 0.099 [0.142] | 0.012 | 3 | 22 | 1.6 |
| `cs2-ytigeres-jumbo-2026-11-16` | 11-16 | PAID | 0.14 | 0.115 [0.123] | 0.030 | 14 | 48 | 1.2 |

**Residual error and what it changes**
- The forecast is unbiased to within its CI in aggregate. Per row it is still a factor of about 3.
- The lower 90% bound of the aggregate ratio, **0.56** (UTC-day clusters), is the haircut that converts EXPECTED into the **lower-bound** reward used for ranking. It replaces the κ = 0.29 multiplier, which mixed estimator error with the payout floor.
- Families the model under-forecasts (table tennis, ATP) are treated conservatively by this factor. Esports' own lower bound is 0.28.

**Limitations**
- The share samples come at about 60 s, not per second.
- Our resting order-seconds are a per-row aggregate (`rest_contract_min_approx`), not order-by-order.
- The probe size of 10 is the code default. An environment override was not verified, so size 5 is shown as a sensitivity.
- DF for esports (0.4) is inferred.
- Only 14–18 Nov is covered: since 25 Nov the bot logs no time-aligned share. The `REWARD_LEDGER` started 30 Nov, and its rows have no venue row yet.

## 4. What "expected" means in production

Use `expected_reward()` with:
- per-second (or per-read) public books;
- our resting orders at that second;
- `ProgramTerms` with the **actual** period length;
- `divisor` = markets of the event in the programme.

The `usd_lower` field counts only measured seconds. For ranking, multiply the expected reward by 0.56 and count it only if the account's UTC period-end day clears $1 at that bound.

It never feeds a trading gate, an EV, sizing or a cancel. Credited reward stays whatever `/v1/incentives/earnings` reports as PAID.

## 6. Reproduce
```
python3 scripts/l5_sports_eval/reward_allocation_backtest.py            # §3 (offline)
python3 -m pytest -q tests/test_pmus_reward_allocation.py tests/test_sports_opportunity_rank.py
python3 -I scripts/l5_sports_eval/coverage_discovery.py SLATE.json      # keyless
python3 -I scripts/l5_sports_eval/reward_opportunity_rank.py fetch SLATE.json OUT.jsonl 60
python3 scripts/l5_sports_eval/reward_opportunity_rank.py rank OUT.jsonl OUT.json   # §5
```
