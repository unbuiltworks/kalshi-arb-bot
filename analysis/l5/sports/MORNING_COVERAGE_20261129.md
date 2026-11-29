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

### 4c. Bounded probe packet: tennis via Kalshi fair

**Earliest window.** The first window after this branch is in a reviewed release. In that window, `funnel.py` must show at least 3 live ATP (Challenger) markets passing mapping, orientation, settlement and fair on the `kalshi` source.
- Candidate: **2026-11-30 08:30Z–16:00Z** (the European Challenger day session). Confirm with a funnel run within 30 minutes of the start.
- Today's late session is not proposed: the code is unreleased.

**Families allowlist.** `atp` only, which covers ATP Challenger and the main tour once it is listed. ITF (in play only, thin Kalshi listing) stays off until one clean probe.
- Excluded: WTA (no market today), doubles, UTR, Davis Cup (refused as best-of-five), table tennis, all esports and cricket.

**Expectation, stated before the data (theoretical).**
- At the 2c rule, the bid sat at, inside or across the US touch about 6% of in-play side-seconds.
- The US ask traded down to the bid within 5 minutes about 45% of the time.
- Expect few orders and few fills. The probe exists to audit mapping, settlement and fills, not to show profit.

**Fail-closed conditions (all already in code).**
- No fair, and so no order, on any of: Kalshi read error or 429; a quote older than 5 s; spread over 3c; under 100 contracts at either best; US socket book missing; venues more than 10c apart; mapping ambiguous or not exact; rule text changed; before the first ball; set 3 or later; any tie-break; best-of-five.
- The guard's international fair takes precedence when present.

**Stop conditions (operator).**
- Any fill on a market whose Kalshi mapping or settlement later proves wrong.
- The existing loss stop.
- Any order priced from a fair whose source is not `intl` or `kalshi` in the tape.
- Kalshi errors above 10% of polls for 5 minutes.

No automatic repeat. Realized P&L is settlement-only.

**Authorization block (paste-ready):**

> AUTHORIZE bounded live probe: tennis (ATP) priced from the Kalshi public book where the international fair is missing.
> Release: integrated release containing dev/l5-morning-coverage at `<commit>`.
> Window: `2026-11-30 08:30Z–16:00Z` (or the first later window where the pre-condition holds). No automatic repeat.
> Families: tennis `atp` (ATP Challenger and main tour), singles, in play, sets 1–2 only.
> Variables: PMUS_RN1_TENNIS=1; PMUS_RN1_TENNIS_LEAGUES=atp; PMUS_RN1_TENNIS_KALSHI=1; PMUS_RN1_TENNIS_KALSHI_MAX_SPREAD=0.03; PMUS_RN1_TENNIS_KALSHI_MIN_DEPTH=100; PMUS_RN1_TENNIS_KALSHI_MAX_AGE_S=5; PMUS_RN1_TENNIS_KALSHI_MAX_GAP=0.10; PMUS_RN1_TENNIS_MAX_SPREAD=0.03; PMUS_RN1_TENNIS_MAX_GAP=0.10.
> Limits unchanged: clip 2; $12 per market; $60 campaign; $10 unpaired; loss stop ≤ $6.50; maker-only; one market per game; 2c entry edge vs the conservative independent fair (international band, or the Kalshi band, which is at least half the Kalshi spread wide). Never the US venue's own price.
> Pre-condition: funnel.py within 30 min of the start shows ≥ 3 live `atp` markets passing mapped, oriented, settlement and fair on the `kalshi` source, with zero `kalshi_ambiguous` results.
> Stop and roll back (PMUS_RN1_TENNIS_KALSHI=0) on any stop condition above. Realized P&L is settlement-only.
