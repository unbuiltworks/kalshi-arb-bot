# New brain vs our losing live campaigns: fill-by-fill counterfactual (2 Dec 2026)

Branch `analysis/l5-counterfactual-20261202`, from `dev/l5-hybrid-integ` @ `90b9ecbd9`. Analysis only.
No `src/` change, no order, no deploy, no Railway change. One read-only Railway `get-logs` query was made
(IND-CLE, 2 Dec 01:00–01:58Z, filtered to that market's decision lines; no heartbeat line was read or kept).

Labels:

| Label | Meaning |
|---|---|
| **SETTLED** | per fill, qty × (payout − px) at the venue settlement price. Pair cash and residual are both inside it |
| **SIMULATED (no invention)** | the same historical fills, with fills the new brain would not have had removed. Nothing is added |
| **MODELED** | anything that needs a fill or reward model. Kept apart from the no-invention figures |
| **Markout** | where the US book was 30 s / 300 s after a fill, per contract, side-oriented. Not realized |
| **PAID** | a venue reward row with status PAID. The only reward money |

Script, outputs and the IND-CLE extract: `analysis/l5/sports/counterfactual_20261202/`
(`counterfactual.py`, `output.md`, `result.json`, `fills_classified.csv` — one row per historical fill with its decision and reason).

---

## 0. Answer

1. **On the losing campaigns the new brain's gates change very little, and much of what they would remove is profitable hedges.**
   * Gates as recommended (trend block + averaging-down gate R = 0.01, 5 s + intl re-check + Kalshi-stale; reward ranking on):
     settled **−21.31 → −20.51** over 233 fills / 71 markets, **+0.81 [90% CI −0.27, +2.52]** by market bootstrap.
   * 13 non-hedge fills are avoided (6.7 contracts). Their settled P&L is **−3.26**, so avoiding them saves that.
     But 6 hedge fills (4.4 contracts, **+2.45** settled) are also lost. Each lost because the opening leg it would have paired was avoided.
   * **105 of 233 fills (149 contracts, −13.79 settled) cannot be evaluated.** The fair series was not logged.
     This includes **all of c07** (−12.42, the largest loss), which has ORDER/FILL rows only. It also includes c08 and most of c14's same-side adds.
2. **The reward-adjusted ranking would not have chosen a single different market.** Over 500 logged ranking passes, 0 candidates clear the verified $1 account × UTC-day floor at calibration 0.43, so 0 are promotable. Even with calibration 1.0 and uptime 1.0, 10 are promotable and 4 of the 500 passes reorder.
3. **The only large effect is the reward-adjusted allocation's depth cut (`PMUS_REWARD_ADJ_ALLOC`).**
   * The cut applies in a paying-programme market below the $1 floor with no proven trading edge: the ladder keeps level 0 only.
   * Settled moves −21.31 → **−17.28**, **+4.03 [−2.22, +11.07]**.
   * The gain comes entirely from trading less. In the four ladder campaigns contracts fall from 50.3 to 18.6. The **kept** contracts settle at −0.274 per contract, against −0.186 for everything those campaigns bought, so the kept contracts are worse.
4. **Rewards:** PAID is unchanged (**$1.01 → $1.01** in scope). MODELED rewards fall slightly: ALLOC removes 25% of resting contract-hours in c13/c14, on days that were already below the $1 floor.
5. **Selection quality (owner's question 2): the evidence says the new brain mainly trades less.**
   * It does not show better per-fill quality.
   * It does not show re-deployment of capital into better opportunities.
   * It does not show retained accumulation during genuine discounts.

   Per-contract settled is −0.077 old vs −0.077 kept. mk30 is −0.003 vs −0.002; mk300 is −0.019 vs −0.022. The avoided slice's 300 s markout is *better* than the kept slice's (+0.034 vs −0.022 per contract).

---

## 1. What was replayed, and how

**Universe.** Every venue fill of the bot's live campaigns in the evidence dataset (`data/l5-sports-evidence`, c02–c14), plus IND-CLE (d01, 1–2 Dec) and MIN-POR (d02, 2 Dec):

* 233 fills, 71 markets, all settled;
* old settled total −21.31.

That is the same table as `FAIR_FRESHNESS_AND_ADVERSE_SELECTION_20261202.md`. The ECONOMICS_RECONCILIATION total of −23.05 also includes the 22 Nov esports markets (−2.40), which are not in the evidence dataset. The 14–18 Nov trading (−45.07) has no fair series in any dataset and is not replayed.

**Rules applied, as code** (the actual functions, at each fill's order-placement time, with only information logged at or before it):

| Feature | How it is evaluated |
|---|---|
| Trend block (`PMUS_BEST_BID_ACQ_TREND`, defaults) | `pmus_directional_alloc.trend_state` on the logged (t, fair, book mid) history. Fair comes from `LIVE_FAIR` ok p, `BEST_BID_QUOTE.acq.fair_p`, `RN1_CANCEL.fair_mid` (age ≤ 15 s), `SHARP_SHADOW.fair_yes` (odds ≤ 15 s), the intl book in c04/c09/c10 tapes, and `FILL_MARKOUT.fair_before`. Book comes from BBQ, `jump_pause`, `SHARP_SHADOW`, `FILL_MARKOUT.book_before` and the US tapes. Blocks at placement, and at every later logged sample while the bid rested, up to 0.5 s before its fill. Hedges (side behind the other) are exempt, as in `_bb_admit`'s pairing rule. |
| Averaging-down gate (`_AVGDOWN_EDGE=0.01`, `_MAX_AGE_S=5`) | The `_bb_avgdown_gate` rule for a same-side bid below the held average: fair age ≤ 5 s and side fair − px ≥ 0.01 (maker fee 0, AS 0, min edge 0, as the MIN-POR profile). Fair age is taken from a sample ≤ 5 s before the decision. Otherwise it is back-dated from the next `RN1_CANCEL`'s logged intl `fair_age_s` when that same intl sample spans the decision. Otherwise it is "bracketed": the samples just before and after (each ≤ 40 s) give the same verdict. |
| Intl re-check (`PMUS_BEST_BID_INTL_RECHECK`) | A resting bid is cancelled when a fresh (≤ 5 s) logged fair inside its resting window puts side fair − px < 0. On MIN-POR the dedicated replay (`freshness_20261202/`) found 0 changes, and that result is used for d02. |
| Kalshi stale (`PMUS_LIVE_FAIR_KALSHI_STALE_S`) | It only *adds* quoting (fewer `live_fair_disagree` refusals), so it is MODELED only (§5). |
| Reward-adjusted rank / alloc | `pmus_reward_adjusted.apply_floor` / `rank` on rows rebuilt from every logged `RN1_SHARE_RANK` pass (§6). For the allocation, `level_count`'s outcome is applied to the ladder campaigns (§4). |
| MIN-POR (d02) | The existing replay `minpor_trend/minpor_trend_replay.py` (`run(cls, 'trend', avg_R=0.01)`, the documented trend + avg-down reference, −0.51), imported and classified per fill. |

**Fill model (no invention).**

* A kept fill fills exactly as observed. An avoided fill never fills.
* A hedge is capped at the counterfactual unpaired quantity: a hedge whose opening leg was avoided has nothing to pair and is removed.
* Nothing is added.

**UNEVALUABLE** means an input is missing; the reason is stated per fill. Such fills are counted as kept in the no-invention totals, and bounds are given in §3.

**"Engine-unknown" trend.** When the logged `LIVE_FAIR` cadence (one line every ~33 s while a market is stepped) shows the market had been stepped for less than 27 s before the order, the engine's own per-pass history also spans less than 60 s. The state is then `unknown`, which by design never blocks, and the fill is KEPT with reason `trend:unknown(engine)`.

---

## 2. Per campaign (SIMULATED, no invention; settled $)

"Gates" = trend + avg-down + intl re-check + rank. "+ALLOC" = gates plus the reward-adjusted allocation's depth cut (ladder campaigns only; §4).

| Campaign | Fills | KEPT | AVOIDED (+partial) | UNEVAL | Avoided contracts | Avoided fills' settled | Avoided good fills (settled > 0) | Settled old | Gates | Δ gates | +ALLOC | Δ +ALLOC |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| c02 RN1 replica | 4 | 2 | 0 | 2 | 0 | 0 | 0 | +0.35 | +0.35 | 0 | n/a | |
| c04 RN1 NFL+NBA | 8 | 4 | 0 | 4 | 0 | 0 | 0 | +0.54 | +0.54 | 0 | n/a | |
| c05 ATP in-play | 9 | 5 | 0 | 4 | 0 | 0 | 0 | +0.33 | +0.33 | 0 | n/a | |
| c06 ATP | 2 | 1 | 0 | 1 | 0 | 0 | 0 | +0.03 | +0.03 | 0 | n/a | |
| **c07 reward-net ladders** | 103 | 44 | 0 | **59** | 0 | 0 | 0 | **−12.42** | −12.42 | 0 | n/a | |
| **c08 reward economics v2** | 29 | 14 | 0 | **15** | 0 | 0 | 0 | **−1.52** | −1.52 | 0 | n/a | |
| c09 CFB | 8 | 2 | 4 | 2 | 4.0 | +0.17 | 2 (+1.00) | +0.235 | +0.06 | **−0.17** | n/a | |
| c10 CFB | 10 | 6 | 0 | 4 | 0 | 0 | 0 | +0.25 | +0.25 | 0 | n/a | |
| c11 Window A | 5 | 3 | 0 | 2 | 0 | 0 | 0 | +0.12 | +0.12 | 0 | n/a | |
| c12 NFL/NHL/NBA | 6 | 3 | 2 | 1 | 2.0 | +0.03 | 1 (+0.58) | +0.105 | +0.075 | −0.03 | n/a | |
| c13 best-bid 24 h | 5 | 2 | 0 | 3 | 0 | 0 | 0 | −0.09 | −0.09 | 0 | −0.09 | 0 |
| **c14 Configuration D** | 21 | 12 | 1 | 8 | 1.9 | −0.855 | 0 | **−7.15** | −6.30 | **+0.86** [0, +2.57] | −4.02 | **+3.14** [−2.98, +9.61] |
| **d01 IND-CLE** | 3 | 3 | 0 | 0 | 0 | 0 | 0 | **−1.42** | −1.42 | 0 | −0.99 | +0.43 |
| **d02 MIN-POR** | 20 | 8 | 10 (+2) | 0 | 3.2 | −0.16 | 3 (+0.87) | **−0.668** | −0.51 | **+0.16** | +0.002 | +0.67 |
| **Total** | 233 | 109 | 17 (+2) | 105 | 11.1 | **−0.81** | 6 (**+2.45**) | **−21.31** | **−20.51** | **+0.81** [−0.27, +2.52] | **−17.28** | **+4.03** [−2.22, +11.07] |

CIs are 90%, bootstrapped by market (10,000 draws). "n/a" means the allocation only acts on the favourite best-bid ladder (`_bb_ladder_plan`); those campaigns used RN1/two-sided paths.

### 2.1 What exactly changed, fill by fill (all non-KEPT, non-UNEVALUABLE fills)

| Campaign | Fill (UTC) | Side px qty | Role | Decision / reason | Settled |
|---|---|---|---|---|---|
| c09 | 28 Nov 18:08:33 cmich-ballst | NO 0.42 ×1 | reopen | AVOIDED: `fair_deteriorating` while resting | −0.42 |
| c09 | 18:08:33 | NO 0.41 ×1 | avg-down | AVOIDED: `fair_deteriorating` while resting | −0.41 |
| c09 | 18:08:44 / 18:09:34 | YES 0.53, 0.465 | hedges | AVOIDED: nothing left to pair | **+0.47, +0.535** |
| c12 | 30 Nov 00:24:43 den-tor | YES 0.55 ×1 | opening | AVOIDED: `fair_deteriorating` at placement | −0.55 |
| c12 | 00:27:12 | NO 0.42 ×1 | hedge | AVOIDED: nothing to pair | **+0.58** |
| c14 | 30 Nov 18:54:41 mylmat-mardom | NO 0.45 ×1.9 | avg-down | AVOIDED: `avgdown_stale_fair`. Intl fair 27.0 s at cancel, back-dated to 8.3 s at the decision (> 5 s) | −0.855 |
| d02 | 2 Dec MIN-POR (9 NO adds) | NO 0.54–0.64 ×0.2 | open/adds | AVOIDED: 4 `falling_deteriorating` at placement, 1 while resting, 4 avg-down gate | −1.03 |
| d02 | 3 YES hedges (slices) | YES 0.36–0.39 | hedges | AVOIDED or PARTIAL: hedge cap | **+0.87** |

In c09 and c12 the trend block removed a **completed, profitable pair** (+0.175 and +0.03 pair cash).

---

## 3. Owner items 1–2: avoided adverse fills vs avoided good fills; retained inventory

**Avoided (gates, no invention).**

| Slice | Fills | Contracts | Settled (avoided) | mk30 $ | mk300 $ | Settled per contract |
|---|---|---|---|---|---|---|
| Non-hedge fills avoided (adverse) | 13 | 6.70 | **−3.26** (saved) | −0.039 (n = 11) | +0.124 (n = 11) | −0.487 |
| Hedges lost with them (good) | 6 | 4.40 | **+2.45** (forgone) | −0.017 (n = 3) | +0.083 (n = 3) | +0.557 |
| **Net** | 19 | 11.1 | −0.81 → **+0.81 to P&L** | −0.056 | +0.206 | −0.073 |

* The avoided non-hedge fills were clear settlement losers. Their **markouts were not adverse at 300 s** (+2.6c per contract): the book recovered and the market then settled against them.
  The gates are therefore removing residual-side inventory (77% residual side), not short-horizon toxic flow.
* At 30 s the avoided slice is mildly adverse (−0.9c per contract vs −0.2c kept).

**Retained attractive inventory.**

* 81 kept fills settled positive (+49.04 gross on those fills). 41 kept fills had a positive 30 s markout.
* No profitable non-hedge fill was removed by a block. Every good fill lost was a hedge whose pair leg was blocked.
* **Same-side accumulation during a genuine discount: none to retain.**
  * Of the evaluable same-side adds, 4 were kept: 2 `rising`, 2 `engine-unknown`; settled −0.71, 1 winner.
  * No evaluated fill was in `falling_discount`.
  * Over all 3,617 in-window `rn1_open`/`rn1_extend` orders, the logged states were:
    * unknown 2,923;
    * flat 358;
    * rising 180;
    * **falling_discount 53**;
    * falling_stabilised 45;
    * falling_deteriorating 32;
    * fair_deteriorating 26.
  * With `_BASE_LEVELS` unset (the recommended config), a discount state adds **no** depth. So the trend feature only ever subtracts.

**Bounds on the UNEVALUABLE fills** (approximate; hedge interactions ignored).

* 105 non-hedge fills, −13.79 settled. Of these, 39 same-side adds (avg-down or add) settled **−11.20**: c07 −6.74, c14 −4.55, c08 −0.33, c11 +0.42.
* That −11.20 is the most any accumulation gate could have saved on them. That ceiling is reached only if every one were blocked; for the reasons below, the replay supports far less.
* The unevaluable c14 adds are of two kinds:
  * **jesflo-patalv**: 3 YES adds 29–33 s after the bot began stepping the market. The engine's history was 29–62 s, so the trend state was almost certainly `unknown`, which does not block.
  * **mylmat-mardom**: 3 NO avg-downs. The intl fair repeatedly aged to 25–34 s, and the bot's own `bb_no_fair` cancelled the ladder every ~13 s. The 5 s avg-down freshness rule very likely blocks them, but the decision-time age is not provable from the logs (settled −1.31).

---

## 4. Reward-adjusted allocation: the depth cut (SIMULATED, no invention)

**When it applies.** `pmus_reward_adjusted.level_count` keeps only ladder level 0 when all of these hold:

* the market has a paying programme;
* its row is fresh;
* its payout group's projection is below $1, so the marginal payable reward is 0;
* its trading edge is not known ≥ 0.

**Why it applied in our ladder campaigns.**

* In c14 every traded market had a programme: ATP/WTA live $184, table tennis live $17 / day-of $5.
* The 30 Nov `REWARD_LEDGER` projected $0.06 for the day. The 1 Dec groups were all below $1.
* `RN1_TF_SELECT` shows edge "unknown" for c14 candidates.

**Applied to the ladder campaigns.** Orders deeper than the first logged `BEST_BID_QUOTE.levels` entry would not have been placed: c14 levels [0, 1, 2, 3]; IND-CLE [1, 2, 3]; MIN-POR offset 1.

| Campaign | Contracts old → new | Settled old → new | Δ [90%] |
|---|---|---|---|
| c13 | 3.99 → 3.99 | −0.09 → −0.09 | 0 |
| c14 | 37.7 → 11.8 | −7.15 → −4.02 | +3.14 [−2.98, +9.61] (10 markets) |
| d01 IND-CLE | 3 → 2 | −1.42 → −0.99 | +0.43 (the 0.43 NO at level 2) |
| d02 MIN-POR | 5.6 → 0.8 | −0.668 → +0.002 | +0.67 (one game) |
| **All 71 markets** | 277.7 → 240.0 | −21.31 → **−17.28** | **+4.03 [−2.22, +11.07]** |

**Quality.**

* In the ladder campaigns, kept contracts settle at **−0.274 per contract**, against −0.186 for all contracts there.
* The depth-cut slice itself settled −0.091 per contract, with mk30 +1.6c and mk300 −5.5c (n = 18–19).
* **The allocation improves the total by holding 63% fewer contracts, not by picking better ones.**
* It also cuts resting contract-hours in c13/c14 by 25% (84.5 → 63.2), and so the reward-qualifying time with it.

**Caveats.**

* This assumes the held market's book row was fresh. The reward ledger reads it, but freshness at each pass is not logged.
* It assumes the trading edge stayed unknown or negative.
* The deeper-level definition (ticks behind the best bid > the first ladder level) is a reconstruction.

---

## 5. MODELED additions (separate from everything above)

**Kalshi-stale exemption.** It turns `live_fair_disagree` refusals into quoting passes. Modeled as one clip per refusal × the campaign's observed filled-contracts-per-ordered-contract × its observed settled per contract:

| Campaign | Refusals | Modeled contracts | Modeled settled |
|---|---|---|---|
| c12 | 67 | 0.33 | −0.19 |
| d01 IND-CLE | 11 | 6.6 (fill rate from 5 orders; weak) | −3.12 |
| d02 MIN-POR | 31 | 1.2 | −0.72 |

This is an upper bound on activity, because the exemption needs Kalshi unchanged ≥ N s **and** an intl move. At these campaigns' per-contract outcomes the added quoting is **negative**. It adds volume, not quality.

**Trend discount depth (`_BASE_LEVELS`).** Off in the recommended config, so 0 added orders. Had it been on, 53 logged `falling_discount` order instants would get the full ladder. No fill model for them was built: there is no queue or depth data for those markets (c04/c09/c10 tapes have 3 levels only).

**Reward-ranked replacement markets.** 0 (§6). There is nothing to model.

---

## 6. Market selection replay (owner item 5, re-deployment)

**Method.**

* Every logged `RN1_SHARE_RANK` pass (500 passes: c09 63, c10 45, c11 2, c12 131, c13 20, c14 239) is rebuilt as `pmus_reward_adjusted` rows from the logged per-candidate modelled reward of our own quote (`usd_per_hour`, pre-correction scorer) and capital.
* Then:
  * × assumed uptime 0.5 × calibration 0.43;
  * risk = the module's ASSUMED fills 0.5 per contract-h × 2 ticks;
  * projection over 3 h;
  * the verified grouping (account × UTC day; held markets in the group);
  * then the real `apply_floor` and `rank`.

| Variant | Rows ok | Floor met | Promotable | Passes whose order changes |
|---|---|---|---|---|
| Calibration 0.43, uptime 0.5 (as deployed) | 980 | **0** | **0** | **0 / 500** |
| Upper: calibration 1.0, uptime 1.0 | 980 | 28 | 10 | 4 / 500 |

* With realistic inputs, no candidate's modelled reward reaches the $1 account-day floor within its 3 h horizon. Payable is therefore 0, and the reward-adjusted EV equals −risk < 0.
* **The ranking leaves the existing order untouched.** The bot would have traded the same markets on every replayed day.
* Only the first 4 candidates per pass are logged. The others could not have been promoted unless their own row cleared the floor, which needs the same pool arithmetic.

**Reward rows (verified grouping).**

| | Old | New brain (gates) | New brain + ALLOC |
|---|---|---|---|
| In-scope rows (campaign markets) | 31 | 31 | 31 |
| PAID $ (the only money) | **1.01** (26 Nov UTC day; c07 markets) | 1.01 (c07 unevaluable, unchanged) | 1.01 |
| SKIPPED $ | 1.02 | 1.02 | 1.02 |
| Days reaching $1 | 26 Nov | 26 Nov | 26 Nov |
| c14 day 30 Nov: qualifying / resting contract-s | 28,481 / 57,113 (ledger) | ~same (−0.1% resting) | ≈ −25% resting |
| c14 30 Nov MODELED reward (ledger accrued $0.349 × 0.43 = $0.150) | $0.150 | $0.150 | ≈ $0.11–0.15 (deeper levels carry less DF weight) |

**Calibration.** Applied once: venue / estimate = 0.43 aggregate, on the ledger's theoretical accrual. Where venue rows exist, they are scaled by retained resting contract-seconds instead of being re-estimated.

**Result.** Rewards were below the floor on every affected day, so the new brain changes PAID by **$0**.

---

## 7. Expected net economics (old vs new)

| Item | Old | New brain (gates + rank) | + ALLOC | Label |
|---|---|---|---|---|
| Settled trading P&L, 233 fills | −21.31 | −20.51 (Δ +0.81 [−0.27, +2.52]) | −17.28 (Δ +4.03 [−2.22, +11.07]) | SIMULATED, no invention |
| of which pair cash | +4.84 | +4.58 | +4.44 | |
| of which residual | −26.15 | −25.08 | −21.73 | |
| Unpaired contracts at settlement | 83.8 | 81.5 | 59.7 | |
| Inventory bought ($) | 129.5 | 124.3 | 112.7 | |
| Settled per $ bought | −0.165 | −0.165 | −0.153 | |
| Rewards PAID (in scope) | 1.01 | 1.01 | 1.01 | PAID |
| Rewards MODELED (c14 day) | 0.15 | 0.15 | ~0.11–0.15 | MODELED, calibration 0.43, below the $1 floor → payable 0 |
| Kalshi-stale added quoting | – | −0.19 (c12), −0.72 (d02), −3.12 (d01, weak) | | MODELED upper bound, kept separate |
| Reward-ranked replacement markets | – | 0 | 0 | |

---

## 8. Selection-quality verdict (owner question 2)

**It mainly trades less.** The new brain is not shown to select better inventory.

| Measure (contract-weighted) | All historical | New brain kept | Avoided slice |
|---|---|---|---|
| Settled $ per contract | −0.077 | −0.077 | −0.073 |
| mk30 per contract | −0.003 (n = 98) | −0.002 (86) | −0.009 (14) |
| mk300 per contract | −0.019 (97) | −0.022 (85) | +0.034 (14) |
| Residual-side share of fills | 0.36 | 0.34 | 0.53 |
| Fills per active hour (c14 / d02) | 5.4 / 10.8 | 5.2 / 5.4 | |
| Resting contract-hours (c13 + c14) | 84.5 | 84.4 (gates), 63.2 (+ALLOC) | |
| Markets chosen differently | – | 0 of 500 passes | |

* **Per-fill quality.** The kept fills are no better per contract than the old fills, on settlement or on markout.
  * The gates remove residual-side same-side adds that later lost, which is the intended effect.
  * But they also remove the paired hedges, and the avoided slice's 300 s markout is better than the kept one.
* **Re-deployment.** None measurable.
  * The ranking promotes nothing.
  * The allocation is reduce-only by construction.
  * The trend feature adds no depth in the recommended config.
  * No freed capital is put anywhere else.
* **Accumulation in genuine discounts.** No historical fill fell in `falling_discount`, so nothing could be retained or added. The 53 such order instants were unfilled orders.
* **Where it helps.** Exposure shaping:
  * fewer unpaired contracts (83.8 → 81.5 with gates);
  * far fewer contracts with ALLOC;
  * a smaller worst case on MIN-POR (see TREND_ACCUMULATION §3).

  The settled improvement is within noise for the gates (CI includes 0). With ALLOC it is larger, but it comes from scale (CI also includes 0).

---

## 9. Gaps

1. **c07 (−12.42) and c08 (−1.52) are not evaluable.** They have no fair series (ORDER/FILL only; c08 has markouts only), and they are 65% of the evidence-set loss. A recovered fair tape for 24–28 Nov would be needed: a public intl price history or the bot's LIVE_FAIR, which was not logged then.
2. **Logged fair cadence is ~33 s (a 30 s throttle).** The engine samples every pass, so trend states are approximations. The 27 s "engine-unknown" rule has a 27–60 s grey zone (c14 jesflo adds).
3. **Decision-time fair age is not logged per order.** For averaging-down it is inferred (≤ 5 s sample, `RN1_CANCEL` back-dating, bracketing). 26 avg-down fills stay unevaluable (22 of them in c07/c08).
4. **The hedge model decides the sign** in c09, c12 and MIN-POR. A replacement hedge placed later is not invented. Under the pair-cap sensitivity MIN-POR turns worse (TREND_ACCUMULATION §3.2).
5. **ALLOC needs per-pass fresh book rows and an unknown or negative edge.** Neither is logged, and the deeper-level identification is reconstructed.
6. **Selection uses the pre-correction scorer's logged `usd_per_hour`** for the first 4 candidates only. No full candidate books exist for c12–c14.
7. **Engine-path mismatch.** The trend, avg-down and re-check rules are favourite-simple-profile gates. c02–c12 ran RN1/two-sided paths, so applying them there is a rule transplant. c14 was a non-simple best-bid ladder.
8. **14–18 Nov (−45.07 trading, $15.75 PAID) is not replayed.** There is no fair series.
9. **Kalshi-stale and discount-depth additions are MODELED** with crude fill rates. Queue position is unknown.

## 10. Reproduce

```
# from the repository root; CF_S = scratch with evid/ (data/l5-sports-evidence worktree),
# asel/indcle.jsonl, minpor/raw.jsonl + minpor/scripts/ (MIN-POR reconstruction)
CF_S=<scratch> python3 analysis/l5/sports/counterfactual_20261202/counterfactual.py
```
