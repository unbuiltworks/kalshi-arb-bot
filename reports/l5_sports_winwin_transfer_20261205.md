# L5 sports: does BTC5m win-win math transfer to the reward-eligible sports controller, and does the longer horizon help? (5 Dec 2026)

**Scope.** Read-only research on branch `claude/l5-dynamic-inventory-payoff-bh8snk`. No order, deploy, arm, restart or Railway call was made, and no environment variable was read. No new controller or service was built.

**Labels.**
- **PAID**: a venue `/v1/incentives/earnings` row with status PAID, cross-checked to cash credits. This is the only reward money.
- **settled**: a venue resolution.
- **REPLAY**: a counterfactual on recorded public books. It is not P&L.
- **MODELED**: arithmetic only.

Every opportunity number below is REPLAY.

---

## Bottom line

1. **The math transfers, and most of it is already in the sports controller.**
   - BTC5m sizes its legs with the sports module. `src/l5_btc5m_controller.py:75` imports `src/pmus_l5_payoff.py` and calls `PO.buy_plan` at `:1710`.
   - The two-outcome payoff, the hedge/equalisation rules, active quote generation, hysteresis and taker completion all exist in `pmus_l5_payoff.py`. They are wired into `pmus_sports_two_sided.py` behind `PMUS_L5_PAYOFF` and `PMUS_L5_PAYOFF_ACTIVE`, both default off.
   - **Only two BTC5m pieces are missing in sports:**
     - the **2^n fill-vertex check across all resting orders on both sides** (`win_win_quantity`);
     - **`_lock_protect`**, which cancels or withholds any resting order that could lower a locked floor.
   - Sports instead guards new admissions with `keep × worst`, and `KEEP` defaults to 0.5. That is the same "give back part of the lock" allowance that lost 13 of 22 BTC5m locks in R1.
2. **A longer horizon materially raises how often a win-win is executable, but not what it is worth.** On 236 recorded sports markets (≈482 market-hours of 3 s public books), conservative fills, full taker fee:
   - **Taker entry:** P(executable win-win) is **0.16 within 5 min, 0.41 within 30 min, 0.57 to the end of the market**.
   - **Trade-through maker entry:** 0.27, 0.59 and 0.71.
   - The lock at the first executable moment is **≈1 tick: median 1.2–1.4 c/contract**. The window stays open a median 1–2.5 min (p90 4–18 min).
   - The median best attainable pair cost improves from **1.034 (5 min) to 0.973 (to end)**.
3. **Completing at the first executable win-win is worse than simply holding.**
   - Market-clustered paired difference, to the end: **−1.6 c/ct (t −3.8) for taker entries and −2.0 c/ct (t −3.9) for maker entries**. No sport is significantly positive.
   - The never-locked residual gets *worse* with horizon: **−3.7, −5.2, then −12.7 c/ct**. Waiting longer selects exactly the legs whose price moved against us. This is the BTC5m residual finding again, now with sports data.
   - The live record agrees:
     - bot pair edge +$0.60 against residual −$59.02 on 244 markets, 14–30 Nov;
     - RN1 gap: residual −$54.59 on $57.76 of unpaired cost.
4. **The horizon helps frequency, not expectancy. Win-win is a variance tool, not a profit source.** Sports mids are calibrated:
   - Δ Brier vs mid ≈ 0;
   - the external fair predicts the 30 s markout (corr 0.70) but is noise at settlement.
   - So the only sources of positive expectancy are spread capture net of adverse selection, and credited rewards. Neither needs a win-win.
5. **Rewards: $25.10 PAID in total**, every row reconciled to cash credits.
   - $18.06 of it is bot-era (83 rows, 14–26 Nov); $7.04 is pre-bot September.
   - Against it: −$45.07 of trading on 14–18 Nov, and −$23.05 settled on 21 Nov–2 Dec.
   - Every reward row dated after 26 Nov is SKIPPED (under the $1 floor).
   - At current caps the MODELED reward is about $0 ± $1/day after inventory cost.
6. **Recommended next step: no live change justified by win-win.**
   - If an owner-authorized sports maker campaign runs anyway, use only existing flags: `PMUS_L5_PAYOFF=1` with `PMUS_L5_PAYOFF_KEEP=1`. This is lock-preserve, the BTC5m lesson, and it is config-only.
   - The one code port worth making, default off, is the BTC5m vertex/`_lock_protect` check into `PO.retain` and the ACTIVE reconcile (§6).
   - It is loss-reducing only. Do not expect profit from it.

---

## 1. The sports controller today

- **Service.** `pmus-spring-l5-probe`.
  - Dockerfile `deploy/pmus_spring_l5/Dockerfile:272` runs `src.pmus_l5_continuous_session`. The engine is `src/pmus_sports_two_sided.py`.
  - Deploy is decoupled from push (`deploy/pmus_spring_l5/DEPLOY_POLICY.md`).
  - Last known production: release `a2290e996`, locked since 2 Dec 06:30Z (`analysis/l5/ops/CAMPAIGN_DECISION_20261202.md`). It was not re-verified here; no Railway reads were made.
- **Quoting and sizing.** Favourite "simple" best-bid profile:
  - the ladder sits at touch − 1 tick, up to 3 levels, clip 0.2;
  - admission is `best_bid_admit`, `:14182`: conservative fair − px − fee − adverse-selection haircut + verified reward (0);
  - a no-fair state gives no new exposure;
  - the pairing hedge is admitted when `px + held avg ≤ BEST_BID_ACQ_PAIR_CAP 0.97` (`:2295`, enforced in `final_gate` `:10795`).
  - Caps: $12 per market and a $1 joint residual (`best_bid_qty` `:18947`), campaign caps (`rn1_campaign_caps` `:12234`), and vol/jump pauses.
  - Maker-only unless `PMUS_EDGE_TAKER` is set (default 0).
- **Payoff layer.** All default OFF; `analysis/l5/sports/payoff_20261203/PAYOFF_OPTIMIZATION_20261203.md`.
  - `PMUS_L5_PAYOFF` (`:2770`) can only shrink or drop admitted orders (`_payoff_qty` `:20033`).
  - `PMUS_L5_PAYOFF_ACTIVE` (`:2780`) generates best-bid plans on both sides (`_payoff_active` `:20091`, `PO.best_bid`) with reprice hysteresis (`_payoff_retain` `:20136`, `PO.retain`).
  - `PO.taker_complete` exists but is used only in the replays. It is not wired into the engine on this branch.

## 2. Reuse table

BTC5m references are to `src/l5_btc5m_controller.py` at `6743a6acf` (branch `local/l5-btc5m-lock-preserve`, on top of live `7468d1866`). That file is not on this branch. Sports references are to this branch.

| # | Capability | BTC5m code | Sports today | Verdict | What exactly |
|---|---|---|---|---|---|
| 1 | Dynamic whole-position payoff sizing | `_ww_outcomes` `:1455`, `win_win_range` `:1428`, `win_win_quantity` `:1465`, `payoff_quantity` `:1657` (falls back to `PO.buy_plan` `:1710`) | `pmus_l5_payoff.outcomes` `:94`, `state` `:101`, `lock_price` `:131`, `buy_plan` `:156`. Engine hook `_payoff_qty` `pmus_sports_two_sided.py:20033` | **Reusable directly** (same netting and fee formula; map UP/DOWN to YES/NO) | Sports `buy_plan` is **fair-gated**: no fair gives `no_fair` and the engine decides (`:20053–20057`). It counts only **same-side** resting bids as `ahead` (`:20058–20066`). The fair-free win-win path (`win_win_quantity`) is absent. Port it as a pure helper in `pmus_l5_payoff.py`, with `WW_MAX_RESTING` fail-closed (`:1452`). |
| 2 | Continuous accumulation after win-win | `trajectory_floor` `:1568`, `trajectory_quantity` `:1590` (dip $0.02) | Post-lock study: ratcheted floor `floor_abs` (`pmus_l5_payoff.py:222–228`), "new cycle" replay | **Not applicable: do not port** | BTC5m: 257 of 309 lock-lowering fills came from `TRAJECTORY_ADD`; post-lock EV ≈ 0 (placebo-equal) at 2.4× capital. Sports replay: the floor blocked 3,700–5,400 post-lock bids, because locks are 0.6–3.6¢ while one leg costs ≈9¢. Profit-funded accumulation is impossible at the current clip. |
| 3 | Guaranteed-profit preservation across outstanding and partial fills | `_lock_protect` `:1515` (vertex over kept + pending + new orders; cancels/withholds); `straddle_trajectory_lock_preserve` `:787`/`:1583` | `buy_plan` floor = `keep × worst` (`:219–228`), `KEEP` default 0.5 (`config` `:282`). Concavity covers partial fills of the **new** order only. `retain` `:340` has no floor check against **other-side** resting orders | **Needs sport-specific adaptation** | ACTIVE mode rests bids on both sides at once, which is the BTC5m failure geometry. Port the `_lock_protect` vertex test into `PO.retain` and `_payoff_active_want` (`:20166`), mapping `mk["orders"]` (`side`, `px`, `qty − filled`, `open`) and `reserved_orders`. Cap at 8 orders and fail closed above it. Set `KEEP=1` (≡ lock-preserve). |
| 4 | Economically attractive asymmetric inventory (no forced pair completion) | equalisation clamp in `win_win_range`; `PAYOFF_ADD` | `buy_plan`: a negative-edge buy is only a hedge, at most `hedge_max_cost`, never past equalisation (`:207–218`). The engine pairing hedge has a 0.97 cap. | **Already present in sports; keep the sports version** | Data (§3): forcing completion at the first executable win-win loses 1.6–2.0 c/ct against holding. Asymmetry is only worth carrying when a fair says so. The fair-aware sports objective `J = q·e + risk·min(O)` is the right form. BTC5m's fair-free asymmetric adds were never shown positive. |
| 5 | Adaptive quoting and replenishment | `recovery_plan` `:2017` plus 5-min clock thresholds (t < 270 s, late-lock T = 60) | `PO.best_bid` `:309` (touch to 4 ticks, decay 0.5), `PO.retain` `:340` (hysteresis, replenish). Engine `:19155–19263` | **Sports version already exists**; the BTC5m clock rules are **not applicable** | Sports needs a game-phase clock, not a 5-min clock (`src/pmus_sports_phase.py`, `src/l5_sports_clock_study.py`). Prior replay: active generation (C) +$0.47 vs existing −$1.80 over ~45 market-hours. That is cents, CIs include 0. |
| 6 | Reward qualification and ACTUAL paid economics | none (BTC5m is not reward-eligible; rewards $0) | `src/pmus_reward_adjusted.py` (`payout_day` `:278`, `PAYOUT_FLOOR_USD` `:95`; account × UTC period-end day grouping), `src/pmus_sports_rewards.py`, `REWARD_CHECK`/`REWARD_LEDGER` in the engine | **Not applicable from BTC5m; sports-native** | Both resting sides score separately (a NO bid = a YES offer), so a two-sided win-win quote earns on both sides. It does not change the economics at our share (≈1e-6 of pool since 27 Nov). See §5. |
| 7 | External sportsbook fair value | none (fair inputs rejected; lane `p_up` loses to the PMUS mid) | `src/pmus_devig.py` (`band` `:95`, `conservative` `:128`, multiplicative vs Shin), `pmus_sports_sharp.py`, `pmus_sports_live_fair.py`, intl/Kalshi via `_intl_check` `:5425` | **Not applicable from BTC5m; sports-native** | Measured: Δ Brier vs the US mid is +0.00001 [−0.00011, +0.00013] (134 markets) and +0.00006 on tennis. The external edge predicts the 30 s markout (slope +1.09 [+0.23, +1.40], corr 0.70) but is noise at settlement. Use it only as a refuse/confirm gate on entry. |
| 8 | Controlled residual inventory management | `recovery_plan` `:2017` (maker recovery: R1 +$0.080, EV ≈ 0 at mid, "directional luck") | $1 joint residual cap (`best_bid_qty` `:18947`), campaign caps, `src/pmus_sports_recovery.py`, `RECOVERY_TAKER` (default off) | **Caps reusable as they are; BTC5m recovery not worth porting** | The residual is the losing side in both venues (§3, §4). The bound is the cap, not a repair rule. |

## 3. Executable win-win opportunity by sport (REPLAY)

### Method (`scripts/l5_sports_eval/winwin_opportunity.py`)

PMUS is one binary book: NO is bought by selling YES.

- **Entries.** Every 60 s, on both sides:
  - **Taker** at the displayed ask + 1 tick, full fee 0.0695·p(1−p) (no 70% rebate), with ≥ 5 contracts displayed;
  - **Maker** at the best bid, filled **only** if a later displayed opposite price trades through our level (YES bid x needs a later ask ≤ x − tick). Otherwise the maker entry is dropped after 10 min. No maker fill is invented.
- **Executable win-win.** A later sample where buying the opposite side as taker (displayed + 1 tick, full fee, depth ≥ 5) makes the pair cost < 1. Maker completion at pair ≤ 0.99 or ≤ 0.96 is counted only on a trade-through.
- **Horizons.** 300 s, 1800 s, or to the end of the recording. A horizon is censored if the recording is too short.
- **P&L (REPLAY, per contract).**
  - Never-locked legs: settlement − cost, using venue settlement where known (the settled column).
  - Otherwise: the last mid, used only for rs02 props/TT and 6 soccer markets.
- **t-statistics** are market-clustered.
- **Data.** Every recording is 3 s, except the evlog and rs02 rows:
  - CFB/NHL/NBA, 21 Nov;
  - CFB/CBB/AHL, 28 Nov;
  - NFL/NBA in-game, 22 Nov;
  - CBB/NFL/NHL pregame, 29 Nov;
  - ATP/ITF/esports in-play, 29 Nov and 2 Dec;
  - TT/ITF/NBA props, 2 Dec, at 45 s cadence (rs02);
  - the bot's production-log quote **event series** (evlog), 14–30 Nov. Evlog is irregular and logs on jumps, so it is biased toward large moves.

### Per-sport table (tape unless marked; taker entries; P(WW) at 5 min / 30 min / to end)

| Sport | Markets / mkt-h (settled) | Entries (to end) | P(exec. WW) taker | P(WW) maker (trade-through) | Med. lock c/ct | Window open, med / p90 s (to end) | Med. best pair 5 m → end | To end, c/ct: hold / take-first-WW / never-locked resid | Take − hold, c/ct (t), to end | Evidence |
|---|---|---|---|---|---|---|---|---|---|---|
| **NBA** | 6 / 11.0 (6) | 1,323 | 0.07 / 0.22 / 0.40 | 0.32 / 0.64 / 0.71 | 0.9–1.6 | 150 / 1,374 | 1.060 → 1.043 | −2.9 / −5.1 / −9.7 | −1.2 (−0.6) | thin: 6 games |
| NBA (evlog) | 9 / 3.8 | 450 | 0.20 / 0.74 / 0.50 | 0.32 / 0.84 / 0.56 | 1.5 | 197 / 1,642 | 1.033 → 0.994 | −3.1 / −3.1 / −8.5 | −0.6 (−0.5) | event series |
| **NFL** | 12 / 24.7 (12) | 2,959 | 0.15 / 0.32 / 0.43 | 0.34 / 0.65 / 0.72 | 1.0–1.2 | 153 / 1,683 | 1.034 → 1.014 | −1.7 / −5.1 / −10.4 | −2.1 (−1.5) | moderate (6 in-game + 6 pregame) |
| **NHL** (+AHL) | 11 / 27.8 (11) | 2,182 | 0.01 / 0.05 / 0.19 | 0.14 / 0.19 / 0.34 | 4.8–6.8 | 90 / 753 | 1.064 → 1.057 | −3.8 / −6.5 / −9.3 | −1.8 (−0.7) | moderate; mostly pregame, wide books |
| CFB | 97 / 260.7 (97) | 25,510 | 0.19 / 0.47 / 0.62 | 0.26 / 0.58 / 0.74 | 1.0–1.1 | 120 / 1,209 | 1.024 → 0.962 | −2.2 / −3.2 / −11.8 | −1.4 (−2.3) | good |
| CBB | 59 / 118.9 (59) | 13,534 | 0.13 / 0.37 / 0.61 | 0.28 / 0.60 / 0.71 | 1.6–1.7 | 120 / 935 | 1.048 → 0.938 | −2.7 / −4.1 / −14.5 | −1.4 (−2.0) | good |
| **Tennis** (ATP/ITF/UTR) | 31 / 22.1 (28) | 2,125 | 0.29 / 0.59 / 0.54 | 0.31 / 0.63 / 0.56 | 1.1–1.8 | 61 / 393 | 1.027 → 0.979 | −2.7 / −9.4 / −23.0 | −3.6 (−1.9) | moderate (2 sessions) |
| Tennis (evlog) | 49 / 63.2 (30) | 7,578 | 0.16 / 0.34 / 0.57 | 0.29 / 0.70 / 0.68 | 1.3–1.7 | 148 / 2,564 | 1.062 → 0.955 | −4.1 / −9.4 / −25.2 | −1.3 (−1.2) | event series |
| **Table tennis** | 5 / 1.9 (0) | 141 | 0.56 / – / 0.65 | 0.44 / – / 0.58 | ≈10.8 | 90 / 136 | 0.944 → 0.853 | −3.0 / −0.1 / −21.5 (marked) | +2.1 (+1.5) | **insufficient**: 45 s cadence, 1.9 h, no settlement |
| Table tennis (evlog) | 28 / 41.7 (21) | 5,021 | 0.10 / 0.11 / 0.50 | 0.50 / 0.12 / 0.68 | 2.4–2.6 | 29 / 314 | 1.065 → 0.994 | −4.3 / −5.3 / −14.0 | −0.4 (−0.3) | event series, biased |
| **Eligible props** (NBA player props, pregame) | 3 / 4.6 (0) | 402 | 0 / 0 / 0 | – (no maker fill) | – | – | 1.072 → 1.062 | −3.3 / −3.3 / −3.3 (marked) | 0 | **insufficient**: no live props tape |
| Esports | 7 / 5.7 (6) | 449 | 0.16 / 0.56 / 0.39 | 0.24 / 0.68 / 0.52 | 0.9–1.5 | 93 / 386 | 1.049 → 1.011 | −6.3 / −4.2 / −8.3 | – | thin |
| **ALL tape** | 236 / ≈482 | 49,187 | **0.16 / 0.41 / 0.57** | **0.27 / 0.59 / 0.71** | **1.2–1.3** | 120 / 1,056 | **1.034 → 0.973** | **−2.5 / −4.1 / −12.7** | **−1.6 (−3.8)** | |

Further detail:

- **Full tables** (maker rows, every horizon, the P(maker ≤ 0.99/0.96) columns): `reports/evidence/sports_winwin_20261205/tables.md`.
- **Paired take − hold differences:** `take_vs_hold.txt`.
  - Maker ALL to the end: −2.0 c/ct (t −3.9).
  - Maker completion at ≤ 0.96 vs hold: −2.7 (t −5.0).
- **Pocket check.** The only near-zero pocket is CFB **maker** entries held to settlement: −0.0 / +0.7 / −0.3 c/ct. That is spread capture roughly paying for trade-through adverse selection. Adding win-win completion makes it worse: −1.6 / −1.9 / −3.0 (t −2.8 / −2.2 / −3.6).

### Horizon vs BTC5m

| | BTC5m (LIVE, 107 windows) | Sports 5 min | Sports 30 min | Sports to end |
|---|---|---|---|---|
| Win-win reached | 88/106 windows with fills (83%); 66/74 current build | per entry: taker 16%, maker 27%; per 5-min block: taker 41%, maker 54% (`window_level_300s.txt`) | taker 41%, maker 59% | taker 57%, maker 71% |
| Size of the lock | +$0.285 combined peak floor over 49 locked windows (≈0.6¢ per window) | first executable lock ≈1.2¢/ct (≈1 tick) | 1.2¢/ct | 1.3¢/ct; best pair median 0.973 |
| Never-locked / residual | matched +$1.013 vs residual −$1.203; residual wins 0.66 of 1.86 implied (z −3.2); never-locked windows had no executable completion < 1.00 | resid −3.7¢/ct | −5.2¢/ct | −12.7¢/ct; 43% of taker entries never lock |
| Completing at first lock vs holding | stop-at-first-lock +$0.065 (t ≈ 0.5), placebo-equal | −0.5¢/ct (t −1.6) | −0.7 (t −1.4) | −1.6 (t −3.8) |

**Verdict.**
- The sports horizon gives **~2–3.5× more frequent executable win-win** than a 5-minute window. Lock size per contract stays at about one tick.
- Expectancy does **not** improve. It gets worse, because the legs that never lock are increasingly the ones that drifted against us.
- This is what a calibrated, martingale-like price predicts. Hitting P(lock) ≈ p/(p+δ) grows with time, while E[value] stays at minus the spread and fee.

## 4. Actual sports fills (venue / production logs)

| Source | Finding |
|---|---|
| 1,234 bot FILLs, 244 markets, 14–30 Nov (`origin/analysis/sports-one-sided-20261201`, `results_reconstruction.txt`) | pair edge **+$0.60** (A +4.83, B −9.30, C +5.07); residual **−$59.02**; 43 one-sided markets −$43.41. Profit markets: 98% paired, 96% both sides. Loss markets: 73% both sides. |
| Same fills vs later logged quotes (event series; `bot_fill_rows.jsonl`) | Share of fills ever seeing an executable taker WW: CFB 0.74 (357 fills), tennis 0.34 (83), table tennis 0.39 (51), NBA 0.33 (12), NHL 0.25 (4), NFL 0/1, esports 0.63 (35). Fills that never saw one and have a venue settlement ended at a median of **−0.39 (tennis, n 30), −0.41 (TT, n 25), −0.55 (NBA, n 3), −0.27 (CFB, n 5)** per contract vs entry. |
| 21 Nov–2 Dec settled (`analysis/l5/MORNING_REPORT_20261202.md` §4) | settled trading **−$23.05**: pair cash +$4.99, residuals −$29.20; PAID rewards +$2.31; net −$20.75; fees $0, rebates $0. MIN–POR (NBA, 2 Dec) settled −$0.668: pair cash ≈ +$0.05, residual −$0.7186. |
| RN1 gap (`analysis/l5/sports/RN1_GAP_AND_RESTRICTIONS_20261128.md`) | RN1 (historical, other venue): pairs +$869k at pair cost 0.9766; residual −2.1%, with the residual side winning 49.6% (not selected). Ours: residual −$54.59 on $57.76 of unpaired cost (−94.5%). Our completion rule (≤ 0.97) creates the selection. Bonereaper: taker, market P&L −$150k; profit is rebates. |

## 5. Reward economics (PAID only)

| Item | Amount | Source |
|---|---|---|
| **Total PAID** | **$25.10** (127 rows) = pre-bot Sept $7.04 (44) + bot-era $18.06 (83) | `analysis/l5/sports/REWARD_PAYOUT_GROUPING_20261202.md` §0/§1/§3; venue rows + `REWARD_CHECK` + `data/sports_evidence/account/reward_rows.csv` |
| Cash cross-check | 14–16 Nov rows credited $7.09 on 17 Nov; 17–18 Nov rows credited $8.66 on 19 Nov. Both exactly equal the PAID rows; SKIPPED excluded | same §1 |
| PAID by competition (first $24.09) | Setka UA $6.49, CS2 $3.26, ATP $2.84, Dota 2 $2.31, Setka MD $1.94, MLB $1.89, Serie A $1.30, Setka CZ $1.27, WTA $0.82, CFB $0.80, WTT $0.56, other $0.61. **Table tennis 43%, esports 23%; NBA/NHL/NFL $0** | `ACQUISITION_REWARD_ECONOMICS_20261130.md:178–183` |
| Payout rule (verified on 116/116 rows) | $1 minimum per **account × UTC day of period end**, all programmes pooled, no carry-over | `REWARD_PAYOUT_GROUPING_20261202.md` §0 |
| Scoring | DF^(ticks from best) × size; walk to target size; each side normalised; a NO bid scores as a YES offer; maxSpread uses the size-adjusted mid | `REWARD_SCORING_VALIDATION_20261202.md` §1 |
| Against trading | 14–18 Nov: $15.75 PAID vs −$45.07 trading. 21 Nov–2 Dec: +$2.31 vs −$23.05. **Every row since 27 Nov is SKIPPED** | `MORNING_REPORT_20261202.md` §4 |
| Outlook (MODELED) | about $0 ± $1/day after inventory cost at current caps. Live TT/ITF is the only place the reward is comparable to inventory cost ($0.12–0.57/match vs $0.25–0.9) | `REWARD_SCORING_VALIDATION_20261202.md` §0 |

**Implication for win-win.**
- A two-sided resting win-win quote is reward-compatible: both sides score.
- The categories that historically paid are table tennis and esports, and there no live fair exists. Intl clears at match start (`CAMPAIGN_DECISION_20261202.md`).
- They are also where the never-locked residual is largest (TT −14 to −21 c/ct).

## 6. Minimal next step (default off; nothing armed)

1. **Config only, existing code.** For any owner-authorized sports maker campaign:
   - `PMUS_L5_PAYOFF=1`
   - `PMUS_L5_PAYOFF_KEEP=1` (lock-preserve, ≡ BTC5m `…_LOCK_PRESERVE=YES`)
   - existing `$1` residual / `$12` market caps
   - `PMUS_L5_PAYOFF_ACTIVE` **off**, until item 2 exists. ACTIVE rests both sides, and nothing re-checks a locked floor across those orders.
2. **One small code port, default off** (e.g. `PMUS_L5_PAYOFF_LOCK_PROTECT=0`):
   - Copy `_ww_outcomes` and the `_lock_protect` vertex loop (BTC5m `:1455`, `:1515`) into `src/pmus_l5_payoff.py` as a pure `lock_protect(pos, cost, resting, pending, want)`, with `WW_MAX_RESTING=8` fail-closed.
   - Call it from `PO.retain` and `_payoff_active_want` (`pmus_sports_two_sided.py:20136`, `:20166`) so that a locked position cancels or withholds any order that could lower the floor at any fill vertex.
   - **Validation:** the existing `sim_payoff.py` harness on the 28 Nov FIT / 22 Nov TEST split. Pass = no floor-lowering fill from an order placed while locked, and settled net ≥ ACTIVE without the port.
   - This is loss-reducing only.
3. **Do not port:**
   - `trajectory_*` dips or post-lock accumulation;
   - BTC5m `recovery_plan`;
   - BTC5m 5-min clock thresholds;
   - a taker "complete at first executable win-win" rule. It is negative vs hold in every well-sampled sport.

## 7. Missing evidence

- **Table tennis:** no continuous 3 s tape of live Setka/WTT matches with settlement. We have 5 markets at 45 s cadence, plus a log event series that is biased toward jumps. That is not enough to score TT, the category that earned 43% of PAID.
- **Eligible props:** only 3 NBA player-prop markets, pregame, 45 s cadence, no settlement. There is no live props tape, which is where the $500/period NBA live-props pool sits.
- **NBA:** 6 tape games (11 mkt-h). **NHL:** mostly pregame wide books. Both need in-game tapes with depth.
- **Reward eligibility per recorded market** was not joined. Programme catalogue snapshots exist only for 21 Nov, 27 Nov and 2 Dec. Per-market resting share at our size is unmeasured for live periods.
- **Maker fills:** the trade-through rule cannot credit queue-position fills at an unchanged touch, so maker results are a pessimistic bound. Prior queue-aware replays (`PAYOFF_OPTIMIZATION_20261203.md`) were also cents-level.
- **Not used:** `rec_mkts` (29 Nov spreads/totals/props) was a scratch recording and is not committed. The 22 Nov t22 depth is touch plus a 3-level sum only.

## Files

- Report: `reports/l5_sports_winwin_transfer_20261205.md`.
- Scripts: `scripts/l5_sports_eval/`
  - `winwin_opportunity.py`
  - `winwin_tables.py`
  - `take_vs_hold.py`
  - `window_level.py`
- Outputs: `reports/evidence/sports_winwin_20261205/`
  - `winwin_opportunity.json`
  - `tables.md`
  - `take_vs_hold.txt`
  - `window_level_300s.txt`
  - `entries.jsonl.gz` (all replay entries)
  - `bot_fill_rows.jsonl`
  - `run_output.txt`
- Reproduce. Extract the inputs read-only first:
  - `git archive origin/data/l5-sports-evidence data/sports_evidence`
  - `git archive origin/dev/l5-rc1 analysis/l5/sports/rc1_completion_20261203`
  - `git archive origin/analysis/sports-one-sided-20261201 analysis/sports/one_sided_20261201`

  Then run:

  ```
  python3 -I scripts/l5_sports_eval/winwin_opportunity.py --repo . --sev <x>/data/sports_evidence \
      --rc1 <x>/analysis/l5/sports/rc1_completion_20261203 --os <x>/analysis/sports/one_sided_20261201 \
      --out reports/evidence/sports_winwin_20261205
  ```

---

# Phase 2 (5 Dec 2026): whole-position floor protection and profit-funded accumulation

Research and design only. No Railway calls, no env reads, nothing under `src/` edited, nothing committed. Labels: **REPLAY** (stylised controller on recorded public books, conservative trade-through maker fills, settled at the real outcome), **PAID** (credited cash), **MODELED** (rates × replay size-time, never realized).

## P2.0 Bottom line

1. **KEEP=1 is the whole benefit; the BTC5m vertex check adds nothing on top of it in this controller shape.** On 218 settled markets (REPLAY):
   - **KEEP=0.5 (a):** 36 markets ever lock (16.5%); all 36 survive to settlement. The survived guarantee is $3.775 against a $4.382 peak. 29 fills placed while locked lowered the floor, by $1.505 in total. Settled −$9.713.
   - **KEEP=1 (b):** 35 lock (16.1%); all survive. Survived guarantee $3.617, equal to the peak (nothing given back). Zero floor-lowering fills. Settled −$9.618.
   - **(c) = b plus `_lock_protect` over every resting, pending-cancel and new order, fail-closed above 8:** identical to b, contract for contract. With one bid per side and per-step KEEP=1 re-validation, every vertex the check guards is already guarded. (c) only flags 6 pending-risk steps, i.e. cancels still in flight. It matters for multi-level ladders, hysteresis-retained bids and cancel latency, which is what the draft patch covers.
2. **Profit-funded accumulation does not pay.**
   - **s = leg EV (d_ev) permits exactly zero accumulation.** This holds at the replay AS (4.58c) and at the live AS (0.36c). It is structural: a leg of q at price p lowers the binding outcome by q·p ≈ 0.5q, while its surplus is q·(e − AS), a few cents a contract. A leg can never fund its own dip.
   - **s = f·w (d_f25, d_f50)** accumulates 7.0 and 12.4 contracts while locked. That lowers the survived guarantee by $0.23 and $0.40 versus b. Settled P&L does not improve: −$9.712 and −$9.666 versus −$9.618.
   - **H1 suggested d_f50 helps; H2 reverses it.** H1: d_f50 −4.405 vs b −4.487. H2: −5.262 vs −5.131.
3. **Every policy loses money, and none beats its random-drop placebo convincingly.** Over all markets, P(placebo ≥ policy) is 0.35 for b, 0.20 for d_f25 and 0.15 for d_f50. Floor protection saves locks, not P&L. The P&L is residual-driven: a resid −$8.2, pair −$1.5.
4. **Rewards (MODELED): accumulation does not move the $1/day floor.**
   - Live resting contract-hours rise only from 88.35 (b) to 89.73 (d_f50), +1.6%.
   - Modeled reward rises $0.052. The amount payable after the floor rises $0.034.
   - That increment falls only on 28 Nov, which clears $1 under every policy anyway. The near miss, 22 Nov at $0.983–0.985, stays below $1 under every policy.
   - The inventory cost of that accumulation: −$0.048 settled and −$0.40 of survived guarantee.
   - PAID stays $25.10 in total, with every row after 26 Nov SKIPPED.
5. **Draft patch written, not applied.**
   - File: `reports/evidence/sports_winwin_20261205/sports_lock_protect_draft.patch`.
   - Flag: `PMUS_L5_PAYOFF_LOCK_PROTECT`, default 0.
   - 15 new tests; 62/62 pass in a scratch copy, and the rest of `tests/test_pmus_*.py` is unchanged.
   - It is the only code change worth carrying, and it is loss-reducing only.

## P2.1 Method (`scripts/l5_sports_eval/floor_policy_sim.py`)

**Data.**
- The 236-market dataset of Phase 1, restricted to the **218 with a settlement**: CFB 97, CBB 59, tennis 27, NFL 12, NHL 11, NBA 6, esports 6.
- Split at the median first-sample time, 2026-11-28T17:58:37Z: **H1 108 markets / H2 110**.

**Controller (stylised ACTIVE payoff mode, one market at a time).**
- Every 15 s, one maker BUY per side at the touch.
- Sized by a float port of `PO.buy_plan`: `self_check()` disagrees with `src.pmus_l5_payoff.buy_plan` 0 times out of 3,000.
- RISK 0.05, HEDGE_MAX 0.02, clip 1 contract, step 0.01.
- Caps: $12 per market and $1 imbalance × price.
- Latency: place 1 s, cancel 5 s. A cancel-pending order can still fill.
- Fair: the intl mid when it is ≤ 10 s old with spread ≤ 0.05, else the PMUS mid.
- Admission haircut `AS_admit`: 0.005 in the operating case `as05`, the 3 Dec pre-registered pick.

**Fills.**
- Conservative trade-through only: a YES bid at x fills when a later ask ≤ x − tick; a NO bid at y fills when a later YES bid ≥ 1 − y + tick.
- Maker fee 0; the 70% API rebate is not counted.

**Policies.**

| Policy | Rule |
|---|---|
| a | KEEP=0.5. This is the current default. |
| b | KEEP=1. |
| c | b plus a port of BTC5m `_lock_protect`. Once locked, an order is kept only if the worst outcome over all 2^n fill states of {cancel-pending + in-flight, then this step's places, then resting by age} stays ≥ the locked w. Above 8 orders it fails closed. |
| d_ev | c with floor P = max(M, w − s), where M = min(w, 0.5c) and s = Σ q·max(fair − px − AS_s, 0). AS_s is the H1 30 s replay markout, **4.58c** (404 contracts). Sensitivity run: the live 30 s markout, **0.36c** (197 real fills). |
| d_f25 / d_f50 | The same with s = 0.25·w and 0.50·w. Fixed a priori; no fixed-dollar dip. |

**Placebo and labelling.**
- Placebo: policy a with each would-be fill dropped at random with probability p. p is matched per half so the contract count equals the target policy's. 20 seeds.
- "n/a" means the half-level drop rate is < 0.5%: the policy trades the same as a.
- "Survived guarantee" = the worst settlement outcome still ≥ 0 at the market's end, summed over markets that were ever locked. That is what the position actually guaranteed at settlement, not the peak.

## P2.2 Policy table, all 218 markets (REPLAY, `as05`)

| Policy | Contracts | Settled $ | Pair / resid $ | Locked / survived | Peak lock $ | Survived guarantee $ | Accumulated while locked (ct) | Floor-lowering fills (placed while locked) | Placebo mean [p10, p90] | P(placebo ≥ policy) |
|---|---|---|---|---|---|---|---|---|---|---|
| a KEEP=0.5 | 395.1 | **−9.713** | −1.51 / −8.20 | 36 / 36 | 4.382 | 3.775 | 12.2 | 29 ($1.505) | — | — |
| b KEEP=1 | 377.0 | **−9.618** | — | 35 / 35 | 3.617 | **3.617** | 0 | 0 | −9.82 [−11.04, −8.54] | 0.35 |
| c +lock_protect | 377.0 | −9.618 | — | 35 / 35 | 3.617 | 3.617 | 0 | 0 | as b | 0.35 |
| d_ev | 377.0 | −9.618 | — | 35 / 35 | 3.617 | 3.617 | **0** | 0 | as b | 0.35 |
| d_f25 | 384.0 | −9.712 | — | 35 / 35 | — | 3.383 | 7.0 | 23 ($0.858) | −10.10 | 0.20 |
| d_f50 | 389.4 | −9.666 | — | 35 / 35 | — | 3.219 | 12.4 | 24 ($1.677) | −10.14 | 0.15 |

**Notes on the table.**
- **P(executable win-win, survived to settlement) ≈ 0.16 per market** in this controller (35–36 of 218), not the 0.71 per entry of Phase 1 §3. The controller is limited by the $1 imbalance cap, the 1-contract clip, 15 s steps and trade-through fills.
- **Lock size:** about **$0.10 per locked market** (a $0.105, b $0.103). The d_f50 survived guarantee falls to $0.092.
- **Lost locks are zero under every policy.** Sports books do not swing a held lock negative the way the 5-min BTC book did, because KEEP=0.5 only gives back half. The loss is a *smaller* lock, not a lost one.
- **Pending-risk steps** (cancels or in-flight orders that could lower the floor): c 6, d_ev 9 (23 in the live-AS run), d_f 6. There were no forced protect cancels.

**Measured-AS config** (`floor_policy_measured.json`, AS_admit = 4.58c).
- The controller barely trades: 26 contracts, settled −$3.395.
- 2 locks, survived guarantee $0.425.
- Identical across all policies.
- The replay-measured AS is partly an artifact of the trade-through rule: a trade-through fill is adverse by construction. The live 30 s markout was −0.36c on 197 real fills, so `as05` is the operating case.

## P2.3 Splits (REPLAY, `as05`, settled $; survived guarantee in brackets)

| Group (markets) | a | b = c = d_ev | d_f25 | d_f50 | b placebo, P(pl ≥ b) |
|---|---|---|---|---|---|
| **H1** (108) | −4.891 [1.965] | −4.487 [2.045] | −4.520 [1.872] | **−4.405** [1.777] | −5.00, 0.25 |
| **H2** (110) | −4.822 [1.810] | −5.131 [1.572] | −5.192 [1.511] | −5.262 [1.441] | n/a (b trades the same as a) |
| CFB (97) | −4.548 [2.140] | −4.169 [2.195] | −4.117 [2.108] | −3.933 [2.081] | −4.89, 0.20 |
| CBB (59) | −3.517 [1.048] | −3.678 [1.132] | −3.801 [1.009] | −3.914 [0.896] | −3.31, **1.00** |
| tennis (27, all H2) | +0.288 [0.587] | +0.721 [0.290] | +0.697 [0.267] | +0.672 [0.241] | n/a |
| NFL (12) | −0.672 | −0.672 | −0.672 | −0.672 | no locks |
| NHL (11) | −0.620 | −0.620 | −0.620 | −0.620 | no locks |
| NBA (6) | −0.060 | −0.060 | −0.060 | −0.060 | no locks |
| esports (6, all H2) | −0.584 | −1.139 | −1.139 | −1.139 | n/a |

**Reading the splits.**
- **KEEP=1 is consistent in what it is for.** The survived guarantee always equals the peak, and it removes every floor-lowering fill.
- **Its P&L effect is sign-unstable:**
  - +$0.40 in H1 and −$0.31 in H2;
  - better in CFB and tennis, worse in CBB and esports;
  - in CBB it is worse than *every* random-drop seed.
  - There is no basis to call it profitable; call it variance and lock control.
- **d_f50 looked best in H1** (P(placebo ≥) = 0.05 there). **It is the worst policy in H2.** The f fractions were fixed in advance and nothing was tuned on H2; this is the out-of-sample failure the rule exists to catch.

## P2.4 Profit-funded accumulation: answers

| Question | d_ev (s = leg EV net of fee and AS) | d_f25 | d_f50 |
|---|---|---|---|
| Accumulation permitted (contracts placed and filled while locked) | **0** (AS 4.58c and AS 0.36c) | 7.0 | 12.4 |
| End guarantee (survived) vs b $3.617 | $3.617 (=) | $3.383 (−$0.23) | $3.219 (−$0.40) |
| Settled vs b −$9.618 | = | −$0.094 | −$0.048 |
| Placebo, P(placebo ≥ policy) | as b, 0.35 | 0.20 | 0.15 |

- **d_ev is b by construction.** A locked position's floor-binding outcome drops by q·px for every contract bought on the other side. The leg's own surplus is q·(e − AS), where e is a few cents and px is roughly 0.3–0.7. For P = w − s to admit the leg we would need e − AS ≥ px, which never happens.
- **Fixed-fraction funding (d_f)** simply converts locked guarantee into residual exposure at about 3c of guarantee per contract. It does not earn it back.

## P2.5 Rewards (MODELED; PAID unchanged)

**How the model works.**
- Rates are observed venue $ per resting contract-hour on live periods: CFB 0.057, tennis 0.041, esports 0.068, NHL 0.005, NBA ~1e-6, TT live 1.28.
- CBB, NFL and soccer have no rate: 23.7 live contract-hours carry no rate.
- Rates are applied to the replay's live-period resting contract-hours, summed per UTC day.
- A day is payable only when its total is ≥ $1. The rule is $1 per account × UTC day, all programmes pooled, no carry-over.

| UTC day (markets) | a | b | d_f25 | d_f50 | settled b (REPLAY) |
|---|---|---|---|---|---|
| 21 Nov (32) | 0.547 (9.9 ch) | 0.513 | 0.521 | 0.525 | −1.98 |
| 22 Nov (41) | 0.981 (18.2 ch) | 0.983 | 0.984 | **0.985** | +0.12 |
| 28 Nov (85) | **1.390** (51.5 ch) | **1.355** | **1.377** | **1.389** | −7.34 |
| 29 Nov (57) | 0.502 (10.0 ch) | 0.503 | 0.505 | 0.507 | −0.15 |
| 2 Dec (3) | 0.006 | 0.006 | 0.006 | 0.006 | −0.27 |
| **Payable after floor** | **$1.390** (1 of 5 days) | $1.355 | $1.377 | $1.389 | −$9.62 |

**Answer.** Longer accumulation adds +1.4 contract-hours, +1.6% of qualifying size-time. That is +$0.052 modeled and +$0.034 payable, only on a day that already clears.
- It does not lift any day over $1. The closest day, 22 Nov, stays $0.015 short under every policy.
- The inventory cost is −$0.048 settled and −$0.40 of survived guarantee.
- **At current caps the qualifying size is set by the 1-contract clip and the $1 imbalance cap, not by how long inventory is held.** At $0.041–0.057 per contract-hour, a single day needs 17.5–24.4 live resting contract-hours just to reach $1. Even the best day (28 Nov, 85 markets) was −$7.34 settled against $1.36 modeled.
- PAID stays $25.10 in total ($18.06 bot-era), with every row after 26 Nov SKIPPED (Phase 1 §5). The only category where reward rivals inventory cost is live table tennis, and there is no TT tape in this dataset.

## P2.6 Draft patch (not applied)

**`reports/evidence/sports_winwin_20261205/sports_lock_protect_draft.patch`**
- Base `b9ccb1414`. `git apply --check` is clean against the current working tree; it was not applied.

**`src/pmus_l5_payoff.py` (pure).**
- `LOCK_MAX_ORDERS = 8`.
- `worst_any_fill(pos, cost, orders)`: the 2^n vertex enumeration, ported from `_ww_outcomes`; returns None above 8.
- `locked_floor`: the current worst outcome when locked > 0, i.e. KEEP=1.
- `lock_protect(must, places, resting)`: a greedy port of `_lock_protect`, places first, then resting oldest first. It sets `pending_risk` when must-fill orders alone break the floor, in which case everything is withheld or cancelled.
- `lock_protect_qty`: the largest lock-safe size. It uses exact bisection, which is valid because the worst outcome is concave in q.
- `PO.retain(..., protect_orders=None)`: once locked, a resting bid not safe against `protect_orders` returns `keep: False, why: lock_protect`, or `lock_protect_unsupported` above 8. With `None` the behaviour is unchanged.

**`src/pmus_sports_two_sided.py`.**
- Adds `L5_PAYOFF_LOCK_PROTECT` (`PMUS_L5_PAYOFF_LOCK_PROTECT`, default 0).
- `_payoff_lock_orders` collects every order that can still fill:
  - open orders, which include cancel-pending because a sent cancel stays `open` until confirmed;
  - SELLs, mapped to a BUY of the other side at 1 − px (PMUS netting);
  - in-flight / uncertain reservations.
- `_payoff_retain` checks the resting bid against older orders and reservations *before* the `at_best` shortcut, then cancels with `payoff:lock_protect`.
- `_payoff_active_want` shrinks or withholds the new bid against all orders plus the other side's planned bid. Pending risk, more than 8 orders, or an error all fail closed.
- Both log `PAYOFF_LOCK_PROTECT` and change nothing while unlocked.

**Tests.**
- 8 pure tests in `tests/test_pmus_l5_payoff.py`, including one proving the enumeration equals a two-vertex closed form and that no partial fill is worse.
- 7 engine tests in `tests/test_pmus_l5_payoff_engine.py`: default off, shrink, cancel-pending, reservations, more than 8, unlocked no-op, retain at best, SELL mapping.
- Scratch copy: **62/62 payoff tests pass.** The full `tests/test_pmus_*.py` failure set is identical with and without the patch: 123 environment-only failures in an archive copy that has no `scripts/` or Dockerfile.

**Design note.** For BUY-only orders the 2^n enumeration collapses to two vertices: each outcome is worst when every order on the *other* side fills and none on its own. The 8-order fail-closed cap is kept for parity with BTC5m. It could safely be replaced by the O(n) closed form, which the test already pins.

**Scope.** The patch protects ACTIVE payoff bids only. Legacy best-bid / ladder bids sized by `_payoff_qty` still use `buy_plan` with KEEP, so set `PMUS_L5_PAYOFF_KEEP=1`. Those bids appear in the protection set of ACTIVE bids, but are not themselves cancelled by it.

## P2.7 Caveats

- **The controller is stylised.** One touch bid per side and no queue position, `QUEUE_TICKS` or multi-level ladder. That is exactly why c ≡ b; the engine's ladder and hysteresis are where the patch would bind.
- **Fills are trade-through only.** That is pessimistic for maker P&L, and the replay AS of 4.58c is partly produced by that rule. Live markout was −0.36c (197 fills).
- **Reward rates are category-level observed $/contract-hour.** Per-market eligibility (max spread, min size) at our size was not joined. CBB/NFL/soccer resting time earns $0 in the model.
- **No table tennis or live props tape.** Those are the categories where Phase 1 found reward economics closest to inventory cost.

**Recommendation.** Unchanged from Phase 1 §6, now with evidence:
- set `PMUS_L5_PAYOFF_KEEP=1`;
- consider the default-off patch only before re-enabling `PMUS_L5_PAYOFF_ACTIVE`;
- **do not** implement profit-funded accumulation in any form tested here.

## P2.8 Files

- Script: `scripts/l5_sports_eval/floor_policy_sim.py`. It adds `--as-admit` and `--as-surplus`.
- Outputs: `reports/evidence/sports_winwin_20261205/phase2/`
  - `floor_policy_{as05,measured,as05_liveAS}.json` (params, tables with placebo, MODELED reward by UTC day)
  - `floor_policy_markets_*.jsonl.gz` (per-market rows)
  - `run_*.txt`
  - `summary.txt`
- Patch: `reports/evidence/sports_winwin_20261205/sports_lock_protect_draft.patch`.
- Reproduce, with the inputs extracted as in Phase 1:

  ```
  python3 -I scripts/l5_sports_eval/floor_policy_sim.py --repo . --sev <x>/data/sports_evidence \
      --rc1 <x>/analysis/l5/sports/rc1_completion_20261203 --os <x>/analysis/sports/one_sided_20261201 \
      --out reports/evidence/sports_winwin_20261205/phase2 --tag as05 --as-admit 0.005 [--as-surplus 0.0036]
  ```

  Runtime is about 75 s on 4 processes.

---

# Phase 3 (5 Dec 2026): reward eligibility join, reward-aware maker accumulation, KEEP=1 audit

Research only. No Railway calls, no env reads, nothing under `src/` edited, nothing committed by me.

Labels:
- **PAID**: a venue row with status PAID (money).
- **SKIPPED / PENDING**: venue rows that are not money.
- **MODELED**: arithmetic; never money.
- **REPLAY**: recorded public books, conservative trade-through maker fills, settled at the real outcome.

## P3.0 Bottom line

1. **The eligibility join changes the reward picture, and it is worse than Phase 2 assumed.**
   - From 22–30 Nov, our live orders rested in **177 catalogue-eligible markets**.
   - **146 of them (82%) produced no venue row at all**: 70.7 live and 90.3 pregame contract-hours.
   - The 14–18 Nov-fitted rate MODELS $3.58 for those 146 markets; the venue computed **$0**.
   - On the 31 markets that did get rows, the same fitted rate matches the venue closely: MODELED $1.97 vs computed $2.03 (PAID $1.01 + SKIPPED $1.02).
   - **So the fitted rates are right where we were paid, and badly wrong for most eligible markets.** CFB is 0/26 markets. ATP is $0.01 against $1.26 modeled.
   - The unexplained residual is $3.58 MODELED. It is not imputed away.
2. **The 1-contract clip does not block qualification.**
   - The venue has no per-trader minimum. Target Size is an aggregate book threshold, "not a per-person cap", and a touch order is always inside the walk.
   - What the clip does is make the share tiny: 1 contract against a median live touch of 9,678 (CFB), 6,565 (ATP), 18,413 (NHL), 55,580 (NFL), 185,261 (NBA).
   - **The binding size constraint is the $1 one-sided imbalance cap**, which allows about $1/px of resting size per side. The $12 market cap binds second.
3. **Reward-aware maker accumulation loses at every size, and its reward is negligible once calibrated (REPLAY + MODELED, 218 markets).**
   - The policy: both sides at the touch, edge-gated (fair − px − 0.5c ≥ 0), no forced pairing.
   - R1 (clip 1): settled **−$40.37**. RC (cap-limited size, 6.7× the qualifying size-time): **−$45.32**.
   - Calibrated reward is **$0.08** (R1) and **$0.33** (RC). After the $1/day floor, $0 is payable on every UTC day.
   - The uncalibrated 14–18 Nov rate would claim $8.16 and $56.64, almost all of it CFB, which the late-Nov evidence prices at $0.
   - **Correction to Phase 2:** its MODELED $1.36–1.39 on 28 Nov used the same fitted rates. Calibrated, it is ≈ $0.
4. **KEEP=1 is not a whole-position lock guard in the real engine (no).**
   - It checks new admissions only, against same-side orders.
   - The only re-check of resting orders is the ACTIVE retain, and that judges each bid alone.
   - Legacy and ladder bids and the progressive ladder are never re-checked after a lock forms. Three concrete counterexamples are in §P3.4.
   - The fix is exactly a **per-side budget**: Σ q·p over every fillable order on side s ≤ O_other − w.
5. **Lock-and-grow (floor = w once w ≥ $0.01) can run alongside qualifying quotes.**
   - It keeps **84%** of R1's eligible live size-time (133.6 of 159.3 contract-hours) and about 100% at RC.
   - It **doubles the surviving guarantee**: 48 locks / $9.30 vs 17 / $4.59 at R1.
   - Its settled gain (−$33.64 vs −$40.37) is no better than random thinning (placebo −$34.37, P = 0.50).
   - The full BTC5m trajectory floor (w − $0.02 below M) instead removes **93%** of the size-time, because it blocks every opening leg.

## P3.1 Reward eligibility join (`scripts/l5_sports_eval/reward_join.py`)

**Programme catalogues joined** (`phase3/catalogue_index.json`):
- 27 Nov `/v1/incentives` active list (100 markets);
- 27 Nov slate (`slate_books_programmes`);
- 28 Nov rewards page (207 programmes with symbol lists);
- 2 Dec slate (1,503 markets, 785 with a programme);
- the bot's own `reward_program` log lines (c05/c06/c12/c13/c14);
- `rows_116.csv` confirmed programmes.

**Eligibility basis per market**, recorded per row and never imputed:

| Basis | Meaning |
|---|---|
| OBSERVED | the slug is listed in one of the catalogues above |
| PRIOR_INFERRED | the 2 Dec grouping study inferred the programme |
| FAMILY_INFERRED | the league has a moneyline programme, but this slug was never listed |
| NOT_LISTED_28NOV | dated 27–29 Nov and absent from the 28 Nov page, although the page lists the family's programmes |
| NONE | no programme in any catalogue (CBB, AHL, Davis Cup) |

**Min size and spread.**
- No per-trader minimum exists. Our order scores if its side reaches Target Size and the order lies inside the walk.
- Ticks behind best were logged only from c13 onward. In the eligible no-row markets with tick data (57), the median order sat **2 ticks** behind best and only **21.5%** of placements were at the touch. Markets with rows (only 3 have tick data): 1 tick and 31%.
- maxSpread is unset for every sports moneyline programme here except UTR ($0.06 live / $0.07 day_of). It is a test of the book, and we have no UTR books.

**Venue ledger by UTC period-end day (PAID / SKIPPED / PENDING).**

| UTC day | Rows | PAID $ | SKIPPED $ | PENDING $ | Rows whose orders are in the evidence |
|---|---|---|---|---|---|
| 14–18 Nov | 81 | 15.75 | 0.49 | — | 0 (production logs only; prior study) |
| 21 Nov | 2 | — | 0.04 | — | 0 |
| 22 Nov | 2 | 1.30 (Serie A team-win live) | — | — | 0 |
| 25 Nov | 6 | — | 0.15 | — | 6 |
| 26 Nov | 5 | 1.01 (doubles live) | — | — | 5 |
| 27 Nov | 9 | — | 0.44 | — | 9 |
| 28 Nov | 7 | — | 0.30 | — | 7 |
| 29 Nov | 1 | — | 0.01 | — | 1 |
| 30 Nov | 3 | — | 0.12 | — | 3 |
| 1 Dec | 2 | — | — | 0.03 (cs2 nti-dnt, an NBA prop) | 0 |
| **Bot era** | **118** | **18.06** | **1.55** | **0.03** | |

- **Every day after 26 Nov is SKIPPED** because its UTC total was under $1, so $0.87 was computed and not paid.
- Every one of those 20 rows has our orders in the evidence. Nothing is imputed for them.
- Total PAID including pre-bot rows stays **$25.10**.

**Our live orders, 22–30 Nov (189 markets), by join class.**

| Class | Markets | Live c-h | Pregame c-h | Venue computed $ | MODELED (14–18 Nov rate) $ |
|---|---|---|---|---|---|
| eligible + row | 31 | 14.8 | 63.9 | 2.03 (PAID 1.01, SKIPPED 1.02) | 1.97 |
| **eligible + NO row** | **146** | **70.7** | **90.3** | **0** | **3.58** |
| not eligible + no row | 12 | 2.5 | 10.3 | 0 | 0 |
| not eligible + row | 0 | — | — | — | — |

- No market classed ineligible ever received a row, so the catalogue join has no contradictions.

**Where the unexplained $3.58 sits** (eligible markets with no row; MODELED):

| League | Markets | Live c-h | MODELED $ |
|---|---|---|---|
| ATP | 34 | 29.2 | 1.21 |
| CFB | 26 | 17.3 | 0.98 |
| TT (setkameua) | 7 | 0.7 | 0.96 |
| TT (setkamecz) | 34 | 0.2 live / 31.8 pregame | 0.29 |
| NBA | 15 | 8.8 | 0 (no fitted rate) |
| NFL | 4 | 2.3 | 0 (no fitted rate) |
| NHL | 8 | 4.0 | 0.04 |
| UTR / WTA / soccer (EPL, La Liga, Serie A) | 18 | 8.0 | 0.10 |

**Plausible causes. Not proven: no book depth was recorded for these windows.**
- The side never reached Target Size. NFL is 625,000, NBA 75,000, CFB t1/t2 86,000–103,000.
- Our orders were behind the walk (median 2 ticks).
- The 14 Nov CFB series had larger pools than the late-Nov $15–30 tiers.

**Calibration** (venue-computed / MODELED, our own 22–30 Nov live orders): pooled **0.365**; CFB **0.000**; ATP **0.008**; NHL **0.136**; TT-UA 0.147; TT-CZ 0.386.

## P3.2 Reward-aware maker accumulation (`reward_maker_sim.py`, `reward_phase3_tables.py`; REPLAY + MODELED)

**Policy.**
- 15 s steps, one maker BUY per side at the touch.
- It rests only while fair − px − 0.5c ≥ 0. Fair is a fresh intl mid, else the PMUS mid.
- No hedge rule, no forced pairing, no taker.
- **Reward is not used for admission** (CLAUDE.md).
- Caps are unchanged: $12 per market and $1 one-sided imbalance, both counting resting orders.
- Sizes: R1 = 1 contract, R2 = 2, RC = the most the caps allow.

**Reward estimators.**
- **E** = 14–18 Nov fitted $/resting contract-hour on eligible live periods.
- **E_cal** = E × the league calibration ratio above.
- **S_med** = a first-principles upper bound: 0.5 × pool / period ÷ median touch, for 1 contract.
- The per-second touch-only S in `reward_maker.json` is kept but **not used**. In thin books it assumes Target Size is met, which cannot be checked, and it then claims $30–120 implausibly.

| Group | Policy | Contracts | Settled $ | Pair / resid $ | Eligible live c-h | E $ | E_cal $ | Placebo vs parent: mean, P(pl ≥ pol) |
|---|---|---|---|---|---|---|---|---|
| ALL | R1 | 1,290.5 | **−40.37** | +2.21 / −42.58 | 159.3 | 8.16 | **0.075** | vs RC: −44.59, 0.30 |
| ALL | R2 | 1,899.4 | −57.53 | | 256.6 | 13.16 | 0.127 | vs RC: −56.49, 0.60 |
| ALL | RC | 2,834.9 | **−45.32** | −19.13 / −26.19 | 1,066.2 | 56.64 | **0.328** | — |
| H1 | R1 / RC | 668.5 / 1,493.7 | −15.27 / −0.42 | | 106.3 / 841.1 | 5.38 / 45.59 | 0.005 / 0.029 | R1: 0.50 |
| H2 | R1 / RC | 622.0 / 1,341.2 | −25.10 / −44.91 | | 53.1 / 225.2 | 2.77 / 11.06 | 0.070 / 0.299 | R1: 0.30 |
| CFB (97) | R1 / RC | 688 / 1,567 | −16.17 / −13.09 | | 132.6 / 934.0 | 7.53 / 53.04 | **0 / 0** | R1: 0.45 |
| CBB (59) | R1 / RC | 316 / 691 | −13.93 / −19.24 | | 0 (no programme) | 0 | 0 | R1: 0.35 |
| Tennis (27, all H2) | R1 / RC | 199 / 362 | −2.09 / −3.67 | | 12.2 / 80.8 | 0.42 / 2.75 | 0.010 / 0.068 | R1: 0.25 |
| Esports (6) | R1 / RC | 23 / 67 | −0.95 / −0.48 | | 2.4 / 9.3 | 0.17 / 0.63 | 0.061 / 0.231 | R1: 0.75 |
| NFL (12) | R1 / RC | 28 / 93 | −4.11 / −3.70 | | 0.5 / 1.2 | 0 | 0 | |
| NHL (9) | R1 / RC | 6 / 16 | −0.10 / −2.21 | | 4.0 / 23.7 | 0.04 / 0.21 | 0.005 / 0.029 | |
| NBA (6) | R1 / RC | 30 / 39 | −3.02 / −2.94 | | 7.6 / 17.2 | 0 | 0 | |

**What the table shows.**
- **Calibrated reward is 0.2–0.7% of the inventory cost.** Payable after the $1/UTC-day floor is **$0 on every day for every policy**; the best day is RC on 29 Nov at $0.29.
- **Does size matter?** RC gives 6.7× the qualifying size-time for −$4.95 of settled P&L.
  - The sign flips by half: RC is +$14.85 better in H1 and −$19.81 worse in H2.
  - The extra calibrated reward is +$0.25.
  - So larger qualifying size buys variance, not reward.
- **R1 is much worse than Phase 2's b (−$9.62).** It has no `buy_plan` concentration weight and quotes both sides whenever the spread is at least 1 tick. The trade-through fill rule makes every fill adverse, so the inventory cost is a pessimistic bound. The live 30 s markout was −0.36c.

**S_med per contract-hour, 1 contract at a median touch** (live programme; Target Size assumed met):

| League | S_med $/c-h | Fitted 14–18 Nov $/c-h |
|---|---|---|
| CFB t1 / t2 | 0.00044 / 0.00022 | 0.057 |
| ATP | 0.0070 | 0.042 |
| NHL | 0.0038 | 0.009 |
| NFL | 0.00012 | — |
| NBA | 0.00003 | — |
| ITF | 0.038 (median touch 454) | 0.0072 |
| esports | 1.89 (touch ≈ 20) | 0.068 |

- The esports figure is only valid if a 20-contract touch book ever reaches the 7,500 Target Size. It probably does not; table tennis reaches its target only through stub levels at 0.01–0.08.

## P3.3 Priority sports: table tennis, tennis, props

- **Table tennis: no tape with settlement.**
  - The only full-depth TT books are 5 live matches at 45 s cadence (2 Dec, `reward_scoring_20261202/book_samples`).
  - From those, MODELED: **$0.01–0.17 per match** at clip 0.2 and **$0.12–0.57** at $1 per leg, against a MODELED inventory cost of **$0.22–1.75 per match** (`REWARD_SCORING_VALIDATION_20261202.md` §2).
  - Live TT is the one category whose fitted rate ($1.35/c-h, 14–18 Nov PAID) was large.
  - Late Nov, our TT orders were 96% pregame by contract-hours (day_of pool $5): 3.8 live vs 96.3 pregame c-h. Venue computed $0.49; MODELED $2.87.
  - **TT stays untested on settled replay.**
- **Tennis (ATP/ITF, 27 replay markets, all H2).**
  - The least-bad sport. R1 settled −$2.09; RC −$3.67.
  - ATP calibration is 0.008: 30.2 live c-h earned $0.01. ITF has no late-Nov orders.
- **Props: no live props tape at all.**
  - The only data are 3 pregame NBA props, at clip $0.006–0.021 per game MODELED.
  - The only prop reward row is 1 PENDING at $0.01 on 1 Dec.
- **Existing read-only feeds that would capture TT and props.** No new infrastructure is needed, and none was created. Current config was not checked: no Railway calls.
  - **`src/pmus_ws_evidence_recorder.py`** (service `pmus-ws-evidence-recorder`). It records the full book and trade tape, which is the depth needed to test Target Size.
    - It is narrowed by `PMUS_WS_LEAGUES` (default `mlb`; `all` = every league), `PMUS_WS_MARKETS` (pins) and `PMUS_WS_MAX_MARKETS` (cap 24).
    - `PMUS_WS_PREFIXES` defaults to empty, which includes props.
  - **`src/pmus_sports_live_collector.py`**, keyless.
    - It records BBO plus touch quantity, with `/v1/incentives` snapshots every 300 s.
    - It has an incentive auto-pin and at least 64 seats, props included.
    - It has touch only, no depth.
  - **Settlement for TT** needs the venue resolution rows, which the account audit already reads.

## P3.4 Does `PMUS_L5_PAYOFF_KEEP=1` protect the whole position in the real engine? **No.**

| Order class | Re-checked against a locked floor? | Evidence |
|---|---|---|
| New legacy / simple-profile bid | **Yes, at admission only.** `ahead` = same-side open orders (cancel-pending included) + same-side reservations + this pass's planned bids. The floor is keep × worst **after** `ahead`, not the current lock. | `pmus_sports_two_sided.py:19318`, `:20056–20066`; `pmus_l5_payoff.py:176`, `:220–228` |
| New ladder level (simple profile) | Admission only, with the levels kept earlier in the same pass as `ahead` | `:19127–19142` |
| Resting ladder / legacy bid after a lock forms | **No.** Reconcile keeps it by `lad["cancel"]`, depth, admission and pairing rules; no payoff call. | `:19172–19222` (`:19193`) |
| Progressive / levels / brain-plan ladder | **No payoff check at all.** That path returns before any payoff code. | `:19101–19105`; `_rn1_best_bid_ladder` `:20210–20567` |
| Resting ACTIVE bid | **Yes, but alone.** `PO.retain` → `buy_plan` without `ahead`. Only the first open bid per side is judged; others are cancelled. | `:19176–19185`, `:20158`; `pmus_l5_payoff.py:361` |
| New ACTIVE bid | `PO.best_bid` with `ahead=()`. Safe only because one bid per side is kept and a side with a reservation is skipped. | `:20127`, `:19257–19262` |
| Cancel-pending orders | Admission counts them (still `open`). The stale pass returns early while cancels are pending. They are never re-checked as resting. | `:19241` |
| In-flight reservations | Same-side reservations are counted at admission; ACTIVE skips a reserved side. | `:20061`, `:19259` |
| Partial fills | Covered: remaining quantity, and outcomes are linear in the filled fraction. | `:20056–20060` |

**Counterexamples** (run on the unmodified `src/pmus_l5_payoff.py`; `phase3/keep1_audit.txt`):
- **CE1.** YES 10 / NO 8 with cost $8.20 is unlocked (+1.80 / −0.20). A legacy YES bid 2 @ 0.45 rests.
  - A NO fill of 2 @ 0.40 locks the position at +1.00 / +1.00.
  - The resting YES then fills, and the outcomes become +2.10 / **+0.10**: $0.90 of the lock is lost.
  - If asked now, `buy_plan` at KEEP=1 would refuse that same bid (`protect_locked_profit`). But nothing asks.
- **CE2.** Locked +3 / +1. Two resting NO bids of 2 @ 0.60 each: `PO.retain` keeps each alone (`economics_unchanged`).
  - If both fill, the worst outcome is **0.60 < 1.00**: Σ q·p = 2.40 > budget 2.00.
- **CE3.** Locked +1 / +1, with a resting YES 3 @ 0.45 as `ahead`.
  - After `ahead` the position is *unlocked* (+2.65 / −0.35), so the floor is None and a new YES 1 @ 0.40 is planned.
  - At every fill the worst outcome is **−0.75**.

**What exact extra protection is needed (2-vertex reduction).** Each outcome is worst when every order on the *other* side fills and none on its own. So the lock w ≥ M holds at every fill state iff, **for each side s, Σ q·p over all fillable orders on s ≤ O_other(s) − w**. That includes resting, cancel-pending, in-flight, partial remainders, ladder levels and the new order.
- It is an O(n) per-side sum. Opposite-side orders never enter it, which is why Phase 2's (c) equalled (b).
- The Phase 2 draft patch enforces exactly this for ACTIVE bids, via `PO.retain(protect_orders=…)` and `_payoff_active_want`.
- To make KEEP=1 whole-position it would also need:
  1. the same budget applied to **resting legacy / ladder orders** in the reconcile (`:19172–19222`), and to the progressive ladder path;
  2. the floor taken from the **current** lock, not keep × worst after `ahead`.

## P3.5 Lock-and-grow while quoting qualifying liquidity (REPLAY + MODELED)

| Policy | Eligible live c-h (% of parent) | E_cal $ | Settled $ | Locks survived / guarantee $ | Placebo vs parent: mean, P |
|---|---|---|---|---|---|
| R1 | 159.3 | 0.075 | −40.37 | 17 / 4.59 | — |
| **R1+LG** (floor = w once w ≥ $0.01) | **133.6 (84%)** | 0.052 | **−33.64** | **48 / 9.30** | −34.37, 0.50 |
| R1+TF (BTC5m trajectory, dip $0.02 below M) | 11.0 (7%) | 0.004 | −1.13 | 0 / 0 | −1.26, 0.70 |
| RC | 1,066.2 | 0.328 | −45.32 | 7 / 3.73 | — |
| **RC+LG** | 1,066.2 (≈100%) | 0.328 | −46.21 | 8 / 4.48 | n/a (same contracts) |
| RC+TF | 17.3 (1.6%) | 0.005 | −1.13 | 0 / 0 | −0.89, 0.65 |

**By half and sport (R1+LG share of R1 size-time):** H1 81%, H2 90%; CFB 82%; tennis 100%; esports 65%.

**Reading.**
- Yes, the rule can run while quoting. Floor-safe quotes stay up: 84% of qualifying size-time survives at clip 1, and it does not bind at RC, because RC rarely locks.
- Locks survive about 3× more often.
- The settled improvement is explained by trading less: placebo P = 0.50.
- In 31 steps, orders placed before a lock could still breach it until the next decision (15 s) plus cancel latency (5 s). This is the same leakage class BTC5m reports as `pending_risk`.
- The full trajectory floor is unusable for quoting. From flat it allows $0.02 / px of opening size.

## P3.6 Files

All paths are relative to the repo root.

- Scripts in `scripts/l5_sports_eval/`:
  - `reward_join.py`
  - `reward_maker_sim.py`
  - `reward_phase3_tables.py`
  - `keep1_audit.py`
- Outputs in `reports/evidence/sports_winwin_20261205/phase3/`:
  - `catalogue_index.json`
  - `market_join.csv` (one row per market: eligibility basis, programme parameters, our orders, ticks, contract-hours, venue rows, MODELED)
  - `reward_join_summary.json`
  - `reward_maker.json`
  - `reward_maker_markets.jsonl.gz`
  - `tables.md`
  - `keep1_audit.txt`
  - `*_run.txt`
- Reproduce, with the inputs extracted as in Phase 1:

  ```
  python3 -I scripts/l5_sports_eval/reward_join.py --repo . --sev <x>/data/sports_evidence \
      --out reports/evidence/sports_winwin_20261205/phase3
  python3 -I scripts/l5_sports_eval/reward_maker_sim.py --repo . --sev <x>/data/sports_evidence \
      --rc1 <x>/analysis/l5/sports/rc1_completion_20261203 --os <x>/analysis/sports/one_sided_20261201 \
      --out reports/evidence/sports_winwin_20261205/phase3      # ~3 min, 4 processes
  python3 -I scripts/l5_sports_eval/reward_phase3_tables.py reports/evidence/sports_winwin_20261205/phase3
  python3 scripts/l5_sports_eval/keep1_audit.py
  ```

**Caveats.**
- Inventory cost uses the pessimistic trade-through fill rule.
- Reward calibration rests on 189 late-Nov markets. Leagues with no late-Nov orders (ITF, esports) use the pooled 0.365.
- Target Size attainment and depth behind the touch were not recorded for most windows.
- The replay has no table tennis or props.

---

# Phase 4 (5 Dec 2026): whole-position fillable-order floor for `PMUS_L5_PAYOFF_KEEP=1`

Research branch only.
- No deployment, no Railway calls, no env reads, nothing committed by me.
- Nothing BTC5m was touched: crypto markets are excluded from the guard.
- The replay ran at 14:20–14:26Z with `nice`, before the 15:00Z campaign.

Labels: **REPLAY** = recorded books, trade-through maker fills, settled at the real outcome. **MODELED** = arithmetic, never money. No PAID or SKIPPED rows are new in this phase.

## P4.0 Bottom line

- **The §P3.4 constraint is now implemented and wired into every order path. It is default-off and active only with `PMUS_L5_PAYOFF=1` and `PMUS_L5_PAYOFF_KEEP=1`.**
- **CE1, CE2 and CE3 fail on the unmodified engine and pass with the patch.**
- **A 600-case brute-force property holds:** with the patch, the minimum outcome over every fill subset is ≥ w.
- **Its negative control** (the same generator, judged as the unmodified engine judges resting orders) breaches.
- **An engine-level random test** of 40 locked markets on the levels ladder shows 0 breaches with KEEP=1. With KEEP unset (the unchanged engine) every one of them breaches.
- **No regression:** 3,409 / 3,409 tests pass in the 135 test files that import the engine or the payoff module, with KEEP unset.
- **Replay:**
  - R1+KP keeps **83%** of qualifying size-time and 49 locks ($9.10). Settled is **−$32.99** against −$40.37 without the floor.
  - The random-thinning placebo gives −$33.38, P = 0.45, so **the settled gain is explained by trading less**. The value is lock survival, not P&L.
  - RC+KP is effectively unchanged (100% of size-time).

## P4.1 Implementation (diff: `phase4/keep1_whole_floor.patch`, +206 lines, 0 removed)

**Pure helper:** `src/pmus_l5_payoff.py`, `whole_floor(pos, cost, orders, keep=1, fees=0, new=None, step)` (with `_as_buy`).
- **Floor:** w_f = keep × the **current** worst outcome, while the position is locked with worst > 0. This is the same lock test as `buy_plan`, but it is never the post-queue level.
- **Constraint, per side s:** used[s] = Σ q·p over every fillable order on s ≤ O_other(s) − w_f.
  - "Fillable" means resting, cancel-pending (open until the venue confirms), in-flight / uncertain reservations, partial remainders, ladder levels, and a new order.
  - A SELL of s at p counts as a BUY of the other side at 1 − p.
  - Opposite-side orders never enter a side's sum.
- **Over budget:** cancellable orders on that side are cancelled **newest first**. Reservations have no id and cannot be cancelled; what is left over is reported as `breach`.
- **New orders:** `new_max_qty` and `new_ok` judge a new order against the **full** sum, cancel-pending orders included.

**Engine wiring** (`src/pmus_sports_two_sided.py`; all branches are behind `L5_PAYOFF`, then `_payoff_whole_on`):

| Path (Phase 3 evidence) | What the patch adds |
|---|---|
| Every resting order: legacy, simple ladder, progressive / levels ladder, ACTIVE (`:19172–19222`, `:19101–19105`, `:20210–20567`, `:19176–19185`) | `_payoff_whole_guard` runs at the top of `_rn1_best_bid`, before the taker, ladder and reconcile branches. It cancels newest first and ends the pass, the same way a stale cancel does. |
| New legacy / simple-ladder bids (`_payoff_qty`, `:20056–20066`) | Size is capped by `new_max_qty` against the current lock, including orders planned earlier in the pass. Reason `whole_floor`. |
| Any new order, including the progressive ladder's `place()` (`:20532`), ACTIVE bids (`:20158`), completions and exits | A backstop in `Engine.place()`: an order that does not fit is refused with `place_refused_payoff_floor`. |

**Gate.** `_payoff_whole_on` requires `L5_PAYOFF` and `config(env)["keep"] >= 1`, and the market must not be crypto.
- KEEP unset means 0.5, so the guard is off and behaviour is unchanged.
- With `L5_PAYOFF` off, nothing new is reached at all.
- An error logs `PAYOFF_ERROR` and keeps the engine's own decision, which is this module's existing convention.

**Known limits (not fixed, to keep the diff minimal).**
- **Latency.** A fill that forms the lock while an older order rests leaves that order fillable until the next pass plus the cancel latency. The replay counts this as "floor-at-risk steps", about 32 at R1.
- **SELL reservations.** In-flight reservations do not record `action`, so an in-flight SELL exit would be counted as a BUY. These are edge-taker IOC exits only.
- **Other controllers.** The `place()` backstop also applies to non-best-bid controllers whenever KEEP=1 is set.
- **Maker fees** are not added to q·p. The engine's payoff path already treats them as 0.

## P4.2 Tests (`tests/test_pmus_l5_payoff_whole_floor.py`, 10 tests)

| Test | Unmodified engine (HEAD `dda19a536`) | Patched |
|---|---|---|
| 3 helper tests (unlocked = no constraint; newest-first; opposite side ignored; SELL mapping; reservations count) | FAIL (no helper) | PASS |
| **CE1**: a bid placed before the lock; a NO fill locks +0.80 / +0.80 | **FAIL**: the YES 2 @ 0.48 stays resting; all-fill worst is −0.16 | PASS: cancelled |
| **CE2**: locked +3 / +1; two NO levels 2 @ 0.60 and 2 @ 0.59 (levels path) | **FAIL**: both kept; worst 0.62 < 1.00 | PASS: the newer level is cancelled, and the older one keeps its queue place |
| **CE3**: locked +1 / +1 with a resting YES 3 @ 0.45; new YES 1 @ 0.40 | **FAIL**: `_payoff_qty` sizes it at 1 | PASS: sized at 0 (`whole_floor`) and refused by `place()`. The next pass cancels the resting order, which breaches the current lock on its own. |
| Property: 600 random locked inventories × random resting / pending / ladder / partial / reservation / SELL orders, brute force over every fill subset; plus a random new order at `new_ok` and at `new_max_qty` | FAIL (no helper) | PASS (>300 checked cases, >50 needing cancels) |
| Negative control: the same generator, each order judged alone by `PO.retain` at KEEP=1 (the unmodified rule) | PASS (>20 breaches) | PASS (>20 breaches) |
| Engine property, levels ladder, 40 random locked markets, KEEP=1 | **FAIL: 40 / 40 breach** | PASS: 0 breaches, and orders that fit keep resting in ≥5 cases |
| Engine property, KEEP=0.5 (patch off) | PASS: breaches present | PASS: breaches present (unchanged) |

**Unmodified engine: 8 failed, 2 passed. Patched: 10 passed.**

**Regression, KEEP unset:**
- The 135 test files importing `pmus_sports_two_sided` or `pmus_l5_payoff`, including `test_pmus_l5_payoff.py`, `test_pmus_l5_payoff_engine.py`, `test_pmus_sports_two_sided.py` and `test_pmus_two_sided_ws_reliability.py`: **3,409 passed, 0 failed** on the patched tree.
- The same 3,409 on a HEAD copy: 3,402 passed. The 7 failures are environmental: that copy holds only `src/` and `tests/`, and those tests read `analysis/`, `deploy/` and `scripts/` files.

## P4.3 Replay with the patched floor (`scripts/l5_sports_eval/keep1_floor_replay.py`; REPLAY + MODELED)

**KP** is the engine patch's semantics in the Phase 3 replay:
- the floor is the current lock whenever w > 0;
- the per-side budget counts resting and cancel-pending orders;
- a new order that does not fit is **refused**, not shrunk.

**LG** is Phase 3's version: active once w ≥ $0.01, and new orders are shrunk to fit.

Same 218 markets, H1/H2 split at 2026-11-28T17:58:37Z, placebo = the parent with random fill drops matched on contracts per half, 20 seeds.

| Policy | Contracts | Settled REPLAY $ | Eligible live c-h (kept vs parent) | E_cal MODELED $ | Locks / guarantee $ | Floor-at-risk steps | Placebo mean, P(pl ≥ pol) |
|---|---|---|---|---|---|---|---|
| R1 (no floor) | 1,290.5 | −40.37 | 159.3 | 0.075 | 17 / 4.59 | — | — |
| R1+LG | 1,034.2 | −33.64 | 133.6 (84%) | 0.052 | 48 / 9.30 | 31 | −34.37, 0.50 |
| **R1+KP (patch)** | 1,019.3 | **−32.99** | **132.6 (83%)** | 0.052 | **49 / 9.10** | 32 | **−33.38, 0.45** |
| RC (no floor) | 2,834.9 | −45.32 | 1,066.2 | 0.328 | 7 / 3.73 | — | — |
| RC+LG | 2,833.4 | −46.21 | 1,066.2 (100%) | 0.328 | 8 / 4.48 | 2 | n/a (same contracts) |
| **RC+KP (patch)** | 2,827.8 | **−43.83** | 1,066.2 (100%) | 0.328 | 8 / 5.20 | 2 | n/a (same contracts) |

**R1+KP by half:**
- H1: −$10.97 vs −$15.27; 80% of size-time kept; placebo −$10.45, P = 0.40.
- H2: −$22.01 vs −$25.10; 90% kept; placebo −$22.92, P = 0.35.

**R1+KP by sport (size-time kept):** CFB 82%, tennis 100%, esports 65%, NHL 66%, NFL 93%.

**CBB** (no programme) is the only group where the floor beats its placebo: R1+KP −$5.76 vs −$11.06, P = 0.10. That is 59 markets, not significant, and not a reason to change anything.

**Reading.**
- The patched floor keeps the lock without shutting off qualifying quotes: 83% of eligible live size-time survives at clip 1, and about 100% at RC.
- Locks survive about 3× as often at R1.
- Settled P&L is no better than random thinning.
- The remaining floor-at-risk steps are the latency window. Orders placed before a lock can still fill in the 15 s until the next decision plus the 5 s cancel latency. A per-order guard cannot close this window; only faster re-checks on a fill can.
- No cap was changed or proposed: $12 per market and $1 imbalance are as before.

## P4.4 Files and reproduce

Changed or added:
- `src/pmus_l5_payoff.py` (+88)
- `src/pmus_sports_two_sided.py` (+118)
- `tests/test_pmus_l5_payoff_whole_floor.py`
- `scripts/l5_sports_eval/keep1_floor_replay.py`
- in `reports/evidence/sports_winwin_20261205/phase4/`:
  - `keep1_whole_floor.patch`
  - `keep1_floor_replay.json`
  - `keep1_floor_replay.md`
  - `keep1_floor_replay_run.txt`

Reproduce:

```
python3 -m pytest -q tests/test_pmus_l5_payoff_whole_floor.py
python3 -I scripts/l5_sports_eval/keep1_floor_replay.py --repo . --sev <x>/data/sports_evidence \
    --rc1 <x>/analysis/l5/sports/rc1_completion_20261203 --os <x>/analysis/sports/one_sided_20261201 \
    --p3 reports/evidence/sports_winwin_20261205/phase3 --out reports/evidence/sports_winwin_20261205/phase4 --procs 2
```
