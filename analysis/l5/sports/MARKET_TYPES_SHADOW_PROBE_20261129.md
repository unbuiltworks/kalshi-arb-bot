# Spreads and totals: production shadow, probe packet, and the sportsbook de-vig band (29 Nov 2026, 13:15Z)

Branch `dev/l5-sports-markets`, on `dev/l5-integrated-review` (`ea1be7cc0`). DEV only. Follows `MARKET_TYPES_20261129.md` and `MARKET_TYPES_VALIDATION_20261129.md`.

**Where things stand.** The recorded replay still shows no fills under the production rules, so no sport × type can be enabled from it. The fastest way to real evidence is the production shadow built here: it verifies and prices NFL and NBA spreads and totals on the deployed release tonight and logs what the gate would bid, with no way to place an order. It ran against the live public endpoints from this environment and produced rows. The bounded probe packet below is written but must not be cut until the shadow data meets its entry criteria.

## 1. Validation rerun (all recorded data, 03:39–07:01Z)

The recorder was down 06:40–12:46Z and has recorded nothing since the restart, because no game is inside its window until about 16:00Z (first CBB tip 17:00Z, NFL 18:00Z). The rerun therefore covers the complete late-Saturday tape, now fully settled (93 of 93 markets).

| Width rule | Fill model | Orders | Fills | Markets traded | Settled P&L (n) | SE |
|---|---|---|---|---|---|---|
| **3c (production)** | touch / through / queue | 487 | **0** | 0 | – | – |
| 5c | touch / queue | 607 / 618 | 0 / 4 | 0 / 2 | – / +$0.18 (2) | – / 0.06 |
| 8c | touch / queue | 683 / 695 | 5 / 4 | 1 / 2 | +$0.53 (1) / +$0.16 (2) | – / 0.04 |
| none (diagnostic) | touch | 1,015 | 18 | 7 | +$1.12 (7) | 4.14 |

| Sport | Type | Market-hours | 3c rule passes | Intl moved first | Independence | Verdict |
|---|---|---|---|---|---|---|
| CFB | spread | 23.1 | 57% | 74% | PASS | NEEDS-DATA (0 / 30) |
| CFB | total | 25.0 | 50% | 63% | PASS | NEEDS-DATA (0 / 30) |
| NHL | spread | 4.2 | 64% | 68% | INCONCLUSIVE | NEEDS-DATA (0 / 30) |
| NHL | total | 3.5 | 57% | 75% | PASS | NEEDS-DATA (0 / 30) |
| CBB | spread / total | 3.4 / 3.9 | 15% / 18% | 47% / 55% | INCONCLUSIVE | NEEDS-DATA (0 / 30) |
| NFL, NBA | spread, total | 0 | – | – | not recorded | NEEDS-DATA |

- With the settlements in, the no-rule diagnostic is +$1.12 on 7 markets with a standard error of $4.14: indistinguishable from zero. The earlier interim note that those fills "lost money" rested on one or two settled markets and no longer holds; the conclusion that matters is unchanged — under the 3c rule there is nothing to evaluate.
- Outputs: `market_types/REPLAY_20261129_1309Z.txt` and `INDEPENDENCE_20261129_1309Z.txt`. Rerun: `bash analysis/l5/sports/market_types/rerun.sh <rec_dir> [inventory.json]`. Next useful reruns: 22:00Z (early NFL window settled), 01:30Z and 06:00Z Monday.

## 2. Production shadow for spreads and totals

`src/pmus_market_shadow.py`, flag `PMUS_RN1_MKT_SHADOW` (default empty = nothing constructed).

**Why it cannot place an order**

- It is constructed from read callables only: the engine passes `venue.gget` (the public gateway GET) and nothing else. It never receives the venue, the engine, the book or the guard.
- It imports only the classifier / verifier modules, neither of which contains a placement call.
- The engine reads one thing back from it: `status()` for the heartbeat.
- Its verifier instance registers nothing with the engine (no live-state aliasing, no guard tokens).
- It is independent of `PMUS_RN1_MARKET_TYPES`. With that flag at its default the controller still trades moneylines only and no line market can enter the slate.
- Tests (`tests/test_pmus_market_shadow.py`, 10): an AST check that the module and what it builds on call no `place` / `cancel` / `submit` / `final_gate` / `step_market`; a real `Engine` built with a venue whose `place` and `cancel` raise, asserting the shadow holds no reference to venue, engine or book; a full tick that touches only the five public read paths.

**What it does every 20 s**

1. Games: one public listing read per 5 minutes — NBA, NHL, NFL, CBB, CFB games from 4 hours after start to 1 hour before.
2. Verification: the same strict resolver the live path uses (families, periods, refuse list, 3c width rule).
3. Up to 16 markets — in-play first, then NFL, NBA, NHL, CFB, CBB; one spread and one total per game, the line nearest 50/50 — one US book read and one international book read each.
4. One `MKT_SHADOW` row per market, and a `MKT_SHADOW_FILL` row when the US ask reaches the previous would-bid (labelled MODELLED).

**Live smoke test (13:07Z, from this environment, real public endpoints, 3 ticks):** 12 rows per tick on Sunday CBB spreads. Examples: Davidson −1.5, US 0.52 / 0.54, international 0.52 / 0.54 → YES would rest one tick behind the touch at 0.51 with 1,170 displayed at that level; Howard +8.5, international 0.44 / 0.59 → no fair (`intl_book_too_wide`); North Dakota +9.5 → NO would bid at the touch. 0 modelled fills in 45 s. Nothing was placed; nothing could be.

### Variables to turn it on (deployed integrated release; no other change)

| Variable | Value | Note |
|---|---|---|
| `PMUS_RN1_MKT_SHADOW` | `spread,total` | the switch. An unknown word (or `moneyline`, `prop`) disables it and logs `market_shadow_config_error` |
| `PMUS_RN1_MKT_SHADOW_MAX` | `24` for tonight (default 16) | 11 NFL games × 2 types would not fit in 16 |
| `PMUS_RN1_MKT_SHADOW_EVERY_S` | `20` (default) | read cadence |
| `PMUS_RN1_MKT_SHADOW_LEAD_S` | `3600` (default) | how long before the start a game is read |
| `PMUS_RN1_MKT_SHADOW_EDGE` | `0.02` (default) | the edge the would-bid needs |
| `PMUS_RN1_MKT_FAMILIES` | unset | shadow every family; filter at analysis time |
| `PMUS_RN1_MARKET_TYPES` | unset (`moneyline`) | the trading path does not change |

Request cost with 24 markets at 20 s: about 1.2 public gateway reads a second plus the same number of international reads, plus two reads per game every 120 s for verification. Confirm against the gateway budget; `PMUS_RN1_MKT_SHADOW_MAX=12` halves it. The US reads go through the engine's public GET; the international reads are plain public requests made by the shadow thread itself.

### What boot and the heartbeat must show

- Boot: `market_shadow_enabled` with `kinds=["spread","total"]`, `places_orders=false`. No `market_types_enabled` line (the trading path is unchanged).
- Heartbeat `market_shadow` block:

| Field | Meaning | Read as |
|---|---|---|
| `places_orders` | always `false` | anything else: stop |
| `games` | games in the window | 0 outside game windows is normal |
| `events_read`, `verified` | verifier progress, verified markets by type | `verified` empty while `games` > 0 for 10 minutes: investigate `refused_top` |
| `ticks`, `last_tick_utc` | liveness | `last_tick_utc` older than 2 minutes: the thread stalled (trading is unaffected) |
| `rows` | `MKT_SHADOW` rows written | should grow by about `min(MAX, verified)` per tick |
| `no_fair` | rows with no usable fair | high share = the width rule or one-sided international books |
| `would_bid_at_touch` | rows where at least one side passes the 2c edge at the US touch | the opportunity count |
| `modelled_fills` | modelled touch fills | the first throughput evidence |
| `read_errors` | failed reads | rising steadily: lower `MAX` |
| `refused_top` | verifier refusals | `orientation_price_reversed`, `team_identity_unverified`, `settlement_*` in volume = venue format change |

### Log rows to pull

- `MKT_SHADOW`: `slug`, `mkt_kind`, `period`, `line`, `event`, `intl` (international slug), `in_play`, `us_state`, `us_bid`, `us_ask`, `us_bid_qty`, `us_ask_qty`, `intl_bid`, `intl_ask`, `intl_bid_qty`, `intl_ask_qty`, `intl_width`, `fair_yes`, `fair_yes_lo`, `fair_yes_hi`, `no_fair`, `edge_required`, and `would.{YES,NO}.{touch, ask, fair, edge_at_touch, max_px, ticks_vs_touch, joins_touch, would_px, queue_at_px, size_ahead_better_px, why}`.
- `MKT_SHADOW_FILL`: `slug`, `side`, `px`, `mkt_kind`, `quoted_t`, both books at the fill.

From these, per sport × type: share of time a side passes at the touch, queue ahead when it does, modelled fills per market-hour, markouts of modelled fills against later rows (US mid and international mid at +30 s, +2 min, +5 min), and settled P&L once the venue settles.

Limits of the shadow, stated plainly: the fair is the international mid over the last two samples (20–40 s), not the engine's 10-second settled band, so it is slightly more permissive in fast markets; pauses and the late cutoff are not applied (filter `in_play` rows by game clock at analysis time); the modelled fill is a touch fill with no queue. It measures opportunity and adverse selection, not the engine's exact behaviour.

## 3. Bounded probe packet (text, ready; do not cut yet)

**Entry criteria — all must hold on production shadow rows for the family being enabled:**

1. At least **20 modelled fills on at least 10 distinct games** in that sport × type.
2. Mean markout of those fills against the US mid at +2 minutes **≥ 0** and at +5 minutes **≥ −0.5c**, and settled P&L of the modelled fills not negative by more than one standard error.
3. Independence **PASS** for the family (`independence.py` on recorded frames; a snapshot alone is not enough).
4. No venue-format refusals in `refused_top` during the shadow window.

**Packet**

> Enable `spread` and `total` for `<families>` on the integrated release as a bounded live probe. One market per game; existing per-market, per-event, campaign and loss-stop limits unchanged; maker-only; every bid needs the 2c edge against the conservative international fair, a fresh strict cross-venue verification, and an international book no wider than 3c. Props and period lines stay off.
>
> Variables: `PMUS_RN1_MARKET_TYPES=moneyline,spread,total`, `PMUS_RN1_EVENT_MULTI=0`, `PMUS_RN1_MKT_FAMILIES=<families>`, `PMUS_RN1_MKT_PERIODS=fg`, `PMUS_RN1_MKT_MAX_INTL_SPREAD=0.03`, `PMUS_RN1_MKT_PER_EVENT=1`, `PMUS_RN1_MKT_REFRESH_S=120`, `PMUS_RN1_MKT_MAX_AGE_S=360`; keep `PMUS_RN1_MKT_SHADOW=spread,total` on for comparison; `PMUS_TWO_SIDED_INTL_GUARD=1` and `PMUS_TWO_SIDED_INTL_GUARD_REQUIRE=1` already set. No limit variable changes.
>
> Scope: one slate (one evening), the families listed, no automatic repeat. Stop conditions: any `market_type:guard_token_mismatch`; `event_cap_blocks` > 0; two markets of one game in `events_at_risk`; a line market not showing its game's `late:` reason; any existing loss stop. Roll-back: `PMUS_RN1_MARKET_TYPES=moneyline` (held line markets report `market_type:disabled:<kind>` and complete normally).
>
> After the slate: settlement audit of every line-market fill (side and line checked by hand for the first three), fills per slot-hour by market type, live markouts against the shadow's modelled markouts. Realized P&L is settlement-only.

`<families>` is filled from the shadow results. Candidates by book quality today: `nfl:spread:fg`, `nfl:total:fg`, `nba:spread:fg`, `nba:total:fg` (0.5–1c wide on both venues, international book within 3c in 100% of sampled pairs) — none of them has independence evidence yet, which tonight's recorder will provide.

Boot, heartbeat and first-campaign checks for the probe are in `MARKET_TYPES_VALIDATION_20261129.md`, section 5; `PMUS_RN1_MKT_PER_EVENT=1` here is the only difference (one candidate per game and type).

## 4. Sportsbook fair: Shin / multiplicative band wired in

Flag `PMUS_SHARP_DEVIG_BAND` (default 0 = unchanged).

- Each sportsbook fair — moneyline h2h, exact spread / total lines, soccer three-way — is computed under both de-vig rules (`src/pmus_devig.py`); the shadow state stores `fair_yes_lo` / `fair_yes_hi` next to `fair_yes`.
- The trading-first consumer (`rn1_directional_prob`, and the soccer three-way consumer) passes the band to the probability constructor: a YES bid is measured against the lower figure, a NO bid against one minus the higher; the existing age widening applies on top. The source label gains `+shin_band`.
- With the flag on, a fair that only one rule can price is refused. The flag can only make a bid harder to justify.
- `SHARP_SHADOW` rows carry `fair_yes_lo` / `fair_yes_hi` when the flag is on.
- Flag off: no state key, no log key, no computation — byte-identical in the 8 equivalence configurations.

**Validation done here**

| Check | Result |
|---|---|
| Reference implementation's published three-way example `[2.6, 2.4, 4.3]` | matches to 1e-9: 0.372994, 0.404779, 0.222227; z = 0.01694251 |
| Reference two-way example `[1.5, 2.74]` | matches to 1e-12: 0.650852, 0.349148 |
| Synthetic books: four two-way, three three-way, one four-way | sums to 1; favourite never lower and long shot never higher than multiplicative; band = min / max; band width grows with how lopsided the book is (0 at 1.91 / 1.91, about 2c on the long shot at 1.05 / 13.0) |
| Through the fair functions | moneyline band from a Pinnacle-shaped event; soccer three-way under Shin; consumer reads the band, refuses without one, refuses an inverted one |

17 tests in `tests/test_pmus_sharp_devig_band.py`.

**Not validated: real sportsbook quotes.** There are none on disk — no recorded Pinnacle or Odds API snapshot anywhere under `analysis/` or `data/`, and the odds API is unreachable from here. Production logs can close this, but note what they contain: `SHARP_SHADOW` rows log the de-vigged `fair_yes`, not the raw decimal odds, so the band cannot be recomputed from existing rows. To validate live:

1. Set `PMUS_SHARP_DEVIG_BAND=1` on the release where the sportsbook shadow already runs. If `PMUS_RN1_DIR_SHARP` is on there, this changes live bids (only by tightening them); if the sportsbook path is shadow-only, it changes nothing but the logs.
2. Pull kind `SHARP_SHADOW`: `slug`, `sport`, `start`, `fair_yes`, `fair_yes_lo`, `fair_yes_hi`, `source`, `odds_age_s`, `bid`, `ask`, `mid_minus_fair`, `mode`, `yes_px`, `no_px`. Also `SHARP_SHADOW_FILL` (`slug`, `side`, `px`, `fair_yes_at_quote`, `fair_yes_now`), `SHARP_LINES` and `SHARP_SOCCER` (`priced`, `reasons`), `SHARP_STATUS`.
3. Per sport: band width (`hi − lo`) by price level; how often the band changes the would-quote (`yes_px` / `no_px` against `fair − 2c` at `lo` / `1 − hi`); for modelled fills, whether fills that only the point fair admits have worse markouts than fills the band also admits. That last comparison is the test of whether the band earns its cost.

## 5. Sports-data repositories

Not revisited. The one coverage problem they could address is the player-name ambiguity refusal (42 of 597 NBA props), and props are blocked for two larger reasons (settlement mismatch, 22c-wide international books). A roster table would not unblock anything today.

## 6. Flags added in this round

| Flag | Default | Effect |
|---|---|---|
| `PMUS_RN1_MKT_SHADOW` | empty | production shadow for `spread`, `total` (and `team_total`); no order path |
| `PMUS_RN1_MKT_SHADOW_MAX` / `_EVERY_S` / `_SLATE_S` / `_LEAD_S` / `_EDGE` | 16 / 20 / 300 / 3600 / 0.02 | shadow settings |
| `PMUS_SHARP_DEVIG_BAND` | 0 | sportsbook fairs carry and are judged on the Shin / multiplicative band |
| `PMUS_RN1_MKT_REFUSE` / `PMUS_RN1_MKT_FAMILIES` | empty / empty | family refuse list / allowlist (earlier this session) |
