# Spreads and totals — validation status, independence, and the disarmed-production checklist (29 Nov 2026, 05:46Z)

Branch `dev/l5-sports-markets`, on top of `dev/l5-integrated-review` (`cf20b88ff`). Follows `MARKET_TYPES_20261129.md`. Everything here is THEORETICAL replay on recorded public books; nothing is realized, nothing is deployed, no limit is changed.

**Status in one paragraph.** No sport × type can be enabled on evidence yet. On 2 hours of late Saturday games (27 games, about 56 market-hours) the corrected replay places 456 orders and fills **none** of them under the 3c international-width rule, at all three fill models. Every fill the replay can produce (14 without the rule) happens while the international book is wider than 3c, which is exactly when its mid is not a fair; the few of those that have settled lost money. The international book passed the independence check for CFB spreads, CFB totals and NHL totals; no family failed. The first data that can change the verdicts is Sunday's NFL and NBA slate.

> Update 13:15Z: rerun on the complete, fully settled tape (93 markets) — still 0 fills in 487 orders under the 3c rule. The no-rule diagnostic is now +$1.12 on 7 settled markets (SE $4.14), so the remark below that those fills lost money no longer holds. See `MARKET_TYPES_SHADOW_PROBE_20261129.md` for the rerun, the production shadow and the probe packet.

## 1. Replay correctness

| Rule | How it is enforced |
|---|---|
| A recording gap never fills | Every run passes `max_gap_s = 30` to the harness (gap guard from `dev/l5-sports-scale`, brought in with its tests). Resting bids are cancelled at a hole and the fair and pause histories restart. Effect here: 16 fills → 14 with the guard on the no-width diagnostic; 1 gap cancel in the production-rule run |
| Per-event cap | Modelled as production runs it (`PMUS_RN1_EVENT_MULTI=0`): at most one market of a game is in the replay at any time, so the harness's per-market spend and unpaired caps are the per-event caps. Per 30-minute recorder slice the market kept is the one already held, else the one nearest 50/50 |
| Independent fair only | A frame whose international book is wider than 3c carries no fair (production rule `PMUS_RN1_MKT_MAX_INTL_SPREAD`) |
| Fill models | touch, through, and queue (queue position from the recorded top-3 levels and traded volume, which the market sampler keeps) |
| Settlement | P&L only for markets the venue has settled. Unsettled markets are reported separately, marked at the last international mid and labelled MARKED |

Script: `analysis/l5/sports/market_types/replay.py`. One command for everything: `bash analysis/l5/sports/market_types/rerun.sh <rec_dir> [inventory.json]`.

## 2. Results on the hours recorded so far (29 Nov 03:39–05:46Z)

92 markets, 50,994 frames, 37 settled by the venue. Late CFB (in play), NHL west-coast games, a few CBB games.

### Books and the fair

| Sport | Type | Markets | Market-hours | US spread | Intl spread (mean) | 3c width rule passes | US moves ≥ 1c | Intl moved first |
|---|---|---|---|---|---|---|---|---|
| CFB | spread | 34 | 20.0 | 1.1c | 10.4c | 60% | 718 | 74% |
| CFB | total | 33 | 21.5 | 1.5c | 18.3c | 53% | 700 | 65% |
| NHL | spread | 5 | 4.2 | 2.3c | 4.2c | 64% | 163 | 68% |
| NHL | total | 6 | 3.5 | 2.6c | 4.6c | 57% | 181 | 75% |
| CBB | spread | 7 | 3.4 | 4.2c | 40.9c | 15% | 177 | 47% |
| CBB | total | 6 | 3.9 | 4.6c | 32.8c | 18% | 229 | 55% |

Where a bid at conservative fair − 2c sits against the US touch (share of side-seconds with a settled fair):

| Sport | Type | Fair settled (share of open time) | At or inside the touch | ≤ 1c behind | 1–2c behind | > 2c behind |
|---|---|---|---|---|---|---|
| CFB | spread | 43% | 5.7% | 17.6% | 49.6% | 27.2% |
| CFB | total | 37% | 7.5% | 21.5% | 44.4% | 26.5% |
| NHL | spread | 53% | 11.6% | 31.9% | 27.6% | 29.0% |
| NHL | total | 38% | 6.3% | 11.9% | 66.3% | 15.5% |
| CBB | spread | 20% | 16.8% | 39.9% | 30.7% | 12.5% |
| CBB | total | 11% | 7.8% | 22.2% | 48.7% | 21.2% |

### Fills and P&L

One market per game and type, every game may quote:

| Width rule | Fill model | Orders | Fills | Markets traded | Settled P&L (n) | MARKED P&L (n, unsettled) |
|---|---|---|---|---|---|---|
| **3c (production)** | touch | 456 | **0** | 0 | – | – |
| **3c (production)** | queue | 456 | **0** | 0 | – | – |
| 5c | touch / queue | 563 / 574 | 0 / 4 | 0 / 2 | – / +$0.06 (1) | – / +$0.12 (1) |
| 8c | touch / queue | 629 / 641 | 5 / 4 | 1 / 2 | – / +$0.06 (1) | −$0.19 (1) / +$0.10 (1) |
| none (diagnostic) | touch / queue | 892 / 893 | 14 / 14 | 4 / 6 | −$2.46 (1) / −$1.58 (2, SE 1.70) | +$0.17 (3) / +$1.02 (4) |

The through model also gives 0 fills at 3c. With one market per game across types and 2 or 4 slots (as deployed): 123 / 240 orders, 0 fills. There are no fills, so there is no matched or residual P&L, no SE and no markout to report yet. In the diagnostic rows the few settled fills are negative (−$2.46 on one market at touch, −$1.58 on two at queue) and the marked figures are not settlements; both rest on 4–6 markets.

Full output: `market_types/REPLAY_20261129_0546Z.txt` and `.json`.

## 3. Interim verdict per sport × type

Definition. **ENABLE-CANDIDATE**: settled P&L positive at touch, through and queue, each on at least **N = 30 settled markets with fills** from at least **2 slates**, and positive by more than one standard error at each model. **REJECT**: the same sample size and negative by more than one SE at every model. Otherwise **NEEDS-DATA**. A pooled row per type (all sports) is also computed; a pooled pass does not enable a sport whose own figures are negative.

| Sport | Spread | Total | Note |
|---|---|---|---|
| NFL | NEEDS-DATA (0 / 30) | NEEDS-DATA (0 / 30) | nothing recorded yet; first games 18:00Z |
| NBA | NEEDS-DATA (0 / 30) | NEEDS-DATA (0 / 30) | nothing in play recorded yet; first game 20:30Z |
| NHL | NEEDS-DATA (0 / 30) | NEEDS-DATA (0 / 30) | 0 fills in 7.7 market-hours |
| CFB | NEEDS-DATA (0 / 30) | NEEDS-DATA (0 / 30) | 0 fills in 41 market-hours; season nearly over |
| CBB | NEEDS-DATA (0 / 30) | NEEDS-DATA (0 / 30) | width rule passes 15–18% of the time; unlikely to trade |
| All sports pooled | NEEDS-DATA (0 / 30) | NEEDS-DATA (0 / 30) | |

Nothing is REJECT: zero fills is absence of evidence about P&L. It is, however, direct evidence about **throughput**: under the production rules these books would have added no fills in two hours of 27 live games.

### When the data can be sufficient

The comparator is CFB moneylines on the 28 Nov tape: about one traded market per 12 market-hours with every market quoting. If line markets trade at that rate (the first two hours say they trade less):

| Slate | Market-hours per type | Traded markets per type (at the moneyline rate) | Recorded and settled by | Enough for N = 30? |
|---|---|---|---|---|
| Sun 29 Nov CBB (from 17:00Z) | ~40–80 | 0–3 (width rule rarely passes) | Mon 05:00Z | no |
| Sun 29 Nov NFL (18:00Z, 21:05/21:25Z, 01:20Z) | ~36 | ~3 | Mon 05:30Z | no — about 10 NFL slates per type |
| Sun 29 Nov NBA (from 20:30Z) | ~15–25 | ~1–2 | Mon 06:00Z | no — about 15–30 game nights per type |
| Pooled, all sports per type | ~100 per day | ~8 per day | – | about 4 days, 2 slates reached on day 2 |

Rerun points for Sunday: **22:00Z** (early NFL window settled), **01:30Z Mon** (late window), **06:00Z Mon** (everything, including Sunday night). The recorder stops at about 09:40Z on 30 Nov; to keep recording later slates, refresh the slate file and restart it (commands in section 6).

The earliest honest decision is therefore the pooled per-type verdict around 3 Dec, and only if fills appear at all. If Sunday's NFL and NBA books also produce zero fills under the width rule, the right conclusion is that these markets add candidates but not fills at a 2c edge, and the lever to examine is the edge and placement policy, not more recording.

## 4. Independence of the international fair

Method (`market_types/independence.py`), per family: lead-lag in both directions on recorded frames (moves ≥ 1c, 30 s window, holes skipped), and mirrored quotes — the share of frames where a top-of-book price is identical on both venues **and** its size is the same within 2% (size ≥ 50). A one-shot snapshot of verified pairs covers families not yet recorded; a snapshot can only fail a family.

| Sport | Type | Frames | Mirrored top quote | US moves: intl first / after | Intl moves: US first / after | Verdict |
|---|---|---|---|---|---|---|
| CFB | spread | 17,516 | 1% | 74% / 13% | 24% / 31% | **PASS** |
| CFB | total | 18,380 | 1% | 66% / 13% | 21% / 25% | **PASS** |
| NHL | total | 3,185 | 1% | 75% / 13% | 34% / 33% | **PASS** |
| NHL | spread | 3,719 | 5% | 68% / 12% | 29% / 28% | INCONCLUSIVE (mirrored 5%; 8-pair snapshot 12%) |
| CBB | spread | 2,591 | 0% | 47% / 13% | 39% / 39% | INCONCLUSIVE (intl leads by less than 2×) |
| CBB | total | 3,038 | 0% | 56% / 17% | 38% / 35% | INCONCLUSIVE |
| NFL | spread, total, team total (full game, 1H, Q1–Q3) | snapshot only, 13–25 pairs each | 0–4% | – | – | INCONCLUSIVE until recorded |
| NBA | spread, total | snapshot only, 25 pairs each | 4% / 0% | – | – | INCONCLUSIVE until recorded |

- The international venue leads the US venue three to one on CFB lines and more than two to one on NHL totals. The US book follows; it is not the source of the international price.
- **Correction to the earlier document.** It suspected a shared market maker in thin NFL families because median top sizes matched (1,005 vs 1,005). Requiring the price to match as well, the mirrored share in the snapshot is 0–4% for every NFL family. Equal sizes were round lots, not mirrored quotes. No family fails.
- First-half and quarter lines stay off by default because they are unrecorded (INCONCLUSIVE), not because they failed.

Controls added: `PMUS_RN1_MKT_REFUSE` (families never admitted; default empty since none failed) and `PMUS_RN1_MKT_FAMILIES` (optional allowlist; a malformed entry admits nothing). The checklist below uses the allowlist so that only families that passed can be admitted.

## 5. Disarmed-production checklist: `spread,total`, one market per game

Scope: widen the candidate set only. `PMUS_RN1_EVENT_MULTI=0` keeps one market per game, so per-game risk is unchanged and the per-event cap equals the per-market cap. Cut the packet only when section 3 shows ENABLE-CANDIDATE for the families listed.

**Variables (additions to the current trading-first release; nothing else changes)**

| Variable | Value | Why |
|---|---|---|
| `PMUS_RN1_MARKET_TYPES` | `moneyline,spread,total` | the feature; an unknown word disables it |
| `PMUS_RN1_EVENT_MULTI` | `0` | one market per game |
| `PMUS_RN1_MKT_FAMILIES` | the families with an ENABLE-CANDIDATE verdict **and** an independence PASS, e.g. `nfl:spread:fg,nfl:total:fg` | nothing else can be admitted |
| `PMUS_RN1_MKT_PERIODS` | `fg` | full game only |
| `PMUS_RN1_MKT_MAX_INTL_SPREAD` | `0.03` | the rule the replay was run with |
| `PMUS_RN1_MKT_PER_EVENT` | `2` | candidates per game and type |
| `PMUS_RN1_MKT_REFRESH_S` / `PMUS_RN1_MKT_MAX_AGE_S` | `120` / `360` | re-verification period / lifetime |
| `PMUS_TWO_SIDED_INTL_GUARD` / `PMUS_TWO_SIDED_INTL_GUARD_REQUIRE` | `1` / `1` | already set; without both every line market is refused |
| not set | `PMUS_RN1_EVENT_SPEND_USD`, `PMUS_RN1_EVENT_UNPAIRED_USD`, `PMUS_RN1_PROP_*`, `team_total`, `prop` | defaults; props stay blocked |

Request budget: two extra public GETs per game in the slate every 120 s (US event detail about 1 MB, international event), from a background thread. With 15 games that is 15 requests a minute on the public gateway; confirm against the request budget before arming.

**Boot must show**

1. `market_types_enabled` with `kinds=["moneyline","spread","total"]`, `multi=false`, `prop_yes_only=false`, `guard=true`. `guard` false or null means every line market will be refused.
2. No `market_types_config_error`.
3. `intl_guard_enabled` with `require=true`.
4. Image check: `src/pmus_market_types.py`, `src/pmus_market_hooks.py`, `src/pmus_devig.py` present (the engine imports the hooks at module scope and cannot boot without them).

**Heartbeat (`market_types` block) must show**

| Field | Healthy | Stop and investigate |
|---|---|---|
| `kinds`, `multi` | as configured | anything else |
| `events` | about the number of NBA/NHL/NFL/CBB/CFB games in the slate | 0 while games are listed |
| `events_read` | rising every 2 minutes | flat for more than 6 minutes (verifications then expire and all line bids stop — fail closed, but nothing trades) |
| `read_errors` | 0 or rare | rising steadily |
| `verified` | non-zero for each allowlisted type while games are within the window | 0 for a whole slate |
| `targets` | ≤ 2 × types × events | – |
| `lost` | small, mostly `verification_stale` after games end | `verification_lost` on markets we hold |
| `refused_top` | dominated by `no_exact_line`, `no_intl_event`, `family_not_allowlisted`, `orientation_unverified:no_two_sided_price` | any `orientation_price_reversed`, `team_identity_unverified`, `intl_settlement_text_vs_line_mismatch`, `settlement_*` in volume: a venue format change — disable the type |
| `side_blocks` | rising (it counts every withheld bid) | – |
| `event_cap_blocks` | 0 with one market per game | non-zero: two markets of one game are exposed — stop |
| `events_at_risk` | at most one market per game, figures inside the per-market caps | two markets listed for one game |

**Watch in the first campaign**

- Verification freshness: every `SELECTED` of an `asc-` / `tsc-` slug should be preceded by a `MARKET_TYPES` log for its game within 360 s.
- Guard token match: no `market_type:guard_token_mismatch` in `RN1_QUOTE` reasons. One occurrence means the guard and the verifier disagree on the token; stop.
- Quote reasons on line markets: expect mostly `tf_no_fair`, `market_type:intl_book_too_wide`, `tf_negative_ev`. `market_type:unverified:*` on a held market is the fail-closed path working; completions must still post.
- Late cutoff: a line market in Q4 / P3 / overtime must show the same `late:` reason as its game's moneyline. If the moneyline is late and the line market is not, stop (state aliasing failed).
- Slot use: a line market holding a slot with no fills displaces a moneyline. Compare fills per slot-hour by market type after the first slate.
- Orientation spot check: for the first three fills, read the US market and the international market by hand and confirm side and line.
- Roll-back: set `PMUS_RN1_MARKET_TYPES=moneyline`. Held line markets then report `market_type:disabled:<kind>` for new exposure and are completed or settled normally.

## 6. Recorder

Running detached since 03:39Z, read-only public GETs, 4 s cadence, up to 44 strictly resolved pairs per 30-minute slice (two spreads, two totals, one team total, two props and one first-half spread per game, in-play games first, NFL then NBA, NHL, CFB, CBB). Ends about 09:40Z on 30 Nov. Output directory: the scratch `rec_mkts`.

To continue after it ends (from the directory holding the scratch copies; the repo copies in `market_types/` are the same code):

```
python3 -I analysis/l5/sports/market_types/fetch_us_slate.py us_events.json
MKT_SRC_ROOT=$PWD nohup python3 -I analysis/l5/sports/market_types/mkt_driver.py us_events.json <rec_dir> $(python3 -c "import time;print(time.time()+30*3600)") > <rec_dir>/driver.log 2>&1 &
```

## 7. Player props

No prop family can be validated today, and nothing was implemented for them beyond what already exists (YES-only opt-in, off).

- **The settlement mismatch can be removed on paper.** With q the probability the player does not play and p the last fair YES price: the international YES price is already a low fair for the US YES; a conservative US NO fair is the international NO price minus q_max × p. That needs an upper bound on q from the player's status.
- **A keyless status source exists but is not reachable from this environment**: the league's official injury report and the public ESPN injuries endpoint both returned no response through the sandbox proxy (as did the odds API). Not tested, so not implemented.
- **The binding problem is the price, not q.** International NBA prop books are 22c wide at the median and never within 3c (15 of 15 sampled pairs). A haircut on a 22c-wide mid is not a fair for either side.
- **What would work**: a de-vigged sportsbook prop price. Sportsbooks void a prop when the player does not play, which matches the US venue's "last fair price" rule far better than the international "resolves No" rule, so it prices both sides without a haircut, and it covers NFL and NHL props (about 3,900 markets with no international twin). The repo already has the pure pricing function (`pmus_sports_line_fair.prop_fair`, exact stat key, player and half-point line) and now the Shin / multiplicative band. The external dependency is a player-props odds feed: The Odds API's per-event "additional markets" endpoint on a paid plan, billed per market and region per event. Plan prices and quota cost were not checked here and must be confirmed before committing.
- Until that feed is reachable and a tape of sportsbook prop prices against US prop books exists, props stay BLOCKED.
