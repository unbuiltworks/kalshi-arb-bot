# PMUS liquidity-reward scoring: rule check, code fixes, live measurements (2 Dec 2026)

This is read-only research. No orders, credentials, deploys or Railway changes were used.

Labels used in this document:

- **MODELED**: arithmetic on public book snapshots. It is not money.
- **VENUE ROW**: an `/v1/incentives/earnings` row. Only a PAID row is money.
- **Nothing in this document is realized.**

Branch `dev/l5-reward-scoring`, based on `dca327026`.

Data in `analysis/l5/sports/reward_scoring_20261202/`:

- book samples (gzip);
- per-market MODELED output;
- the sampler and analysis scripts;
- the venue doc pages as read today.

## 0. Answer in brief

1. **Grok's numbers come from a per-market reading of the pool.** At $10 on the deep-ITM ETH strike 1560 we measure the same order of magnitude, **$2.37/h** (Grok: $3.61/h). The NBA prop live pool gives **$17–72/h** per market (Grok: $17.86/h).
   - polymarket.us/rewards, read today, says the pool is *"the total amount paid out for a time period, shared across the program's markets — never summed per market."* The docs describe a daily period as *"a per-day pool on an event"*.
   - Our backtest (section 4) fits an **event-level split**. It rejects a programme-wide equal split.
   - Under the event-level split, ETH above-day shares $175 across 27 strikes, and the BKN@OKC player props share $500 across 368 markets. The ETH and NBA-prop figures fall by 27× and 368×.
2. **At our limits** ($12/market, $1 one-sided residual, clip 0.2), MODELED event-split reward is:

   | Market group | Per unit | Clip 0.2 | $1 per leg |
   |---|---|---|---|
   | ETH deep strikes | per day | ~$0.001 | $0.15–0.25 |
   | Live table-tennis / ITF moneylines (single-market events) | per match | $0.01–0.17 | $0.12–0.57 |
   | NBA live props (pre-game book; live not measured) | per game | ~$0.002–0.02 | $0.015–0.24 |
   | Finance (`kpic`) | per day | — | ~$0.01 |

3. **The payout grouping, per the lead's verified finding,** is account × UTC calendar day of period end, with all programmes pooled and no carry-over. So the $1 floor applies to the **daily account total**, not to each market.
   - Several live TT/ITF matches a day at $1 per leg can plausibly sum past $1/day (MODELED gross ~$1–10/day, depending on how many matches are quoted).
   - That agrees with history: 18 Nov paid $7.98 over 14 TT rows, which is $0.57 per row.
   - Small orders are **not** ruled out by the floor under that grouping.
4. **Inventory risk is the binding constraint, not the floor.**
   - On live TT/ITF, the 4–5 min markout after a touch move measured **−1.6c to −7.0c per contract**. The MIN@POR fill rate is 5–7.4 filled contracts per resting contract-hour.
   - That puts the MODELED inventory cost at $1 per leg around **$0.25–0.9 per match**. This is the same size as, or larger than, the reward ($0.12–0.57).
   - The ETH deep strikes are the only place where the MODELED reward is clearly above the modeled inventory cost, and that is cents a day.
5. **Bottom line.** With existing capital, rewards can plausibly clear the $1 account-day floor, mainly from live single-market sports moneylines. They are **not** a meaningful positive expectancy after inventory cost: about $0 ± $1 per day, MODELED. They are not a reason to change size. No figure here is realized.

## 1. Official rules vs code (sources: `venue_doc_*_20261202.md`, polymarket.us/rewards)

| Rule (venue text) | Code before | Now |
|---|---|---|
| Score = DF^(ticks from best) × size. "A tick is always one minimum price increment (1c or 0.1c)" | tick passed per market by callers (`orderPriceMinTickSize`). No hardcoded value in the owned files | unchanged. Test pins 0.001 vs 0.01 behaviour. Callers in `pmus_sports_two_sided.py` still default to 0.01 when the spec lacks a tick (not my file; noted) |
| Bids walk from best downward, asks upward | correct (`book_sides`, `ladder_side_score`) | regression test. Grok's descending ask sort would start the walk at the worst ask |
| NO bid at n = YES offer at 1−n | correct | regression test |
| Walk "one whole price level at a time" until target. "Every order from the best price through the size-adjusted price qualifies" | correct (whole boundary level scores) | unchanged |
| **Size-adjusted price = "the price level that gets there"** | **DEFECT:** size-weighted average of the walked levels | fixed: level price (`walk_side`, `ladder_side_score`, `own_side_detail`) |
| **Max Spread midpoint = "halfway between the two size-adjusted prices — not the best-bid/best-offer midpoint"**; pass iff both sides reach target and gap ≤ 2×maxSpread | **DEFECT:** touch mid with average prices (`quote_shares`, `_combine_side_scores`, `resting_qualification`). The crypto module was already right | fixed via a new `max_spread_check`. Results add `size_adj_mid`; `mid` stays the touch mid |
| No maxSpread: each side stands alone | correct | regression test |
| Each side normalised to 1.0 per snapshot. Failed seconds are forfeited, not redistributed | 0.5 × (bid share + ask share) × pool rate | unchanged. An unqualified side's half counts as forfeited (conservative; docs silent for no-maxSpread programmes) |
| TimePeriod `end` (documented optional field) | **DEFECT:** treated as an unknown term, so the period was marked ineligible; a past end was not honoured | fixed: `end` is known, and `period_pacing` returns `ended` after it |
| Pool "shared across the program's markets" | `pool_rate_usd_s` = full pool per market (upper bound). `M_event` is always 1 in production (no `event_of` passed) | added `event_key`, `M_event_auto`, `pool_rate_usd_s_event`, `rate_usd_s_event_shared`. Existing fields unchanged |
| Period length | live assumed 3 h; daily 86,400 s | unchanged. The reward **per period** = pool × average share is independent of the assumed length; only $/h depends on it |
| $1 minimum, grouping unpublished | ledger has its own scopes | added `payable_after_floor` and a pluggable `payable_by_grouping` (row / programme×period×date / account-date / custom). Lead's verified grouping: account × UTC day of period end |
| Calibration | `ratio_paid_over_projected` treats SKIPPED as $0, which mixes the floor into estimator error | added `ratio_computed_over_projected` (PAID + SKIPPED amounts) and per-market-day log errors |
| Own-order displacement (our better price moves the best and pushes others out of the walk) | correct (`ladder_side_score` recomputes on the merged book) | regression test |
| Price→contracts | callers convert $ to contracts (N/px). NO leg uses the NO price | analysis uses N/yes_px and N/no_px |

**Semantic changes for consumers** (the other agent's `pmus_sports_two_sided.py`, `pmus_reward_led.py` and `pmus_reward_allocation_advisory.py`):

- `size_adj_px` values change.
- `max_spread_ok` changes for books with a small order at the touch or a gap behind it. It can now pass where it failed before, and fail where it passed.
- `within_max_spread` per own level is measured from the size-adjusted mid. It is informational only: the venue test is of the book.
- `legs_within_max_spread` is unchanged. Its docstring now says it is a bot policy, not the venue rule.
- No signature changed. All new fields and functions are additive.

**Grok arithmetic check.** $10 at 0.50 is 20 contracts; the pool is $5,000 and competition is 50,000.

- If 50k is the competing score **on that side**: one side is half the per-second pool, so 20/50,020 × 5,000 × 0.5 = **$1.00** per period at full uptime.
- If 50k is the total over both sides (25k per side): 20/25,020 × 2,500 = $2.00.

So "~$2" holds only with competition counted over both sides. Per side, the owner's ~$1 is right before uptime. `modeled_period_reward` encodes this, and a test pins it. Both figures then need the market's pool split (section 0.1).

## 2. Live validation (MODELED)

**Window and sampling**

- Window: **2026-12-02 15:05:48Z – 16:38:13Z** (92 min), stopped on the lead's instruction.
- Sampling: one book read per market per ~45 s, 124 snapshots for each fixed market. Live sports markets were picked dynamically when they started; each has 26–56 snapshots.
- Total: 1,612 book reads, 0 errors, ~0.3 req/s (public gateway; feed reads at ≤1 req/s).

**Programme parameters, verified from `/v1/incentives`.** None of these periods carries `end`. Ticks were read from `/v1/market/slug` and are all **0.01**.

| Programme | Pool | Target | DF | maxSpread | Period | Markets in event / programme |
|---|---|---|---|---|---|---|
| `crypto_alt_above_day_20261110` (named ETH 1520/1560) | $175 | 500 | 0.4 | 0.05 | daily_event | 27 (ETH 2 Dec) / 59 |
| `nba_regular_player_props_live_20261125` (named bensti-gte1) | $500 | 400 | 0.35 | none | live | 368 (BKN@OKC) / 415 |
| `nba_regular_player_props_day_of_20261125` | $12 | 150 | 0.3 | none | day_of | 368 / 415 |
| `kpic_20261116` ("finance daily") | $250 | 500 | 0.5 | 0.06 | daily_event | 5 per event / 102 |
| `table_tennis_moneyline_live_20261018` | $17 | 4,800 | 0.5 | none | live | 1 |
| `itf_ml_live_20261018` | $52 | 7,500 | 0.5 | none | live | 1 |

Grok's ETH, props and finance parameters match the feed exactly. **Its pool-per-market reading does not.** Other pools seen: `nfl_spreads_live_20261125` $5,500 / 25,000 / 0.25 (1,189 markets); `nba_regular_moneyline_live_20261125` $30 / 75,000 / 0.3. Both match the issue's hypotheses.

**Placement and sizes.** We join both touches: a YES bid at the best bid and a NO bid at 1 − best ask. Sizes are $N per leg, N/px contracts. "r$1" means $1 per leg, our residual cap; "clip" means 0.2 contracts per leg.

**Columns.**

- "Pays" = fraction of snapshots in which the second qualifies with us in it.
- Comp = median competing score, bid / ask.
- $/period is MODELED under the **event-split** pool (per-market reading in brackets).
- Live sports: per match. Daily: per day.

| Market (programme) | Snaps | Pays | Comp b/a | clip $/period | r$1 $/period | $10 $/period | $25 $/period |
|---|---|---|---|---|---|---|---|
| ETH 1520 (above-day) | 124 | 0.85 | 2000/1017 | 0.001 | **0.25** [6.79] | 1.44 [38.9] | 2.06 [55.5] |
| ETH 1560 | 124 | 0.85 | 8000/324 | 0.001 | **0.21** [5.79] | 2.11 [56.9] | 2.87 [77.4] |
| ETH 1660 (near ATM) | 124 | 0.84 | 1124/944 | 0.003 | 0.03 [0.73] | 0.18 [4.9] | 0.37 [9.9] |
| ETH 1680 (book empty 40%) | 124 | 0.57 | 5000/5000 | 0.000 | 0.003 [0.08] | 0.03 [0.74] | 0.07 [1.8] |
| ETH 1700 | 124 | 0.98 | 432/716 | 0.004 | 0.15 [4.05] | 0.95 [25.6] | 1.81 [49.0] |
| kpic AVGO 22b | 124 | **0.00** (target never met) | 6/5 | 0 | 0 | 0 | 0 |
| kpic AMD 13.0b | 124 | 1.00 | 8531/9992 | 0.001 | 0.011 [0.055] | 0.11 [0.55] | 0.28 [1.38] |
| NBA bensti-gte1, live pool, **pre-game book** | 124 | 1.00 | 27/162 | 0.006 | 0.056 [20.6] | 0.38 [139] | 0.64 [235] |
| NBA bensti-gte3, same | 124 | 1.00 | 9/409 | 0.021 | 0.24 [87.2] | 0.59 [217] | 0.69 [253] |
| NBA shaale-gte3, same | 124 | 1.00 | 576/101 | 0.002 | 0.015 [5.5] | 0.14 [49.8] | 0.28 [104] |
| TT sydvit-kagvit (live) | 56 | 0.71 | 4410/2954 | 0.17 | **0.57** | 1.31 | 1.72 |
| TT kuzgre-chaboh-dh2 (live) | 42 | 0.69 | 2093/1112 | 0.06 | 0.50 | 1.76 | 2.40 |
| TT sempet-hordom (live) | 26 | 1.00 | 2664/2133 | 0.06 | 0.37 | 1.02 | 1.59 |
| TT hordom-mezond (live) | 42 | 0.74 | 2662/2554 | 0.03 | 0.29 | 1.27 | 1.94 |
| TT azaart-elfiva (live) | 42 | 0.83 | 3737/4581 | 0.01 | 0.12 | 0.74 | 1.31 |
| ITF alishc-miasla (live) | 40 | 1.00 | 1403/2919 | 0.05 | 0.47 | 3.48 | 6.51 |
| ITF pangra-jampik | 124 | 0.93 | 8/113 | 0.62 | 5.16 | 19.3 | 25.8 |

Notes on the table:

- **pangra-jampik is excluded from the ranking.** Its mid was frozen at 0.475 with no touch change in 92 min, so it is likely a suspended or stale match.
- TT/ITF sides reach Target Size only through deep stub levels (0.01–0.08 / 0.72–0.99). That is legitimate without a maxSpread, but it is why the touch is almost uncontested.
- The **NBA live-prop rows use a pre-game book.** The live period starts at tip-off, 03 Dec 01:00Z, after this window. Live books will be deeper. These rows are an upper bound and **live props remain unmeasured**.
- ETH 1520/1560 rewards come mostly from the NO leg at 0.01–0.02 ($1 = 50–100 contracts), a lottery-like leg. Max Spread failed in 15% of ETH snapshots, even at deep strikes.

**Inventory risk, MODELED**

- **Sports.** Fill rate 5–7.4 filled contracts per resting contract-hour (MIN@POR). Markouts −0.5c at 30 s and −1.7c at 300 s (evidence analysis). Measured here on live TT/ITF over ~4–5 min after a touch move: **−1.6c to −7.0c**. At $1 per leg (~4–5 resting contracts), a 40-min TT match fills ~13–25 contracts, costing **$0.22–1.75 per match**, against a reward of $0.12–0.57.
- **ETH.** Touch moves of 18–56/h near the money, with a measured 5-min markout of **+0.7c to +2.4c** (no adverse selection detected; small sample). The deep strikes barely move (0–1/h). The cost is the tail on the cheap leg: a $1 NO lottery leg loses ≤$1 if ETH falls through the strike. Using the market's own price as the probability (2%) gives about **$0.02/day** expected.

## 3. Ranked opportunities within existing limits ($1 per leg, $12/market, one market per programme slot)

All figures are MODELED and use the central event split.

| Rank | Opportunity | Reward | Inventory cost | Reward-adjusted EV | Clears $1? (account × UTC-day grouping) |
|---|---|---|---|---|---|
| 1 | ETH above-day deep strikes (1520/1560/1700), both legs at the touch | $0.15–0.25/day per strike | ~$0.02/day tail + spread risk | **+$0.13–0.23/day per strike** | only with other activity that day (3 strikes ≈ $0.6) |
| 2 | Live TT / ITF moneylines (single-market events) | $0.12–0.57 per match | $0.22–1.75 per match | **−$1.6 to +$0.35 per match**; sign unresolved | yes, if ≥2–8 matches a day; gross ~$1–10/day |
| 3 | NBA live player props | $0.015–0.24 per game per market (pre-game book, upper bound) | unmeasured live; sports markouts apply | ≈ 0 or negative | not alone |
| 4 | Finance `kpic` | ≤$0.01/day (AMD); AVGO never qualifies | low | ≈ 0 | no |
| 5 | ETH near-the-money strikes | $0.003–0.03/day | 18–56 touch moves/h | ≈ 0 | no |

Under the per-market pool reading (upper bound, the one Grok used):

- ETH deep strikes: $4–7/day per strike at $1 per leg.
- NBA props: $5–87 per game at $1 per leg.

That reading is contradicted by the rewards page. The backtest also favours the event split (section 4).

## 4. Backtest of the estimator against our own venue rows

**Inputs.** Market-days with both a bot THEORETICAL estimate and a venue row (MEV_NO_FAIR 25 Nov set, plus the 30 Nov ledger point). The row amount is the venue's computed reward whether PAID or SKIPPED. $0.01 rows are cent-rounded, so ±50% on those rows.

| Market-day | Estimate | Venue row | Estimate / venue |
|---|---|---|---|
| atpdb delanedelane 25 Nov | 1.24 | 0.59 PAID | 2.1 |
| TT slomyk-fasiva | 0.31 | 0.10 PAID | 3.1 |
| TT tebyar-paryur | 0.038 | 0.01 PAID | 3.8 |
| UTR kawgab-duadan | 0.089 | 0.01 SKIPPED | 8.9 |
| UTR feragu-tistom | 0.030 | 0.05 SKIPPED | 0.6 |
| UTR boymel-gobvic | 0.015 | 0.02 SKIPPED | 0.75 |
| ATP jaskub-carove | 0.074 | 0.01 PAID | 7.4 |
| Serie A lec-ata 30 Nov (3 markets per event) | 0.055 per market / 0.018 event split | 0.01 SKIPPED | 5.5 / 1.8 |

**Estimator error, per row**

- Per-market reading: aggregate venue/estimate = 0.43; median log10(estimate/venue) = 0.54 (3.4×); MAE 0.54 dex; range 0.6× to 8.9×.
- Event split (corrected central): aggregate 0.44; median 0.41 dex (2.6×); MAE 0.48 dex.
- The estimator **overstates by about 2–3×**. A programme-wide split would understate by about 100× (TT live has 166 markets), so the programme-wide split is rejected.
- The size-adjusted-price and maxSpread fixes do not change these rows: none of these programmes has a maxSpread.

**Under payout groupings** (MODELED estimate, then payable):

| Grouping | Modeled payable |
|---|---|
| Per row | $1.24 (only delanedelane ≥ $1) |
| Programme × period × date | $1.24 (doubles 1.24; TT 0.35, UTR 0.13, ATP 0.07 below) |
| Account × day (all pooled, the lead's verified rule; UTC day of period end not reconstructed here) | $1.80 |

The venue actually PAID 0.71 of the 0.80 computed for the 25-Nov-dated rows that were paid. Reconciling exact grouping is the other agent's task.

**The MIN@POR ledger (1 Dec) has no venue row yet.** Its modeled reward is ~1e-6.

## 5. Gaps

- NBA props were not measured in their live period (tip-off 03 Dec 01:00Z). The rows above are pre-game books.
- The pool split between a programme's markets is unpublished. Event split is the best-supported reading, not a confirmed one.
- The real live-period length per match is unknown. $/period is unaffected; $/h assumes 3 h.
- Fill probability for our own quotes is borrowed from MIN@POR. Touch-move counts are an upper bound on fills. ETH tail risk uses the market price as the probability.
- The TT/ITF sample covers 6 matches in 92 min, in one afternoon.
- The backtest has n = 8, with cent-rounded rows.
- `pmus_sports_two_sided.py` defaults tick to 0.01 when a market spec lacks it. It is not my file; it should fail closed instead.
