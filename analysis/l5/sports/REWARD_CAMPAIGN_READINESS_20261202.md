# Reward-adjusted live inventory accumulation: campaign readiness (2 Dec 2026)

Branch `dev/l5-reward-campaign` (from `dev/l5-hybrid-integ` @ `5ed43dd4a`, with the reward-scoring corrections `90b9ecbd9` merged in).
This is development and read-only research. No order was placed, no credential was used, nothing was deployed and nothing on Railway was changed.

| Label | Meaning |
|---|---|
| **CREDITED / PAID** | a venue reward row with status PAID. This is the only reward money. |
| **SETTLED** | trading P&L of a market with a venue resolution and a final price, reconciled against the venue's trades |
| MODELLED | arithmetic: the scorer applied to a book, times assumptions. It is never money. |
| ASSUMED | an allowance that has not been measured (inventory risk per fill, uptime) |

## 0. Answers in brief

1. **Fair coverage.** In the LIVE phase, the reward-paying markets with the richest rewards per contract-hour have **no usable independent fair**. These are live table tennis (`setkame*`, `wtt`) and live doubles (`atpdb`, `wtadb`).
   - The favourite-simple acquisition refuses them (`bb_no_fair`), as it should.
   - Mainline team sports (NBA, NHL, NFL) do get a live fair, from intl with a Kalshi cross-check. Their reward share at $1 is about 0.
   - ATP, WTA and ITF may get one, but this is unverified live (§1).
   - I did not weaken any fail-closed default. A fair-free, pairing-only mode is **proposed, not built** (§1.3).
2. **Discovery.** Discovery is sport-agnostic. The gates that drop table tennis and doubles are:
   - the intl-guard REQUIRE filter (no token, or no fresh intl quote);
   - the strict-sports allowlist;
   - the bid band 0.25–0.75;
   - the late cutoff (table tennis from set 4, tennis from set 3).

   The env in §2 admits every reward family to the candidate list. Only weakening the fair requirement would make table tennis or doubles quotable, and I do not recommend that.
3. **New features:** all default **OFF**. All caps are unchanged. They are listed in §3 with their tests.
4. **Full-path validation.** The real Engine ran with every campaign flag ON, over a fake venue, fair feed and clock. 6 scenarios and 13 pytests cover every owner item, and **all pass** (§4).
5. **Regression.** Results are in §5:
   - full suite: same 26 failures as the baseline;
   - flag-off harness ×4: byte-identical;
   - Route B: byte-identical;
   - Route B and AB_FC=quiet with all flags on: PASS, post-only only.
6. **Forecast (MODELLED, conservative, §6).** Quoting one market at a time at $1 per order, on only the markets the engine can quote live today (ITF and ATP/WTA):
   - modelled reward: **$0.55–2.76 per UTC day**;
   - P(day ≥ $1): **0.14–0.69**;
   - inventory cost: **$3.5–28 per day**;
   - net: **−$28 to −$1.6 per day**.

   Adding table tennis, which has no fair, does not change the sign. **The campaign is ready to run as a bounded evidence-collection probe. It is not an expected-profit deployment.**

## 1. Fair coverage in the LIVE phase (task 1)

### 1.1 Where a live fair can come from (code)

`Engine.rn1_directional_prob` picks the first of these that applies:

- `rn1_live_fair` (`PMUS_LIVE_FAIR`). Sources in order: intl, then Kalshi. A reading must be two-sided, fresh and within the spread limit.
- The settled intl band.
- The Kalshi pregame fair.
- The sportsbook shadow, which has no in-play rows.

The intl guard (`IntlGuard.token`) maps a market in one of these ways:

- **Exact slug**: PMUS `aec-X` maps to intl `X`. This covers team sports and some esports slugs.
- **Name match**: `PMUS_TWO_SIDED_INTL_NAME_MATCH`, default `atp,wta`.
- **Reward-led mapping** (`PMUS_RN1_REWARD_LED_FAIR=1`):
  - intl prefix `setkamecz-` for Czech table tennis **only**;
  - intl prefix `atp-doubles-` for `atpdb`;
  - Kalshi `KXITFMATCH` / `KXITFWMATCH` for ITF.

Kalshi series cover nba, nhl, nfl, cfb, cbb, atp and (with that flag) itfme/itfwo. There is no Kalshi series for table tennis, doubles, UTR or esports.

### 1.2 Verdict per market type (code + read-only Railway RN1_QUOTE logs, 27–30 Nov)

| Market type | Mapping | Live evidence | Usable live fair? |
|---|---|---|---|
| **Table tennis `setkamecz`** | intl token (reward-led flag) | 131 live quotes over 21 markets (30 Nov): token on 130 of them, but **fresh intl mid on only 6** and `prob` on **0**. Every one refused `intl_guard:no_fresh_intl` / `no_probability` | **No.** The intl book is not fresh live. |
| **Table tennis `setkameua` / `setkamemd` / `wtt`** | none | 188 live quotes over 7 markets: token 0, `prob` 0 | **No** |
| **Doubles `atpdb`** | intl `atp-doubles-` (flag) | 293 live quotes over 7 markets: token 0, 51 `no_probability`. The mapping flag was not on then; there is no positive evidence | **Unverified, assume no** |
| **Doubles `wtadb`** | none | n/a | **No** |
| **ATP singles** | intl name match + Kalshi `KXATPMATCH` | 201 live quotes (27 Nov): no fair fields were logged then | **Likely yes, unverified live** |
| **WTA singles** | intl name match only | none | **Possible, unverified** |
| **ITF `itfme` / `itfwo`** | Kalshi (flag) | none | **Possible, unverified** |
| **UTR** | none | n/a | **No** |
| **Esports cs2 / dota2 / valorant** | exact slug possible; the reward-led lane keeps esports fail-closed; `late_for` blocks an unknown format | n/a | **No (fail closed)** |
| **NBA / NHL / NFL** | intl exact slug + Kalshi | NBA: 352 of 359 with fresh intl and `prob` 337 (`live:intl`, Kalshi confirming); NFL and NHL similar | **Yes.** The reward share at $1 is about 0, because target sizes are 8,000–75,000. |

Log-reading discipline: only `"RN1_QUOTE"` phrase filters were used, never list-variables, never `L5_LIVE_HB`.

### 1.3 Smallest safe option for table tennis and doubles (proposed, NOT implemented)

The rich live periods have no independent fair. So the only way to quote them is a mode that never relies on a fair for its direction. Proposal: `PMUS_RN1_REWARD_PAIRING_ONLY`, a new flag defaulting to off, limited to an owner-listed set of leagues:

- **Open.** Rest one $1 post-only bid per side at the touch, and only when:
  - the two bids' pair cost is at most `PMUS_RN1_PAIR_CAP` (0.97) or lower;
  - the joint worst case including resting orders fits the $1 residual cap.
- **After the first fill:** no same-side add. Only the existing pairing bid (`_bb_pairing`, which `PMUS_BEST_BID_PAIR_ADMIT=1` already admits without a fair, inside the pair cap) may rest. The residual is held to settlement with no forced exit.
- **Cost:** it creates up to $1 of directional residual per market with **no edge**. History: about −29c per stranded contract; −$45.07 of trading against +$15.75 of rewards on 14–18 Nov.

This is a real new risk, and it needs an owner decision. Nothing in this branch enables it.

## 2. Discovery and gates (task 2)

Discovery (`slate_targets` → live `/v1/events?live=true…`, plus pregame `/v1/events?...categories=sports`) admits every `aec-`/`asc-`/`tsc-`/`atc-`/`astatc-` market, with no hardcoded sport. Programmes come from `/v1/incentives`. Ordering goes `RN1_REWARD_RANK` → `REWARD_ADJ_RANK`. Gates, in `select()` order:

| Gate | What it does to table tennis / doubles | Env that admits them (no code change) |
|---|---|---|
| `excluded()` / cricket | cricket is never selected (hard rule); TT and doubles are unaffected | n/a (cricket stays excluded) |
| `late_for` | TT: set ≥ S4 is late. Tennis/doubles: set ≥ S3. Esports: always judged, unknown format blocked | `PMUS_TWO_SIDED_LATE_CUTOFF=0` lifts TT/tennis (**not recommended**). Esports cannot be lifted (safety floor). |
| Band | best bid must be in 0.25–0.75 | `PMUS_TWO_SIDED_BAND_LO` / `_HI` |
| Strict scope | with `PMUS_TWO_SIDED_STRICT_SPORTS=1`, only leagues in `PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS` | add `setkamecz,setkameua,setkamemd,wtt,atpdb,wtadb,itfme,itfwo,utr,…` (§6 env) |
| Market-types hook | type admission | unchanged |
| Guard REQUIRE | `PMUS_TWO_SIDED_INTL_GUARD_REQUIRE=1` keeps only markets with an intl token. This **drops `setkameua`/`setkamemd`/`wtt`/`wtadb`/`utr`**. `setkamecz`/`atpdb`/ITF pass only with `PMUS_RN1_REWARD_LED_FAIR=1` | `_REQUIRE=0` would admit them, but **this weakens fail-closed. Do not.** Even then the simple profile refuses them (`bb_no_fair`). |
| `PMUS_TWO_SIDED_REWARD_ALLOW` | prefix filter on reward credit | unset = all |
| `PMUS_TWO_SIDED_SLATE` | `live` / `pregame` / `both` | `live` for this campaign |

The REWARD_ADJ ranking has inputs only where a book and spec are already cached. In the e2e harness, two candidates were ranked. On production, candidate books exist only with a book reader on (`PMUS_RN1_RANK_SHARE=1` or the reward ledger).

## 3. Features: flags and tests (tasks 3–9)

Code: `src/pmus_reward_campaign.py` (new, pure), with hooks in `src/pmus_sports_two_sided.py` and `src/pmus_reward_adjusted.py`. The three files owned by the other workstream were not edited. Every flag defaults off.

| # | Feature | Flag (default off) | What it does | Tests |
|---|---|---|---|---|
| 3 | UTC-day tracker | `PMUS_REWARD_DAY` | Per UTC payout day, it tracks accrued (rate × time held) plus remaining-period projection for held markets, and what completed markets accrued. A live market released is re-keyed to the UTC day of its release (settlement). Credited PAID rows replace a market's model. Uncertainty: lognormal, log-sd from the calibration IQR (TT live 2.63, doubles 1.92, esports 1.90, tennis 1.01, else 1.5). It reports `p_clear`, a conservative `e_payable_usd` = P(clear) × total, and the tail-inclusive lognormal figure alongside (not used to decide). It logs `REWARD_DAY` (rate-limited, `PMUS_REWARD_DAY_LOG_S` 300). Labels: MODELLED, never realized. | `test_pmus_reward_campaign.py`: `test_credited_at_or_above_the_floor_clears_for_certain`, `test_deterministic_and_monotone`, `test_conservative_expectation_is_below_the_lognormal_tail`, `test_sigma_from_the_calibration_spread`, `test_tracker_accrues_projects_and_rekeys_a_live_release`, `test_rc_tick_logs_both_lines_without_error` |
| (A) | Calibration applied once | (part of the above) | Method: **raw estimator (event-split pool, `rate_usd_s_event_shared`) × CAL 0.43** (`PMUS_REWARD_DAY_CAL`, capped at 1). The engine row's own calibration is divided out first. The per-programme calibrations are not applied. `CAL_METHOD = raw_estimator_event_split_x_cal_once` | `test_calibration_is_applied_exactly_once`, `test_tracker_and_guard_use_the_once_calibrated_figure`; `forecast.py` asserts the method |
| 4 | Threshold-chase guard | `PMUS_REWARD_DAY_GUARD` (acts inside `PMUS_REWARD_ADJ_RANK` / `_ALLOC`) | Marginal value = E[day payable with the market] − E[without]. It is threshold-aware through P(clear), with credited and accrued amounts in the base. Compared with the ASSUMED inventory risk over the same hours: when the risk is higher, the market is **not promoted**, its reward-justified deeper levels are dropped (`payable_factor`), and it gets **no new spend** from the allocation. All of these only reduce. A market whose trading edge is known non-negative is left to the trading rule. Reward never admits a bid. | `test_guard_refuses_when_inventory_cost_exceeds_the_marginal_payout`, `test_guard_near_the_threshold_refuses_a_cost_above_the_jump`, `test_guard_allows_when_the_marginal_payout_exceeds_the_cost`, `test_guard_allocation_is_reduce_only`, `test_guard_never_raises_a_cap_under_adversarial_rows`; e2e `test_threshold_chase_guard_annotates_and_refuses_in_the_engine` |
| 5 | Replenish after fills | existing | Verified: after a favourite fill, the next pass sends `rn1_extend` within the residual cap. No code change was needed. | e2e `test_replenishment_after_fills` (0 s after the fill) |
| 6 | Asymmetric accumulation / trend / no forced pairing | existing `PMUS_BEST_BID_ACQ_TREND` | Same-side holdings up to the $1 residual cap. A discount (book falling, fair steady) is bought. On deterioration (fair and book falling together) the resting add is cancelled (`acq_trend:falling_deteriorating`) and nothing is sold. No path forces pairing: the pairing bid is opportunistic, inside the pair cap, and the residual is held to settlement. | e2e `test_asymmetric_same_side_accumulation_within_the_1usd_residual_cap`, `test_trend_deterioration_cancels_resting_adds_never_sells`, `test_genuine_discount_is_accepted` |
| 7 | Capital recycling | `PMUS_CAPITAL_RECYCLE` | Committed capital = resting notional + unpaired filled cost (a pair is cash at pairing). It reports per-market capital-hours, time from first commitment to release, releases per hour, and recycle ratio (Σ per-market peak ÷ peak total). It logs `CAPITAL_RECYCLE`, and the block is included in the campaign summary. | `test_capital_recycle_cycles_and_turnover`, `test_committed_is_resting_plus_unpaired_cost` |
| 8 | Economics split | `PMUS_CAMPAIGN_ECON_SPLIT` | Adds `realized_split` to `CAMPAIGN_ECONOMICS`. **total_realized_net = settled trading (gross, venue-reconciled) + credited rewards + credited rebates − fees on settled markets.** Unsettled fees, pending rewards and `modelled_rewards_NOT_REALIZED` sit in separate fields. | `test_realized_split_adds_up_and_keeps_models_apart`, `test_economics_split_only_with_its_flag` |
| 9 | No taker | existing | `PMUS_BEST_BID_TAKER_SHADOW` stays log-only (`executed:false`). With RN1 on, the final gate refuses any non-post-only order (`taker_not_authorized`) unless `PMUS_TWO_SIDED_ALLOW_TAKER=1`, which the campaign does not set. | `test_no_taker_order_can_be_sent_on_the_campaign_path`; e2e: every send post-only |
| – | Tick fail-closed (lead) | always | `Venue._spec_fetch` marks a defaulted tick `tick_source: default`. Reward scoring (`rwadj_row`, `_reward_share_score`) gives no credit on it. Orders keep the 0.01 default as before. | `test_reward_scoring_fails_closed_on_an_assumed_tick`, `test_venue_spec_marks_a_defaulted_tick` |
| – | Settlement drain while latched | `PMUS_TWO_SIDED_SETTLE_WHILE_LATCHED` | **Pre-existing gap:** a safety latch stops stepping, so no closed market becomes `done` and `settle_lookups` records nothing. With the flag on, the drain reads every held market while latched. This is a read-only public price; only a final 0 or 1 is recorded. | e2e `test_watchdog_style_safety_latch_cancels_resting_and_drains`, `test_latch_without_the_drain_flag_shows_the_preexisting_gap` |

`src/pmus_reward_adjusted.py`: `score_quote` now also returns `usd_per_hour_event_shared`. Rows carry `reward_model_event_usd_h` / `projected_event_usd`. `promotable`, `level_count` and `allocate` honour the guard keys only when those keys are present, so with the flag off they behave exactly as before. The deploy `Dockerfile` and `railway.json` watch patterns now include `src/pmus_reward_campaign.py`.

## 4. Full decision-path validation, all features ON (task 10 + lead's list)

Harness: `analysis/l5/sports/throughput/reward_campaign_e2e.py`. Pytest: `tests/test_pmus_reward_campaign_e2e.py` (13 tests, about 25 s).

- **Setup.** It runs the real `Engine` with the exact campaign env (§6), set before import. The venue, fair feed and clock are fake.
- **Slate.** Four successive ~20-minute live table-tennis-like matches, each starting 15 minutes after the previous one, with live programmes ($17 pool).
- **Extra markets.** One reward market with no fair, and one market with a fair but no programme.
- **Events.** Fills on both sides, a partial fill, cross-through fills, a discount phase, a deteriorating phase, settlements across 00:00Z, and a credited PAID row plus a PENDING row.
- **Each tick** it runs `enforce_lock` → `select` → `step_market` → `rc_tick` → `settle_lookups`, plus the pilot meter and `CAMPAIGN_ECONOMICS`.
- **Caps checked every tick:**
  - per market, residual plus same-side resting ≤ $1.00;
  - spend ≤ $12;
  - campaign worst case including resting ≥ −$3.
- **Also checked:** pace ≤ 12 per minute; no `*_error` log kind.

| Owner item | Test | Result |
|---|---|---|
| discovery → rank → allocate → quote → fill → settle → REWARD_DAY / CAPITAL_RECYCLE / CAMPAIGN_ECONOMICS | `test_full_path_discovery_rank_quote_fill_settle_reports` | **PASS**. 15 sends, all post-only. The no-fair market was never quoted. The no-programme market never took the slot. Two UTC payout days. 4–5 releases. The split adds up; credited $0.57 (PAID row only); pending $0.30 kept apart. |
| asymmetric / same-side accumulation within $1 residual | `test_asymmetric_same_side_accumulation_within_the_1usd_residual_cap` | **PASS**. 1.82 YES held one-sided, $0.997 cost; never above $1. |
| replenishment after fills | `test_replenishment_after_fills` | **PASS** (0 s) |
| deterioration: trend cancels resting add, never sells | `test_trend_deterioration_cancels_resting_adds_never_sells` | **PASS**. Cancel reason `acq_trend:falling_deteriorating`; YES inventory never decreased; 0 YES sends while deteriorating. |
| genuine discount accepted | `test_genuine_discount_is_accepted` | **PASS** |
| capital reallocation between successive short markets | `test_capital_reallocation_between_successive_short_markets` (scenario `alloc`: 3-level ladder, $0.33 clips, spend cap $13) | **PASS**. Budget moved p00 → p01 → p02 → p03; every budget ≤ $12; the sum is ≤ the spend cap. |
| threshold-chase guard refuse / allow, including near $1 | engine: `test_threshold_chase_guard_annotates_and_refuses_in_the_engine`; unit: the four guard tests in §3 | **PASS**. In the engine, marginal $0.0004 < risk $0.109 → `chase_ok:false`, not promoted. Near the threshold ($0.95 credited): the marginal exceeds the projection; it refuses when the cost is above it and allows when the cost is below. |
| emergency shutdown: submission lock | `test_emergency_submission_lock_cancels_resting_and_drains_settlement` | **PASS**. 2 bids resting at the halt → cancelled; 0 sends after; settlement recorded. |
| emergency shutdown: watchdog-style safety latch | `test_watchdog_style_safety_latch_cancels_resting_and_drains` | **PASS** with `PMUS_TWO_SIDED_SETTLE_WHILE_LATCHED=1`. Without that flag, the drain does not run (`test_latch_without_the_drain_flag_shows_the_preexisting_gap`). |
| account risk unreadable → fail closed | `test_account_risk_unreadable_fails_closed` (`PMUS_TWO_SIDED_ACCOUNT_RISK=1`, no record) | **PASS**. 0 sends. |
| campaign-loss stop counting resting orders | `test_campaign_loss_stop_counts_resting_orders` (a −$2.80 settled market already booked) | **PASS**. 0 sends; final gate reason `campaign_loss_stop_with_resting:-3.35<=-3`. |
| new flags off: same orders, no new lines | `test_new_flags_off_same_orders_and_no_new_lines` | **PASS**. The order stream is identical (digest). |

Findings from the harness, outside this branch's scope. None is fixed here.

- **A market selected while the only slot is held is released after 120 s flat.** It is only reselected with `PMUS_RN1_RESELECT=1`, which is in the campaign env. Without that flag, the next match in a sequential run is lost.
- **The final gate logs `place_refused_final_gate` on every pass while the stop binds.** That was 538 lines in 65 simulated minutes. This is log volume, not a safety issue.
- **Scorer behaviour (lead to judge).** With the corrected `ladder_quote_estimate`, a book side whose total depth never reaches `targetSize` scores **0**. Live TT books (target 4,800) are usually that thin, so live TT is modelled at $0. Yet history paid $1.28 per resting contract-hour there. The harness uses target 200 to exercise the path.

## 5. Regression (task 11)

On the committed tree (the `90b9ecbd9` merge plus this work):

- **Full suite, sequential** (`python -m pytest -q -p no:cacheprovider tests`): 26 failed, 8,356 passed, 28 skipped, 1 xfailed. The failing set is **identical** to the 26 ids in `rc_fail_ids.txt` (0 new, 0 fixed).
- **Flag-off equivalence ×4:** `AB_SLOTS=3`; `AB_SLOTS=4 AB_PD=1 AB_ROT=1`; `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`; `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1`. All four are **byte-identical** to qa1–qa4.
- **Route B** (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`): exit 0. Stream and stdout are **byte-identical** to `rb2_rcwt`.
- **Route B with every new flag plus the campaign feature flags on** (via `AB_ENV_JSON`): exit 0, PASS (zero `*_error`, zero AttributeError/TypeError/NameError in `src/`). It made 92 sends, all `post_only:true`. CAMPAIGN_ECONOMICS, CAPITAL_RECYCLE and REWARD_ADJ_RANK lines are present. No REWARD_DAY line appears, because that world has no priced programme row.
- **AB_FC=quiet with the same flags:** exit 0, PASS. It made 41 orders via the batch path, which refuses any non-post-only child (`BatchRefused("child_not_post_only")`). There were no taker or exit stages.

## 6. Campaign inputs (task 12)

### 6.1 Exact env (proposal; every limit as today)

```
PMUS_TWO_SIDED_ENABLED=YES PMUS_TWO_SIDED_RN1=1
PMUS_RN1_TRADING_FIRST=1 PMUS_RN1_DIRECTIONAL=1
PMUS_TWO_SIDED_REWARDS=1 PMUS_RN1_REWARD_RANK=1
PMUS_TWO_SIDED_INTL_GUARD=1 PMUS_TWO_SIDED_INTL_GUARD_REQUIRE=1
PMUS_LIVE_FAIR=1 PMUS_RN1_REWARD_LED_FAIR=1 PMUS_LIVE_FAIR_KALSHI_STALE_S=30
PMUS_TWO_SIDED_SLATE=live PMUS_TWO_SIDED_STRICT_SPORTS=1
PMUS_TWO_SIDED_OPEN_GATE_ALLOW_SPORTS=setkamecz,setkameua,setkamemd,wtt,atpdb,wtadb,atp,wta,itfme,itfwo,utr,nba,nhl,nfl,cfb,cbb
PMUS_TWO_SIDED_MAX_MARKETS=1 PMUS_RN1_RESELECT=1
PMUS_RN1_PER_MARKET_USD=12 PMUS_RN1_RESIDUAL_CAP_USD=1.00 PMUS_RN1_PAIR_CAP=0.97
PMUS_RN1_PILOT_LOSS_USD=3 PMUS_RN1_LOSS_STOP_COUNTS_RESTING=1
PMUS_RN1_OPEN_PACE_PER_MIN=12 PMUS_TWO_SIDED_LATE_CUTOFF=1
PMUS_BEST_BID_MODE=1 PMUS_BEST_BID_LEVELS=0 PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_BEST_BID_ACQ=favorite PMUS_BEST_BID_ACQ_HYST=0.02 PMUS_BEST_BID_ACQ_SIMPLE=1
PMUS_BEST_BID_ACQ_LADDER=1 PMUS_BEST_BID_ACQ_OFFSET_TICKS=0 PMUS_BEST_BID_ACQ_CLIP_USD=1
PMUS_BEST_BID_ACQ_AVGDOWN_EDGE=0.01 PMUS_BEST_BID_ACQ_AVGDOWN_MAX_AGE_S=5
PMUS_BEST_BID_ACQ_TREND=1 PMUS_BEST_BID_INTL_RECHECK=1 PMUS_BEST_BID_TAKER_SHADOW=1
PMUS_REWARD_ADJ_RANK=1 PMUS_REWARD_ADJ_ALLOC=1 PMUS_REWARD_ADJ_GROUP_SCOPE=account_utc_period_end
PMUS_ECONOMICS_REPORT=1
PMUS_REWARD_DAY=1 PMUS_REWARD_DAY_GUARD=1 PMUS_CAPITAL_RECYCLE=1 PMUS_CAMPAIGN_ECON_SPLIT=1
PMUS_TWO_SIDED_SETTLE_WHILE_LATCHED=1
# optional, for candidate books in the reward-adjusted ranking: PMUS_RN1_RANK_SHARE=1
# NOT set: PMUS_TWO_SIDED_ALLOW_TAKER, any cap increase, _REQUIRE=0, LATE_CUTOFF=0
```

Every variable not listed stays as deployed: the lock/window, the account-risk gate, the watchdog, and the evidence capture (default on).

At $1 per order the ladder is 1. One fill uses the full $1 residual cap; after that only the pairing bid may rest. That is why `_ALLOC` has nothing to split under this env. The `alloc` scenario shows it working with a 3-level ladder.

### 6.2 Eligible markets, next ~48 h

Source: a fresh public read at 17:05Z on 2 Dec, 80 requests at ≤ 1/s. File: `reward_campaign_20261202/eligible_markets.json.gz`, written by `eligible_read.py`.

The slate has 1,503 sports markets, of which 785 carry a liquidity programme.

| League | Live programme (pool / target) | Markets (48 h) | Live at read | Live fair? |
|---|---|---|---|---|
| utr | $50 / 500, maxSpread 0.06 | 185 | 10 | no |
| itfme / itfwo | $52 / 7,500 | 118 / 41 | 16 / 16 | possible (Kalshi, unverified) |
| setkameua / setkamemd / setkamecz / wtt | $17 / 4,800 | 100 / 23 / 13 / – | 7 / 2 / 1 / 1 | **no** |
| cs2 / dota2 / valorant | $80 / 7,500 | 59 / 9 / 16 | 3 / 3 / 1 | no (fail closed) |
| atp / wta | $184 / 19,000 | 41 / 15 | 4 / 2 | likely (ATP) / possible (WTA) |
| atpdb / wtadb | $70 / 4,000 | 29 / 7 | 1 / 0 | unverified / no |
| nhl / nba | $350 / 8,000; $30 / 75,000 | 15 / 14 | 0 | yes (share about 0) |
| epl / lal / lmx (soccer) | $1,200 / 10,000 … | 27 / 6 / 6 | 0 | soccer lane only |
| darts (modus), efootball, powerslap | $25–200 | 19 / 30 / 8 | 0 | no mapping |

Period end times:

- **Live periods end at settlement.** That is not published in advance: `end` is absent on every row read.
- **day_of periods end at event start.** The per-market `eventStartTime` is in the file.
- ITF rows often carry a 00:00 placeholder start, so their UTC-day assignment is approximate.

### 6.3 Conservative forecast per UTC day (MODELLED; `forecast.py` → `forecast.json`)

Method:

- **Calibration, applied once.** Raw estimator × 0.43. The live-sample $0.12–0.57 per match is uncalibrated, so it is multiplied by 0.43. The history-anchored ATP figure has its per-programme calibration (1.94) divided out first.
- **Day law.** Account × UTC day of period end, $1 floor, `RC.day_dist` (calibration-IQR log-sd).
- **Capacity.** One market at a time, sequential, capped at 10 ITF and 6 ATP/WTA per day (30 TT in the counterfactual).
- **Inventory cost:** $0.22–1.75 per match.

| UTC day | Scenario | Markets | Modelled reward | P(day ≥ $1) | Payable (conservative) | Inventory cost | Net (modelled) |
|---|---|---|---|---|---|---|---|
| 2 Dec (rest of day) / 3 Dec | quotable now (ITF + ATP/WTA) | 16 | $0.55–2.76 | 0.14–0.69 | $0.07–1.91 | $3.5–28 | **−$28 to −$1.6** |
| same | + table tennis, if it had a fair | 46 | $2.1–10.1 | 0.22–0.49 | $0.46–4.91 | $10–81 | **−$80 to −$5.2** |
| 4 Dec (partial read) | quotable now | 6 | $0.03–0.31 | 0.00–0.05 | ~$0–0.01 | $1.3–10.5 | −$10.5 to −$1.3 |

Trading P&L range: from minus the inventory cost (adverse markouts −0.5c at 30 s to −1.7c at 300 s; residual about −29c per contract at settlement) up to about 0. There is no evidence of directional skill.

Uncertainty, stated plainly:

- The calibration spread is about 10×.
- The live competition was measured on a pregame or short sample.
- ITF and ATP live fair coverage is unverified.
- The fill and inventory costs come from few matches.
- The pregame period crossing midnight is the one unresolved grouping case.

**Reading.** At $1 per order, one market at a time, the expected UTC-day reward rarely clears $1 and does not cover the inventory cost. A bounded campaign is useful as evidence: it projects the UTC-day total live and checks it against PAID / SKIPPED. It is not a positive-expectancy deployment.

## 7. Files

- `src/pmus_reward_campaign.py` (new)
- `src/pmus_sports_two_sided.py` (hooks)
- `src/pmus_reward_adjusted.py` (event-shared fields, guard-aware rank/levels/allocation)
- `deploy/pmus_spring_l5/Dockerfile` and `railway.json`
- `analysis/l5/sports/throughput/reward_campaign_e2e.py`
- `analysis/l5/sports/reward_campaign_20261202/` (eligible read, forecast)
- `tests/test_pmus_reward_campaign.py` (22)
- `tests/test_pmus_reward_campaign_e2e.py` (13)
