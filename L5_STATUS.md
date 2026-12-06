# L5 Canonical Pipeline — Status (2026-09-02)

Subject: Polymarket trader `l5zn1bwom8etsk`
(`0xb945945d5bcaf7b56834d4da8cdf8f8f94b2db68`). Research only: every code
path here is public-data GET-only; nothing trades, authenticates for
orders, or touches live services.

## 2026-12-06 02:15Z — PMUS_EDGE_TAKER at the live size: PAPER-positive at N $0.09; RC d40c7ebc1; disarmed deployment authorization prepared (NOT AUTHORIZED)

**Forward sample at the live size.** 5 Dec 23:00Z to 6 Dec 02:00Z, CBB only, 25.17 market-hours. It is PAPER on displayed books, with the exact decision fee and per-fill banker's-rounded fees.
- **At N = $0.09:** 77 closed trips, 96% winners.
  - API θ 0.0695: +$0.0278 per trip (CI 0.021–0.034).
  - θ 0.11: +$0.0230 per trip (CI 0.016–0.029).
  - That is about $0.085 / $0.070 per pinned market-hour.
  - The next-sample latency stress stays positive.
- **At the venue minimum q = 0.01,** every fee rounds to $0.00. That adds 2.5¢ per contract at θ 0.0695 (about 4¢ at θ 0.11) that would not survive at a larger size. At N = $0.09 rounding adds 0.65¢ per contract.
- **Convergence after unrounded fees** is 8–9¢ per contract at every size.

**RC `d40c7ebc1`.** `PMUS_EDGE_TAKER_ONLY` now refuses every non-taker order whatever the taker switch is, and an AST test proves `Engine.place` is the only order path. 44 tests. Full suite: 12 failures, identical to base.

**Watchdog** `l5-halt-watchdog` lists `pmus-spring-l5-probe` as a managed lane (`:OK`, `cancel_enabled`).

**Documents:**
- disarmed deployment: `reports/l5_edge_taker_disarmed_deployment_authorization_20261206.md` (lock 1, taker off, allow-taker off, taker-only on);
- live package §9: Step B is a separate approval. Live tests are sequential only, with no concurrent sizing. N 0.09 / CUM 0.36 / RT 0.05, with R re-read at preflight.

## 2026-12-06 03:15Z — Edge-taker RC d40c7ebc1 deployed DISARMED and verified (owner-approved); Step B live window prepared, NOT authorized

- Owner approved the disarmed deployment. `release/pmus-edge-taker-rc-d40c7ebc1` pushed from the verified bundle; `pmus-spring-l5-probe` deployment `a64448e5` SUCCESS on `d40c7ebc1b28720445fb4ae139d2ad93843f49f7`. Lock 1, taker 0, allow_taker 0, taker_only 1; staged N 0.09 / CUM 0.36 / RT 0.05.
- All 8 post-deploy checks PASS (30-min no-order observation, watchdog OK, account unchanged at R 0.3891). Rollback target `4ea51db3`.
- Step B (one ≤2 h window, one pinned in-play market, alone on the account): `reports/l5_edge_taker_live_window_authorization_20261206.md`. NOT AUTHORIZED.
- PMData free key connected via proxy (probe 200). Full pipeline run started (≤200 of 600 free downloads; ~300 reserved for overlaying our own Nov 21 / Dec 3–5 windows when they become free).
- Lifelines fill model (`reports/l5_btc5m_lifelines_fill_20261206.md`): completion probability separates extension outcomes out of time (low −14.6c/$, high +2.8c/$); simulator under-fill is a placement gap. Completion-value rule (P(complete)+cost+residual EV+fees+depth+time; sizing/replenishment) in progress, to be frozen and tested only on new windows.
- Recorder BTC5m capture packaged, default-off (`a816dd471`, `reports/pmus_recorder_btc5m_capture_package_20261206.md`), awaiting approval.

## 2026-12-06 02:00Z — BTC5m extension reallocation FAILS; deep-opening measurement probe prepared (not proposed); esports reward eval FAILS (allocator: hold cash)

- **BTC5m decomposition** (121 live windows, $21.08 deployed, −1.07c per $):
  - opening sequences +0.44c per $, CI crosses 0;
  - same-side extension sequences −2.83c per $, CI [−5.4, −1.4].
- **Opening-plan skew rule FAILS** (`reports/l5_btc5m_opening_plan_20261206.md`): it beats only 76% of equal-volume controls, against the 90% bar.
- **Evaluator split-inventory correction** (`ee62b4f79`) verified by hand, with no new test failures.
- **Simulator under-fill bracketed** with CAL, LOW, HIGH and PESSIMISTIC models. CAL matches live capital and net per $.
- **Extension-budget reallocation FAILS** 5 of 6 pre-registered checks (`reports/l5_btc5m_extension_reallocation_20261206.md`):
  - rule −0.96c per $ vs current −0.86c and skip-extensions −0.29c;
  - 50% of equal-capital controls beaten.
  - The fitted tables rank extensions backwards out of time.
- **Deep-opening measurement probe** (touch vs 2 ticks below, identical clips, $0.15 halt):
  - local build `dd840d06c`, default-off;
  - 54 tests; parity with the option off is byte-identical;
  - packaged in `reports/l5_btc5m_open_offset_measurement_probe_20261206.md`. Calibration only. **Not proposed for arming.** It would run sequentially after the edge-taker.
- **Esports reward eval** (`reports/pmus_esports_reward_eval_20261206.md`, paper, 8 markets / 6.35 market-hours): FAIL.
  - Net per capital-hour −0.016 [−0.036, +0.006].
  - Adverse selection 1.87 c/share against a 0.90 break-even at reward × 0.28.
  - It would pass the rule's form only at reward × 0.56. That needs credited-reward calibration; no reward has been credited since 26 Nov.
  - Tennis and table tennis fail on the same harness.
  - The default-off single-slot allocator (`PMUS_REWARD_SLOT_ALLOCATOR`) answers NO_SLOT: hold cash.
- **Edge-taker:** waiting on the forward sample at $0.09 and at the order minimum, then the disarmed deployment authorization. It is first in the sequential live order.

## 2026-12-06 00:15Z — Guard A/B CLOSED and reconciled (realized −$0.0681); esports added to the read-only recorder; edge-taker package fitted to R = $0.3891 (NOT AUTHORIZED)

- **BTC5m guard A/B: closed.** `reports/l5_btc5m_navd_ab_campaign_close_20261206.md`.
  - Disarm: close set at 00:00:20Z; deployment `8ebe8d42` boots `RESIDENT_DISARMED`; watchdog open orders 0; account live orders 0, exposure 0.
  - **Realized −$0.0681** over 24/24 settled windows. The ledger, the account lifetime and the lane all agree. Cash moved −$0.0680; the $0.0001 is unattributed and reported.
  - By arm: C −$0.0418, G −$0.0263. Matched +$0.1246 against residual −$0.1927: **the residual is the whole loss.**
  - Frozen evaluator: H1 +$0.0013 per window, p ≈ 0.42 (underpowered). H2: 72% of controls beaten. H3 frozen figure 0.10 contracts, explained: the evaluator's anchor misses a same-STEP fill, and the lane's logged anchor was 0.19 = the order price. On the rule's own definition H3 is 0.
  - No rearm. Equity room **$0.3891**, no baseline reset.
- **Recorder esports (owner-approved).** `PMUS_WS_ADDON_LEAGUES` + `cs2,valorant,cod,dota2`, `PMUS_WS_ADDON_MAX` 64 → 96. Variables only, same SHA; deployment `c66395ee`.
  - Disk plateau ≈ 40.8 GB, unchanged (20 GiB raw budget); retention ≈ 21–24 h; ≈ +$1/month.
  - After the change: 26 reward-eligible add-on markets (was 11), 0 capped, BTC15m intact, no errors.
  - Re-check after 05:30Z. No esports trading.
- **Edge-taker package fitted.** R = 0.3891 gives N = 0.09, W = 0.11, CUM = 0.36, RT stop 0.05: 3 worst-case trips. Read-only preflight 1–4 pass. **Owner approval required** for the release push, deploy and window.

## 2026-12-06 00:05Z — PMUS_EDGE_TAKER: root cause of the zero-trade 2–4 Dec campaign; RC 8b65b0194 (local, NOT pushed, NOT deployed); bounded probe package NOT AUTHORIZED

**The 2–4 Dec campaign did run, and made 0 taker orders.** Release `09425965d` was on `pmus-spring-l5-probe` and windows 1, 2 and 4 opened. Causes:

- Every window was an NBA game, a family with no replay support. Edges peaked at 0.5–2c against a 3c threshold.
- Windows 3 and 5 never opened.
- The account-risk reader was unreadable for about an hour.
- `PMUS_EDGE_TAKER_ONLY` leaked maker orders. A 0.4 YES fill on MIN-LAC then left the taker logging `position_open`.
- `late:Q4` and the band gates cut the remaining windows short.

**RC `8b65b0194`** is on local branch `l5-edge-taker-rc`. The bundle and patch are in `reports/evidence/edge_taker_rc_20261205/`. Its changes are all default-off or behaviour-preserving:

- a taker-only place gate;
- the exact decision fee;
- strict reserved loss (entry fee plus held positions);
- depth touch match;
- an immediate save of the cumulative stop;
- an `EDGE_TAKER_CONFIG` boot line.

38 new tests. Full suite: 12 failures, identical to base.

**Keyless forward sample** (5 Dec 23:00–00:00Z, CBB only, 7.06 market-hours): 4.8 entries per market-hour and +$0.169 per $1 notional. This is PAPER on displayed books, not realized.

**Risk fit.** CUM = floor_cent(R − 0.02) and W(N) = N + ceil_cent(0.11·N + 0.005). R is the post-BTC5m equity-baseline room. The probe is BLOCKED if R < $0.05.

Package: `reports/l5_edge_taker_live_authorization_package_20261205.md` (NOT AUTHORIZED).

## 2026-12-05 22:10Z — Guard A/B LIVE (2200z C / 2205z G verified); dynamic whole-position policies FAIL; sports refresh FAILS; intl→PMUS TT credible in replay

- **Recorder re-check 23:30Z** (`pmus-ws-evidence-recorder`): disk 36.55 GB, +0.71–0.73 GB/h, 0 errors, memory 0.66 GB, CPU 0.09; raw still under the 20 GiB budget (no retention deletions since 18:00Z); projected plateau ≈ 40.8 GB ≈ 05:20Z < 45 GB → no rollback. Details in `reports/pmus_sports_recorder_rewards_20261205.md`.
- **Campaign live**: 2200z started transport_armed, preflight PASSED; C windows carry no guard key, G windows carry `no_avg_down {on, tol 0}`; watchdog sees our order (not_ours empty). Running unchanged to 00:00Z hard stop.
- **BTC5m dynamic whole-position management** (`reports/l5_btc5m_whole_position_dynamic_20261205.md`, pre-reg 6f86111a6, results 4247ad08a; replay of 97 windows reproducing baseline exactly): P1 escape hatch −0.29/day [−0.89, +0.27]; P2 payoff-engine taker hedge −1.40 [−2.40, −0.35]; P3 evaluator maker hedge −2.25 [−3.24, −1.31]; P4 payoff sizing +0.45 [−0.36, +1.21] but at 44% volume and identical to its random-drop control → **all FAIL**. Hedges convert residual into above-$1 pairs and cost more matched profit than they save; hindsight bound +$2.61/day is not capturable in real time. Sells: release refuses non-buy orders; on this venue a sell ≡ buying the complement, so no new permission is proposed. Nothing implemented.
- **Sports reward refresh** (`reports/pmus_sports_reward_refresh_20261205.md`, pre-reg a7282b545, results 746154254): no credits since 26 Nov (κ not refittable); every family negative after rewards; TT favourite pocket +9.2c settled on 40 fills but −7.2c 60 s markout and 1 upset in 26 → outcome luck, not edge. Payoff-engine two-sided quoting cuts residual 77% but keeps 27% matched volume, net −0.35 $/h [−0.51, −0.21] → FAIL. Esports (no tape) remains the only family more data could flip; recorder league addition awaits owner.
- **Evaluator STEP logging finished** (`reports/l5_btc5m_step_log_eval_20261205.md`; local branch `l5-btc5m-next` tip 6cb21dc63 = 8f2cbe6f6 + 68d9da418 + fix; verified bundle/patch in `reports/evidence/step_log_eval_20261205/`): `L5_BTC5M_STEP_LOG_EVAL=YES` (+ `L5_BTC5M_ACTION_EVAL=SHADOW`) logs compact `action_eval`, `no_avg_down_arm`, `lock_grow` on each STEP. Fixed a latent defect where an unserialisable block could raise after orders and skip window close; each block now built in its own try. Cost 0.10 ms p50 after submission; line p50 3.5 KB. Parity 15/15 byte-identical; 2,668 btc5m/action_value tests pass; full-suite failures (41) identical to release. `campaign_monitor.py` now uses LOGGED values, REPLAYED only as fallback. Needs a separate owner-approved release; not prepared.
- **Intl→PMUS lead** (`reports/intl_pmus_lead_short_duration_20261205.md`, 692dc9cc3, hypothetical replay): taker-in/taker-out H2 +2.67c/share [+2.32, +2.99], 79% winners, 34 s hold — ~$4.5/day per slot at 2 shares; executor defaults (`PMUS_EDGE_TAKER`) +6.70c [+6.02, +7.33] at lower frequency. All maker modes rejected. Caveats: H2 is the discovery-period tape; assumes displayed quote survives 1–5 s (88% on tape); never tested live. A bounded probe would need owner approval (existing proposal EDGE_TAKER_CAMPAIGN_PROPOSAL_20261202.md + `PMUS_LIVE_FAIR=1`). Maker filter (skip resting bid when intl ≥ 1c against) improves +300 s markout +1.2c but fills stay negative.

## 2026-12-05 21:40Z — Guard A/B ARMED for 2200z (2-stage anchor verified); post-only rejections are protective (no fix); RN1 maker follow-ups FAIL

- **Campaign `btc5m-navd-ab-20261205-2200z`** (owner-authorized, SHA 8f2cbe6f6): Stage 1 (21:28Z, anchor −79.367) failed closed as designed and logged combined lifetime −90.47260000; Stage 2 (21:35:36Z, deployment 82229067) set only the anchor to that figure. Verified 21:37Z: ARMED, preflight PASSED, no BLOCKED, binding exposure 0.40, guard on (tol 0) in G windows, no cutoff/depth-cap keys; watchdog 3/3 OK, 0 open orders. Window 22:00–00:00Z, $0.40 halt, no extension/rearm. Log: `reports/evidence/navd_ab_20261205/arming_log.md`.
- **Post-only rejections** (`reports/l5_btc5m_postonly_rejections_20261205.md`): 770/2,366 (32.5%) over 131 windows. Cause: the book moves onto our join price during sequential submission (rejected orders reach the venue a median 1.82 s after decision vs 0.60 s accepted; second order in a step rejected 40.7%). No quote-construction or stale-book defect. Rejected orders, had they rested one tick back, model at −6.7c/contract settled [−10.2, −3.3]: **the rejections avoid adverse fills.** Pre-registered hold-off FAILS (+0.9c [−6.3, +8.4], halves disagree). No trading change implemented; no maker→taker conversion. Report-only option `L5_BTC5M_STEP_LOG_EVAL` (default off, parity byte-identical, 2,661 tests) on local branch `l5-btc5m-next` 68d9da418, patch in `reports/evidence/next_improvement_20261205/` — not released.
- **BTC5m blocker** (`reports/l5_btc5m_next_improvement_20261205.md`): residual −$3.26/day [−4.15, −2.36] vs matched pairs +$2.79/day; net settled −$0.47/day [−1.51, +0.61] at 288 windows/day. Residual mirrors zero edge at fill time. Nothing passes; $480/day is not reachable from BTC5m execution tweaks.
- **RN1 maker follow-ups** (`reports/rn1_maker_followups_20261205.md`): favourite maker FAILS after refreshed settlements (FRONT −31.9c settled; upsets carry 44% of fills); no-add-after-rise gate FAILS; front-of-queue harness ready, NO-GO on current tapes. Soccer blocked for lack of PMUS soccer prints. All hypothetical.

## 2026-12-05 21:30Z — Sports reward-at-size and coverage ranking: no family is profitable at any size; guard A/B campaign authorized and arming

- **Reward-at-size** (`reports/pmus_sports_reward_at_size_20261205.md`, ddfa489a4):
  - The best size is 1 share in every family, and every family is net negative on the central estimate.
  - Measured κ (venue-paid ÷ modelled) is 0.29 [0.12, 0.53].
  - Break-even κ is far above measured κ in every family (for example ATP 1.23 vs 0.004).
- **Coverage ranking** (`reports/pmus_sports_coverage_ranking_20261205.md`, b4c2dd531), net $/h at q=1:
  - tennis −0.31, esports −0.33, table tennis −0.43, soccer −0.48, basketball −1.23.
  - Soccer, basketball and esports do not deserve more coverage on reward economics.
  - Only esports could change with data: it needs adverse selection ≤ 0.27–0.93 c/share.
  - Recorder esports-league addition proposed only (needs owner approval).
- **Guard A/B campaign** `btc5m-navd-ab-20261205-2200z`, 22:00Z–00:00Z:
  - authorized by the owner for the primary block only;
  - Stage 1 armed at 21:28Z with the fail-closed anchor (`reports/evidence/navd_ab_20261205/arming_log.md`).

## 2026-12-05 21:20Z — BTC15m confirmation FAILS (replay); final arming authorization for the guard A/B prepared

- **Guard A/B final arming authorization** (`reports/l5_btc5m_navd_ab_campaign_approval_b_20261205.md` §7):
  - primary 22:00:00Z–00:00:00Z; fallback 22:30Z–00:30Z;
  - loss ceiling $0.40, with equity room $0.4571;
  - refreshed preflight passes (`reports/evidence/navd_ab_20261205/preflight_2200z_refreshed.json`);
  - **NOT armed. Awaiting the owner's final approval.**
- **BTC15m confirmation** (`reports/btc15m_confirmation_20261205.md`, commit e636c8953): **FAIL** on the pre-registered rule.
  - Setup: 122 windows, the existing `decide()` with window-position values ×3.
  - Net per $: −2.09% (back of queue) and −1.79% (front of queue), against the +1.29% required. Matched-pair P&L per $ is also negative, −0.5% to −0.7%, against +2.9% for BTC5m live.
  - About −$0.48/day; capacity $37, not $58.
  - Completion 77% is confirmed, but BTC5m makes more pairs per hour (22.4 vs 13.8).
  - The fixed straddle shadow is −3.6c per window over 125 windows, which contradicts the earlier +31c claim from 22 windows.
  - **No BTC15m probe is recommended.** It would also need runner and adapter changes.

## 2026-12-05 21:25Z — RN1 maker execution: the gap is EXECUTION (fill class), not selection; sports maker lane stays locked

Source: `reports/rn1_maker_execution_20261205.md` (commit 39cb54fb9). Research only; nothing here is realized.

- **RN1's own maker edge is small.** Imbalance-adding maker fills settle at +0.50c/share [−0.35, +1.42]. They are not adversely selected: +0.53c at 60 s.
- **RN1 has no edge where our lane trades.** In tennis, esports and US football, in-game, price 0.20–0.92, RN1 settles at +0.08c [−1.7, +2.0]. 94% of its value comes from cells we do not trade, mainly soccer favourites at ≥ 0.80.
- **Re-weighted to our mix, execution is the gap:**
  - selection gap +0.2c [−2.2, +2.6];
  - execution gap −5.2c [−11.1, +0.2].
- **Mechanism: the fill class.**
  - 69% of RN1's maker fills happen at a level that survives the trade, against 31% (front of queue) and 4% (back) for our tape orders.
  - Applying RN1's survival mix to our tape reproduces RN1's tennis markout.
- **Rejected:** dynamic sizing (fitting on the first half does not help the second) and stop-after-adverse-first-fill (p 0.70).
- **The only candidate left is a front-of-queue, priority-holding maker.**
  - On the tape, FRONT beats BACK by about +1c, but FRONT is still −1.5c.
  - The go/no-go test needs the raw sports book deltas. That means either an export, or adding sports slugs to the recorder's BOOK/LADDER filter. **This needs owner approval.**
  - Until then, the sports maker lane stays locked.

## 2026-12-05 21:20Z — 8f2cbe6f6 DEPLOYED DISARMED on l5-btc5m-live (owner Approval A); Approval B (guard-only A/B, $0.40 halt) PREPARED, NOT ARMED

- **Deploy.** Fast-forward push of `release/l5-btc5m-recovery-rc5` from 3e261e46e to 8f2cbe6f6 at 21:08:52Z. Deployment `830a2248` reached SUCCESS at 21:09:55Z on SHA 8f2cbe6f6. No variables changed.
- **Verified by 21:11Z.**
  - Lane: `RESIDENT_DISARMED` with `can_submit` false; no import errors; settlement recovery left [] with exposure 0.
  - Watchdog: all 3 registries OK, 0 open orders.
  - Account: `live_orders` 0, unresolved 0, equity-baseline room $0.4571 (not reset), limits unchanged.
  - No rollback was needed; the target remains 3dee78d2.
  - Record: `reports/evidence/release_8f2cbe6f6_20261205/deploy_verification_20261205T2111Z.md`.
- **Approval B** (`reports/l5_btc5m_navd_ab_campaign_approval_b_20261205.md`):
  - Windows 2200z–2355z, 12 G / 12 C. The guard (tol 0, ALTERNATE) is the only difference between arms.
  - Lock-and-grow YES in both arms; evaluator SHADOW; cutoff and depth cap unset.
  - Every loss ceiling is `min($0.40, room − $0.02)`, with no arming below $0.20. The halt counts unsettled windows at their worst case.
  - Set builder `scripts/l5_btc5m_eval/navd_ab_set.py`: all local checks pass with the release's parsers.
  - Awaiting owner approval.

## 2026-12-05 21:15Z — 8f2cbe6f6 disarmed release authorization PREPARED (NOT pushed to release, NOT deployed); RN1 G1 selective taker FAILS (hypothetical)

- **Release 8f2cbe6f6** (`reports/l5_btc5m_8f2cbe6f6_disarmed_release_authorization_20261205.md`, evidence `reports/evidence/release_8f2cbe6f6_20261205/`):
  - fast-forward of the deployed 3e261e46e (remote tip checked);
  - fresh-checkout regression 2,641 passed;
  - 12,000-state default-off parity byte-identical;
  - evaluator order-neutral in 12,000/12,000 states, p99 ≤ 9.5 ms;
  - executor diff limited to env readers, plumbing and report keys;
  - rollback to 3dee78d2;
  - watchdog OK with 0 open orders; account `live_orders` 0; unresolved 0.
  - Awaiting owner **Approval A** (disarmed deploy). **Approval B** (guard-only 24-window A/B, cutoff and depth cap unset, evaluator optional) comes separately afterwards.
  - The account equity-baseline room ($0.457 at 20:59Z) binds before the frozen $0.60 campaign halt.
- **RN1 G1 selective taker** (`reports/rn1_g1_selective_taker_20261205.md`, commits 088ffaa2b, bb3875a88): pre-registered tape replay, **FAIL**.
  - Result: −3.98c/share [−13.5, +4.1] on 183 takes in 81 markets, against RN1's +5.5c.
  - The intl fair leads at 30–300 s (+4c) but does not pick settlement winners.
  - Favourites ≥ 0.80 lost −5.9c [−11.8, −0.4].
  - Underpowered: about 500 markets would be needed to detect +5.5c. The paired intl+PMUS samples that would add power are on the `l5-recorder` volume; retrieving them needs owner access.
  - Not implemented.

## 2026-12-05 21:10Z — Queue position REJECTED as an edge input; rewards do not cover adverse selection at our size

Evidence: `reports/evidence/queue_position_20261205/` (README first). Evaluator priors: `reports/evidence/dynamic_execution_20261205/market_edge_priors.json`.

- **BTC5m, our 1,110 fills.** Queue class is measured on a step-book proxy.
  - The touch with a long queue (69% of fills) gives −0.6 c [−1.8, +0.6] at +60 s.
  - The level-emptied vs survived split is strong but known only after the fill.
  - Placement-time queue does not predict the good class: AUC 0.469 / 0.488 by day, and class rankings flip between days.
- **Sports.** Our own fills do not overlap the tape, which starts 18:00Z on 5 Dec. Hypothetical 1-share touch orders on 160 tape markets:
  - tennis −1.5 to −2.5 c;
  - table tennis moneyline −3.8 to −5.0 c;
  - table tennis props about −6 c;
  - BTC15m about 0.
  - Queue-depletion predictors fail on a time split (AUC 0.583 → 0.527 held out).
- **Rewards at our size vs adverse selection:** adverse selection is about 4× (table tennis moneyline) to about 850× (ATP/WTA) the calibrated reward. Table tennis props fail even at the uncalibrated ceiling. The venue has paid $0 since 26 Nov.
- **Consequence.** None of the markets measured so far gives a positive maker input. The evaluator's measured priors are all ≤ 0. Remaining candidates: the crypto scan (reward-eligible ETH/SOL/XRP and longer windows) and the BTC5m calibration study, both still running.

## 2026-12-05 20:45Z — BTC5m dynamic execution part 2: value vs risk separated, sequences measured, completion depth cap (8f2cbe6f6, default off); recorder within limits

Report: `reports/l5_btc5m_dynamic_execution_audit_v2_20261205.md`. Evidence: `reports/evidence/dynamic_execution_20261205/`. NOT deployed, NOT armed.

- **Populations.** The current build has 4,244 steps (the earlier "4,234" was a typo). 3,443 are analysed: armed with a two-sided book. Excluded: 791 BOOK_UNUSABLE and 10 SYNTHETIC_VENUE_FINAL.
- **Evaluator `2fa9af488`.** It reports EV by source (trading at fill-time edge, reward, rebate, measured continuation), and risk separately (guaranteed payoff, expected shortfall, variance, capital, unmatched). Risk is never counted as profit.
  - `best_guarantee` names the buy that most raises the guaranteed payoff, fill-weighted, with its EV cost.
- **HOLD vs guarantee.**
  - A feasible guarantee-raising buy exists at 2,282 of 3,443 steps; 970 of them make the guaranteed payoff ≥ 0.
  - The controller already works that side in 92% of them, at the pair-cap price rather than the touch.
  - Touch completions settle at −3.8 c/contract, so moving them to the touch is a risk choice, not profit.
- **Sequences** (461 excess-creating lots, followed through what actually happened):
  - completion rate 91% → 29% by minute;
  - completion legs carry −1.9 c fill-time edge;
  - sequence value −0.7 c/contract [−2.5, +0.8]. No profitable sequence.
  - Replenishment within 30 s is no better: rejected.
- **Caps** block no positive-EV action under any measured model. Capital recycling is not binding in BTC5m (no merge; settlement within ≤ 5 min).
- **Actionable: completion depth cap `8f2cbe6f6`** (`L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS=10`).
  - Deficit-side buys more than 10 ticks below the touch are not placed or are cancelled; this only removes buys.
  - Those fills settled −20.4 c/contract [−37.8, −2.3]; +$0.345 over 97 windows.
  - It beats 98.7% of random shallower drops (grid 5/7/10/15 fixed in advance). Both current halves agree in sign; the early sample (8 fills) disagrees. Grade: moderate. 7 tests. Regression (`pytest -k "btc5m or action_value"`, clean checkout of `8f2cbe6f6`): **2,641 passed, 0 failed**.
- **Totals.** Guard + cutoff + depth cap ≈ +$0.0056/window in replay, about $1.6/day. BTC5m maker edge is zero. The profit search moves to edge inputs: queue-position fill-time fair value is being measured (sports tape: level-emptying fills −3.3 c vs +1.7 c), then reward-eligible markets.
- **Sports blocker (agent, final).** −$62.34 settled on 244 markets, almost all from imbalance-creating fills (OPEN −$42.63, EXTEND −$16.16). No tested rule survives volume-calibrated controls (RC+OS2 rejected). Report: `reports/pmus_sports_economic_blocker_20261205.md`.
- **Recorder cost check (19:45Z; scheduled follow-up 19:52Z with the pre-declared rule).** The deploy raised the raw tape budget from 12 to 20 GiB. Disk growth of about 0.92 GB/h is that budget filling: plateau about 40.9 GB around 03:30Z, under 45 GB. Conservative incremental cost about +$5.6/month. 0 errors. BTC tape retention drops from about 63 h to about 23 h. **No rollback.** Details: `reports/pmus_sports_recorder_rewards_20261205.md`. Earlier reading:
  - CPU avg 0.13 vCPU; memory avg 1.5 GB (3 h); disk 33.7 GB; 0 errors; about $23/month. Within limits, so no rollback.
  - Disk has grown about 0.9 GB/h since the 18:00Z add-on deploy, after being flat at about 32.15 GB for the previous 24 h. Raw tapes are swept at 12 GiB, so the growth is likely non-raw output.
  - Projected to reach 45 GB around 08:00Z; re-check scheduled for 23:30Z.

## 2026-12-05 20:00Z — BTC5m dynamic execution: capability audit + evaluation-only action evaluator (c1ec6a58c; default off, NOT deployed)

Report: `reports/l5_btc5m_dynamic_execution_audit_20261205.md`. Evidence: `reports/evidence/dynamic_execution_20261205/`.

- **Audit.** The payoff engine, lock-and-grow, guard, cutoff, pair caps and recovery all optimise the worst case or apply fixed thresholds. **Nothing ranked actions by expected value.**
- **Built `src/l5_action_value.py`, reusing the payoff engine's vertex method.** Every executable action is valued on EV = P(fill)·q·(edge + calibrated reward − fee), with the whole-position worst case over every fill state of the working orders. The actions are hold, maker buy at any rung on either side, taker buy within depth, and reduce (reported only).
  - Hard limits decide feasibility. The static rules are only labelled.
  - `L5_BTC5M_ACTION_EVAL=SHADOW` logs it per STEP. It never changes an order, which the tests pin.
- **Replay, 3,443 armed steps, 98 windows.**
  - Under the evidence-supported model (fair = mid, maker edge 0: the 0.6 c discount at the bid is paid back as adverse selection, +60 s markout −0.0 c), **no feasible action has positive EV at any step**. No rule is blocking money; the matched +$0.36 and residual −$0.33 are the two halves of zero edge.
  - Under hypothetical edges or rewards, the rules that would bind are the pair cap (×2.7 EV), the fixed clip (×1.8) and the lock-and-grow floor (×1.6).
- **Consequences.**
  - The dynamic layer needs real edge inputs: calibrated rewards and rebates, or a fair value better than the mid. The `p_up` model is worse than the mid.
  - At current caps, even a 2 c/share edge is about $7/day in BTC5m. $480/day needs edge plus more capital or concurrency, both owner decisions.
  - Next: feed sports and crypto reward and calibration inputs, then propose a default-off decision mode for markets with a positive input.
- **Guard validation** moves to release candidate `084fbd031`. Patch: `reports/evidence/economic_blocker_20261205/release_3e261e46e_to_084fbd031.patch`. `c1ec6a58c` is not part of that release.
- **Regression gate passed:** `pytest tests/ -k btc5m` on a clean checkout of `084fbd031` gives **2,619 passed, 0 failed** (6 min 9 s). An earlier run on the shared worktree showed 6 transient failures from uncommitted evaluator edits that were picked up mid-run; all 6 pass on `084fbd031`. The evaluator commit `c1ec6a58c` adds its module to the image list; its 146 related tests pass.

## 2026-12-05 19:30Z — BTC5m: 2-hour guard validation PREPARED (release candidate 084fbd031; NOT deployed, NOT armed); largest remaining blocker identified; guard defect fixed

Reports: `reports/l5_btc5m_guard_2h_validation_20261205.md` and `reports/l5_btc5m_economic_blocker_20261205.md`. Evidence: `reports/evidence/economic_blocker_20261205/`.

- **Validation design (owner direction).** It replaces the long alternating A/B; the frozen pre-registration is left unedited as a record.
  - 24 windows, guard on in every window (`..._NO_AVG_DOWN_TOL=0`, ARM unset), lock-and-grow on, existing limits.
  - The comparator is the existing 97 current-build live windows: actual, lock-only replay, and guard+lock replay.
  - Decisive: V1 fidelity (≤ 0.01 below-anchor extending contracts) and safety.
  - V2 measures whether freed room is re-spent:
    - REDIRECTED if matched or at/above-anchor accumulation exceeds the no-redirection replay by ≥ 2 SE;
    - prediction: NOT REDIRECTED.
  - Script: `guard_validation_eval.py`. A dry run on the unguarded A/B windows correctly fails V1 (1.91 contracts) and refuses V2.
- **Defect in `abbac799c`, fixed in `dc7173e1b`.**
  - A resting leg the guard cancelled stopped counting while its cancel was in flight, so a trimmed replacement could fill alongside it and extend.
  - The strengthened property test fails on `abbac799c` and passes on `dc7173e1b`.
  - **Do not deploy `abbac799c`.**
- **Largest remaining blocker under guard + lock** (97 windows, replay; settled +$0.036):
  - residual of never-completed legs −$0.327, of which 6 one-sided windows −$0.148;
  - pairs locked above $1 −$0.139, mostly recovery at pair 1.22;
  - late extensions (t ≥ 180 s) −$0.062.
- **The residual is not recoverable after it forms.**
  - The heavy side wins at least as often as its mid (z +0.7 to +2.0), so there is no exit edge.
  - Taker completion at any pair cap loses $0.01–0.23.
  - Only 1 of 26 unbalanced endings had a ≤ 0.96 completion after its last fill.
- **Change: default-off late-extension cutoff `65ad797a8`** (release candidate `084fbd031`, a rename that keeps the executor free of `_late`; do not deploy `65ad797a8`, it fails that pin) (`L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S`; completion-only from C s; 15 tests).
  - C = 180, chosen from a grid fixed in advance (150/180/210/240): **+$0.058 over the guard** on the current build (+$0.075 on all windows).
  - Matched −$0.034, residual +$0.092.
  - It beats 100% of price-matched random extra drops on CURRENT and ALL; FRESH (14 windows) 0%.
  - About +$0.0006/window: not material by itself.
- **Material improvement needs** frequency, then size, both with separate authorization. Guard + cutoff ≈ +$0.001/window settled in replay. The recovery premium is an owner decision; recovery is unchanged.
- Regression: `pytest tests/ -k btc5m` on a clean checkout of `084fbd031` — see the 20:00Z entry.

## 2026-12-05 18:35Z — Sports: BTC last-fill guard does NOT transfer; event-driven whole-floor option built (default off, NOT deployed)

Report: `reports/pmus_sports_guard_transfer_20261205.md`. Evidence: `reports/evidence/sports_guard_transfer_20261205/`.

- **Guard transfer: rejected for sports.**
  - Replay, 218 markets, BTC subset-replay method: the guard beats **0%** of equal-volume and price-matched controls on R1, RC and R1+KP, in both halves.
  - Applied inside the controller: RC −$33.43. It removes the residual by turning matched pairs negative.
  - Live fills: only 90 of 244 markets have a known outcome, and the sample is loss-selected; the guard beats 0% of equal-volume controls.
  - "Below our last fill" does not separate value in sports. The worst live category is the first fill on a side (−19.1 c/contract).
- **Reward-adjusted** (calibrated model and actual payments only): every policy stays negative. Actual payments are $25.10 lifetime, $0 since 26 Nov.
- **Event-driven whole-position protection.**
  - The deployed sports lane (`pmus-spring-l5-probe`, `09425965d`) does **not** contain `_payoff_whole_guard`. It lives only on the research line.
  - Candidate `d808fc4be` (worktree branch `sports-payoff-whole-on-fill`, base `09425965d`, not pushed): ports the module unchanged and adds `PMUS_L5_PAYOFF_WHOLE_ON_FILL` (default 0). A booked fill marks the market as due, and the existing guard runs in the same thread; there is no new polling, thread or read. It can only cancel, and it fails closed.
  - Tests: 14 new. Regression 3,362 → 3,433 serial, 0 failures. Two existing tests fail under xdist only, are unrelated, and pass alone.
  - Replay: at-risk steps 32 → 6. **Settled effect $0.00.** It is tail protection only.

## 2026-12-05 18:15Z — BTC5m last-fill guard release candidate abbac799c (NOT deployed, NOT armed); A/B PRE-REGISTERED; sports recorder expansion DEPLOYED (read-only)

- **BTC candidate.** `abbac799c` = `3e261e46e` + 3 commits (local branch `l5-btc5m-no-avg-down`). The patch is in `reports/evidence/residual_paths_20261205/`; the package is `reports/l5_btc5m_no_avg_down_release_package_20261205.md`.
  - Verification found and fixed two gaps:
    - an order cancelled this step was left out of the budget, so the order and its replacement could together extend;
    - resting recovery orders could have been cancelled by the guard. Recovery is now exempt and counted.
  - Added:
    - a held side with no anchor is completion-only (fail closed);
    - a missing anchor is reconstructed as the highest fill price;
    - per-window arms (`..._NO_AVG_DOWN_ARM=ALTERNATE`, odd = guard on).
  - 37 guard tests, including a 3,000-case collective-bound property test, the recovery end-to-end test, and the partial-fill and restart tests. Regression (`-k btc5m`): 2567/2567 base, **2604/2604** candidate, 0 failures.
- **Pre-registration (frozen before any data).** `reports/l5_btc5m_no_avg_down_preregistration_20261205.md`, **SHA-256 `fdb561ebb248b5a01dc1031a3ea2ba5bd9708f276ab9f9ef668394b8107f10c3`**.
  - Settings: tol 0; lock-and-grow on in both arms; the guard is the only difference.
  - Decisive at small N: fidelity (0 below-anchor extending contracts in G windows) and safety.
  - The primary measure, settled G − C per window, needs about 1,100–1,500 windows per arm for 80% power. A bounded campaign cannot show it.
  - Harm stop: cumulative G − C < −$0.30.
  - Evaluator: `navd_ab_eval.py` (frozen).
- **$0.140 against about $0.24.** The pooled +$0.237 is the guard alone against actual fills over 130 windows. Taking out EARLY (−$0.048) and the overlap with lock-and-grow (−$0.049) leaves +$0.140, the increment over lock-and-grow on the current build that the A/B tests.
- **Retention research (replay only, not in the A/B).**
  - Exempting locked windows: no-op.
  - Anchor expiry at 15/30/60 s: not monotone. The 30 s variant keeps +$0.08 matched profit but gives back −$0.076 of residual protection and fails the price-matched control on A/B.
  - None adopted.
- **Sports recorder** (owner-approved option b, read-only recorder only).
  - `pmus-ws-evidence-recorder` fast-forwarded to `0c1b0e44e`, deployment `76f8b360`, SUCCESS at 18:00Z, with add-on leagues set, cap 64, raw budget 20 GiB.
  - Only the recorder redeployed; checked across 51 service configs.
  - Live: 38 markets (2 BTC15m + 36 reward-eligible tennis and table-tennis markets), 0 error frames.
  - Cost and disk check at 19:40Z, with a rollback rule fixed in advance.
  - Report: `reports/pmus_sports_recorder_rewards_20261205.md`.

## 2026-12-05 18:30Z — BTC5m residual paths: no-averaging-down guard (candidate 0038471420, default off, NOT deployed); sports recorder add-on prepared (NOT applied)

BTC report: `reports/l5_btc5m_residual_paths_20261205.md`; evidence: `reports/evidence/residual_paths_20261205/`. Sports report: `reports/pmus_sports_recorder_rewards_20261205.md`; evidence: `reports/evidence/sports_recorder_addon_20261205/`.

- **BTC cause.** On 131 live windows, residual loss (−$0.88 FIFO, 152% of matched +$0.58) comes from TRAJECTORY_ADD (68%) and the opening ladder (27%). Recovery and completion contribute ~0, and stale resting orders 1–2 fills. Extending buys placed **below our last same-side fill** are worth −3.5 c/contract (−$0.40), negative in all four splits. Buys at or above it: +$0.019; first buys: +$0.055.
- **Candidate.** `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL=0`: below the anchor a side may only complete (up to its deficit), never extend. It is on local branch `l5-btc5m-no-avg-down` (base 3e261e46e). The patch is in the evidence folder. 22 new tests. Regression (`-k btc5m`): 2567/2567 on base, 2589/2589 on the candidate (+22 new), 0 failures.
- **Replay, on top of R2 lock-and-grow, current build.** +$0.140 vs +$0.061 for a price-bucket-matched random control. It beats 100% of controls in OOS, FRESH and A/B (EARLY 77%). Matched $0.58→$0.36, residual −$0.88→−$0.41. Win-win endings 47→83, unbalanced 94→40. It is subset replay discovered in-sample; mean effects t≈1.1–1.7 vs 0. Not realized.
- **Sports.** Recorder add-on (`PMUS_WS_ADDON_LEAGUES`, off by default; reward-eligible tennis and table-tennis markets, cap 64) is tested on the deployed commit 5acdc18e0: 101 vs 83 passed. **Not applied:** it cuts BTC tape retention from ~63 h to ~14–26 h, costs ~+$10–40/month, and deploys by pushing a branch this session may not push to. Rewards: $25.10 paid lifetime, none since 26 Nov. Every sports policy is negative on reward-adjusted settled replay.
- Nothing deployed, armed or changed on Railway. No live campaign proposed.

## 2026-12-05 17:15Z — BTC5m lock-and-grow A/B CLOSED (REALIZED −$0.1105, cash-confirmed); lane DISARMED

Report: `reports/l5_btc5m_lockgrow_ab_campaign_close_20261205.md`. Evidence: `reports/evidence/lockgrow_20261205/`.

- **Close.** At 17:00:08Z the envelope expired and the lane disarmed itself. The close set was applied (pause, shadow, experimental and recovery settings cleared). Deployment `3dee78d2` (SHA 3e261e46e) booted at 17:11Z: disarmed, 1655z settled by GET-only recovery, 0 open orders, 0 unresolved.
- **Cash.** −$0.1105 in cash, lifetime, UTC-day and the 24-window settled sum, all equal. Equity-baseline room is now $0.4571.
- **Safety.** O6 acceptance (frozen checker): 0 violations in 295 locked intervals, PASS. O1–O5: 0 violations. No blocks, no stop strings. Completion takers were at most $0.0105 notional each. Late favourite never acted.
- **By arm.** A (control) −$0.0421; B (lock-and-grow) −$0.0684. B had 0 give-back after locking, against A's $0.0483, but reached a lock in only 2/12 windows against A's 5/12. The difference between the arms is noise (SE about $0.064) and is confounded by recovery-leg outcomes: A −$0.127, B +$0.059.
- **Finding.** The heavy side lost in 13/13 unbalanced windows, against about 4.1 wins expected at its fill prices (P ≈ 0.5%). This is adverse selection on the residual. Matched pairs earned +$0.129; the residual lost −$0.239. This goes to replay/shadow, not to a new live campaign.
- **Authorization.** The re-sent authorization at about 17:12Z was NOT acted on: the window had passed, and the message forbids re-arming.

## 2026-12-05 — R2 lock-preserve candidate verified (de35c9809; NOT deployed, NOT armed)

Package: `reports/l5_btc5m_r2_lock_preserve_package_20261205.md`; evidence: `reports/evidence/r2_20261205/`. The bundle holds the exact SHA.

- **Candidate:** 7468d1866 + `LOCK_PRESERVE` (default off) + two observability-only log fields (`sizing.unified_lock`, `cancel_fills`). R2 = R1's set + `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES` only. Checked by the builder: one key added, no other value changed, SELF_CLOSING.
- **Regression:** 3213/3213 on base; 3234/3234 on the candidate.
- **Golden OFF parity:** 1392/1392 step reports and 526/526 orders identical.
- **Executor property test (synthetic; random full and partial fills, cancel races, restarts):** preserve gives 0 certified lock breaches in 2136 locked steps, and 40/40 locks are held to the window's end. The live rule, as control, gives 346 breaches.
- **O6 checker (`scripts/l5_btc5m_eval/o6_check.py`, 10 tests):** on R1 it finds 0 violations against the live rule's floor across 302 locked intervals, and 79 against the preserve floor (the fills R2 removes). Cancel races, pending cancels, pre-lock fills and unmanaged orders are reported as leakage, never as O6.
- **Pre-arm check:** `L5_LATE_FAVORITE` must not be `YES`, because that path is outside the lock protection. It never acted in R1.
- **The lane deploys from `release/l5-btc5m-recovery-rc5`.**
- **Profit-funded accumulation (replay, not in R2):** no surplus rule beats strict preserve. Locks are smaller than one leg: first lock median $0.0028 vs $0.0171 per leg.

## 2026-12-05 14:00Z — BTC5m lock-and-grow 3e261e46e DEPLOYED DISARMED on l5-btc5m-live (not armed)

- **Push.** Fast-forward to `release/l5-btc5m-recovery-rc5` at 13:54Z. The push did not auto-deploy.
- **Deployment.** Owner-authorized via a branch re-attach: deployment `9e5fce69`, SUCCESS 13:57Z, commit 3e261e46e. Rollback target is `a74d9a66`.
- **Verified state.**
  - Order submission is off: the lane cannot submit and reports ENVELOPE_EXPIRED.
  - Lock-and-grow is inactive.
  - 0 open orders, 0 unresolved settlements, account reconciled, watchdog OK.
  - No other service was redeployed.
- **Proposed A/B.** 15:00–17:00Z, 24 windows, R1 limits, M=$0.01, `L5_LATE_FAVORITE=OFF`. Every money-capable document expires at 17:00Z. Binding loss room is the equity-baseline room of $0.5676.
- **Awaiting owner approval to arm.** See `reports/l5_btc5m_lockgrow_deploy_and_ab_authorization_20261205.md`.

## 2026-12-05 — BTC5m lock-and-grow release prep (3e261e46e): push HELD, needs separate authorization

- **Push held.** Pushing to `release/l5-btc5m-recovery-rc5` auto-deploys `l5-btc5m-live`. It would come up disarmed, but it is still a production deployment of the money-capable lane, so the push was not made. The fast-forward from 7468d1866 is verified.
- **Recovery cannot bypass the floor.** New recovery needs mark ≤ −0.01, and mark ≥ w ≥ 0 when locked. `_lock_protect` runs before recovery. Candidate tests: 5 passed (with a negative control).
- **Executor property test on 3e261e46e:** 0 certified breaches. Every arm-B window that reached M ended ≥ M.
- **Late favourite pinned off.** It is the only path not floor-checked, so the A/B set pins `L5_LATE_FAVORITE=OFF`.
- **Authority ends at campaign end.** All money-capable documents in the A/B set expire at NOT_AFTER; `self_closing` passes with grace 0.
- **Acceptance check.** `o6_check.py --floor lockgrow` is the pre-registered acceptance. On R1, run under the live rule, it reports 8 violations in 6 arm-B windows.
- **Metrics (REPLAY, 107 windows):** guarantee given back after M is $1.050 live vs $0 under lock-and-grow. Windows that reached M and still lost: 7 → 0. Capital $22.00 vs $19.84. Settled −$0.190 vs −$0.172, which is noise. See `reports/l5_btc5m_lock_and_grow_ab_package_20261205.md`.

## 2026-12-05 — BTC5m lock-and-grow A/B package prepared (candidate 3e261e46e; NOT deployed, NOT armed)

Package: `reports/l5_btc5m_lock_and_grow_ab_package_20261205.md`; evidence: `reports/evidence/lockgrow_20261205/`.

- **Give-back (93 windows):** first-lock guarantee sum $0.213, peak $0.693, end $0.345. Gross decreases: dip allowance $1.277 (85%), subsequent orders $0.181 (12%), outstanding orders $0.051 (3%).
- **Strict lock-preserve:** prevents $0.102 of give-back but forgoes $0.230 of profitable growth.
- **Lock-and-grow (frozen M = $0.01):** once the guarantee reaches M, the trajectory floor is the guarantee itself. Below M, the live $0.02 dip applies. Growth continues from slack (the lower-payoff side), and asymmetric inventory is kept.
  - 107-window replay: settled +$0.018, losing windows 59 → 52, end guarantee 0.459 → 0.530, non-negative in every split. Counterfactual, not P&L.
- **Partial fills:** `_lock_protect` checks all 2^n fill vertices of resting orders plus pending cancels; a 40-seed property test includes interior draws. Above 8 resting orders it fails closed.
- **A/B:** 24 windows; odd 5-minute index = B. R1 limits are unchanged. Pre-registered acceptance: arm B violations == 0. Frozen evaluator `ab_lockgrow_eval.py` (sha256 102c5c9c…1bfb3e).
- **Close:** `self_closing()` blocks any campaign set whose authorizing documents could outlive `NOT_AFTER` + 15 min. The lane self-disarms without a Claude session.
- **Needs explicit authorization:** push 3e261e46e to the lane source branch, deploy disarmed, then arm.

## 2026-12-05 — BTC5m win-win "finish" review: 4 objectives on 107 windows incl. 14 fresh R1 windows (RESEARCH; nothing deployed)

Report: `reports/l5_btc5m_finish_winwin_20261205.md`; evidence: `reports/evidence/finish_20261205/`.

- **Win-win is reached:** 88/106 windows with fills, 66/74 in the current build.
- **It is not kept:** 49 locked windows settled negative. In R1, 13 of 22 locks were lost.
- **Cause of lost locks:** 257/309 lock-lowering fills ($1.72 of $1.98 gross) are `TRAJECTORY_ADD` orders placed while locked under the $0.02 `trajectory_floor` dip. Stale orders, cancel races and late fills are only 2.6%.
- **Post-lock accumulation has EV ≈ 0:** results equal the placebo, at 2.4× capital.
- **Residual is the losing side:** matched +$1.013 vs residual −$1.203. Residual wins 0.66 of 1.86 cost-implied contracts (z −3.2), while the mid at 240 s is calibrated, so this is drift, not mispricing.
- **Never-locked windows had no executable fix:** current build 8/74, −$0.188. No executable completion ≤ 0.96 ever appeared, and opening width does not help.
- **Rejected again, including FRESH data:** late-lock T=60, zero-floor, extension filters, fair-value inputs, extra taker completion, opening width.
- **Candidate R2 (needs authorization):** the R1 set plus the existing default-off `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES` (6743a6acf).
  - R1 replay: −$0.054 → +$0.024; losing windows 15 → 2; capital $4.75 → $1.96.
  - New hard stop O6: any floor-lowering fill from an order placed while locked.
  - Still unfinished: profitable post-lock accumulation (objective 2).

## 2026-12-05 — R1 BTC5m maker-recovery campaign CLOSED (REALIZED, cash-confirmed) + unified evaluation (research)

- **R1, 24 windows 0230z–0425z on 7468d1866:**
  - **Realized −$0.0536.** Cash and lifetime each moved −0.0536, equal to the sum of the lane settlements; 24/24 windows reconciled.
  - 0 O1–O5 violations; 0 blocked events.
  - Recovery: 10 maker orders, 8 filled. Filled legs settled +$0.080. All won on a falling-BTC session; they are EV ≈ 0 at mid, so this is directional variance, not edge.
  - 9/24 windows ended win-win.
  - The lane self-disarmed at 04:30:00Z (`CAMPAIGN_ENDED`). The operator close set was applied at 12:35Z because of a session worker restart. The lane could not submit in the gap, and the watchdog showed 0 open orders.
  - Redeploy a74d9a66 is disarmed (`ENVELOPE_EXPIRED`, `can_submit:false`).
  - Report: `reports/l5_btc5m_r1_recovery_campaign_close_20261205.md`.
- **Unified evaluation, 93 live windows** (`reports/l5_btc5m_unified_evaluation_20261205.md`):
  - matched pairs +$0.79, residual −$1.03, fees 0, rewards 0;
  - the largest loss category is an existing win-win destroyed by `TRAJECTORY_ADD` dips;
  - preserving the lock halves losses and capital, but only by trading less (no mean improvement, t = 0.66);
  - fair value, jump, stale-quote and toxicity-proxy rules are rejected or have insufficient data;
  - lane `p_up` loses to the PMUS mid at every horizon;
  - a default-off lock-preserve patch is prepared (`reports/evidence/btc5m_lock_preserve.patch`), not deployed.
- **Next steps need owner authorization:** a bounded A/B on lock-preserve with the WS evidence recorder pinned to BTC5m, or moving validation to reward-eligible markets.

## 2026-12-04 — BTC5m recovery capability (opt-in, default OFF) + reconciliation release (NOTHING deployed, armed or activated)

**Frozen hypothesis.**
- Commit `270240fca`, `reports/l5_btc5m_recovery_preregistration_20261204.md`.
- Trigger: mark ≤ −0.01, t < 270 s, one whole-position max-min buy.
- Decision rule: ≥ 53 triggered windows, Σ > 0, P < 0.05, no window > 35% of the gain, positive in both halves.
- Nothing is tuned against outcomes.

**Measurement.** Only through normal campaign STEP/SESSION_REPORT logs; no shadow service and no extra venue polling.
- Run the evaluator from a detached worktree of the freeze:
  ```
  git worktree add --detach <dir> 270240fca
  python3 <dir>/scripts/l5_btc5m_recovery_prereg_eval.py <logs> --date <D> --windows <HHMM-HHMM> [--settled metrics.json]
  ```
- Only windows starting after the freeze are eligible.
- Results are descriptive until 53 windows have triggered.

**Recovery capability.**
- Branch `claude/l5-btc5m-recovery-optin-1796419471` @ `a3a0eea51`, based on `e085b4347`. Report: `reports/l5_btc5m_recovery_capability_20261204.md` on that branch.
- What it does:
  - side = the lower settlement outcome;
  - quantity = dynamic max-min over every fill state of every order that can still fill (resting, cancel-pending, uncertain);
  - maker first (`EV_ACCRETIVE`), then at most one bounded taker (`LOSS_REDUCTION`, cost-ratio guard);
  - one episode per window, every existing cap preserved.
- Switches: `L5_BTC5M_STRADDLE_RECOVERY_MODE`, `L5_BTC5M_RECOVERY_TAKER`, `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT`. All are default OFF.
- **The 0.96 pair rule binds recovery unless the exemption is set.** Setting it is a relaxation of that rule and needs authorization.
- OFF is byte-identical to base on 24 randomized production-profile windows.
- Tests: 33 new; full suite 24417 vs 24384 passed, with the same 41 pre-existing failure IDs.

**Reconciliation release** (independent of recovery): `reports/l5_reconciliation_release_package_20261204.md`.
- **(A) Account service** `claude/l5-acct-held-feed-settle-1796410324` @ `a9bd0f14c`, based on deployed `d696a02b6`.
  - Covers 18 of the day's 19 unresolved-basis rows (20 blocked windows), including all 10 named blocks.
  - 1405z is correctly refused: the feed price ≠ the venue price.
  - Every booked figure equals the venue's restatement.
  - Full suite: same 51 failure IDs as base, +69 passes.
- **(B) Lane** `claude/l5-btc5m-own-ledger-pending-1796420260` @ `ae03e3c5c`, based on deployed `1f46df986`.
  - The five one-step `OWN_LEDGER_MISSING_SETTLED_MARKETS` refusals were a settlement race: the market was pending in the lane's own durable ledger.
  - Such markets are now reported, not refused. A lost ledger still refuses.
  - Tests: 7 new; 2283 pass across all BTC5m and account suites; full suite 24386 vs 24379 passed, with the same 41 pre-existing failure IDs.

## 2026-12-04 — BTC5m escape hatch for deteriorating positions (COUNTERFACTUAL; nothing deployed)

- Report: `reports/l5_btc5m_escape_hatch_20261204.md`. Scripts: `scripts/l5_btc5m_escape_hatch.py`, `scripts/l5_btc5m_close_audit/escape_hatch_significance.py`.
- Scope: 1,376 decision points across 46 reproducible windows.
- Alternatives tested: hold, favourite buy, average down, whole-position-improving buy (D), and reduce (E). E ≡ D exactly: a sell at b equals a buy of the other side at 1−b, and the venue nets.
- Rejected on this evidence: fixed-size favourite accumulation (−0.048 per decision when the favourite reverses, which it does at 25% of points), averaging down (worst everywhere), exit-and-stop (winners −0.15 to −0.21), a capital reserve, and a smaller entry.
  - The capital reserve fails because loss room left at deterioration is 0.155–0.186.
  - The entry clip is 22% of the loss cap, and each runaway loss is exactly its first fill.
- The `0.96 − held avg` pair cap blocks 1,008 of 1,122 executable whole-position-improving buys.
- The dynamic loss-limiting hedge (D ≡ E) as an add-on at mark ≤ −0.01:
  - flattens each runaway at −0.012 to −0.027, against the actual −0.025 to −0.047;
  - settled +0.050 / +0.072 by campaign, winners −0.011, worst-case +0.252;
  - expected value at mid −0.028, P(luck) = 0.12; across six triggers P = 0.07–0.30.
  - **Not evidence-supported on expectancy.** It would also relax the 0.96 pair rule, which needs authorization.
- Pre-registered for evaluation on the next campaign's logs: about 130 windows are needed.
- No controller change.

## 2026-12-04 — BTC5m dynamic sizing audit + winners vs losers (COUNTERFACTUAL; nothing deployed)

- Reports: `reports/l5_btc5m_dynamic_sizing_audit_20261204.md`, `reports/l5_btc5m_winners_losers_20261204.md`. Scripts: `scripts/l5_btc5m_sizing_audit.py`, `scripts/l5_btc5m_winners_losers.py`, `scripts/l5_btc5m_close_audit/breaks_and_hedge.py`.
- 48 windows: 22 winners (+0.4045) and 26 losers (−0.4108).
- Loser classes:
  - A, single-leg runaway: 5 windows, −0.196.
  - B, lock spent by the trajectory dip and never re-locked: 19 windows, −0.197. 17 of these also had a taker re-lock executable.
  - D, interruption: 2 windows, −0.018.
- No pre-entry feature separates winners from losers (AUC 0.45–0.66). The entry-size rule search equals its permutation null (P = 0.68).
- Uniform smaller entries help 1505z and hurt 1800z, so the current clip is kept.
- Lock breaks are equal in winners and losers (63 each). Re-lock rates: winners 94%, losers 67%. Disabling the dip is a wash: winners −0.25, losers +0.26.
- Breaks at t ≥ 180 s re-lock 53% of the time, against 84% earlier. A T=180 dip cutoff is a pre-registration candidate only; 1800z disagrees on 17 events.
- The fill-time heavy-trend signal (AUC 0.74) does not survive measurement at placement time.
- The stop-hedge costs −0.022 at mid. Its 9/9 outcome reflects the general entry adverse selection: the first-fill side won 17 of 43 against 21.6 implied.
- Caps never bind. Size is set by the $0.05 clip and the $0.02 dip.
- Implemented: observability only. `trajectory_why` is on `claude/l5-btc5m-sizing-audit-1796416025`. No sizing or behaviour change is evidence-supported.

## 2026-12-04 — BTC5m live campaigns 1505z and 1800z (REALIZED, cash-confirmed)

- 1505z–1700z: **+$0.0312**; 1800z–1955z: **−$0.0375**. Cash delta equals the settled sum in both, $0 unexplained, $0 fees, no rewards or rebates.
- 48 windows: mean −$0.00013 per window, 95% CI [−0.0064, +0.0061]. **No positive expectancy demonstrated; do not scale.**
- Matched-pair profit is about +$0.27 per 24 windows in both campaigns; residuals give it back.
- The residual originates at the OPEN fill (adverse selection). No completion, lock or light-side rule improved both campaigns ex ante.
- Remaining `UNRESOLVED_COST_BASIS` blocks are a stale-snapshot / expiry timing defect, fixed on `claude/l5-acct-held-feed-settle-1796410324` (not deployed).
- Details: `reports/l5_btc5m_campaign_close_20261204_1800z.md` and `reports/l5_acct_cost_basis_block_rootcause_20261204.md`.

## Current Live Transfer / Handoff (2026-09-02, for fresh sessions)

Exact state to re-establish from GitHub alone. Labels are strict:
HISTORICAL (source data), SHADOW/MODELED (never realized), LIVE
submitted/filled/settled, REALIZED (authoritative settlement + cashflow).

* **Probe branch**: `feature/gemini-l5-dynamic-q1-v1policy`, current head
  `f62697224278447233846f28eebda4d9a9fff3b4` (prior verified base
  `dda0c040761ac0665cbd19da3e6ad4d34a534e60`). Frozen v1 model
  `a846e6bc96fc8079` (Mar 27+ regime; ex-ante gate PASSED 2026-09-01,
  clustered log-prob CI [+0.021, +0.099]).
* **LIVE probes to date** (q=1, BTC-5m, operator-run in Docker from
  `dda0c040`):
  - #1: order accepted, no fill, $0. Account flat after.
  - #2: NO filled @0.50 (submitted→filled authoritative), v1 said EXTEND,
    q=1 cap → one-sided hold; YES settled (authoritative settlement);
    **REALIZED −$0.51**. Account flat after.
  - #3: order accepted, no fill, $0. Account flat after.
  - **Cumulative realized live trading: −$0.51.** Nothing else is
    realized; every other economic figure in this repo is HISTORICAL or
    MODELED.
* **Bounded-extension HISTORICAL result** (`extension_study.py`,
  `l5-canonical@496b62ab`): after "one-sided + next relation EXTEND",
  L5 later complements 74.8% of the time (median 60 s) — but with median
  interim imbalance ~$72 (p90 $281), far above any q=1 budget; modeled
  q=1 counterfactuals: hold P(loss) 44.2%, forced completion 33.7%.
* **Simplified next configuration at `f6269722`** (implemented, tested,
  DISARMED): BTC-5m only, q=1, one campaign/session,
  `FORCED_COMPLETION_RISK_OVERLAY` (`GEMINI_L5_FORCED_COMPLETION=1`):
  180 s first-leg maker rest, then immediately after the first
  authoritative fill post the fee-safe opposite-side complement
  preserving ≥1¢ completed-pair edge computed from the ACTUAL execution
  price, kept working maker-only until the TTE stop; no same-side
  extension exists; frozen-v1 decisions are still recomputed and logged
  every re-evaluation (`v1_pure_decision`) but never suppress the
  complement — an explicit transfer/risk overlay, NOT validated L5
  behavior. All shell safety semantics inherited (durable exact IDs,
  exec-price accounting, exact-inactive proof, residual fail-closed,
  `settlement_required`, `realized_pnl=None` until settlement).
  **692 tests pass** on the probe branch.
* **Arming**: operator-side only (dual-key envs + Docker on the
  credentialed host). **Nothing is currently armed**; this research
  environment holds no exchange credentials by design.

### Always-on architecture (added 2026-09-02, probe branch @ post-d0f19dd8)

The one-off probes are superseded by a durable supervisor on
`feature/gemini-l5-dynamic-q1-v1policy`:

* `src/gemini_l5_transfer_supervisor.py` — continuous loop, **SHADOW
  (mutation-free, public-data) by default**, `mode` stamped on every emit
  and ledger row. Shadow follows the exact live decision path (selector →
  v1 flat gate → TRANSFER_INITIALIZER → 180 s rest → forced complement at
  the fee-safe bound) with THEORETICAL fills detected from the public
  trade tape. LIVE mode delegates single campaigns to the proven dynamic
  owner (operator dual-key arming unchanged; the supervisor never arms).
  Hard bounds: BTC-05M, q=1, one campaign at a time, residual cap 1,
  campaigns/day cap (default 6), **daily realized-loss stop $1**
  (authoritative settlement only), persistent HALT on any
  unresolved/ambiguous settlement, owner exception, or loss stop —
  survives restarts, operator-cleared only. Durable state root:
  state.json / campaigns.jsonl / heartbeat.json / daily summaries.
  One-command report: `... gemini_l5_transfer_supervisor status`.
* `src/gemini_l5_settlement_audit.py` — settlement authority
  (`positions/settled` rows only), now with **local exact-identity
  filtering** (`contractMetadata.eventTicker` precedence) after the
  live-observed bug where the endpoint returned mixed events; ambiguous
  rows fail closed as `AMBIGUOUS_SETTLEMENT_IDENTITY`.
  `available_usd` / `positions=[]` are never settlement proof.
* Service staging (NOT deployed): `deploy/l5_supervisor/Dockerfile` +
  `l5-supervisor.service` (systemd template; arming envs deliberately
  absent).

**Probe #4 (`v1probe-20260902-04`, BTC05M2609021210) current state**:
LIVE submitted → filled 1 YES + 1 NO (`MATCHED_V1_COMPLETION`, maker
turnover 0.97, logged fees 0.02, residual 0) → **settlement NOT yet
source-confirmed**: the +$0.03 balance move and `positions=[]` are NOT
proof; realization awaits exact-identity `positions/settled` rows via the
corrected auditor. Cumulative REALIZED live trading remains **−$0.51**
(probe #2) until then.

## Consolidation lineage (Phase 1 audit result)

| Source branch | What was taken | Where it lives now |
|---|---|---|
| this lineage (`claude/polymarket-l5-historical-analysis-2ih9ui`) | full-history windowed backfill (706k-row offset-cap workaround), cashflow ledger + positions reconciliation, bands/eras/evolution studies | `src/polymarket_l5/{backfill,ledger,bands,eras,evolution}.py` |
| `analysis/polymarket-l5-disciplined-clone` | no-hindsight fill-path replay v2 + P&L reconciliation + tests | `disciplined_clone{,_v2}.py`, `reconcile_disciplined_clone.py` |
| `feature/l5-market-redeem-audit` | proof-gated per-market redemption reconciler | `redeem_audit.py` |
| `feature/l5-realtime-shadow-mirror` | realtime read-only collector + tests | `realtime_mirror_base.py` (base), `realtime_mirror.py` (canonical wrapper) |
| `feature/l5-polymarket-replay-v1` | account-level lifecycle/rebate-timing collector | `lifecycle.py` |
| `feature/l5-polymarket-replay-main-v1`, `src/l5/` screenshot lineage | superseded (data path obsoleted by API backfill); left untouched on their branches | — |
| Gemini L5 branches | audited for inventory/risk/deadman patterns only; none reproduced the strategy (confirmed by our C-series and L-series shadows) | — |

Nothing was deleted or overwritten on any old branch.

## Pipeline commands

```
python3 -m src.polymarket_l5.backfill --positions   # network: full-history harvest
python3 -m src.polymarket_l5.cli build              # offline: raw -> CSVs
python3 -m src.polymarket_l5.canonical_sequence     # offline: canonical per-trade dataset
python3 -m src.polymarket_l5.ledger                 # offline: cashflow ledger + reconciliation
python3 -m src.polymarket_l5.behavior               # offline: 12-question behavioral report
python3 -m src.polymarket_l5.reconcile_disciplined_clone   # offline: no-hindsight replay recon
python3 -m src.polymarket_l5.action_model           # offline: state->next-action model
python3 -m src.polymarket_l5.early_era              # offline: Mar->May cohorts, eras, refinement
python3 -m src.polymarket_l5.microstructure         # offline: UI-grounded fill-level tests
python3 -m src.polymarket_l5.venue_control          # network: Mar 27 venue-liquidity control
python3 -m src.polymarket_l5.ops collect|shadow|regression|status   # 24/7 ops layer
python3 -m src.polymarket_l5.realtime_mirror --minutes 30  # network: READ-ONLY live mirror
python3 -m src.polymarket_l5.realtime_mirror --compare <stream.jsonl>
python3 -m pytest tests/test_l5_canonical.py tests/test_polymarket_l5_disciplined_clone.py tests/test_l5_realtime_mirror.py
```

Canonical dataset: `analysis/l5/l5_canonical_sequence.csv.gz` (schema v1,
per-fill: window, asset, 5m/15m, ts, seconds-to-settlement, Up/Down, price,
qty, maker/taker-where-determinable, cumulative inventories, matched qty,
pair cost, signed residual, settlement outcome, provenance). Deterministic:
same inputs → identical `content_sha256_16` (tested).

## Coverage — read this before citing any number

Two datasets with DIFFERENT coverage:

* **Ledger** (`l5_ledger.json`): FULL history, 2026-03-19 → 2026-09-01,
  742,964 trades / 16,501 windows / $7.42M turnover, reconciled per-market
  against Polymarket's own closed-position rows (median abs diff $0.49,
  74.8% within $1).
* **Canonical sequence / behavior report**: the 2,216 windows where
  full-payload activity rows exist (Mar 19–Apr 25 + Aug 28–Sep 1). The
  middle months live only in the slim gap cache (fields sufficient for
  cashflow, not for per-fill sequencing). Extending the sequence to the
  middle is a listed unknown, not a silent hole.

## Established facts (source-accounted cashflows)

* Grand total: **+$81,895** = net trading **+$13,686** + incentives
  **+$68,208** (maker rebates $33.9k, rewards $27.0k, taker rebates $7.3k).
  Trading edge per dollar: **0.184¢/$, 95% CI [−0.08, +0.55]** —
  indistinguishable from zero. The business is paid liquidity provision.
* Decomposition: pair-locked **+$155,076** vs directional residual
  **−$141,390**; sells over the whole history total **$2.18** (he never
  unwinds — exits are settlement redemptions only, 15,243 REDEEM rows).
* No SPLIT/MERGE/CONVERSION anywhere in his history.
* **Maker-dominant**: within takerOnly-feed coverage, 55,647 maker vs
  11,068 taker fills (83/17); 5,269 fills outside coverage are "unknown",
  never assumed maker.
* Price-band study: no band except >90¢ has positive directional edge; the
  ≤2¢ tail wins exactly as often as its price implies (fair, not clever);
  78–89% of every band's shares end up matched into pairs.

## Behavioral reconstruction (canonical-sequence windows; see l5_behavior.json)

1. **Both sides bought: 72.7% of windows** (96% on BTC-15m, ~42% on ETH).
2. **Pair cost**: median 0.970, p10 0.781, p90 1.244 — **38.8% of pairs
   cost >$1** (deliberate guaranteed-loss pairs; the subsidy pays for them).
3. **Residual**: 99% of windows end unbalanced (median 56 shares); the
   residual lands on the winning side 49.9% of the time — a coin flip,
   directly confirming no directional skill; 39% of residual windows he is
   still trading inside the final 60s.
4. **Imbalance evolution**: spend imbalance share starts ~0.71 (first
   fills are one-sided by construction) and declines monotonically to
   ~0.28 by window end — he pairs down continuously, never fully.
5. **Size vs price**: median fill size RISES with price (9–15 sh below
   50¢ → 20–25 sh at 80–100¢) plus a bump at ≤10¢ — sizing follows
   confidence/favorites, with a cheap-completion tail.
6. **After price crosses 55–80%**: next fill is the SAME side ~60% of the
   time at every threshold — mild momentum-following, not fading.
7. **After a sharp move (≥10¢)**: chase winner 30%, average down 31%,
   cheap complement 22%, recovering complement 17% — he does BOTH sides of
   the ChatGPT hypothesis, near-uniformly; no single dominant reflex.
8. **Seconds-to-expiry regime change is the sharpest pattern found**:
   taker share rises 2.8% (>10min) → 27% (2–5min) → 48% (<30s). He rests
   maker early and pays taker to adjust late.
9. **Max inventory imbalance**: median $54 per window, p90 $458, p99
   $1,289, absolute max **$2,370** — the residual cap he tolerates.
10. Maker/taker: 83/17 (fact above).
11. P&L attribution: facts above (pairs +$155k / residual −$141k /
    rebates+rewards +$68.2k).
12. **BTC vs ETH is structural**: BTC-15m is his flagship (96% both-sides,
    $358 median max imbalance); ETH windows complete both sides <45% —
    ETH behavior is closer to one-sided flow capture.

## Inference (plausible, NOT established)

* WHY he tolerates >-$1 pairs and 50/50 residuals: consistent with reward
  farming (two-sided uptime), but intent is unobservable.
* Queue position, resting quote shapes, and cancel behavior: invisible in
  public prints; the "ladder" is inferred from fill distributions.
* Whether the incentive stream will persist at ~1.4¢/$ (venue-controlled).

## Realtime mirror (Phase 2E/F) — validated live

3-minute validation run (2026-09-01 13:36 UTC) captured **186 L5 fills
across 5 windows** into the canonical schema and rendered the live-vs-
historical comparison (both-sides %, pair cost, residual). Stream files:
`data/l5/mirror/mirror_*.jsonl`.

## Action-by-action comparison foundation (`action_model.py`)

The direct machinery for "at this exact market state, what did L5 do next —
and what would our clone have done?":

* **State** = last-fill price band × time-to-settlement bucket × residual
  imbalance bucket (coarse on purpose; sample size beats resolution).
* **Action** = relation to inventory (`open` / `complete` the deficit side /
  `extend` the surplus side / `sell`) × size bucket.
* Built from the canonical sequence: **69,768 decisions over 2,216 windows
  → 136 visited states** (`analysis/l5/l5_action_model.json`). A state L5
  never visited returns `None` — itself the off-distribution alarm for a
  clone.
* `compare_action(model, state, action)` scores one live/replayed action
  (probability under L5, rank, modal action); `compare_policy(model,
  policy)` scores any `policy(state)->action` hook by expected
  per-decision agreement, exact and at relation level. Tested with a
  perfect-mimic (agreement 1.0), a constant policy (0.0), and an abstainer.
* Headline read of the empirical table: modal actions are `complete` vs
  `extend` at 15–20% probability each — L5's next action is genuinely
  stochastic at this granularity; no single deterministic rule reproduces
  him, which is why comparison is distributional, not exact-match.

## Market-agnostic separation (`adapters.py`)

Venue specifics (slug regex, outcome label conventions, field names) are
isolated behind a `VenueAdapter` protocol (`parse_window`,
`normalize_fill` → frozen `WindowInfo`/`NormalizedFill` dataclasses).
`PolymarketUpDownAdapter` is the only implementation; the realtime mirror
consumes the adapter, so policy/analysis code never sees venue fields.
Porting the pipeline to another binary-window venue (e.g. Kalshi KXBTC15M)
means one new adapter, not policy changes.

## Launch and refinement chronology (`early_era.py`, 2026-09-01)

Three-era comparison confirms a ~48h behavioral regime change (FACT-level
frequencies; "automation" stays inference):

| | Mar 19–25 | Mar 26 | Mar 27 → Apr 25 |
|---|---|---|---|
| windows | 7 | 8 | 398 |
| median $/window | $1.00 | $26.33 | $227.43 |
| both-sides % | 0% | 50% | 96.2% |
| fills/window (med) | 1 | 12 | 21 |
| matched qty % | 0% | 68.5% | 90.4% |

* Regime similarity (total variation on action relations): Mar 27–Apr 4 vs
  Aug 28–Sep 1 = **0.05** (near-identical) vs Mar 19–26 = 0.12 on only 122
  decisions. **Mar 27+ is the correct primary training cohort**; state-level
  TV vs Aug (0.66) is dominated by the market-mix shift (Mar–May is 100%
  BTC-15m; 5m windows come later).
* **The Mar 27 launch was not incentive-driven**: first credited incentive
  row in the source stream is ~Apr 20; Mar 27–Apr 19 ran on trading economics
  alone (mostly negative). The volume ramp (13.8 → 35+ windows/day, notional
  ×3–8) begins exactly the week incentives first appear (Apr 20–26).
* Scaling decomposition (Mar 27–Apr 10 vs May 11–31): turnover ×37 =
  windows/day ×2.6 × notional ×8.1; matched 82→91%; pair cost ~unchanged;
  trading ¢/$ −0.90 → +0.87; incentives 0 → 0.24¢/$. Same policy, larger
  size, better completion, plus incentives — not a second regime change.
* Refinement (Mar 30–Apr 2 vs Apr 6–10): opposite-leg gap median 38s → 116s,
  final pair cost 0.9992 → 0.9230, residual tolerance up (0.106 → 0.197 of
  qty), notional DOWN ($95 → $62), size unchanged, first-leg price/TTE
  unchanged. Consistent with the "became more patient about the second leg"
  hypothesis; time-of-day shifted (17–22 UTC → 13–20 UTC), which is a
  confound we flag rather than resolve. Maker/taker is UNKNOWN for Mar–May
  (takerOnly coverage is Aug 28–31 only).
* **Venue-liquidity control** (`venue_control.py`, all-participant tape +
  CLOB rewards config, 13 pre / 24 post markets): pre-breakpoint BTC-15m
  windows already carried median **3,780 trades / $63.9k volume / ~800
  wallets**; Mar 27 windows show 3,828 / $52.6k / ~757 — no venue
  liquidity increase — and the rewards config is IDENTICAL on both sides
  (min_size 50, max_spread 4.5). L5's own share is ~0–0.2% of window
  volume pre and 0.1–0.6% post. **The Mar 27 breakpoint is trader-side
  activation, not a venue regime shift.** (Pre-era sample = windows L5
  chose to trade; that bias could only overstate pre-era liquidity, which
  strengthens the no-increase finding.)

## Fill-level microstructure (`microstructure.py`, UI-grounded)

* **Sizing**: share qty rises with price (8 sh at 15–30c → 24 sh at 85–95c)
  with a cheap-tail completion bump (<5c completion legs median 34.9 sh);
  notional rises steeply ($0.75 at <5c → $21–27 at 85c+). Neither
  constant-dollars nor constant-shares; matches the UI screenshots.
* **Completion tendency**: next buy lands on the deficit side ~49% —
  share-count deficit does NOT drive the next action; 57.1% of completion
  fills create a sub-$1 incremental pair.
* **Fragmentation**: 11,080 runs of consecutive same-side fills at an
  identical price (max run 24); verified fills inside runs are 96% maker
  (18,372 vs 712 taker) — the resting-order-fragment signature is real.
* **Pair-cost trajectory**: median ≥$1.00 at the window's first quartiles,
  descending to 0.9705 by the end — pairs start expensive and are worked
  DOWN below $1 late; the final pair cost understates the intra-window path.
* **Extreme bands**: <5c buys are 65% extension / 33% completion on a
  share basis — cheap fills mostly deepen the already-share-heavy cheap
  side (dollar-balanced books are share-skewed cheap); ">95c" buys are 60%
  completion. "Cheap = lottery ticket" remains unsupported; "cheap =
  always completion" is also too simple on shares.
* **Concurrency**: 73.9% of window entries happen while ≥1 other window is
  live (max 4 concurrent); concurrent entries carry ~4× less notional
  (median $67 vs $256 solo) — capital is split, not cloned, across windows.

## 24/7 READ-ONLY operations layer (`ops.py` + `.github/workflows/l5-ops.yml`)

Claude is NOT the always-on process: `ops collect|shadow|regression|status`
are one-shot, restart-safe, idempotent subcommands for ordinary durable
infrastructure. Collector: cursor + fingerprint dedup, append-only dated
raw JSONL with provenance, heartbeat with cursor lag, failure artifacts
retained under `data/l5/ops/failures/`. Shadow: incremental behavioral
comparison of new fills vs `l5_behavior.json` + the action model (state
coverage, mean probability of observed actions) — no P&L claimed.
Regression: canonical-sha check, action-model rebuild comparison, test
suite. Live validation (Sep 1): 4,000 fills collected (cursor lag <60s),
123 windows shadowed, mean action probability 0.138, **1 off-distribution
decision out of 3,772** — live L5 sits inside the historical model.
The workflow is scheduled (30-min collect+shadow, daily regression) but
GitHub only runs schedules from the default branch, so on
`feature/l5-canonical` it is inert except manual dispatch — merging to
`main` is the owner's explicit activation decision. Adapter-agnostic:
new venues/categories plug in via the `ADAPTERS`/`SOURCES` registries.

## Remaining unknowns blocking a "we reproduced L5" claim

1. **Per-fill sequencing for May–mid-Aug** (slim cache lacks token ids) —
   behavior report covers 2,216 of 16,501 windows; era drift in behavior is
   only spot-checked.
2. **Maker/taker for 7% of fills** and all fills outside takerOnly span.
3. **Order-book context**: we see his fills, never his quotes — quote
   depth/replenishment/cancels are unobserved, so a clone's fill rate at
   equal prices is not predictable from this data.
4. **Rebate/reward attribution granularity**: income rows are account-level
   daily credits (prior-UTC-day aligned per the replay-v1 audit); per-fill
   rebate attribution is estimated, not sourced.
5. **Capital base**: cash injections vs balance are invisible; return on
   capital is bounded, not measured.
6. **Counterfactual capacity**: whether a second maker at his prices would
   have received similar fills (queue competition) is untestable offline —
   and our Gemini C/L-series show venue flow, not mechanics, is the binding
   constraint for any clone.

## 2026-09-13 — where the fidelity loss actually is (SHADOW; nothing deployed)

Measured on the engine's own durable-ledger `fidelity_gate` rows
(**n = 10,679** decisions, 21:23Z, commit `f7a3e22410a3`) and on every
decision Railway retention still holds (**650**, 37 markets, 13:00–21:10Z).
See `analysis/l5/streak_shadow/STREAK_SHADOW.md`.

* `l1_sampled_vs_l5 = 0.0064` — **the model reproduces L5.**
  `l1_acted_vs_l5 = 0.4675` — the divergence is entirely downstream of it.
* That 0.4675 is two numbers: an **EXTEND deficit of 0.2494 (53.3%)** and a
  **COMPLETE excess of 0.1995 (42.7%)**. We take 2,196 extends where L5's
  distribution asks for 4,825.
* Sampled → acted conversions never create an extend. On the 650-decision
  slice, 77 of 650 (11.85%) convert, **97.4% of them through
  `entry_band_left`** (an ENTRY-admission price band applied to decisions
  that are usually not entries), 2.6% through the declared `residual_cap`.
* Classified: **97.4% class B** (the venue would have taken it; our policy
  refused), 2.6% class A (a declared owner risk bound). This is not a
  licence to remove the band — the prior band study splits COMPLETE +7.69
  against EXTEND −2.74 — but it names the largest single lever on fidelity.
* Six of the eleven economic override categories never fire at all: pair
  ceiling, fee-safe, post-only, stale evidence, settlement horizon,
  order/rest limit.
* **`frozen_key × side_streak` does NOT earn promotion.** Out of sample
  (train pre-2026-08-31, 14,430 held-out transitions) it is +0.239%
  log-loss and +0.17pp accuracy, with same-side calibration (ECE 0.19212 →
  0.19564) and action-distribution L1 (0.0081 → 0.0089) both slightly
  WORSE. Correction to the prior cycle: P2 scored streak against the
  three-part key, but production serves `base|last_rel|last_size`, which is
  worth 13.9% of log-loss over the three-part key on its own — most of the
  streak signal was already in the live key. Built, tested, parked.
* `src/pmus_ledger_export.py` — a safe offline ledger export (read-only,
  allowlisted, bounded, fail-closed, no endpoint, no credentials, no
  mutation) is designed and proven by 16 isolation regressions. **Not
  deployed**; wiring it means a new image on a money-moving service.

## 2026-09-13 — the entry band and the held-inventory band (SHADOW; nothing deployed)

`analysis/l5/band_semantics/BAND_SEMANTICS.md`. Corpus: the 75 `entry_band_left`
firings in 650 live decisions, 13:00–21:10Z.

* They are ALREADY two rules and it was never written down. With HELD
  inventory only the LEGAL-PRICE band (0.20–0.80) can fire; FLAT is gated by
  the observation band (0.25–0.75) as well. 74 of 75 firings are the HELD
  case, so a rule justified as market ADMISSION is in practice adjudicating
  whether to add to a position we already own.
* The band never fires on a marginal price: bid above 0.80 in 70 cases,
  below 0.20 in 5, **inside the legal band in 0**. And 67 of 75 are ONE
  market (`aec-mlb-lad-mia-2026-09-13`).
* **THE BAND IS NOT THE BINDING CONSTRAINT.** With it removed entirely,
  lad-mia's 67 refused extends become **3 fills — 64 are stopped by the
  RESIDUAL CAP** (R5FT `residual_units = 6`). FILL_ASSUMED and
  TAPE_SUPPORTED give the same 3, so the ceiling is the risk bound, not the
  fill rate and not the band.
* Arms (band widened for HELD inventory only; entry unchanged in every arm;
  every other gate re-checked against the SHADOW inventory): entry-only +6
  fills / $2.21 capital / **+$1.5994** settlement delta; ±5c +1/+0.9945;
  ±10c and ±15c +5/+1.5919; unrestricted = entry-only. Flat from ±10c up.
* That +$1.5994 is **six** fills across **two** settled markets with
  opposite signs (lad-mia +1.9938, sapole-salvas −0.3944) on $2.21 of
  capital. Not an expectancy measurement. Matched-pair P&L delta is
  **0.0000 by construction** — no completion may be imputed after a
  counterfactual extend, so every arm buys pure directional residual.
* **PROVENANCE of COMPLETE +7.6905 / EXTEND −2.7402** (R5F-RUN-2026-09-07):
  they are NOT two halves of one study. +7.6905 is `no_legal_maker_price`
  (20 refused COMPLETEs); −2.7402 is `entry_band_left` (33 refused EXTENDs).
  Both FILL-ASSUMED, valued at the venue's actual resolution, per decision,
  **incentives excluded**, residual settlement included, 9 of 53 rows
  UNCONFIRMED. Heavy selection bias, acknowledged in the original: 15 of 20
  COMPLETEs are one market, and the EXTEND refusals "mostly stopped buying a
  side the venue then settled against". **Do not use −2.7402 as the argument
  either way** — today's corpus is its mirror image and gives the opposite
  sign for the same reason.
* **VERDICT against the owner's rule: EVIDENCE INSUFFICIENT. Keep
  collecting. No live band change.**

### Durable export — the answer changed

* **A second service CANNOT mount the volume read-only.** Railway: "A volume
  can be attached to one service." No read-only attach, no shared mode; and
  volume-backed services cannot run two deployments at once, so detaching
  costs the probe downtime.
* **But the Railway CLI exposes first-party volume file access**
  (`railway volume files list|download`), verified present at CLI 5.54.1.
  That reads the ledger through Railway's authenticated control plane with
  **no probe change, no second writer, no second executor and no change of
  ledger ownership**. It needs the CLI authenticated in the research
  environment — a credential decision for the owner; no token has been
  created. This is now preferred over the stdout exporter, which stays built
  and tested (default OFF) as the fallback.

## 2026-09-13 — residual-cap shadow arms (SHADOW; live cap stays 6)

`analysis/l5/residual_cap/RESIDUAL_CAP.md`. CONTROL (band=current, cap=6)
reproduces production exactly: 0 extra fills, 0 production extends refused,
settlement delta 0.0000. Each arm carries its OWN inventory, seeded from the
position production already held at the first retained decision.

* **matched contracts delta is 0.00 at EVERY arm.** Not one extra contract of
  matched inventory at cap 8, 10, 12 or UNBOUNDED, in any settled market.
  `matched = min(up, dn)`, so inventory added to the side already held cannot
  become matched unless the opposite side later exceeds what that side held
  at the time — and it never did.
* **P3: ZERO class A at every cap.** 0/30 extra extends produced matched
  inventory; all are B→C (opposite opportunity appeared, no supported fill,
  settled directional) or D (unsettled). Against the owner's own test — "if
  it simply increases C, reject it" — it increases C exclusively.
* Marginal curve, entry-only band: 6→8 +2.9754, 8→10 +3.9681, 10→12 +2.9744
  (≈ +$1.5–2.0 per unit) — **entirely directional residual P&L, and entirely
  one market** (`aec-mlb-lad-mia`, whose held side won). The other settled
  market is −0.3944 at every cap.
* **Under CURRENT band semantics the cap changes nothing that settles.**
  Raising it 6→UNBOUNDED frees exactly two decisions, both in an unsettled
  market. The band is UPSTREAM of the cap: the cap only appears binding once
  the held-inventory band is relaxed. They are not independent and not
  interchangeable.
* Tails: max terminal residual 8.58 → 34.60 contracts from cap 6 to
  UNBOUNDED while the median market is untouched. Extra capacity is consumed
  by the tail of a single market.
* **P5 — is 6 units truncating L5?** In the states we actually occupy
  (`imb10-50`, 62 of 75 band decisions) L5's own residual, normalised by HIS
  per-window median clip, is p50 **2.3 units**, p90 4.4, with only
  **2.4–2.8%** of his decisions at or above 6. Our cap is about his p95
  there. He runs 12–16 units only in `imb>50`, which we reach in 4 of 75
  decisions. **The difference is not the size of the residual but what
  happens to it: L5's inventory is 62% matched at the median window; our
  extra inventory was 0% matched at every cap.** He oscillates; we
  accumulate.
* **All five conditions for cap > 6 FAIL or are not reached. CAP REMAINS 6.**
* Durable ledger: still no volume-file read in the authorized Railway MCP
  surface, and `railway-agent` takes actions so it is not being pointed at
  the probe's project for a research read. No token exists in this
  environment and none was created. Required: a Railway read token for
  project 50fb7357… as `RAILWAY_TOKEN` here. The stdout exporter stays
  UNDEPLOYED per instruction.

The carry-forward finding is not about the cap: the extra inventory never
became matched. Complement reachability remains the binding problem — the
same conclusion P0-B and P0-D reached, now from a third direction.

## 2026-09-13 — complement reachability and L5's oscillation (SHADOW; nothing deployed)

`analysis/l5/oscillation/OSCILLATION.md`. The premise that our inventory
strands because the complement is unreachable is NOT supported.

* **7 of 8 markets with a first fill had a reachable complement** (5
  immediately, 2 later, 1 insufficient evidence, **0 never-reachable**). Min
  observed pair cost 0.48–0.91; **every market reached a pair ≤0.97 within
  0–122 seconds** and our own posted maker price was touched in 7 of 8. Two
  markets still ended with zero opposite fills — including buf-hou
  (realized −2.5896) whose complement was available at a pair of **0.515**.
* **No admission signal exists to find.** R3 is empty, so every univariate
  split has an empty "never" arm. A1 has nothing to separate at n=8.
* **We already oscillate as much as he does.** Switches per fill: L5 p50
  0.2857, ours 0.2500. Median run length 2.0 vs 1.5. **Matched fraction at
  settlement: L5 p50 0.625, OURS p50 0.7502.** Zero-switch windows: L5 27%,
  ours 33% (3/9) — indistinguishable at this n. Trajectory was never the
  gap.
* **L5's switch pair price (n=21,699): median 0.99, p75 1.1113, and 47.2%
  ABOVE 1.00.** Window-level effective matched pair cost: median 0.9648,
  **36.2% of his two-sided windows end above par**. Our target is 0.98 with
  a hard 1.00 ceiling, so we refuse the top third to half of what he pays.
  Maker/taker UNKNOWN for L5 and never inferred; economic price only.
* **But at the decision moment the gap is half a cent.** Over 48
  contemporaneous candidates (authenticated quote ≤5s): executable TAKER
  pair p50 **0.9677** against our posted MAKER pair p50 **0.9627**. We forgo
  ~0.5c to stay passive; COMPLETE fills 6.78%, EXTEND 14.07%.
* **P2 mechanism: he alternates without waiting for price movement.**
  Median **9 seconds** between side switches, median run length 2 fills, and
  **58.0% of switches occur with the held side's own price having drifted
  less than 1c across the entire preceding run** (median drift 0.00). Near
  settlement he switches slightly LESS often (12s vs 9s), not more.
* Method correction made during the work: the first version measured the
  last-same-side vs first-opposite price gap and called it "price movement".
  In a binary market the sides sum to ~1, so that gap tracks the price LEVEL,
  not any temporal move. Replaced with the held side's drift over its own run.

**What is eliminated now:** +1-tick maker (P0-B), EXTEND suppression, the
held-inventory band, the residual cap, complement reachability, and market
admission. **What stands:** at a pair price we already accept, we post
passively and are not filled ~93% of the time, while L5 changes sides every
nine seconds at the same or worse economic prices.

No production change proposed. Any bounded crossing complement is an
execution-policy change on a money-moving service and needs its own
pre-registered shadow with fees resolved from source; fees remain UNKNOWN
(not reported per fill).

## 2026-09-13 — bounded complement-cross shadow, PRE-REGISTERED then run

Spec frozen at commit `135f5d79` (sha256 `7e31c447eaa1028c…`) BEFORE any
analysis code existed. `analysis/l5/cross_shadow/`.

* **ZERO supported crosses in all 16 cells** (.97/.98/.99/1.00 × T0/T10/T30/
  T60) over 260 real COMPLETE decisions in 8 markets — **not because prices
  failed, but because no row ever reached the price test.** First stop at
  T0: **no authenticated quote age 146 (56.2%)**, **depth not recorded 48
  (18.5%)**, **stale quote 65 (25.0%)** (5.1 s–826 s), malformed 1.
  T10/T30/T60 are 100% UNKNOWN — no book observation exists 10–60 s later.
* **The instrumentation gap is read-only and one line.** The recorder
  already computes, serves AND logs `bid_qty`/`ask_qty` per market
  (`pmus_ws_evidence_recorder.py:366`); the probe's `recorder_book` capture
  drops both. **0 of 589 order rows carry depth.** After-the-fact recovery
  from recorder logs is not viable: ~50–80 KB truncated status rows, ~1
  observation per market per 75 s, against a 5-second requirement.
* **FEES ARE NOW SOURCE-CONFIRMED** — docs.polymarket.us/fees fetched
  2026-09-13, effective 12 AM ET 2026-07-01, exchange-wide: taker
  `0.06·C·p·(1−p)` max $1.50; maker rebate `−0.0125·…` max −$0.31; reduced
  taker tiers start at $250,000 prior-month volume (we are far below, base
  rate applies); **"rounded to the nearest $0.01 using banker's rounding"**;
  per-category differentiation NOT STATED. Promotion-gate condition 1 MET.
* **The rounding bounds the question before any execution evidence.** All-in
  cost of a cross (confirmed fee + forgone maker rebate) is **1.6–2.3c per
  contract**. Break-even pair ≈ **0.977–0.988**, so **the .99 and 1.00 arms
  can never be net-positive at any size we trade**; at our actual clip
  (1.72 @ p≈0.5) only **.97** survives, and there a 0.97 pair nets $0.0116
  on $0.0516 gross — **fees take 77% of the edge.** Needs no depth data.
* **P5 adverse selection is NEGATIVE for crossing.** Over the 48 rows that
  passed everything except depth (labelled DEPTH_UNKNOWN, never fills), the
  complement got **cheaper** more often than dearer at every horizon inside
  a minute: +10 s 12.5% cheaper / 0.0% dearer; **+30 s 50% cheaper, mean
  −0.1028**; +60 s 50%/42.9%. Paying the ask bought a worse price than
  waiting on this corpus. n = 48/20/14, concentrated in collapsing markets.
* **P4 BUF-HOU**: 31 COMPLETE attempts, our maker price touched 11 times,
  realized −$2.5896. **No policy in the matrix eliminates the residual** —
  every attempt stops at a missing/stale quote or unrecorded depth before
  any price test. Whether crossing would have fixed it is UNKNOWN.
* **P6**: no claim is made that L5 crosses. With zero supported crosses the
  shadow trajectory is identical to production's, so the comparison reports
  UNKNOWN, not "no change".

**PROMOTION GATE: 1 MET, 2 and 3 FAIL, 4–6 NOT MEASURABLE, 7 UNKNOWN, 8 not
reached. → MAKER-ONLY STAYS.** No live bounded taker proposed. The $1.00
pair ceiling was not moved.

Carry-forward: any future version of this test should carry **.97** as its
ceiling, not 1.00. And the blocker is **instrumentation, not economics or
policy** — the fix is read-only but is still a change to a money-moving
service, so it is named and not made.

## 2026-09-14 — L5_EXTEND_PRESERVE: **KILLED**. Recorder cap: **stays 1500**.

Both verdicts accepted by the owner. Neither change is implemented.

**L5_EXTEND_PRESERVE is KILLED.** Preserving a model-selected EXTEND instead of
converting it to COMPLETE was already implemented twice — `SHADOW_1_ENTRY_ONLY`
(`src/l5_band_semantics.py`) and `band=entry_only|cap=6` (9d6feb46) — and both,
on both fill rules, produce **zero extra matched contracts**. Matched inventory
per market is identical with and without the arm (3.44 / 6.08 / 2.79 / 4.67)
while terminal residual grows 4.05→7.66, 3.49→6.87, 1.00→5.08. Its +$1.5994 is
one baseball game (lad-mia +1.9938 against sapole-salvas −0.3944, one market
unsettled). The residual cap of 6 refuses 64 of 67 opportunities in the
dominant market, and the residual the arm does create meets a COMPLETE fill
rate of 3.2% there. See `analysis/l5/extend_preserve/EXTEND_PRESERVE.md`.

**`PMUS_WS_STATE_MAX_MARKETS` stays 1500.** The 7.1 GB container figure is not
the Python heap: `rss_gb()` reports `ru_maxrss`, whose all-time peak moved
0.603 → 0.652 GB over 6 h 16 m while the container grew 6.48 GB. The growth is
page cache from a ~1.8 GB/h tape write against a 12 GB retention budget. A
lower cap would save 299–569 MB of a figure that is 91% page cache while
halving the residency of unseated markets — already 30.3 min against the 3600 s
`trades_1h` needs. The proposed 3900 s `bbo_history` age bound was then
**measured and declined**: the p50 seated market burns 2000 entries in 699 s,
so the count bound is already tighter in 16 of 17 measured markets. Cold-market
rates remain UNKNOWN. See `analysis/pmus/recorder_memory/`.

## 2026-09-14 — P0 COMPLETE FILL CONVERSION: we cancel our own orders

**SHADOW/FORENSIC ONLY; nothing deployed.** 260 COMPLETE attempts, 8 markets,
16 fills (6.15%), corroborated by 190 post-cutover attempts with 5 fills.

**THE MECHANISM.** The completion price is bounded by pair economics; in 47.4%
of sessions the ceiling puts our price **below our own side's touch** by
design. The `touch_moved` re-quote — armed for COMPLETE via
`PMUS_SPRING_COMPLETE_REQUOTE` — then fires on `touch != px_`, which is true at
the first poll and every poll after. The next attempt re-derives the same
ceiling-bound price. Deterministic, not probabilistic:

| rested orders | n | fills | rate | median rest | single-poll |
|---|---:|---:|---:|---:|---:|
| priced AT our touch | 76 | 15 | **19.7%** | 6.44 s | 4 |
| priced BELOW our touch | 135 | 1 | **0.74%** | 2.01 s | **134** |

**RANKED DECOMPOSITION.** M3 we cancelled early **122 (46.9%)**; M1 complement
never reached 52 (20.0%); R0 rejected before resting 49 (18.8%); M6 market
moved past us 9 (3.5%); M5 churn at an unchanged price/book 9 primary, 89
co-occurring (75% of consecutive attempts re-post the identical price);
M7 UNKNOWN 3. **M2 (queue) and M4 (size) are 0% and both are UNKNOWN, not
absent** — the complement reached our price in **0 of 205** windows, so no
queue race was ever observed, and there are **zero partial fills** in 260
attempts, so no size pressure was ever observed. Queue placement and cancel
behaviour are UNKNOWN on L5's side too: public fills cannot establish them.

**AGAINST L5's PUBLIC FILLS** (77.3% maker; queue/cancels/quotes UNKNOWN):
his maker opposite-side fill arrives at p50 **3 s**, p75 **7 s**. We cancel at
p50 **2.01 s**, and 87.4% of our requote-cancels land inside our own 3.19 s
median fill latency. He holds p50 **1** fill per price level and steps ~1 cent;
we re-post the same price 75% of the time, in runs up to 23. Clip p50 17.0 vs
our 1.39 (the learning-stage bound, not a defect).

**THE SENSITIVITY DOES NOT SAY WHAT THE QUESTION ASSUMED.** A COMPLETE can only
match inventory we already hold: total residual is **32.77 contracts**, so the
benefit saturates at a ~20% fill rate and the maximum obtainable matched margin
is **$0.1563** — against a settled residual loss of $1.3408 and an account
settlement line of −$12.5082. **No fill-rate improvement turns it positive.**
Covering the settled residual loss needs pair ≤ **0.9591**; the account line
needs ≤ **0.6183**; we quote **0.9952** on the attempts that do not fill.
**0 of 13 filled sessions were capped by the pair ceiling; 37 of 65 no-fill
sessions were.** Conversion and economics fail together, for one reason.

**HIGHEST-EVIDENCE CHANGE TO SHADOW-TEST NEXT:** suppress the `touch_moved`
cancel for a COMPLETE pinned by the pair ceiling, where the re-quote provably
cannot produce a different price. It changes no price, cap, band, size or
concurrency. **It is a fidelity/conversion test, not a profit lever** — the
prize is bounded at $0.1563 — and whether those orders would have filled is
NOT answerable from the tape we hold, because we cancelled them. The profit
lever is the pair cost we enter at, i.e. position state. See
`analysis/l5/complete_conversion/COMPLETE_CONVERSION.md`.

## 2026-09-14 — CEILING_PINNED_PERSIST PARKED; P0 is now HABITAT, not execution

**CEILING_PINNED_PERSIST is PARKED** at `ce3f0294`: not deployed, no live arm,
imported by nothing in `src/` or `deploy/`. Un-parking requires BOTH halves of
the owner's condition — economically attractive ceiling-pinned COMPLETEs AND
evidence they are lost to premature cancellation — and neither holds today
(marginal pair 0.9952, whole prize $0.1563; the complement reached our price in
0 of 53 chains). See `analysis/l5/ceiling_pinned_persist/PARKED.md`.

**P0 ECONOMIC-STATE TRAJECTORY DECOMPOSITION.** One walker
(`src/l5_state_trajectory.py`), both venues, episodes aligned at first fill,
no lookahead. The identity `pair − 1.00 = C_own_fills + B_market_move` holds at
**2.22e-16** across both.

**THE CENTRAL ANSWER IS YES.** Perfect maker COMPLETE conversion at existing
prices (each imputed fill capped by the residual in front of it) takes PMUS
from 44 fills to 74 and 12 switches to 35 — and still leaves:

| | L5 | PMUS | PMUS perfect |
|---|---:|---:|---:|
| episodes | 2,216 | 9 | 9 |
| informative states (computable gain) | 69,558 | 35 | 48 |
| gain_per_unit exactly zero | 4.0% | 45.7% | **29.2%** |
| sec between fills p50 | 2.0 | 116.9 (upper bound) | unchanged |

**7.3× L5's degeneracy after perfect conversion.** Conversion changes whether a
posted order fills, not how often we are in a position to post one.

**THE DEGENERACY METRIC IS THE POINT.** `gain_per_unit` is the held side marked
against its own running average, so a position built from ONE fill has a gain
of exactly zero by arithmetic. PMUS's tight gain distribution centred on zero
is a symptom of not cycling inventory, not of healthy positions. Any
cross-venue comparison of gain or pair LEVELS is meaningless without it.

**SURVIVORSHIP WARNING, recorded so it is not re-derived as an edge.** PMUS's
realised pair p50 (0.96) looks better than L5's (0.997). It is not an
advantage: n=9 pairs with a full decomposition against 13,048, and those 9 are
the COMPLETEs that filled — our fills land at pair p50 0.949 and our no-fills
at 0.9952. Classified UNKNOWN.

**DECOMPOSITION.** Observed (exact): ΔC +0.0023, ΔB −0.1420, sum −0.1397. **C —
what our own fills do to average cost — is statistically indistinguishable from
L5's (SHARED_L5_BEHAVIOR).** Counterfactual (associational, non-additive): A
reweighting to L5's price bands shifts +0.0178 but **51.6% of L5's mass falls
in bands PMUS never visits**; D has n=1 and L5 has no shell at all; F is
UNAVAILABLE (PMUS fills carry no per-fill TTE). G/remainder is habitat.

**GEMINI CANNOT ANSWER THIS AND THE REASON IS COUNTABLE.** 5m: 118 campaigns,
best arm **2 complement fills / 2 matched campaigns**, three of four arms ZERO.
15m: 174 rows, **6 fills, zero matched inventory**. Gemini does NOT exhibit
more L5-like distributions — it has essentially no pair formation. An
availability finding, not a performance comparison. The exact per-fill schema
and query the workstream must return is in §5 of
`analysis/l5/state_trajectory/STATE_TRAJECTORY.md` (minimum to be usable: ≥30
matched campaigns and ≥30 complement fills).

**CONSEQUENCE: stop optimising PMUS COMPLETE execution.** The binding
constraint is how often we are in an L5-like state at all.

## 2026-09-14 — L5 HABITAT SCORE, and the PMUS baseline

**ef5ef135 accepted as the PMUS habitat verdict. COMPLETE microstructure work
is FROZEN at current evidence.** PMUS remains bounded production + evidence
collection and is **not disabled**. CEILING_PINNED_PERSIST stays parked. No
admission, sizing, concurrency or production change is made on the score.

**`src/l5_habitat_score.py`** answers one question — *how much does this market
environment resemble the environments in which L5 actually generated his
inventory cycles?* — from variables observable **before any strategy acts**.
Settlement outcome, realized P&L, our fills and order state are on a
`FORBIDDEN_INPUTS` list and the scorer **raises** if one reaches it.

**THE THRESHOLDS ARE L5's.** Each calibrated feature is scored against the
empirical distribution across his **1,893 canonical windows**; his median
scores 0.5, his p90 scores 0.9. `derive_reference()` regenerates the table, and
the reference and every candidate go through the **same** feature extractor.

| feature | kind | L5 p10 | L5 p50 | L5 p90 |
|---|---|---:|---:|---:|
| price_changes_per_min | CAPACITY | 0.866 | 2.344 | 10.769 |
| share_move_ge_1c / 2c / 5c | CAPACITY | .572/.407/.286 | 1.000/0.800/0.625 | 1.000 |
| price_span | CAPACITY | 0.172 | 0.780 | 0.960 |
| bands_visited | CAPACITY | 2 | 4 | 7 |
| tte_p50_s | REGIME | 69 | 171 | 524 |

**ONE-DIRECTIONAL BY CONSTRUCTION.** L5's tape records his FILLS, which
lower-bound what his markets supplied. Below the reference is a **conclusive
habitat deficit**; above it is **not** conclusive sufficiency. The score is a
**ceiling on habitat adequacy, never an estimate**.

**THREE KINDS OF NOT-KNOWING, NEVER IMPUTED FAVOURABLY.** UNKNOWN (candidate
did not supply it, or supplied it saturated), UNCALIBRATED (L5's fills-only
tape cannot produce a reference — spread, depth, book-update rate, queue,
trade-through: reported, never scored), NOT_APPLICABLE. Missing features leave
the denominator; `coverage_discounted_score` makes the loss visible. L5's
demand side (fills/min, switches/min, switch_rate) is reported BESIDE the
score, never inside it — and a book-update rate is not a substitute for trades.

**PMUS BASELINE: habitat score p50 0.108, coverage 0.857, discounted p50
0.0926**, over 14 markets (356 XCHECK rows, 18 seen, 4 skipped for <180 s).
Best market 0.2537 against L5's median window of 0.5 by construction.

**AND THE BIAS CHECK MAKES IT CONCLUSIVE.** Coarse sampling biases rate
features DOWN but move-magnitude features UP. On the four UP-biased features —
where the error runs in PMUS's own favour — PMUS's median scores are
**share_move_ge_1c 0.0561, ge_2c 0.0491, ge_5c 0.0121, price_span 0.0991**:
roughly L5's 1st–10th percentile. `price_changes_per_min` is flagged
sampling-limited and is not needed for the finding.

`ws_trades_total` is a deque length **capped at 500 and saturated in all 14
markets**, so trades/min is UNKNOWN — never a floor read as a measurement.
`tte_p50_s` is UNKNOWN in every market, which holds coverage at 0.857.

This is independent support for ef5ef135, reached from market state **before**
any strategy acts rather than from our own trajectories. It establishes nothing
about profit, nothing about whether a better PMUS market exists (14 markets over
~1 hour is a baseline, not a census), and nothing about Gemini, which is not
scored because the workstream has returned no observation stream. The
per-venue observation spec and the still-required per-fill schema are in
`analysis/l5/habitat/HABITAT_SCORE.md` §7.

- **2026-12-05 14:14Z — BTC5m lock-and-grow A/B ARMED (owner-authorized) for 15:00:00Z–17:00:00Z.**
  - 24 windows, alternating A/B by slug parity; M = $0.01; late favourite OFF.
  - Lane `l5-btc5m-live`, deployment `ba200a31` (SHA `3e261e46e`).
  - All money-capable documents expire at 17:00:00Z.
  - Allowance anchor −90.3621 (the lane's combined lifetime), room 0.6000; equity-baseline room $0.5676 binds.
  - Record: `reports/l5_btc5m_lockgrow_deploy_and_ab_authorization_20261205.md` §7.
- 2026-12-05 ~20:20Z — **BTC5m event-conditioned acquisition (research, no code change).**
  - **Rejected:** the underlying index (p_up) leaning against the book before a fill does not predict adverse selection; the sign flips by day.
  - **Found (moderate):** a book fall of ≥1c while the order rests, visible ≥5 s before the fill, marks the bad completion fills: −17c/ct, beats 99.9% of random drops, holds on both days.
  - **Not implemented:** a cancel-only rule is worth +0.2c/ct under an immediate requote. Only a hold-off helps, and the step log cannot price one. Next: a hold-off replay on the recorder tape.
  - Details: `reports/l5_btc5m_dynamic_execution_audit_v2_20261205.md` §7.
- 2026-12-05 ~20:20Z — **Crypto scan complete** (`reports/pmus_crypto_opportunities_20261205.md`):
  - No ETH, SOL, XRP or longer-duration series beats the BTC5m zero-edge baseline.
  - No crypto reward is verified ($0 paid), and rewards are 30× to more than 1,000× short of adverse selection.
  - Best capacity at the same edge: BTC15m. Its tape is already recorded; the pass condition is fixed in advance.
- 2026-12-05 ~20:55Z — **BTC15m→BTC5m lead rejected out of sample** under the pre-registered rule:
  - difference +2.0c [−6.9, +10.9] on 530 fills / 67 windows, with the sign flipping by day;
  - neither the index nor BTC15m predicts adverse BTC5m fills;
  - details in audit v2 §7.4.
- 2026-12-05 ~21:10Z — **Reference traders** (`reports/reference_trader_economics_20261205.md`, commit b5cdaee84):
  - **RN1, 30 d sports, reconciled:** trading net +$432k [95% CI −$259k, +$1.08M]. Matched pairs +$949k, residual −$382k, fees −$136k. Separately: maker rebates +$148k, taker rebates +$71k, rewards +$51k.
  - **Bonereaper:** loses trading in every sample (−$12.7k Nov, −$18.8k Aug, both reconciled); rebates are the whole business.
  - **0x8dxd:** profit is platform-reported only; its one reconciled era lost money.
  - **k9Q2 and 0x1f0e:** no data.
  - **No transferable behaviour we lack.** Favourite maker accumulation is rejected on our BTC5m tape (−2.9 to −7.7c).
  - **Candidate G1:** RN1 taker buys of favourites ≥0.80 gated by fair value, +5.5c/share stable across halves. A tape-only test is proposed. Taking live would need an owner exception to maker-first.
- 2026-12-05 ~21:00Z — **BTC5m calibration and taker economics: rejected** (`reports/l5_btc5m_market_calibration_20261205.md`).
  - Data: 4,248 intl stand-in windows, correlation 0.981 with our book and 98.9% outcome agreement.
  - **Taker states:** the 14 states chosen in the first half averaged −0.95c/share in the second half.
  - **Favourites at 0.90–0.96:** +1.65c [+0.82, +2.46] better than their price, but after fee the net is +0.47c [−0.36, +1.28], −0.45c with a 1-tick slip, and the CI includes 0 on our venue's outcomes.
  - **Momentum** (a side that fell ≥20c in 30s is overpriced by 1.34c): usable only as a maker filter.
  - **Maker bids:** −2.1 to −2.4c per fill in the stand-in fill model.
  - No edge to scale.

## 2026-12-06 05:40Z — WS evidence recorder (a816dd471, read-only) re-check: PASS

- **Retention.** Deletions at 05:11, 05:25 and 05:38Z, with no errors.
- **Disk.** 40.70 GB, plateaued (6 h max 40.87 GB, below the 45 GB rollback).
- **Stream.** Connected; 0 error frames; 47 subscribed; 43 reward-eligible esports/tennis add-on candidates; BTC5m forced capture active.
- **Details.** See `reports/pmus_sports_recorder_rewards_20261205.md` (re-check section).

## 2026-12-06 12:29Z — Gonzaga–UCLA edge-taker campaign closed and reconciled; BTC5m calibration NOT run (start missed)

- **Sports (d40c7ebc1, 04:35–06:35Z).**
  - 0 orders, 0 fills, $0.00 realized.
  - Every entry evaluation was below threshold: best edge +1.38c against 3c; best round trip −2.31c against +0.5c.
- **Close delayed by a session restart.** The close set was applied at 12:26Z. The engine's window lock (`window_ended`) blocked all new exposure from 06:35Z, and nothing was held.
- **Reconciliation at 12:27–12:29Z.** Account exposure 0, live orders 0, unresolved 0, room 0.3891 (unchanged). Watchdog 0 open orders, all registries OK. Probe redeployed (`0d66287a`), inert and locked.
- **BTC5m.** Approvals A/B were not executed: sports was not closed before 07:30Z, so per the approval the lane stays disarmed on `8ebe8d42`, with no fallback.
- **Opportunity verification.**
  - The public gateway `/book` and `/bbo` are ~30 s snapshots, so REST-polled lag studies and scans are biased.
  - The engine's WebSocket book tracked the international price within about 1 s.
  - Latent defect: `top_depth()` sizes from the cached `/book`, up to ~40 s old, so `DEPTH_MATCH` would decline most fast-move entries.
- **Reports.**
  - `reports/evidence/edge_taker_rc_20261205/live_gnzg_ucla_20261206/close_report.md`
  - `reports/evidence/edge_taker_rc_20261205/live_gnzg_ucla_20261206/opportunity_verification/README.md`
- **Research results (SIMULATED, nothing promoted).**
  - **BTC5m latency fixes:** default-off; retests H1–H3 FAIL; `reports/l5_btc5m_latency_fixes_20261206.md`.
  - **RN1 sports inventory with the international fair:** no rule passes; `reports/rn1_sports_inventory_intl_fair_20261206.md`.
