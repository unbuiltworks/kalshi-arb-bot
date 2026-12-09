# Edge-driven accumulation, economic exit, total-EV modes, candidate log (2 Dec 2026, development only)

Branch `dev/l5-edge-accumulation`, from `dev/l5-hybrid-integ` @ `d245e51f3`.
No order, no credential, no Railway call, no deploy.

**One switch (owner, simplest version): `PMUS_EDGE_ACCUM=1`.** It turns on four things together:

* accumulation and replenishment;
* the edge-loss exit evaluation;
* the trading-led total EV in the reward ranking;
* the candidate log.

`PMUS_REWARD_LED=1` is the only other new flag: the optional reward-led mode. Both are **default OFF**. With
them off the engine is byte-identical (§6).

In §1 and the tests, the internal names `EDGE_REDUCE`, `EDGE_JOINT` and `CANDIDATE_LOG` are module attributes
equal to `EDGE_ACCUM`. They are not separate switches.

Labels: **SIMULATED** = counterfactual on recorded fills, nothing added. **MODELED** = needs a fill / queue /
reward model (stated). **SETTLED** = payout − price of a real historical fill. Nothing here is realized.

## 0. Answer

1. The capabilities are built **inside the existing favourite-simple best-bid path** of `Engine`
   (`_rn1_best_bid` → new `_ea_pass` between the acquisition/depth step and the ladder). There is no new
   controller and no new module. Pure logic lives in `src/pmus_directional_alloc.py` and
   `src/pmus_reward_adjusted.py`; the taker alternative of an exit is logged by `src/pmus_taker_shadow.py`.
2. **Trading increases where a fresh external edge exists.**
   * Unit test: on a side the favourite rule refuses, flags off → 0 bids and 0 fills; flags on → ≥ 4 same-side
     adds and fills in 6 passes, all inside the $1 residual cap. The adds stop and the resting add is cancelled
     when the edge fades.
   * The owner's 1-tick-offset + refill-cooldown ladder: flags on bids the touch and refills after every fill
     (5 fills against 1).
   * Full-path harness, 4 successive markets: **20 same-side fills with the flags on against 0 off**.
3. **Historical replay** (the 75 fills with an external fair; the 43-fill subset is also reported):
   * The edge signal reproduces: corr(edge at fill, 30 s markout) = **+0.70** (n = 74) and +0.47 on the 43.
   * The policy *selects* (16 accumulating fills, mk30 **+2.5c** per contract against −0.9c for the 56 it
     would not take), but it does **not** trade more on the historical fills. Settled per contract is
     **−0.275** on the accumulated fills, and the effect is SIMULATED +0.80 [−4.25, +5.90].
   * The MODELED tape scan finds 126 edge-active instants the old brain did not use. Under a strict queue model
     they give 8 fills and +0.05 settled.
   * **The 30 s signal is real. A settled-P&L edge is not shown.**
4. **Edge gone → no automatic liquidation.** HOLD, MAKER EXIT and TAKER EXIT are compared by EV with a risk
   penalty. Only a maker exit that beats HOLD is rested: post-only, inside the pair cap, never crossing. The
   taker exit is logged in shadow only.
5. **Total net EV**, with two separately flagged modes, replaces the brief's "reward never promotes" rule
   (owner correction):
   * TRADING-LED (part of `PMUS_EDGE_ACCUM`);
   * REWARD-LED (`PMUS_REWARD_LED`), with reliability, loss-size and confidence gates.
6. **Regression:**
   * full suite: failing set equal to the 26 baseline ids (§6);
   * flag-off harness: 4/4 byte-identical;
   * Route B stream and stdout: identical;
   * Route B and `AB_FC=quiet` with every new flag on: PASS, post-only only.

## 1. Flags and semantics

All are read at import. Every limit is unchanged and still applies to every order:

* $12 per market, $1 one-sided residual, pair cap 0.97;
* campaign stop $3 counting resting orders, MAX_MARKETS, open pace, clip, `final_gate`;
* maker-only post-only, lock / latch, late cutoff.

The edge features act only in the favourite simple profile (`_bb_simple()`).

| Flag | Semantics |
|---|---|
| `PMUS_EDGE_ACCUM=1` | On a **usable** fair, the edge decides the side.<br>• **Usable** means all of: an external source (a label containing `market` is refused, so market-derived and hybrid fairs never drive anything); age known and ≤ `max_age_s`; band ≤ `max_band`.<br>• **edge** = conservative side fair − the side's best bid.<br>• **edge ≥ threshold:** the side is bid, even one the favourite rule refuses. The bid still needs the engine's own admission and the intl guard at its price.<br>• **Price:** the touch when edge ≥ `touch_mult`×threshold or our own bid is the touch, else 1 tick behind.<br>• **Size:** clip × min(1, edge/threshold × confidence / `full_mult`), never above the clip. Confidence = 1 − (1 − floor)·band/max_band.<br>• **Replenish:** the ladder's refill cooldown is lifted while the edge persists, so every fill is replenished next pass (averaging up or down).<br>• **edge < threshold:** `edge_accum:below_threshold`, meaning no new same-side exposure. Resting adds are cancelled; nothing is sold.<br>• Hedges and pairing bids are never judged here.<br>• Without a usable fair the existing rules apply unchanged. |
| exit evaluation (part of `PMUS_EDGE_ACCUM`) | On a usable fair, held one-sided inventory whose side fair p < avg − `reduce_margin` (or < its bid − margin) is **evaluated**, never liquidated automatically. `exit_decision` compares, per contract:<br>• **HOLD** = p + remaining conservative reward accrual − λ·p(1−p).<br>• **MAKER** = fill_p·(sell − AS) + (1 − fill_p)·HOLD. The sell is a post-only BUY of the other side at the highest tick ≤ min(touch, that side's conservative fair − `reduce_edge`, pair cap − avg). It never crosses and is sized to the unpaired quantity.<br>• **TAKER** = held bid − documented fee 0.0695·p(1−p), banker's-rounded per fill, − slippage; no rebate.<br>A maker exit is rested only if MAKER > HOLD; the held side then gets no new exposure (`edge_reduce:held_side`). An existing pairing bid (PAIR_ADMIT) is never pushed deeper. `EDGE_REDUCE` lines carry all three options. When MAKER or TAKER is chosen, a `TAKER_SHADOW` line with `intent=edge_reduce` is logged (`pmus_taker_shadow.reduce_pass`); it is never sent. |
| total EV (part of `PMUS_EDGE_ACCUM`) | **TRADING-LED** total net EV in the reward ranking and redistribution. A row is admitted when its known trading EV after adverse selection is > 0; the conservative reward adds on top. Requires `PMUS_REWARD_ADJ_RANK` / `_ALLOC` / `_REDISTRIBUTE` to have any effect. |
| `PMUS_REWARD_LED=1` | **REWARD-LED** liquidity provision, a separate mode. Admitted only when all of these hold:<br>• the edge comes from a fresh external fair;<br>• the reward is reliable: the row is fresh and priced, calibration is known, and P(UTC day ≥ $1) is known and ≥ `reward_led_min_p_clear`;<br>• the expected trading loss max(0, AS − edge) per contract is ≤ `reward_led_max_loss_pc`;<br>• trade EV + `reward_offset_frac` × conservative reward > 0.<br>In the engine it also lifts `edge_accum:below_threshold` for such a side. The existing admission then still decides; it does not weaken any gate. |
| candidate log (part of `PMUS_EDGE_ACCUM`) | `CANDIDATE_EVAL` lines, emitted when a key's signature changes, at most every `PMUS_CANDIDATE_LOG_MIN_S` (30) per key and `PMUS_CANDIDATE_LOG_PER_MIN` (120) overall. Memory only; no network. Stages and contents:<br>• `select`: listing edge, bucket and reason (`listing_edge_nonneg` / `_negative` / `_unknown` / `no_independent_fair` / `dropped_below_min_edge`), rank.<br>• `rank`: reward row (modelled, payable, floor, calibration), total-EV fields, mode / reject reason.<br>• `admit`: per side, edge (value, source, age, band, conf), cached reward row, total EV for this side, decision (quote / resting / rejected) and the deciding gate.<br>• `exit`: the HOLD / MAKER / TAKER comparison. |

**Total net EV** (`pmus_reward_adjusted.edge_joint_row`), per market and side:

* trade EV = (edge − adverse) × fills per resting contract-hour × size. Fills and adverse selection are
  ASSUMED unless measured.
* conservative reward = `pmus_reward_campaign.cons_rate`, i.e. the raw estimator × campaign calibration,
  applied **once**.
* That reward is multiplied by P(day ≥ $1) for the verified account × UTC-day group with the held markets
  (`day_dist`), and by the quantile haircut `reward_q`.
* Credited rebates are never assumed.

A row that no enabled mode admits is never promoted (`promotable_edge`). It is never "confident" for more
depth (`confident_edge`) and gets no new spend (`worse_edge`, through new optional predicates of
`allocate_redistribute`).

**Parameters: the one place they plug in** is `pmus_directional_alloc.EDGE_DEFAULTS`. It can be overridden
by `PMUS_EDGE_PARAMS='{"threshold": "0.015", ...}'` or by `PMUS_EDGE_<KEY>`. Conservative defaults:

| Group | Parameter | Default |
|---|---|---|
| Edge signal | threshold | 0.02 |
| | max_age_s | 2 |
| | max_band | 0.06 |
| | exclude_sources | `market` |
| | full_mult | 2 |
| | conf_floor | 0.5 |
| | touch_mult | 2 |
| Exit trigger and price | reduce_margin | 0.01 |
| | reduce_edge | 0 |
| Joint EV (ASSUMED) | fills_per_contract_h | 0.5 |
| | adverse_usd | 0.01 |
| Reward | reward_q | 0.5 |
| | reward_offset_frac | 0.5 |
| | reward_led_max_loss_pc | 0.01 |
| | reward_led_min_p_clear | 0.6 |
| Exit model | exit_fill_p | 0.3 (ASSUMED) |
| | exit_as_usd | 0.01 |
| | exit_risk_lambda | 0.05 |
| | taker_slippage | 0.005 |

## 2. Tests (`tests/test_pmus_edge_accumulation.py`, 41; written first: all 31 of the first set failed individually on the base tree, and the final file does not even collect there)

* **Pure functions:**
  * parameters (JSON / env / invalid values fall back);
  * the fair is unusable for each of: no fair, unknown age, stale, wide band, `market:book`, hybrid market, empty source;
  * edge signal, threshold, touch vs 1 tick behind;
  * **adaptive size property test**: 3,000 adversarial draws (negative, zero, 1e6, NaN confidence, invalid thresholds). Size is always in [0, clip] and on 0.01 steps, and it is monotone in edge and confidence;
  * reduce trigger and price;
  * candidate-log rate bound.
* **Engine:**
  * every flag off → the edge layer is never reached (it raises if called);
  * **accumulation increases same-side adds while the edge persists (0 → ≥ 4) and stops when it fades** (resting add cancelled, nothing sold);
  * touch vs 1 tick behind;
  * size scales with edge and with band, never above the clip;
  * **stale, unknown-age, market-derived, hybrid or wide fair never drives accumulation**;
  * cooldown / offset bypass only with the edge (1 → 5 fills);
  * **caps every pass under 120 random edge / fill / source passes** ($1 unmatched incl. resting, $12, no taker).
* **Exit:**
  * maker exit at 0.37 = pair cap − avg: post-only, below the cross, sized to the unpaired quantity, the residual falls after its fill;
  * the held side is blocked;
  * `EDGE_REDUCE` and the `TAKER_SHADOW` `edge_reduce` line are logged;
  * HOLD is chosen when the remaining reward outweighs the exit (no send);
  * the price is never above fair or the pair cap;
  * an existing hedge is never pushed deeper;
  * pure `exit_decision`: hold / maker / taker, and unusable fair → no decision.
* **Total EV (owner correction):**
  * reward-led admitted when the trading cost is small and the reward reliable, and only with its own flag;
  * **rejected when the reward is unreliable** (no reward, unknown P(clear), P(clear) 0.3, no calibration);
  * rejected when the fair is not fresh-external;
  * **rejected when the trading loss is large even with a $99/h modelled reward**;
  * **total EV ≤ 0 rejected**;
  * trading-led rewards add on top; ranking and redistribution give no budget to rejected rows;
  * listing-hint fallback.
* **Candidate log:**
  * the admit line has edge value / source / age / band, the cached reward row (payable, calibration), the total EV and mode, the decision and the reason;
  * an identical pass logs nothing;
  * the selection line has listing edge, reason and rank.
* **No taker:** the edge layer and `pmus_taker_shadow` contain no `.place(` and no `post_only=False`.

## 3. Full-path harness (`reward_campaign_e2e.py`, scenarios `edge` and `edge_np`)

The real Engine runs with the campaign environment plus the four flags. Only the venue, the fair feed and the
clock are fake. Clip is $0.25, MAX_MARKETS = 1, and there are 4 successive table-tennis markets. Per market:

1. **No edge.** Fair 0.45, book 0.44/0.46.
2. **Discount.** The book falls to 0.40/0.42 with the fair stable. That gives a 4c YES edge while NO is the favourite, and YES fills every 25 s.
3. **Fade.** The fair moves to 0.415.
4. **Reversal.** The fair moves to 0.33, below the 0.40 average, and the NO book trades down once.
5. **Settlement.** The fourth market settles NO.

Caps are checked **every tick** with the engine's joint figure. For these scenarios the harness's per-side
upper bound counts a light-side pairing bid as same-side exposure, so the joint figure is used instead (noted
in `committed_ok`).

| | edge, flags on | edge, flags off | edge_np on | edge_np off |
|---|---|---|---|---|
| Same-side YES fills in the edge window | **20** (5 / market, 2.5 contracts each) | 0 | **20** | 0 |
| YES sends after the fade / while exiting | 0 / 0 | – | 0 / 0 | – |
| Maker exit (NO bid) | 0.57 (= pair cap − 0.40 avg; NO conservative fair 0.66; cross 0.66), 2 + 0.5 contracts, every market | – (NO favourite bid 0.64 × 0.39) | same | – |
| `TAKER_SHADOW` `edge_reduce` lines (never executed) | 300 | 0 | 304 | 0 |
| `CANDIDATE_EVAL` stages | admit, rank, exit (91 lines) | 0 lines | 99 | 0 |
| Failures / error kinds / non-post-only sends | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Settled in this scripted world (SIMULATED; scripted fills, not evidence) | +0.94 | −0.61 | +0.94 | −0.61 |

`tests/test_pmus_reward_campaign_e2e.py::test_edge_accumulation_full_path_successive_markets[edge|edge_np]`
asserts all of the above. The whole e2e file passes: 15 tests, base / alloc / halts unchanged.

## 4. Replay on the real fills (`edge_accum_20261202/replay.py`, `result.json`, `output.txt`)

**Method.**

* The policy is the real code functions with the default parameters.
* The fair is the logged external `fair_before` ± 0.005; its band is not logged.
* The fair's age at the fill is **not logged**:
  * **STRICT** treats it as unknown, so the engine would never use it and there are 0 changes;
  * **ASSUMED_FRESH** treats it as fresh (labelled).
* Hedges are capped at the counterfactual unpaired quantity. Kept fills are scaled by the adaptive size, never up.

| U75 (75 fills / 24 markets, settled −7.72) | STRICT | ASSUMED_FRESH |
|---|---|---|
| SIMULATED settled (no invention) | −7.72 (Δ 0) | **−6.92** (Δ +0.80 [−4.25, +5.90]) |
| Fills kept / not taken | 75 / 0 | 19 / 56 |
| Accumulating fills (edge ≥ 2c) | 0 | 16, 20.0 contracts; settled **−0.275** per contract; mk30 **+0.025**; mk300 −0.031 |
| Not taken (edge < 2c and their hedges) | – | 64.4 contracts; settled −0.005 per contract; mk30 −0.009 |
| MODELED replenish (queue: refill fills only if the book traded through 30 s later and the edge still held) | 0 | 0 (accumulating fills' books moved up, so a refill would not have filled) |
| MODELED exit (first fair sample ≤ 900 s after the last add that triggers) | – | 2 evaluated, both MAKER > HOLD (TAKER best in 1, shadow); 1 maker exit filled; Δ **+0.47** (den-tor) |
| SIMULATED + MODELED | −7.72 | −6.45 (Δ +1.27 [−4.00, +6.43]) |

**Per campaign (ASSUMED_FRESH).** c14 accounts for 13 of the 16 accumulating fills and their loss:
−6.30 → −6.53. c04, c05, c06, c09, c10 and d01 have no fill with a 2c conservative edge. d02 takes 1 of 20
(−0.67 → +0.01).

**U43** (the market-fair common subset): corr 0.47. ASSUMED_FRESH keeps 7 accumulating fills (−0.43 per
contract), Δ +4.76 [−0.37, +10.02]. That Δ is mostly fills **not taken**. The STRICT Δ on U43 (+1.91) is an
artefact of the subset: hedges whose opening leg is outside it are capped to 0.

**MODELED tape scan (opportunities the old brain did not take).**

* Inputs: logged intl samples with age ≤ 2 s, against the US mid; bid proxy = mid − 0.005.
* Result: 126 edge-active instants in 4+ markets; corr(edge, mk30) = **+0.66** (n = 110).
* With a strict queue model (fill only if the book traded through 30 s later), under the $1 residual: 8 fills, 1.93 contracts, **+0.05** settled (+0.025 per contract), [−0.20, +0.29].

**Reading.**

* The edge signal is confirmed at 30 s, again, and the policy concentrates on fills with better 30 s markouts.
* At 300 s and at settlement the accumulated fills are not better.
* The maker-only, queue-honest model gives almost no extra fills: a bid at a price with real edge tends to fill only when the book moves against it.
* **"More trading where the edge is real" holds in the engine and the harness. The settled economics of that extra trading are not demonstrated.** That is the bounded live probe's question, and it needs the per-order fair-age logging (now in the candidate log).

## 5. What did not change

* No taker path: `pmus_taker_shadow` only logs.
* `src/pmus_sports_xv.py`, `pmus_sports_kalshi.py` and `pmus_sports_live_fair.py` are untouched.
* No new src module, so `deploy/pmus_spring_l5/Dockerfile` and `railway.json` need no change: the three edited modules are already listed.
* No Railway call.

## 6. Regression

| Check | Result |
|---|---|
| Full suite, sequential (`python -m pytest -q -p no:cacheprovider tests`) | 26 failed, 8,458 passed, 27 skipped, 1 xfailed. The failing set is **identical** to the 26 baseline ids. An intermediate run had a 27th failure, the `pmus_directional_alloc` import-purity test; it was fixed by passing `os.environ` / `json.loads` in from the engine and computing the one-fill banker's-rounded fee inline. |
| Flag-off equivalence `AB_SLOTS=3` / `AB_SLOTS=4 AB_PD=1 AB_ROT=1` / `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1` / `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1` vs `qa1..qa4` | **4/4 byte-identical** |
| Route B (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`), stream / stdout vs `rb2_rcwt` | **identical / identical** |
| Route B with `PMUS_EDGE_ACCUM`, `PMUS_REWARD_LED` and the taker shadow on (`AB_ENV_JSON`) | PASS, zero error kinds. Stages `rn1_open` / `rn1_extend` only, 0 non-post-only. 489 `CANDIDATE_EVAL` lines. |
| `AB_FC=quiet AB_STEPS=300` with all new flags on | PASS. Stages `rn1_*` and `two_sided_complete`, 0 non-post-only. |
| Reward-campaign e2e (all scenarios) | 15 / 15 pass |

## 7. Reproduce

```
python -m pytest -q -p no:cacheprovider tests/test_pmus_edge_accumulation.py tests/test_pmus_reward_campaign_e2e.py
E2E_SCENARIO=edge [E2E_EDGE=0]  # EDGE_FLAGS = PMUS_EDGE_ACCUM only python3 analysis/l5/sports/throughput/reward_campaign_e2e.py
CF_S=<scratch with asel/ evid/ minpor/> python3 analysis/l5/sports/edge_accum_20261202/replay.py
```
