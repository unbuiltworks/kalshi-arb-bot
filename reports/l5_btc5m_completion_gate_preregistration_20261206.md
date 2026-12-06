# BTC5m completion-probability gate for same-side EXTEND: pre-registration (6 Dec 2026)

**Status.** Written and pushed BEFORE the controller option exists, BEFORE any historical "how often would it
block" description is computed, and BEFORE any window after this file's commit time has been looked at. Research
and engineering only: no Railway write, deploy, arming or order. **NOT AUTHORIZED** for live use; any live run
needs a separate owner approval and is sequential after the sports edge-taker (owner order, issue #251).

**Labels.** Every outcome below is SETTLED (venue-confirmed fills priced at the settled outcome, fees as charged)
on NEW live windows. Not replay, shadow P&L or realized P&L. Rewards and rebates are 0 (none source-confirmed).

**L5 fidelity status:** L5 replication in validation (unchanged). This is a Phase-2 adaptation measured against the
deployed L5-style controller, not a redefinition of the policy: EXTEND stays a first-class action; the gate only
asks it to WAIT while the pair it creates is unlikely to be completed.

## 1. Hypothesis (source: `reports/l5_btc5m_lifelines_fill_20261206.md` §4–§5)

H1. Among same-side extension placements of the deployed controller, those whose train-fitted probability of
pairing the resulting heavy inventory before expiry, P(complete), is below the train lower tercile lose money per $
(residual directional loss on the unpaired part), and those above it do not. Out of time (48 test windows):
LOW −14.6c/$ [−29.7, −3.9] (35% paired), MID −7.3c/$, HIGH +2.8c/$ [+0.6, +5.0] (99% paired). Small samples
(20–24 windows per cell): a hypothesis, not a rule.

H2 (policy). Deferring (not banning) those extensions raises settled net per $ deployed without giving up most of
the volume (owner: redirect capital from consistently losing acquisition sequences, keep volume, "win-win growth").

## 2. Frozen model

* File: `reports/evidence/btc5m_lifelines_20261206/completion_model_train.json`, **sha256
  `aee52a3883b9143c3272fb1b7a710c4d1109dad51c805a88481428566256335b`** (version `btc5m-completion-v1`, split
  `2026-12-05-1200z`, 341 train states, fitted by `scripts/l5_btc5m_eval/lifelines_fill/completion.py`, sha256
  `7c695a5a…616dac68b`, commit `d3ef2abf1`). The controller ships these exact bytes; it verifies the sha256 before
  use. No refit, no recalibration, no new covariate.
* Cut point: **CUT = 0.8527956718798222** = the train lower tercile of P at the placing STEP over train EXT states
  (`completion.json` sha256 `76bc6643…13623ffc`, key `attribution_at_placement.train_terciles[0]`).

## 3. Frozen feature computation (decision time, per candidate order)

A decision's PLACE op is an **EXTEND candidate** iff all hold: intent BUY; `post_only` true (maker); reason is not
the opt-in recovery's (`STRADDLE_RECOVERY`); the market inventory is not flat (UP qty > 0 or DOWN qty > 0); and the
order's side holds at least as much as the other side (q_side ≥ q_other, the research EXTEND geometry). Every other
op (completions, light-side legs, opening legs, takers, recovery, cancels) is never evaluated and never changed.

For a candidate (side s, limit price x, qty q), with inventory (q_s, cost_s), (q_o, cost_o) as handed to `decide()`,
the YES book (bid, ask) of the step and t = seconds into the window:
1. heavy = s, light = other side. Assume the order fills at its limit: Q = q_s + q, avg_h = (cost_s + q·x)/Q.
2. light own bid: UP → bid; DOWN → round(1 − ask, 4).
3. gap_ticks = max(0, ceil(round((avg_h + light_bid − 0.96)/0.01, 6))), clipped to 0..30.
4. imb_qty = Q − q_o (shares). t0_min = t/60. kind_EXT = 1.
5. n_grow = min(10, 1 + G): G = number of inventory-growing fills so far in this market, from the lane's own
   ledger: filled orders in `created_at` order (ties by client order id), each order's cumulative filled qty taken
   as one fill on its side; a fill grows when |UP − DOWN| strictly increases.
6. lp = Σ_c coef_c·(x_c − centre_c) over kind_EXT, gap_ticks, imb_qty, t0_min, n_grow (model file values).
7. H = H0[clip(floor(300 − t), 0, 300)] (the file's 1-s grid). **P = 1 − exp(−H·exp(lp)).**

Any unreadable input (no book, t unreadable, qty/price/cost unreadable, Q ≤ 0) or any model problem (file missing,
sha256 mismatch, malformed) → P unavailable → **no change** (the order is treated as baseline), logged with a reason.

Known approximation, declared now: the research priced the placement state with the fill-time inventory; the
controller uses the decision-time inventory plus this order. They coincide when no other fill lands between
placement and this fill (86% of fills arrive on the first STEP). The controller definition above is the operational
one for all new data.

## 4. Frozen decision rule (option `L5_BTC5M_STRADDLE_COMPLETION_GATE`)

* **OFF** (default; unset, empty or any other value): nothing is computed or logged; byte-identical to the base.
* **SHADOW**: computes P and the would-be decision for every EXTEND candidate of every step and logs them on the
  STEP line; orders are byte-identical to OFF.
* **ON**: in the treatment arm, a candidate with **P < CUT is BLOCKED**: it is not sent this step. P ≥ CUT or P
  unavailable → sent unchanged. With `L5_BTC5M_STRADDLE_COMPLETION_GATE_ARM=ALTERNATE` the arm is a pure function
  of the slug's 5-minute window index i (since 00:00Z): **T iff (i // 2) % 2 == 1**, else C; an unparseable slug is
  C. C windows run SHADOW logging. The pairing (i // 2) is orthogonal to the odd/even arms of the no-avg-down and
  open-offset probes, so it never aliases them. Without ALTERNATE, ON is T in every window.
* **Reallocation, exactly (BLOCK = WAIT, not a ban).** The blocked order is not sent; no other op of the step is
  changed (no resize, no reprice, no added order); cancels in the same decision proceed. Its notional is never
  reserved or charged, so the side cap headroom, the unmatched/loss rooms and the order budget stay available to
  every later step's unchanged baseline decision: a completion (never gated), the same-side extension again once
  P ≥ CUT (re-evaluated every step), or a new opening after the window returns to flat. A resting extension is
  never cancelled by the gate. Per step, the sent set in T is a subset of the baseline set; across a window, later
  orders may differ because the state differs (that is the reallocation), always inside the unchanged caps.

## 5. New data

Only live BTC5m windows whose slug start time is **after this file's commit time**, run by a build containing this
option. The 155 logged windows (incl. the 122 current-build windows) and anything before the freeze are excluded.
Model, CUT, features, arm function and metrics are frozen; changing any of them requires a new pre-registration and
new windows. Same lane parameters in both arms (same process, same caps and clip): equal-capital by construction.

## 6. Stage A — mechanism replication (SHADOW evidence, no behaviour change). Runs first.

* Data: every non-T window with SHADOW logging (GATE=SHADOW, or the C arm of ALTERNATE).
* Unit: extension lots of the FIFO lot lens (`net_per_dollar/sequence_lens.py`, as in the source report: a lot is
  the unmatched remainder of a non-opening, non-recovery fill), joined to the P logged for its placing order (match
  on side, price, qty within the placing STEP line; ambiguous or unlogged lots are excluded and counted).
* Metric: settled net per $ of LOW lots (P < CUT) minus that of the other lots; window-cluster bootstrap (resample
  windows), B = 10,000, seed 20261206, 95% percentile CI.
* Minimum sample: ≥ 40 LOW lots in ≥ 25 distinct windows and ≥ 80 other lots. One extension to 2× allowed.
* **REPLICATED** iff the CI upper bound < 0. Otherwise NOT REPLICATED; after the one extension, H1 is rejected and
  Stage B is not run. Secondary (reported only): Brier/AUC of P against "heavy qty paired by expiry" on filled
  candidates vs the train base rate by distance bucket.

## 7. Stage B — policy test (primary). Only after Stage A REPLICATED and an owner approval.

* Data: GATE=ON, ARM=ALTERNATE windows; a window counts when capital deployed > 0.
* **Primary metric:** r_arm = Σ settled net P&L / Σ capital deployed (filled qty × fill price + fees) per arm;
  **Δ = r_T − r_C**; bootstrap resampling windows within each arm (per-window clusters), B = 10,000, seed 20261206.
* Looks: **Look 1 at ≥ 150 windows per arm** — PASS iff 99% CI lower bound > 0; STOP-FAIL iff 99% CI upper < 0;
  else continue. **Final look at 400 windows per arm** — PASS iff 95% CI lower bound > 0, else NOT PASSED.
  Power, declared: per-window SD of settled net/$ ≈ 26c on the 121 current-build windows; SE(Δ) ≈ 1.2c at 150/arm
  and ≈ 0.75c at 400/arm; the source effect (+0.5 to +1.8c/$ if LOW extensions simply vanish) is near the
  detection limit. An inconclusive result is reported as inconclusive, never as a pass.
* Secondary (reported, not decisive): net $/window; capital/window ratio K_T/K_C; fills/window; extension-lot net
  per $ by arm; completion rate; unpaired qty at expiry; worst window loss; equal-capital Δ$ = Δ × K_T.
* **Promotion-eligible** only if: primary PASS; volume guardrail K_T/K_C ≥ 0.80 (point estimate); safety audit
  clean (every T step: sent ⊆ logged baseline, no completion/taker/recovery/light-side/opening op blocked, no size
  or price change, gate-unavailable ≤ 5% of T candidates — above 5% the run is INVALID); Stage A REPLICATED.
* Harm stop at any time: the existing campaign loss halts apply unchanged; the gate adds no new risk path.

## 8. Not done here

No cut tuning, no second model, no blocking of completions, no taker change, no size change, no evaluation of
outcomes on the 122 windows as evidence for this rule (the historical block rate will be described only).
