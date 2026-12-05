# Sports coverage ranking: soccer, basketball and esports vs tennis and table tennis (5 Dec 2026)

**This is modelling only.** It does not propose, authorise or size any live order. It does not change the recorder. A recorder league change is **proposed only** (see the end) and needs owner approval.

Labels:
- **Rewards are MODELED.** They are not P&L until the venue credits them.
- **Markouts are not P&L.**
- "Settled c/ct" is the settled value of **our** Nov live fills. That is realized trading P&L per contract, excluding rewards.
- RN1's historical results are a **prior only**. They are not an input to any number below.

This report is a companion to `reports/pmus_sports_reward_at_size_20261205.md`. It reuses that report's reward rule, its calibration factor κ, and its tape fill/markout simulation.

Data access: keyless public GETs (`/v2/leagues`, `/v2/leagues/{lg}/events`, `/v1/incentives`, `/v1/markets/{slug}/book` and `/bbo`), plus existing Railway-log evidence. No orders, deploys or Railway config changes.

Code:
- `scripts/l5_sports_eval/coverage_discovery.py` (public slate)
- `scripts/l5_sports_eval/coverage_fetch.py` (incentives, books, bbo)
- `scripts/l5_sports_eval/coverage_ranking.py` (model)

Evidence and full tables: `reports/evidence/sports_coverage_ranking_20261205/`.

## Answer

**No. On reward economics, soccer, basketball and esports do not deserve more observation coverage than tennis and table tennis.**

**No sport is positive at any supported size on the central estimate.** The best size is q = 1 in every sport. Net per hour gets worse as q grows, because both reward share and fills scale roughly linearly in q, so the ratio does not improve.

**The reward channel is smaller in the three candidate sports, not larger.** Calibrated reward per covered hour at q = 1:

| Sport | Calibrated reward $/h at q = 1 |
|---|---|
| tennis | 0.104 |
| table tennis | 0.095 |
| esports | 0.076 |
| soccer | 0.004 |
| basketball | 0.0001 |

The reasons differ by sport:
- **Soccer.** Pools are large ($240–1,220 per programme). But the touch carries 10,000–50,000 shares, so a small quote's share is about 1/20,000.
- **Basketball.** The NBA programme pays $30 against a 90,000-share target. College basketball has no liquidity programme at all.

**Esports is the only candidate with a materially open question.** Its 90% CI reaches +$0.85/h. That upper tail is **not reward-driven**: it requires our maker fills to have *positive* settled value (adverse selection below zero). The reward adds only $0.08–0.26/h.

Basketball's optimistic corner is positive for the same reason: a markout gain, not reward.

## Per-sport ranking (q = 1, one market at a time; rewards modelled and calibrated; not P&L)

Ranked by central net per covered hour.

| Rank | Sport | Net $/h [90% CI] | Realistic net $/day, one at a time [90% CI] | Reward $/day (calibrated) | Frequency: eligible live markets per day (events) | Capacity: coverable h/day one at a time / all eligible market-h per day | Capital $ | Net per $ capital per h | Break-even AS c/share (central / optimistic) | Measured AS c/share |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | tennis | −0.31 [−0.58, −0.07] | **−6.67** [−12.42, −1.44] | 2.24 | 367 (367) | 21.5 / 642 | 6.0 | −0.051 | 0.91 / 3.08 | 3.69 (tape +60 s); 2.93 settled |
| 2 | esports | −0.33 [−4.85, +0.85] | **−6.74** [−99.4, +17.4] | 1.56 | 39 (39) | 20.5 / 78 | 14.8 | −0.022 | 0.27 / 0.93 | 1.46 settled [−0.98, +6.71] |
| 3 | table tennis | −0.43 [−0.67, −0.19] | **−10.06** [−15.60, −4.45] | 2.20 | 339 (339) | 23.2 / 203 | 2.3 | −0.191 | 1.11 / 3.80 | 5.79 (tape); 5.45 settled |
| 4 | soccer | −0.48 [−3.16, −0.04] | **−4.96** [−32.4, −0.39] | 0.04 | 39 (13 matches) | 10.2 / 78 | 2.4 | −0.206 | 0.14 / 0.47 | 18.0 settled (26 contracts) |
| 5 | basketball | −1.23 [−7.95, +1.14] | **−8.28** [−53.6, +7.67] | 0.001 | 3 NBA (3); CBB 0 | 6.8 / 7 | 44.5 | −0.028 | 0.00 / 0.00 | 1.59 settled [−0.56, +3.91] |

How to read the columns:
- **Net per day** uses one market at a time, which is the current discipline. It equals net per hour × coverable hours, where coverable hours is the union of the eligible live windows starting in the next 24 h.
- **Soccer's per-day figure is the least negative only because it has fewer coverable hours.** Per hour it ranks fourth.
- **Break-even AS** is the adverse selection per filled share at which calibrated reward exactly pays for the fills. It is nearly independent of q, because reward and fills both scale about linearly in q at small sizes, so it is the most robust single comparison.

Comparing break-even with measured AS, every sport's measured AS is above even the optimistic break-even, but by different margins:

| Sport | Optimistic break-even (c/share) | Measured AS (c/share) | Measured − break-even (c/share) |
|---|---|---|---|
| tennis | 3.08 | 3.69 | 0.6 |
| esports | 0.93 | 1.46 | 0.5 |
| basketball | 0.00 | 1.59 | 1.6 |
| table tennis | 3.80 | 5.79 | 2.0 |
| soccer | 0.47 | 18.0 | 17.6 |

For soccer, assuming the tennis AS of 3.7 c/share instead still leaves a gap of 3.2.

### Larger sizes

Larger sizes are worse everywhere:
- Tennis at q = 25 is −$8.23/h, with reward $0.45/h against a $8.68/h loss.
- Esports at q = 25 is −$6.78/h.

The full grid for q ∈ {1, 5, 10, 25} is in `reports/evidence/sports_coverage_ranking_20261205/coverage_ranking_tables.md`. Sizes 50 and 100 were evaluated for tennis and table tennis in the companion report and were worse again.

### If every eligible market were covered (concurrency; not current discipline)

These are capacity bounds only. Concurrency is the last stage of the promotion order.

At q = 1, calibrated reward per day summed over all eligible live market-hours:

| Sport | Reward $/day | Net $/day |
|---|---|---|
| tennis | 66.9 | −199 |
| table tennis | 19.3 | −88 |
| esports | 5.9 | −26 |
| soccer | 0.3 | −38 |
| basketball | 0.0 | −8 |

These sums treat each market's pool reading as its own. The pool is actually shared across a programme's markets, so they are upper bounds.

## Per-sport inputs

Snapshot: public slate and books fetched 5 Dec 20:55–21:26Z.

| Sport | Slate markets (36 h) | Live-programme markets | Live programmes: pool $ / target / DF [markets] | Books sampled (eligible, eligible live) | Sides reaching target | Median touch (shares) | Median spread | Trade flow sh/h (median; basis) | Venue-computed $ for us, Nov (rows) / PAID $ / our resting contract-h |
|---|---|---|---|---|---|---|---|---|---|
| soccer | 527 | 48 (EPL, LaLiga, Serie A, Bundesliga team-win and draw only) | epl teamwin 1220/10000/0.3 [8]; laliga, seriea, bundesliga teamwin 485/8000–10000/0.3; draws 240–300 | 40 (15, 8) | 94% | 10,508 | 0.01 | 48,857 (eligible live) | 1.31 (3) / 1.30 / 1.3 |
| basketball | 330 (CBB 128 events) | 9 (NBA only) | nba moneyline 30/90000/0.3 [9] | 33 (9, 0) | 39% | 724 | 0.01 | 96,395 (all sampled live, CBB) | 0.01 (1) / 0.00 / 0.0 |
| esports | 53 | 52 | esports moneyline 64/7500/0.4 [52] | 24 (22, 6) | 69% | 67 | 0.01 | 3,253 (eligible live) | 5.97 (34) / 5.44 / 86.3 |
| tennis | 397 | 384 | itf 40/7500/0.5 [267]; utr 30/500/0.3, maxSpread 0.06 [53]; atp_wta 145/19000/0.3 [44]; doubles 56/4000 [20] | 24 (20, 9) | 92% | 113 | 0.01 | 5,506 (eligible live) | 2.25 (36) / 1.62 / 31.5 |
| table tennis | 410 | 342 | tt moneyline 14/4800/0.5 [342] | 24 (20, 2) | 97% | 5 | 0.01 | n/a (eligible pre-match; tape used) | 9.28 (31) / 8.90 / 24.2 |

What was **actually paid** in Nov, per resting contract-hour (rows_116; conditional on a row existing, so optimistic):

| Sport | $ per resting contract-hour |
|---|---|
| table tennis | 0.38 |
| tennis | 0.071 |
| esports | 0.069 |
| soccer | 1.03 |
| basketball | none paid |

The soccer figure rests on 3 rows; the two Serie A PAID rows have no measured rest time. It is not usable as a rate.

In the 22–30 Nov join (`reports/evidence/sports_winwin_20261205/phase3/reward_join_summary.json`), our resting time earned modelled $0.00 in all of these:
- EPL: 1 market
- LaLiga: 4 markets
- Serie A: 4 markets
- NBA: 15 markets

The cause was competition and target depth.

Our Nov live fills, settled value per contract (c/ct) [90% CI by market bootstrap]:

| Sport | Settled c/ct [90% CI] | Markets | Contracts |
|---|---|---|---|
| tennis | −2.93 [−4.35, −1.76] | 96 | 824 |
| table tennis | −5.45 [−9.07, −2.35] | 53 | 362 |
| esports | −1.46 [−6.71, +0.98] | 29 | 423 |
| basketball | −1.59 [−3.91, +0.56] | 12 | 85 |
| soccer | −18.0 [−44.6, −4.4] | 6 | 26 |

## Method

### 1. Frequency and capacity
- **Slate:** every league on `/v2/leagues`; events not closed and starting within [now − 6 h, now + 30 h].
- **Eligibility:** `/v1/incentives` for all 1,717 slate markets, keeping active `liquidityProgram` periods.
- **Live window lengths are assumptions:**

| Sport | Assumed live window (h) |
|---|---|
| basketball | 2.25 |
| esports | 2.0 |
| soccer | 2.0 |
| tennis | 1.75 |
| table tennis | 0.6 |

- **Coverable hours one at a time** is the union of these windows over eligible live markets starting in the next 24 h.

### 2. Reward
- The venue walk-to-target rule, the same as `reward_at_size.walk`, applied to the current public books of eligible markets.
- It is applied at the touch (k = 0), for both YES and NO sides, over two rounds 10 minutes apart.
- **Decided books are excluded:** mid outside 0.05–0.95.
- **Pre-match books are a proxy** for in-play books. They are scored under the live programme, and used only where fewer than 3 eligible live books were sampled. This applies to basketball (NBA) and table tennis.
- **Calibration:**
  - Central κ is the 22–30 Nov pooled-ex-TT figure, 0.285 [0.118, 0.526].
  - Optimistic κ is the rows-only upper CI, 0.97, capped at the whole side's pool reading.
  - The per-market error is about 10× (companion report).

### 3. Fills

**Tennis and table tennis** use the recorder-tape simulation from the companion report: k = 0, BACK of queue, 300 s life, weighted by resting hours.

**Soccer, basketball and esports** have no tape, so they use a **proxy**:

> fills/h = s × (flow/h ÷ 2) × q ÷ (touch + q)

- Flow is the public `sharesTraded` delta between rounds.
- s is the ratio of tape-simulated fills to the same proxy on tennis and table tennis. The geometric mean is 1.16, but the two values disagree: 0.44 for tennis and 3.05 for table tennis.
- That 7× spread is carried into the CI.
- The basketball flow comes from live CBB, because no eligible NBA market was in play.

### 4. Adverse selection

| Sport | Source |
|---|---|
| Tennis, table tennis | Tape +60 s markout. Our Nov settled fills agree: 2.9 vs 3.7 c for tennis, 5.5 vs 5.8 c for table tennis. |
| Soccer, basketball, esports | Settled value of our Nov live fills. These are small samples: 26, 85 and 423 contracts. |

### 5. Net, capital and CIs

- **Net** = calibrated reward − fills × AS.
- **The CI combines** the κ CI with the loss CI. For tennis and table tennis the loss CI is the tape bootstrap. For the other sports it is the AS CI × the fill-proxy band.
- **Capital** = q × $1 for the two resting bids (YES at p, NO at 1 − p), plus the average carried inventory. Inventory is fills × window ÷ 2 at about $0.50 per share, held to settlement.

## RN1 prior (context only; not used)

RN1's results:

| Sport | RN1 result |
|---|---|
| esports | +3.1% |
| soccer/other | +1.23% |
| basketball | +1.0% |
| tennis | −0.90% |

No CI excludes 0.

Our own evidence orders esports least bad on settled fills (−1.46 c/ct, CI reaching +0.98), which agrees in direction with that prior. But the prior is about RN1's own fills and execution. It says nothing about reward accrual, which is the channel modelled here. It does not change the answer.

## Recorder league change: PROPOSED ONLY (needs owner approval; not made)

A read-only recorder league change **would be needed** to close the main remaining uncertainty for esports, and secondarily soccer. That uncertainty is fill rate and adverse selection measured on the tape instead of a proxy and 26–423 settled contracts.

The proposal is to append these to the existing value of the recorder's `PMUS_WS_LEAGUES` env var. Its current value was not read.
- **Esports:** `cs2`, `valorant`, `dota2`, `cod`, `lol`. 52 of the 53 esports slate markets carry the live programme. `lol` had no events on this slate.
- **Soccer, optional and lower priority:** `epl`, `lal`, `sea`, `bun`. These are the only soccer leagues with a programme; the other 479 of 527 soccer markets are ineligible.
- **Basketball: not recommended.** College basketball has no programme. NBA has 9 markets per day at a 90,000-share target, and the model gives $0.001/day.

This is a recorder config change, so it needs owner approval. The change itself is not a decision to trade. If approved, it would yield esports tape markouts and queue fills comparable to the tennis and table tennis numbers above within about one esports slate day (about 39 markets).

## What would change the conclusion

1. **Esports tape.** This is the recorder change above. Esports flips to positive only if its tape AS at the touch is ≤ 0.27 c/share (central κ) or ≤ 0.93 c/share (optimistic κ), at fill rates near the proxy. Its settled AS is 1.46 c with a CI reaching −0.98.
2. **A credited reward for a sport.** Any payout since 26 Nov, from venue reward rows. That would re-fit κ, which is currently 0.29 central with about 10× per-market error.
3. **Soccer AS on deep books.** Break-even needs ≤ 0.47 c/share even optimistically. That is below one tenth of a tick at the touch, so this is unlikely to change.
4. **Programme changes.** For example, a CBB programme, a lower NBA target, or a smaller target on soccer. Each would move reward per share by orders of magnitude, so re-run `coverage_ranking.py` on a fresh slate if `/v1/incentives` changes.
