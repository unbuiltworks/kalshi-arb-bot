# Soccer integration for the trading-first controller — 29 Nov 2026

**Integration: complete in code, default OFF. Validation verdict: FAIL for every league. Do not set `PMUS_RN1_SOCCER=1`.**

DEV branch `dev/l5-soccer-integration` only (on Release C, `4bf99cc6d`). Nothing is deployed, armed or submitted.

Every P&L figure below is THEORETICAL and PRE-REWARD: recorded books, modelled fills, public settlement prices. None is submitted, filled, settled or realized.

## Verdict in brief

- The integration gaps named on 28 Nov are closed and tested: three-way guard, one leg per market with a verified settlement basis, verified league and team code tables with name and kick-off checks, international book as the sole fair.
- The economics did not change. On 62.2 market-hours of tape (46.1 in play, 18 matches, 50 settled outcome markets) trading-first at the 2c edge filled **0 times at both fill models**.
- No policy inside the existing limits makes it trade profitably. The only extra fill any variant produced was one adverse fill (−$1.38, 60 s markout −31.5c).
- The reason is quantified: the highest bid that still has the 2c edge sits two or more ticks behind the US best bid in 78.6% of frame-sides. When the market does come down to it, the fair had already left in 97.5% of cases.
- Lowering the edge is not supported. At 1c and 0c the replay reproduces the baseline's three fills, all losing, in both out-of-sample halves that traded.

## 1. What is implemented

All of it is reached only with `PMUS_RN1_SOCCER=1`. With the flag off no decision path imports the new module and soccer behaves as on Release C.

| gap | where | what it does |
|---|---|---|
| (a) three-way guard | `src/pmus_soccer_integration.py::three_way_guard`, `BreakHold`; engine `rn1_soccer_three_way` | One verdict for home, draw and away. Refuses all three legs when a leg is missing, stale (older than the guard's age limit, 20 s), crossed, wider than 5c, or the three mids are off 1 by more than 0.04. The refusal is held 30 s after the last failure. |
| (a) binds the baseline too | `IntlGuard.three_way_check` hook, set by the engine | Before, an inconsistent sum stopped only the trading-first fair. Now the per-market guard refuses and pulls opening bids of every leg of the match as well. |
| (a) never unguarded | engine main opening site | An allowlisted soccer market does not open when the international guard is not configured. |
| (b) settlement basis | `settlement_basis`, `intl_settlement_ok` | Read from each market's own record on both venues. Anything not verified is refused. |
| (b) one leg per market | `leg_of`, `event_legs` | Slug suffix, long-side team abbreviation and question must agree. A match is exactly three markets, one per leg, same kick-off. |
| (c) code tables | `LEAGUE_CODES` (55 leagues), `TEAM_CODES` (102 entries), `scripts/pmus_soccer_alias_build.py` | Built from the live slates of both venues, 28 Nov – 7 Dec. |
| (c) matching | `resolve_three_way_strict`, `names_match`, `pair_teams` | League allowlist, translated slug, whole-word name matcher with accents folded, one-to-one pairing, kick-off within 300 s. |
| (d) fair source | engine `rn1_soccer_prob` | The international book is the only fair needed. The sportsbook fair is used only if `PMUS_SHARP_SOCCER=1`, only pre-game, only when a leg is simply missing. |

### Three-way guard on the recorded breaks

Replayed frame by frame over all tapes (74,529 leg-frames):

| | 28 Nov gate | integration gate |
|---|---|---|
| frames granted a fair | 60,018 (80.5%) | 52,812 (70.9%) |
| refused: leg wide | — | 5,364 |
| refused: hold after a break | — | 9,280 |
| refused: sum inconsistent | 1,679 | 46 (the rest are now caught earlier as wide legs) |
| frames with the international mid 5c or more from the US mid that still had a fair | 555 | 127 |
| of those, US spread 2c or less | 14 | 1 |
| largest gap between the two venues on a frame granted a fair | 0.41 | 0.135 |

The 0.27 and 0.48 breaks are refused: a break is a pulled book side, so the leg is wide before its mid is wrong. The frame where three wide legs summed to 0.97 and passed the sum check alone is now refused as a wide leg.

What the guard cannot remove is a true goal lead. The one remaining tight-book frame is the international book moving first on a real goal, inside the 10 s settling window.

### Settlement rules, as the venues state them

Read from the public market records (600 US outcome markets, 1,050 international ones on the live slates):

| rule | US venue | international venue |
|---|---|---|
| basis | "the winner at the end of 90 minutes plus stoppage time" | "only the outcome within the first 90 minutes of regular play plus stoppage time" |
| extra time, penalties | never counted; any market mentioning them is refused | same |
| draw | "the market will settle to Tie": draw market YES, both team markets NO (confirmed by the 4 recorded draws: draw leg settled 1, team legs 0) | draw market Yes, team markets No |
| postponed beyond 48 hours | settles at the **last fair market price** | every leg resolves **No** |

The postponement rules differ. On a postponement the three international mids fall together, their sum leaves 1 and the guard refuses the match, so no fair is taken from it. An existing position would settle at the US venue's last fair price, not at zero.

599 of 600 US markets carried exactly the verified text. One listed its outcomes as `["No","Yes"]` (`atc-epl-ful-bor-2026-11-29-ful`) and is refused, which refuses that match.

### League and team mapping on live slates

The two venues use the same team names but different codes: US `epl-ars-mnc` is international `epl-ars-mac`; US `lg1` is international `fl1`. The 28 Nov resolver required identical slugs.

| | 28 Nov resolver (same slug) | strict resolver |
|---|---|---|
| matches with all three legs mapped, 28–30 Nov slate | 39 of 200 | — |
| matches with all three legs mapped, 28 Nov – 7 Dec slate | — | 295 of 451 |
| legs mapped / distinct international tokens | — | 885 / 885 (one-to-one) |

Refusals on the week slate, per leg: 351 no international event (mostly not yet listed), 105 league not in the table, 3 kick-off mismatch (a women's qualifier listed two hours apart), 5 name mismatch. Kick-off times were identical to the second in all 186 matches paired on the 28–30 Nov slate.

Majors, 28 Nov – 7 Dec: epl 22 of 26, lal 13 of 16, sea 11 of 14, bun 10 of 12, lg1 9 of 12, ligpor 8 of 12, ere 4 of 5, bel1 4 of 4, lmx 4 of 4. The misses are 5–6 Dec fixtures with no international event yet, the `["No","Yes"]` market, and AZ: a two-letter name never matches by words, so AZ matches are refused.

A table entry cannot create a mapping by itself. Every resolution re-checks names and kick-off against the live records.

### Sportsbook soccer keys

- The odds provider is unreachable from this sandbox: the egress proxy refuses both `api.the-odds-api.com` and the provider's documentation site (CONNECT 403), and no `ODDS_API_KEY` is present.
- The ten keys in `SOCCER_KEYS` and the feed-side club spellings in `CLUB_ALIASES` therefore remain UNVERIFIED. Nothing in code or config contradicts them, and nothing confirms them.
- Soccer does not depend on it. With `PMUS_SHARP_SOCCER=0` (default) the international book is the sole fair and `rn1_has_independent_fair` is satisfied by the mapped token.

## 2. Validation

### Tapes

Twelve slices, 28 Nov 13:44Z to 29 Nov 02:12Z, 3 s cadence, both venues. 52 outcome markets, 18 matches, all closed with a settlement; 50 replayed (two dropped as post-match books). The 28 Nov report had five slices and 21.6 market-hours.

| league | matches | market-hours | in play | note |
|---|---|---|---|---|
| bel1 | 3 | 18.8 | 14.1 | |
| ecu1 | 3 | 14.0 | 10.9 | |
| ere | 2 | 10.5 | 9.0 | |
| sea | 3 | 8.8 | 5.7 | |
| epl | 1 | 4.1 | 4.1 | |
| bun | 2 | 2.9 | 0.0 | pre-game only |
| swe2 | 2 | 1.6 | 0.8 | not in the verified table |
| lal | 1 | 1.4 | 1.4 | mostly half-time |
| bra | 1 | 0.1 | 0.1 | last minutes only |

### Result per league

Baseline = production quoting with the integration guard. Trading-first = edge 2c, hedge give 1c, integration gate. Fills / trading P&L.

| league | baseline, touch | baseline, through | trading-first, touch | trading-first, through | verdict |
|---|---|---|---|---|---|
| bel1 | 1 / −$0.52 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL |
| ecu1 | 0 / $0 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL |
| ere | 0 / $0 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL |
| sea | 0 / $0 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL |
| epl | 2 / −$2.10 | 1 / −$1.40 | 0 / $0 | 0 / $0 | FAIL |
| bun | 0 / $0 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL (no in-play tape) |
| lal | 0 / $0 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL (1.4 hours) |
| swe2 | 0 / $0 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL |
| bra | 0 / $0 | 0 / $0 | 0 / $0 | 0 / $0 | FAIL (no tape) |
| lg1, ligpor, lmx, eflch, mls, others | — | — | — | — | FAIL (never recorded) |
| **all** | **3 / −$2.62** | **1 / −$1.40** | **0 / $0** | **0 / $0** | **FAIL** |

A league fails for one of two reasons: it traded nothing, or what it traded lost. No league has a positive settled result at either fill model.

The integration guard did not prevent the three baseline fills. All three happened with a consistent three-way sum; they are fills the guard was late for, not bad fairs. No pair was completed.

### Where a 2c-edge bid would sit

Over 82,778 frame-sides with a granted fair, an open two-sided US book and a production quote inside the 0.20–0.92 band. `p*` is the highest bid that still has the 2c edge, `floor(fair − 0.02)`.

| position of `p*` against the US best bid | share |
|---|---|
| at or above the best bid | 2.7% |
| one tick behind (the only case in which trading-first quotes) | 18.6% |
| two ticks behind | 70.1% |
| three or more ticks behind | 8.5% |

With a 1c spread and equal mids on both venues the fair is half a tick above the bid, so `p*` is two ticks behind. That is the normal state.

| league | frame-sides | `p*` in the quoting slot | US size at the touch (median) | ask reaches `p*` within 300 s, touch / through | bid still resting at the reach | markout 60 s after the reach |
|---|---|---|---|---|---|---|
| bel1 | 25,737 | 20.6% | 2,329 | 5.2% / 3.1% | 8 of 1,343 | −4.5c |
| ecu1 | 18,310 | 34.2% | 2,192 | 6.9% / 3.7% | 32 of 1,257 | −4.1c |
| ere | 11,062 | 16.8% | 2,664 | 11.6% / 10.0% | 7 of 1,287 | −7.9c |
| sea | 9,677 | 16.1% | 16,575 | 5.2% / 2.4% | 4 of 499 | −1.7c |
| bun | 6,776 | 8.4% | 36,424 | 0% / 0% | — | — |
| epl | 6,515 | 15.9% | 17,331 | 26.0% / 16.9% | 104 of 1,696 | −3.2c |
| lal | 2,795 | 13.6% | 29,359 | 6.4% / 3.0% | 0 of 180 | −1.1c |
| swe2 | 1,906 | 37.0% | 881 | 3.0% / 2.3% | 0 of 58 | −11.1c |
| **all** | **82,778** | **21.4%** | | **7.6%** | **155 of 6,320 (2.5%)** | negative in every league |

- **Pre-game the market never reaches `p*`.** 0 reaches in 33,805 pre-game frame-sides across all leagues.
- **In play it reaches `p*` only when the price is running.** 6,320 frame-sides had a reach within five minutes. In 6,165 of them the international fair, 3 s before the reach, no longer gave 2c, so the edge rule had already withdrawn the bid.
- **The 155 are frame-sides, not events.** One move is counted from every frame in the five minutes before it; the 155 are a handful of moves. After the settling window, the pauses and the hold, the replay turns them into one fill.
- **Reaches are adverse.** The 60 s markout after a reach is negative on average in every league, and negative in 60–100% of reaches.
- **Draw leg.** No different: `p*` was in the quoting slot in 0–33% of draw frame-sides against 13–51% for team legs, with similar reach rates. The draw-only run filled nothing.

### Policies inside the existing limits

All keep the 2c edge, the clip size, the per-market and unpaired caps, the price band and a minimum depth of one tick. Fills / P&L, touch then through.

| policy | touch | through |
|---|---|---|
| trading-first as shipped | 0 / $0 | 0 / $0 |
| rest at `p*` however deep (fair-peg) | 1 / −$1.38 | 0 / $0 |
| quote deeper during a jump or volatility pause instead of pulling | 0 / $0 | 0 / $0 |
| fair-peg and deeper-in-pause | 1 / −$1.38 | 0 / $0 |
| fair-peg, pauses off entirely | 1 / −$1.38 | 0 / $0 |
| fair-peg, draw legs only | 0 / $0 | 0 / $0 |
| fair-peg, team legs only | 1 / −$1.38 | 0 / $0 |
| fair-peg, pre-game only | 0 / $0 | 0 / $0 |
| fair-peg, in play only | 1 / −$1.38 | 0 / $0 |
| fair-peg, favourite side only | 1 / −$1.38 | 0 / $0 |
| fair-peg, no bid into a falling side | 1 / −$1.38 | 0 / $0 |

The one fill is the same in every row: `epl-ips-ast` Aston Villa YES at 0.69 at 18:44:11Z, 27 s before the international book showed 0.38/0.39. Match drawn. Fair-peg rested $70.67 of bids on average to get it, against $8.74 for trading-first as shipped.

Outside the limits, for diagnosis only and not recommended:

| run | touch | through |
|---|---|---|
| edge 1c | 3 / −$2.62 | 1 / −$1.40 |
| edge 0c | 3 / −$2.62 | 1 / −$1.40 |
| at the touch (depth 0), edge 2c | 2 / −$0.98 | 0 / $0 |

Out of sample (matches split alternately into two halves): at 2c both halves fill nothing. At 1c and 0c half A is 1 fill, −$0.52 (touch) and none (through); half B is 2 fills, −$2.10 (touch) and 1 fill, −$1.40 (through). There is no half and no fill model in which a lower edge has a positive settled result, so the 2c edge stays.

## 3. Verdict: FAIL

The gate is the same as on 28 Nov: on the order of 100 settled fills per policy, over at least 20 full matches in the candidate leagues, with a positive settled result at both fill models. The evidence is 0 trading-first fills and 3 losing baseline fills.

More tape under the same rules will not change this. Tripling the market-hours added no fill, and the decomposition says why: a passive bid with a 2c edge is filled only by a move the international book has already priced.

## 4. Flags

Leave everything off. For reference, a later PASS would need:

| variable | value | note |
|---|---|---|
| `PMUS_RN1_SOCCER` | `1` | turns on everything in section 1, including the strict resolver |
| `PMUS_RN1_SOCCER_LEAGUES` | for example `sea,epl` | strict allowlist; empty = none. In strict mode the resolver maps these leagues without repeating them in `PMUS_TWO_SIDED_INTL_THREE_WAY` |
| `PMUS_TWO_SIDED_INTL_GUARD` | `1` | required: an allowlisted soccer market never opens without it |
| `PMUS_RN1_TRADING_FIRST` | `1` | the trading-first controller |
| `PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS` | add the leagues | only if `PMUS_TWO_SIDED_STRICT_SPORTS=1` |
| `PMUS_SHARP_SOCCER` | `0` | stays off until the odds provider is verified |

Tunable, with their defaults: `PMUS_RN1_SOCCER_SUM_TOL` 0.04, `PMUS_RN1_SOCCER_MAX_LEG_SPREAD` 0.05, `PMUS_RN1_SOCCER_BREAK_HOLD_S` 30, `PMUS_RN1_SOCCER_START_TOL_S` 300. No existing limit was changed.

## 5. Remaining blockers

1. **Expectancy (the real one, not external).** No rule set inside the current limits produces a non-adverse fill on soccer. Soccer stays off until a settled, both-fill-model result says otherwise. Changing the edge, the depth or the venue role is an owner decision this evidence does not support.
2. **Odds provider (external, not blocking).** `api.the-odds-api.com` is not reachable from the sandbox and no key is present. Verifying `SOCCER_KEYS` and the feed spellings needs one coverage read from a host that can reach it. Soccer does not depend on it.
3. **Thin evidence per league (time).** epl has one match, lal 1.4 hours, bun no in-play frame, and lg1, ligpor, lmx, eflch and mls none. A recorder was restarted at 01:53Z on a 29–30 Nov slate (39 matches that share a slug on both venues: sea 6, bra 6, par1 6, lal 4, ere 4, bel1 4, uzb1 4, epl 3, bun 1, ecu1 1) and runs until about 07:50Z on 30 Nov. Re-run the command below on its tapes. Expect the same answer.

Open point from 28 Nov, now checked against settlements: the US text says a tied match "will settle to Tie", which is read as NO on a team market. In the 16 recorded matches with all three legs settled, exactly one leg settled YES. In the 4 draws the draw market settled at 1 and both team markets at 0. The venue's text still does not spell this out for a YES/NO instrument.

## Files

- `src/pmus_soccer_integration.py` — guard, settlement basis, leg mapping, tables, strict resolver (added to the Dockerfile and `railway.json`)
- `src/pmus_sports_two_sided.py`, `src/pmus_sports_xv.py` — wiring under `PMUS_RN1_SOCCER`
- `src/pmus_directional_backtest.py` — offline knobs: require-mode guard, fair-peg, depth
- `scripts/pmus_soccer_alias_build.py` — rebuilds the tables from the live slates
- `scripts/pmus_soccer_validate.py`, `scripts/pmus_soccer_replay.py` — validation and the integration gate
- `tests/test_l5_soccer_integration.py` (43 tests), `tests/test_l5_soccer_replay.py` (12)
- `analysis/l5/sports/soccer/SOCCER_VALIDATE_20261129.{txt,json}` — every run, fill, decision count and the decomposition
- `analysis/l5/sports/soccer/soccer_alias_table_20261129.json` — the 299 paired matches behind the tables
- `analysis/l5/sports/soccer/soccer_strict_resolution_20261129.json` — resolver coverage by league
- `analysis/l5/sports/soccer/soccer_market_meta_20261129.json` — settlements used

Reproduce: `python3 scripts/pmus_soccer_validate.py <tapes>/cross_venue_*.jsonl --meta <meta.json> --out <prefix>` (about six minutes). Rebuild the tables: `python3 scripts/pmus_soccer_alias_build.py --fetch <start> <end> --out <provenance.json> --write-module`.
