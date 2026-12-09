# PMUS sports cross-market (combinatorial) arbitrage, first measurement (2026-12-09)

READ-ONLY research. I used only public, keyless gateway GETs. No order was placed, nothing was deployed, and no account data was read. Labels: **public displayed books, modelled taker execution, nothing submitted.**

## Sources (verified 2026-12-09)
| Source | Status | What it says |
|---|---|---|
| Dagstuhl LIPIcs.AFT.2025.27 | **Not reachable.** `drops.dagstuhl.de` is outside this session's network allowlist. | I read the arXiv version instead: 2508.03474, "Unravelling the Probabilistic Forest: Arbitrage in Prediction Markets" (Saguillo, Ghafouri, Kiffer, Suarez-Tangil, 2025). It defines two kinds of arbitrage on Polymarket. Market Rebalancing works within one market or condition. Combinatorial works across markets. The abstract gives a "realized estimate of 40 million USD of profit extracted". |
| arXiv 2610.23517 | **Exists.** "Combinatorial Arbitrage in Prediction Markets", Shi & Zhai, v1 16 Oct 2026, v4 25 Oct 2026. | Prices outside the convex hull of admissible payoff vectors allow arbitrage, and integer programming finds the portfolios. The relations are mutual exclusion, partition, implication and conjunction, mostly from sports and crypto contracts. Data: international Polymarket only, 23 Jun–3 Aug 2026; PMUS is not mentioned. The idealised arbitrageur earns "3.5% a week" on about $11.1M of peak capital, roughly $2.5M in total. Median window life is 2.9 s for venue-asserted relations and about 31 s for semantically inferred ones. The paper acknowledges leg risk; with a 1 s delay, about 79% of the profit is kept. The authors call these upper bounds. |
| github.com/RasmusCodes/prediction-markets | **Exists.** MIT licence, read-only lab. | It has an LP Dutch-book scanner (`pmkt/strategies/arbitrage.py`). Its reported finding: "executable violations in under 1% of snapshots on complete Kalshi sets, gone in ~14 s". **None of its code is reused here.** |

## PMUS structure found
- **Event grouping.** One event per game (`/v1/events/slug/<game>`), and that detail carries every market. The listing embeds only the moneyline. Each market's `bestBidQuote` and `bestAskQuote` come with the detail, so one GET gives the touch for a whole game. Depth comes from `/v1/markets/<slug>/book`, which is public.
- **Market count per game.** An NBA game has about 720 markets: moneyline, about 34 full-game spreads, about 31 totals, about 38 team totals, 10 winning-margin bands (`wm-<team>-1-5 … 21p`), and quarter and half lines, period winners, race-to, overtime and player props. NFL has about 700, mostly props. CBB has about 60–80, mostly full-game spreads and totals. NHL has about 175, of which only about 27 are full-game score markets.
- **Settlement text (exact).** Every full-game moneyline, spread, total, team total and margin says "Overtime is included if played". For NHL the text says "If a shootout determines the winner, the shootout will count as one goal for the winning team", and the moneyline says "Overtime and any shootout are included". CBB and NFL moneylines say "If the game ends in a tie, the market will settle to $0.50". Spreads and totals are half-point lines only, so pushes are impossible.
- **Void.** Postponed beyond 48 h, suspended or cancelled games settle **each market at its own "last fair market price"**. That is venue discretion, so no portfolio is riskless in the void state (probability about 10⁻³). This dependence on rule interpretation is flagged and not modelled.
- **Venue mechanics.** One instrument per market. Buying NO means selling the instrument at the bid, and opposite-side buys net at fill. Positions are fully collateralised with no offset relief: capital = Σ leg cost.
- **Fees.** The API taker fee is 0.0695·C·p(1−p); markets show `feeCoefficient` 0.11, the app Tier-1 rate. The 70% API rebate and maker rebates are **not** counted. Minimum quantity is 0.01 contracts and the tick is $0.01.
- **Same-market rebalancing.** It is structurally absent. YES-ask + NO-cost = 1 + spread + fees, so only a crossed book could be an arb. I saw **0 crossed books in 1,465 event snapshots.**

## Model (`xarb.py`)
- **Legs are exact predicates on the final score (h, a).** Admitted families: moneyline (with tie value), spread, total, team total and NBA winning margin. Spreads and totals use `src.pmus_market_types.classify`, which checks the line carriers, half-point lines and the text. Period markets, props, race-to and overtime markets are refused, because they need state variables beyond the final score. The "settles to Tie" wording on binary period winners is also ambiguous.
- **States.** I enumerate (h, a) up to a proven bound of 2C+4, where C is the largest threshold (the completeness test is in the tests file), and de-duplicate by payoff signature.
- **LPs** (scipy HiGHS).
  - Touch LP: the best minimum payout per $1 of cost.
  - Depth LP: one variable per displayed price level, capped by its quantity, maximising the guaranteed $ profit.
- **Leg risk.** `leg_risk` gives the worst settlement P&L if one market's legs fail to fill, and the worst case when only one leg fills.
- **Scanner (`scan.py`).**
  - Rate: 1.2 GET/s.
  - Coverage: every basketball, football and hockey game from start−6 h to start+60 h.
  - When the touch LP is positive, it reads the books of the legs the LP uses **at the same moment** (parallel burst, receive skew recorded) and solves the depth LP.
  - It re-reads every 20 s, up to 6 times, to measure how long the opportunity lasts.
  - There are no crypto reads in the loop.
- **Tests.** `tests/test_xmarket_arb.py`, 10 tests.

## Results: two scans, 01:20–02:47Z on 9 Dec, 1.4 h, 1,465 event snapshots, 123 games
Raw aggregates are in `results/SCAN{1,2}_*.json`.
- **Coverage.**
  - Admitted legs per game: median 53, max 114 (NBA).
  - Games scanned: about 70% CBB, 20% NHL; plus WCBB, CBA, EuroLeague, NBA (2 games tonight) and NFL (pre-game).
- **Touch LP over spreads, totals, team totals and moneyline only (every non-NBA game).** **Never positive.** The 90th-percentile best portfolio still costs 1.2% more than its guaranteed payout, so the ladders are coherent at the touch.
- **Positive opportunities.** 15 snapshots (about 1%), all in **2 NBA games**, and every one uses the **winning-margin bands**. Example: YES SA −10.5 @0.47–0.48 + NO "SA by 11–15" @0.22 bid + NO SA −15.5 / "16–20". There were **no theoretical-only opportunities**: the book check confirmed every touch-positive one within a 0.25–0.35 s read skew.
- **Size and profit.**

  | Measure | Value |
  |---|---|
  | Touch edge | 0.8%–6.2% |
  | Executable profit per opportunity, median | $0.0013 |
  | Executable profit per opportunity, maximum | $0.025, on $1.00 of capital |
  | Limiting factor | the margin-band bids hold 0.01–0.06 contracts (dust) |

- **Persistence.** Rechecks still found the opportunity alive at about 85–127 s (median 126 s in scan 1), and it lasted across 2–3 consecutive sweeps of about 5 min each. It persists because nobody bothers with it at this size.
- **Leg risk.** If only one leg fills, the worst case is −$0.04 to −$0.30 on the same tiny size. That is the full cost of a naked directional leg.
- **$/day (modelled, not realized).** Scan 1: $0.69 a day. Scan 2: $1.30 a day. That is about **$1/day**, against a $480/day target.

## Go / no-go: **NO-GO as a standalone strategy**
1. Full-game spread, total and moneyline ladders on PMUS were not arbitrageable at the touch in 1.4 h across about 120 games.
2. The only real inconsistency is in thin NBA winning-margin bands. It is executable only at dust size, worth about $0.001–0.025 per episode.
3. Same-market rebalancing cannot exist without a crossed book, and I saw none.

Caveats: this is one evening with only 2 NBA games, no NFL game in play, taker-only execution, and period markets and props excluded.

**Next executable action** (offline, no deploy). Reuse `xarb.depth_arb` and `payoff_by_state` as a **consistency check inside the existing Win-Win payoff-vector evaluation** (`src/sports_winwin_maker.py` / `src/l5_sports_winwin_controller.py`). There it should flag a maker quote on a margin band or spread that a related market already makes dominated, because cross-market inconsistency is a pricing input for maker quotes, not a taker strategy. Re-run `scan.py` on an NBA/NFL Sunday slate before closing the question fully. Going live would need multi-leg simultaneous taker execution with an abort when a leg misses, and owner approval for an exact SHA. None of that is justified by about $1/day.
