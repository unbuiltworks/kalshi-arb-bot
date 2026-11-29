# Crypto reward-aware lane — bounded live-validation packet (DRAFT, daily first)

28–29 Nov 2026. Branch `dev/l5-crypto-reward-aware`, on PR #250's head `0ae288cf5`.
**This is a draft for owner review. It is not a request to arm. Nothing is deployed, armed
or authorized, and no order was placed.** Crypto fills confirmed by the venue: 0. Crypto
rewards credited by the venue: $0. Authenticated crypto earnings rows: none.

## Verdict

**BLOCKED as a profit deployment, at our size, on every market examined.**

- **Hourly (ETH, SOL, XRP; BTC for comparison): BLOCKED by mechanism.** In 2.5 hours of
  full-depth books, **no second qualified** in any hourly market. A paying second needs
  Target Size on both sides within twice Max Spread; the alt books held 45–75 contracts
  within 5¢ of mid against a 1,000 target (BTC: ~850 against 5,000). At a 2-contract clip
  we cannot make a second pay; we would have to supply ~950 contracts a side ourselves.
  Modelled trading result of resting there anyway is negative.
- **Daily (ETH, SOL, XRP): economics unknowable at a 2-contract clip.** The modelled reward
  is under $0.01 to $0.45 per market per day on the conservative allocation basis (the 0.97
  pair cap keeps both bids about one tick behind the best price), the same order as the
  modelled trading cost, and both ranges straddle zero. The go/no-go does not pass on
  the conservative basis, so it is not a profit case.
- **Missing mechanism:** (1) PAID evidence of how a `daily_event` pool is allocated and
  whether the $1.00 floor applies per earnings row; (2) a measured trading cost on daily
  markets on a settlement basis; (3) size — the account's 2-contract clip.

What is put forward for review is only §7: a **one-market, one-day daily evidence probe**
whose purpose is a PAID (or SKIPPED) earnings row, with a worst case of about $4.

## 1. Evidence levels

| Label | Meaning | What we hold |
|---|---|---|
| PUBLISHED | read from a public programme row, the venue's rewards page or its docs | pools, target size, discount factor, max spread, period label, pool wording, fee schedule |
| INFERRED | depends on an allocation basis nobody has confirmed | every dollar-per-day figure in this packet |
| PAID | authenticated earnings rows naming the market | **none for crypto.** The account's rows (197, all sports) were not readable from the research sandbox |

Every reward figure below is INFERRED and MODELLED. None is money.

## 2. Pool basis (task 1)

PUBLISHED, identical on every read (`data/pmus_crypto_rewards_20261128/`):

| Programme id | Markets | Pool | Target | Max spread | DF | Period |
|---|---|---|---|---|---|---|
| `crypto_alt_updown_1d_20261110` | ETH, SOL, XRP daily | $150 | 2,000 | 5¢ | 0.3 | `daily_event` |
| `crypto_btc_updown_1d_20261110` | BTC daily | $400 | 10,000 | 3¢ | 0.3 | `daily_event` |
| `crypto_alt_updown_1h_20261110` | ETH, SOL, XRP hourly | $8 | 1,000 | 5¢ | 0.3 | `daily_event` |
| `crypto_btc_updown_1h_20261110` | BTC hourly | $25 | 5,000 | 3¢ | 0.3 | `daily_event` |

- Each row: `start` 2026-11-10T16:00:00Z, no `end`, `createdAt` 2026-11-10, one time period.
  The row carries **no per-window start, end or pool**: `rewardPool` was the same number
  on the 1900z, 2000z, 2100z and 2200z hourly rows and on both daily rows.
- Only **one** hourly slug per asset has a row at any time. A sweep of all 2,112 hourly and
  daily slugs since 9 Nov returned 8 rows; `?query=updown-1h` returns 4.
- polymarket.us/rewards: *"Reward pool — the total amount paid out for a time period,
  shared across the program's markets — never summed per market."*
- Same page and docs, period label "Daily (per event)": *"a per-day pool on an event without
  a fixed start … midnight to midnight Eastern Time."*
- Earnings rows are one per (market, Eastern date).

The two published texts are not reconciled. Three allocation bases are consistent with
them; `src/pmus_crypto_reward_economics.py` carries all three, most conservative first:

| Hypothesis | Reading | Alt daily, per market | Alt hourly, per market-hour | BTC daily | BTC hourly |
|---|---|---|---|---|---|
| `shared_program_et_day` | one pool per programme per day, split between its markets (rewards page) | $50/day | $0.111 | $400/day | $1.04 |
| `per_contract_et_day` | each market (event) has its own per-day pool ("per event") | $150/day | $0.333 | $400/day | $1.04 |
| `per_contract_window` | the pool is paid over the market's own window | $150/day | $8.00 | $400/day | $25.00 |

- **Proven:** the published numbers above; that a row has no per-window fields; that the
  pool figure does not vary by window or by asset inside a programme.
- **Inferred:** every allocation. The split between ETH, SOL and XRP is not published
  (the table assumes equal). Nothing published supports a per-window pool.
- **Not obtainable here:** payout evidence. Only earnings rows for a crypto market settle
  it. BTC daily is the one market where the first two bases give the same number.
- **A note for the sports lane:** the rewards page sentence ("never summed per market")
  contradicts the `contract_period` scope adopted on 27 Nov, which treats each contract as
  carrying the whole pool. Not changed here; flagged for the sports owner.

## 3. Activation timing (task 2)

Polled every 15 s (`?query=`) and every 60 s (`?symbols=`, single and batched) across
three hourly rolls and the daily roll.

| Market | Window start | Row first seen | Minutes after start | Row last seen | Minutes after window end |
|---|---|---|---|---|---|
| hourly 1900z | 19:00 | (before polling) | — | 20:44:36 | 44.6 |
| hourly 2000z | 20:00 | 20:44:06 | 44.1 | 21:43:51 | 43.9 |
| hourly 2100z | 21:00 | 21:42:51 | 42.9 | 22:44:51 | 44.9 |
| hourly 2200z | 22:00 | 22:44:51 | 44.9 | (polling ended) | — |
| daily 27 Nov 2200z | 27 Nov 22:00 | (before polling) | — | 22:44:51 | 44.9 |
| daily 28 Nov 2200z | 28 Nov 22:00 | 22:44:06 | 44.1 | (polling ended) | — |

- All four assets moved in the same poll. Single-symbol, batch-of-4 and batch-of-24 queries
  first showed a row in the same minute: **not a batching or pagination artefact.**
- The lag is the same ~44 minutes for a 1-hour and a 24-hour market, so it is measured from
  the market's **open**, not from its expiry.
- When a row first appears, responses alternate between `instrumentState` CLOSED (the
  market's pre-open state) and OPEN, both with status `active`: the listing is served from
  snapshots of different ages. The rewards page showed the same lagging symbols.
- **Conclusion: visible late, not activated late.** "Appears near the end of the window"
  was what a constant ~44-minute publication lag looks like on a 60-minute market.
- **Proven:** the lag and its independence of query form. **Inferred:** that scoring runs
  from the market's open. Only PAID rows prove that.
- **Consequence for the lane:** it requires a listed programme row, so a daily market is
  quotable for ~23 h 14 m of its day and an hourly market for its last ~14 minutes. No
  programme terms are carried over from the previous window (that would be an assumption).

## 4. Settlement index access (task 3)

| Route | Status |
|---|---|
| **Venue's own Asset Prices API** — `GET /v1/asset-prices/history`, 1-second candles, no authentication, documented as "the reference prices that crypto … markets settle on" | Reachable. Newest candle 0.6 s old (median), 2.6 s worst, over 260 reads. No stream: the markets WebSocket carries book, lite and trade only |
| `assetPriceTerms.priceToBeat` / `settlementPrice` on the market | Reachable; stamped values only, no live field |
| CF Benchmarks direct licence | cfbenchmarks.com is refused by the sandbox. **Cost unverified — owner to obtain a quote** |
| Vendor redistribution | Nothing in the repository or reachable pages substantiates one. **Unverified** |

Check of the venue series against the stamped values (60 one-second closes in `[T−60, T)`):

| | 20:00Z | 21:00Z |
|---|---|---|
| BTC | 59,289.66 vs 59,288.85 (1.4 bps) | 59,258.11 vs 59,255.09 (0.5 bps) |
| ETH | 1,645.712 vs 1,645.68 (0.2 bps) | 1,644.9275 vs 1,644.93 (match) |
| SOL | 70.4894 vs 70.4905 | 70.41875 vs 70.4185 |
| XRP | 0.937364 vs 0.93738 | 0.936621 vs 0.93663 |

The docs say this average reproduces `priceToBeat` exactly. It did not for BTC in either
sample. Good enough for a 10 bps jump pause; **not** good enough to price near the strike.
The lane uses it only as a jump signal.

## 5. Achievable share at our limits (task 4)

Scored with the repository's rule (`pmus_crypto_rewards.assess`: walk to Target Size, Max
Spread between the two size-adjusted prices, a failed second forfeits). Share is our
fraction of one market's paying seconds, non-qualifying seconds counted as zero.

### Daily

| Market, sample | Qualifying time | Share, 2 at the best price | Share, 2 one tick back | Size for 1% | Size for 5% |
|---|---|---|---|---|---|
| ETH, 22 Nov 03:29–03:49Z (5.5 h in) | 100% | 0.39% | 0.12% | 6 | 31 |
| SOL, same | 100% | 1.17% | 0.36% | 3 | 16 |
| XRP, same | 83% | 2.08% | 0.66% | 3 | 13 |
| ETH, 28 Nov 22:00–22:55Z (first hour) | 89% | 3.12% | 1.04% | 2 | 9 |
| SOL, same | 12% | 0.09% | 0.03% | — | — |
| XRP, same | 9% | 0.02% | 0.01% | — | — |
| BTC, same | 85% | 0.11% | 0.03% | 19 | 97 |
| ETH, 29 Nov 00:51–01:27Z (3 h in) | **0%** | 0 | 0 | — | — |
| SOL, same | 97% | 0.37% | 0.10% | 8 | 42 |
| XRP, same | 99% | 1.32% | 0.40% | 2 | 13 |
| BTC, same | 65% | 0.10% | 0.03% | 14 | 76 |
| All four, 28 Nov 20:25–22:00Z (last 95 min of the old window) | **0%** | 0 | 0 | — | — |

- A small order at the best price scores far more than size ÷ target suggests: the score is
  `0.3^ticks × size`, so a thin best level is most of a side's score.
- A daily market stops qualifying once it is decided. In its last 95 minutes every daily
  book was one-sided (ETH 0.03 bid / 0.06 offered; XRP no bid at all).
- In the first hour SOL and XRP showed 0.05-contract orders at the best prices and little
  else near mid.
- Three hours into the 28 Nov window ETH did not qualify at all (305 / 463 contracts within
  5¢ against a 2,000 target) while SOL and XRP did, the reverse of the first hour.
- **No daily market is reliably the best.** Qualifying time by sample: ETH 100% / 89% / 0%,
  SOL 100% / 12% / 97%, XRP 83% / 9% / 99%. Samples of the same market differ by 8× to
  100× in share. None is a day.

**The pair cap decides the depth.** Our two bids must cost ≤ 0.97 together, so on a 1¢ or
2¢ spread both rest one tick behind the best price; only a spread of 3¢ or more lets both
join it. Daily spreads were 1–2¢ at the median (ETH, BTC), so the achievable figure is the
"one tick back" column.

Modelled reward per market per day, 2 contracts a side, quoting all day, × 0.858 paid
fraction (sports rows, PAID ÷ (PAID + SKIPPED)):

| Market | Depth | `shared_program_et_day` | `per_contract_et_day` = `per_contract_window` |
|---|---|---|---|
| ETH daily | one tick back (achievable) | $0 – $0.45 | $0 – $1.34 |
| SOL daily | one tick back | $0.01 – $0.15 | $0.04 – $0.46 |
| XRP daily | one tick back | under $0.01 – $0.28 | $0.01 – $0.85 |
| BTC daily (comparison) | one tick back | $0.10 – $0.12 | $0.10 – $0.12 |
| ETH daily | best price (needs a ≥ 3¢ spread) | $0 – $1.34 | $0 – $4.02 |
| SOL daily | best price | $0.04 – $0.50 | $0.12 – $1.50 |
| XRP daily | best price | $0.01 – $0.89 | $0.03 – $2.68 |

- **These are cents.** A daily window spans two Eastern dates (7 h and
  17 h), so it produces two earnings rows; on the conservative basis each is under $1.00.
  Sports rows under $1 were paid 85.8% by value, but the floor's scope for crypto is unknown.
- "Quoting all day" overstates it: the $12 per-market cap holds about 24 contracts, and
  paired inventory keeps counting until settlement. At the modelled fill rates below the
  cap is reached in 1.5–12 hours.
- Existing limits used: clip 2, 2 markets, $12 a market, $60 campaign, 0.97 pair cap.

### Hourly

| Market | Samples (2.5 h) | Qualifying time | Median spread | Median depth within Max Spread, bid / ask | Size for any share |
|---|---|---|---|---|---|
| BTC | 300 | **0%** | 2¢ | 888 / 825 (target 5,000) | ~4,150 a side |
| ETH | 283 | **0%** | 6¢ | 56 / 72 (target 1,000) | ~950 |
| SOL | 210 | **0%** | 8¢ | 76 / 54 | ~945 |
| XRP | 262 | **0%** | 9¢ | 45 / 42 | ~960 |

Through the window (median of the thinner side within Max Spread; distance of mid from 0.50):

| Minutes left | BTC | ETH | SOL | XRP | Mid from 0.50 (ETH) |
|---|---|---|---|---|---|
| 60–30 | 832 | 30 | 37 | 42 | 0.10 |
| 30–10 | 580 | 67 | 28 | 30 | 0.42 |
| 10–5 | 300 | 11 | 17 | 2 | 0.44 |
| 5–1.5 | 270 | 25 | 30 | 0 | 0.45 |

- Depth thins and the price leaves the middle as the hour runs. The last 10 minutes are the
  worst, and those are the only minutes in which the programme row is listed (§3).
- Expected hourly reward at any size inside our limits, under **every** hypothesis: **$0**.
  For scale, a 100% share would be $0.11 / $0.33 / $8.00 per market-hour on the three bases.

## 6. Net ranking (task 5)

Fees: makers pay nothing (fee schedule: maker tier 1 = no rebate, no fee; "maker rebates use
the same tier coefficient in every market, including … crypto"). The market's
`feeCoefficient` 0.11 is the app taker tier-1 coefficient; API takers pay 0.0695 with a 70%
rebate through 31 Dec. The lane has no taker path, and `PMUS_CRYPTO_MAKER_FEE_RATE` is 0.
What the venue actually charges on a crypto maker fill has not been observed.

Modelled fills of a 2-contract bid on each side, replenished every 30 s, quoted from 60 s
after the start to 90 s before the end. Two fill tests bracket the truth: *volume-confirmed*
(the venue's traded count rose and the last trade was at or through our price — an upper
bound, it ignores the queue) and *through* (the opposite best price reached our price).

| Hourly market | Contracts filled per hour | 60 s markout per contract | Settlement result per contract (± s.e.) | Result per hour | Pair completed at ≤ 0.97 |
|---|---|---|---|---|---|
| BTC | 177 – 246 | −2.1¢ to −3.1¢ | −2.7¢ to −3.0¢ (± 2.0–2.5¢) | −$4.8 to −$7.5 | 78–80% |
| ETH | 34 – 68 | −0.8¢ to −5.9¢ | −3.0¢ to −5.2¢ (± 3.6–5.5¢) | −$1.8 to −$2.0 | 58–80% |
| SOL | 20 – 41 | +0.1¢ to −9.9¢ | −5.8¢ to −11.1¢ (± 5.7–10.1¢) | −$2.2 to −$2.4 | 29–74% |
| XRP | 22 – 35 | +1.2¢ to −5.0¢ | +2.0¢ to −7.9¢ (± 11–14¢) | +$0.7 to −$1.7 | 50–79% |

- Three hourly windows per asset (2000z, 2100z, 2200z). The earlier top-of-book capture
  (18:03–19:57Z, two windows, *through* test only) gave −5.2¢ to −11.2¢ per contract at the
  best price.
- Standard errors are as large as the estimates. The settlement result is negative in 12
  of the 16 asset × depth × test cells; the magnitude is not established.
- These rates assume no inventory cap. Under the $12 cap a market stops after about 24
  contracts, so the per-window loss is bounded near 24 × 3–5¢ ≈ $0.7–$1.2 expected.

Daily, first 55 minutes of the 28 Nov window: 2–17 contracts per hour modelled (ETH 4–17,
SOL 2–9, XRP 0–10, BTC 9–34); 60 s markout −2.0¢ to +1.9¢ per contract; pair completion
0–100% on 0–18 fills. Three hours in (36 minutes): ETH 0, SOL 0–7, XRP 0–0.2, BTC 14–51. The whole market traded 166 / 47 / 57 contracts (ETH / SOL / XRP) in
that hour and 3,540 / 1,441 / 1,283 over the previous full day. **No settlement-basis cost
exists for a daily market**: the window had not settled.

Ranking by expected net, conservative basis, 2-contract clip. The three daily markets
cannot be ordered: their ranges overlap and the leader changed between samples. Every daily
market ranks above every hourly market.

| Rank | Market | Reward per day | Trading cost per day | Net |
|---|---|---|---|---|
| 1= | ETH daily | $0 – $0.45 | unmeasured; $0 – $1 if 1–4¢ a contract on up to 24 contracts | **sign unknown** |
| 1= | XRP daily | under $0.01 – $0.28 | same | sign unknown |
| 1= | SOL daily | $0.01 – $0.15 | same | sign unknown |
| — | BTC daily (comparison; not in the lane) | $0.10 – $0.12 | — | needs 14–19 contracts at the best price for 1% |
| 5 | XRP hourly | $0 | +$0.7 to −$1.7 per hour | negative or zero |
| 6 | ETH hourly | $0 | −$1.8 to −$2.0 per hour | **negative** |
| 7 | SOL hourly | $0 | −$2.2 to −$2.4 per hour | **negative** |
| — | BTC hourly (comparison) | $0 | −$4.8 to −$7.5 per hour | negative |

## 7. The probe that resolves the unknowns at minimum risk

**Purpose: one earnings row naming a crypto market.** Not profit.

- **Scope:** one daily alt market, one market-day, 2 contracts a side. **Which market is
  chosen from the disarmed observation day** (gate 2), not here: take the one whose book
  qualified for most of that day. The lane quotes only in seconds that pay, so a market
  that stops qualifying costs reward time, not money.
- **Why not hourly:** no second qualifies, so a probe there earns nothing and proves
  nothing. Hourly allocation stays unknown until a daily row fixes the daily basis and an
  hourly book qualifies.
- **Start:** after the programme row is listed (~45 min into the window), with the book
  near 0.50. Stop 90 s before the fixing; the lane does both.
- **What a row tells us:** the amount for (market, Eastern date) against our recorded share
  of paying seconds. The observation tape records the depth every 30 s.
  - amount ≈ share × $50 × day-fraction → `shared_program_et_day`
  - amount ≈ share × $150 × day-fraction → `per_contract_et_day`
  - a 3× gap: resolvable if our share estimate is within ±50%.
  - PAID vs SKIPPED on a sub-$1 row tells us the floor's scope.
  - Two rows are expected (two Eastern dates). A row dated only for hours we quoted
    confirms the midnight-to-midnight split.
- **When rows post:** docs — calculated within 5 business days of the period's end, credited
  within 2 more. Observed on our sports rows: rows dated 25 Nov were PENDING on 27 Nov; rows
  dated 22 Nov were PAID by 27 Nov. Expect a PENDING row in ~2 days, a final status in ~5–7.
- **Worst case:** unpaired contracts are capped at 4, each bought at ≤ 0.95, so ≤ $3.80 lost
  if all four settle worthless. Pairs are bought at ≤ 0.97 and cannot lose. Proposed
  crypto loss stop $5.
- **Expected:** reward $0–$0.45 on the conservative basis, $0–$1.34 on the other (one tick
  back; zero if the chosen book stops qualifying). A row of a few cents is still a row: sports rows of $0.01 exist.
  Trading result unmeasured, bounded by the stop.

## 8. Configuration for the probe (exact; nothing below is set anywhere)

```
PMUS_CRYPTO_REWARDS=1
PMUS_CRYPTO_RA=1
PMUS_CRYPTO_RA_SERIES=1d
PMUS_CRYPTO_RA_PROBE=1
PMUS_CRYPTO_RA_ALLOCATION=            # empty: no reward is credited in the estimate
PMUS_CRYPTO_RA_PAID_VERIFIED=         # empty: nothing is PAID
PMUS_CRYPTO_RA_MAX_UNPAIRED_QTY=4
PMUS_CRYPTO_RA_PULL_S=90
PMUS_CRYPTO_RA_OPEN_DELAY_S=60
PMUS_CRYPTO_RA_FILL_COST_USD=0.05
PMUS_CRYPTO_RA_FILLS_PER_HOUR=17
PMUS_CRYPTO_RA_JUMP_BPS=10
PMUS_CRYPTO_RA_REQUIRE_INDEX=1
PMUS_CRYPTO_ASSETS=<one of eth|sol|xrp, chosen from the observation day>
PMUS_CRYPTO_QTY=2
PMUS_CRYPTO_MIN_QTY=2
PMUS_CRYPTO_DEPTH_TICKS=0
PMUS_CRYPTO_MAX_MARKETS=1
PMUS_CRYPTO_MARKET_DAYS=1
PMUS_CRYPTO_MAX_OPEN_ORDERS=2
PMUS_CRYPTO_PER_MARKET_USD=12
PMUS_CRYPTO_TOTAL_USD=12
PMUS_CRYPTO_LOSS_STOP_USD=5           # proposed: tighter than the lane's 30
PMUS_CRYPTO_HARD_LOSS_BUDGET=1
PMUS_CRYPTO_PAIR_CAP=0.97
PMUS_CRYPTO_COMPLETE_MAX_PAIR=0.97
PMUS_COMBINED_MAX_EXPOSURE_USD=<owner>
PMUS_CRYPTO_ARM=YES                   # owner only
PMUS_CRYPTO_PILOT_APPROVAL=<signed JSON; must repeat qty, caps, loss stop, market days,
                            depth, max markets, hard budget and the whole reward_aware block>
```

- Unchanged and in force: global clip 2, pair cap 0.97, $12 a market, $60 campaign,
  campaign and daily loss stops, shared daily halt, latched crypto stop, submission lock,
  shared halt, account-risk gate, watchdog registry, no taker.
- `PMUS_CRYPTO_DEPTH_TICKS=0` asks for the best price; the mode then steps both bids back
  until the pair fits 0.97, which on a 1–2¢ spread is one tick behind.
- `PMUS_CRYPTO_RA_FILLS_PER_HOUR` / `_FILL_COST_USD` are the upper ends of the modelled
  ranges in §6. With no allocation named they change nothing but the logged estimate.

## 9. Gates before any arming (none passed, none requested)

1. Owner decision that an evidence probe with a ~$4 worst case is wanted at all.
2. Disarmed observation first (`PMUS_CRYPTO_REWARDS=1`, `PMUS_CRYPTO_RA=1`, no arm key): a
   full day of `CRYPTO_QUOTE` lines, feed and index ages, `crypto.step_ms`, and the tape.
3. CI on the named release SHA; full suite at parity (below).
4. The authenticated earnings read confirmed to return rows for an arbitrary slug, so a
   crypto row will be seen when it posts.
5. Combined ceiling set and the approval signed for the exact SHA and settings.
6. Stop conditions: crypto loss stop tripped; any `venue_inventory_mismatch` or
   `venue_order_unknown`; index stale for more than a few minutes; any order above the clip.
7. No repeat after the one market-day without a new decision.

## 10. Reporting (crypto separate from sports)

- `CRYPTO_PNL.attribution` and heartbeat `crypto.attribution`, by series (`1d`, `1h`):
  fills, contracts, cost, pairs, pair edge, residual contracts and cost, settled residual
  result, modelled maker fees, modelled reward, and venue reward rows split
  **paid / awaiting / skipped**.
- `CRYPTO_QUOTE.reward_aware`: the net estimate under all three hypotheses, each labelled
  with its evidence level.
- `CRYPTO_PNL`: venue-reconciled cash result, adverse-selection markouts at 60 / 300 /
  1800 s, verdict.
- Labels: modelled → submitted → filled → settled → realized. Only a PAID row is reward money.

## 11. What was built

Default off. Same controller and placement choke point as the existing crypto lane.

- `src/pmus_crypto_rewards.py`: reward-aware mode (`PMUS_CRYPTO_RA*`), `ra_quotes`,
  `ra_net`, `index_jump`, `ra_extend_ok`, `ra_identity_block`, `late_for`, `attribution`.
- `src/pmus_sports_two_sided.py`: the crypto step uses the mode when on; window-end cutoff,
  open delay, index and venue-mid jump pause, unpaired-cap check at the choke point.
- `src/pmus_crypto_feed.py`: window terms from `assetPriceTerms`; reference index reads.
- `src/pmus_crypto_reward_economics.py`, `src/pmus_crypto_period_identity.py`: the handoff
  modules, corrected and used as the evaluator and identity check.
- The hourly directional model (`src/pmus_crypto_hourly_fair.py`) is not imported.
- A defect found in the existing lane: it measures its cutoff from the market's `endDate`,
  which is 30 minutes after the fixing. Harmless at the 2-hour default; corrected in the
  new mode, left as it was in the old one.

## 12. Tests

| | Passed | Failed |
|---|---|---|
| PR #250 head `0ae288cf5` (baseline) | 6,409 | 26 |
| This branch | 6,562 | the same 26 |

Handoff test files: 26 passed as delivered (14 evaluator, 12 identity) — including a test
asserting that the real BTC identifier is refused; 70 after the corrections (40 evaluator,
30 identity). Reward-aware tests: 52.

## 13. Proven, inferred, unknown

| | |
|---|---|
| Proven | programme terms; no per-window fields; one listed hourly slug per asset; ~44-minute listing lag from market open, independent of query form; zero qualifying hourly seconds in 2.5 h; daily books stop qualifying when decided; the venue serves a public index series within ~1.5 bps of the stamped values; makers pay no fee on the published schedule |
| Inferred | pool allocation (three bases); equal split between ETH, SOL, XRP; scoring from market open; every dollar figure; fill rates and costs (modelled from 30 s snapshots) |
| Unknown | whether crypto is paid at all; the floor's scope; daily trading cost on a settlement basis; whether hourly books ever qualify at other hours; CF Benchmarks licence cost; what the venue charges on a crypto maker fill |
