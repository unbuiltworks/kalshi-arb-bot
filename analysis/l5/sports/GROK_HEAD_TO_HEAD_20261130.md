# Grok decision step vs the existing controller: held-out head-to-head (30 Nov 2026)

**Labels.** Everything below is OFFLINE / THEORETICAL. "Settled" P&L is the
recorded settlement of *modelled* maker fills, before rewards. Incentives are
a theoretical proxy and are kept out of P&L. Nothing here is submitted,
filled or realized.

Branch `dev/l5-grok-integration`, cut from `dev/l5-rotation-fix` @ 7695b019c.
The external engine's four files come from `dev/grok-l5-controller` @
c3da7394 (its `DEPLOY_TRIGGER` line was not brought in; that branch is
untouched).

## 1. Defects fixed in the Grok engine

| # | Owner/reviewer defect | Fix (src/pmus_grok_controller.py, src/pmus_grok_adapter.py) |
|---|---|---|
| 1 | Missing/unreadable inventory defaulted to flat | Position, cost, resting and reserved lists are required inputs. Missing, non-numeric, NaN, negative or unreadable values refuse all new exposure (`why = inventory_*`). The adapter reads the market from the durable book without creating it. `Book.load_failed` (new attribute, set only when the state file exists but cannot be parsed) makes the adapter refuse. The original `residual_from_ledger` returned 0 on error; it is gone. |
| 2 | Fill probability from unsupported constants (0.45 base, 0.65^depth, +flow boost) | `FillModel` is a constant-hazard survival fit per (ticks from touch 0-3) x (queue-to-flow ratio, (displayed size ahead + our size) / (shares traded over 300 s + 1), edges 1/10/100). P(fill) = 1 - exp(-lambda T) over the resting duration. It is calibrated on the 21 Nov sized tape only (195,772 hypothetical bids, sizes 1/2/5/10, followed for up to 600 s). A bid fills only on a trade-through, or when volume while it is at the touch exceeds the size ahead plus its own size. That volume is credited at the measured bid-side share (YES 0.571 / NO 0.429, not 50/50), and no cancellation ahead is credited. The fit is monotone in depth (conservative). Unknown queue or flow takes the worst bin. No calibration file means no proposal. Adverse selection per contract is the worse of the calibrated 60 s markout for that depth (-1.79c / -2.21c / -2.38c at 0/1/2 ticks) and the observed production opening markout (live -2.5c, pregame -1.35c; SCALING_20261129.md). The check on 28 Nov (out of sample) shows the model is conservative at every depth and horizon: 60 s, touch predicted 9.8% vs 20.5% actual; 300 s predicted 37% vs 46%. Production observed 5.2% fills per order. |
| 3 | Reward credited to each side independently | `reward_share` is computed for the set: increment = rate x hours x [share(resting + set) - share(resting)], once per set. Two-sided programmes credit nothing for one side alone. It is zero unless the terms are `verified` and the competing qualifying size is known. |
| 4 | Opportunity cost scaled by fill probability | Opportunity cost = capital reserved by the set x hurdle (`PMUS_GROK_CAPITAL_COST_USD_PER_USD_H`, 0.001) x resting hours. It is deducted whether or not anything fills. |
| 5 | Per-quote scoring, reservations only as a scalar | Each candidate set (YES option or none) x (NO option or none) is scored jointly. Expected trading value is summed per quote. The expected change in the quadratic inventory-risk function covers all four fill scenarios (none / YES / NO / both simultaneously). Resting, reserved (in-flight and uncertain) and the replica's completion quotes are counted as filled for exposure. The worst case over every fill subset (one side alone filling, everything outstanding filled, the unpaired part worthless) must fit the per-market room and the residual cap. A set that only reduces unpaired exposure stays allowed. |
| 6 | Partial validation | Every input is validated: finite values; ranges; non-negative costs, sizes and caps; positive finite tick and duration; an uncrossed, unlocked book; a fair band with lo <= p <= hi inside [0,1]; no proposal crossing the opposite touch. Any failure returns no quotes with the reason. `propose` never raises. |
| 7 | Rebates | Zero unless `rebate_verified` is True. The engine always passes False (no source-confirmed eligibility). |

Tests: `tests/test_grok_controller.py` has 22 tests: one group per defect, plus the engine hook (flag default off, unreadable book refuses, a proposal is not an order).

## 2. Integration (PMUS_GROK_ENGINE=1, default off)

The Grok step is a proposal step inside `Engine._rn1_step`
(`Engine.grok_proposal`). It adds no service and no execution path.

* Inputs come from the engine's own state:
  * the durable book (position, cost, open orders);
  * `reserved_orders` (in-flight and uncertain);
  * the replica's completion quotes;
  * `rn1_directional_prob` (live fair, intl guard band, Kalshi pregame fair);
  * the venue's cached public top of book;
  * the existing caps (`PER_MARKET_USD` room, `RESIDUAL_CAP_USD`, the clip, and the pause depth as a minimum depth while paused).
* It replaces only the price and size of opening/extension sides. Completions stay the replica's.
* Every existing gate still judges a Grok proposal:
  * new-exposure blocks (lock, total cap, daily, halt, shared halt, account risk, pilot/loss stop, marker, audit, late, scope, open gate);
  * pause sides, pin, market types, depth block, intl guard;
  * campaign caps;
  * `final_gate`, reservations, reconciliation, watchdog and lease (all inside `place()`).
* Skipped for Grok sides only: the trading-first price chain (inside / quote search / adaptive-edge regate / adaptive size) and deeper opening ladder levels. These are the replica's own economics, which Grok replaces.
* Flag off: byte-identical log and book to 7695b019c (section 4).

## 3. Head-to-head method

* **Harness.** The production replay harness (`src/pmus_directional_backtest`, via `analysis/l5/sports/throughput/scale_common`) gains the same hook (`policy grok`, `Market._grok`). With the hook off it gives identical per-market results to 7695b019c: hashes for 2 slots/touch and 16 slots/queue match.
* **Script.** `analysis/l5/sports/grok/head_to_head.py`; results are in `head_to_head_result.json`.
* **Held-out data.** 28 Nov 13:28-22:55Z depth tape: 85 markets, 5.71 recorded hours. Recording holes over 60 s void resting bids. Calibration used only 21 Nov.
* **Shared by both arms.** Markets and frames; the international fair band (settled 10 s, conservative bound); slots (2 and 16); $60 campaign; $12 per market; $5 residual; production pauses with pause-depth; opening pace 3/min; 3 s latency; reprice 1 tick; the three fill models (touch, through, queue); recorded settlement.
* **PROD arm** (production config as the harness expresses it):
  * trading-first, conservative fair, 2c fill-loss edge;
  * adaptive edge (0.005 per unpaired contract);
  * inside plus quote search (join_anchor);
  * retain;
  * ladder 2;
  * adaptive size 2-5 by edge;
  * hedge give 1c reprice;
  * the 7695b019c fixes.
* **GROK arm.** The same arm, with every opening/extension price and size from `pmus_grok_controller.propose`.
* **Incentive proxy.** Applies while both sides rest within 3c of mid. It is the public programme pool (assumed per 24 h, the period by kick-off) x min side share of the displayed size at or better than our price.

## 4. Results (held-out 28 Nov; THEORETICAL)

| slots | fill | arm | settled trading P&L $ | fills (contracts) | orders | cancel rate | capital tw $ | unpaired tw / peak $ | worst-case committed peak $ | ticks from touch (tw) | 2-sided contract-h | incentive est $ | opening markout 60 s / 300 s c (n) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | touch | PROD | +0.25 | 4 (10) | 631 | 0.990 | 3.40 | 0.06 / 3.15 | 17.46 | 10.1 | 0.00 | 0.000 | -0.5 / +5.0 (1) |
| 2 | touch | GROK | 0.00 | 0 (0) | 852 | 0.995 | 1.07 | 0 / 0 | 7.35 | 3.2 | 0.00 | 0.000 | - |
| 2 | through | PROD | 0.00 | 0 (0) | 604 | 0.998 | 0.77 | 0 / 0 | 9.10 | 6.6 | 0.00 | 0.000 | - |
| 2 | through | GROK | 0.00 | 0 (0) | 852 | 0.995 | 1.07 | 0 / 0 | 7.35 | 3.2 | 0.00 | 0.000 | - |
| 2 | queue | PROD | +0.67 | 7 (19) | 644 | 0.988 | 5.84 | 0.36 / 3.14 | 16.15 | 25.1 | 0.03 | 0.004 | +4.75 / +4.0 (2) |
| 2 | queue | GROK | 0.00 | 0 (0) | 852 | 0.995 | 1.07 | 0 / 0 | 7.35 | 3.2 | 0.00 | 0.000 | - |
| 16 | touch | PROD | -0.24 | 3 (9) | 876 | 0.992 | 5.88 | 0.39 / 2.25 | 19.36 | 24.7 | 0.00 | 0.000 | -2.5 / +7.0 (1) |
| 16 | touch | GROK | 0.00 | 0 (0) | 940 | 0.990 | 6.42 | 0 / 0 | 31.84 | 3.2 | 0.01 | 0.000 | - |
| 16 | through | PROD | -0.24 | 3 (9) | 876 | 0.992 | 5.88 | 0.39 / 2.25 | 19.36 | 24.7 | 0.00 | 0.000 | -2.5 / +7.0 (1) |
| 16 | through | GROK | 0.00 | 0 (0) | 940 | 0.990 | 6.42 | 0 / 0 | 31.84 | 3.2 | 0.01 | 0.000 | - |
| 16 | queue | PROD | -3.84 | 4 (14) | 879 | 0.990 | 5.91 | 0.41 / 4.05 | 19.36 | 24.6 | 0.00 | 0.000 | +0.5 / +7.0 (2) |
| 16 | queue | GROK | 0.00 | 0 (0) | 940 | 0.990 | 6.42 | 0 / 0 | 31.84 | 3.2 | 0.01 | 0.000 | - |

**Paired, per market.** 16 slots/queue: GROK - PROD = +3.84 +/- 3.36 (n=2 markets with fills). That is the avoided PROD loss, inside 1.2 SE. Every other cell has at most one market that differs.

**Sensitivity.** Grok with a 20 s decision horizon instead of 120 s (closer to the realized order life; see below) at 16 slots gives the same result in all three fill models: 0 fills, 3.1 ticks behind, 940 orders. The score scales almost proportionally with the horizon, so the ranking does not change.

**Why Grok trades nothing.** At 16 slots Grok refuses:

* 92,052 decisions as `no_positive_set`;
* 31,387 for no settled fair;
* 79 on the worst-case unpaired cap.

Once the adverse-selection cost is charged at the calibrated or production markout (1.35-2.5c), almost no touch quote has positive joint EV against the conservative fair. The few positive sets are about 3 ticks behind, where edge per fill is larger. Those bids are re-quoted every time the touch moves (cancel rate 0.99; 12.7 resting contract-hours over 852 orders of 1-5 lots at 2 slots, i.e. roughly 10-55 s per order), so they are never at the touch long enough to fill under any of the three models.

* **Quote competitiveness.** Grok's resting time-weighted depth is 3.2 ticks; PROD's is 6.6-25 ticks. PROD's figure is inflated by pause-depth and ladder level-2 bids. Grok is closer to the touch but never at it.
* **Capital and exposure.** At 16 slots Grok rests more capital (6.42 vs 5.88 $ time-weighted). Its worst-case committed peak is higher (31.84 vs 19.36 $), because two-sided sets at several markets are allowed by its per-market worst-case test and are then clipped only by the campaign cap. It accumulates no inventory (0 unpaired).
* **Incentives.** Both arms are essentially zero (0.004 $ theoretical at best). Two-sided resting within 3c almost never happens with either controller, and the programme target sizes (about 4,500) dwarf our 1-5 lots.

## 5. Runtime and build verification

| check | result |
|---|---|
| `tests/test_grok_controller.py` | 22 passed |
| full pytest | 26 failed / 7,670 passed. The 26 failures are exactly the known `$S/fb_f.txt` set: none new, none fixed. |
| `flags_on_runtime.py`, PMUS_GROK_ENGINE=1 + retain + quote search, 400 steps: base, AB_STRESS, AB_STRESS_LOTS, AB_STRESS_SAME ($6.50 stop) | PASS x4, on the host (3.13) and inside the image (3.11). Zero `_error` kinds. Zero AttributeError/TypeError/NameError raised in src/. Openings after breach 0. Duplicate orders 0. The only market_error lines are the harness's injected BatchAmbiguous re-raises. Grok refusals are logged as `side_refused:grok:*`. |
| flag-off equivalence vs 7695b019c (`flag_off_equivalence.py`) | IDENTICAL log and book in 7 configs: 4; 2+PS+report; 16; 4+PD+rot; 4+rot2+safety; 16+PD+rot2+$6.50 pilot+final gate+report; 16+safety, 80 rounds. |
| image | Clean build from `deploy/pmus_spring_l5/Dockerfile` (CA-bundle variant, not committed), from `git archive` of the commit. It now copies `pmus_grok_controller`, `pmus_grok_adapter`, `pmus_fees` and the calibration JSON, which are also in `railway.json` watch patterns. In the image the calibration loads and `GROK_ENGINE` defaults False. The harness ran in a test-only layer (pytest added) on top of the unmodified image. |

## 6. Recommendation

**Keep the existing controller as the decision engine. Do not enable PMUS_GROK_ENGINE for trading. Adopt three of Grok's corrected elements into the existing controller, one flag at a time, each through the same equivalence and runtime tests.**

1. **Fail-closed inventory (defect 1).** Adopt this one first. In 7695b019c an unreadable state file still starts the Book empty, which reads as flat. `Book.load_failed` now exists; the existing new-exposure blocks should refuse on it as the Grok path does. This is a safety improvement regardless of the controller.
2. **Joint worst-case exposure over fill subsets, including uncertain reservations and the replica's completions (defect 5).** Use it as an extra admission check beside the campaign caps. It is what the existing per-order caps approximate.
3. **Set-level incentive accounting (defect 3) and fill-independent capital cost (defect 4).** Use these in the reward-allocation advisory, which today scores per market and per side. Shadow only until a reward is actually credited.

Do not adopt Grok's quote placement or sizing. On the held-out day it produced no fills under any fill model. At 16 slots its peak commitment was higher (31.84 vs 19.36 $). The cause is structural: its calibrated adverse-selection charge removes almost every touch quote, and the deeper quotes it keeps do not survive the engine's re-quote churn.

The calibrated fill hazard (defect 2) is worth keeping as a measurement tool. It replaces the replay's fixed `fill_loss` constants and gives a conservative, tape-checked fill estimate. It should also be refit when sized tapes from more days exist.

**Evidence quality: low.**

* There is one held-out day.
* PROD has 0-7 fills per cell, with markets of n = 1-2.
* Every P&L difference is within about 1.2 SE of zero.
* The incentive proxy rests on an assumed 24 h pool basis.
* The fill model is calibrated on 2 h of one evening (21 Nov) and is conservative on 28 Nov.

The recommendation rests on mechanism (why Grok cannot fill, and the safety value of its fail-closed inputs), not on a P&L difference. Neither controller shows positive expectancy on this day at a confidence that would justify more risk.
