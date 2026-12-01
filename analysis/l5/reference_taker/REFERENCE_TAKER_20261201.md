# Selective taker use by reference traders: RN1, Bonereaper, L5 (1 Dec 2026)

Research only. HISTORICAL observation of other traders on Polymarket international. Nothing here is our P&L, nothing was
deployed, and nothing here recommends enabling taker orders. Simulated numbers are marked SIMULATED.

**Question.** Do these traders use selective taker (aggressive) trades, and what do those trades observably do?
The earlier finding was that completing every pair immediately as a taker loses against maker-only. That finding did not test
selective taker use for building inventory.

**Short answer.**
- **All three take liquidity.** Only L5's 15-minute book is selective in the narrow sense. There the taker share is
  highest for OPEN (21%) and EXTEND (10%), and is about 5% in every other state.
- **RN1 uses taker fills at about the same rate in every inventory state** (7–15% of fills). These fills do not
  concentrate on favourites (48% priced above 0.5) or on momentum (41% bought with the recent move, 39% against it).
- **No trader's taker fills are mainly pair completion.** Exact completions are 0.2–2% of taker fills. Taker fills
  that reduce the residual are 30–45%. The rest add to inventory: open, extend, or add to the heavier side.
- **Immediate completion (SIMULATED) is worse for every trader.** Each trader's actual policy is patient: it pairs
  40–85% of first-leg shares later, through any fill type, and leaves the rest to settle. That policy beats the
  immediate-completion lower bound for all three traders. The only case where immediate completion would have been
  cheaper is the shares Bonereaper actually paired with a later taker fill.

## 1. Data, and how taker vs maker was determined

| Trader | Venue | Window | Fills used | Taker label: method | Settlement | Price data |
|---|---|---|---|---|---|---|
| RN1 `0x2005…75ea` | Polymarket international, sports | 23 Oct–21 Nov 2026 (30 d) | 264,977 fills (all BUY), 35,748 conditions, $61.6M; **26,574 taker** ($7.41M, 12.0%) | **Explicit.** data-api `/v2/trades?user=…` with its default `takerOnly=true` returns only fills where the wallet was taker. These were joined to the activity feed on (transaction hash, token id). Independent check from the prior study: `usdc_size − size×price` is zero on every maker row, and on taker rows it equals the fee. Fee coefficient from his taker rows: **0.050** (median, n = 26,890; fee = 0.05 × shares × p × (1−p)) | gamma `outcomePrices` (36,730 conditions), REDEEM rows for 18 | 1-minute public history (`clob /prices-history`, fidelity 1) for every token he bought as taker, in a **seeded random sample of 1,500 conditions** (1,456 after the filter; 4,851 taker fills; reference price found for 97%) |
| Bonereaper `0xeebd…ba30` | Polymarket international, BTC 5-minute up/down | 16 Nov 23:04 – 20 Nov 19:34 UTC | 60,493 fills (all BUY), 1,102 windows, $2.69M; **53,913 taker** ($2.32M, 86%) | **Explicit, same method.** `/v2/trades` `takerOnly=true` was fetched for this window on 1 Dec (57,250 rows; every taker row inside the activity range matched). Cross-check: 53,976 of the taker rows carry a fee of 0.07 × p(1−p). **546 rows labelled maker (0.9%) also carry that fee**: likely taker fills missing from the feed, so the taker count may be about 1% low | gamma `outcomePrices` (all windows) | Public 1-minute history is useless inside 5-minute windows. **Self-tape** instead: his own previous fill in the window, converted to the bought token's price. It mixes bid- and ask-side prints |
| L5 `l5zn1bwom8etsk` | Polymarket international, BTC/ETH 5- and 15-minute | 28–31 Aug 2026 only | 66,715 fills, 2,000 windows, $699k; **11,068 taker** ($195k) | **Explicit:** `maker_taker` column of `analysis/l5/l5_canonical_sequence.csv.gz`, built from a `takerOnly=true` walk. Spring fills (19 Mar–21 Apr, 5,269 fills) are `unknown` and are **excluded** | `settlement_outcome` column | Self-tape, as for Bonereaper. **Fees are not in the data** (`dollars` = price × quantity). Results are shown fee-free and with an ASSUMED 0.07 × p(1−p) |

**Completeness filters.**
- RN1: kept conditions whose gamma game start is on or after 23 Oct 12:00, the same 36-hour rule as `rn1_30d.py`, so
  every inventory path starts from zero. This keeps 96.5% of fills.
- Bonereaper: kept BTC 5-minute windows that lie entirely inside the activity file.

**Venue.** All three trade on Polymarket international. None of them trades Polymarket US.

## 2. Definitions

- **Inventory function.** OBSERVED, per BUY of token X, from the shares held before the fill (qx, qo). Balance
  tolerance is 1 share.

| Label | Condition |
|---|---|
| OPEN | qx = qo = 0 |
| EXTEND | qo = 0 < qx |
| ADD_HEAVY | both sides held, and qx ≥ qo: adds to or creates an imbalance |
| REDUCE | buys the light side and stays light |
| COMPLETE | ends balanced within 1 share |
| OVERSHOOT | buys the light side past balance, flipping the imbalance |
| Exit/flatten | none: no SELL, MERGE or SPLIT rows in any of the three windows |

- **Favoured now.** The bought token's reference price before the fill is above 0.5. When no reference exists, the
  fill price is used.
- **Favoured final.** The bought token won.
- **Momentum.** The reference price change of the bought token over the lookback (RN1 5 minutes; Bonereaper and L5
  30 s). A change of +1c or more is WITH, −1c or less is AGAINST. The price change is OBSERVED. Calling it momentum
  "following" is **INFERRED intent**.
- **Lots.** First-leg shares are paired FIFO with later opposite buys of any fill type. Lots never paired settle.

## 3. RN1 (sports, 30 days)

**Selectivity: weak.** This is the taker share of fills within each function, by count and by dollars:

| | OPEN | EXTEND | ADD_HEAVY | REDUCE | COMPLETE | OVERSHOOT |
|---|---|---|---|---|---|---|
| taker share of fills | 11.9% | 7.5% | 10.7% | 9.6% | 7.3% | 15.4% |
| taker share of $ | 13.3% | 12.3% | 12.9% | 9.1% | 0.5% | 14.2% |

**Taker fills by function.** All 26,574 taker fills. P&L is settled and after his actual fee, before rebates.

| Function (OBSERVED) | n | share of n / $ | priced > 0.5 | won | paid vs 1-min price | settled c/share [95% CI per $] |
|---|---|---|---|---|---|---|
| OPEN | 4,238 | 15.9% / 13.6% | 47.8% | 50.2% | +0.72c | +1.62c [−3.0%, +9.6%] |
| EXTEND (same-side add) | 4,318 | 16.2% / 19.3% | 50.7% | 52.6% | +0.70c | +0.17c [−8.9%, +11.1%] |
| ADD_HEAVY | 8,427 | 31.7% / 34.9% | 48.1% | 51.5% | +1.79c | −0.15c [−8.1%, +8.5%] |
| REDUCE residual | 7,636 | 28.7% / 18.4% | 48.0% | 49.8% | +1.82c | +0.02c [−7.7%, +6.7%] |
| COMPLETE pair | 52 | 0.2% / 0.0% | 38.5% | 46.2% | — | n too small |
| OVERSHOOT | 1,903 | 7.2% / 13.8% | 47.3% | 50.9% | +1.28c | −1.15c [−10.3%, +4.7%] |
| Exit / flatten | 0 | — | — | — | — | — |

- **Residual effect (OBSERVED).**
  - Taker fills: 68.3% increase the residual, 31.7% reduce it.
  - Maker fills: 68.0% increase, 32.0% reduce. That is the same mix.
- **Favoured (OBSERVED).**
  - Taker fills: 48.4% priced above 0.5, 50.9% won.
  - Maker fills: 44.1% priced above 0.5, 47.1% won.
- **Momentum (OBSERVED move; intent INFERRED).** From the price sample of 4,851 taker fills:

  | Bought | Share of taker fills | Settled |
  |---|---|---|
  | With the 5-minute move | 41.3% | +2.66c/share |
  | Against the move | 38.5% | +0.27c/share |
  | Flat | 14.7% | +3.0c/share |

  - Markout of taker fills: +0.5 to +1.1c at 1 minute; +0.4 to +2.9c at 10 minutes; at 1 hour the sign flips by bucket.
  - **No evidence of systematic momentum-following.**
- **Totals.**
  - Taker settled P&L: **+$5,958 on $7.41M** (+0.08%), after **$135,662 of taker fees**.
  - Taker rebates (+$71k, about 50% of fees) are credited in bulk and are not included here.
- **By category.**
  - NBA has 14,293 taker fills ($2.19M), settled +1.41% of dollars, with a function mix of
    16 / 14 / 31 / 30 / 0 / 9% (OPEN / EXTEND / ADD_HEAVY / REDUCE / COMPLETE / OVERSHOOT).
  - CS2 +10.4%; WTA −15.7%. These are single-category cells; most intervals include zero.
- **Timing.** 97.8% of taker fills are in-game.
- **Market type.** Moneyline 9,454, totals 8,007, spreads 6,769.

## 4. Bonereaper (BTC 5-minute, 17–20 Nov)

Bonereaper is a taker trader, not a selective one: the taker share is 82–98% in every function. The roughly 14% of
fills he makes as maker are almost all ADD_HEAVY on late favourites: 96.7% are priced above 0.5 and 96.6% won.

| Function (OBSERVED) | n | share of n / $ | taker share in function | priced > 0.5 | won | paid vs own last print | settled c/share after fee [95% CI per $] |
|---|---|---|---|---|---|---|---|
| OPEN | 1,081 | 2.0% / 0.9% | 98% | 36.2% | 49.7% | — | −1.17c [−9.8%, +4.5%] |
| EXTEND | 3,266 | 6.1% / 3.6% | 97% | 36.7% | 50.4% | +1.51c | −4.47c [−17.3%, +0.5%] |
| ADD_HEAVY | 25,596 | 47.5% / 64.5% | 82% | 58.0% | 59.0% | +1.35c | 0.00c [−2.7%, +2.2%] |
| REDUCE | 21,287 | 39.5% / 23.7% | 96% | 42.2% | 48.6% | +1.40c | −0.98c [−6.3%, +3.1%] |
| COMPLETE | 130 | 0.2% / 0.1% | 98% | 43.8% | 49.2% | +1.45c | −3.29c |
| OVERSHOOT | 2,553 | 4.7% / 7.2% | 96% | 50.5% | 54.4% | +0.80c | −0.05c [−1.7%, +1.4%] |

- **Residual effect (OBSERVED).** Taker fills: 58.1% increase the residual, 41.9% reduce it.
- **Momentum (self-tape, 30 s).** 42.5% of taker fills buy with the move and 37.8% against it.
  - WITH: markout +0.47c at 10 s, −0.28c at 60 s; settled −0.33c/share.
  - AGAINST: +1.15c at 10 s, +1.20c at 60 s; settled −0.85c/share.
- **Totals.** Taker settled P&L **−$18,016 on $2.32M** (−0.78%), after **$39,214 of fees**. His rebates (40% of fees,
  platform series) are not attributed per fill.

## 5. L5 (BTC/ETH, 28–31 Aug; labels exist only here)

L5 runs two books. The 5-minute windows are 99.9% taker (8,286 of 8,294 fills). The 15-minute windows are 95% maker,
and the taker fills there are selective:

| L5 15-minute only (2,782 taker / 58,421 fills) | OPEN | EXTEND | ADD_HEAVY | REDUCE | COMPLETE | OVERSHOOT |
|---|---|---|---|---|---|---|
| taker share of fills in this function | **21.3%** | **10.3%** | 4.5% | 4.5% | 6.0% | 5.8% |
| taker fills: n | 73 | 108 | 1,288 | 1,185 | 14 | 114 |
| taker fills priced > 0.5 (maker fills in the same function) | 78% (52%) | 83% (63%) | 55% (40%) | 62% (37%) | 79% | 64% |
| taker fills that won | 67% | 64% | 52% | 62% | 50% | 59% |
| settled c/share, fee-free | +0.9 | −3.6 | +0.9 | **+4.2 [CI +1.2%, +13.0% per $]** | −10.0 | −2.3 |

- **Favoured now.** In the 15-minute book, 60.2% of taker fills buy the side priced above 0.5, against 39.4% of maker
  fills. Taker fills won 57.2%; maker fills won 41.8%.
- **Momentum (OBSERVED, self-tape 30 s).** Taker fills: 33.6% WITH, 40.7% AGAINST. Maker fills: 31.8% / 49.2%.
  - Taker WITH fills settled +3.7c/share; AGAINST fills +1.6c/share (fee-free).
- **Residual effect (OBSERVED).**
  - 15-minute book: taker 54.8% increase / 45.2% reduce; maker 53.1% / 46.9%.
  - 5-minute book: 69.9% / 29.9%.
- **Taker settled P&L.**
  - All L5 taker fills, fee-free: **+$4,496 on $195k (+2.3%)**.
  - With the ASSUMED 0.07 fee: +$709 (+0.36%).
  - 15-minute taker fills only: +$1,421 on $41k fee-free.
- **INFERRED.** In the 15-minute maker book, L5 takes selectively to start and extend positions on the side currently
  favoured. It also takes to reduce the residual when it is holding the favoured side's complement (REDUCE: 62% priced
  above 0.5). These fills are small: $41k of $545k.

## 6. Function shares across traders (taker fills; OBSERVED unless marked)

| Function | RN1 | Bonereaper | L5 all | L5 15m | L5 5m |
|---|---|---|---|---|---|
| Opening | 15.9% | 2.0% | 15.6% | 2.6% | 20.0% |
| Same-side extend (one-sided) | 16.2% | 6.1% | 16.3% | 3.9% | 20.5% |
| Add to heavier side | 31.7% | 47.5% | 30.0% | 46.3% | 24.5% |
| Residual reduction, partial | 28.7% | 39.5% | 28.0% | 42.6% | 23.1% |
| Pair completion, exact | 0.2% | 0.2% | 2.0% | 0.5% | 2.4% |
| Overshoot (completes, then flips) | 7.2% | 4.7% | 8.1% | 4.1% | 9.5% |
| Exit / flatten | 0 | 0 | 0 | 0 | 0 |
| Favoured-side buys, price > 0.5 at the time | 48.4% | 49.6% | 58.3% | 60.2% | 57.6% |
| Favoured-side buys, eventual winner | 50.9% | 53.9% | 54.5% | 57.2% | 53.6% |
| Momentum WITH / AGAINST, OBSERVED move, intent INFERRED | 41 / 39% (sample) | 43 / 38% | 17 / 19% (61% unknown) | 34 / 41% | 12 / 12% (75% unknown) |

"Favoured-side accumulation" overlaps with the inventory functions above; it is not a separate category.

## 7. Selective/patient vs immediate taker completion (SIMULATED)

**Method.** Every first-leg lot is compared under two policies:
- **ACTUAL.** The trader's own later fills pair the lot FIFO; any unpaired part settles. These are observed fills and
  outcomes.
- **SIMULATED IMMEDIATE.** The lot is paired the instant it is created, by a taker buy of the opposite token at
  `1 − p + spread`, plus the venue taker fee on that buy.

On Polymarket the opposite ask equals 1 − best bid(X), and best bid(X) ≤ p when the first leg fills, so the opposite ask is at least 1 − p. **Spread 0 is therefore a lower bound on the immediate cost**.
Fees:
- RN1: 0.05 × p(1−p).
- Bonereaper: 0.07 × p(1−p).
- L5: 0 (lower bound) and an ASSUMED 0.07.

Rebates are excluded throughout.

| Trader (lots with known winner) | Policy | Pair rate | Residual share | Avg pair cost | Settled P&L | c per first-leg share |
|---|---|---|---|---|---|---|
| RN1, 184,782 lots, 91.9M shares | ACTUAL | 40.5% | 59.5% (residual won 45.4%) | 0.983 | **+$486k** | **+0.53c** |
| | SIM immediate, spread 0 / 1c | 100% | 0 | 1.010 / 1.020 | −$935k / −$1.83M | −1.02c / −1.99c |
| RN1, taker first legs only, 11.7M shares | ACTUAL | 42.7% | 57.3% | 0.988 | +$134k | +1.14c |
| | SIM immediate, spread 0 | 100% | 0 | 1.018 | −$213k | −1.82c |
| Bonereaper, 38,209 lots, 2.80M shares | ACTUAL | 44.6% | 55.4% (residual won 91.8%) | 1.062 | **−$12.9k** | **−0.46c** |
| | SIM immediate, spread 0 / 1c | 100% | 0 | 1.018 / 1.028 | −$49.7k / −$78.5k | −1.77c / −2.80c |
| L5 Aug, 38,385 lots, 837k shares, fee-free | ACTUAL | 74.1% | 25.9% (residual won 35.3%) | 0.991 | **+$2,336** | **+0.28c** |
| | SIM immediate, spread 0 / 1c | 100% | 0 | 1.000 / 1.010 | $0 / −$8,351 | 0 / −1.00c |
| L5 Aug, ASSUMED 0.07 fee | ACTUAL | 74.1% | 25.9% | 0.995 | −$1,451 | −0.17c |
| | SIM immediate, spread 0 | 100% | 0 | 1.014 | −$12,038 | −1.44c |

**Pairs that the trader did complete later by taking.** This compares the actual pair cost with the immediate lower
bound on the same shares, at spread 0.

| Trader | Actual pair cost | Immediate bound | Mean wait |
|---|---|---|---|
| RN1, 3.67M shares | **0.991** | 1.015 | 33 min |
| L5, 125k shares, fee-free | **0.993** | 1.000 | 71 s |
| L5, ASSUMED fee | 1.012 | 1.022 | 71 s |
| Bonereaper, 1.21M shares | 1.054 | **1.029** | 54 s |

Bonereaper is the one case where waiting and then taking was **worse** than immediate completion would have been.
He pays above 1 for pairs, and his business is the taker rebate (prior finding).

**Reading (INFERRED).**
- RN1 and L5 gain from waiting, not from taking: the later completion, maker or taker, is cheaper than the opposite ask
  at first-leg time.
- Immediate completion converts every first leg into a guaranteed loss of the fee plus the spread.
- The actual policies keep 26–60% of first-leg shares unpaired.
  - Those residuals settle near fair for RN1 (won 45.4%).
  - For L5's 15-minute maker lots they are adverse: only 12.2% of unpaired maker-lot shares won.
  - Bonereaper's residuals are favourites at high prices: 91.8% won, priced in.

## 8. Comparability with our PMUS scope (NBA / NHL / CFB / CBB)

- **RN1 is the only comparable reference.**
  - It trades sports, in-game, on moneyline, totals and spreads. 14,891 of its 26,574 taker fills are NBA / CFB / NHL / CBB
    (NBA 14,293; CFB 543; NHL and CBB about 55 together).
  - Differences: international venue, 0.05 fee coefficient, about 50% taker rebate, fills a median $30 and conditions a
    median $198. Our venue's coefficient is higher, we earn no rebate at our tier, and we trade 1–2 contracts.
- **Bonereaper and L5 trade crypto 5- and 15-minute windows.** Their opposite side arrives within about 1 minute, while
  ours takes minutes to hours. Their taker patterns are not directly transferable to sports.

## 9. Caveats

1. **Taker labels depend on data-api `takerOnly`.**
   - It matched every in-range row for Bonereaper.
   - 546 Bonereaper "maker" rows carry a taker fee, so taker labels may be undercounted by about 1%.
   - RN1's labels were fee-verified in the prior study.
   - L5 has labels for 28–31 Aug only, not for spring.
2. **Fills only.** There are no orders, cancels, book or queue data. "Paid vs reference" uses a 1-minute history price
   (RN1) or the trader's own last print (Bonereaper, L5). Neither is the true best bid/offer. The self-tape mixes bid-
   and ask-side prints and has bounce.
3. **Momentum coverage is partial.** RN1 momentum and markout come from the 1,500-condition random sample only.
   Self-tape momentum is unknown for 15–75% of fills.
4. **Settled P&L per function is noisy.** Almost every 95% interval, bootstrapped by market, includes zero. The only
   exceptions are L5 REDUCE taker fills, 15-minute and 5-minute, fee-free, and L5 5-minute OVERSHOOT.
5. **Rebates and rewards are excluded everywhere.** They are credited in bulk and cannot be attributed to fills.
6. **The immediate-completion simulation is a bound, not a fill model.** It assumes the opposite ask is available at
   1 − p in full size. Real cost is higher, which makes the simulated result look better than reality.
7. **L5 fees are unknown.** The fee-free and 0.07-assumed rows bracket the plausible range.
8. **Function labels use a 1-share balance tolerance.** With RN1's sizes, exact COMPLETE is rare. REDUCE plus
   OVERSHOOT is the broader "moves toward pairing" class.
9. **Windows.** 30 days (RN1), about 4 days (Bonereaper) and 4 days (L5), in different months and under different fee
   schedules.

## 10. Files and re-run

All files are in `analysis/l5/reference_taker/`.

| File | What it does |
|---|---|
| `reference_taker.py` | All tables. `python3 reference_taker.py <data_dir> analysis/l5/l5_canonical_sequence.csv.gz out.json` |
| `fetch_taker_window.py` | Bonereaper takerOnly pull: wallet, 2026-11-17T00:00Z to 2026-11-20T23:59:59Z |
| `fetch_hist_sample.py` | RN1 1-minute history sample: 1,500 conditions, seed 20261201 |
| `reference_taker_result_20261201.json` | Every number above |

`data_dir` inputs that are not committed (disk; all are public data):
- `rn1_activity_*` and `rn1_taker_trades_*`: from `origin/claude/runner-executor-verification-utzgrh:analysis/l5/sports_wallets/`.
- `br_activity_20261117_20261120.jsonl.gz`: from the same branch, under `analysis/l5/bonereaper_recent/`.
- `rn1_gamma.json` and `br_gamma.json`: built with `sports_wallets/fetch_gamma_markets.py`.
- `br_taker_20261117_20261120.jsonl.gz`: built with `fetch_taker_window.py`.
- `rn1_hist/`: built with `fetch_hist_sample.py`.
