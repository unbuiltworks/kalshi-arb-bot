# Morning coverage 29 Nov 2026: Kalshi as the independent fair for tennis and esports

All of this is THEORETICAL or diagnostic: public books read without a key, nothing placed, nothing filled, no P&L.
Sources: `analysis/l5/sports/coverage/funnel.py` (snapshots 13:59Z, 14:17Z, 14:32Z, copied under `coverage/snapshots/`),
`coverage/tri_venue_sampler.py` frames from 14:02Z to 14:41Z, read with `coverage/tri_analyze.py`
(`coverage/snapshots/tri_20261129T1402_1441Z.json`).

## 1. Funnel (14:32Z, live or starting in the next 6 h, Kalshi as the fair)

The first failing reason counts the stage where each market dropped out. "edge ok" means floor(Kalshi bid − 2c) is at or above the US best bid.

| title | when | US mkts | Kalshi mapped 1:1 | oriented (names + price) | settlement ok | fair ok | not late | edge ok | first failing reason |
|---|---|---|---|---|---|---|---|---|---|
| ATP / WTA main tour | — | **0** | — | — | — | — | — | — | not listed on the US venue today (off-season) |
| ATP Challenger | live | 8 | 8 | 8 | 8 | 6 | 5 | 1 | fair−2c behind US touch 4; fair outside 3–97c 2; set 3 1 |
| ATP Challenger | next | 27 | 23 | 23 | 23 | 23 | 23 | 0 | fair−2c behind touch 23; one name only 3; not listed 1 |
| Davis Cup | live+next | 2 | 2 | 2 | 2 | 2 | 2 | 1 | fair−2c behind touch 1 |
| ITF women | live | 7 | 7 | 7 | 7 | 6 | 5 | 3 | behind touch 2; Kalshi spread 4c 1; state unreadable 1 |
| ITF women | next | 48 | 10 | 9 | 0 | — | — | 0 | Kalshi not listed 38; walkover pays differently 9 |
| ITF men | next | 116 | 6 | 5 | 0 | — | — | 0 | Kalshi not listed 110; walkover pays differently 5 |
| WTA 125 | next | 1 | 0 | — | — | — | — | 0 | Kalshi has one name only |
| ATP / WTA doubles | 2 | 2 | 0 | — | — | — | — | 0 | Kalshi not listed |
| UTR | next | 17 | 0 | — | — | — | — | 0 | no Kalshi series |
| table tennis (Setka, WTT) | all | 140 | 0 | — | — | — | — | 0 | no Kalshi series |
| CS2 | live+next | 6 | 6 | 6 | 0 | — | — | 0 | US rule text does not say what a match that starts and is then forfeited pays |
| Valorant | next | 6 | 5 | 5 | 0 | — | — | 0 | same; 1 not listed |
| Dota 2 | live+next | 3 | 3 | 0 | 0 | — | — | 0 | Kalshi spread over 10c 2; US one-sided 1 |

Settlement texts, read from both venues on 29 Nov:
- Tennis, US: "If a player retires or is disqualified during the match, the market will settle to the official winner"; a walkover or a match that never starts pays the last fair market price.
  - Kalshi ATP Challenger and Davis Cup say the same: a retirement goes to the winner; a walkover or cancellation pays the fair price. They are **compatible before the match and in play**.
  - Kalshi ITF (KXITFMATCH, KXITFWMATCH) pays a walkover at **$0.50**. They are compatible **in play only**.
- Esports, US (CS2): "settle to the winner … If the match ends in a tie, the market will settle to $0.50 … does not begin due to a forfeit … last fair market price". It says nothing about a match that starts and is then forfeited.
  - Kalshi: "begins and is subsequently forfeited … official result"; it says nothing about a tie.
  - Two clauses are unconfirmed, so the adapter refuses.

## 2. Lead/lag (14:02–14:41Z, 18 to 28 markets, **one read every 3 s per market**)

The sampler cycles round-robin within the shared-IP read budget, so the cadence is 3 s, not the 1–2 s asked for. A lead under 3 s cannot be resolved.

| | tennis via Kalshi | tennis via intl | esports via Kalshi | esports via intl |
|---|---|---|---|---|
| in-play market-hours | 6.62 | 6.62 | 1.18 | 1.18 |
| fair two-sided % | 85.6 | 91.4 | 84.5 | 92.5 |
| fair usable % of in-play | 72.2 | 76.5 | 81.6 | 83.2 |
| fair spread median / p90 | 1c / 3c | 1c / 2c | 1c / 2c | 1c / 1c |
| US mid − fair mid, median / p90 | 0c / 2c | 0.5c / 3c | 1c / 2c | 1c / 3c |
| US mid moves: fair already there | **59.0%** (402 moves) | **83.5%** (425) | 77.6% (76) | 83.1% (77) |
| fair moves: US already there | 44.0% (468) | 22.9% (672) | 37.5% (80) | 36.4% (220) |
| fair−2c bid at, inside or crossing the US touch | 6.1% | 10.4% | 11.0% | 21.3% |
| fair−2c bid 2c behind the US touch | 60.0% | 45.7% | 31.5% | 24.9% |
| US ask later trades down to the fair−2c bid within 60 s / 300 s | 18.3% / 45.2% | 17.3% / 45.2% | 16.0% / 45.8% | 17.8% / 48.9% |

Reading:
- **Kalshi does not lead the US venue.** When the US mid moves, Kalshi had already moved only 59% of the time, against 83.5% for the international venue. Kalshi and the US book track each other to a median gap of 0c.
- This is consistent with the risk raised in the provider survey: the same makers quote both US venues. Kalshi is a usable conservative fair, not an early signal.
- The 2c rule makes most bids sit about 2c behind the US touch. In about 45% of side-observations the US ask came down to that bid within 5 minutes. That figure is a theoretical touch-through, not a fill.

## 3. Verdict per title

| title | viable fair | numbers | blocker if NO |
|---|---|---|---|
| ATP Challenger | **YES**, before the match and in play (sets 1–2, no tie-break) | 31/35 mapped 1:1 with names and price verified; settlement compatible; Kalshi spread median 1c, gap to US 0c | — (edge is thin: 1 of 35 at edge now) |
| Davis Cup | **YES** (same text as ATP Challenger) | 2/2 mapped; 1 passed every stage live (Musetti–Jodar, fair−2c 2 ticks inside the US bid) | — |
| ITF men / women | **YES in play only** | 7/7 live women mapped; 3 edge-ok | before the match Kalshi pays a walkover at $0.50 against the US fair price; Kalshi lists only 16 of 164 upcoming |
| ATP / WTA main tour | **cannot verify today** | 0 US markets | the adapter allows KXATPMATCH and KXWTAMATCH only after it reads, in that market's own rule text, the same retirement and walkover clauses |
| ATP/WTA doubles, WTA 125, UTR, table tennis | NO | 0 mapped | Kalshi does not list them (or lists one name only) |
| Esports (CS2, Valorant, Dota 2) | **NO** | 14/15 mapped, 11 oriented | the US text is silent on a match that starts and is then forfeited; the US pays a tie at $0.50 and Kalshi is silent on ties; Dota 2 Kalshi spread is over 10c |

## 4. Implementation, recorder and probe packet

See the sections below, added after steps 1 to 3.

### 4a. Kalshi fair adapter (default OFF)

`src/pmus_tennis_kalshi.py` is active only when **both** `PMUS_RN1_TENNIS=1` and `PMUS_RN1_TENNIS_KALSHI=1` are set. It has two hooks:

- **Resolver hook.** In the tennis branch of `pmus_sports_xv.resolve_market`, the strict international resolver is unchanged. When the flag is on, that branch also queues the US market for the Kalshi mapping.
- **Fair hook.** `Engine.intl_fair` is now `_intl_fair_core` (byte-for-byte the old body) followed by `_kalshi_tennis_fair`. The Kalshi fair is used only when the international fair is **missing**, and only for a tennis slug. `rn1_directional_prob` widens the settled band to the Kalshi band; it can only widen. The 2c edge is still taken by the trading-first gate against band low (YES) and 1 − band high (NO).

Gates (each refuses):

| check | rule |
|---|---|
| mapping | US league → its own Kalshi series (`atp` → KXATPMATCH, KXATPCHALLENGERMATCH; `wta` → KXWTAMATCH, KXWTACHALLENGERMATCH; `itfme` → KXITFMATCH; `itfwo` → KXITFWMATCH). Both full names must match one-to-one as order-free word sets, with accents folded; a surname or an initial never matches. Kalshi event date within 1 day of the US start, exactly one hit across the series, and the YES ticker is the US YES player's. Doubles, UTR, Davis Cup and table tennis have no mapping. |
| settlement | US text must carry the official-winner retirement clause and say `tennis_match_winner`. The Kalshi market's own text must say "after a ball has been played", and its walkover clause must pay what the per-series table says: fair price for ATP and WTA; $0.50 for ITF, which makes ITF **in play only**. |
| quality | Two-sided, spread ≤ 0.03, size at each best ≥ 100 contracts, read ≤ 5 s ago (the cap cannot be raised above 5), mid inside 5–95c, and US mid within 10c of the Kalshi mid (orientation by price). |
| band | mid ± max(half the Kalshi spread, 0.5c). |
| opening | Unchanged `pmus_tennis.open_why`: in play only, sets 1–2, no tie-break, no best-of-five, league allowlist (`PMUS_RN1_TENNIS_LEAGUES`). |

Reads are public GETs only: `/events?series_ticker=…&with_nested_markets=true` (cached 600 s) and one batched `/markets?tickers=…` per second.

Verification:
- `tests/test_pmus_tennis_kalshi.py` has 15 tests: mapping in either order; refusals for surname-only names, wrong date, wrong series, ambiguity, a changed walkover text, a missing clause, a closed market, unverified US text, doubles and UTR; ITF in play only; every quality gate; the band floor; the reader using public GETs only; the engine hook off by default, used only when the international fair is missing, tennis only, and not before play.
- `tests/test_pmus_tennis.py` still passes (17); its engine stub gained the two new methods.
- Flag-off equivalence (`throughput/flag_off_equivalence.py`, HEAD before against this tree): **byte-identical** for `AB_SLOTS=4 AB_PD=1 AB_ROT=1` (101 664 bytes) and `AB_SLOTS=2 AB_ROT=2 AB_SAFETY=1` (57 377 bytes).
- Full suite: 7490 passed. The 26 failures are the same 26 as the baseline in `$S/fb_f.txt`. A 27th failure (the image-module check for the new file) was fixed by adding `COPY src/pmus_tennis_kalshi.py` to `deploy/pmus_spring_l5/Dockerfile`; the image-module check and the tennis tests pass after the fix.
- Live smoke test, 14:45Z: aec-atp-robgun-cemilk maps to KXATPCHALLENGERMATCH-26NOV29GUNILK-GUN, ATP Challenger, before and in play. aec-itfme-danaug-grymin maps to KXITFMATCH-26NOV29AUGMIN-AUG, in play only, and was refused `kalshi_wide` (4c, 7 contracts). Two matches already in play were no longer open on Kalshi and were refused `kalshi_not_listed`.

### 4b. Recorder

`$S/rec_tennis/run.sh` is the supervised loop, started 14:02Z and running until epoch 1796068954.
- It restarts `tri_venue_sampler.py`, which records US, international and Kalshi frames to `rec_tennis/frames/tri_<hour>.jsonl` with one read every 3 s per market.
- Every 15 minutes it runs `funnel.py` into `rec_tennis/snapshots/`.
- It is read-only and places nothing. It runs `pgrep` and relaunches the sampler if it dies.
- To re-read it: `tri_analyze.py $S/rec_tennis/frames out.json`.

### 4c. FINAL bounded probe packet: tennis (ATP), 30 Nov 2026 (review of 29 Nov, branch dev/l5-integrated-review)

**Fair precedence (owner's direction).** The INTERNATIONAL book is the preferred fair: it led the US venue in 83.5% of observed moves (Kalshi 59%) and its 2c-edge bid was competitive 10.4% of side-seconds (Kalshi 6.1%). Kalshi is the FALLBACK, used only when the international price is GENUINELY unavailable: the strict resolver found NO international market for the match (`not_listed`), or the match is mapped but has no fresh two-sided international quote. Everything else FAILS CLOSED (no fair at all, never Kalshi) -- review 30 Nov:
- the strict international mapping REFUSED the match: `ambiguous_<n>`, `intl_names_ambiguous` (a name form that only overlaps ours), `intl_wrong_competition` (same players under another prefix, e.g. WTA or doubles), `intl_start_mismatch`, `intl_settlement_text_not_verified`, `intl_market_shape_unverified`, `intl_search_failed`, any US-side refusal, a resolver error, or a mapping not yet attempted (`intl_mapping_pending`) / no guard;
- an international quote is present but refused by the tennis gates (wider than 3c, outside 5-95c, more than 10c from the US mid = orientation by price);
- the Kalshi mapping is ambiguous (any second same-player event within +/- 2 days), not one-to-one by both full names, its start / class not established (UNIQUE-MATCH GATE below), its rule text is not the verified win / walkover text, or its competition disagrees with its series (`kalshi_competition_mismatch`: a Challenger series must name a Challenger event, a main-tour series must not).
Tests: `tests/test_pmus_tennis_fair_path.py` (every case above), `tests/test_pmus_tennis.py`, `tests/test_pmus_tennis_kalshi.py`.

**UNIQUE-MATCH GATE (final, dev/l5-tennis-final).** The US tournament name is not in the recorded state, so a fair (international OR Kalshi) is refused unless ALL of these establish exactly ONE candidate match:
- *players*: both full names, one-to-one, order-free (unchanged);
- *candidates*: EVERY same-player match of the reference venue within +/- 2 days of the US date is a candidate; more than one -> refused (`kalshi_ambiguous_<n>` / `ambiguous_<n>`), whatever their starts;
- *scheduled start*: the reference start within **90 min** (`PMUS_RN1_TENNIS_START_MATCH_TOL_S`, default 5400 s, tighten-only) of one US start field (the market's `gameStartTime` or the UTC time its question names). Kalshi start = `occurrence_datetime` - 3 h, verified 29 Nov on 19 ATP Challenger pairs (17 exact to the US question time, 2 within 25 min of `gameStartTime`); a Kalshi series with no verified offset (main tour, WTA, ITF) is refused `kalshi_start_rule_unverified`; no occurrence time -> `kalshi_start_unknown`; outside -> `kalshi_start_drift` / `intl_start_mismatch`;
- *competition class* (ATP main / ATP Challenger / other): US from the market's own fields (slug league, title, question, description, eventSubcategory, series/event fields) -- the US labels Challenger matches "ATP", so an `atp` market's class is Challenger only if its text says so, otherwise UNKNOWN (never assumed main); Kalshi from the series AND `product_metadata.competition` (both present and agreeing, else missing); international from the slug prefix and text ("challenger" -> Challenger; "ATP 250/500", "Masters 1000", "ATP Finals" -> main; else missing -- "ATP Tour" is NOT a main marker: every international ATP text names the ATP Tour as resolution source). Refused: reference class missing (`*_class_missing_reference`), US and reference disagree (`*_class_mismatch`), contradictory text (`*_class_conflict`). US class unknown is accepted only with an unambiguous reference class AND the start/candidate uniqueness above;
- *settlement*: both venues' own rule text (unchanged; missing text -> refused).
Every refusal of the international mapping still means NO Kalshi fallback.

**Coverage warning (measured 29 Nov ~16:45Z, 104 open US `atp` markets, 29-30 Nov):** with the gate, **0** have a fair. 66 are refused `intl_class_missing_reference` (the international venue lists them under `atp` with only the city, e.g. "Trnava, Slovakia, Qualifying"), 14 of which Kalshi maps uniquely but the refused international mapping blocks the fallback; 18 `intl_names_ambiguous`; 3 `intl_start_mismatch`; 16 listed on neither venue. **Expect the go / no-go precondition below to FAIL unless the slate differs**; the gate is not to be relaxed to pass it (owner decision).
Tests: `tests/test_pmus_tennis_unique_match.py` (two same-player matches in the window, class missing on one side, class mismatch, start drift, settlement text missing, tighten-only tolerance).

**Unchanged-Kalshi-book cutoff: 60 s (was 300 s), now the default and the ceiling.** Measured on the 29 Nov tri-venue frames (`$S/rec_tennis/frames`, 14:00-15:45Z, 20 ATP Challenger markets, 13.7 in-play market-hours; `analysis/l5/sports/coverage/kalshi_unchanged_cutoff.py`): a live Kalshi top of book (prices, sizes, volume) stayed unchanged > 60 s for 0.41% of in-play time (> 120 s 0.13%, > 300 s 0%); 5 of 3,252 unchanged runs exceeded 60 s (max 153 s, median 15 s, p95 18 s). Coverage removed by 60 s: **0.0% of fair-available side-seconds (58,092) and 0.0% of edge-passing side-seconds (4,208)** -- every > 60 s interval was already refused by another gate (wide, thin, out of band). "Modest" = under 2% of edge-passing side-seconds; 0% is well inside it, so 60 s is the default (`PMUS_RN1_TENNIS_KALSHI_UNCHANGED_MAX_S`, tighten-only). Caveat: one afternoon, Challenger only, 3 s sampling.

**Attribution by pricing source (log only; `PMUS_RN1_LOG_FAIR_SOURCE=1` is REQUIRED for this probe -- do not start without it).** With `PMUS_RN1_LOG_FAIR_SOURCE=1` every ORDER, FILL, FILL_MARKOUT and PAIR_LOCKED line carries `fair_source` (`intl` | `kalshi` | `sportsbook` | `none`; FILL / FILL_MARKOUT take their order's), the PILOT_PNL and CAMPAIGN_ECONOMICS `by_market` rows carry the market's source at opening (a list when it changed mid-life), and CAMPAIGN_ECONOMICS adds `by_source` (markets, fills, contracts, spend, matched pair edge, residual, settled net, markout means). It is behind a flag (default off) so that flag-off output stays byte-identical (`flag_off_equivalence.py`); it changes no decision. `analysis/l5/sports/throughput/window_report.py` splits every trade metric by `fair_source` (lines without it count as `none`).

**No double counting (final).** Each fill is attributed once, to its own order's source. A matched pair's edge (and the completed-pair count) is split PRO RATA by matched-leg contracts of both legs; the matched legs are the first `completed_pairs` contracts of each side in order-placement order (FIFO). Residual contracts / cost, and the rest of the settled net (settled net - pair edge: residual result and fees), go to the residual legs' sources pro rata by residual contracts (to the matched legs when nothing is residual). Rewards: pro rata by filled contracts. The market count, and anything with no attributable fill, goes to the opening source. Shares are rounded to 1e-6 with the remainder on the largest share, so **sum(by_source) == campaign total for every field** (`test_mixed_source_market_attributed_once_and_sums_exact`); the line carries `by_source_rule`. `window_report.py` applies the same rule to the locked pair edge and the PILOT_PNL settled net (`test_mixed_source_market_sums_exactly`).

**Kalshi reads never touch execution.** Keyless public GETs (no auth header) to api.elections.kalshi.com, on their own daemon thread `kalshi-tennis`, 4 s timeout, ~1 batched read/s backing off to 64x on failures, listings cached 600 s; never on the signed request budget or the request scheduler; the reader's lock is never held across a request and the trading loop only reads the in-memory cache. Each read is counted in the keyless public-read meter as `GET /kalshi/...`, so `PMUS_TWO_SIDED_PUBLIC_RPS_MAX` sees it (counting can only pause SELECTION; tracked markets are unaffected).

**Runs ALONGSIDE the crypto lane.** This is an additional, concurrent sports lane. The crypto reward lane keeps running unchanged; nothing here replaces or pauses it, and every account-wide stop still covers both.

**Window.** **2026-11-30 09:00Z-15:00Z** (6 h; tennis 4-10 AM ET). No automatic repeat; it does not relaunch after completion or a crash.

**Precondition (go / no-go).** `funnel.py` run within 30 min before 09:00Z shows >= 3 live or starting `atp` singles markets passing mapping, orientation, settlement and fair (on `intl` or `kalshi`), and zero `kalshi_ambiguous_*` / `ambiguous_*` results. Otherwise do not start; re-check hourly inside the window, never after 15:00Z.

**Scope.** `atp` only (ATP Challenger + main tour), singles, in play, sets 1-2, no tie-break. Refused in code: ITF (all, and pre-game in particular: Kalshi ITF pays a walkover at $0.50 vs the US last fair price), WTA, doubles (`atpdb`, `wtadb`, any '/' name), UTR, Davis Cup / best-of-five, table tennis, all esports, cricket.

**Strict-sports scope.** The reward-era tennis prefixes stay blocked by `PMUS_TWO_SIDED_STRICT_SPORTS=1` unless listed. The probe needs exactly ONE extra token appended to the existing `PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS`: **`atp`**. That admits only slugs `aec-atp-*`; `wta`, `itfme`, `itfwo`, `atpdb`, `wtadb`, `utr`, `atpcq`, `wtacq`, `daviscup` stay `competition_not_permitted` (test `test_strict_scope_still_blocks_tennis_unless_its_token_is_listed`). Do not add any other token.

**Variables (exact).**

```
PMUS_RN1_TENNIS=1
PMUS_RN1_TENNIS_LEAGUES=atp
PMUS_RN1_TENNIS_KALSHI=1
PMUS_RN1_LOG_FAIR_SOURCE=1      # REQUIRED: no probe without it
PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=<existing list>,atp
```

Confirm, do not change: `PMUS_TWO_SIDED_DAILY_LOSS_USD=10` (the value already in force; never raised for the probe); `PMUS_RN1_MARKET_TYPES` unset or exactly `moneyline` (any other kind routes markets through the market-types resolver, which has no tennis mapping: tennis would then get no fair at all); `PMUS_RN1_TENNIS_KALSHI_UNCHANGED_MAX_S` unset (60 s default, cannot be raised).

The quality gates need no variable: their defaults are the reviewed values and can only be TIGHTENED by a variable (spread <= 3c, depth >= 100 at each best, quote age <= 5 s, mid 5-95c, |US mid - fair| <= 10c, band >= max(half the Kalshi spread, 0.5c); international spread <= 3c, gap <= 10c; live-state age <= 120 s).

**Limits.** Existing limits, unchanged and not overridden: clip 2; $12 per market; $60 campaign; $10 unpaired; loss stop <= $6.50; maker-only; one outstanding order; one market per game; 2c entry edge vs the conservative independent fair band (never the US venue's own price). All stops, caps, exact valuation, submission lock, latch, registry and reconcile are slug-agnostic and apply to `aec-atp-*` as to any market.

**Fail-closed conditions (in code).** No fair, so no order, on: international present but refused; Kalshi unreachable, read error or 429 (its quotes are dropped, never reused; reader backs off up to 64x); Kalshi quote > 5 s old; spread > 3c; < 100 contracts at either best; US socket book missing; venues > 10c apart; mapping not exactly one-to-one by both full names, or ambiguous; rule text not the verified text. No opening on: no live state, a state not stamped by the last live-listing read or older than 120 s, not live / pre-match, ended, set 3+, any tie-break (`TB<n>`), unreadable period, best-of-five, league not enabled. Kalshi reads run on their own daemon thread (keyless public GETs only, 4 s timeout, ~1 batched read/s, listings cached 600 s); the trading loop only reads its in-memory cache.

**Stop conditions (operator).** `PMUS_RN1_LOG_FAIR_SOURCE` not `1` at start (no ORDER line carries `fair_source`); any fill on a market whose mapping or settlement later proves wrong; the existing loss stop; any ORDER whose `fair_source` is not `intl` or `kalshi`; Kalshi errors > 10% of polls for 5 min. Roll back with `PMUS_RN1_TENNIS=0` (turns off both tennis flags). Realized P&L is settlement-only.

**Authorization block (paste-ready):**

> AUTHORIZE bounded live probe: tennis (ATP singles), concurrent with the running crypto lane (not instead of it).
> Release: integrated release `<release SHA>` containing dev/l5-integrated-review.
> Window: 2026-11-30 09:00Z-15:00Z (6 h). No automatic repeat or relaunch.
> Fair: international book first; Kalshi public book only where no international market is listed for the match or it has no fresh two-sided quote; a refused international mapping, a gate-rejected international quote or any Kalshi mapping / settlement doubt means no fair (no order). Kalshi book unchanged > 60 s refused.
> Families: `atp` only, singles, in play, sets 1-2, no tie-break. ITF, WTA, doubles, UTR, Davis Cup, esports excluded.
> Variables: PMUS_RN1_TENNIS=1; PMUS_RN1_TENNIS_LEAGUES=atp; PMUS_RN1_TENNIS_KALSHI=1; PMUS_RN1_LOG_FAIR_SOURCE=1 (REQUIRED; log only); PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=<existing>,atp. Confirmed unchanged: PMUS_TWO_SIDED_DAILY_LOSS_USD=10; PMUS_RN1_MARKET_TYPES=moneyline (or unset). Nothing else changed.
> Limits unchanged: clip 2; $12 per market; $60 campaign; $10 unpaired; loss stop `<computed stop, <= $6.50>`; daily loss stop $10; maker-only; one market per game; 2c edge vs the independent fair.
> Precondition: funnel.py within 30 min of 09:00Z shows >= 3 passing `atp` markets and zero ambiguous mappings.
> Stop and roll back (PMUS_RN1_TENNIS=0) on any stop condition above. Realized P&L is settlement-only.
