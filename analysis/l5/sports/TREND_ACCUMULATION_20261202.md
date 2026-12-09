# Trend-aware inventory accumulation (2 Dec 2026, development only)

Branch `dev/l5-trend-accumulation`, based on `dev/l5-avgdown-gate` (e4df6c228).
Nothing was deployed. No Railway setting was changed, no order was sent and no taker path was enabled.

Labels:
* **SIMULATED** means counterfactual replay output. It is never realized P&L.
* **THEORETICAL** means a modelled reward. Nothing here is credited.

## 0. Verdict

**The evidence does not support a settled-P&L improvement.**

What the evidence does show:

* **The block does what it is designed to do.** It stops adding to a favourite whose independent fair is falling along with the book. In the MIN–POR replay it removes 6 of 20 fills and lowers the maximum worst case. The six are 3 averaging-down fills, 2 NO opening or extension fills, and 1 YES hedge that was left with nothing to pair. This holds on fills only (0.82 → 0.55) and with resting orders included (0.99 → 0.73).
* **The sign of the settled change on MIN–POR depends on how hedges are modelled.** This is the same fragility the averaging-down gate showed:
  * −0.668 → −0.468 when kept hedges fill as observed;
  * −0.668 → −0.846 when hedges must also fit the pair cap at the counterfactual average.
* **On the 21/28 Nov tapes the paired difference against the current profile is not significant in three of four configurations.** In the fourth it is driven by a few markets:

  | Configuration | Paired difference vs current [90% CI] | Markets |
  |---|---|---|
  | 1 slot, MIN–POR settings | +0.78 [−0.31, +2.69] | 5 |
  | 1 slot, live settings | +1.12 [+0.24, +1.99] | 3 |
  | 3 slots, MIN–POR settings | +0.21 [−0.63, +1.05] | 13 |
  | 3 slots, live settings | **−1.15** [−3.05, +0.38] | 14 |

* **Edge-driven sizing changes scale, not edge.** Per contract it is no better: on MIN–POR, −0.134 per contract against −0.119 actual.
* **Selective hedging (holding justified asymmetric inventory) makes outcomes worse on both evidence sets:**
  * MIN–POR: −1.078 vs −0.468;
  * tapes: −0.05 at 3 slots under live settings.

  It should stay off.

**Recommendation.** Keep the code default-off.

If the owner wants live evidence, the only option worth a bounded validation is the **block alone** (`PMUS_BEST_BID_ACQ_TREND=1`, defaults; §7). Treat it as an exposure-shaping control, not as a proven edge. Its purpose would be to collect action-by-action evidence, which needs the per-order fair-age logging and the depth tape that another workstream is adding.

## 1. Design (inside the existing controller)

There is no new controller, engine or service. The edits are confined to the favourite-simple acquisition and admission functions in `src/pmus_sports_two_sided.py`, two pure functions in `src/pmus_directional_alloc.py`, and the replay mirror in `src/pmus_directional_backtest.py`.

### Classifier

`pmus_directional_alloc.trend_state(hist, side, now, cfg)` is a pure function.

* **Input:** a bounded per-market history of (t, independent fair p, venue YES mid). It is recorded on each favourite-simple pass by `Engine._bb_trend_note`, holds at most 2,000 samples and covers the window plus 30 s, in memory only.
* **Orientation:** everything is oriented to the side, so NO uses 1 − value.
* **Variables:**
  * `fair_d` is the change in the side's fair over `window_s`.
  * `book_d` is the change in the side's book mid over `window_s`.
  * `stable` means the side's fair range over the last `stable_s` is ≤ `stable_tol`, and the history covers that span.

| state | condition | effect |
|---|---|---|
| `unknown` | fair history spans < `min_span_s` | **never blocks** (this is not a ban on buying) |
| `falling_deteriorating` | book fell ≥ `book_move` AND fair fell ≥ `fair_move` AND not stable | **block** new same-side exposure |
| `fair_deteriorating` | the same fair test, book not falling | **block** |
| `falling_discount` | book fell, fair did **not** fall (flat or rising) | allowed; full ladder depth if `_BASE_LEVELS` is set |
| `falling_stabilised` | book fell, fair fell but has been stable for `stable_s` | allowed (resumes) |
| `rising` / `flat` | otherwise | allowed as before |

Defaults:
* window 180 s
* min span 60 s
* book move 0.02
* fair move 0.02
* stable 60 s, tolerance 0.01

### Engine hooks

All hooks require `PMUS_BEST_BID_ACQ_TREND=1` and the simple profile.

* **Block.** `_bb_admit` → `_bb_trend_gate` refuses an admitted bid with `acq_trend:<state>`.
  * Every existing re-check cancels resting same-side adds with that reason. This covers the ladder levels and the single-level reconcile.
  * Held inventory is never sold.
  * A bid that pairs held inventory inside the pair cap is still admitted by the **unchanged** pairing rule, so a hedge on a blocked side still works.
* **Depth (`PMUS_BEST_BID_ACQ_TREND_BASE_LEVELS=k`).** The ladder quotes k levels. It quotes its full `PMUS_BEST_BID_ACQ_LADDER` N only in `falling_discount`. It never quotes more than N.
* **Size (`PMUS_BEST_BID_ACQ_TREND_FULL_EDGE=x`).**
  * Each new favoured clip becomes clip × min(1, (admission net − min edge − the averaging-down allowance when that applies) / x).
  * The result is floored to 0.01 and bounded to [venue minimum, clip].
  * A fair older than `_FRESH_S` (default 5 s), or of unknown age, gets the minimum.
  * The clip stays the maximum.
* **Selective hedge (`PMUS_BEST_BID_ACQ_TREND_HEDGE=1`).**
  * The hedge is deferred while all of these hold for the held side:
    * the fair is fresh;
    * conservative fair − held average ≥ `_HOLD_EDGE` (default 0);
    * the trend is known and not deteriorating.
  * While deferred, a hedge bid is still placed when it passes its **own** admission, i.e. it has independent positive economics, typically deeper.
  * Otherwise the unchanged pairing rule hedges. There is never a forced completion.
* **Unchanged:**
  * maker-only, $1 residual, $12 per market, pair cap / `final_gate`;
  * campaign and daily stops counting resting orders, account risk;
  * ownership, lock, latch, watchdog, late cutoff, reconciliation.
* **Rewards.** Only the verified per-order reward (0) enters. Modelled rewards never rescue a trade.
* **Taker.** Not implemented.

### Flags (all default off; flags-off is byte-identical)

```
PMUS_BEST_BID_ACQ_TREND=1                 # master (simple profile only)
PMUS_BEST_BID_ACQ_TREND_WINDOW_S=180      PMUS_BEST_BID_ACQ_TREND_MIN_SPAN_S=60
PMUS_BEST_BID_ACQ_TREND_BOOK_MOVE=0.02    PMUS_BEST_BID_ACQ_TREND_FAIR_MOVE=0.02
PMUS_BEST_BID_ACQ_TREND_STABLE_S=60       PMUS_BEST_BID_ACQ_TREND_STABLE_TOL=0.01
PMUS_BEST_BID_ACQ_TREND_BASE_LEVELS=<k>   # unset = ladder N everywhere
PMUS_BEST_BID_ACQ_TREND_FULL_EDGE=<x>     # unset = clip unchanged
PMUS_BEST_BID_ACQ_TREND_FRESH_S=5
PMUS_BEST_BID_ACQ_TREND_HEDGE=1           # selective hedge (default 0)
PMUS_BEST_BID_ACQ_TREND_HOLD_EDGE=0
```

## 2. Tests

`tests/test_pmus_best_bid_trend_accumulation.py` has 19 tests. Fourteen fail without the engine change; the other five are pure-classifier and replay-mirror tests.

* **Classifier:**
  * rising;
  * falling + stable fair (**accepted**);
  * falling + rising fair (accepted);
  * falling + deteriorating (blocked);
  * fair-only deterioration;
  * unknown never blocks;
  * recovery after `stable_s`.
* **Engine:**
  * flags off unchanged on a deteriorating history;
  * **a falling book with a stable fair is accepted (3-level ladder placed, averaging down included)**;
  * deteriorating blocks opens and adds, nothing sold;
  * resting adds cancelled with `acq_trend:falling_deteriorating`, then resume once the fair is stable;
  * unknown history does not block;
  * a hedge on a blocked side is still allowed;
  * depth: 1 level normally, 3 in a discount, never above N;
  * size scaled 0.01 / 0.10 / 0.2 by edge 0 / 0.01 / 0.02, never above the clip;
  * stale fair → minimum size;
  * selective hedge:
    * holds while the held side is justified (no 0.40 touch hedge; only a bid with its own admission);
    * hedges when the held side deteriorates;
    * hedges inside the pair cap when the held side is no longer justified;
  * 40 fill cycles never exceed $12 / $1 / N / clip.
* **Replay mirror:** blocks only with the policy key, and accepts a discount.

**Regression:**

| Check | Result |
|---|---|
| Full suite, sequential (`python -m pytest -q -p no:cacheprovider tests`) | 26 failed, 8,196 passed, 28 skipped, 1 xfailed. The failing set is **identical** to the 26 baseline failures (`rc_fail_ids.txt`). |
| Flag-off equivalence harness vs `qa1..qa4` (from 3bedcf3ed) | **4/4 identical**: `AB_SLOTS=3`; `AB_SLOTS=4 AB_PD=1 AB_ROT=1`; `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`; `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1` |
| Route B harness (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`), stream | **Identical** to `rb2_rcwt.stream` |
| Route B harness, stdout | Identical on the second run |

On the Route B stdout: the first run differed only in the `RN1_REWARD_ALLOC_ADVISORY` count (23 vs 21). That count depends on wall-clock time. An unmodified e4df6c228 tree run at the same time gave 21, and the rerun of this branch gave 21 and a byte-identical stdout.

## 3. MIN–POR 2 Dec replay (SIMULATED)

Script: `analysis/l5/sports/minpor_trend/minpor_trend_replay.py`. It needs the reconstruction's scratch `scripts/` and `raw.jsonl`. Outputs are `minpor_trend_orders.csv`, `minpor_trend_result.json` and `minpor_trend_replay_output.txt`.

**Series** (logged change points only):
* fair p: LIVE_FAIR `ok` (~33 s), BEST_BID_QUOTE `acq.fair_p` (logged on change), RN1_CANCEL `fair_mid` (age ≤ 15 s). 515 samples.
* book mid: BEST_BID_QUOTE, `jump_pause.new`, FILL_MARKOUT `book_before`. 482 samples.

The engine would sample on every pass. This sparser series is an approximation.

**Fill assumptions:**
* An order the policy would not place → no fill.
* A non-hedge order is also cancelled if a block appears at any logged sample while it rests, before its fill, because the engine re-checks every pass.
* A kept order fills as observed.
* A **smaller** order at the same price and time fills min(new qty, actual filled).
* Hedges are capped at the counterfactual unpaired quantity (A2 of the reconstruction), with the pair-cap sensitivity.
* No fill is invented. Fees, rebates and rewards are 0 (as observed). YES won.

### 3.1 Averaging-down orders by class (owner request)

There were 47 averaging-down orders, all NO. The class is the one at the placing decision; `+c` means cancelled while resting.

| class | orders | of which later cancelled while resting | filled in reality |
|---|---|---|---|
| **falling_deteriorating** (blocked) | 13 | – | 3 (04:55:17–18, 0.56 / 0.55 / 0.54) |
| falling_stabilised (allowed) | 9 | 3 | 0 |
| flat (allowed) | 14 | 0 | 6 |
| rising (allowed; NO fair rising) | 11 | 1 | 2 |
| **falling_discount (genuine discount)** | **0** | – | 0 |

* **Blocked:** 17 of 47 (13 at placement + 4 while resting).
* **Allowed:** 30. **3 of the 11 averaging-down fills are suppressed**, all at 04:55:17–18. The 4 orders cancelled while resting had not filled in reality.
* **No genuine discount was found in this game.** Every NO price fall came with the intl fair moving the same way. Some of those moves then stabilised, which is why the "no adverse move" rule of the reconstruction suppressed everything, while this rule suppresses about a third.

All 88 orders:

| class | orders |
|---|---|
| open / extend at or above the average | 32 |
| averaging down | 47 |
| hedge (not subject to the block) | 9 |

Per order and state: `minpor_trend_orders.csv`.

### 3.2 Results

| variant | settled | pair | residual | fills | YES / NO | max worst, fills | max worst, + resting |
|---|---|---|---|---|---|---|---|
| actual (OBSERVED/DERIVED) | −0.6680 | +0.0506 | −0.7186 | 20 | 2.2 / 3.4 | 0.8200 | 0.9870 |
| avg-down gate, bound age, R = 0.01 (reference) | −0.4760 | +0.0167 | −0.4927 | 15 | 1.6 / 2.4 | 0.7080 | 0.7692 |
| **trend (block only, defaults)** | **−0.4680** | +0.0173 | −0.4853 | 14 | 1.6 / 2.4 | **0.5500** | **0.7312** |
| trend, + hedge pair-cap sensitivity | **−0.8460** | +0.0033 | −0.8493 | 13 | 1.0 / 2.4 | 0.9280 | 1.1092 |
| trend + edge size 0.02 (bound age) | −0.2057 | +0.0115 | −0.2172 | 14 | 0.59 / 0.95 | 0.2280 | 0.2896 |
| trend + edge size 0.02 (logged age only) | −0.1144 | −0.0030 | −0.1114 | 14 | 0.08 / 0.25 | 0.1144 | 0.2018 |
| trend + selective hedge | −1.0780 | +0.0140 | −1.0920 | 13 | 0.6 / 2.4 | 1.0780 | 1.2277 |
| trend + avg-down gate R = 0.01 | −0.5100 | −0.0050 | −0.5050 | 10 | 0.8 / 1.6 | 0.5100 | 0.5617 |

**Fills removed by the block.**

* NO 0.61 at 04:18:02, an opening. It was cancelled while resting: the fair turned before the fill.
* NO 0.64 at 04:50:10 (`falling_deteriorating`).
* NO 0.56, 0.55 and 0.54 at 04:55:17–18, averaging down (`falling_deteriorating`).
* YES hedge 0.36 at 04:22, which had no NO left to pair.

The 05:04 YES hedge is also cut from 1.0 to 0.6 by the unpaired cap.

**Reading.**

* **Confidence.** This is one game, so no confidence interval is possible.
* **The settled improvement of the block (+0.20) is not robust.** It relies on the kept YES hedges filling as observed. If those hedges must also pass the pair cap at the counterfactual NO average, the result is −0.846, worse than actual. The same caveat applied to the averaging-down gate.
* **Edge sizing.**
  * Its +0.46 is scale: 50 of 64 kept orders become smaller (1.54 contracts bought against 5.6 actual).
  * Per contract it is −0.134, against −0.119 actual and −0.117 for the block.
  * It reduces size; it does not select better prices.
* **Selective hedging.** On this game it holds NO inventory that lost, giving −1.078. It is negative evidence for the hold rule.
* **Sensitivity** (window 60–300 s, fair move 0.01–0.03, stable 30/60 s; table in the output file):
  * Settled ranges from −0.668 (no block at fair move 0.03 / window 60) to −0.314.
  * Blocked NO adds range from 3 to 36.
  * The ordering is not monotone in any parameter. With one game, this is not a basis for tuning.

### 3.3 Unevaluable on MIN–POR (counted, not simulated)

* **Deeper or larger orders: 0.** There was no `falling_discount` state, so no extra depth; the size option never exceeds the clip.
* **Orders the bot would have placed instead, which are not simulated:**
  * the 8 `acq_ladder:cap_drop_deepest` cancels, which were driven by real inventory;
  * every ladder re-centre and top-up after a changed fill path (86 BEST_BID_ACQ_LADDER anchor moves in the run);
  * replacement hedges, which matter under selective hedging (deferred hedges re-posted deeper with their own economics).
* **Queue and depth.** No queue or depth data exist in the logs (see the reconstruction), so the smaller-order fill rule assumes queue priority is unchanged.
* **Taker economics** were not re-evaluated. The selective-taker study found 0 of 443 points evaluable (no ask sizes).

## 4. Directional replay tapes, 21 / 28 Nov (SIMULATED)

* **Script:** `analysis/l5/sports/throughput/trend_accumulation_replay.py`, which drives `favorite_simple_replay.py`.
* **Results:** `trend_accumulation_replay_result.json` and `_output.txt`.
* **Replay mirror:** `Market._bb_admit` (block, plus an avg-down-gate mirror that uses the intl frame age), `_bb_ladder` (depth, size) and `_bb_pairing` (selective hedge), with policy keys `bb_acq_trend*` and `bb_acq_avgdown_*`.
* **Setup:** the same 9.5 h of tapes, queue fills, $1 residual, $12 per market, pair cap 0.97, $3 stop counting resting orders, $60 campaign and pauses as in §5 and §10 of `FAVORITE_SIMPLE_20261202.md`.
* **Profiles:**
  * "minpor" = the MIN–POR configuration: N=3, offset 1, clip 0.2, min edge 0, AS 0, not-cheap leg off.
  * "live" = the owner's 1–2 Dec settings (min edge −1).
* **Paired difference:** by market against the same family's current profile, with a 90% bootstrap.
* **Model limit:** the replay admits only on a **settled** (calm) intl band. Fast fair moves therefore never admit in the first place, and the gate acts only on slower drifts.

| slots | row | settled [90%] | pair | residual | fills | contracts | **vs current [90%]** | peak unpaired committed |
|---|---|---|---|---|---|---|---|---|
| 1 | minpor: current profile | −0.76 [−1.81, +0.29] | +0.00 | −0.76 | 21 | 4.00 | – | 1.02 |
| 1 | minpor: + avg-down gate | −0.38 | −0.01 | −0.37 | 15 | 3.00 | +0.38 [−0.15, +0.91] | 1.02 |
| 1 | minpor: + trend | +0.03 | +0.03 | +0.00 | 4 | 1.20 | +0.78 [−0.31, +2.69] | 0.44 |
| 1 | minpor: + trend, base levels 2 | +0.04 | +0.03 | +0.02 | 12 | 2.40 | +0.80 [−0.33, +2.67] | 0.98 |
| 1 | minpor: + trend, edge size 0.02 | +0.01 | +0.01 | +0.00 | 4 | 0.60 | +0.77 [−0.31, +2.69] | 0.22 |
| 1 | minpor: + trend, selective hedge | +0.03 | +0.03 | +0.00 | 4 | 1.20 | +0.78 [−0.31, +2.69] | 0.44 |
| 1 | minpor: + trend, all options | −0.09 | −0.00 | −0.09 | 5 | 0.41 | +0.66 [−0.40, +2.66] | 0.11 |
| 1 | live: current profile | −0.83 [−1.71, +0.04] | +0.17 | −1.00 | 27 | 6.91 | – | 1.00 |
| 1 | live: + trend | +0.28 | +0.04 | +0.24 | 7 | 1.60 | +1.12 [+0.24, +1.99] | 0.56 |
| 1 | live: + trend, base levels 2 | +0.24 | −0.07 | +0.31 | 17 | 3.80 | +1.07 [+0.15, +2.64] | 1.49 |
| 3 | minpor: current profile | +0.22 [−0.83, +1.00] | +0.28 | −0.06 | 47 | 11.31 | – | 2.46 |
| 3 | minpor: + avg-down gate | +0.31 | +0.28 | +0.02 | 46 | 11.11 | +0.08 [−0.16, +0.38] | 1.98 |
| 3 | minpor: + trend | +0.44 [−0.04, +0.86] | −0.06 | +0.49 | 40 | 9.40 | +0.21 [−0.63, +1.05] | 2.05 |
| 3 | minpor: + trend, base levels 2 | +0.39 | −0.06 | +0.45 | 37 | 8.01 | +0.17 [−0.67, +1.13] | 1.70 |
| 3 | minpor: + trend, edge size 0.02 | +0.18 | +0.04 | +0.14 | 45 | 5.11 | −0.04 [−0.95, +1.06] | 0.66 |
| 3 | minpor: + trend, selective hedge | +0.43 | −0.07 | +0.49 | 40 | 9.40 | +0.20 [−0.64, +1.05] | 2.05 |
| 3 | minpor: + trend, all options | +0.08 | −0.04 | +0.13 | 31 | 2.87 | −0.14 [−0.86, +0.68] | 0.85 |
| 3 | minpor: + trend + avg-down gate | +0.37 | −0.06 | +0.43 | 33 | 7.00 | +0.14 [−0.69, +0.96] | 1.91 |
| 3 | live: current profile | +1.11 [−0.35, +2.97] | +0.12 | +0.99 | 66 | 16.54 | – | 3.22 |
| 3 | live: + trend | −0.04 [−0.83, +0.63] | −0.05 | +0.01 | 41 | 10.60 | **−1.15 [−3.05, +0.38]** | 1.40 |
| 3 | live: + trend, base levels 2 | +0.22 | −0.07 | +0.29 | 40 | 9.10 | −0.89 [−2.88, +0.73] | 2.08 |
| 3 | live: + trend, selective hedge | −0.09 | −0.10 | +0.01 | 41 | 11.00 | −1.20 [−3.10, +0.30] | 1.53 |

Notes on the table:

* "Peak unpaired committed" is the replay's campaign-wide `unp_peak`.
* With min edge −1 ("live"), the avg-down gate row equals the current profile, because the allowance is always cleared.
* Rewards are THEORETICAL ≤ $0.009 for every row. PAID, rebates and fees are 0.
* Markouts are in the output file. The trend rows are mostly slightly negative at +30 s (−0.6 to −1.4 c).

**Reading.**

* **At 1 slot** the trend rows trade much less: 4–7 fills against 21–27, and in some rows a different, smaller set of markets.
  * The positive paired difference comes from avoiding 1–2 losing markets.
  * The one CI that excludes 0 (live, +1.12) rests on 3 markets.
* **At 3 slots** the effect has no consistent sign:
  * MIN–POR settings: +0.21 [−0.63, +1.05];
  * live settings: −1.15 [−3.05, +0.38]. The current live profile's residual is +0.99, and with the block it is +0.01. The residual contracts the block removed were, on balance, winners on these tapes.

  This is the expected cost of the rule. A falling favourite whose fair is also falling still wins sometimes, and these tapes do not show such adds to be negative on average.
* **Exposure.** The block lowers peak committed exposure in most rows. The `base levels 2` option raises it at 1-slot live, because the shallower ladder fills more often at the touch.
* **Options.**
  * Edge sizing scales P&L and exposure down roughly together.
  * Selective hedging is neutral to negative.
  * `base levels 2` is close to the plain block.
* **Overall: no robust improvement.** The tapes are 9.5 h across 13–14 markets, so the evidence is thin either way.

## 5. Limits

1. **MIN–POR fair series.** Fair and book are logged change points; the engine samples on every pass. Fair age is not logged per order. The other workstream's per-order fair-source-age logging would remove both gaps.
2. **Replay fair.** The replay's fair is the settled intl band. Production uses the live-fair band, which can move fast. The replay therefore under-tests the block.
3. **Hedge modelling decides MIN–POR's sign.** No replacement hedge is invented.
4. **No depth or queue data for MIN–POR**, so deeper or larger placements are unevaluable. None occurred there.
5. **Parameters.** The thresholds (180 s / 0.02 / 60 s) were chosen from first principles, not fitted. The grid in §3.2 shows the results are not monotone in them.

## 6. Taker

Not implemented. Live taker orders stay disabled, and no taker economics were added; see `MINPOR_20261202_SELECTIVE_TAKER.md` (0 of 443 points evaluable).

## 7. If the owner wants a bounded live validation (nothing here authorizes it)

Validate only the block, on top of the profile MIN–POR ran. The options (`_BASE_LEVELS`, `_FULL_EDGE`, `_HEDGE`) stay off, because the evidence argues against them or is neutral.

```
# unchanged profile (as on MIN-POR)
PMUS_RN1_PIN=<slug>  PMUS_TWO_SIDED_MAX_MARKETS=1
PMUS_BEST_BID_MODE=1  PMUS_BEST_BID_LEVELS=0  PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_BEST_BID_ACQ=favorite  PMUS_BEST_BID_ACQ_HYST=0.02  PMUS_BEST_BID_ACQ_SIMPLE=1
PMUS_BEST_BID_ACQ_LADDER=3  PMUS_BEST_BID_ACQ_OFFSET_TICKS=1
PMUS_BEST_BID_ACQ_CLIP=0.2  PMUS_BEST_BID_ACQ_RECENTRE=move
# the one change under validation
PMUS_BEST_BID_ACQ_TREND=1
# (defaults: _WINDOW_S=180 _MIN_SPAN_S=60 _BOOK_MOVE=0.02 _FAIR_MOVE=0.02
#  _STABLE_S=60 _STABLE_TOL=0.01; leave _BASE_LEVELS, _FULL_EDGE, _HEDGE unset)
# all hard limits unchanged: $1 residual, $12/market, $3 stop counting
# resting, maker-only, strict sports scope + pin, lock/window, halts,
# watchdog, latch, late cutoff; no taker
```

**Acceptance evidence to collect.**

* Every `acq_trend:*` refusal or cancel, with the trend state in `BEST_BID_QUOTE.admission.<side>.trend`.
* Per-order fair age, from the other workstream.
* Settlement-only realized P&L, split into pair and residual, compared action by action with what the unmodified profile would have sent.
* Any decision to keep the flag needs repeated clean single-market probes. This analysis cannot replace them.
