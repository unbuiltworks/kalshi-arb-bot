# Esports mapping, ATP doubles live fair, TT/UTR coverage (2 Dec 2026)

Branch `dev/l5-esports-mapping`, from `dev/l5-hybrid-integ` @ `d245e51f3`.

Owner scope (verbatim): "development and read-only validation of CS2, Dota 2
and Valorant market mapping to international Polymarket and Kalshi. This is
not authorization for live esports trading."

Research and development only:
- no order, no credential, no sign-up, no account;
- nothing on Railway was read or changed;
- public endpoints only (PMUS gateway, gamma, CLOB `/book`, Kalshi), at most
  1 request per second per host, 17:55–18:50Z.

The intl market WebSocket is refused by this research session's network
proxy (HTTP 403 on upgrade). Intl prices were therefore read as CLOB `/book`
snapshots, round-robin at 1 req/s. That is the same read production's
snapshot refresher uses, but freshness here is "since our fetch", not "since
the last socket frame".

Data and scripts: `analysis/l5/sports/esports_doubles_tt_20261202/`
(`validate_mapping.py`, `sample_fair.py`, `summarize.py`, `mapping_*.json`,
`summary.json`, `samples_es_db.jsonl.gz`).

## 1. Flags (all default OFF)

| Flag | Effect |
|---|---|
| `PMUS_ESPORTS_FAIR_MAP=1` | Maps CS2 / Dota 2 / Valorant match winners to intl and Kalshi, and **logs** a live fair (`LIVE_FAIR ... trading="blocked"`). It also **turns on a hard order block** for every esports market. |
| `PMUS_ESPORTS_FAIR_LEAGUES` | Narrows the mapped leagues (default `cs2,dota2,valorant`). |
| `PMUS_ESPORTS_START_TOL_S` | Start-time tolerance (default 7200 s). |
| `PMUS_INTL_PARTICIPANT_MATCH=1` (existing) | Doubles defects fixed here (§3). |
| `PMUS_KALSHI_DOUBLES=1` (existing) | Now also matches a postponed match filed under its original date (§3). |

No setting in this code allows an esports order.

## 2. Esports mapping (read-only)

### 2.1 Matcher (`src/pmus_sports_xv.resolve_esports`)

**PMUS side:**
- only `sportsMarketType == "esports_match_winner"` is mapped;
- the PMUS `asc-`/`tsc-` map, handicap and total markets are never mapped;
- the market must be open, with one long and one short side labelled by
  `outcomes[0]` / `outcomes[1]`, and must have a `gameStartTime`.

**Intl side:**
- the event slug must start with `cs2-`, `dota2-` or `val-`;
- the market used is the event's **own** market (slug == event slug, type
  `moneyline`, "Match Winner");
- the map winners (`-game1`, `-game2`, `child_moneyline`) carry the same team
  outcomes and are never used.

**Identity:**
- Both venues carry the **PandaScore team id**: PMUS
  `marketSides[].team.providerIds`, intl `event.teams[].providerId`.
- 181 of 182 PMUS sides found their intl team by that id. The one exception
  was an intl event outside the first listing window, and the matcher found it
  through search.
- When both venues have ids for both sides, the ids decide. A disagreement
  refuses; names are not tried.
- Otherwise the full normalised names must be equal. There is no
  prefix, subset or abbreviation matching.

**Time:**
- The intl start must be within 2 h of PMUS's. Observed differences were 0 to
  ±15 min.
- Slug dates are never used. They differ: `aec-valorant-9z-uw-2026-12-04` is
  `val-9z-uw1-2026-12-03`.

**Uniqueness and orientation:**
- Exactly one candidate may qualify.
- If intl lists the teams in the swapped order, its second token is used.

**Format:**
- The best-of comes from the intl title, e.g. "(BO3)" gives 3.
- It is used **only** for the logged fair.
- It is **never** fed to `esports_late`, the existing fail-closed phase rule,
  which still answers `esports_format_unknown`. A test checks this.

**Exact-slug cross-check:** some intl slugs equal PMUS's
(`cs2-btf-mouzn-2026-12-02`), and the existing exact-slug resolver already
maps those today with the flag off. With the flag on, the esports matcher must
agree with that token, or nothing is mapped.

**Kalshi (`pmus_sports_kalshi.esports_match`):**
- Series used: `KXCS2GAME`, `KXDOTA2GAME`, `KXVALORANTGAME`. The map and
  three-way series are never used.
- The event ticker's `YYMONDDHHMM` is US Eastern time, and must be within 2 h
  of the PMUS start.
- The event must have exactly two markets.
- Sides match one-to-one, either by full name (accents folded) or by exact
  code against the PMUS abbreviation.
- The rule must be a binary "X wins the ... <game> match", with no map, total
  or spread.
- For a best-of-2 (which can end level), Kalshi is dropped from the band:
  PMUS and intl settle a tie at 0.50, but a Kalshi "X wins" contract pays NO.

### 2.2 Live validation, 2 Dec 18:00–18:50Z (every open PMUS esports match winner)

**Intl mapping:**

| Game | PMUS open | Intl mapped | By id |
|---|---|---|---|
| CS2 | 65 | **65** | 65 |
| Dota 2 | 7 | **7** | 7 |
| Valorant | 19 | **19** | 19 |

**Kalshi mapping:**

| Game | Kalshi mapped | Kalshi unmapped, with reason |
|---|---|---|
| CS2 | **53** | 12: 10 have no Kalshi event; 2 are named differently ("ALKA GAMING" vs "ALKA") |
| Dota 2 | **6** | 1: no Kalshi event |
| Valorant | **14** | 5: 3 have no event; "Kiwoom DRX" vs "DRX"; "Shopify Rebellion Black" vs "Shopify Rebellion" |

The intl best-of format was read on 91 of 91 markets (85 BO3, 6 BO1).

**Manual check.** 20 mappings were checked by hand, including every special
case: Kiwoom DRX ↔ DRX, Grêmio, Envy +10 min, 4iki listed 11-28, and Kalshi
listing the other team first (NIP/AUR → AUR). In all 20:
- the intl token pays the PMUS YES team;
- the intl market is the series "Match Winner";
- the Kalshi ticker is the PMUS YES team's, with a full-match rule.

Errors found: **0**.

No swapped intl order occurred live. Swapped order is covered by tests.

**Fair, logged only** (`esports_combine`: intl primary, Kalshi may widen or
refuse; refusal above 0.04 disagreement, spread ceiling 0.06):

| Phase | Markets | Samples | Fair available | Intl spread (median) | Thinner touch, USD (median) | Intl vs Kalshi mid diff, median / p90 | Within 0.04 |
|---|---|---|---|---|---|---|---|
| CS2 in play | 3 | 84 | **96.4 %** | 0.01 | 8 | 0.010 / 0.030 | 96 % |
| Dota 2 in play | 4 | 108 | **94.4 %** | 0.01 | 55 | 0.010 / 0.035 | 92 % |
| CS2 pregame | 61 | 61 | 63.9 % | 0.05 | 4 | 0.010 / 0.025 | 100 % |
| Valorant pregame | 18 | 18 | 77.8 % | 0.03 | 31 | 0.010 / 0.040 | 100 % |

How to read the fair results:
- The in-play refusals were `live_fair_disagree` on a fast-moving Dota map.
- Finished matches were excluded: their intl book collapses to a lone 0.999
  bid.
- No Valorant match was in play during the sample.
- Pregame refusals are wide early books (spread > 0.06).
- Kalshi prices were unchanged for a median of 18–22 s in play.

### 2.3 Trading block (proof)

`Engine.place` (one hook in `src/pmus_sports_two_sided.py`, before any send or
reservation) calls `pmus_sports_xv.esports_order_block`. While
`PMUS_ESPORTS_FAIR_MAP=1` it refuses every esports order and logs
`place_refused_esports`. "Esports" means either:
- the league is any esports code; or
- the engine's `is_esports` says so (for example, state type `esports`).

`LiveFair.band` returns `None` for every esports slug. The fair is logged and
never returned to the engine.

`tests/test_pmus_esports_fair_map.py` proves the block:
- **Control.** Without the flag, `Engine.place` sends an esports order. The
  engine's own esports rule lives in the decision paths, not in `place`, so
  the gate is what stops orders.
- **Flag on.** For 4 esports slugs × 5 stages (open, extend, complete, exit,
  `rn1_extend`) × maker and taker:
  - zero orders reach the venue;
  - this holds even with a best-of in the state;
  - it holds even with the owner-only `ESPORTS_UNKNOWN_FIRST_MAP` forced on.
- **State only.** A state typed `esports` is blocked whatever the league code.
- **Other sports.** Non-esports orders are unaffected.

## 3. ATP doubles: live fair

Live mapping, 35 open doubles markets:
- **Intl: 34 of 35** (atpdb 27 of 28, wtadb 7 of 7). Before the fixes it was
  26 of 35. The one left is not listed on intl.
- **Kalshi atpdb: 14 of 15** of the Kalshi events that exist (before: 10).
  Kalshi lists no other day yet, and `KXWTADOUBLES` has 0 open markets.

Defects fixed:
1. **Compound surnames.** Intl keeps one word of a compound surname, for
   example "Couto Loureiro"→"Couto", "Mansilla Diez"→"Diez",
   "Reyes-Varela"→"Reyes". Matching is now at word level, by prefix or suffix.
2. **Two-letter initials in capitals** ("Tsitsipas PE") are now dropped.
3. **Transliteration.** One surname, at least 7 letters, may be one letter
   apart (Belozertsev/Bilozertsev, Uzhylovskyi/Uzhylovsky). The other partner
   must match exactly.
4. **Doubles start tolerance** is now 3 h, up from 1 h. Order of play slips:
   15:00 on PMUS was 13:00 on intl.
5. **Kalshi postponed matches.** Kalshi keeps a postponed match under its
   original date (`26DEC02` for a match PMUS starts on 3 Dec). The matcher now
   also tries the previous day, for doubles only.

The tests are in `tests/test_pmus_doubles_mapping_20261202.py`, built from
these live names. They also cover the cases that must still be refused.

Live fair on the two atpdb matches in play: 54 samples.

| Measure | Result |
|---|---|
| Fair available | 16.7 % |
| Intl spread, median | 0.13 |
| Mid difference, intl vs Kalshi (median) | 0.015 when both are tight |

The fair works whenever the intl book is inside the 0.06 spread ceiling. On
these two Challenger matches it mostly was not: thin books, with a median of
$9 at the touch. This is a data limit, not a mapping defect.

No WTA doubles match was in play. Pregame books were 0.46 wide with $2 at the
touch.

## 4. Table tennis / UTR coverage

Open PMUS markets by match day (gateway, 2 Dec 18:00Z):

| Competition | 2 Dec | 3 Dec | 4 Dec | Intl lists it? | Intl in play | Kalshi |
|---|---|---|---|---|---|---|
| UTR | 51 | 111 | 23 | yes (100+ open) | empty (book cleared at start) | no series |
| Setka Cup UA | 45 | 37 | – | yes (100) | empty | 0 open |
| Setka Cup MD | 18 | – | – | yes (28) | empty | 0 open |
| Setka Cup CZ | 13 | – | – | yes (21) | empty or one-sided | 0 open |
| Czech Liga Pro | 6 | 49 | – | **no** (0 open) | – | 0 open |
| WTT / TT Elite / TT Cup | 0 open | – | – | 0 open | – | 0 open |

In-play behaviour is from the 2 Dec 17:20Z sample in
FAIR_COVERAGE_PIPELINE_20261202.md. It was not re-sampled here.

All 9 Kalshi table-tennis series checked had 0 open markets: `KXTABLETENNIS`,
`KXTTMATCH`, `KXWTTMATCH`, `KXTTELITEGAME`, `KXTTELITEMATCH`,
`KXITTFMENMATCH`, `KXTABLETENNISMATCH`, `KXWTABLETENNISMATCH`,
`KXTTSTARMATCH`.

**No free, verified in-play source exists for any PMUS table-tennis or UTR
competition today.**

## 5. Vendor trials (not signed up; the owner decides)

The vendor pages could not be opened from this session: `oddspapi.io` and
`sportsgameodds.com` do not resolve here. Every figure below comes from search
snippets and is a **vendor claim**.

| Vendor | Free tier / trial | Sign-up needs | Live TT / UTR claimed | Limits | Terms risk |
|---|---|---|---|---|---|
| OddsPapi | free key, no card | email account | TT in-play listed (REST on free tier; WebSocket paid); UTR pregame in tennis pages | 250–500 requests/month (sources disagree) | bookmaker-scraped; redistribution terms unread |
| SportsGameOdds | $0 Amateur plan; 7-day trial on all plans | account (card likely for paid) | TT page claims live and upcoming | Amateur: 2.5k objects/month, 10 requests/min, **10 min updates** (useless in play); Rookie $99, Pro $299 | unread |
| Odds-API.io | new free keys **paused** since 27 Aug 2026; Solo £49/month | paid account | live on paid plans; TT not confirmed | Solo: 5,000 requests/hour | unread |
| Betfair Exchange | delayed app key: free | Betfair account (KYC) | TT in-play markets exist; coverage unverified | delayed key: 1–180 s delayed snapshots, no streaming; live key £299 plus approval | **high**: commercial use needs Betfair approval |
| BETER (Setka Cup official data) | no public trial | B2B contract | official Setka live data and odds | – | operator-only: **high** |
| UTR / Sportradar | no public feed | B2B | Sportradar–UTR partnership; odds not confirmed | – | **high** |

### A 24 h trial evaluation, if the owner signs up

The owner would provide the key through the environment's credential form,
never in chat.

1. **Coverage.** For each PMUS TT/UTR market that day, check whether the
   vendor has the same match (same players, start within 10 min). Report the
   percentage per competition, pregame and in play.
2. **Latency.** Compare the vendor's price-change time with the PMUS tape's
   touch moves on the same match. Report the median and p90 lead or lag, and
   the gaps longer than 15 s.
3. **Agreement.**
   - Vendor de-vigged mid vs PMUS mid at the same instant. Report the median
     and p90, and the percentage within 0.04.
   - Count the cases where the vendor moved first and PMUS followed.
4. **Usability.**
   - Percentage of in-play time with a two-sided price no older than 15 s.
   - Requests used against the quota.
   - Settlement or void-rule differences from PMUS.

Pass bar suggested for any use as a fair:
- at least 80 % in-play coverage;
- p90 staleness of 15 s or less;
- median agreement of 0.02 or less.

## 6. Regression

| Check | Result |
|---|---|
| Full suite, sequential | 26 failed, 8,483 passed, 27 skipped, 1 xfailed. The failing set is **identical** to the 26 baseline ids. |
| Flag-off harness ×4 | `qa1..qa4` byte-identical |
| Route B (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`) | stream and stdout byte-identical to `rb2_rcwt` |
| New tests | `tests/test_pmus_esports_fair_map.py` (54) and `tests/test_pmus_doubles_mapping_20261202.py` (14) all pass. On the base source, all but 9 fail or error; the 9 that pass are the flag-off, fail-closed and near-miss controls. `tests/test_pmus_fair_coverage.py` still passes (16). |
