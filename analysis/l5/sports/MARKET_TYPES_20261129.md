# Spreads, totals and player props for the sports trading-first controller — 29 Nov 2026

Branch `dev/l5-sports-markets` (base `efa42e9bd`). DEV only: nothing deployed, no limit changed, every new behaviour behind a default-off flag. Issue #251 direction: "prioritize live moneylines, then exact-match live spreads/totals and props; verify reward program/period and actual payout eligibility, rank by conservative net economics, not pool size."

**Verdict in one paragraph.** Full-game spreads and game totals have an exact-match international twin for roughly a third to two thirds of the lines the US venue lists, with tight books on both venues for NBA, NFL and NHL. They are implemented and ready for a *disarmed* deploy. Player props are **blocked**: the two venues settle a player who does not play differently, and the international prop books are far too wide to be a fair. No replay evidence supports arming any new type yet: the recording is 0.4 hours old and produced no modelled fills.

## 1. What the US venue lists (measured 29 Nov, 03:30–03:55Z)

Source: `GET /v1/events?active=true&closed=false` (5,141 events) and `GET /v1/events/slug/<event>` for the 104 NBA/NHL/NFL/CBB/CFB games starting 28 Nov–1 Dec (15,462 open non-moneyline markets). The events *listing* embeds only each game's moneyline; every other market appears only in the event detail. That is why the controller has never seen them.

| Slug family | `sportsMarketTypeV2` | What it holds | Line carried by |
|---|---|---|---|
| `aec-<lg>-<away>-<home>-<date>` | MONEYLINE | game winner | – |
| `asc-…-[<period>-]{pos,neg}-<N>pt<F>` | SPREAD | full game, halves, quarters (NBA/NFL/CFB), periods (NHL) | `line` (signed, long side), side `description` (`+4.50`/`-4.50`), slug, settlement text |
| `tsc-…-[<period>-][total-]<N>pt<F>` | TOTAL | game totals; halves, quarters, periods | `line`, slug, question, settlement text; sides `Over`/`Under`, no team |
| `tsc-…-tt[1h/2h]-<team>-<N>pt<F>` | TOTAL (NHL: PROP) | team totals | as above; both sides carry the team |
| `astatc-…-<stat>-<player>-gte<N>` | PROP | player props ("at least N"), game props (overtime, exact margin, first TD…) | `line` (integer N), `metadata.{playerName,playerId,lineLabel,statLabel}` |
| `atc-…` | PROP | period winners, race-to-points, winning margin, NHL regulation winner | – |

Findings that shaped the code:

- **Every spread and total line is a half point** (9,682 of 9,682). No pushes exist today; a whole-number line is refused (`whole_line_push_possible`).
- **Player props are "at least N" with integer N**, equal to the international "O/U N−0.5".
- **The type name does not say whether a total is a team total.** `football_team_full_game_total` is a *game* total; `football_team_points_full_game_total` is a *team* total; NHL team totals are labelled PROP. The classifier decides from structure (does the long side carry a team?) and requires the settlement text to agree.
- **The market `title` can describe the short side** ("Houston Rockets wins by over 40.5" on a market whose YES is Philadelphia +40.5). Titles are never read.

Other sports: esports have `asc`/`tsc` map handicaps and totals; soccer events carry 28 spread/total markets each; tennis/table-tennis events 2. None is in scope here.

## 2. Exact-match coverage on the international venue

Method: the US event slug equals the international event slug (`gamma /events?slug=`). A market is **verified** only when all of these hold: event open, `usId` matches, start within 15 min, both teams identified by abbreviation *and* data-provider id, same family and period, line equal, exactly one candidate, both tokens readable, orientation confirmed by labels and by the international settlement sentence ("win the game by 13 or more" for −12.5), settlement rules equivalent (section 3), and the two venues' own mids for the US long side within 12c. "Structural" = everything but the price check passed (one venue had no two-sided book, or the mids disagreed).

Events with an international twin: NBA 6 of 13, NHL 10 of 14, NFL 9 of 11, CFB 12 of 12, CBB 49 of 54 (the misses are mostly games two or more days out).

| Sport | Type | Period | US markets N | Verified | Structural only | Main refusals |
|---|---|---|---|---|---|---|
| NBA | spread | full game | 333 | 87 | 10 | no international event 167, no exact line 69 |
| NBA | total | full game | 305 | 125 | 0 | no international event 152, no exact line 28 |
| NBA | prop (pts/reb/ast/3s/stl/blk) | full game | 597 | 87 | 154 | no international event 314, one-sided book 69, price check 58, name ambiguity 42 |
| NBA | spread / total | halves, quarters | 73 | 0 | 0 | family not listed internationally for these games 61, overtime wording 12 |
| NFL | spread | full game | 451 | 263 | 24 | no exact line 82, no international event 82 |
| NFL | total | full game | 319 | 123 | 0 | no exact line 138, no international event 58 |
| NFL | team total | full game | 374 | 124 | 9 | no exact line 173, no international event 68 |
| NFL | spread | 1st half | 341 | 188 | 71 | one-sided book 65, no international event 62 |
| NFL | total | 1st half | 121 | 29 | 1 | no exact line 69 |
| NFL | team total | 1st half | 176 | 47 | 15 | no exact line 82 |
| NFL | spread / total | Q1–Q3 | 660 | 156 | 43 | no exact line 341 |
| NFL | spread / total / team total | 2nd half, Q4 | 856 | 0 | 0 | refused: overtime counts toward these (see section 3) |
| NHL | spread | full game | 72 | 21 | 3 | no international event 24, alternate lines not listed 24 |
| NHL | total | full game | 96 | 44 | 3 | no international event 32, no exact line 16 |
| NHL | team total, period lines | – | 360 | 0 | 0 | no international family |
| CFB | spread | full game | 369 | 138 | 102 | no exact line 129, one-sided book 80 |
| CFB | total | full game | 225 | 46 | 42 | no exact line 128 |
| CFB | team total, halves, quarters | – | 635 | 0 | 0 | no international family |
| CBB | spread | full game | 1,161 | 347 | 664 | one-sided book 457, price check 186 |
| CBB | total | full game | 1,224 | 464 | 626 | price check 548 |
| CBB | team total, 1st half | – | 500 | 0 | 0 | no international family |

Not matchable at all: NFL and NHL player props (about 3,900 markets), PRA / double-double props, period winners, race-to-points, exact margin. No international family exists for them.

Raw table: `analysis/l5/sports/market_types/COVERAGE_20261129.json`. Rerun: `python3 -I analysis/l5/sports/market_types/fetch_us_slate.py us_events.json`, then `inventory.py <repo root>` in the same directory.

### Book quality of verified pairs (one snapshot, up to 15 pairs per row nearest 50/50)

| Sport | Type | Period | US spread (median) | US top-3 size | Intl spread (median) | Intl book ≤ 3c wide | Intl top-3 $ |
|---|---|---|---|---|---|---|---|
| NFL | spread | full game | 0.5c | 148,279 | 1.0c | 100% | 62,352 |
| NFL | total | full game | 0.5c | 70,144 | 1.0c | 100% | 30,808 |
| NBA | spread | full game | 1.0c | 8,274 | 1.0c | 100% | 4,136 |
| NBA | total | full game | 1.0c | 6,342 | 1.0c | 100% | 4,169 |
| NHL | spread | full game | 1.0c | 12,489 | 2.0c | 80% | 4,687 |
| NHL | total | full game | 3.0c | 1,513 | 2.0c | 93% | 978 |
| NFL | spread | 1st half | 1.0c | 10,192 | 2.0c | 93% | 3,959 |
| NFL | total | 1st half | 2.0c | 2,513 | 3.0c | 87% | 741 |
| NFL | team total | full game | 2.0c | 2,347 | 3.0c | 53% | 402 |
| CFB | spread | full game | 0.5c | 2,308 | 2.0c | 67% | 1,332 |
| CFB | total | full game | 1.0c | 4,004 | 3.0c | 69% | 1,501 |
| CBB | spread | full game | 3.0c | 995 | 3.0c | 53% | 212 |
| CBB | total | full game | 4.0c | 1,100 | 4.0c | 47% | 297 |
| NFL | spread / total | Q1–Q3 | 2–3c | ~2,500 | 3–6c | 0–67% | ~1,000 |
| NBA | prop | full game | 7.0c | 251 | 22.0c | 0% | 1 |

Full table: `market_types/DEPTH_20261129.txt` (`depth.py inv2.json`).

> Update 05:46Z: the shared-market-maker suspicion below was tested and not confirmed (matching price **and** size occurs in 0–4% of NFL observations). See `MARKET_TYPES_VALIDATION_20261129.md`, section 4.

Two things follow. First, the international mid is only a usable fair where that book is tight, so a bid on a line market now also requires the international book to be at most 3c wide (`PMUS_RN1_MKT_MAX_INTL_SPREAD`). Second, in the thin families (NFL quarters, first-half team totals) the top sizes on the two venues are nearly identical (1,005 vs 1,005 contracts), which suggests the same market maker quotes both. Where that is true the international price is not an independent fair. This is unverified and is one reason period lines stay off by default.

### Reward programmes (information only)

`GET /v1/incentives?symbols=<slug>&symbols=<slug>` (repeated parameter; a comma-separated list silently returns nothing). Ten sample events, every open market queried. A published programme is not a payment and says nothing about our eligibility.

| Sport | Moneyline | Spread full game | Total full game | Team total | Period lines | Player props |
|---|---|---|---|---|---|---|
| NFL | live $45 | day-of $7, live $5,500 | day-of $7, live $4,450 | day-of $75, live $650 | day-of $100, live $1,500 | day-of $150, live $2,800 |
| NBA | live $30 | day-of $3, live $450 | day-of $15, live $600 | – | – | day-of $12, live $500 |
| NHL | day-of $33, live $350 | day-of $13, live $90 | day-of $16, live $100 | none | same as full game | day-of $26, live $26 |
| CFB | live $15 | day-of $20, live $630 | day-of $15, live $450 | none | none | – |
| CBB | none found | none found | none found | none found | none found | – |

Pools are per programme, shared across all its markets. Detail: `market_types/INCENTIVES_20261129.json`.

## 3. Settlement-rule findings

| Rule | US venue | International venue | Effect on the fair | Decision |
|---|---|---|---|---|
| Line convention | half points only; spread YES = long team "covers ±L" | half points; outcome[0] = favourite at −L, "win by ceil(L) or more" | none (exact complement, no push) | accept; whole lines refused |
| Overtime, full game | "Overtime is included if played" | NFL/CBB explicit; NBA/CFB spread and total text silent ("win the game by", "in this game") | none if silent means the final score | accept explicit or silent, note it; refuse any text that excludes overtime |
| NHL shootout | counts as one goal for the winner | "one goal will be added to the winning team's score" | none | required on both, else refuse |
| Postponed > 48h / cancelled | settles at **last fair market price** | resolves **50-50** | q × (0.50 − p) with q ≈ 10⁻³ → at most 0.05c | accept, recorded as a note on every resolution |
| Player does not play | settles at **last fair market price** (value kept) | resolves **No** (value lost) | intl YES is below the US YES value by q × p; intl NO is above the US NO value by q × (1 − p); q ≈ 3–10% for a listed NBA player | **refuse** by default. Opt-in `PMUS_RN1_PROP_YES_ONLY=1` admits the YES side only, where the international price is a low (conservative) fair; the NO side is never priced |
| 2nd half, Q4 | "Overtime is included if played" | "points scored in the second half and in any overtime count" | equal in substance | **refused this iteration** (`period_overtime_text_unexpected`): a period that silently includes overtime is where a wording difference would matter most |
| 1st half, Q1–Q3 | period text, no overtime | "at halftime only" / "overtime is not included" | none | resolvable; off by default (`PMUS_RN1_MKT_PERIODS=fg`) |
| NHL periods | "in the first period in the …" (different phrasing) | no family | – | refused |
| Early-resolution trigger on props | – | "earlier of (1) player exceeds line + 3 …" | timing only | no effect on the fair |

Unverified: what "last fair market price" is in practice (who sets it, from which book). It is the venue's discretion and is treated as value-neutral here; the `contractTermsUrl` PDFs (ASC, TSC, ASTATC) were not read.

## 4. What is implemented

| File | Role |
|---|---|
| `src/pmus_market_types.py` | `classify()` from the venue's structured fields; `resolve()` to exactly one international token with orientation; `settlement_equivalence()`; every mismatch is a counted `Refusal` |
| `src/pmus_market_hooks.py` | the flag, the background reader/verifier, admission and side blocks, per-event caps, live-state aliasing, guard resolver override |
| `src/pmus_devig.py` | Shin and multiplicative de-vig, and the conservative band between them |
| `src/pmus_sports_two_sided.py` | 13 hooks marked `# MARKET-TYPES HOOK` (+127 lines); `src/pmus_sports_xv.py` one hook (+13) |
| `deploy/pmus_spring_l5/Dockerfile`, `railway.json` | the three new modules |
| `tests/test_pmus_market_types.py` (53), `test_pmus_market_hooks.py` (30), `test_pmus_devig.py` (7), `tests/fixtures/market_types_20261129.json` | payloads captured from both venues' public endpoints |

How a non-moneyline market reaches an order, and what stops it:

1. **Discovery.** For each moneyline in the slate (NBA, NHL, NFL, CBB, CFB), a background thread reads the US event detail and the international event every 120 s. Two public GETs per game; nothing on the trading loop.
2. **Verification.** Each market of an enabled type is classified and resolved. Up to 2 verified markets per game and type, nearest 50/50, join the slate. A verification older than 360 s admits nothing.
3. **Fair.** The verified token is handed to the existing international guard (require mode is mandatory). The existing trading-first gate then applies unchanged: 2c edge against the conservative settled band of that token. The venue's own price is never a fair.
4. **Side block.** Before each exposure-adding bid: verification still fresh, guard token unchanged, side priced, international book ≤ 3c wide, event state present once the game has started. Completions are never withheld.
5. **Final gate.** The same checks again immediately before submission, plus the per-event caps.

Rules that already existed and now cover these markets, with tests: per-market spend and unpaired caps, campaign caps, daily and campaign loss stops, the watchdog ownership registry, the account unpaired total, the price band, the scope allowlist, volatility and jump pauses, and reconcile (all keyed by market slug). One gap was closed: the late-game cutoff and kickoff rule read a live state that the venue publishes under the moneyline slug only, so a spread would have had **no late cutoff at all**. Line markets now share their game's state object (`alias_states`), and a started game with no state is refused.

### One market per game, and the per-event cap

Default: unchanged, one market per game. The first verified market of a game takes the slot and the others are blocked.

With `PMUS_RN1_EVENT_MULTI=1`, a game's moneyline, spread and total may be held together (at most `PMUS_RN1_EVENT_MAX_MARKETS`, default 3; never two props). In both modes, whenever a new type is enabled, the **existing per-market caps apply to the whole game**: committed spend of all its markets ≤ `RN1.PER_MARKET_USD` and unpaired cost ≤ `RN1.RESIDUAL_CAP_USD`, added together with no netting, resting and in-flight orders included. `PMUS_RN1_EVENT_SPEND_USD` / `PMUS_RN1_EVENT_UNPAIRED_USD` can only lower them. Adding market types therefore cannot raise per-game risk. The heartbeat reports spend and unpaired per game under `market_types.events_at_risk`.

### Flags (all default off / unchanged)

| Flag | Default | Meaning |
|---|---|---|
| `PMUS_RN1_MARKET_TYPES` | `moneyline` | add `spread`, `total`, `team_total`, `prop`. An unknown word disables the feature |
| `PMUS_RN1_MKT_SPORTS` | `nba,nhl,nfl,cbb,cfb` | leagues read |
| `PMUS_RN1_MKT_PERIODS` | `fg` | add `1h`, `q1`…; 2nd half, Q4 and NHL periods are refused regardless |
| `PMUS_RN1_MKT_PER_EVENT` | 2 | candidates per game and type |
| `PMUS_RN1_MKT_REFRESH_S` / `_MAX_AGE_S` | 120 / 360 | re-verification period / verification lifetime |
| `PMUS_RN1_MKT_MAX_INTL_SPREAD` | 0.03 | widest international book usable as a fair |
| `PMUS_RN1_MKT_PRICE_TOL` | 0.12 | orientation price check |
| `PMUS_RN1_EVENT_MULTI` / `_MAX_MARKETS` | 0 / 3 | several markets of one game |
| `PMUS_RN1_EVENT_SPEND_USD` / `_UNPAIRED_USD` | per-market caps | can only lower |
| `PMUS_RN1_PROP_YES_ONLY` | 0 | props refused unless 1 (YES side only) |
| `PMUS_RN1_PROP_STATS` / `_LIVE` / `_MAX_FAIR_AGE_S` | `points,rebounds,assists` / 0 / 5 | prop guards: stat allowlist, pre-game only, quote at most 5 s old |

To enable spreads and totals in a disarmed deploy: `PMUS_RN1_MARKET_TYPES=moneyline,spread,total` with `PMUS_TWO_SIDED_INTL_GUARD=1` and `PMUS_TWO_SIDED_INTL_GUARD_REQUIRE=1` (already required by trading-first). Without the guard in require mode every line market is refused (`no_required_independent_fair`).

### Non-exact lines: not interpolated

Tested whether a fair for an unlisted line can be derived from its neighbours: leave-one-out probit interpolation between the two adjacent international lines (normal margin model), against the held-out line's own mid. Snapshot, books ≤ 4c wide.

| Sport | Type | n | Median error | p95 error | Within 1c |
|---|---|---|---|---|---|
| NBA | totals | 40 | 0.5c | 1.0c | 90% |
| CBB | totals | 32 | 0.3c | 0.7c | 100% |
| NFL | totals | 95 | 0.5c | 1.4c | 83% |
| NBA | spreads | 29 | 0.5c | 2.0c | 76% |
| CBB | spreads | 23 | 0.7c | 2.8c | 78% |
| NFL | spreads | 188 | 1.0c | 3.0c | 49% |
| CFB | spreads | 96 | 1.1c | 4.8c | 47% |
| CFB | totals | 30 | 0.9c | 6.0c | 57% |
| NHL | totals | 21 | 4.6c | 6.4c | 0% |

A band wide enough to cover the p95 error is larger than the 2c edge everywhere except basketball totals, and that result rests on one snapshot of 30–40 lines. Football spreads fail on key numbers (3, 7) and hockey fails because goals are discrete. **Non-exact lines stay refused** (`no_exact_line`, counted). Basketball totals are the one candidate worth retesting on recorded data. Script: `market_types/derived_line.py`.

## 5. Validation so far (THEORETICAL)

Recorder: `mkt_driver.py` + `mkt_sampler.py`, read-only public GETs, 4 s cadence, 30-minute slices, up to 44 strictly resolved pairs for games from 3.5 h after start to 1 h before. Started 03:39Z, runs until about 09:40Z on 30 Nov. Output: `<scratchpad>/rec_mkts/mkts_*.jsonl`.

First 0.41 h (28 markets; CFB late games in play, one NHL spread, one NBA prop):

| Book | Markets | US spread | Intl spread | Intl ≤ 3c wide | US mid moves ≥ 1c | Intl moved first | Fair − 2c at or inside the US touch | 1–2c behind | Modelled opening orders | Filled |
|---|---|---|---|---|---|---|---|---|---|---|
| CFB spread, in play | 13 | 1.4c | 4.2c | 72% | 187 | 78% | 4.3% | 50.8% | 116 | 0 |
| CFB total, in play | 13 | 2.0c | 15.6c | 58% | 169 | 69% | 12.5% | 36.7% | 106 | 0 |
| NHL spread, in play | 1 | 1.2c | 2.6c | 97% | 2 | – | 1.8% | 27.8% | 3 | 0 |
| CFB moneyline, 28 Nov tape (comparison) | 44 | – | – | – | – | – | 3.6% | 71.0% | 1,764 | 9 |

- The international venue leads the US venue on line markets as it does on moneylines (it moved first before 78% of CFB spread moves and 69% of total moves).
- A bid at fair − 2c sits 1–2c behind the US touch most of the time, as on CFB moneylines. The book reaches it rarely: 0 modelled fills in 225 opening orders at both fill models, so there is **no P&L evidence in either direction**.
- Before the 3c width rule the same replay showed 3 fills on CFB totals, all against international books 10c or wider. That is the fill the rule removes.
- Replay P&L for unsettled markets is marked at the last international mid and labelled MARKED; it is not a settlement.

Output: `market_types/REPLAY_20261129.txt`. Rerun on whatever has accumulated (repo root):

```
python3 analysis/l5/sports/market_types/replay.py <scratchpad>/rec_mkts <scratchpad>/rec_mkts/market_meta.json
```

Today's NFL (18:00Z) and NBA (20:30Z) games fall inside the recorder's window; they are the first tapes that can say anything about the tight, deep families.

## 6. Readiness per type

| Type | Verdict | Reason |
|---|---|---|
| Spread, full game (NBA, NFL, NHL, CFB, CBB) | **READY for disarmed deploy** | strict resolution, settlement equivalent, all limits cover it. Not validated for arming: no replay fills yet |
| Total, full game (same sports) | **READY for disarmed deploy** | as above. CFB and CBB totals often fail the 3c width rule, so expect few bids there |
| Team total, full game | **READY for disarmed deploy, NFL only in practice** | international family exists for NFL (124 of 374) and some NBA games; none for NHL, CFB, CBB. Thin international books (53% ≤ 3c) |
| 1st-half lines | **BLOCKED by default** (`PMUS_RN1_MKT_PERIODS`) | resolvable for NFL, but the fair may not be independent (same sizes on both venues) and Q1–Q3 books are 3–6c wide |
| 2nd half, Q4, NHL periods | **BLOCKED** | overtime wording / no international family |
| Player props, NBA | **BLOCKED** | US voids a non-playing player at the last fair price, international resolves No; international books 22c wide (0% ≤ 3c); 42 of 597 refused for name ambiguity. YES-only path exists behind `PMUS_RN1_PROP_YES_ONLY` but the width rule refuses it almost always |
| Player props, NFL / NHL; game props | **BLOCKED** | no international market, so no independent fair. A sportsbook fair would need The Odds API, which is unreachable from this environment |
| Non-exact (alternate) lines | **BLOCKED** | no defensible derived fair (section 4) |

## 7. Open-source components assessed

Cloned read-only into separate scratch directories; nothing was executed.

| Repo | Licence / state | Decision |
|---|---|---|
| `mberk/shin` | MIT, last commit Oct 2025, ships a Rust extension | **Adopted as a re-implementation** in `src/pmus_devig.py` (two-outcome closed form, n-outcome fixed point), with attribution and no dependency. `pmus_sports_line_fair` now returns `fair_yes_lo` / `fair_yes_hi` (Shin vs multiplicative). For a 1.10 / 7.50 line the two rules differ by 1.6c on each side, so the band matters on lopsided alternate lines. The controller's sportsbook path is shadow-only and still reads `fair_yes`; consuming the band there is not done |
| `sportsdataverse/sdv-reference-data` | **no licence file**, active | Rejected. Unlicensed data cannot be vendored, and its tables key on ESPN / NBA-stats ids. Both venues publish SportsDataIO, Sportradar and OpticOdds ids, which is what the resolver uses directly |
| `sportsdataverse/sportsdataverse-py` | MIT, active, 729 MB | Rejected as a dependency (size, ESPN-keyed). Possible later use: a player roster table to resolve the name-ambiguity refusals |
| `JacobiusMakes/betting-model-starter` | MIT, Sept 2026 | Rejected. A tutorial wrapper around a commercial odds API SDK; the de-vig lives in that SDK, not the repo; Kelly and CLV helpers are a few lines |
| `Synpath-ai/synpath` | MIT, active, Rust core | Rejected. A unified client for 16 venues behind its own hosted API and key. It normalises listings but does not verify line, period, settlement or orientation across venues, and it would add a trading-capable dependency to the image |
| `Polymarket/py-sdk` | MIT, active, official | Rejected for now. It wraps the same gamma and CLOB endpoints the resolver already calls and adds pydantic, httpx and eth-* to the image. It offers no line or orientation mapping. Its sports websocket (live scores) could become a second source of game state for the late cutoff; not investigated further |

## 8. Risks

- **Fair independence.** The whole design assumes the international book is an independent price. Identical top sizes on both venues in thin families suggest shared market makers. The width rule and the full-game default limit the exposure; they do not prove independence.
- **Correlation.** A game's moneyline and spread are close to the same bet. The per-event cap treats them as fully correlated, which is conservative for spread + moneyline and over-conservative for total + moneyline.
- **Pauses and cutoffs are tuned on moneylines.** The late cutoff (Q4, P3, last 10 minutes) is applied unchanged. A total can be decided well before Q4; a spread far from the line behaves like a favourite's moneyline. No type-specific tuning was attempted.
- **Verification is periodic.** A line that closes or re-lists internationally is noticed within 120 s (360 s worst case); in between, the guard's own quote-freshness rule (20 s) is the protection.
- **Name ambiguity is refused by surname + initial**, which also refuses both of two genuinely different players (Jalen / Jaylin Williams).
- **The replay harness models neither the per-event cap nor reward income**, and the recording so far is too short to conclude anything.

## 9. Not verified

- Live behaviour of the international websocket for spread / total tokens inside the guard (unit-tested with a fake; never run against the venue).
- Reward eligibility and payout for any line-market programme (published rows only).
- The venue's "last fair market price" procedure and the ASC / TSC / ASTATC contract PDFs.
- Whether NBA / CFB international "win the game by" text is always settled on the overtime-inclusive final score (assumed; NFL and CBB say so explicitly).
- Pinnacle / Odds API fairs for any of these markets (API unreachable here).
- `/v1/incentives` pagination: `pageToken` returned the first page again, so programme presence was measured per symbol on ten sample events, not exhaustively.
