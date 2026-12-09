# Live fair coverage for table tennis, UTR, doubles and esports (2 Dec 2026)

Branch `dev/l5-fair-coverage`, from `dev/l5-hybrid-integ` @ `a6d6875d5`.

This was research and development only:
- no order was placed;
- no credential, key or sign-up was used;
- nothing on Railway was changed (logs were read read-only with quoted phrase filters; `L5_LIVE_HB` was never read).

Public endpoints were read at 1 request per second or slower, between 17:00 and 17:35Z on 2 Dec 2026:
- gamma `/sports`, `/events`, `/public-search`;
- CLOB `/book`;
- PMUS gateway `/v1/events?live=true`;
- Kalshi `/series`, `/markets`.

The recorded fixtures are in `tests/fixtures/fair_coverage_20261202.json`.

## 0. Answer in one table

| Market type | Intl lists it? | Intl live book (measured) | Our mapping (before) | Verdict | Fix here |
|---|---|---|---|---|---|
| Table tennis `setkamecz` | yes (series 12331) | **Empty or one-sided in play.** The book is cleared at start (`clearBookOnStart=true`) and not re-quoted. Pregame books are thin: $22–85 liquidity, 10–14c wide, or a 0.03/0.97 placeholder | mapped (reward-led flag), 130/131 | **MISSING DATA** (provider-thin), not a subscription defect | none possible; snapshot back-off stops the dead book from starving others |
| Table tennis `setkameua` / `setkamemd` | yes (12329 / 12330) | same as cz: in play every sampled book is `bids [] asks []` | **none.** Intl slug and abbreviations differ (`setkameua-bohd-volynet` vs `aec-setkameua-zaiboh-volole`) | **INTEGRATION DEFECT** (mapping) for pregame; **MISSING DATA** live | `PMUS_INTL_PARTICIPANT_MATCH`: 9/9 live markets mapped |
| Table tennis `wtt` | series exists (12951), but its last open event was 18 Nov | n/a | none | **MISSING DATA** (today's matches not listed) | the matcher covers it if intl lists it |
| UTR | yes (13263) | in play: empty (`bids [] asks []`, cleared at start) | **none.** Names are reversed ("Chacon, Andrea" vs "Andrea Chacon") | **DEFECT** (mapping) for pregame; **MISSING DATA** live | matcher: 10/10 live markets mapped |
| ATP doubles `atpdb` | yes (11632) | **live and liquid**: 0.77/0.88, $9.8k liquidity, last change 0 s | the reward-led resolver (flag) **fails**: slug dates compared (PMUS listing date 29 Nov vs intl 1 Dec) and "Oliveira B (2002)" → `oliveira2002` | **INTEGRATION DEFECT** | matcher maps it; also Kalshi `KXATPCHALLENGERDOUBLES` (`PMUS_KALSHI_DOUBLES`) |
| WTA doubles `wtadb` | yes (11633) | pregame books $28–332 liquidity; not sampled in play | none | **DEFECT** (mapping); live depth unverified | matcher (no live PMUS market today to test end to end) |
| Esports cs2 / dota2 / valorant | yes, deep | **live and liquid**: 1c spreads, $47k–138k liquidity, last change 0 s | none. Intl slugs carry suffixes or other codes (`cs2-envy-nxs1`, `dota2-gl-rise1`, `val-gs4-ff3`, `cs2-ttgesp-fal`) | data exists; the mapping gap is a defect, but esports is **fail-closed by design** (`late_for` unknown format; reward-led keeps it closed) | **not mapped** (left fail-closed; owner decision) |

Kalshi lists **no open market** for table tennis, even though the series exist: `KXTABLETENNIS*`, `KXTTMATCH`, `KXWTTMATCH`, `KXTTELITEGAME`, `KXITTFMENMATCH` all show 0 open. It has no UTR series and 0 open `KXWTADOUBLES`. It does list:
- `KXATPCHALLENGERDOUBLES` (32 open), whose rule names the match the way PMUS does;
- `KXITFDOUBLES` / `KXITFWDOUBLES`;
- esports `KXCS2GAME` (134 open), `KXDOTA2GAME` (16), `KXVALORANTGAME` (50), `KXLOLGAME` (8).

## 1. The pipeline, stage by stage (code)

**Provider ("international").** This is Polymarket's international venue.

- Discovery and identity come from gamma (`https://gamma-api.polymarket.com`): `/markets?slug=`, `/events?slug=`, `/public-search`.
- Prices come from the public CLOB market WebSocket `wss://ws-subscriptions-clob.polymarket.com/ws/market`, which carries `book` and `price_change` frames (`IntlBook.ingest`).
- With `PMUS_INTL_SNAPSHOT_REFRESH` on (on in production, per the `INTL_SNAPSHOT_REJECT` lines), `GET https://clob.polymarket.com/book` snapshots are validated by `IntlGuard.snapshot_check`.
- gamma `/sports` lists 497 sports. These include every league in question: setkamecz/ua/md, wtt, wttmen/wom, utr, atp-doubles, wta-doubles, itf, cs2, dota2, val, lol, plus ttelite/ttcup/czechligapro.

**Matching** (`resolve_market`, run on a background thread by `IntlGuard._resolve_one`). The resolvers are tried in order:

1. `resolve_token`: exact slug `aec-X`↔`X`. This covers team sports. Inside it:
   - `resolve_by_names` covers singles for `atp,wta` only;
   - `pmus_reward_led.resolve_intl` (with `PMUS_RN1_REWARD_LED_FAIR=1`) covers the `setkamecz-` and `atp-doubles-` prefixes only.
2. `resolve_two_sided`: CBB nicknames.
3. **NEW, flag-gated:** `resolve_by_participants`.
4. `resolve_three_way`: `atc-` soccer.

**Subscription.** `Engine.guard_tracked()` lists the active markets plus the ranking, rotation and scale watch lists. `IntlGuard.track()` sets `tokens` to that list. The socket thread resubscribes whenever the token set changes, and each new subscription returns a full `book` for every asset.

**Freshness.**
- `IntlBook.top[a]["t"]` is the time of the last frame or validated snapshot.
- The guard and `intl_fair` use `PMUS_TWO_SIDED_INTL_GUARD_MAX_AGE_S` (20 s).
- Live fair uses `PMUS_LIVE_FAIR_MAX_AGE_S` (15 s), `PMUS_LIVE_FAIR_MAX_SPREAD` (0.06) and a two-sided top.
- A quiet book sends no frames. Only a snapshot of an **unchanged, valid** book re-dates it. Placeholder, wide (> 0.10), one-sided and crossed snapshots are refused.

**Normalisation.**
- Orientation: PMUS YES = outcome[0] = the long side. A resolver returns the intl token that pays when PMUS YES wins; a swapped intl order takes the second token.
- The mid is (bid + ask) / 2. No vig removal is needed, because both sides are one CLOB book.
- Band: in `live_fair.combine`, half-width = spread/2 + 0.005 + 0.001 × age + disagreement. The settled intl band (`intl_fair_band`) needs `RN1_FAIR_STABLE_S` of calm history.

**Consumption.** `Engine.rn1_directional_prob` checks, in order:

1. soccer;
2. LIVE phase with `PMUS_LIVE_FAIR` → `rn1_live_fair`. Here intl is primary and Kalshi confirms; a disagreement above 0.04 refuses. **None = fail closed.**
3. the settled intl band;
4. `RN1_TF_PREGAME_KALSHI_FAIR`;
5. `RN1_DIR_SHARP` (the sportsbook shadow, which has no in-play rows).

Two side paths also consume the fair:
- `_guard_alt_fair` (`PMUS_INTL_GUARD_SOURCE_AWARE`) lets a fresh Kalshi reading stand in when intl is stale.
- `pmus_sports_kalshi.series_of` maps nba, nhl, nfl, cfb, cbb and atp, plus ITF under the reward-led flag.

## 2. Why the setkamecz price was not fresh on 124 of 130 mapped quotes

It is not a subscription, matching or staleness-rule defect. The provider's book has no usable two-sided price in play.

1. **Books are cleared at the start.** Every intl market sampled has `clearBookOnStart: true` (table tennis, UTR, doubles, esports and ITF alike).
2. **Table tennis is not re-quoted in play.** CLOB `/book` at 17:20Z:
   - every Setka/UTR match that started at 16:55–17:15 read `bids [] asks []`, last changed about 1,140 s earlier (the clear);
   - in-play `setkamecz-blazekj-mirosla` showed only asks (0.01, 0.64, 0.80);
   - finished matches showed a lone 0.99 bid.
3. **Pregame books are a thin reward ladder.** Liquidity is $22–85 (rewards min size 50, max spread 4.5c), typically 0.43/0.57 or a 0.03/0.97 placeholder, and the last change is often 10–90 minutes old.
4. **Production agrees.**
   - The snapshot refresher refused one setkamecz token **963 times** on 1 Dec: `wide_spread` up to 08:14Z, then `one_sided` from the match start.
   - Today every setkamecz `LIVE_FAIR` line reads `live_fair_no_fresh_source` with `by_source.intl: null`.
   - The 6 "fresh" readings fit the full `book` a resubscription delivers just before the clear, which then ages out after 15–20 s.

The ATP doubles evidence shows the same pipeline working when the provider has data. On 1 Dec 01:20Z, `aec-atpdb-brownkuhar-depenperez` went `ok:true source live:intl` (spread 0.03, age 0). It then alternated with `no_fresh_source` as the quiet book aged past 15 s.

## 3. Defects fixed (all default OFF, failing-first tests)

### 3.1 `PMUS_INTL_PARTICIPANT_MATCH` (`src/pmus_sports_xv.py`)

This maps by **participants plus start time** for `setkamecz, setkameua, setkamemd, wtt, utr, atpdb, wtadb`. Leagues can be narrowed with `PMUS_INTL_PARTICIPANT_LEAGUES`. Esports is not in the prefix map, so it is never mapped.

The resolver runs only after every existing resolver has refused, so markets that already mapped are unchanged. It returns a token only if all of the following hold, and only when exactly one intl market qualifies:

- **Intl market:** the slug has the league's intl prefix; event and market are open; the market is the event's own `moneyline` with 2 outcomes and 2 tokens.
- **Start time:** PMUS `gameStartTime` and the intl market's `gameStartTime` are within 600 s for table tennis (pairs repeat within a day: `-dh2`) or 3,600 s otherwise (`PMUS_INTL_PARTICIPANT_START_TOL_S`). Slug dates are never used.
- **Names, singles:** every name word is equal, in any order within a name, and "(2005)" disambiguators are dropped. A single word never matches.
- **Names, doubles:** both partners' surnames match (initials dropped, compound suffix allowed).
- **Orientation:** a swapped intl order takes intl's second token.

Live check against real gamma (flag on, 21 live PMUS markets at 17:25Z):
- **20 mapped**: 10 UTR, 7 setkameua, 2 setkamemd, 1 atpdb;
- WTT: none, because intl does not list that match.

Tests in `tests/test_pmus_fair_coverage.py`:
- flag off: unmapped;
- TT picks the 17:00 match among Zaika's four;
- UTR reversed names;
- atpdb listing date plus "(2002)";
- swapped order → second token;
- start-time tolerance and missing start → None;
- two candidates → None;
- wrong opponent, wrong prefix, wrong type, closed → None;
- league allowlist and esports excluded;
- name keys.

### 3.2 `PMUS_INTL_SNAPSHOT_REJECT_BACKOFF_S` (`src/pmus_sports_xv.py`)

**Defect.** `snapshot_once` fetches the stale tokens oldest first. A book refused for its content is never re-dated, so it stays the oldest forever. With 9 or more such books, every cycle's 3-fetch budget goes to them, and a valid quiet book is never re-confirmed. That fair then expires after 15–20 s, which is the atpdb flip-flop above.

**Fix.** With N > 0 seconds set, a token refused as `one_sided`, `wide_spread`, `placeholder` or `crossed` is not due again for N seconds. A transient failure (`fetch_failed`, `cached`, `conflict`, `changed_stale_ts`) is not backed off. The change only reduces requests and never re-dates a book.

**Tests.**
- `test_refused_books_starve_a_valid_quiet_book_without_backoff` documents the defect; it passes on the base too.
- `test_backoff_lets_the_valid_book_be_reconfirmed` fails on the base and passes with the fix.
- `test_backoff_default_is_off`.

### 3.3 `PMUS_KALSHI_DOUBLES` (`src/pmus_sports_kalshi.py`)

`atpdb` → `KXATPCHALLENGERDOUBLES`, with doubles side matching. Each PMUS partner's surname words must end the paired Kalshi partner's name, as a one-to-one pairing. For example, "Ambrogi L E / Farjat T" ↔ "Luciano Emanuel Ambrogi / Tomas Farjat".

- The settlement check reuses the existing full-match rule (`kalshi_settlement_ok`): "... wins the Ambrogi L / Farjat vs Oliveira B (2002) / Rodrigues professional tennis match ...".
- The match date comes from `gameStartTime` (26DEC02), not the slug.
- With the flag off, `pm_sides` adds no `raw_names` and `series_of('atpdb')` is None, so behaviour is unchanged.

Tests: flag off unmapped; flag on maps the long side and `kalshi_resolve` accepts the rule; a wrong partner is refused.

**Not changed:**
- `src/pmus_reward_led.py` is not owned by this workstream. Its `resolve_intl` keeps the slug-date and `(2002)` limits; the new resolver covers both cases.
- No fail-closed default was weakened. Freshness, spread and disagreement limits are untouched.

### 3.4 What the fixes can and cannot buy

| Type | With these flags |
|---|---|
| `atpdb` | **Live** intl fair when the intl book is fresh, plus Kalshi confirmation or `_alt_verdict`. Gain: real. |
| `wtadb` | Mapping only; live depth unverified. |
| `setkame*` / `utr` | Pregame mapping only. **In play there is still no fair**, because the provider has none. |
| `wtt` | Nothing until intl lists the match. |

A live table-tennis or UTR fair needs a different source (§4) or the owner's pairing-only proposal in REWARD_CAMPAIGN_READINESS §1.3.

## 4. External feeds for these markets

Rules followed: public docs and status pages only, no sign-up or key. This session's network did not resolve `odds-api.io` or `oddspapi.io`, so their pages were not read; their figures below come from search snippets and are labelled as vendor claims.

| Source | Table tennis (Setka / Liga Pro) | Esports | UTR | Doubles | Latency | Cost / month | Terms risk |
|---|---|---|---|---|---|---|---|
| **Polymarket intl** (in use) | **Verified listed, verified empty in play** | **verified deep in play** | listed, empty in play | **verified live (atpdb)** | **push** (WS); measured last-change 0 s on liquid books | free | public read; current use |
| **Kalshi public API** (in use) | series exist, **0 open (verified)** | **verified open**: CS2 134, Dota2 16, Valorant 50, LoL 8 | none | **verified** ATP Challenger doubles 32, ITF doubles; WTA doubles 0 | poll (2 s in our reader) | free | public read; current use |
| OddsPapi | **vendor claim**: Czech Liga Pro, TT Cup and TT Elite at 647–675 finished matches a day; in-play endpoints | vendor claim: CS2/LoL/Dota/Valorant odds | not checked | not checked | vendor claim; not measured | not verified (page unreachable) | bookmaker-scraped aggregate; redistribution terms unread |
| SportsGameOdds | **vendor claim**: table tennis page with live and in-game odds | not checked | – | – | vendor claim | **vendor list**: $149 (Rookie) / $499 (Pro); table tennis coverage per tier unconfirmed | unread |
| Odds-API.io | not verified (unreachable) | – | – | – | – | – | – |
| PandaScore | – | stats and timelines, **not odds** (competitor claim); free tier 1,000 requests/hour (vendor) | – | – | – | paid tiers not public; third-party claims €1.6k–4k/month for live | stats plans reportedly forbid betting use: **high** |
| Abios / GRID | – | official esports data | – | – | – | custom / quote (third party) | B2B contract: **high** |
| Betfair Exchange | not verified | – | – | – | Stream API needs the Live key | £299 one-off Live key activation (Betfair docs via search); commercial use needs approval and more fees | **high** (exchange account, approval, commercial terms) |
| BETER / Setka Cup (official TT data) | official data producer (vendor: ~6,500 TT matches a month to operators) | – | – | – | push (operator feeds) | B2B quote | operator-only: **high** |
| Pinnacle / resellers | not verified | – | – | – | – | – | public API status unconfirmed |

Recommendations:
- **Esports.** The free, verified sources (intl WS and Kalshi) already cover live CS2, Dota 2 and Valorant with deep books. The blocker is our deliberate fail-closed (format and late rules, unmapped slugs), not the data. Enabling it is an owner decision that needs a separate esports matcher plus `esports_format` wiring.
- **Table tennis / UTR in play.** No free verified source exists. The only candidates are paid aggregators (vendor claims, unverified latency) or B2B official data. A paid trial would be needed to measure true in-play latency before any of them could serve as a fair. That is out of scope here (no sign-up).
- **Doubles.** Covered for free by intl plus Kalshi once the two flags here are on.

Sources (search snippets):
- https://oddspapi.io/blog/table-tennis-odds-api/
- https://sportsgameodds.com/sports/table-tennis-odds-api
- https://sportsgameodds.com/pricing
- https://pandascore.co/pricing
- https://oddspapi.io/blog/pandascore-api-alternative-free-esports-odds/
- https://citoapi.web.app/blog/esports-api-pricing-comparison-2025
- https://betfair-datascientists.github.io/api/apiappkey/
- https://europeangaming.eu/portal/latest-news/2021/06/30/95336/beters-personal-record-7500-matches-of-setka-cup-for-sportsbooks-per-month/

## 5. Suggested env for a shadow check (not applied anywhere)

```
PMUS_INTL_PARTICIPANT_MATCH=1
PMUS_INTL_SNAPSHOT_REJECT_BACKOFF_S=60
PMUS_KALSHI_DOUBLES=1
```

Watch for:
- `LIVE_FAIR ok:true` on `atpdb` / `wtadb`;
- `snap_backoff_skip` in the guard status.

Expect setkame* and UTR to stay `live_fair_no_fresh_source` in play. That is the correct fail-closed answer.

## 6. Regression

| Check | Result |
|---|---|
| Full suite, sequential | 26 failed, 8,372 passed, 28 skipped, 1 xfailed. The failing set is **identical** to the 26 baseline ids. |
| Flag-off harness ×4 (`AB_SLOTS=3`; `AB_SLOTS=4 AB_PD=1 AB_ROT=1`; `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`; `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1`) | byte-identical to `qa1..qa4` |
| Route B (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`) | stream and stdout byte-identical to `rb2_rcwt` |
| New tests (`tests/test_pmus_fair_coverage.py`) | 16 pass. Before the fix, 9 failed; the 7 that passed are the flag-off, fail-closed and defect-documenting cases. |
