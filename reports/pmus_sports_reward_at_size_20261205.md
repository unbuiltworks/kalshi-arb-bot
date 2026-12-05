# Sports liquidity rewards across quote sizes (5 Dec 2026)

**This is modelling only.** It does not propose or authorise any live order size.

Labels used throughout:
- **Rewards are MODELED.** They are not P&L until the venue credits them. The venue has paid us $0 since 26 Nov.
- **Markouts are not P&L.**
- **Fees are $0,** because no maker fee has been measured.

Data access: Railway logs only, read-only; public data from keyless GETs only. No orders, deploys or config changes.

Code is in `scripts/l5_sports_eval/reward_at_size.py`, with the book collector in `reward_at_size_fetch_books.py`. Evidence, inputs and full tables are in `reports/evidence/sports_reward_at_size_20261205/`.

## Verdict

**No family is positive at any size on the central estimate. No family has a size whose net CI excludes zero.**

The net per resting hour of a one-side quote is highest at **q = 1 in every family**. It falls as size grows, for two reasons:
- our reward share saturates, because our size enters the denominator;
- each share loses more to adverse selection as size grows, because larger orders absorb more of each sweep.

Positive values appear only at the optimistic corner, which requires both:
- the top of the calibration CI, or the whole side's pool;
- the loss at its lower CI bound.

So this is not a "fast reject". But nothing here supports quoting at size.

**Tennis doubles** is the only family where the reward channel is material.
- Calibrated reward is $0.17/h at q=1 and $2.99/h at q=100.
- The loss at those sizes is $0.40/h and $11.29/h.
- Break-even needs a calibration factor κ ≥ 1.80. The central κ is 0.78 [0.35, 1.49] and the optimistic κ is 1.27.

The one result that was positive and reward-driven earlier in the day disappeared when the tape was extended. A wtadb doubles market showed +$6/h at q=100 on 10 minutes of tape. It flipped negative after another 30 minutes. That flip is itself evidence of how thin the data is.

## Method

### 1. Reward share
This uses the venue rule as coded in `src/pmus_sports_rewards.walk_side`:
- Walk one side of the book from best until the cumulative size, including ours, reaches targetSize.
- Every level inside the walk scores DF^ticks × size.
- Our order of q shares, placed k ticks behind best, scores DF^k × q.
- share = ours / (ours + others). It is zero unless the side reaches target.
- For UTR, maxSpread also applies to the size-adjusted prices.

Model $/h for one side = 0.5 × pool / period × 3600 × share.

Inputs:
- Competing liquidity: **148 full public books** across 31 markets. Collected with `GET /v1/markets/{slug}/book` in 11 rounds, 20:10–20:48Z.
- Programme parameters: read live from `GET /v1/incentives`. Pools on the 5 Dec series:

| Programme | Pool $ (live / day-of) | Target | DF | maxSpread |
|---|---|---|---|---|
| ATP/WTA | 145 / 32 | 19,000 | 0.3 | — |
| ITF | 40 / 10 | 7,500 | 0.5 (live) / 0.35 (day-of) | — |
| UTR | 30 / 6 | 500 | 0.3 | 0.06 |
| Doubles | 56 / 8 | 4,000 | 0.3 | — |
| TT moneyline | 14 / 4 | 4,800 | 0.5 | — |
| setka totals (live; pre-game uses TT moneyline day-of) | 7 | 3,200 | 0.5 | — |
| TT set winners | 3 / 2 | 1,500 | 0.2 | — |

UTR live is 0.3; UTR day-of has target 250, DF 0.35 and maxSpread 0.07.

### 2. Calibration against what the venue computed for **our own** resting orders

| Basis | Pooled κ = venue $ / model $ [90% CI] | Per-market actual/model, p25 / p50 / p75 | Markets with venue $0 |
|---|---|---|---|
| (A) rows_116, 14 Nov–1 Dec. A row exists, so this is optimistic. 35 non-TT rows. | 0.72 [0.47, 0.97] (non-TT) | 0.20 / 0.79 / 1.92 | 0% by construction |
| **(B) 22–30 Nov, zeros included. 58 non-TT markets. Central.** | **0.29 [0.12, 0.53]** (non-TT) | 0.00 / 0.00 / 0.05 | **74%** |

By family, under basis B:

| Family | κ (B) | Under basis A |
|---|---|---|
| ATP/WTA | 0.004 [0.000, 0.012] | 0.46; 97% of markets paid $0 |
| UTR | 0.125 [0.03, 0.39] | — |
| Doubles | 0.78 [0.35, 1.49] | 0.88 [0.51, 1.28] |

**Calibration error.**
- On pooled tennis, the model and the venue agree within about a factor of 2–3: 0.29 to 0.72, depending on whether zero-paid markets count.
- **Per market the error is an order of magnitude.** The p25–p75 range of actual/model under A spans about 10×, and under B 74% of markets got $0 where the model predicted more than $0.
- **κ is also unstable to the book sample.**
  - Doubles κ (B) moved from 1.71 to 0.78 when the book sample grew from 46 to 148 snapshots. That is because the books come from today while the payments are from November.
  - Table tennis cannot be calibrated this way. Its competition changed. On 2 Dec the TT moneyline touch was about 0.25 shares and the competing score was 1.8–66. Today the median touch is about 2,000 shares. Fitting November payments against today's books gives κ = 80–1,700, which is an artefact.
  - TT families therefore use the pooled non-TT κ as the central value. The TT fit is kept only for the optimistic bound, which is capped at the whole side's pool.

### 3. Inventory loss at size
This uses the recorder tape, 18:00–20:48Z: 248 markets and 371,636 simulated placement rows.

The simulation:
- A maker buy of q shares is placed every 30 s, on each side, at k = 0, 1 or 2 ticks behind the touch.
- **FRONT** means queue ahead = 0.
- **BACK** means queue ahead = the displayed touch (k = 0), or the public-book median depth at that level (k ≥ 1).
- Every taker print at or through our price first consumes the queue ahead, then fills us. A larger order therefore takes more of each sweep. This uses the tape's real sweep sizes rather than a constant per-share adverse selection.
- An order is cancelled when the touch moves 2 ticks away, or after 300 s.
- Loss = −(mid 60 s later − price) × filled shares, per resting hour.

## Results: one side, k = 0, BACK queue, per resting hour of the quote

The full grid, with k = 0/1/2, FRONT and BACK, and settled-value losses, is in `reward_at_size_tables.md`.

| Family | q | Calibrated reward $/h | Fills sh/h | Loss $/h [90% CI] | Net $/h [90% CI] | Optimistic net | Hours to $1 | Capital $ | Minutes to $1 cap |
|---|---|---|---|---|---|---|---|---|---|
| Tennis doubles | 1 | 0.171 | 7.9 | 0.40 [0.10, 0.83] | **−0.22 [−0.61, +0.09]** | +0.18 | 6 | 4.3 | 15.6 |
| Tennis doubles | 10 | 0.822 | 38 | 2.10 [0.59, 4.51] | −1.27 [−3.40, +0.36] | +0.74 | 1.2 | 23 | 3.2 |
| Tennis doubles | 100 | 2.993 | 151 | 11.29 [1.42, 23.07] | −8.29 [−19.9, +1.27] | +3.40 | 0.3 | 124 | 0.8 |
| Tennis ATP/WTA | 1 | 0.0003 | 12 | 0.26 [0.16, 0.42] | −0.26 [−0.41, −0.17] | −0.11 | 3,371 | 6.5 | 10 |
| Tennis ATP/WTA | 100 | 0.017 | 889 | 26.9 | −26.9 | −13.5 | 58 | 489 | 0.1 |
| Tennis UTR | 1 | 0.009 | 9.8 | 0.43 [0.27, 0.65] | −0.42 [−0.65, −0.24] | +0.64 (whole-pool cap) | 110 | 5.3 | 12.5 |
| Tennis UTR | 100 | 0.149 | 546 | 30.7 | −30.5 | −11.9 | 7 | 321 | 0.2 |
| Tennis ITF | 1 | 0.0015 | 16 | 0.65 [0.47, 0.88] | −0.65 [−0.87, −0.47] | −0.42 | 648 | 8.6 | 7.4 |
| TT moneyline | 1 | 0.0001 | 24 | 1.88 [1.54, 2.25] | −1.88 [−2.28, −1.51] | −0.37 | 9,264 | 13 | 4.7 |
| TT moneyline | 100 | 0.011 | 1,065 | 99.7 | −99.7 | −75 | 95 | 611 | 0.1 |
| TT props: totals | 1 | 0.029 | 9.2 | 0.65 [0.49, 0.83] | −0.62 [−0.79, −0.46] | +0.16 (whole-pool cap) | 35 | 5.3 | 12.6 |
| TT props: totals | 100 | 0.090 | 80 | 5.22 | −5.13 | −2.18 | 11 | 94 | 1.4 |
| TT props: set winners | 1 | 0.0002 | 4.8 | 0.16 [0.03, 0.30] | −0.16 [−0.31, −0.04] | +0.17 (markout noise, not reward) | 4,860 | 2.9 | 25 |
| TT props: set winners | 100 | 0.016 | 177 | 2.95 [−5.8, 10.7] | −2.94 [−11.6, +6.2] | +6.0 (markout noise) | 62 | 138 | 0.7 |

Definitions for these columns:
- **Capital** = resting collateral + one hour of accumulated inventory.
- **Minutes to $1 cap** = time until the existing $1 one-sided imbalance cap binds at the measured fill rate. Above roughly q = 2 at mid prices, a single sweep breaches the cap.

### Best size per family
By net $/h and by net per $ of capital per hour, the best is **q = 1 in every family**. The least-negative point is:

| Family | Best point (k, queue) | Net $/h [90% CI] |
|---|---|---|
| ATP/WTA | k=2 FRONT | −0.05 [−0.12, 0.00] |
| Doubles | k=0 BACK | −0.22 [−0.61, +0.09] |
| UTR | k=2 BACK | −0.26 |
| ITF | k=2 FRONT | −0.39 |
| TT totals | k=2 BACK | −0.47 |
| TT moneyline | k=2 BACK | −1.49 |

TT set winners peaks at q=100 k=2: +0.62 [−8.1, +10.9]. The reward there is $0.002/h, so that value is markout noise, not reward.

### Break-even κ
This is the venue/model factor needed to break even, at the most favourable point. Compare it with the central κ.

| Family | Break-even κ | Central κ |
|---|---|---|
| ATP/WTA | 1.23 | 0.004 |
| Doubles | 1.80 | 0.78 |
| UTR | 5.2 | 0.13 |
| TT totals | 8.5 | 0.29 |
| ITF | 114 | 0.38 |
| TT moneyline | 2,531 | 0.29 |

### Adverse selection per filled share rises with size
k=0, BACK, from q=1 to q=100, in c/share:

| Family | q=1 | q=100 |
|---|---|---|
| Doubles | 4.99 | 7.48 |
| UTR | 4.36 | 5.62 |
| ITF | 4.03 | 5.41 |
| ATP/WTA | 2.15 | 3.02 |
| TT moneyline | 7.78 | 9.36 |

P(full fill within 300 s) falls with size: in doubles, 0.28 at q=1 and 0.04 at q=100. The fills a large order does get are mostly sweeps.

### Market ranking
This covers 31 markets that have their own book reading and tape coverage. Three markets have a net CI above zero at some size.

1. **aec-utr-perann-voldar.** Up to +$11/h at q=100. This is entirely a **markout gain** over 0.7 placement-hours: the loss was −$10.8/h and the reward $0.31/h. It is the market's price path, not reward, and we assume no directional skill.
2. **tsc-setkameua-tymole-kovana (TT totals).** +$0.20/h [+0.07, +0.38] at q=100. The reward of $0.24/h is above the loss upper CI of $0.09/h. But the book was at 0.01/0.03, so the market was already essentially decided, and it emptied after one snapshot. Reaching $1 would take about 4 h, against a market life of minutes.
3. **tsc-setkamecz-kubfil-honvla.** +$0.01/h at q=100, with no fills, over 0.19 h.

None of these is a market to act on.

### Two-sided quoting
Two-sided means a YES bid plus a NO bid at the same q. Expected net is additive across the two sides, so it remains the sum of two negative one-sided nets.

Two-sided quoting changes the risk, not the mean:
- Over each market's tape life, 77–93% of tennis fills match, and matched pairs lock about 1.1–1.8 c per pair, which is the spread.
- Residual settlement SD falls 5–12×. For example, ATP q=1 goes from $10.7/h to $0.93/h.
- The residual is what counts against the $1 cap.

Even so, two-sided net at q=1 stays negative:

| Family | Two-sided net at q=1, $/h [90% CI] |
|---|---|
| ATP/WTA | −0.52 [−0.83, −0.34] |
| Doubles | −0.45 [−1.23, +0.19] |
| UTR | −0.84 |
| TT moneyline | −3.76 |

This confirms the history: pairs near 0.9994 add almost nothing. Reward income at size does not change the sign, because the reward does not grow as fast as the inventory loss.

## Practical constraints
- **$1 payout floor.**
  - At the central κ, reaching $1 takes 6 h at q=1 for doubles, and 0.3 h at q=100 (doubles is the only family under 1 h at any size).
  - Every other family needs 7 h to 9,000 h at q ≥ 1.
  - The grouping the floor applies to is not published. If it is per market-day, only doubles at q ≥ 25 would clear it within a match.
- **$1 imbalance cap.** The cap is breached within minutes at any q > 2. Respecting it means q ≤ 2 one-sided. Two-sided quoting keeps the residual about 5–10× smaller, but that is still not enough at q ≥ 10.
- **Capital.** At q=100 a one-side quote ties up $75–$611 per market-hour, and returns −0.02 to −0.16 per $ per hour.

## Extra data that could change the conclusion
1. **Our own credited payments at size.**
   - Today κ comes from about $2 of venue-computed rewards on 1–5 share orders. Nothing has been paid since 26 Nov.
   - Only a bounded, owner-approved probe that rests in doubles at the touch and reads `/v1/incentives/earnings` would measure κ at our size. This is not proposed here.
2. **Contemporaneous books for the payout window.** A read-only recorder change: log the full walk-to-target competing score per eligible market. This would remove the competition-drift error that makes TT uncalibratable.
3. **Longer tape in doubles and UTR.** Doubles currently rests on 2 markets and about 2 placement-hours. A week of tape would show whether the 1.8× break-even gap is real.
4. **The pool-split rule across a programme's markets, and the floor grouping.** If the pool is not split, or is split by fewer markets than κ implies, doubles could cross break-even. The upper end of κ under A (1.28) is still below 1.80.
