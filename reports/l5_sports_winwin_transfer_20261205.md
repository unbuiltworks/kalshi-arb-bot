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
