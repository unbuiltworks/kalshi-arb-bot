# Hourly crypto (BTC/ETH/SOL/XRP) live packet — 2026-11-29

Labels: research replay / public reads only. Nothing here is realized P&L. No orders placed.
Builds on CRYPTO_VALIDATION_PACKET_20261129 §F (six windows); this adds 10 hourly windows
(0100z–0700z, 1200z–1400z) from `crw3/` (books 30 s, incentives batch poll) and a live query.

## Verdict: (c) — not viable at any size within $7 of loss allowance. Hourly stays disarmed.

No validation is proposed either: the smallest order that can produce a *discriminating*
(non-zero) reward row must qualify both sides at Target Size, which costs ~$930 (alt) /
~$4,100 (BTC) of capital and ~$480–950 / ~$2,100 worst case per hour — 70–300× the allowance.
At any size we can afford (10 … ~25 contracts) the row is $0 on every pool basis, so a
probe would only buy adverse selection and resolve nothing.

## 1. Programme rows (fresh, 10 consecutive hours, all four assets)

| Asset | programId | pool | target | max spread | DF | period | start | end |
|---|---|---|---|---|---|---|---|---|
| BTC | crypto_btc_updown_1h_20261110 | $25 | 5,000 | 0.03 | 0.3 | daily_event | 2026-11-10T16:00Z | none |
| ETH/SOL/XRP | crypto_alt_updown_1h_20261110 (one id, three assets) | $8 | 1,000 | 0.05 | 0.3 | daily_event | 2026-11-10T16:00Z | none |

- One hourly slug per asset carries the row at a time (`cpc-btc-updown-1h-YYYY-MM-DD-HH00z`,
  `cpceth-eth-…`, `cpcsol-sol-…`, `cpcxrp-xrp-…`). Row first seen **:43–:46 into its own
  hour** (e.g. 1300z hour: listed 13:45, `status=closed` from 14:04, gone 14:36), every hour
  measured. A query at 14:37 for the 1400z contracts returned no rows (expected, pre-:45).
- Same programId and pool every hour; `start` is the programme start, not the hour.
- Pool basis: **per hourly contract** ($25 / $8 an hour) — moderate, ~55% (sports
  `daily_event` rows that were paid fit a per-market reading; the row is attached per slug and
  re-listed each hour with an unchanged pool); **per day across 24 contracts** ($1.04 / $0.33 an
  hour) ~25%; **shared across the programme's markets** (docs: "shared across the program's
  markets — never summed per market"; alts $0.11/h each) ~20%. No paid crypto row exists, so
  none is verified. The verdict does not depend on which is true (§3).

## 2. Payout minimum
Sports evidence: reward day = Eastern calendar date; the $1.00 minimum is applied to the
account's date total. Whether crypto rows aggregate with sports into that total: **unknown**.

## 3. Competing liquidity (757/751/752/740 book samples, 10 hours)
Third-party size within mid ± max spread, thinner side:

| | BTC | ETH | SOL | XRP |
|---|---|---|---|---|
| median | 733 (15%) | 40 (4%) | 42 (4%) | 42 (4%) |
| p90 | 1,281 | 139 | 115 | 101 |
| median, minutes ≥ :45 (row listed) | 392 | 7 | 2 | 4 |
| we must add, median, per side | ~4,270 | ~960 | ~958 | ~958 |
| samples qualifying with +10 / +100 / +500 ours | 0/0/0 | 1/1/3 | 1/1/1 | 0/0/0 |

All qualifying samples had mid ≥ 0.92 (outside the lane's 0.30–0.70 band) — in-band: zero.
Scoring text (docs.polymarket.us/incentives/liquidity): each side normalised "provided Target
Size is met on that side"; Target Size is "the minimum aggregate size … needed on a side of the
book for that side to qualify"; both sides must qualify. Sub-target size scores **zero**.

## 4. Economics per asset per hour (lane caps: pair 0.97, unpaired ≤10 / ≤$7, opened ≤40)

| Size a side | Reward (any basis) | Adverse selection / settlement | Net |
|---|---|---|---|
| 10–500 (all assets) | $0 (never qualifies in band) | one-sided fill at ≤0.70 settling worthless: up to $7 per 10 | ≤ $0, worst −$7/hour (cap) |
| qualifying, alts (~960) | ≤ $8 (per-contract) / $0.33 / $0.11 | ~$480–950 at risk; prior model −$10 to −$310/day | positive only per-contract, inside error bars, XRP only (prior §F) |
| qualifying, BTC (~4,270) | ≤ $25 / $1.04 | ~$2,100 at risk | not viable |

Smallest size with positive expected net: **none** on the conservative basis (shared / per-day);
on the optimistic per-contract basis only ~1,000 a side (XRP), far outside the allowance.

## 5. Execution path (code/tests, no live orders)
- 561 crypto tests pass (`tests/*crypto*.py`).
- Hourly ETH/SOL/XRP selectable only with `PMUS_CRYPTO_RA=1` and `1h` in `PMUS_CRYPTO_RA_SERIES`
  (`series_of`/`asset_of`, src/pmus_crypto_rewards.py:384–431, 680–695).
- **BTC is NOT selectable by the lane** (daily or hourly): `ASSET_PREFIX`/`ASSET_PREFIX_1H` and
  `PMUS_CRYPTO_ASSETS` admit only eth/sol/xrp; the BTC identity fix lives in
  `pmus_crypto_period_identity` only. Left unchanged deliberately: adding an asset widens scope
  and §3–4 give no economic reason.
- Pull before window end: `RA_PULL_S` (default 90 s) via `window_end`; lane window ended → no quote.
- Fair model (`pmus_crypto_hourly_fair`) remains unimported: on 8 recorded windows the venue
  mid is the better forecaster (Brier 0.131 vs model 0.171); as a protective filter it is
  dominated by the mid and by the lane's 0.30–0.70 band. Not wired.

## 6. Portfolio / concurrency
Recommended hourly configuration: **none** (`PMUS_CRYPTO_RA_SERIES=1d` or crypto unarmed) →
adds **$0.00** to the portfolio worst case. The cheapest armed hourly config (clip 10, px max
0.70) adds up to **$7.00** per window; beside a $6.50 sports stop that needs $13.50 against
$7.39 lifetime room — **does not fit** (room left after sports: $0.89 ≈ 1 contract, which can
never qualify). No approval block is issued.
