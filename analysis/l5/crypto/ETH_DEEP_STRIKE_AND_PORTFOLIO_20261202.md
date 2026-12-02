# ETH above-day deep strikes, and sports / crypto / combined reward economics (2 Dec 2026)

Read-only research. No orders, credentials, deploys, Railway changes, PRs or subscriptions. No source file was changed. The sports engine and the BTC5m service were not touched. Public reads only, at ≤ 1 request per 1.1 s.

| Label | Meaning |
|---|---|
| **MODELED** | arithmetic on public books and the public index. Not money. |
| **CALIBRATED** | a MODELED reward × the one calibration factor below. Still not money. |
| **Realized** | nothing in this document. |

**The one calibration path used everywhere in this document**:
- event-split estimator (`REWARD_SCORING_VALIDATION_20261202.md` §4) × venue/estimate factor **1/2.6** (the backtest's median overstatement under the event split);
- applied **once**, to every modeled reward, sports and crypto alike;
- for the Monte Carlo the factor is lognormal: mean 1/2.6, log-sd 0.48 dex (the backtest MAE).

The grouping agent's per-programme calibration ($6.17/day mid) is a different path. It is quoted in §6 as a cross-check only and is never added to these figures.

Data and scripts: `analysis/l5/crypto/eth_deep_strike_20261202/` (see §8).

## 0. Answer in brief

1. **ETH verdict: not an opportunity under existing limits. Do not build for it now.**
   - **The lane cannot quote these markets.** Our crypto lane cannot quote ETH above-day strikes at all: the slug scope, the 0.05–0.95 price band and the 2-contract clip each block it (§1). Crypto-only as coded is therefore exactly $0, with no risk.
   - **Hypothetically enabled at the existing caps** (≤ 2 contracts, ≤ $1 one-sided, 3 markets): **$0.003–0.013 per strike-day** CALIBRATED, and about **$0.02/day** for the best three strikes. Expected inventory cost is the same size (≤ $0.03 per strike-day), so the net is about $0 ± $0.03/day.
   - **At $1 per leg** (the basis of the uncalibrated $0.25/$0.21/$0.15): $0.08–0.10 per strike-day CALIBRATED, and only while third-party walls make the book qualify. This size is not admissible under the lane's contract caps.
     - The $1 NO "lottery" leg (100 contracts at 0.01) loses about $1 whenever it is filled, and fills do happen: a 101-contract lottery bid on strike 1860 was filled in full at 17:24Z.
     - Net: about **−$0.8/day** for three strikes (mean; p05 −1.2, p95 −0.45).
2. **Qualification depends on other people's walls, and they come and go.**
   - 15:05–16:38Z: 1520 and 1560 qualified 85% of the time, with a 1,000–2,000-lot YES offer at 0.99 and a 5,000–8,000-lot YES bid wall.
   - **17:01–17:31Z: every strike from 1420 to 1600 and from 1720 to 1940 had one side empty, or a side short of the 500 target. They qualified 0% of the time, with or without us.** Only 1620–1700 (the near-money strikes) and 1780 qualified.
   - At the touch we sit behind queues of 80–8,000 contracts. Touch changes on deep strikes: 0–3 per hour; near the money: 20–117 per hour.
3. **Settlement.**
   - The deep ITM YES bids at 0.95–0.99 are roughly fair to slightly cheap against the empirical ETH distribution (EV per filled contract −0.016 to +0.035).
   - The 0.01 lottery leg is about −0.01 per filled contract, i.e. a total loss.
   - The tail is real. The 25 h same-window move had a worst of −9.95% in 57 days, and ETH–BTC daily correlation is 0.94. One −10% day takes out every ITM YES leg at once: −$2.93 for three strikes at the existing caps; −$20.5 for three strikes at the Stage A packet's $7 cap.
4. **Period and floor.**
   - `daily_event` accrues midnight to midnight **Eastern**, so a period ends at **05:00Z**. Its rows pool into the **next UTC day's** account group (published, never PAID-verified for crypto).
   - Crypto pennies cannot lift a day over $1 by themselves. P(UTC-day ≥ $1) from crypto alone is 0.000 at the existing caps and 0.002–0.013 at $1/leg.
5. **Portfolio (§6).** **No configuration has positive expected value under existing limits.**
   - Sports-only, 8 live TT/ITF matches per day: **−$5.7/day** (p05 −7.8, p95 −3.4). P(day ≥ $1) is 0.52 (independent calibration error) or 0.34 (one factor per day).
   - Adding crypto changes the expected value by under $0.05/day at the existing caps, and by −$0.6/day at $1/leg.
   - The best case is the low-cost sensitivity: −$1.3/day, P(net > 0) 0.09.
   - The $3 campaign stop is the binding outcome: at these rates it would trip on day 1 in most paths.

## 1. What our existing crypto infrastructure does with these markets (code read)

The crypto lane is `src/pmus_crypto_rewards.py`, a pure controller called from the sports engine (`src/pmus_sports_two_sided.py`, not modified). Around it:
- `src/pmus_crypto_feed.py` is its background public reader. It reads books, specs and programmes, and the venue's own index copy `/v1/asset-prices/history`.
- `src/pmus_crypto_reward_economics.py` is the fail-closed reward evaluator.

**The lane cannot quote the ETH above-day strikes. Three blocks apply, each independent of the others:**

| Block | Code (defaults) | Effect on `cpceth-eth-above-day-*` |
|---|---|---|
| Market scope | `ASSET_PREFIX` = `c*-*-updown-1d-` only (ETH/SOL/XRP); `series_of()` returns None otherwise | an above-day slug is never a lane market |
| Price band | `PX_MIN/PX_MAX` 0.05–0.95; `RA_PX_MIN/RA_PX_MAX` 0.05–0.95 (the 29 Nov Stage A packet asked for 0.30–0.70) | the touch legs are 0.95–0.99 (YES on ITM strikes) and 0.01–0.05 (NO / the lottery leg). Both lie outside the band |
| Contract caps | `RA_CLIP` 2 contracts, `RA_MAX_UNPAIRED_QTY` 4. Without `PMUS_CRYPTO_PER_MARKET_UNPAIRED_USD`, the final gate holds a crypto order to the **sports** one-sided cap ($1) | the $1 NO lottery leg (50–100 contracts), which earns most of the modeled reward, is capped at 2 contracts |

Further gates, all default off or fail closed:
- `ECON_GATE`: no credit without a verified pool allocation or a named probe hypothesis;
- `RA_FILL_COST_USD` unset: nothing opens;
- the account submission lock;
- `LOSS_STOP_USD` $30, `TOTAL_USD` $300 (hard), `PER_MARKET_USD` $100, `MAX_MARKETS` 3, `PAIR_CAP` 0.99.

Under the code defaults, then:
- **crypto-only means $0 reward and $0 risk on these markets**;
- quoting them would need a scope change, a band change and a contract-cap change.

None of that is a small flag-off measurement change, so **no code was written**. Everything below was measured offline from public data.

## 2. Actual qualification (programme `crypto_alt_above_day_20261110`)

Programme parameters:
- pool $175/day, target 500, DF 0.4, maxSpread 0.05, tick 0.01;
- 27 strikes in the ETH 2 Dec event (1420–1940, step 20), so the event split is $6.48/day per strike at 100% share;
- fix: average of ETHUSD_RTI over 21:59–22:00Z (17:00 ET); market `endDate` 22:30Z; trading opened 1 Dec 21:05Z.

**Method.**
- Our YES bid joins the best bid, and our NO bid joins the best offer (as 1 − ask).
- Scoring uses the corrected venue rule (`src/pmus_sports_rewards.ladder_side_score` and `max_spread_check`): the size-adjusted price is the level where the walk reaches 500, and Max Spread is measured from the midpoint of the two size-adjusted prices.
- A snapshot with an empty side counts as 0.
- Sizes per leg:
  - **existing**: min(2 contracts, $1);
  - **packet**: min(10, $7). These are the 29 Nov Stage A values; they were requested, never code defaults.
  - **$1/leg**: the scoring-validation basis. It is not admissible under the lane's contract caps.

Columns:
- "empty": the share of snapshots with one side empty.
- "Book Q": the share of seconds the book qualifies (both sides reach 500, Max Spread passes) without us.
- "Queue": contracts ahead of us at the best YES bid / best YES offer, median.
- "Touch chg/h": changes of the best bid or best offer per hour.
- "Traded/h": contracts traded per hour in the window.
- The last three columns are CALIBRATED $/day: the event split, the share held all day, × 1/2.6.

| Window | Strike | Empty | Book Q | Queue (bid / offer) | Touch chg/h | Traded/h | existing (≤2 c, ≤$1) | packet (≤10 c, ≤$7) | $1/leg |
|---|---|---|---|---|---|---|---|---|---|
| 15:05–16:38Z | 1520 | 12% | 0.85 | 0.25 / 1,017 | 1.3 | 0.00 | 0.0028 | 0.015 | 0.097 |
| 15:05–16:38Z | 1560 | 11% | 0.85 | 8,000 / 1 | 3.3 | 1.75 | 0.0050 | 0.025 | 0.082 |
| 15:05–16:38Z | 1660 | 0% | 0.84 | 110 / 100 | 68 | 0.03 | 0.0084 | 0.037 | 0.010 |
| 15:05–16:38Z | 1680 | 40% | 0.57 | 5,000 / 5,000 | 71 | 0.00 | 0.0005 | 0.003 | 0.001 |
| 15:05–16:38Z | 1700 | 0% | 0.98 | 40 / 100 | 34 | 0.38 | 0.0127 | 0.063 | 0.058 |
| 17:01–17:31Z | 1420–1600 (10 strikes) | 1500, 1540: 0%; others 100% | **0.00** | 1500: 80 / 84 (offer short of 500) | 0–16 | 0 | 0 | 0 | 0 |
| 17:01–17:31Z | 1620 | 2% | 0.98 | 153 / 77 | 21 | 0.00 | 0.0027 | 0.016 | 0.030 |
| 17:01–17:31Z | 1640 | 22% | 0.76 | 5,000 / 98 | 90 | 0.00 | 0.0011 | 0.006 | 0.005 |
| 17:01–17:31Z | 1660 | 0% | 0.97 | 100 / 100 | 94 | 0.12 | 0.0095 | 0.045 | 0.013 |
| 17:01–17:31Z | 1680 | 21% | 0.78 | 5,000 / 5,000 | 94 | 0.00 | 0.0007 | 0.004 | 0.002 |
| 17:01–17:31Z | 1700 (now near the money) | 0% | 1.00 | 84 / 59 | 41 | 1.31 | 0.0053 | 0.030 | 0.029 |
| 17:01–17:31Z | 1780 | 0% | 1.00 | 6,018 / 2,080 | 0 | 0.00 | 0.0010 | 0.006 | 0.021 |
| 17:01–17:31Z | 1720–1940, except 1780 | mostly 100% | **0.00** | — | 0–4 | 1860: 207 (one fill) | 0 | 0 | 0 |

**What the table says**

- **Does our quote qualify?**
  - Only when the book already qualifies. Our size never completes a side: 2 or 10 contracts against a 500 target.
  - When the book qualifies, we qualify in the same seconds: our "pays" fraction equals Book Q in every row.
  - When a side is missing, as for 1420–1600 and 1720–1940 at 17:01–17:31Z (about 5 h before the fix), the book pays nobody. Joining is then worth $0.
  - A side we supply alone qualifies only at ≥ 500 contracts, which is $5 at 0.01. That is outside every cap.
- **Our share.** At the touch, our score is q / (q + competing score on that side).
  - On the YES-bid side we sit behind 5,000–8,000-lot walls. Our share is ≤ 0.04% at 2 contracts and 0.02% at $1 (one contract).
  - Nearly all of the $1/leg figure comes from the NO leg: 50–100 contracts against a 1,000–2,000-lot YES offer, a share of about 5–9%.
- **Queue position.** We would sit behind 80–8,000 contracts on deep strikes. The thin touches (0.25, 1 or 8 contracts) are single small orders sitting above the walls.
  - Lifetime volume per strike is 20–1,500 contracts, over about 20 h. 1520: 46 contracts. 1560: 79.
  - A touch-joining order behind a wall almost never fills by trade-through. It fills when a taker sweeps the thin level ahead of it, as the 1860 lottery bid was swept.
- **How often the best price moves.** Deep strikes: 0–3 times per hour. The near-money strikes 1640–1700: 20–117 per hour.
- **Max Spread.** Never the binding test on deep strikes when both walls are present: the size-adjusted gap is 0.02–0.04, within 2 × 0.05. The binding test is **Target Size on the thin side**.

## 3. When the `daily_event` period ends, and the account × UTC-day $1 floor

- **Programme period.** `period: daily_event`, no `end` field.
  - The venue docs say "a per-day pool on an event ... midnight to midnight Eastern Time". The earnings API says "Each daily entry represents rewards earned from midnight-to-midnight ET" (PUBLISHED; see `analysis/l5/crypto_hourly/CRYPTO_AUTH_PACKET_SEQUENTIAL_20261129.md` §2).
  - So an ETH daily period **ends at 05:00Z** (EST), which falls on the **next UTC calendar day**.
- **The event's market straddles two Eastern dates.** The 2 Dec ETH event trades from 1 Dec 21:05Z to the 2 Dec 22:00Z fix.
  - About 8 h of it (21:05Z–05:00Z) fall in the Eastern period of 1 Dec, which ends 05:00Z 2 Dec: **UTC day 2 Dec**.
  - About 17 h (05:00Z–22:00Z) fall in the Eastern period of 2 Dec, which ends 05:00Z 3 Dec: **UTC day 3 Dec**.
  - If the venue instead ends an event's daily period at market close (22:00/22:30Z), all of it is UTC day 2 Dec.
  - **Not verified:** no crypto reward row has ever been PAID or SKIPPED for us.
- **Interaction with the $1 floor** (account × UTC day of period end, all programmes pooled, no carry-over):
  - A crypto period ending 05:00Z joins the same UTC-day group as sports live periods that settle that UTC day. That includes the US-evening games ending 00:00–05:00Z, which sit in the *previous* Eastern date.
  - This only matters if crypto adds material dollars, and it does not: ≤ $0.02/day at the existing caps, about $0.16/day at $1/leg. Crypto alone never reaches $1 (P = 0.000 at the existing caps; 0.002–0.013 at $1/leg).
- **Allocator.** `src/pmus_reward_adjusted.period_end_ts` already ends a daily period at the next Eastern midnight, consistent with the above. No change is needed.

## 4. Settlement and inventory risk

**Data.**
- The venue's public index copy (`/v1/asset-prices/history`, the source `src/pmus_crypto_feed.py` uses): ETH hourly closes from 5 Oct to 2 Dec (1,393 h), plus ETH and BTC daily closes.
- Hourly σ 0.64% (60% annualised). Excess kurtosis 17, so tails are fat.
- Spot at 17:31Z: 1,664.8. The fix is 4.5 h away.

**Probability that the fix crosses a given distance.** `eth_tail.json`; empirical overlapping returns, with Student-t(4) in brackets.

| Move to fix | 5 h | 12 h | 25 h (whole window) |
|---|---|---|---|
| −9% (1520 now) | 0.000 (0.0004) | 0.000 (0.002) | 0.006 (0.007) |
| −6.6% (1560 now) | 0.002 (0.001) | 0.015 (0.006) | 0.034 (0.020) |
| −4% (1600 now) | 0.017 (0.008) | 0.054 (0.030) | 0.132 (0.072) |
| +4% | 0.009 (0.009) | 0.020 (0.033) | 0.034 (0.079) |
| +6.6% | 0.000 (0.002) | 0.004 (0.008) | 0.003 (0.024) |

- The same-window analogue (21:00Z D−1 to 22:00Z D, 57 days) has worst moves of **−9.95%, −8.1% and −7.1%**.
- The worst daily ETH move was −8.6%. BTC fell −6.2% the same day.

**EV per filled contract** (P(win) − price). Columns are "now" (4.5 h to fix) / "whole day" (averaged over 1–25 h at the current distance), empirical.

| Strike | Distance | YES bid: price, EV now / day | NO bid: price, EV now / day | Lifetime traded |
|---|---|---|---|---|
| 1520 | −8.7% | 0.99: +0.010 / +0.008 | — (no offer) | 46 |
| 1560 | −6.3% | 0.99: +0.008 / −0.009 | — | 79 |
| 1600 | −3.9% | 0.95: +0.035 / −0.016 | — | 30 |
| 1620 | −2.7% | 0.95: +0.015 / −0.069 | 0.03: +0.005 / +0.089 | 60 |
| 1700 | +2.1% | 0.03: +0.007 / +0.045 | 0.95: +0.013 / −0.025 | 86 |
| 1780 | +6.9% | 0.01: −0.010 / −0.008 | 0.98: +0.020 / +0.018 | 23 |
| 1860 | +11.7% | (0.01 bid filled ×101 at 17:24Z) | 0.98: +0.020 / +0.020 | 104 |

**How to read it**

- **The YES leg on deep ITM strikes is not the cost.** At 0.95–0.99 it is fairly priced to slightly cheap (sellers pay 1–5c for immediacy).
  - Its risk is a **tail of −0.95 to −0.99 per contract**, with probability 0.6–3.4% over a whole window for −9% to −6.6% strikes.
  - An informed seller would fill us *during* a drop, so the EV conditional on a fill is worse than the unconditional column. That cannot be measured from 1–2 fills a day.
  - Who sells YES at 0.97? A holder exiting, or someone hedging a drop. Volume on 1520/1560 was 0–1.75 contracts per hour.
- **The NO "lottery" leg at 0.01 is the cost.** P(win) is ≈ 0.000–0.006, so each filled contract loses ≈ its whole 0.01.
  - Who sells NO at 0.01 (buys YES at 0.99)? Anyone locking in about 1% over a few hours, and that is a near-riskless trade for them.
  - **Observed:** the 101-contract YES bid at 0.01 on 1860 (+11.7%, the mirror case) was filled in full between 16:39Z and 17:24Z.
- **Expected inventory cost per strike-day**:
  - existing caps (1 YES + 2 NO contracts): **$0–0.03**;
  - $1/leg (1 YES + 100 NO): **$0.05–0.50**, assuming P(the lottery leg fills in a day) of 0.05–0.5.

**Correlated exposure.** `inventory_1731Z.json`. All legs filled at the touch; loss in $ for an ETH move to the fix.

| ETH move | 3 ITM strikes (1520/1560/1600), existing caps | Same, Stage A packet ($7 cap, ≤ 10 contracts) | Whole ladder, ITM YES + OTM NO legs, existing caps |
|---|---|---|---|
| −15% / −10% | **2.93** | **20.51** | 9.55 / 5.55 |
| −8% | 1.93 | 13.51 | 3.55 |
| −6% / −4% | 0.93 | 6.51 | 1.55 / 0.55 |
| 0% | −0.07 (gain) | −0.49 (gain) | −0.45 |

- The strikes are one bet on one index fix. A −10% day hits every ITM YES leg together.
- The packet case breaches its own $7 loss stop. `HARD_LOSS_BUDGET` would size it down.
- **Correlation with BTC lanes:**
  - ETH–BTC daily correlation is **0.94** (n = 58).
  - The BTC5m lane runs 5-minute windows. Its inventory resets every 5 min, so the overlap is a same-day drawdown rather than a shared settlement.
  - The account-wide daily loss halt (`src/l5_account_risk.py`) is the right combined bound. A crash day that hits the ETH ITM legs is also a high-volatility, adverse-fill day for BTC5m.

## 5. Net per strike and for a small strike portfolio (CALIBRATED, per day)

All figures are CALIBRATED reward (× 1/2.6, once) minus MODELED inventory cost, per day, assuming the measured share holds all day. The two sampled windows bracket the range.

| Configuration | Reward per strike | Reward, best 3 strikes | Inventory cost, 3 strikes | Net, 3 strikes (mean, p05–p95) | Worst case (−10% day) | Admissible now? |
|---|---|---|---|---|---|---|
| Existing caps (≤ 2 contracts, ≤ $1 one-sided) | $0–0.013 | ~$0.02 | $0–0.09 | **−$0.05** (−0.07 to −0.02) | −$2.93 | **No.** Scope and price band exclude it |
| Stage A packet (≤ 10 contracts, ≤ $7) | $0–0.063 | ~$0.10 | similar order, plus the YES tail | ≈ $0 ± 0.1 | −$20.5 (above its $7 stop) | No. Band 0.30–0.70, and the packet is a request |
| $1 per leg | $0–0.097 | ~$0.16 | $0.15–1.50 | **−$0.82** (−1.20 to −0.45) | about −$3.0: all ITM YES legs on a crash day, or all lottery legs on a flat day, never both | No. Contract caps |

- **Uncertainty.**
  - The calibration log-sd is 0.48 dex, so a 3× error either way is plausible.
  - The pool split is unconfirmed. The per-market reading (27×) is an upper bound and is contradicted by the rewards page.
  - Qualification ran at 0–85% between the two windows.
- **Even at 27× (the per-market reading),** the existing-caps reward is $0.08–0.35 per strike-day. That is still under $1 for 3 strikes.

## 6. Portfolio comparison under existing limits

Existing limits:
- **Sports bot:** $12/market, $1 one-sided residual, $3 campaign stop, one market at a time.
- **Crypto lane, code defaults:** 2-contract clip, 4 unpaired contracts, the $1 sports one-sided cap at the final gate, 3 markets, $30 loss stop, $300 hard total, price band 0.05–0.95, up/down slugs only.

No capital increase is assumed.

Assumptions:
- Sports = live TT/ITF moneylines at $1/leg, one at a time, about 40 min each. 8 matches a day is the central case; 4 and 16 are in `portfolio.json`.
- Per-match uncalibrated reward is drawn from the measured $0.12–0.57. Inventory cost is 13–25 fills × 1.6–7.0c, i.e. $0.22–1.75 per match.
- Calibration is applied once: lognormal, mean 1/2.6.

Columns: "Payable" = after the account × UTC-day $1 floor. P(≥ $1) is shown with independent calibration error per market / with one factor per day. Monte Carlo, 20,000 days.

| Portfolio | Modeled reward $/day (p10–p90) | P(UTC day ≥ $1) | Payable $/day | Inventory $/day | **Expected net $/day** (p05, p95) | Worst-day loss | Capital-hours ($·h resting / cap·h) | Correlated tail |
|---|---|---|---|---|---|---|---|---|
| **Sports-only**, 8 matches | 1.19 (0.54–2.01) | 0.52 / 0.34 | 0.85 | 6.54 | **−5.69** (−7.8, −3.4) | about −$4: the $3 campaign stop plus ≤ $1 open residual (the unstopped p05 is −7.8) | ~11 / 64 ($2 resting, $12 cap × 5.3 h) | low: matches are independent; the risk is adverse fills |
| Sports-only, 16 matches | 2.37 (1.37–3.59) | 0.98 / 0.59 | 2.36 | 13.07 | −10.71 | stop-bound, about −$4 | ~21 / 128 | low |
| **Crypto-only, as coded** | 0 (lane cannot quote above-day strikes) | 0 | 0 | 0 | **0** | 0 | 0 | none |
| Crypto-only, if enabled at existing caps (3 strikes) | 0.02 (0.01–0.04) | 0.000 | 0 | 0.05 | **−0.05** | −$2.93 (ETH −10%) | ~72 / 72 (3 × ~$1 × 24 h) | **high**: one index fix; ETH–BTC ρ 0.94 |
| Crypto-only, $1/leg (not admissible) | 0.16 (0.07–0.28) | 0.002 / 0.013 | 0.00 | 0.82 | −0.82 | about −$3.0 | ~144 / 144 | high |
| **Combined**: sports 8 + crypto (existing caps) | 1.22 (0.57–2.02) | 0.54 / 0.35 | 0.88 | 6.59 | **−5.70** (−7.8, −3.4) | about −$6.9 (sports stop + 3 ITM YES legs) | ~83 / 136 | crypto tail adds −$2.9 on a crash day |
| Combined: sports 8 + crypto ($1/leg) | 1.36 (0.69–2.22) | 0.65 / 0.39 | 1.10 | 7.37 | −6.28 | about −$7 | ~155 / 208 | high |
| Sensitivity: sports 8 + crypto existing, sports cost at the grouping agent's $0.08–0.45/market | 1.20 | 0.54 | 0.87 | 2.17 | −1.30 (−2.54, +0.35); P(net > 0) 0.09 | stop-bound | as above | as above |

**Cross-check on the other calibration path. It is not mixed into the table.**
- The grouping agent's per-programme scenario covers about 26 live markets a day across TT, doubles, esports and ATP: mid **$6.17/day payable** against **$2.2–11.6/day** of inventory, a net of **−5.5 to +4.0/day**.
- Its reward is about 5× this path's, mainly because:
  - it covers 26 markets rather than 8;
  - its TT-live calibration is 0.25 against a richer history-based competition read.
- It assumes breadth that one-market-at-a-time quoting only reaches at about 13 h/day of continuous live quoting.
- Even on that path the midpoint of the net range is negative (about −$0.8/day).

**Plain statement.**
- **No configuration under existing limits has positive expected net.**
- Crypto ETH deep strikes add nothing material to the account-day floor. As coded they cannot trade; enabled at the existing caps they are worth about $0.02/day, against a −$2.9 crash-day tail.
- Sports rewards can clear the $1 floor on roughly half of days at 8 live matches. The modeled inventory cost is 5–8× the payable reward.
- Rewards stay a component of the economics. None of this justifies new size, new markets or a capital increase.

## 7. Gaps

- **No crypto reward row exists for our account.**
  - Whether an above-day event's daily period ends at Eastern midnight (05:00Z) or at market close is published, not PAID-verified.
  - The event-split pool is the best-supported reading, not a confirmed one.
- **Two windows only** (92 min and 30 min, on one day, 5–7 h before the fix).
  - Qualification swung from 85% to 0% on the deep strikes as third-party walls were pulled.
  - The whole-day share, including overnight and the first hours after listing, is unmeasured.
- **Fill model.** Fills on our own quotes are inferred from total traded volume, queue size and one observed lottery sweep (1860). The P(fill) of 0.05–0.5 per lottery leg per day is an assumption bracketed by that evidence.
  - Adverse selection conditional on a YES fill during a drop cannot be estimated from 0–2 contracts a day.
- **Tail model.** Only 58 days of index history, mostly a falling market. The t4 column is shown beside the empirical one.
- **Sports inputs** are taken from the two 2 Dec documents, not re-measured.
  - The TT/ITF reward sample is 6 matches. The TT markout −1.6 to −7.0c is a 4–5 min markout after a touch move.
- **Not done.**
  - No code change: none was needed for measurement, and enabling the lane on above-day markets would need scope, band and cap changes that are owner decisions.
  - No Railway logs were read.
  - BTC5m exposure was not quantified beyond the index correlation.
  - The l5-btc5m-public-recorder data was not needed and was not touched.
- **Sampling.** The fresh sampler (`ladder_sampler.py`) ran 17:01–17:31Z at about 0.9 req/s. It was stopped by the session's background time limit after 30 min, against a planned 45.

## 8. Files

`analysis/l5/crypto/eth_deep_strike_20261202/`:

| File | What |
|---|---|
| `ladder_sampler.py` | public read-only ladder + index sampler, ≤ 1 req/1.1 s |
| `ladder_live_20261202.jsonl.gz` | the fresh sample (27 strikes, 17:01–17:31Z, 58 sweeps + index) |
| `index_closes.json` | ETH hourly index closes since 5 Oct; ETH and BTC daily closes (venue `/v1/asset-prices/history`) |
| `analyze_eth.py` | qualification / share / queue / touch / volume per strike |
| `qual_1505-1638Z.json`, `qual_1701-1731Z.json` | its output for the earlier scoring sample and the fresh one |
| `eth_tail.py`, `eth_tail.json` | ETH tail probabilities (empirical, t4, lognormal); 25 h same-window analogue; ETH–BTC correlation |
| `eth_inventory.py`, `inventory_1731Z.json` | EV per filled contract per leg, queue ahead, volumes, correlated-tail loss |
| `portfolio.py`, `portfolio.json` | Monte Carlo: sports-only / crypto-only / combined |

Re-run from the worktree root:

```
D=analysis/l5/crypto/eth_deep_strike_20261202
python3 $D/analyze_eth.py . $D/qual_x.json analysis/l5/sports/reward_scoring_20261202/book_samples_1505-1638Z.jsonl.gz
python3 $D/eth_tail.py $D
python3 $D/eth_inventory.py $D <(zcat $D/ladder_live_20261202.jsonl.gz) $D/inv_x.json
python3 $D/portfolio.py $D/qual_1701-1731Z.json $D/portfolio_x.json
```
