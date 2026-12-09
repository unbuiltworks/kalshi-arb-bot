# PMUS crypto combo scan: all listed families, exact relationships, executable economics

Research only. The scan used public unauthenticated GETs and a read-only recorder log pull. Nothing was ordered, armed or deployed. All prices are displayed books at a snapshot. Nothing below is realized.

## 0. Lead: nothing makes money after costs

- **Live scans:** 4 full scans on 2026-12-09, 17:00Z to 17:27Z. Each covered 1,452 open crypto markets in 30 to 38 settlement groups. Every market book was read. **0 combos had a positive guaranteed floor after fees.** In every scan the cheapest one-unit guaranteed cover cost **$1.00 before fees** (BTC daily: YES above-44000 + NO above-46000) and **$1.0022 after fees**. Every other group cost $1.01 to $1.06 before fees.
- **Recorder replay:** this covered the aligned BTC 15m / last-5m guaranteed pair (R6 below) over 8 windows, 14:30Z to 16:30Z, with 5,183 paired book snapshots. **0 snapshots were positive after fees.** The cheapest pair cost was $1.03 to $1.95 before fees.

**Frequency:** 0 per day observed. **Capacity:** 0. Nothing here contributes to the $480/day target.

## 1. Inventory (verified 2026-12-09 ~17:00Z)

**Sources:**
- `GET gateway.polymarket.us/v1/series`: 925 series, all pages read.
- `/v1/events?series_id=..&closed=false`.
- Each market's `assetPriceTerms` (the API field) and `description` (the rules text).

The scan found 57 crypto series and about 1,452 to 1,480 open markets. Non-crypto up/down series were seen and left out: gold, silver, WTI, natgas, USA500/100/30 and JAPAN225.

| family | assets | horizon / T (`windowEnd`) | payoff rule (rules text) | index (`indexSymbol`) | settlement value | open markets |
|---|---|---|---|---|---|---|
| updown-5m / 15m / 1h / 1d | BTC ETH SOL XRP | 5m, 15m, 1h, 1d (17:00 ET) | Up iff X(end) >= X(start); `priceToBeat` publishes X(start) | BRTI, ETHUSD_RTI, SOLUSD_RTI, XRPUSD_RTI | 60 prices in the last minute before T, simple average. Rounded to 2 dp for BTC and ETH, **4 dp for SOL**, 5 dp for XRP | 1 per series |
| updown-4h, btc-updown-1m | listed | 4h, 1m | | | | **0 open at scan** |
| strike-hourly / daily / weekly | 4 assets | hourly; 17:00 ET daily; Friday 17:00 ET weekly | YES iff X(T) >= K; "exactly equal settles to Yes" | same | simple average, 2 dp (5 dp for XRP) | BTC 103/83/100, ETH 61/33/100, SOL 15/31/77, XRP 11/9/21 |
| range-hourly / daily / weekly | 4 assets | same | YES iff L <= X(T) <= U, "inclusive of both bounds". `rangeKind` is BELOW, INTERIOR or ABOVE. U equals the next L minus 1 unit (abutting) | same | same | BTC 104/84/101, ETH 62/34/101, SOL 16/32/78, XRP 12/10/22 |
| hit-weekly / monthly | 4 assets | week, month | One-touch: a **trimmed** 60-second mean is >= K (UP) or <= K (DOWN) at any time from the later of listing and `windowStart`. "May settle early" | same | trimmed mean (top and bottom 20% removed), 2 dp (5 dp for XRP) | 13 to 16 each |
| `btc` (legacy, id 101) | BTC | to 2027-01-01 | hit 100k/150k; yearly price ranges | BRTI | trimmed mean, **rounding not stated: UNVERIFIED** | 41 |

**Common market terms:**
- `feeCoefficient` = **0.11** on every crypto market. The repo's Tier-1 account figure is 0.095; the scanner uses the larger of the two.
- Fee per fill = theta × C × p × (1 − p). The venue rounds to the cent, half-even. The scanner rounds up to the cent to stay conservative.
- `orderPriceMinTickSize` 0.01 and `minimumTradeQty` 0.01.
- `endDate` is T + 30 minutes. It is not the observation time.
- The book endpoint serves the YES book. NO ask = 1 − YES bid, which matches the `marketSides` No quote.
- 8 of 8 recorded BTC 15m windows published the same `settlementPrice` as their aligned last 5m window. This is an empirical check that they share X(T).

**UNVERIFIED:**
- Void, cancellation and disputed-print handling. The CPC.pdf contract terms were not read.
- The exact one-touch start instant.
- Rounding for the legacy `btc` series.

## 2. Exact relationships

**Model:** each contract side is a predicate `lo <= V < hi`. Two contracts share a variable V only if index, method, rounding and T are all equal. Inclusive ranges become `[L, U + unit)`.

**State enumeration:** `enumerate_states` builds a grid that realises every ordering of the free variables against all constants. It keeps only representable values. Variables that differ are independent, so the state space is their product.

**Cheapest guaranteed cover:** a shortest path over breakpoints, so it is exact for any number of legs.

| # | combination | states → payoff per unit | floor |
|---|---|---|---|
| R1 | YES + NO, same market | V<K → 1, V>=K → 1 | 1 |
| R2 | YES K1 + NO K2, same V, K1 <= K2 (nested strikes) | below → 1, between → 2, above → 1 | **1** |
| R2' | YES K2 + NO K1 (reversed) | the middle state pays 0 | 0 |
| R3 | full range partition (BELOW + all INTERIOR + ABOVE) at one T | exactly one range pays 1 | **1** |
| R4 | strike K + the ranges on the other side of K (K on a range boundary; hourly, daily and weekly ladders share boundaries) | 1 in every state | **1** |
| R5 | 3 or more legs: any chain of intervals covering the line (mixed range and threshold) | >= 1, and 2 where intervals overlap | **1** |
| R6 | 15m (or 1h, or the hourly strike) and the last 5m at the same T, **both references published**: if A <= B, 15m Up + 5m Down; if A > B, the mirror | 1, 2, 1 | **1** |
| R6' | the same pair **before the 5m reference prints** | 4 Up/Down combinations, all reachable: 1, 2, 0, 1 | 0 |
| R7 | nested one-touch, same window and direction | 1, 2, 1 on the running max or min | **1** |
| R8 | one-touch vs terminal | trimmed mean vs simple average, so the variables differ | 0 (not claimed) |
| R9 | SOL up/down vs SOL strike or range | 4 dp vs 2 dp rounding, so the variables differ | 0 (not claimed) |
| R10 | incremental purchase against inventory | `evaluate(contracts, [leg], inventory)` | guaranteed iff min payoff > inventory cost + leg cost |

**Proof (R2, R4, R5, R6):** legs `V >= a` and `V < b` with a <= b. Any V satisfies V >= a, or V < a <= b, so at least one leg pays 1. If a > b, the set [b, a) on the rounding grid pays 0. A free (unpublished) reference can always land there, which is R6'.

## 3. Executable economics (EXECUTABLE-AT-SNAPSHOT, taker at displayed asks)

| group | cheapest cover (legs) | pre-fee | with fees | positive? |
|---|---|---|---|---|
| BTC daily 22:00Z (strike + range + 1d) | YES above-44000 + NO above-46000 | 1.00 | 1.0022 | no |
| SOL daily | NO above-57 + YES above-56 | 1.00 | 1.0043 | no |
| BTC hourly 18:00Z (208 markets) | 1h Up + Down | 1.01 | 1.0645 | no |
| ETH / SOL / XRP hourly | | 1.03 to 1.06 | 1.049 to 1.114 | no |
| all weekly (4 assets) | | 1.01 | 1.0132 | no |
| 5m / 15m up/down (all assets) | | 1.01 to 1.03 | 1.036 to 1.075 | no |
| one-touch (nested) | | 1.01 to 1.05 | 1.013 to 1.057 | no |
| BTC 15m + aligned 5m (R6), recorder, 8 windows | | min 1.03 | > 1.05 | no (0 of 5,183) |

**Book read spans:** 0.1 to 37 seconds per group. Groups read over more than 30 seconds would be labelled COUNTERFACTUAL. None was positive, so the label never mattered.

**Legging:** every guaranteed structure needs **all** legs filled. With one outstanding order (maker-first), the first fill leaves a directional residual until the cover completes. That is the existing L5 problem, not an arbitrage.

**Maker-at-bid variants:** these were not counted. They are COUNTERFACTUAL and carry legging risk.

**Rewards:** none counted, because none is verified for this account.

## 4. Statistical hedges: NOT guaranteed

| hedge | why it is not exact | downside |
|---|---|---|
| BTC vs ETH, SOL or XRP, opposite sides | independent indices | lose both legs |
| 15m or 1h vs a 5m whose reference is not yet published, or a 5m window ending earlier | free variable or different variable | lose both legs |
| hourly vs daily vs weekly (non-aligned T) | path-dependent joint outcome; no implication | lose both legs |
| one-touch vs terminal (R8); SOL up/down vs SOL strike (R9) | different method or rounding | lose both legs |

## 5. Verdict versus $480/day

PMUS prices every exact crypto relationship at or above $1 per guaranteed dollar at the touch. The 0.11 taker coefficient adds a further 0.2 to 7 cents. Observed executable guaranteed profit: **$0 per day**, in 4 scans plus 8 replayed windows.

Combo arbitrage across PMUS crypto families cannot contribute to $480/day on this evidence. Its only use is inside the inventory controller: `rank_actions` and `evaluate` let a maker-filled first leg be completed through **any** logically equivalent contract (for example an hourly strike, or the aligned 5m against a 15m). That widens completion liquidity, but it is not a new profit source.

**Limitation:** 4 scans over 27 minutes plus 2 hours of BTC up/down replay. That is too little to rule out rare transient dislocations. Running `python -m src.pmus_crypto_combo --out <file>` on a schedule would measure their frequency.

## 6. Code

- `src/pmus_crypto_combo.py`: parser, `enumerate_states`, fees, `Book`, `sweep`, `evaluate` (the controller entry point; takes inventory), `cheapest_unit_cover`, `scan_group` (dynamic depth and step sizing, `max_cost`), `rank_actions`, `scan_once`.
- Output rows list legs (slug, side, qty, fills, fee, cost), the payoff per state, the floor, `guaranteed_net`, `delta_guaranteed` and `exec_label`.
- Discovery reuses `src/polymarket_us_crypto_census.py`, which now passes `closed=false`.
- `tests/test_pmus_crypto_combo.py`: 10 tests.
- `aligned_updown_replay.py`
- Data files: `data/scan_summary_20261209.json`, `data/aligned_updown_btc_20261209.json`.

## 7. Sequential replay (owner #251 17:29Z): maker first leg, then maker or selective-taker completion

`sequential_replay.py` replays the recorder's BTC 5m and 15m books and prints chronologically. Data: `PMUS_LADDER_ROWS` and `PMUS_TRADE_ROWS`, 12:20Z to 16:30Z on 2026-12-09, with published references and settlements. That gives 51 5m windows and 17 15m windows. These are the only crypto contracts the recorder captures; hourly, daily and range books are not recorded, so cross-contract completion is limited to R6 (15m with the aligned last 5m).

**Policy (fixed and declared before the run; not tuned):**
- Open 20 s after window start, buying 5 contracts as a maker at the best bid of the cheaper side.
- Cancel the first leg 60 s before the end (120 s for 15m).
- Maker complement at min(best bid, 0.96 − p), requoted every 5 s.
- Selective taker only if p + ask + fee <= cap, executed on the next book after 1 s of latency.
- Cross-contract equivalents are allowed only after the 5m reference publishes (start + 5 s), and only when `evaluate` proves a floor of 1.

**Fills:** a maker fill requires a print strictly THROUGH our price after go-live, up to the printed size. The fee is 0.11, rounded up per level for takers; makers pay 0 and no rebate is counted. All held contracts are marked to settlement.

| variant (taker cap 0.98) | windows | first leg filled | completed | median time to complete | net P&L | 95% bootstrap CI, mean per window | matched | residual |
|---|---|---|---|---|---|---|---|---|
| A: BTC5m standalone, same market | 51 | 48 | 37 (77%) | 10 s | **−$12.70** | [−0.49, −0.02] | +$7.40 | −$20.10 |
| B: BTC15m, same market | 17 | 17 | 15 (88%) | 40 s | **−$0.39** | [−0.38, +0.22] | +$3.26 | −$3.65 |
| C: BTC15m, cross-contract (R6) | 17 | 17 | 15 (88%) | 40 s | **−$0.39** | [−0.38, +0.22] | +$3.26 | −$3.65 |
| D0: last 5m window, same market | 16 | 16 | 11 (69%) | 5 s | −$8.11 | [−1.08, −0.02] | +$2.24 | −$10.35 |
| D: last 5m window, cross (15m equivalent) | 16 | 16 | 11 (69%) | 5 s | −$8.11 | [−1.08, −0.02] | +$2.24 | −$10.35 |

**Taker variants:**
- With the taker off: A −$12.47, B −$0.45, C −$0.55 (1 cross completion), D −$8.17.
- With a taker cap of 0.99: identical to 0.98.
- The full grid is in `data/sequential_replay_20261209.json`.

**Findings:**
- Cross-contract completion was used at most once in 17 to 33 opportunities and never changed the outcome. The equivalent contract becomes available only in the last 5 minutes, which is after most completions already happened in the same market. When the same market fails to complete, the aligned contract's price is no better.
- Matched pairs are profitable by construction: about 4 cents or more per pair under the 0.96 cap. Unmatched first legs (the 12 to 23% that do not complete) lose more than all matched pairs earn. This is the same residual problem documented for the Friday campaign.
- **Capacity:** at 5 contracts per window and these completion rates, even a hypothetical break-even would be tens of cents per window. 288 5m windows per day at a +$0.15 mean would be about $43/day. The observed mean is negative.

**Verdict:** no sequential variant is profitable on this sample. Cross-contract completion adds nothing measurable. Nothing here supports progression. The sample is small (one afternoon, n = 17 to 51 windows), so the confidence intervals are wide. B/C straddle zero and are not distinguishable from break-even; A and D are significantly negative under this policy.

## 8. Audit of ee981d35 (owner #251 17:48Z)

| item | finding |
|---|---|
| completion denominator | **first legs filled** (windows with any first-leg fill), not windows and not contracts. Completed = the first-leg quantity fully matched. No window was partially matched (0 partials), so contract-weighted completion equals leg-weighted: A 184.5/239.5 contracts = 77.0%, B 75/85 = 88.2% |
| quantity-weighted residual | A: 55.0 residual contracts of 239.53 filled (23.0%). Residual P&L −$20.10 = −$0.365 per residual contract, which is the full first-leg price (mean 0.367). **All 11 unmatched first legs settled at 0**: legs that do not complete are exactly the ones the market moved against. B: 10 of 85 (11.8%), −$3.65, also all at 0 |
| CI method | nonparametric bootstrap of the per-window mean over windows (unfilled windows count as $0), 5,000 resamples, percentile 2.5/97.5, seed 7. Windows are treated as independent; adjacent BTC windows share a price path, so the true interval is likely wider |
| break-even residual reduction | **confirmed**: A 12.70 / 20.10 = **63.2%**, B 0.39 / 3.65 = **10.7%** (taker cap 0.98 run). With the taker off: A 62.0%, B 12.3%. Caveat: this assumes residual can be cut without losing matched P&L, but in this sample every residual was a full loss on a leg the market moved against. The cheapest lever is not opening those legs, and the replay has no signal that identifies them in advance |
| fill parity (live campaign, l5-btc5m-live, 12 windows 14:15Z to 15:10Z, 118 venue orders, all post-only maker) | trade-through rule as used in the replay: **0 false fills** among 59 cancelled orders. It catches 4/59, 49/59 and 54/59 real fills with 0 s, 2 s and 5 s clock slack; median lag 0.6 s behind the venue fill time. An at-price rule catches 57/59 (2 s) with 1 false fill. **The replay's fill rule is conservative with no false positives**; it can undercount and delay fills. Live orders were 0.01 to 0.17 contracts against 5 in the replay, so size parity is not shown |

**Effect on the verdict.** A rule that undercounts fills mostly delays completion. In A, a laxer rule cannot rescue legs the market moved through, because those had no print at a completing price before expiry. The sign of A and D0/D is not attributable to the fill rule. B/C remain inconclusive.

## 9. Multi-leg sequential and continuous multi-timeframe inventory

- **Data constraint.** The recorder captures no hourly, daily or range books (see RECORDER_COVERAGE_PLAN.md §0), and the public API serves no historical trades or prices. Sequential fill-based economics for these contracts **cannot be measured offline today**.
- **Snapshot** (`maker_cover_snapshot.py`, `data/maker_cover_snapshot_20261209.json`, 12 groups, ~18:00Z): cheapest guaranteed cover by exact leg count.
- **Taker covers:** always above $1. The cost rises with leg count: BTC hourly costs 1.05 for 2 legs, 1.10 for 3 and 1.18 for 6; daily and weekly cost 1.013 to 1.058. Every extra leg adds fee and spread.
- **Maker-at-bid covers ("$0.02 to $0.13" for BTC/ETH): artefacts.** The cheapest legs are 0.01 "bids" on near-certain outcomes. These are the mirror of resting 0.99 YES offers, for example NO above-60000 on the weekly. A maker bid of 0.01 on an outcome that is about 99% certain does not fill unless the market moves against it, and that move is exactly when the cover would be needed. These figures are **COUNTERFACTUAL and not evidence of opportunity**.

**UNTESTED:**
1. Sequential maker-first completion through nested strikes, ranges vs thresholds, 3+ leg range/threshold covers, and nested one-touch (R2 to R5, R7) on hourly/daily/weekly contracts. Needs recorded books and prints; see the coverage plan.
2. Continuous multi-timeframe inventory: 5m/15m positions netted against hourly and daily strike inventory at the same T. Same data gap.
3. Capital lockup cost of daily and weekly covers: 4 h and 52 h to settlement at the scan. Lockup is computable per unit cost, but it only matters once a cover is profitable, and none is.
4. Rewards on crypto markets: not verified for this account; none counted.
5. Void and cancellation handling: CPC.pdf is unreadable here (host refused by the network policy).
