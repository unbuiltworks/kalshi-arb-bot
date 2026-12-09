# PMUS sports: NFL moneyline readiness, Sunday 29 Nov 2026

Branch `dev/l5-four-market` (base `c173371c9`). **Development only: nothing
deployed, no variable changed, no controller code changed.** This commit adds
tests (`tests/test_pmus_sports_nfl_readiness.py`, 18 cases) and this note.
All venue reads are public and keyless, taken 29 Nov 02:42-02:57Z (15 h
before the first kickoff). Every liquidity figure in section 5 is
**THEORETICAL**: recorded books, no orders, nothing realized.

## Verdict

| # | Check | Result |
|---|---|---|
| 1 | Sport gating / market type | PASS |
| 2a | International fair: listing and orientation | PASS for 9 of 11 games; 2 of 11 have no international match and fail closed (coverage gap, not a pricing error) |
| 2b | Sportsbook key and name matching | PASS in code; provider unreachable from this sandbox, so not verified live |
| 3 | Settlement rules (tie, overtime, postponement) | PASS: both venues settle a tie 50/50; the pair still pays $1 |
| 4 | Risk controls apply unchanged | PASS (no NFL-specific branch in the controller) |
| 5 | Liquidity read | Pre-game NFL books are deeper and tighter than CFB; in-play behaviour is not yet observed |

Exact change to enable NFL: add the token `nfl` to the scope list,

```
PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=nba,nhl,cbb,cfb,nfl
```

with `PMUS_TWO_SIDED_STRICT_SPORTS=1` unchanged. A campaign file's
`competitions` list is intersected with the env list, so it must carry `nfl`
too. Nothing else is needed.

## 1. Sport gating

- Scope token: the second slug part. `aec-nfl-atl-min-2026-11-29` is `nfl` in
  `pmus_sports_open_gate.sport_of`, `pmus_sports_two_sided.sport_of` and
  `pmus_sports_sharp.sport_code`. With strict scope on and the present list
  (`nba,nhl,cbb,cfb`), `Engine.scope_block` returns
  `competition_not_permitted` for it; with `nfl` listed it returns None.
  College football (`cfb`) is a separate token.
- Venue record of all 26 listed `aec-nfl-*` markets:
  `sportsMarketType=football_team_full_game_winner`,
  `sportsMarketTypeV2=SPORTS_MARKET_TYPE_MONEYLINE`. `is_moneyline()` accepts
  it and refuses futures, spreads, totals and a half winner (tested).
- The venue also lists about 3,650 markets whose token is `nfl` but which are
  futures or season props (`aachc-` 1,592, `astatc-` 858, `ftsc-` 371, `tec-`
  344, `fptc-` 166, `aqc-` 128, `pntcf-` 99, `atc-` 33, `patc-` 11, `adpc-`
  10), all typed `futures`. None can be selected: only `aec-`, `asc-`, `tsc-`,
  `atc-`, `astatc-` pass `SPORTS_PREFIXES`; the `atc-`/`astatc-` NFL markets
  carry a season-start `gameStartTime` (10 Sep), outside the pre-game window,
  and sit in events that are never `live`; and the trading-first controller
  needs an international fair, which `resolve_market` gives only to `aec-`
  slugs. Run on the full live listing (3,100 events), `pregame_targets`
  returned only `aec-nfl-*` game winners for NFL at 17:30Z, 20:30Z and
  00:50Z. No NFL spread (`asc-nfl`) or total (`tsc-nfl`) market is listed.

## 2. Independent fair value

### 2a. International listing, per game

Resolved with the guard's own `resolve_market` against the public gamma API;
books from the public CLOB. Orientation checked two ways for every matched
game: the international first outcome equals the US YES label, and the
international first-token mid is within 0.7c of the US YES mid (a flipped
market would differ by 5c to 77c on these prices, except SEA-SF, which rests
on the name check alone).

| US slug | kickoff (Z) | intl matched | US YES team / intl outcome[0] | intl bid/ask (size) | US bid/ask (size) | tie rule US / intl |
|---|---|---|---|---|---|---|
| aec-nfl-atl-min-2026-11-29 | 29 18:00 | yes | Atlanta Falcons / Falcons | 0.25/0.26 (59,571/32,395) | 0.2575/0.2600 (256,379/15,811) | $0.50 / 50-50 |
| aec-nfl-bal-hou-2026-11-29 | 29 18:00 | yes | Baltimore Ravens / Ravens | 0.26/0.27 (55,005/12,544) | 0.2650/0.2675 (60,778/92) | $0.50 / 50-50 |
| aec-nfl-no-cin-2026-11-29 | 29 18:00 | yes | New Orleans Saints / Saints | 0.17/0.18 (117,656/61,171) | 0.1700/0.1725 (344,313/3,473) | $0.50 / 50-50 |
| aec-nfl-nyg-ind-2026-11-29 | 29 18:00 | yes | New York Giants / Giants | 0.70/0.71 (70,585/361,793) | 0.7025/0.7050 (223,893/99,232) | $0.50 / 50-50 |
| aec-nfl-nyj-mia-2026-11-29 | 29 18:00 | yes | New York Jets / Jets | 0.70/0.71 (154,436/70,853) | 0.6975/0.7000 (134,532/1,685) | $0.50 / 50-50 |
| aec-nfl-ten-jax-2026-11-29 | 29 18:00 | yes | Tennessee Titans / Titans | 0.11/0.12 (50,431/43,809) | 0.1125/0.1150 (310,646/351,651) | $0.50 / 50-50 |
| aec-nfl-ne-lac-2026-11-29 | 29 21:05 | **no** | New England Patriots / - | - | 0.6175/0.6200 (181,258/49,287) | $0.50 / - |
| aec-nfl-sea-sf-2026-11-29 | 29 21:25 | yes | Seattle Seahawks / Seahawks | 0.52/0.53 (56,730/107,658) | 0.5200/0.5250 (203,065/2,661) | $0.50 / 50-50 |
| aec-nfl-was-ari-2026-11-29 | 29 21:25 | yes | Washington Commanders / Commanders | 0.73/0.74 (151,951/70,416) | 0.7300/0.7325 (5,391/124,765) | $0.50 / 50-50 |
| aec-nfl-lv-cle-2026-11-29 | 30 01:20 | yes | Las Vegas Raiders / Raiders | 0.30/0.31 (122,372/329,159) | 0.3075/0.3100 (15,018/11,319) | $0.50 / 50-50 |
| aec-nfl-car-tb-2026-11-30 | 01 Dec 01:15 | **no** | Carolina Panthers / - | - | 0.3925/0.3950 (22,394/19,454) | $0.50 / - |

Matched 9 of 11, orientation correct 9 of 9, start times equal on both
venues 9 of 9. International spread 1c on every matched game; best-level
size 12,500 to 362,000 shares.

The two unmatched games exist internationally under a different date:
`nfl-ne-lac-2026-11-30` (same 21:05Z start) and `nfl-car-tb-2026-12-01`
(UTC date of a Monday-night game). The guard looks up the exact slug with
`aec-` removed, finds nothing, and `nfl` is not a name-match league, so the
market has no international fair and is not opened. That is the designed
fail-closed result and it is pinned by a test. Matching them would need a
date-tolerant lookup; that is new matching logic and was not added here.

The read-only recorder slate (`rec/slate_20261129.json`) lists these two
under the US date, so the paired sampler skips them: they will have no
two-venue frames on Sunday unless the slate is corrected.

### 2b. Sportsbook

`SPORT_KEYS["nfl"] = "americanfootball_nfl"`. The US venue gives full team
names in `marketSides[].team.name` ("New York Giants", "Los Angeles
Chargers", "San Francisco 49ers", "Washington Commanders"), which is the
feed's naming, so the default exact match pairs them. `teams_match` needs
both teams one-to-one and `match_event` needs a start within 30 minutes:
Giants vs Jets and Rams vs Chargers cannot be confused in exact or words
mode (tested). `PMUS_SHARP_SPORTS` defaults to `nba,nhl`, so NFL is not
polled unless that variable lists it. The odds provider is unreachable from
this sandbox and no key is present: the sportsbook path is verified in code
only. The international book is the sole source verified live.

## 3. Settlement rules

US venue, identical wording on all 11 markets: "Overtime is included if
played. If the game ends in a tie, the market will settle to $0.50. If the
game is delayed, postponed, suspended or otherwise rescheduled to a date and
time not within two days of the originally scheduled date and time, the
market will settle to the last fair market price."

International, identical on all 9 matched markets: overtime included; "If
the game ends in a tie, this market will resolve 50-50"; a game cancelled,
not started by Tuesday 1 Dec 23:59 ET, or abandoned without an official
result resolves 50-50.

- **Tie:** the same on both venues, so the international price is a valid
  fair for the US contract in that state. The assumption "YES pays 1 or 0"
  does not hold in a tie (each side pays $0.50); "a pair pays $1" does hold.
  An unpaired leg bought at p settles at 0.50 - p per contract. Settlement
  accounting uses the venue's `settle_px`, so a 0.50 settlement is booked
  correctly. Regular-season ties are rare (roughly one game in 300).
- **Overtime:** included on both.
- **Postponement:** the venues differ. US settles at the last fair price
  once a game moves more than two days; international settles 50-50 only if
  the game has not started by Tuesday night. In that state the international
  mid drifts toward 0.50 while the US contract does not, so the fair would be
  wrong. A pair still pays $1 on the US venue. The exposure is the unpaired
  legs, bounded by $12 a market.

## 4. Risk controls

The trading-first path has no branch on the competition token. The 2c edge
against the conservative fair, the falling-fair filter, jump and volatility
pauses, pair cap 0.97, $12 a market, $60 a campaign, the loss stop counting
resting bids, strict scope, reconcile ownership and the watchdog registry are
all keyed by slug or by account and apply to NFL as to CFB. Points that
differ by market, not by rule:

- Tick 0.0025 (CFB 0.005, NBA/NHL 0.01), read from the venue per market.
  Offsets and the jump threshold are in price (2c), so they scale; this is
  the first quarter-cent book the controller would quote.
- Late cutoff: event type `football`, no openings in Q4 or overtime, as CFB.
- The legacy CFB-only exit override (`"-cfb-" in slug`) does not apply; NFL
  uses the general values. It is not part of the trading-first path.
- Fee coefficient 0.11, the same as CFB, NBA and NHL markets.

Reward programme (information only): every one of the 11 markets carries
`nfl_moneyline_live_20261118`, status active, live period, pool 45, target
size 625,000, discount factor 0.25. No payment is assumed.

## 5. Liquidity read (THEORETICAL)

No two-venue NFL frames exist in the earlier tapes (28 Nov holds CFB, CBB
and AHL only; no Thursday 26 Nov NFL frames), so there is nothing to replay
with the live policy. NFL was sampled live for 14 minutes on 9 games
(`scratchpad/rec_nfl/nfl_20261129_0243.jsonl`, 280 samples a game) and
compared with the 28 Nov CFB and CBB frames using one script. The bid is
`floor(conservative fair - 2c)` on each side, conservative fair being the
least favourable international mid of the last 10 s.

| | NFL pre-game (now) | CFB pre-game | CFB in-play | CBB in-play |
|---|---|---|---|---|
| games / market-hours | 9 / 2.1 | 27 / 19.4 | 41 / 75.3 | 36 / 48.6 |
| US spread, median | 0.25c | 0.50c | 0.50c (mean 0.84c) | 1.00c (mean 1.45c) |
| US size, 3 levels both sides, median | 891,000 | 264,000 | 43,700 | - |
| US thinner side at best, median | 5,900 | 17,200 | 4,300 | 600 |
| bid at/inside touch or crossing | 0% | 0% | 6.3% | 8.8% |
| bid up to 1c behind | 0% | 8.1% | 10.9% | 20.9% |
| bid 1-2c behind | 72.2% | 81.7% | 65.0% | 56.6% |
| bid more than 2c behind | 27.8% | 10.2% | 17.9% | 13.6% |
| US bid falls 1c or more within 60 s | 0% | 0.21% | 23.9% | 32.6% |
| US ask reaches the fair-2c bid within 60 s | 0% | 0.01% | 9.9% | 13.9% |
| intl leads US / US leads intl (30 s corr) | no moves | 0.27 / 0.00 | 0.35 / 0.01 | 0.36 / -0.02 |
| mean US move over 30 s | 0.001c | 0.007c | 0.71c | 1.06c |

Reading:

- Pre-game, NFL is deeper and tighter than CFB: half the spread, about 3.4
  times the resting size within a price range half as wide. In 14 minutes one
  best bid changed across nine games. A fair-2c bid sits 1.25c to 2.5c behind
  the touch on every game and side, never at it.
- CFB did not fill pre-game either. Its fills come in play, where the US bid
  falls 1c or more in 24% of one-minute windows and the international book
  leads. Pre-game CFB shows 0.2%.
- So on the evidence in hand NFL pre-game looks like NBA/NHL: deep, and the
  book does not trade down onto a bid 1-2c back. Whether NFL in play behaves
  like CFB is not observed. Football scoring moves the price in both, but
  NFL rests several times more size at each level and has a 625,000 target
  reward programme holding it there. The 18:00Z games are the first data.
- This sample is 15 hours before kickoff and 14 minutes long. It says nothing
  about the last hour before kickoff.

## Residual risks

1. NE-LAC and CAR-TB have no international fair and will not be opened.
2. In-play NFL microstructure is unmeasured; the first session is the test.
3. Postponement beyond two days settles differently on the two venues.
4. A tie pays $0.50 a side: an unpaired favourite leg loses p - 0.50.
5. Sportsbook fair not verified live (provider unreachable here).
6. First quarter-cent tick book for this controller; covered by tick-generic
   code, not by a live session.
