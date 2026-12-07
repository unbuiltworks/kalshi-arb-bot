# PMUS all-market-types catalog and adapter design (OFFLINE)

Script: `market_type_catalog.py`; output: `catalog_result.json`.
Inputs: a public slate snapshot (12,161 contracts, 7 Dec) and active incentive programmes.
No Railway, no orders, live-probe scope unchanged, 16-seat cap unchanged.

## Inventory by type

| type | contracts | events | quoted | median spread | live | reward windows (pool $) | FV support | status |
|---|---|---|---|---|---|---|---|---|
| moneyline | 2753 | 2753 | 1814 | 0.09 | 24 | 200 ($1300, all WCBB) | 0.79 (weighted) | **eligible** |
| drawable (soccer 3-way, chess, efootball) | 1323 | 441 | 1087 | 0.03 | 6 | 0 | 0.14 | research: needs 3-way adapter |
| futures | 8066 | 519 | 4703 | 0.01 | 0 | 0 | 0 | excluded: no independent FV, long horizon, capital lock |
| spreads | 8 | 4 | 0 | - | 0 | 0 | 0 | excluded: stale esports, no quotes |
| totals | 10 | 5 | 0 | - | 0 | 0 | 0 | excluded: stale esports, no quotes |
| props | 1 | 1 | 0 | - | 0 | 0 | 0 | excluded: stale, no quotes |

Moneyline breakdown by subtype (contracts):

| subtype | contracts |
|---|---|
| basketball | 1330 (WCBB 551, CBB 541, NBA 98) |
| tennis | 838 (UTR 465, ITF 236, ATP 91 + ATP Challenger 46) |
| table tennis | 369 |
| esports | 53 |
| NFL/CFB | 45 |
| NHL/AHL | 35 |
| darts | 30 |
| cricket | 12 |
| UFC/boxing | 15 |

Notes:
- **Reward eligibility:** the only active programmes are `wcbb_moneyline_day_of` and `wcbb_moneyline_live`. They cover 100 markets each, with a maximum spread of 0.03 and a target size of 1000. Other types currently pay nothing.
- **FV score definition:** the score is engine source coverage per sport.
  - 2 means a Kalshi series plus an intl mapping (NBA, NHL, NFL, CFB, CBB, ATP, MLB).
  - 1 means intl or sportsbook only (WCBB, major soccer, ITF, WTA).
  - 0 means none (UTR, table tennis, esports, darts, cricket).
  - The per-sport table is static and drawn from the current source code. Live mapping rates still need to be measured from the RC5.1 deployment.
- **Correlation grouping:** use event id. Moneyline contracts are 1 per event. Drawable events have 3 legs that are mutually exclusive, and a cap must apply per event, not per contract. Futures should be grouped by series.
- **Events vs contracts:** moneyline 2753/2753, drawable 1323/441, futures 8066/519.

## Ranking (FV support x reward coverage x quoted depth)

1. **Moneyline, score 0.038.** Within moneyline: WCBB (rewards plus intl FV), then CBB, NBA and NHL (FV 2, no rewards now), then ATP/Challenger, then ITF.
2. **Drawable, score 0.** It has depth but no rewards and almost no FV. Research only.
3. **Futures, spreads, totals and props, score 0.** Excluded.

## Adapter design (one shared controller)

The controller stays the same: one L5 sequence (OPEN, EXTEND, COMPLETE), the floor guard, the seat cap and the risk caps. Each type plugs in an adapter with these methods:
- `legs(event)`: the tradeable contracts and how they are complementary.
  - Binary types: YES/NO of a single contract.
  - Drawable: three legs; a pair is defined as a complete basket whose sum is ≤ the cap.
- `fair(event, t)`: an independent band with its age, or None. None means the type is not eligible for execution.
- `settle(contract, outcome)`: payout semantics.
  - Push or void rules for spreads and totals.
  - The draw leg for drawable.
  - Retirement or walkover rules for tennis.
- `group(event)`: the correlation key used for exposure caps.
- `reward(contract)`: the active programme, its maximum spread and target size. Accounted separately and never used to justify a trade.

Phasing:
- **Moneyline adapter:** exists today.
- **Drawable adapter:** next, and offline only. It needs a basket pair-cost and a 3-way fair, from intl 1X2.
- **Others:** no adapter until quotes, rewards and an independent FV exist.

Execution remains limited to supported types, and the probe scope is unchanged.
