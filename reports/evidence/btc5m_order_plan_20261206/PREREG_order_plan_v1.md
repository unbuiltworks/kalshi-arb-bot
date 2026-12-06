# PRE-REGISTRATION (FROZEN): BTC5m whole-order-plan selector PS1 vs the current controller — v1, 2026-12-06

Frozen before any held-out window is downloaded or simulated. The sha256 manifest `PREREG_order_plan_v1.sha256`
covers this file and every file it names; it is committed and pushed on `claude/l5-dynamic-inventory-payoff-bh8snk`
before the first held-out download. Research only: no order, deployment, arming or Railway change. Every P&L is
SIMULATED (replay on PMData books that contain none of our orders); none is shadow, live, filled, settled or realized.

## 1. Question

At each BTC5m decision STEP, does choosing among complete acquisition plans by expected net settled P&L (causal
execution model + `src/l5_order_plan_value.evaluate_plan`) earn more total net than the current controller, beyond
what trading less or re-pricing at random would earn, under conservative execution, on windows no study has used?

## 2. Frozen components

| item | file | content |
|---|---|---|
| execution model | `exm1_model.json` (EXM1) | P1 = P(fill before next STEP) and a = E[own mid 60 s after fill (settlement past 290 s) − decision mid \| fill], by (NEW/AGED, OPEN/EXTEND/COMPLETE, depth, time left, own price), shrunk to parents (m 20 / 30). Joint structure: conditional independence given the settlement outcome, prior = decision mid. Fitted on the 90 PMData windows of Nov 8–14 (all used earlier) with the release controller ± 1–3 tick re-pricing, hbt RA/SLOW + extra rejects. κ(role) from 74 live train windows (decision-invariant: κ scales P1 within a role only). |
| selector + controls | `scripts/l5_btc5m_eval/order_plan2/op_core.py` | `Selector` (PS1), `Rand`, `Outer` (conservative rejects), metrics |
| runner | `.../order_plan2/op_sim.py` | arms, CIs, verdict |
| held-out set | `manifest_heldout_v1.json` + `.../order_plan2/op_manifest.py` | 60 windows: 30 × 2026-11-07, 30 × 2026-11-15 (window end ≤ 03:44Z = manifest time − 21 d − 1 h); catalog slugs with no status-200 ledger row; sha256(slug)-descending per date, round-robin. 120 downloads (ledger 180 → ≤ 300; ≥ 300 of 600 stay reserved). Outcome-blind. |
| fit / checks | `.../order_plan2/exm.py`, `exm1_fit.json`, `exm1_fit_out.txt` | the fit and the live held-out calibration (48 windows) already run |
| evaluator | integrated tip `l5-order-plan-integration` (`/home/user/wt-oplan2`), `src/l5_order_plan_value.py` at commit 512dba11f | |
| controller | release 8f2cbe6f6, `ctl.params(C, **ctl.TAKER_KW)` (live params + completion-only taker) | |

## 3. The menu and the selection rule (PS1)

Each STEP, after the controller's `decide()`:
* every controller post-only BUY PLACE (opening one or both sides, same-side extension, completion, replenishment
  after a fill, recovery) gets the menu **KEEP / DEEPER_1 / DEEPER_2 / DEEPER_3 / DROP** (re-price 1–3 ticks below
  the controller's price, ≥ 0.01; same side, same quantity); the option with the largest EXM1 one-STEP EV
  q·P1·(mid + a − price) is chosen if > 0, else DROP (stop adding / preserve capital);
* every resting maker buy not already cancelled whose AGED EV < 0 is CANCELLED (cancel / reprice: the controller
  re-places next STEP if it still wants it);
* the completion taker and every controller CANCEL pass through unchanged; nothing is ever enlarged or added
  above the controller's price, so every PS1 plan lies inside the controller's own risk envelope;
* the chosen plan (pending = kept resting buys, additions = chosen PLACEs, scenarios = EXM1) is scored with
  `evaluate_plan` under limits side 0.30, total 0.40, unmatched 0.10, loss 0.20, lock floor +0.01 when the confirmed
  floor is ≥ +0.01; a block the controller's own plan does not have drops the lowest-EV addition.
Quantity changes other than DROP are not in the menu: settlement EV is linear in quantity, so a smaller clip is
dominated whenever the full clip is feasible (the controller already sizes to its caps). Risk reduction is never
counted as profit; no reward, rebate or cancel credit is modelled.

## 4. Arms and execution

* **C** (control): controller unchanged. **PS1**: C + selector. **RAND** (same-volume random control): PS1's per-window
  drop rate, deeper-shift distribution and resting-cancel rate applied at random to C's orders, 10 seeds, averaged.
* **Equal-capital control**: Δ net per $ deployed (Σ net / Σ capital, capital = cost + fees) vs C.
* **PRIMARY execution (deciding)**: hftbacktest 2.4.4 RiskAverse queue, SLOW latency (0.313 s entry, 0.05 s
  response) and extra post-only rejects with p = 0.2020 (hbt SLOW 14.9% → live 32.1%), common random numbers per
  (window, t, side, price, qty).
* **Secondary (reported, not deciding)**: hbt RA/OBS without extra rejects; CLS CAL (5 seeds). C vs PS1 only.
* Settlement: `hbt_benchmark.infer_settlement` (INFERRED); AMBIGUOUS windows are excluded and listed.

## 5. Metrics and statistics

Per window: total net settled P&L, matched-pair P&L, residual P&L, fees, capital, net per $, fills, matched
contracts, lock-floor preservation (windows reaching a confirmed floor ≥ +0.01 and ending ≥ +0.01). Paired
window-cluster bootstrap (4,000 resamples, seed 7), 95% two-sided intervals (one primary policy, no multiplicity
correction).

## 6. Pass criteria (all required, PRIMARY execution, held-out set)

1. Δ net/window, PS1 − C: CI lower bound > 0.
2. Δ net/window, PS1 − RAND: CI lower bound > 0.
3. Δ net per $, PS1 − C: CI lower bound > 0 (equal capital).
4. Guards: PS1 fills/window ≥ 0.5 × C; PS1 matched contracts ≥ 0.5 × C.

## 7. Consequences

* **PASS** → implement PS1 behind a default-off controller flag in the worktree (off = byte-identical decide() and
  executor; targeted + full suite + parity), deliver bundle/patch, and write a bounded BTC5m live authorization
  package marked NOT AUTHORIZED. **FAIL** → nothing is implemented; the integrated, parity-verified evaluator bundle
  is delivered; no re-tuning on the held-out set and no further downloads for this hypothesis.
* Disclosed before freezing: an in-sample design run on the 90 training windows (the model's own fit data;
  `design_train.json`): PS1 − C +$0.0045/w [−0.0002, +0.0102], PS1 − RAND +$0.0038/w [−0.0005, +0.0087], Δnet/$
  +3.1c [−1.3, +8.2]: it does not pass even in sample. Nothing was changed after it.
