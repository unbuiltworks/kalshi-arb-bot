# BTC5m dynamic execution, part 2: whole-position value, sequences, and one actionable change (2026-12-05)

**Status.**
- Research plus two **default-off** commits on top of the evaluator `c1ec6a58c`:
  - `2fa9af488`: the evaluator reports value by source and risk separately;
  - `8f2cbe6f6`: a completion depth cap.
- Nothing is deployed or armed.
- No limit, cap, taker permission or authorization gate is changed.

**Labels.**
- Replay figures are settled values of actual fills, dropped or kept.
- Model figures are expected values under a stated model.
- Neither is realized P&L.

**Evidence:** `reports/evidence/dynamic_execution_20261205/`.

This report follows part 1, `l5_btc5m_dynamic_execution_audit_20261205.md`, and answers the owner's review of it.

## 0. Which steps were analysed

| Population | Steps | Windows |
|---|---|---|
| All recorded steps (131 windows) | 5,458 | 131 |
| **Current build** (from 2026-12-04 14:05Z) | **4,244** | 98 |
| Current build, armed | 4,244 | 98 |
| **Current build, armed, two-sided book: the population analysed** | **3,443** | 98 |
| Excluded: `BOOK_UNUSABLE` (decided-market tail in minutes 3–4, one side of the book empty) | 791 | |
| Excluded: `SYNTHETIC_VENUE_FINAL` (the venue's final-state row) | 10 | |

- The "4,234" in my earlier summary was a typo, not a data count. The correct figure is **4,244**.
- No action can be priced on the 801 excluded steps. They are not "HOLD" decisions.
- The fill-based studies use **831 fills in 97 windows**. One current-build window had steps but no fill.

## 1. Did the evaluator mix risk reduction into profit? It now keeps them apart (`2fa9af488`)

Part 1 ranked every action on a single EV number and reported only the worst outcome beside it. **It did not separate the components the owner listed.** Each candidate now carries:

| Component | Field | Counted in EV? |
|---|---|---|
| Incremental expected trading profit | `value.ev_trading` = P(fill) × q × (fill-time edge − fee) | **yes** |
| Expected rewards | `value.ev_reward`, calibrated per market and side | yes, kept separate |
| Expected maker rebates | `value.ev_rebate` | yes, kept separate |
| Subsequent acquisition (sequence) | `value.ev_continuation`. Credited only from a **measured** table of completion probability × fill-time completion edge, by minute × price class. Default: none. | yes, kept separate |
| Naive standalone figure | `value.ev_naive_at_placement_mid`. Its gap to `ev_trading` is the adverse selection a fill carries. | no (reference only) |
| Improvement in the guaranteed payoff | `risk_if_filled.d_guaranteed` and its fill-weighted `expected_d_guaranteed` | **no** |
| Reduction in downside | `risk_if_filled.d_expected_shortfall` | **no** |
| Reduction in settlement variance | `risk_if_filled.d_variance` | **no** |
| Capital and risk capacity used or freed | `risk_if_filled.capital`, `d_unmatched_qty`; hard-cap room | **no** |

- `ev_total` is exactly the sum of the four EV sources; this is tested. Risk never enters it.
- **`best_guarantee`** names the feasible buy with the largest fill-weighted rise in the guaranteed payoff, at EV ≥ −tolerance, and reports its EV cost beside it.
  - It is ranked on the fill-weighted expectation. A deeper rung guarantees more *if* it fills, but fills less often, so it is not assumed better.
- An optional `risk_tiebreak` (off by default) picks that buy when nothing has positive EV. It is labelled `RISK_AT_NON_NEGATIVE_EV`, never profit.

**Why this matters.** Under a calibrated fair value, a buy's contribution to expected settlement payoff is exactly q × (fair − price − fee). Locking a pair below $1 produces a guaranteed profit equal to the sum of its legs' settled values.

- So the pair margin is **not** extra expected profit beyond the legs.
- When we lock, we exchange expected value for certainty at the price the fill carries.
- That exchange is real and worth reporting. It is risk, not profit.

## 2. Does the evaluator HOLD when a buy could secure or raise a guaranteed profit? Yes, and that is now reported (`guarantee_replay.txt`)

These figures are under the zero-edge baseline, over the 3,443 steps.

| | Steps |
|---|---|
| Best action by EV was HOLD | 3,443 (all) |
| A feasible buy raises the guaranteed payoff at EV ≥ −$0.0005 | **2,282** |
| … and makes the guaranteed payoff ≥ 0 | **970**: 649 turn negative into ≥ 0; 321 raise an existing lock |
| … and the controller already had a buy **live on that side** | **2,108 (92%)** |
| … live at or above the evaluator's price | 226 |
| Hard limits block a guarantee-raising buy | 9 candidate instances in 3,443 steps (the side cap) |

1. **The controller is not passing these up.** In 92% of those steps it already works the guarantee-raising side.
2. **The difference is price.** The controller rests at the pair-cap price (0.96 − held cost), usually below the evaluator's rung. The evaluator's rung is nearer the touch, where the fill probability is higher.
3. **Is resting at the touch more profitable?** Settled value of our completion fills by depth below the side's bid at placement, current build (`depth_by_reason.txt`):

   | Depth at placement | Settled value per contract | 95% CI |
   |---|---|---|
   | Cross or inside the spread | −7.7 c | |
   | At the touch | −3.8 c | [−11.1, +3.9] |
   | 1–3 ticks below | +5.5 c | |
   | 4–9 ticks below | −0.8 c | |
   | **≥ 10 ticks below** | **−20.4 c** | **[−37.8, −2.3]** |

   - Moving completions to the touch buys certainty at about 0 to −4 c/contract. That is a risk-preference choice, not profit.
   - The one clear loss is the **deep** end (§4).

## 3. The seven investigations

| # | Question | Finding | Verdict |
|---|---|---|---|
| 1 | Dynamic quantity and price | • **Price:** the touch is the best measured rung (47% fill, 0.6 c below mid, +60 s markout −0.0 c). Inside or crossing loses −7.9 c/contract settled. Deep resting completions lose −18 to −20 c.<br>• **Quantity:** with no measured edge, EV is flat in quantity. Size only trades variance. | Price: **act at the deep end (§4)**. Quantity: no EV lever in BTC5m. |
| 2 | Multi-step acquisition economics (`sequence_econ.txt`) | Every excess-creating fill (461 lots) is followed through what actually happened. No completion probability is assumed.<br>• Completed 78% overall: 91% in minute 0, 82% in minute 1, 69% in minute 2, 38% in minute 3, 29% in minute 4.<br>• Cheap side in minutes 3–4: 11–13%.<br>• Completion legs carry **−1.9 c** fill-time edge (+60 s).<br>• **Sequence value** (lot plus the completions matched to it): **−0.7 c/contract [−2.5, +0.8]**. No cell is positive except "minute 1, rich" (+2.5 c [+0.6, +4.3]); that is 32 lots, and with 15 cells about 1 false positive is expected. | **No profitable sequence.** The table is now an evaluator input: `continuation` and `completion_edge`. Under it the sequence credit is about zero (+$0.006 summed over steps). |
| 3 | Maker replenishment after fills | A same-side fill within 30 s of a same-side fill: sequence −1.1 c [−3.1, +0.7] on the current build and −1.9 c [−3.7, +0.1] on all windows. Other fills: −0.3 c / +0.2 c. | **Reject faster replenishment.** If anything, refills are slightly worse, but not significantly. |
| 4 | Capital recycling | • This venue path has no pre-settlement merge; capital returns at settlement, within 5 minutes.<br>• Side caps block a guarantee-raising buy in 9 candidate instances in 3,443 steps; they bind on about 3% of sized fills.<br>• Freed capital has nowhere positive-EV to go in BTC5m. | **Not the binding constraint in BTC5m.** It matters only once a market has a positive input. |
| 5 | Fill-time fair value vs placement-time mid | • At the bid, the 0.6 c discount is fully reversed by +60 s.<br>• Summed over steps, the naive placement-mid EV of the best guarantee buys is **+$1.38**; the fill-time trading EV is **−$0.09**. The whole gap is adverse selection.<br>• Completion legs −1.9 to −2.4 c; deep completions −20 c.<br>• **Strongest new signal (sports tape, research agent):** maker fills that **empty the best level** mark out **−3.3 c** after 30 s; fills where the level survives mark out **+1.7 c**. The difference is +6.2 c, t 9.7. | Evaluator now uses fill-time edge. **The queue-position split is being measured on our own BTC5m and sports fills** as the next edge input. |
| 6 | Market-specific reward-adjusted value | • Per-market reward, rebate, fill and edge tables are supported.<br>• Sports rewards: $25.10 lifetime, **$0 since 26 Nov**. Imbalance-creating sports fills lose −4.6 c/contract, so rewards would need to exceed that.<br>• The crypto reward-eligibility scan is still running. | **No market yet has a measured positive input.** |
| 7 | Do caps or fixed thresholds block demonstrably profitable sequences? | • **Caps:** no. Under every measured model, no positive-EV action is blocked by a hard cap.<br>• **A fixed threshold does cause a loss:** the pair-cap completion price is a budget ceiling, not a market price. When the deficit side is far above it, the order rests deep and fills only when the price runs through it. | **Act: completion depth cap (§4).** |

**On the zero-edge baseline.** HOLD winning under zero edge is not proof that every strategy has zero edge. It says only that none of the **candidate actions** has positive EV under **these measured inputs**. The candidates were maker rungs, takers within depth, and sequences under the live completion policy; the inputs were markout-by-depth, settled-by-depth, completion adverse selection and measured continuation.

Strategies outside that set are not excluded, for example:
- queue-aware placement;
- other markets;
- calibrated rewards.

The evaluator takes those as inputs when they are measured.

## 4. Actionable: completion depth cap (`8f2cbe6f6`, default off)

**`L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS=k`.**
- A non-recovery buy on the **deficit** side priced more than k ticks below that side's bid is not placed.
- A resting one that deep is cancelled, unless a cancel is already in flight or planned.
- It **only removes** buys. It never adds, enlarges or reprices one, and never touches recovery or the heavy side.
- Unset, decisions are byte-identical. A bad value reads as 0, the strictest.

**Evidence** (`completion_depth_grid.txt`). The grid was fixed in advance at k = 5, 7, 10, 15. The control drops the same filled quantity at random from shallower completions, 2,000 draws.

| Sample | k = 7 | **k = 10** | k = 15 |
|---|---|---|---|
| Current build (97 windows) | +$0.406, beats 98.7% | **+$0.345 (36 fills, 24 windows), beats 98.7%** | +$0.188, beats 93% |
| Current, first half | +$0.071, beats 77% | +$0.053, beats 75% | +$0.004, beats 52% |
| Current, second half | +$0.335, beats 98% | +$0.293, beats 98% | +$0.184, beats 92% |
| Early build (33 windows) | −$0.066, beats 25% | −$0.055 (8 fills), beats 27% | +$0.011 |
| All 131 windows | +$0.340, beats 96% | +$0.291, beats 95% | +$0.198, beats 93% |

**Grade: moderate.**
- Both current-build halves agree in sign. The second half is strong; the first half is weak. The small early sample disagrees.
- The mechanism is principled: a deep resting buy fills only on a run-through. The calibration agent's independent proxy simulation also finds deeper maker bids worse.
- Proposed setting: **k = 10**, the depth bucket fixed before this test.
- Size: about **+$0.0035/window** in replay. That is larger than the late cutoff (+$0.0006) and comparable to the guard.
- Guard + cutoff + depth cap is roughly **+$0.0056/window** over lock-and-grow alone, in replay.
- The replay drops fills by depth at placement. The live rule also cancels orders that become deep later, which the replay cannot see.

**Tests: 7.**
- Off identical.
- Only removes, and only deep deficit-side non-recovery buys (1,200 random states, with guard, cutoff and lock mixed in).
- A deep resting completion is cancelled; recovery is kept.
- Env parsing.
- An unreadable parameter is the strictest.

**Regression:** `pytest tests/ -k "btc5m or action_value"` on a clean checkout of `8f2cbe6f6`: **2,641 passed, 0 failed**. That is the 2,619 of the guard release plus 22 new.

## 5. What this means, and next steps

**BTC5m.** The evidence-backed improvements are subtractive:
- the guard;
- the cutoff at 180 s;
- the depth cap at 10 ticks.

Together they are worth about **+$0.006/window** in replay. At 288 windows/day that is about **$1.6/day** at current limits. The measured maker edge is zero, so no amount of dynamic sizing turns BTC5m into the $480/day engine.

**Proposed sequence** (each step a separate authorization):
1. Run the **2-hour guard validation** on `084fbd031` (prepared; regression 2,619 passed, 0 failed).
2. **Then one 2-hour run with the cutoff at 180 and the depth cap at 10**, on a release that contains `8f2cbe6f6`. Decisive checks:
   - 0 extending contracts after 180 s;
   - 0 completion fills from orders more than 10 ticks below the touch;
   - safety.

   Both rules are fidelity-checkable in one run, so they need not be tested separately.

**The profit search moves to edge inputs**, in this order:
1. **Queue-position fill-time fair value**, on our own fills. Measuring now. It is the only signal with a large, significant effect (+6.2 c, t 9.7).
2. **Reward-eligible crypto and sports markets** where the calibrated reward exceeds the measured adverse selection. Crypto scan and calibration agents are running; the sports reward share at our size is being measured.
3. **A default-off decision mode** in which the evaluator chooses quantity and rung, within the hard limits, for a market with a measured positive input. It is proposed only once one exists.

## 6. Addendum (21:10Z): queue position and rewards measured, both rejected

- **Queue position is rejected as an action input.** On our own BTC5m fills, measured on a step-book proxy:
  - fills that empty our level mark out −5.3 c;
  - fills where the book moves through our price mark out +5.4 c.
  - But that split is only known **after** the fill. Placement-time queue measures do not predict it: AUC 0.47–0.49, and class rankings flip between days.
  - On the sports tape, the held-out AUC is 0.527.
- **Maker edge at the touch, by market** (hypothetical 1-share orders on the recorder tape, +60 s):
  - tennis −1.5 to −2.5 c;
  - table tennis moneyline −3.8 to −5.0 c;
  - table tennis props about −6 c;
  - BTC15m about 0.
- **Rewards at our size** do not cover that adverse selection in any programme: 4× to 850× short. The venue has paid $0 since 26 Nov.
- **Priors for the evaluator's model tables:** `reports/evidence/dynamic_execution_20261205/market_edge_priors.json`.
- **Where this leaves the profit search:** no market measured so far has a positive maker input. The remaining candidates are the crypto reward-eligibility scan and the BTC5m calibration study, both running.


## 7. Addendum (event-conditioned acquisition): what the book and the index show before a fill

**Status.** Research only. No code change was made and none is proposed yet. All figures are replay values on venue-confirmed fills, priced at settlement. They are not realized P&L.

**Evidence.**
- `event_conditioned.txt` and `moved_against_grid.txt`, both under `reports/evidence/dynamic_execution_20261205/`.
- Scripts: `scripts/l5_btc5m_eval/dynamic/event_conditioned.py` and `moved_against_grid.py`.
- The step log is about 5.5 s per step.

### 7.1 The underlying index gives no pre-fill signal at step resolution. Rejected.

We compared the venue's own BTC index, through the controller's `p_up`, with the book at the last step before each fill.

| Index lean before the fill (current build) | Settled value per contract |
|---|---|
| Index says the side is worth much less than the book (< −5c) | **+2.2c** (wrong sign for adverse selection) |
| Index agrees with the book (±2c) | **−5.2c** |

- Extensions with lean < −2c looked good at +5.9c settled. The sign **flips by day**: +5.6c on 12-04 and −4.8c on 12-05.
- The index gives no actionable lead over the book.
- Related-market lead, BTC15m before BTC5m, is **not tested**. The step log has no BTC15m book. Testing it needs the recorder tape and is listed as a next step.

### 7.2 The book moving against a resting order is a real adverse-selection signal

We split fills by what happened while the order rested:
- book down ≥1c and index down ≥1c ("genuine"): −22c/ct (n 17);
- book down ≥1c, index flat or up ("dislocation"): −14c/ct (n 35);
- book flat and index flat: about 0 (n 632).

So the bad class is defined by the book, whatever the index did.

**The rule tested.** Cancel a resting buy at the first step where its side mid has fallen at least X below the mid at placement. The test is path-based, so it also catches falls that recovered before the fill. The grid X = 1, 2, 3c was fixed in advance. Each result is compared with 2,000 random drops of the same quantity, matched by kind.

| Current build, X = 1c | Fills prevented | Settled value removed | Beats random | Increment over the depth cap |
|---|---|---|---|---|
| All | 62 (3.0 ct, 38 windows) | +$0.517 (+17.2c/ct) | 99.9% | +$0.251, beats 98.2% |
| 12-04 | 26 | +17.8c/ct | 99.3% | |
| 12-05 | 36 | +16.8c/ct | 96.5% | |

- **Timing.** The trigger step is always ≥5.1 s before the fill (median 5.5 s), so a cancel would have had time to act.
- **Thresholds.** 2c and 3c are weaker: +11.7c and +12.8c/ct. Their 12-05 split beats random only 60%, and they add almost nothing beyond the depth cap.
- **Kind.** 97% of the prevented fills are **completions**. This is "do not complete into a side that is being sold".

### 7.3 Why it is not implemented: the requote erases it

The controller re-places a cancelled order at the current bid on the next step, so a cancel-only rule mostly resets queue position.

| Assumption about the requote | Value, X = 1c |
|---|---|
| Never fills (optimistic) | +17.2c/ct |
| Fills the same quantity with the same outcome at min(price, bid at the trigger) (pessimistic) | **+0.2c/ct** |

The rule is only worth something with a **hold-off**: no new buy on that side until the side recovers, or for H seconds.

The step log cannot price the hold-off, because it has no counterfactual fills for orders that were never placed. A hold-off also changes the path: completions withheld leave residual exposure, and the recovery path may then trigger. That needs per-order state passed from the executor, which is new plumbing in money-moving code. On today's evidence the value is at most about $0.005/window (≈ $1.5/day), and it rests mainly on the 1c threshold of a 3-point grid.

**Verdict.**
- The *mechanism* is moderate evidence: an observable book move, ≥5 s ahead, separates the bad completion fills, and it holds on both days.
- The *rule* is **not ready**. Its value lies between +0.2c and +17c/ct depending on the requote, and that cannot be measured from the step log.

**Next, cheap.** Replay a completion hold-off on the recorder's BTC5m trade prints (signed trades plus book). Queue-position fills can be simulated for orders that were never placed. Run it in the same pass as the BTC15m→BTC5m lead test.

**Implications elsewhere.**
- For the evaluator, a fill-time edge model must condition on *book movement since placement*, not on placement-time queue or index lean.
- For sports and crypto, quoting where rewards pay, the same signal says to pull or hold-off quotes on a side that is being sold, rather than requoting into it.

### 7.4 BTC15m as a lead for BTC5m fills: rejected out of sample

The hypothesis and pass rule were fixed before the test: `btc15m_lead/PREREGISTRATION.md`.

**In sample** (15:00–17:05Z, 5 Dec; 24 windows): when BTC15m moved ≥1c against the filled side in the last 10 s, and the BTC5m book had not yet moved, our BTC5m fills settled at −11.3c/ct. Otherwise they settled at +1.9c/ct.

**Out of sample** (4 Dec 14:05–20:00Z and 5 Dec 02:30–04:25Z; 530 fills, 67 windows; 29 log chunks, no gaps):

| Class | Fills | Windows | Settled per contract | 90% CI |
|---|---|---|---|---|
| Against ≥1c | 197 | 54 | +0.7c | [−5.3, +6.4] |
| Not against | 293 | 61 | +2.8c | [−1.5, +6.9] |
| **Difference** | | | **+2.0c** | **[−6.9, +10.9]** |

- By day, the difference is +4.4c on 4 Dec and **−2.4c on 5 Dec**.
- **FAIL on all three conditions.** The difference is below 5c, its CI includes 0, and the sign flips between days.
- The 30-second variant reverses direction out of sample.
- The in-sample effect was noise. BTC15m gives no actionable lead at this resolution.
- Errata on the pre-registration table:
  - its in-sample CIs are 95%, from the script, not 90% as the table header says;
  - the output header of `btc15m_lead.py` carries a hard-coded span label.

  Neither changes the result.

**Evidence** in `reports/evidence/dynamic_execution_20261205/btc15m_lead/`: `oos_result.txt`, `oos_eval.txt` and the OOS tape. Script: `scripts/l5_btc5m_eval/dynamic/btc15m_lead_oos_eval.py`.

**Summary of the event-conditioned workstream:**
- Neither the venue index nor the related BTC15m market predicts which BTC5m maker fills will be adverse.
- The only signal is our own book moving against a resting order. It is real, but only a hold-off rule could use it (§7.3), and that is worth at most about $1.5/day.
- BTC5m dynamic execution is therefore exhausted as a profit source at current limits.
