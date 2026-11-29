# Crypto fair-value accumulation verdict (29 Nov 2026): NO-GO

Dev analysis only. Nothing is authorized, armed or deployed, and no limits were changed. Every
figure is THEORETICAL: modelled maker fills on public book state, never P&L, never realized.
Base: `dev/l5-crypto-candidate-verdict` @ `f8699736c`.

## Scope and why this differs from the previous verdict

The previous verdict scored the tested pair-completion configuration (break-even 85–86% leg
completion). That threshold describes that configuration only. This packet tests a strategy that
does **not** try to complete pairs: **independent fair-value accumulation**. The policy buys either side
only when the venue price is below a spot/vol fair value, and holds every fill to settlement. It also
re-checks **verified reward economics**. Families covered on Polymarket US: up/down 1h and 1d,
above-strike hourly and daily, and range hourly and daily, for BTC, ETH, SOL and XRP.
Kalshi was not needed as a reference. The venue publishes its own settlement index history.

## Verdict

**No family has positive expected settled net under conservative maker fills, with 0 rewards and
0 rebate, on evidence with enough independent settlements.** The only positive cells are daily, and they
rest on **1–3 settlement days**: one correlated outcome per asset, which is not evidence.

**Binding constraint: the fair model carries no information beyond the venue price.** On held-out
data its calibration error (8–17 pp in some probability bins) is larger than any edge it claims. On
settled venue books, its claimed edge (+10 to +16c at signal) turns into −3 to −11c realized per fill.
The venue's own price already contains the information that the spot/vol model lacks.

## Evidence

### 1. Held-out calibration of the fair model (`fairvalue/CALIBRATION_20261129.json`)
Inputs: venue index candles (`/v1/asset-prices/history`, 1-min, 30 days per asset). Sigma is a
past-only EWMA (24 h half-life). The tail scale `c` is fitted on the first 40% of the data and
scored on the last 60%. The CDF is scored on a strike grid at −2…+2 sigma, which covers above-strike,
range (a difference of two CDF values) and up/down.

| asset | hourly test windows | c (train) | test z-std | max calib gap, c=1 / fitted | daily test days | daily max gap, c=1 / fitted |
|---|---|---|---|---|---|---|
| BTC | 389 | 1.14 | 1.09 | 9.9 / 12.1 pp | 16 | 13.7 / 22.0 pp |
| ETH | 389 | 1.40 | 1.08 | 10.2 / 16.3 pp | 16 | 16.5 / 27.8 pp |
| SOL | 389 | 1.11 | 1.04 | 9.2 / 11.2 pp | 16 | 12.1 / 20.1 pp |
| XRP | 389 | 1.09 | 1.01 | 7.9 / 9.7 pp | 16 | 16.8 / 21.2 pp |

The vol regime is not stable: the scale fitted on train over-corrects on test. Returns are also
leptokurtic: |z|<1 holds for 80–83% of hourly cases against 68% under a normal distribution. A
model that is off by about 10 pp in some bins cannot act on a 3–8c "edge". The earlier hourly packet
(`HOURLY_FAIR_VALIDATION_20261128.json`) found the same result: the venue mid has a Brier score of
0.131 against 0.171 for the model.

### 2. Maker replay on settled venue books (`fairvalue/SIM_RESULTS_20261129.json`)
Data: the 28–29 Nov up/down captures already in `data/pmus_crypto_rewards_2026112{8,9}`, plus a
new bounded read-only ladder capture from 29 Nov, 17:08–22:12Z (`fairvalue/capture_ladders.py`).
412 markets had books and 260 settled; outcomes come from the venue's resolved rows
(`fairvalue/OUTCOMES.json`).

Fill rule (conservative): the order joins the best bid and never improves it. It fills only if a
later snapshot within 120 s trades **through** its price by at least 1 tick. The order is 1 contract.
Maker fee is 0 (venue schedule), and the maker rebate and rewards are counted as 0. One order per market and side.

| family (c=1, E=0.05, through) | fills | independent windows | edge at signal | edge at fill | realized mean / fill |
|---|---|---|---|---|---|
| updown-1h | 288 | 40 | +12.3c | +8.1c | **−10.4c** (SE 2.0c) |
| above-hourly | 6 | 5 | +8.4c | −2.6c | −3.0c |
| range-hourly | 0 | – | – | – | no fills |
| updown-1d | 12 | 3 | +8.0c | −0.7c | +34c (3 days) |
| above-daily | 44 | **1** | +7.8c | +1.5c | +20c (one day) |
| range-daily | 7 | 1 | +8.3c | −0.4c | +5c (one day) |
| **all** | 357 | 50 | +11.5c | +6.6c | **−4.7c** (SE 2.0c) |

The result is robust across the grid E ∈ {0.03, 0.05, 0.08, 0.12}, c ∈ {1.0, 1.15}, and both fill
variants (through and touch). The "all" figure is always negative: from −3.3c to −10c per fill.
Raising E makes updown-1h worse (−8.5c → −11.3c), which is the signature of model error rather than
noise. Adverse selection is visible on every family: the model's own edge falls by 4–10c between
signal and fill, and on daily ladders it reaches about 0 or below at the moment of the fill.

The daily positives come from a single 29 Nov path. Every BTC/ETH strike, range and up/down market on
that day settled on the same index move, so they amount to about 1 observation per asset.

### 3. Fillability of ladders (`fairvalue/LADDER_ACTIVITY_20261129.json`, 5 h capture)
| family | markets seen | venue shares traded | median spread |
|---|---|---|---|
| updown-1h | 24 | 357k | 6c |
| updown-1d | 8 | 137k | 3c |
| above-hr | 1072 | 51k | 5c |
| above-day | 257 | 43k | 3c |
| range-day | 268 | 2.9k | 4c |
| range-hr | 1043 | 0.25k | 13c |

Range ladders hardly trade. A maker who waits for trade-through fills there gets almost none, and the
few fills that do come arrive after an adverse move.

### 4. Rewards
`reward_aware/payout_rows.json`: all 86 PAID rows (about $19.6 in total) are sports (tennis, table
tennis, esports, MLB, CFB and others). **There is no paid reward row for any crypto market**, so rewards count as 0.
Per the venue fee schedule, the maker rebate (−0.0035 to −0.0104 · p(1−p)) is at most about 0.26c a contract at
p = 0.5, and it is unverified for our account. Even fully credited, it is about 40× smaller than the updown-1h loss per fill.

## Concrete candidate (shadow only, for evidence)

There is no live candidate. The only cell that is not refuted is **daily above-strike / up-down
fair-value accumulation on BTC/ETH**, in **shadow only**, with these settings: maker join at the best
bid, E ≥ 0.05, c = 1, at least 2 h to expiry, 1 contract per signal, and hold to settlement.
Settlement-only labelling applies. Run `fairvalue/capture_ladders.py` daily, then `fetch_outcomes.py`
and `maker_fairvalue_sim.py`.

Re-open for a bounded live probe only if **all** of these hold:
1. at least 30 independent settlement days, with mean realized per fill > +2c and its lower 1-SE bound
   computed per day (not per fill) > 0;
2. held-out calibration gap < 5 pp in the bins where signals fire;
3. through-fill edge at fill > 0 (adverse selection does not wipe out the signal).

Hourly up/down, hourly ladders and all range families are **closed**. They do not need re-running
without a materially new information source, for example a spot feed that leads the venue index,
which the venue mid already appears to have.

## Reproduce
```
python3 fairvalue/fetch_index_history.py HISTDIR
python3 fairvalue/calibrate_fair.py HISTDIR fairvalue/CALIBRATION_20261129.json
python3 fairvalue/capture_ladders.py CAPDIR UNTIL_UNIX          # read-only, bounded
python3 fairvalue/fetch_outcomes.py fairvalue/OUTCOMES.json CAPDIR data/pmus_crypto_rewards_20261128
python3 fairvalue/maker_fairvalue_sim.py HISTDIR fairvalue/OUTCOMES.json fairvalue/SIM_RESULTS_20261129.json \
    old:data/pmus_crypto_rewards_20261128 old:data/pmus_crypto_rewards_20261129 new:CAPDIR
python3 fairvalue/ladder_activity.py CAPDIR fairvalue/LADDER_ACTIVITY_20261129.json
```
The raw capture (about 10 MB) and the index history were kept out of git because disk is short.
