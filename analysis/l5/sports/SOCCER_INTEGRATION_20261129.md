# Soccer integration for the trading-first controller — 29 Nov 2026

**Integration: complete in code, default OFF. Settled validation gate: still FAIL for every league (section 3). Update 29 Nov 14:10Z (section 9): under the queue fill model the shipped rule has a few fills with positive markouts, which meets the "not worse than moneylines" bar on thin evidence; a bounded probe packet is in section 9.4. Do not set `PMUS_RN1_SOCCER=1` without that authorization.**

DEV branch `dev/l5-soccer-integration` only (on Release C, `4bf99cc6d`). Nothing is deployed, armed or submitted.

Every P&L figure below is THEORETICAL and PRE-REWARD: recorded books, modelled fills, public settlement prices. None is submitted, filled, settled or realized.

## Verdict in brief

- The integration gaps named on 28 Nov are closed and tested: three-way guard, one leg per market with a verified settlement basis, verified league and team code tables with name and kick-off checks, international book as the sole fair.
- The economics did not change. On 62.2 market-hours of tape (46.1 in play, 18 matches, 50 settled outcome markets) trading-first at the 2c edge filled **0 times at both fill models**.
- No policy inside the existing limits makes it trade profitably. The only extra fill any variant produced was one adverse fill (−$1.38, 60 s markout −31.5c).
- The reason is quantified: the highest bid that still has the 2c edge sits two or more ticks behind the US best bid in 78.6% of frame-sides. When the market does come down to it, the fair had already left in 97.5% of cases.
- Lowering the edge is not supported. At 1c and 0c the replay reproduces the baseline's three fills, all losing, in both out-of-sample halves that traded.
- Follow-up (sections 6–8): the failure is classified per league, the mapping problems are fixed (378 of 453 matches now map, every major league in full), and seven candidate remedies were replayed. None is positive at both fill models out of sample, so none is implemented as trading behaviour. A default-off admission filter and monitor were added instead.

## 1. What is implemented

All of it is reached only with `PMUS_RN1_SOCCER=1`. With the flag off no decision path imports the new module and soccer behaves as on Release C.

| gap | where | what it does |
|---|---|---|
| (a) three-way guard | `src/pmus_soccer_integration.py::three_way_guard`, `BreakHold`; engine `rn1_soccer_three_way` | One verdict for home, draw and away. Refuses all three legs when a leg is missing, stale (older than the guard's age limit, 20 s), crossed, wider than 5c, or the three mids are off 1 by more than 0.04. The refusal is held 30 s after the last failure. |
| (a) binds the baseline too | `IntlGuard.three_way_check` hook, set by the engine | Before, an inconsistent sum stopped only the trading-first fair. Now the per-market guard refuses and pulls opening bids of every leg of the match as well. |
| (a) never unguarded | engine main opening site | An allowlisted soccer market does not open when the international guard is not configured. |
| (b) settlement basis | `settlement_basis`, `intl_settlement_ok` | Read from each market's own record on both venues. Anything not verified is refused. |
| (b) one leg per market | `leg_of`, `event_legs` | Slug suffix, long-side team abbreviation and question must agree. A match is exactly three markets, one per leg, same kick-off. |
| (c) code tables | `LEAGUE_CODES` (55 leagues), `TEAM_CODES` (119 entries), `scripts/pmus_soccer_alias_build.py` | Built from the live slates of both venues, 28 Nov – 7 Dec. |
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

All 600 US markets carried exactly the verified text. One listed its outcomes as `["No","Yes"]` (`atc-epl-ful-bor-2026-11-29-ful`); it is now mapped through an explicit orientation check (section 7).

### League and team mapping on live slates

The two venues use the same team names but different codes: US `epl-ars-mnc` is international `epl-ars-mac`; US `lg1` is international `fl1`. The 28 Nov resolver required identical slugs. Current coverage and the fixes are in section 7.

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
| `PMUS_RN1_SOCCER_OPPORTUNISTIC` | `1` (optional) | admit a soccer market only while its spread is ≥ 3c and the guard is clean (section 8) |

Tunable, with their defaults: `PMUS_RN1_SOCCER_SUM_TOL` 0.04, `PMUS_RN1_SOCCER_MAX_LEG_SPREAD` 0.05, `PMUS_RN1_SOCCER_BREAK_HOLD_S` 30, `PMUS_RN1_SOCCER_START_TOL_S` 300. No existing limit was changed.

## 5. Remaining blockers

1. **Expectancy (the real one, not external).** No rule set inside the current limits produces a non-adverse fill on soccer. Soccer stays off until a settled, both-fill-model result says otherwise. Changing the edge, the depth or the venue role is an owner decision this evidence does not support.
2. **Odds provider (external, not blocking).** `api.the-odds-api.com` is not reachable from the sandbox and no key is present. Verifying `SOCCER_KEYS` and the feed spellings needs one coverage read from a host that can reach it. Soccer does not depend on it.
3. **Thin evidence per league (time).** epl has one match, lal 1.4 hours, bun no in-play frame, and lg1, ligpor, lmx, eflch and mls none. A recorder was restarted at 01:53Z on a 29–30 Nov slate (39 matches that share a slug on both venues: sea 6, bra 6, par1 6, lal 4, ere 4, bel1 4, uzb1 4, epl 3, bun 1, ecu1 1) and runs until about 07:50Z on 30 Nov. Re-run the command below on its tapes. Expect the same answer.

Open point from 28 Nov, now checked against settlements: the US text says a tied match "will settle to Tie", which is read as NO on a team market. In the 16 recorded matches with all three legs settled, exactly one leg settled YES. In the 4 draws the draw market settled at 1 and both team markets at 0. The venue's text still does not spell this out for a YES/NO instrument.

## 6. Why validation fails, league by league

`scripts/pmus_soccer_causes.py`, output in `analysis/l5/sports/soccer/SOCCER_CAUSES_20261129.{txt,json}`.

Each frame-side (one side of one outcome market in one 3 s sample) of the settled, replayed markets is put in exactly one bucket. Samples are evenly spaced, so the shares are shares of market-time. Frames with no two-sided US book are not recorded and are outside the denominator.

| league | market-hours (in play) | outside 0.20–0.92 band | (vi) guard or settling refusal | (vi) volatility / jump pause | (iii) fair − bid under 2c | (iv) edge passes, never reached in 5 min | (v) reached, bid already pulled | reached, bid still resting |
|---|---|---|---|---|---|---|---|---|
| bel1 | 18.8 (14.1) | 19.7% | 23.0% | 5.9% | 41.4% | 9.6% | 0.4% | 0% |
| ecu1 | 14.0 (10.9) | 19.3% | 26.2% | 8.6% | 31.7% | 13.1% | 1.2% | 0% |
| ere | 10.5 (9.0) | 38.2% | 18.0% | 9.2% | 29.6% | 4.6% | 0.5% | 0.02% |
| sea | 8.8 (5.7) | 49.8% | 4.1% | 1.5% | 37.6% | 6.1% | 0.9% | 0% |
| epl | 4.1 (4.1) | 24.3% | 10.1% | 10.9% | 47.2% | 5.4% | 2.1% | 0.07% |
| bun | 2.9 (0) | 0% | 1.9% | 0% | 89.9% | 8.2% | 0% | 0% |
| swe2 | 1.6 (0.8) | 23.1% | 21.7% | 3.0% | 32.5% | 19.2% | 0.5% | 0% |
| lal | 1.4 (1.4) | 16.7% | 2.3% | 0.6% | 69.6% | 9.9% | 1.0% | 0% |
| bra | 0.1 (0.1) | 78.6% | 21.4% | 0% | 0% | 0% | 0% | 0% |
| **all** | **62.2 (46.1)** | **26.5%** | **17.9%** | **6.3%** | **39.7%** | **8.9%** | **0.8%** | **0.01%** |

The primary cause per league:

| league | (i) tape | (ii) mapping, 28 Nov – 7 Dec | primary economic cause |
|---|---|---|---|
| epl | insufficient: 1 match | 26 of 26 | (iii) no edge 47% of the time; when the bid is reached it is adverse 30 to 1. The 0.07% "still resting" had a 60 s markout of −15.6c |
| sea | thin: 3 matches | 14 of 14 | half the time out of band (draws and underdogs under 0.20); (iii) most of the rest |
| lal | insufficient: 1.4 hours | 16 of 16 | (iii) 70% |
| bun | insufficient: no in-play frame | 12 of 12 | (iii) 90% pre-game; never reached |
| ere | 2 matches | 5 of 5 | out of band 38%, (iii) 30%, (vi) 27% |
| bel1 | 3 matches | 4 of 4 | (iii) 41%, (vi) 29% |
| ecu1 | 3 matches | 1 of 1 | (vi) 35% (thin international book), (iii) 32% |
| swe2 | insufficient | not on the slate | (iii) 33%, (vi) 25% |
| bra | none (6 minutes) | 17 of 17 | not measurable |
| lg1, ligpor, lmx, eflch | none | 12 of 12, 12 of 12, 4 of 4, 1 of 1 | not measurable |
| mls | none | no match on the slate | not measurable |

Reading it:

- **(iii) is the main cause everywhere.** With a 1c spread and both venues at the same mid, the bid one tick behind has 1.5c of edge, not 2c.
- **(iv) is next.** When the edge does pass, the market does not come down to the bid within five minutes.
- **(v) is small in time but is nearly all of the fills.** Across all leagues the bid was reached with the fair already gone 60 times as often as with the bid still resting (0.76% against 0.012%).
- **(vi) costs 2–35% of the time and is not the reason for zero fills.** Most of it is the 30 s hold and wide legs around goals in thin leagues. Removing the guard would add time in bucket (iii), not fills.
- **(i) and (ii) no longer explain anything for the major leagues.** Mapping is complete there; more tape adds matches but has not added fills.

## 7. Mapping fixes and coverage

The earlier figure of 156 unmapped matches was mostly my own error: the international catalogue read stopped at 2,100 events because the API refuses offsets beyond that. Read day by day it holds 2,564 events and 610 three-leg matches (504 before).

| | first report | now |
|---|---|---|
| matches with all three legs mapped (28 Nov – 7 Dec, 453 on the US slate) | 295 | 378 |
| legs mapped / distinct international tokens | 885 / 885 | 1,134 / 1,134 |
| epl, sea, lal, bun, ere, bel1, bra, lg1, ligpor, lmx, eflch | 93 of 123 | 123 of 123 |

Of the 83 matches gained, about 70 came from reading the complete catalogue and the rest from the code fixes below.

The 75 still unmapped, by cause:

| cause | matches | where | actionable |
|---|---|---|---|
| league not listed internationally at all | 35 | cyp1 10, acle 8, den1 5, mysl 5, fnl 4, swcl 3 | no: there is no international book to map to |
| match not (yet) listed internationally | 37 | uzb1 8, ekst 5, thai1 4, atbl 3, idnsl 3, par1 3, svnp 3, swsl 3, pvl 2, three others | no; resolves by itself if the event is listed later |
| rescheduled fixture | 2 | efl2-wal-cra, flc-lib-ost | refused on purpose: the international event keeps the original date in its slug, and its no-start rule counts from that date |
| kick-off differs by two hours | 1 | uwwcq-ukr-eng | refused on purpose: the venues disagree on the fixture time |

No league alias is missing: every US league with at least one internationally listed match is in the table.

What was fixed in code, each with tests:

| problem | fix |
|---|---|
| AZ (two-letter name) refused | `SHORT_NAMES`: an explicit list of verified short club names, matched only as the exact whole word. "AZ" never matches "AZ Alkmaar" or "AZ Picerno". |
| `["No","Yes"]` outcome list refused | `orientation()`: the two sides must themselves say which is YES (one long side described "Yes", one short side described "No", both carrying the market's slug). A reversed list is then mapped only if the long side's price is within 5c of the international Yes mid and not within 5c of its complement. Live check: US long 0.33, book 0.32/0.33; international Yes 0.33/0.34. |
| orientation was never checked | the side check above now applies to every market, not only reversed ones |
| name spellings | 22 explicit aliases in total, each seen on both venues at the same kick-off with the other team matched (Benfica, Nürnberg, JEF United, Mito HollyHock, Estrela Amadora, Greek cup clubs and others); `sg` added to the club-type words |
| draw question used a different spelling than the team record | the question check accepts every listed alias of the same club |
| rescheduled fixtures looked like missing codes | classified separately by `scripts/pmus_soccer_coverage.py` |

## 8. Remedies tested for buckets (iv) and (v)

All keep maker-only and the 2c edge. "Sweep" is a third, more generous fill model used only where the bid improves the touch: it also fills when the recorded best bid falls while ours is better. Halves are the alternate-match out-of-sample split. Fills / P&L.

| remedy | touch | through | sweep | half A / half B (best model) |
|---|---|---|---|---|
| only while US spread ≥ 3c, one tick behind | 0 | 0 | — | 0 / 0 |
| fair − 2c at or inside the touch, US spread ≥ 3c | 0 | 0 | 5 / −$0.48 | −$0.48 / 0 |
| fair − 2c at or inside the touch, any spread | 2 / −$0.98 | 0 | 7 / −$1.46 | +$0.40 / −$1.38 (touch) |
| the same, only while the fair rose 1c in 30 s (US lagging in our favour) | 0 | 0 | 0 | 0 / 0 |
| the same, half-time window (kick-off +47 to +62 min) | 0 | 0 | 0 | 0 / 0 |
| the same, last 30 min before kick-off | 0 | 0 | 0 | 0 / 0 |
| cancel latency 1 s and 0.25 s (instead of 3 s) | unchanged | unchanged | unchanged | unchanged |

- **Nothing is positive at both fill models, in sample or out.** No remedy is implemented as trading behaviour.
- **Faster cancels do not fix (v).** Trading-first results are identical at 3 s, 1 s and 0.25 s. The baseline drops from 3 fills (−$2.62) to 1 (−$1.40) at 0.25 s; the fill that remains is the goal fill.
- **US lagging the international move.** A US bid left stale-high is the adverse case and is what the guard already refuses. A US ask left stale-low would need a taker order: after the taker fee there were 5 frame-sides in 62 hours with 2c of edge (two windows, both EPL). The lane is maker-only and the opportunity is not there anyway.
- **Half-time and pre-kick-off.** No fills; the books are tight and still.
- **Wide US spreads are the one state in which a 2c-edge bid can sit at the touch.** Where they occur:

| league | share of time US spread ≥ 3c | of which guard clean | spread ≥ 3c and guard clean, share of all time |
|---|---|---|---|
| ecu1 | 24.5% | 23% | 5.8% |
| swe2 | 20.8% | 26% | 5.4% |
| ere | 14.8% | 25% | 3.7% |
| bel1 | 13.0% | 9% | 1.1% |
| sea | 1.9% | 57% | 1.1% |
| epl | 2.3% | 43% | 1.0% |
| bun, lal | 0% | — | 0% |

Every wide-spread frame was in play, and most coincide with a break in the international book. The sweep-model fills in that state (ere-cam-spa and ecu1-bsc-sda, 5 fills, two completed pairs, opening markouts +3.5c to +7.5c) are the only non-adverse fills anywhere in the tapes. They exist only under the generous model, only in one half, and settled at −$0.48, so they are a lead, not a result.

### What would have to exist, per league

| league | condition a 2c-edge maker bid needs | how often it held |
|---|---|---|
| epl, sea, lal, bun | US spread ≥ 3c with a clean guard, and the bid allowed at the touch | about 1% of the time or never |
| ere, bel1 | the same | 3.7% and 1.1% |
| ecu1, swe2 | the same | 5–6%, on books of about 900–2,200 contracts |
| all | a seller who hits a passive bid while the international fair has not moved | not observed at touch or through |

Under the current rule (one tick behind the touch) the wide-spread state produced no fill. Quoting at or inside the touch in that state is the only variant with any non-adverse fills, and it is a change to the depth rule that this evidence does not justify.

### Opportunistic filter and monitor (default off)

`PMUS_RN1_SOCCER_OPPORTUNISTIC=1` (needs `PMUS_RN1_SOCCER=1`): an allowlisted soccer market may open only while its own spread is at least `PMUS_RN1_SOCCER_MIN_US_SPREAD` (0.03) and the three-way guard is clean. Otherwise the per-market guard refuses and pulls its opening bids.

- It reads the book the loop has already fetched; it makes no request.
- It only removes openings. No price, size, cap or depth changes.
- It logs `SOCCER_OPPORTUNITY` on each change of state per market, with running counts by reason, so the live share of time the condition holds can be measured without a campaign.
- In replay this is the first row of the remedy table: 0 fills. It makes soccer safe to leave enabled alongside other sports; it does not make it profitable.

### Fresh out-of-sample tape

The 29 Nov recorder had captured only the last minutes of one Brazilian match when this was written (02:55Z); Sunday's European matches start at 11:15Z. After about 22:30Z, copy the tapes and run:

```
cp <scratchpad>/rec_soccer/cross_venue_2026112*.jsonl <copies>/
python3 scripts/pmus_soccer_validate.py <copies>/cross_venue_*.jsonl --meta <meta.json> --out <prefix>_VALIDATE
python3 scripts/pmus_soccer_causes.py <copies>/cross_venue_*.jsonl --meta <meta.json> --out <prefix>_CAUSES --oos-from 1795932000
```

`--oos-from 1795932000` (29 Nov 06:00Z) makes every match kicking off after it the out-of-sample set. The recorder's slate covers same-slug matches only (sea 6, lal 4, ere 4, bel1 4, epl 3, bun 1 on Sunday).

## 9. Issue #251 follow-up, 29 Nov 14:10Z: live funnel, queue-model re-run, book-edge rule, probe packet

Merged `origin/dev/l5-integrated-review` (`057c19f6b`, which contains `ea1be7cc0`). The harness now voids resting bids across recording holes longer than 60 s (gap guard, on by default) and has a queue fill model. All figures below use both. THEORETICAL throughout.

**What changed in the picture.** Touch and through still give trading-first no fills. The queue model, which fills a bid once the touch has fallen to it and volume trades there, gives the shipped rule a few fills with positive markouts and no adverse ones. That clears the owner's bar ("not worse than the moneylines we already trade") on very little data. It does not clear the 100-fill settled gate of section 3.

### 9.1 Live candidate funnel

`scripts/pmus_soccer_live_funnel.py` (read-only public requests, about 25 s). First failing gate per outcome market, for every soccer market in play or kicking off within six hours. Allowlist = every league in the verified table. Raw rows: `analysis/l5/sports/soccer/SOCCER_LIVE_FUNNEL_20261129.{txt,jsonl}`.

| gate | 13:51Z | 14:08Z |
|---|---|---|
| outcome markets (matches) | 342 (114) | 339 (113) |
| league not in the verified table | 15 | 15 |
| settlement rule not verified | 0 | 0 |
| orientation not verified | 0 | 0 |
| three legs not mapped | 3 (kick-off mismatch) | 0 |
| three-way guard not clean | 36 (24 wide leg, 12 leg missing) | 39 (27, 12) |
| US book one-sided | 2 | 0 |
| both sides out of the price band | 10 | 3 |
| edge under 2c at the quotable price | 145 (137 at exactly 1.5c) | 136 (129 at 1.5c) |
| **pass every gate** | **131** | **146** |
| of which the 2c-edge bid is at or inside the US touch | 17 | 28 |
| of which US spread ≥ 3c (opportunistic condition) | 16 | 33 |

- The pass count is an upper bound: a snapshot has no 30 s hold and no 10 s settling window.
- Edge failures are almost all the same state: US spread 1c, both venues at the same mid, fair − 2c two ticks behind the bid.
- Passes come mostly from 2c US spreads, which were rare on the 28 Nov tapes of the top leagues and are common across the wider Sunday slate (Serie C, Scandinavian, Balkan and Russian leagues).
- At 13:51Z by league (edge fail / pass): epl 12 / 3, sea 7 / 2, lal 7 / 2, bun 7 / 2, lg1 8 / 1, ere 4 / 8, bel1 4 / 5 (3 guard), ligpor 1 / 2.
- A loop appends a snapshot every 40 minutes to `<scratchpad>/sx/out/FUNNEL_LOOP.{txt,jsonl}` until 30 Nov 23:00Z.

### 9.2 Validation and causes on all tapes, three fill models

Sixteen slices to 13:49Z: 84 outcome markets, 29 matches; 63 settled, 59 replayed; 67.3 market-hours (51.1 in play). The recorder was down 06:40–12:45Z; the gap guard voids bids across that hole. The recorder now runs under `rec_soccer/run.sh`, which restarts it until 30 Nov 23:00Z.

Fills / settled P&L:

| policy | touch | through | queue |
|---|---|---|---|
| baseline + integration guard | 3 / −$2.62 | 1 / −$1.40 | 21 / −$0.04 |
| **trading-first 2c as shipped** | 0 | 0 | **9 / +$1.10** (60 s markout +4.4c) |
| the same, only while US spread ≥ 3c (opportunistic filter) | 0 | 0 | 6 / +$0.64, all in completed pairs (+5.5c) |
| trading-first, fair − 2c at or inside the touch | 4 / −$0.83 | 0 | 21 / +$4.42 |
| edge 1c or 0c (not recommended) | 3 / −$2.62 | 1 / −$1.40 | 16 / +$0.20 |

- Trading-first under the queue model, in sample (to 29 Nov 06:00Z kick-offs): 8 fills, +$0.70. Out of sample (today's settled markets, 9): 1 fill, +$0.40.
- By league the settled queue fills are ecu1 6 (+$0.64) and epl 2 (+$0.06), plus today's one.
- Lowering the edge still does not help: at 1c the queue result is worse than at 2c and the touch and through results are the losing baseline fills.
- Cause shares are unchanged within a point: edge under 2c 39.2%, out of band 27.0%, guard 17.7%, pause 6.7%, never reached 8.5%, reached with the bid already pulled 0.85%.

### 9.3 Pricing against the international book edge

Rule: bid ≤ the international best bid for that side − x (NO side: 1 − international ask − x), three-way guard still required. Markouts are the international mid at +30 s and +120 s minus the fill price, in cents, opening fills only, mean ± standard error (fills, matches). Hold-out = matches kicking off after 29 Nov 06:00Z, settled or not. Benchmark: in-play CFB moneylines under the production rule, −1.67 ± 0.32c at +30 s.

| rule | gauge | hold-out +30 s | hold-out +120 s | in sample +30 s |
|---|---|---|---|---|
| production: mid − 2c, one tick behind | queue | **+4.0 ± 1.0 (4, 2)** | +3.0 ± 1.0 | +5.7 ± 1.5 (5, 2) |
| production | touch, through | no fills | no fills | no fills |
| book bid − 1c, one tick behind | touch | +1.8 ± 0.2 (6, 3) | +2.2 ± 0.2 | +0.2 ± 0.3 (3) |
| book bid − 1c, one tick behind | through | +1.5 (1) | +1.5 | −31.5 (1) |
| book bid − 1c, one tick behind | queue | +2.5 ± 0.5 (15, 5) | +3.2 ± 0.5 | +0.5 ± 2.6 (14, 8) |
| book bid − 1c, at or inside the touch | queue | +1.7 ± 0.3 (17, 5) | +3.1 ± 0.9 | +1.4 ± 1.2 (29, 11) |
| book bid − 2c, at or inside the touch | queue | +4.0 ± 1.5 (2, 2) | +2.8 ± 1.8 | +4.6 ± 0.7 (14, 4) |
| baseline (no edge rule) | queue | −0.7 ± 2.0 (23, 6) | −0.5 ± 2.5 | −5.3 ± 5.0 (12, 4) |

- **Every fill, under every rule and gauge, was at or inside the US touch at the moment it filled.** Same finding as on spreads and totals: a bid one tick behind fills only once the touch has dropped to it.
- **The adverse selection seen there is not seen here once an edge rule is on.** A markout near the entry edge means the fair stayed put after the fill. The exception is one goal fill (EPL, 28 Nov, −31.5c), which the book rule at 1c admits and the production rule does not.
- **The baseline is the adverse one:** four of its 23 hold-out fills are −8c to −29c at +30 s, around goals.
- **Book rule by cell on the hold-out (queue, x = 1c, one tick behind), all non-negative:**

| cell | +30 s | fills |
|---|---|---|
| epl | +2.4 ± 0.8 | 7 |
| bel1 | +3.5 ± 1.2 | 3 |
| sea | +3.5 ± 2.0 | 2 |
| lal | +1.5 | 2 |
| ere | +0.5 | 1 |
| team legs | +2.8 ± 0.6 | 12 |
| draw legs | +1.5 | 3 |
| US spread 1c | +1.3 ± 0.5 | 6 |
| US spread 2c | +2.2 ± 1.2 | 3 |
| US spread ≥ 3c | +3.8 ± 0.8 | 6 |

  Every one of these fills was in play; there is no pre-game fill under any rule.
- **Production rule on the hold-out:** all four fills are team legs, in play, with the US spread at 3c or more (epl 1, bel1 3).
- **Against the benchmark:** every edge-rule row is above −1.67c at +30 s on the hold-out. The margin is real in sign and thin in count: 4 fills for the production rule, 15–17 for the book rule.
- **Not implemented in the engine.** With a 1c international spread, book bid − 1c is mid − 1.5c, which is looser than the 2c edge; book bid − 2c is stricter and has 2 hold-out fills. Adopting either is a change to the fair gate and an owner decision. The offline knob is `intl_book_edge` in the backtest.

### 9.4 Earliest viable bounded probe packet

The shipped rule with every gate unchanged meets the stated bar on the evidence available. The evidence is 9 queue-model fills, none at touch or through, so the packet is sized as a probe to obtain real fills, not as a campaign with an expectation.

**Earliest window: Monday 30 Nov 15:30Z–22:30Z** (10:30–17:30 ET). There is no soccer in the US morning before the 16:00Z kick-offs on Monday; Tuesday's first mapped matches are at 16:00Z as well.

| item | value |
|---|---|
| leagues | `epl,bel1,ecu1,sea,lal,ere` — the six with recorded matches and a clean guard; production-rule gauge fills came from epl, bel1 and ecu1 |
| fixtures in the window | sea-lec-ata 17:30Z, sea-cag-mil 19:45Z, lal-esp-get 20:00Z, ecu1-mur-tec 20:30Z (12 outcome markets) |
| legs | all three per match; the guard needs every leg mapped and tracked |
| probe bound | `PMUS_RN1_SOCCER_MAX_MATCHES=1`: one match, so at most three soccer markets, at a time (new, default 0) |
| admission | `PMUS_RN1_SOCCER_OPPORTUNISTIC=1`: US spread ≥ 3c and three-way guard clean |
| limits (unchanged) | clip 2; $12 per match across its three markets; $60 campaign; $10 unpaired; loss stop ≤ $6.50; maker-only; 2c edge against the international mid |
| expected activity | low. Replay with this admission: 6 fills in 59 markets. Zero fills is a likely outcome |

Fail-closed conditions already in code:

- no international guard configured, a leg unmapped, a settlement rule or orientation not verified: no opening;
- any leg stale, wider than 5c, or the three mids off 1 by more than 0.04: no opening on any leg, resting opening bids pulled, 30 s hold;
- US spread under 3c, or the US book reading older than 30 s: no opening;
- a second match while one holds a position or an order: refused.

Stop and roll back (`PMUS_RN1_SOCCER=0`) on: the loss stop; any fill with the three-way guard not clean in the log; any `intl_three_way_refused` reason other than the ones in section 7; a soccer fill 60 s markout worse than −10c twice; a postponement of a held match.

**Authorization block (paste-ready):**

> AUTHORIZE bounded live probe: soccer three-way (full-time winner).
> Release: integrated release containing `dev/l5-soccer-integration` at `<commit>` (must include 58545117a, 6208f1bf2, 6776329b6, 4fab63409 and the head of the branch).
> Window: 2026-11-30 15:30Z–22:30Z. No automatic repeat.
> Variables: PMUS_RN1_SOCCER=1; PMUS_RN1_SOCCER_LEAGUES=epl,bel1,ecu1,sea,lal,ere; PMUS_RN1_SOCCER_OPPORTUNISTIC=1; PMUS_RN1_SOCCER_MIN_US_SPREAD=0.03; PMUS_RN1_SOCCER_MAX_MATCHES=1; PMUS_TWO_SIDED_INTL_GUARD=1; PMUS_RN1_TRADING_FIRST=1; PMUS_SHARP_SOCCER=0. If PMUS_TWO_SIDED_STRICT_SPORTS=1, add the six leagues to PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS.
> Limits unchanged: clip 2; $12 per match across its three outcome markets; $60 campaign; $10 unpaired; loss stop ≤ $6.50; maker-only; 2c entry edge against the international mid. At most one soccer match (three markets) at once.
> Pre-condition: `scripts/pmus_soccer_live_funnel.py --leagues epl,bel1,ecu1,sea,lal,ere` run within 30 minutes of the window shows zero settlement, orientation and mapping failures for the four fixtures.
> Stop and roll back (PMUS_RN1_SOCCER=0) on any stop condition in the packet. Realized P&L is settlement-only.

**What must be reviewed and merged first.** The integrated release has the three-way base from Release C and none of the following, all on `dev/l5-soccer-integration`:

| commit | content |
|---|---|
| `58545117a` | replay harness for soccer (offline only) |
| `6208f1bf2` | `src/pmus_soccer_integration.py`, guard hook, strict resolver, Dockerfile and `railway.json` entries |
| `6776329b6` | mapping fixes, orientation check, opportunistic filter, offline remedy knobs |
| `0343fc482` | merge of `dev/l5-integrated-review` (conflicts in the backtest, the engine's quote site, Dockerfile, `railway.json`) |
| `4fab63409` | live funnel script |
| branch head | book-edge offline knob, markout script, `PMUS_RN1_SOCCER_MAX_MATCHES`, this section |

Engine-side changes to review are confined to `rn1_soccer_*`, `intl_leg`, `soccer_note_book`, two call sites of `soccer_note_book`, the unguarded-soccer refusal at the main opening site, and the `three_way_check` hook in `IntlGuard.verdict`. With `PMUS_RN1_SOCCER=0` none of them runs.

**Remaining blockers for the packet:** review and merge of those commits into a release; the owner's authorization; nothing else in code. Still open and not blocking: the odds provider (unreachable from the sandbox), and the settled 100-fill gate, which only live or much longer tape can meet.

## Files

- `src/pmus_soccer_integration.py` — guard, settlement basis, leg mapping, tables, strict resolver (added to the Dockerfile and `railway.json`)
- `src/pmus_sports_two_sided.py`, `src/pmus_sports_xv.py` — wiring under `PMUS_RN1_SOCCER`
- `src/pmus_directional_backtest.py` — offline knobs: require-mode guard, fair-peg, depth
- `scripts/pmus_soccer_alias_build.py` — rebuilds the tables from the live slates
- `scripts/pmus_soccer_validate.py`, `scripts/pmus_soccer_replay.py` — validation and the integration gate
- `tests/test_l5_soccer_integration.py` (57 tests), `tests/test_l5_soccer_replay.py` (17)
- `scripts/pmus_soccer_live_funnel.py`, `scripts/pmus_soccer_markouts.py` — live funnel; markouts by rule, league, leg and state
- `analysis/l5/sports/soccer/SOCCER_{VALIDATE,CAUSES,MARKOUTS}_20261129_1400Z.*`, `SOCCER_LIVE_FUNNEL_20261129.*` — the 14:00Z runs
- `scripts/pmus_soccer_causes.py`, `scripts/pmus_soccer_coverage.py` — cause buckets, remedies, mapping coverage by cause
- `analysis/l5/sports/soccer/SOCCER_CAUSES_20261129.{txt,json}` — buckets and every remedy run
- `analysis/l5/sports/soccer/SOCCER_VALIDATE_20261129.{txt,json}` — every run, fill, decision count and the decomposition
- `analysis/l5/sports/soccer/soccer_alias_table_20261129.json` — the paired matches behind the tables
- `analysis/l5/sports/soccer/soccer_strict_resolution_20261129.json` — resolver coverage by league
- `analysis/l5/sports/soccer/soccer_market_meta_20261129.json` — settlements used

Reproduce: `python3 scripts/pmus_soccer_validate.py <tapes>/cross_venue_*.jsonl --meta <meta.json> --out <prefix>` (about six minutes). Rebuild the tables: `python3 scripts/pmus_soccer_alias_build.py --fetch <start> <end> --out <provenance.json> --write-module`.
