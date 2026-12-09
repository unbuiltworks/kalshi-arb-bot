# Table-tennis / doubles reward history, and the reduce-only allocator (2 Dec 2026)

Branch `dev/l5-allocator-promote`, from `dev/l5-hybrid-integ` @ `a6d6875d5`.
No order, no credential, no Railway change, no deploy.

Sources used:

* Railway `get-logs`, read-only, sports bot. Quoted-phrase filters on `reward_program` lines only; no heartbeat line was read.
* Public `GET gateway.polymarket.us/v1/incentives` and `/v1/events`, ≤ 1 req/s.
* Repository recordings.

Labels: **PAID / SKIPPED** = venue reward rows (only PAID is money). **MODELED** = anything from a scorer or replay. **SETTLED** = historical fills at settlement.

Files:

* `tt_reward_history_20261202/`
  * `tt_history.py` writes `timeline.json` and `competition.json`.
  * `today_programmes_20261202.json`: the 2 Dec `/v1/incentives` read.
  * `logged_20261118_tt_shares.json`: share figures from 41 logged 18 Nov lines.
* `counterfactual_20261202/redistribute_replay.py` writes `redistribute_result.json`.
* `src/pmus_reward_adjusted.py`, `src/pmus_sports_two_sided.py`, `tests/test_pmus_reward_adj_redistribute.py`.

---

## Part 1 — Programme history (task 6)

### 1.1 Answer

**Every programme we were paid under is unchanged today, parameter for parameter.**

* Each is a single time period. Its `start` and `createdAt` are on 18 Oct (UTR: 8 Oct), and it has no `end`.
* Pool, target, DF and maxSpread are identical in every source:
  * the bot's own logs, 15 Nov → 30 Nov;
  * the 27 and 28 Nov snapshots;
  * today's API read.
* Log negation filters over 13 Nov – 2 Dec 18:00Z return **zero** `reward_program` lines whose pool or target differ from today's values:
  * TT live: pool ≠ 17, and target ≠ 4,800;
  * doubles live: pool ≠ 70, and target ≠ 4,000;
  * ITF live: target ≠ 7,500;
  * UTR live: target ≠ 500;
  * TT day-of: target ≠ 3,200.
  * The positive control (TT live, target = 4,800) returns lines.

**So the historical TT economics did not depend on a programme change, and none has happened.**

What changed is the **book**. On 18 Nov our ~5-contract quote, resting 3 ticks behind, was nearly alone inside the Target-Size walk. On today's books, the same quote earns about **1/16** of that share. Half of its sides now fall outside the walk entirely (§1.4).

**Verdict: the 18 Nov TT economics ($7.98 PAID; $2.46 per 100 resting contract-minutes) are not reproducible today at our size.**
* The parameters would allow it. Competition does not.
* Our own TT venue rows since 25 Nov already show this. Live paid $0.04 per 100 contract-minutes, and day-of paid $0.02–0.13: 20–60× below 18 Nov.

Doubles look different:
* the per-contract-minute rate held from 26 to 28 Nov ($0.60 / $0.39 / $0.88 per 100 contract-minutes);
* 27–28 Nov were SKIPPED only because the account × UTC-day total stayed under $1.

### 1.2 Per-programme timeline

`timeline.json` has the full data. "—" means not present in that snapshot.

| programId | Period | Pool $ | Target | DF | maxSpread | Effective (start / createdAt / end) | 10 Sep rec. | Logs 15–30 Nov | 27/28 Nov snap | **2 Dec API** |
|---|---|---|---|---|---|---|---|---|---|---|
| `table_tennis_moneyline_live_20261018` | live | 17 | 4,800 | 0.5 | none | 2026-10-18T18:00Z / 10-18T17:10:21Z / none | — (not yet created) | 17 / 4,800 / none on every line (15, 18, 30 Nov) | 17 / 4,800 / 0.5 | **17 / 4,800 / 0.5 / none** (40 markets) |
| `table_tennis_moneyline_day_of_20261018` | day_of | 5 | 3,200 | 0.5 | none | 2026-10-18T18:00Z / 10-18T17:10:20Z / none | — | target 3,200 on every line | 5 / 3,200 / 0.5 | **5 / 3,200 / 0.5** (40) |
| `doubles_moneyline_live_20261018` | live | 70 | 4,000 | 0.3 | none | 2026-10-18T18:00Z / 10-18T17:10:20Z / none | — | 70 / 4,000 on every line (15 Nov …) | 70 / 4,000 / 0.3 | **70 / 4,000 / 0.3** (13) |
| `doubles_moneyline_day_of_20261018` | day_of | 10 | 6,000 | 0.3 | none | as above | — | — | 10 / 6,000 / 0.3 | **10 / 6,000 / 0.3** |
| `itf_ml_live_20261018` | live | 52 | 7,500 | 0.5 | none | 2026-10-18T18:00Z / 10-18T17:10:20Z / none | — | target 7,500 on every line | 52 / 7,500 / 0.5 | **52 / 7,500 / 0.5** (46) |
| `itf_moneyline_dayof_20261018` | day_of | 12 | 7,500 | 0.35 | none | as above | — | — | 12 / 7,500 / 0.35 | **12 / 7,500 / 0.35** |
| `utr_moneyline_live_20261008` | live | 50 | 500 | 0.3 | **0.06** | 2026-10-08T16:00Z / 10-08T15:13:34Z / none | — | target 500 on every line | 50 / 500 / 0.3 / 0.06 | **50 / 500 / 0.3 / 0.06** (50) |
| `utr_moneyline_day_of_20261008` | day_of | 10 | 250 | 0.35 | **0.07** | as above | — | — | 10 / 250 / 0.35 / 0.07 | **10 / 250 / 0.35 / 0.07** |
| `setka_totals_live_20261018` / TT set-winner live / day_of | live / day_of | 8 / 4 / 2 | 3,200 / 1,500 / 1,500 | 0.5 / 0.2 / 0.2 | none | 18 Oct | — | — | as listed | not queried |

Notes:

* The **10 Sep** recorder (`data/pmus/sports_incentives_2026-09-10`, the "40,793 recorded periods" set) has only `atp_wta_futures_20260904` in this family. The TT, doubles, ITF and UTR programmes did not exist yet.
* **Log coverage:** the earliest retained `reward_program` line is 15 Nov 11:45Z, so 14 Nov is not in the logs. 14 Nov is still inside the same single period: start 18 Oct, no `end`, `createdAt` unchanged.
* **Expired markets:** `/v1/incentives?symbols=` for all 53 paid-day TT, doubles, ITF and UTR slugs returns `programs: []` today. The endpoint is active-only for these markets, so today's comparison uses the same programme IDs on today's live markets.

### 1.3 Our paid days (venue rows, `rows_116.csv`)

Columns are UTC payout day, then status. "$/100 c-min" is USD per 100 resting contract-minutes, from approximate resting time.

| Day | Programme | Rows | Venue $ | $/100 c-min | Day total (all programmes) |
|---|---|---|---|---|---|
| 14 Nov PAID | doubles live | 1 | 0.06 | 0.083 | $2.76 |
| 14 Nov PAID | ITF live | 1 | 0.02 | 0.013 | |
| 15 Nov PAID | **TT live** | 3 | **0.81** | **1.24** | $3.20 |
| 15 Nov PAID | doubles live | 1 | 0.01 | 0.062 | |
| 18 Nov PAID | **TT live** | 14 | **7.98** | **2.46** | $8.66 |
| 18 Nov PAID | ITF live / UTR live | 3 / 1 | 0.03 / 0.01 | 0.011 / 0.012 | |
| 25 Nov SKIPPED | TT live / UTR day-of + live | 1 / 5 | 0.01 / 0.14 | 0.043 / 0.06 | $0.15 |
| 26 Nov PAID | **doubles live** | 2 | **0.89** | **0.60** | $1.01 |
| 26 Nov PAID | TT day-of | 2 | 0.11 | 0.075 | |
| 27 Nov SKIPPED | doubles live / TT day-of | 6 / 3 | 0.37 / 0.07 | 0.39 / 0.09 | $0.44 |
| 28 Nov SKIPPED | doubles live / TT day-of | 1 / 6 | 0.11 / 0.19 | 0.88 / 0.13 | $0.30 |
| 30 Nov SKIPPED | TT day-of | 2 | 0.11 | 0.017 | $0.12 |

**18 Nov is concentrated.** Four TT markets paid $6.49 of the $7.98: khevse $3.40, ciumir $1.88, zhavit $0.74, kotand $0.47. Each had only 6–25 resting contract-minutes.

The logged estimates show why. At quote time on khevse, stemak, kotand, zhavit, ciumir, lukval and hreiur, our 5-contract YES and NO bids 3 ticks behind had an estimated **share of 0.73–0.95 of each side**.

### 1.4 Would our historical resting size qualify under today's targets?

**Target Size is aggregate (venue doc).** It is "the minimum aggregate size of resting orders (across all participants)". Our ~5 contracts never had to reach 4,800 themselves.

Under the corrected scorer:

* a side scores only if the book's walk from the best price reaches 4,800;
* only orders inside that walk score.

`competition.json` compares the same quote: 5 contracts on each leg, TT live 17 / 4,800 / 0.5, no maxSpread.

| | Sides | Mean share | Median | Share > 0.5 | Outside the walk (0) | Median competing DF-score |
|---|---|---|---|---|---|---|
| 18 Nov, logged (3 ticks behind; pre-correction scorer; markets the bot chose) | 82 | **0.210** | 0.018 | **19.5%** | 0% | **34** |
| 2 Dec books, 3 ticks behind (corrected scorer) | 322 | **0.013** | 0.000 | 0.6% | **53%** | 466 |
| 2 Dec books, at the touch | 322 | 0.046 | 0.002 | 3.1% | 1% | 2,869 |

* **Qualification.**
  * Today's TT books do reach 4,800, through deep stub levels at 0.01–0.08 and 0.72–0.99. The validation window had 69–100% of seconds paying.
  * Our historical quote 3 ticks behind is inside the walk on only **47% of sides**. The rest is cut off because others' size now reaches 4,800 before our level.
  * At the touch it qualifies on 99% of sides, but with a small share.
* **Size.** The share is a size ratio, so matching 18 Nov's mean share needs roughly 16× the resting size at 3 ticks behind. Matching it at the touch needs roughly 5×.
  * At $1 residual per leg that is not possible within our caps: the $1 residual cap, $12 per market and the pair cap.
  * The 2 Dec validation already measured the inventory cost of TT at $1 per leg: $0.22–1.75 per match, against a MODELED reward of $0.12–0.57 per match.
* **Caveats.**
  * The 18 Nov figures are the bot's pre-correction estimate, which overstates venue rewards by about 2–3×. The PAID rows ($3.40 on 25 resting contract-minutes) confirm that the shares really were large.
  * The 18 Nov sample is selection-biased toward markets the bot quoted.
  * The 2 Dec sample covers 5 live TT markets in one 92-minute window.

**Conclusion: the historical TT economics are not reproducible today.**

* The programme is unchanged, and our size would still qualify. But the near-uncontested touch that produced 18 Nov's share is gone.
* Doubles are the only family whose per-contract-minute rate held into late November. Those days failed only on the account × UTC-day $1 floor, which leads into Part 2(a).
* Doubles books today were not sampled, so a current doubles rate is unmeasured.

---

## Part 2 — Does the reduce-only allocator block attractive promotion or accumulation? (task 7)

### 2.1 Diagnosis

The design blocks attractive promotion and accumulation in three places:

| # | Where | What it does | Consequence |
|---|---|---|---|
| a | `apply_floor` (ranking) | Judges a candidate on held markets plus its own 3-hour projection | Two or three same-day candidates that together clear $1 are each judged as "below $1". Payable is 0, so EV equals −risk and the candidate is never promotable. Markets whose period already ended that UTC day are also ignored: the engine never passes `accrued`. |
| b | `promotable` / `rank` | Ranks on reward EV only. The trading edge is "reported separately, never added". A known-non-negative edge only permits promotion; it adds nothing | A market with a positive trading edge and a modest, sub-floor reward has EV = −risk and is never promoted. |
| c | `allocate` / `level_count` (+ engine hook) | Budgets are ≤ the cap, and levels are ≤ the current depth. Non-promotable markets still receive the leftover free spend | Nothing can ever deepen a confident market, for example from the trend base levels back to the configured N. Worse markets keep consuming the campaign's free spend. |

**But the replay shows these are not what bound the historical outcome.** The binding input is the size of the MODELED reward.

* At calibration 0.43 and uptime 0.5, the logged candidates' 3-hour projections are cents.
* The best three-candidate pool in any of the 500 passes is $0.49. Pooling three slots, and even adding the day's later venue rows as hindsight accrual, never reaches $1 (§2.4).

### 2.2 Correction (DEVELOPMENT ONLY): `PMUS_REWARD_ADJ_REDISTRIBUTE=1`, default OFF

It is a **modifier** of `PMUS_REWARD_ADJ_RANK` and `PMUS_REWARD_ADJ_ALLOC`. With those two off it is inert, and a test checks this.

| Part | Function | Rule |
|---|---|---|
| a | `pool_floor(rows, held, slots, accrued)` | A candidate's group total = accrued that UTC day + held + its own projection + the best `slots − 1` other same-day candidates. `slots` = `MAX_MARKETS − slots_used()`. It can only turn floor_ok False→True. **Held rows are unchanged:** nothing speculative raises a held market. `accrued` comes from the `PMUS_REWARD_DAY` tracker (completed markets' accrual, or the venue credit) via `Engine.rwadj_accrued()`. |
| b | `joint(rows)`, `promotable_joint`, `rank_joint` | Joint EV = payable − ASSUMED risk + trading edge per contract × ASSUMED fills per contract-hour × clip (favoured side). The reward and the trade term stay reported separately (`trade_usd_h`, `joint_usd_h`). **A known-negative edge is never promoted or increased, whatever the reward.** A chase-guard refusal blocks only rows with an unknown edge. |
| c | `confident`, `level_count_joint`, `allocate_redistribute` | Applies only to a **confident** row: haircut joint EV per capital-hour > `PMUS_REWARD_ADJ_REDIST_MIN_EV` (default 0), where every gain is × `PMUS_REWARD_ADJ_REDIST_HAIRCUT` (default 0.5) before the risk is subtracted. Such a market may quote up to the **configured ladder N** (never above), adding consecutive deeper levels while the haircut marginal joint value beats the marginal risk. Its budget may reach the **existing per-market cap** (never above). **Worse** markets (joint EV ≤ 0 or edge < 0) get no new spend. What they have committed stays, and nothing forces an exit. |

**Unchanged on every order:**
* the $1 residual cap, pair cap and $12 per market (`fits()`);
* the campaign stop including resting orders, MAX_MARKETS, open pace and clip;
* final gate, lock, latch, cooldown and admission.

**Fallbacks:**
* a missing or stale row, or one that is not confident, gets exactly the existing reduce-only depth (`rwadj_levels`);
* when any held row is missing or stale, budgets are `None`, which means the existing caps.

Engine hooks (`src/pmus_sports_two_sided.py`):
* `rwadj_rank`: `pool_floor` → chase guard → `joint` → `rank_joint`;
* `rwadj_alloc`: accrued → `joint` → `allocate_redistribute`;
* the `_bb_ladder_plan` depth hook: `rwadj_levels_redist(slug, side, n_cur, N)`;
* new helpers `rwadj_levels_redist` and `rwadj_accrued`.

### 2.3 Tests (`tests/test_pmus_reward_adj_redistribute.py`, 18)

All 18 tests fail on the unmodified source (checked by stashing `src/`) and pass with the correction.

* **Promotion via UTC-day pooling:**
  * three $0.40 same-day candidates: none clears $1 alone, all clear it pooled over 3 slots, and none with 1 slot;
  * held and accrued count; another day never does; pooling never un-pays a row.
* **Joint-EV promotion:**
  * sub-floor reward, risk $0.20/h and edge +$0.05 → joint +$0.05/h. The reward-only test says no; the joint test promotes and ranks it first;
  * a known-negative edge with a huge reward is never promoted, never confident, and classed as worse;
  * chase refusal applies only to unknown-edge rows;
  * a ranking property check: same members, and the non-promoted keep their order.
* **Caps (property, 1,500 adversarial cases):**
  * every budget is in [0, cap];
  * total headroom ≤ free spend;
  * worse markets get no new spend;
  * stale rows → `None`;
  * `level_count_joint` ∈ [1, N] for N = 0..20, and equals the existing depth when the row is not confident;
  * free spend moves from a worse market to a better one.
* **Engine:**
  * flag off: none of the new functions is reached;
  * REDISTRIBUTE alone is inert;
  * stale row → the exact existing depth and cap;
  * no inputs → existing behaviour;
  * a confident row restores the configured N = 3 when the reduce-only rule says 1, and never more, even with an adversarial 99 and a $100,000 budget;
  * deeper levels are still bound by the per-market budget;
  * ranking with redistribution makes no request.

### 2.4 Counterfactual selection and accumulation replay (MODELED)

Method: the same 500 logged `RN1_SHARE_RANK` passes as `counterfactual.py`, run through the real module functions. Calibration 0.43 is applied once, in the modeled reward. The trading-edge **sign** comes from the same pass's `RN1_TF_SELECT`; its **magnitude** E is ASSUMED, because the per-candidate edge value is not logged.

| Variant | Floor met | Promotable | Confident (may deepen / raise budget) | Passes reordered |
|---|---|---|---|---|
| A as deployed (per-market $1 test) | 0 | 0 | – | 0 / 500 |
| B pooled UTC day (3 slots) | 0 | 0 | – | 0 |
| C pooled + joint, E = 0.01 / 0.02 | 0 | 0 | 0 | 0 |
| C pooled + joint, **E = 0.05** | 0 | **214** | 0 | **115** |
| D = C + hindsight accrual (later venue rows of the day), E = 0.02 / 0.05 | 0 | 0 / 214 | 0 | 0 / 115 |
| Upper: calibration 1, uptime 1, A / B | 28 | 10 | – | 4 |
| Upper: calibration 1, uptime 1, D, E = 0.02 | 28 | 12 | **8** | 4 |

* **Pooling alone promotes nothing.** The largest same-day pooled projection (the best three candidates of any pass) at calibration 0.43 is $0.49 against a $1 floor.
* **The joint EV promotes only with a trading edge of at least about 4c per contract.** Below that, the ASSUMED adverse allowance (2 ticks on both legs) dominates.
  * At E = 0.05, 214 rows (c12 TT, 30 Nov) are promoted on the trading edge alone, with joint ≈ +$0.005/h.
  * None of them is confident, so there is no depth or budget increase.
  * 9 of the 10 most-promoted markets were never traded, so they have no settled outcome. The one that was traded (mylmat-durrom) settled −$0.43 on its historical fill.
* **Upper inputs.** 8 confident rows; the same 4 reorders as the existing ranking; promoted fedcar (+$0.14 settled historically), jesflo (−$3.64) and mylmat (−$0.43).
* **Accumulation, ladder campaigns.** The 30 Nov UTC day (c13/c14) totals $0.12 in venue rows, so the floor is never reached. The c14 trading edge was logged as unknown.
  * Hence no confident row, no deeper ladder and no larger budget.
  * d01 has no reward row. d02 (MIN-POR) is outside the evidence set's UTC days.
  * **The correction adds no accumulation, and the counterfactual's MODELED settled totals are unchanged:** −20.51 with gates, −17.28 with ALLOC.

**Answer.**

* Yes, the reduce-only design structurally prevents promotion by pooled day value or by joint EV, and it can never re-deepen a market. The correction removes those blocks inside every cap.
* But on our historical passes it changes nothing at the deployed calibration. The modeled rewards stay below the $1 day floor even pooled (at most $0.49, usually cents), and the trading-edge magnitude is not logged.
* **Keep `PMUS_REWARD_ADJ_REDISTRIBUTE` off.** Before it can be evaluated:
  1. log each candidate's `rn1_tf_listing_edge` value in `RN1_TF_SELECT`, not only the counts;
  2. measure doubles books on a live day, the one family whose rate held.

---

## Regression

* **Full suite** (sequential, `python -m pytest -q -p no:cacheprovider tests`): 26 failed, 8,374 passed. The failing set equals the 26 baseline ids in `rc_fail_ids.txt`.
  * A first run made while the harnesses below were also running added one socket error (`test_pmus_sports_fills_feed.py::test_it_is_served_beside_the_registry`, `OSError: Address family not supported`). That test passes alone, and the clean sequential re-run matches the baseline exactly.
* **Flag-off equivalence**: `AB_SLOTS=3`; `AB_SLOTS=4 AB_PD=1 AB_ROT=1`; `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`; `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1`. All four are byte-identical to qa1–qa4.
* **Route B** (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`): stream and stdout are byte-identical to `rb2_rcwt`.
* **`tests/test_pmus_reward_campaign_e2e.py`**: 13 passed.
