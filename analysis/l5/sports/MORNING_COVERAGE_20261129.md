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
