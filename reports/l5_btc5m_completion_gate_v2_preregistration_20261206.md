# BTC5m completion gate v2 — decision-time VALUE policy: pre-registration (6 Dec 2026)

**Supersedes** `l5_btc5m_completion_gate_preregistration_20261206.md` (v1, sha256 `005c87e4…cf429b79a`, commit
`a5dce2921`, kept unedited) after the owner's scope refinement (~03:05Z): no leakage, value not probability alone,
sizing/replenishment not just blocking, freeze then test on genuinely new data. Written and pushed BEFORE any v2
policy simulation was run and before any window after the v1 freeze exists (none does). Not authorized for live
use. Labels: SIMULATED (CLS on logged/recorded books), SHADOW, SETTLED; nothing here is realized.

## 1. Leakage audit of the v1 inputs (decision time = the placing STEP: book, inventory, time, fills reported)

| file / feature | how it was built | observable before submit? | v2 |
|---|---|---|---|
| completion_model_train `kind_EXT` | inventory geometry | yes | kept |
| `gap_ticks` | fill-time heavy average (+ placing-STEP light bid in the "placement" variant) | **no** (fill-time avg) | rebuilt from decision inventory + this order at its limit |
| `imb_qty` | inventory right after the fill, incl. fills landing between placement and fill | **no** | decision inventory + this order |
| `t0_min` | fill time | **no** | decision time |
| `n_grow` | growing fills up to this fill | **no** | fills reported by the decision STEP + 1 |
| baseline hazard | time since the growing fill, horizon from fill time | **no** (fill timing) | dropped: logistic P(complete by end \| filled, decision state) |
| fillmodel_train `reject` | role, touch/behind, thin queue at placement | yes | simulator only |
| fillmodel_train `hazard` | book state at our price on LATER STEPs | no (tape-driven) | simulator only, never a decision input |

v1's AUC .87 partly rested on fill-time inputs; the decision-time refit has train AUC .78, out-of-time .71
(`v2_fit_out.txt`). The v1 build (`7d89cffd4`) is superseded and must not be armed.

## 2. Frozen model and value (fitted on the 74 TRAIN windows < 2026-12-05 12:00Z only)

* `reports/evidence/btc5m_completion_gate_20261206/completion_value_v2.json`, **sha256
  `c452c0b2c294ec64066e669af10f23f8b4fc69a75f442847590f3f19e41c8a05`**, built by
  `scripts/l5_btc5m_eval/completion_gate/v2_fit.py` (sha256 `f0ac68829847718fe34a339763e6a3681390c2f002486de501fe7cf75fdecfe5`).
* Inputs per candidate (maker BUY, not recovery/completion; OPEN if the window is flat, EXTEND if the order's side
  holds ≥ the other): side, limit x, qty q, inventory (q_side, cost_side, q_other), own bid/ask, own touch size,
  t, growing fills reported so far. Nothing else.
* P_fill: train cells role × location (touch / 1–4 / 5+) × thin touch queue (< 100) × time remaining, Beta-shrunk.
  P_c: logistic on kind_EXT, gap_ticks (0..30), imb_qty, t_min, n_grow (≤ 10).
* **V per share = P_fill · [P_c · (1 − x − c) + (1 − P_c) · (m_h − x − AS)]**: c = light own bid if gap = 0, else
  0.96 − heavy average after this fill (the deeper completion: expensive/deep completions score low);
  m_h − x − AS = residual of the unpaired part marked at the decision book, no directional skill, AS = train
  fill-conditional 30 s markout (−0.30c); maker fee 0 (taker 0.11·p(1−p) where a cross is used); depth enters
  through the queue cell; time through P_fill and P_c.
* Frozen cut points (train EXT/OPEN placements): EXT v_lo 0.00615, v_hi 0.02684; OPEN v_lo 0.01838, v_hi
  0.01860; rho (share V < 0) = 0.

**Declared consequence, before any simulation:** under this valuation no train EXTEND placement has V < 0 (the
unpaired part is worth ≈ the half-spread at the decision book once skill is not assumed), so a pure block arm is
expected to change ~nothing; the economic question moves to **reallocating size by V**.

## 3. Frozen arms (`scripts/l5_btc5m_eval/completion_gate/v2_sim.py`, sha256 `723fffde5685ec9e95187126dd58f899aaf2845a6ca47287c442bfaf1ee785e3`)

* **C** control. **B** block EXTEND with V < 0 (WAIT). **S** value-tiered size for every OPEN/EXTEND candidate:
  ×0 (V < 0) / ×0.5 (V < v_lo) / ×1 (V < v_hi) / ×1.5, kind-specific cuts; an up-size breaching any cap (side
  $0.30, unmatched $0.10, worst-case window loss $0.20, resting orders assumed filled) keeps the controller qty.
  Freed capital stays available to the controller's later completions/openings (caps unchanged). **RS** same-volume
  random allocation: the same multipliers drawn at S's train tier frequencies (1/3 each), same caps.
* **Not evaluable, declared:** re-quoting an extension deeper (level choice). OPEN/EXTEND were only ever placed at
  the touch; P_fill below the touch is extrapolation (the fit picks 5 ticks for 98% of placements). It needs a
  depth measurement probe first. Side choice is covered by S (low-V extension size shifts to high-V legs).

## 4. Data — genuinely new only, in this order

(a) any live BTC5m window after this commit (none yet); (b) PMData BTC5m 2026-11-08..14 tape once the key exists,
converted to STEP books, run through the CLS with the train-only fill model (`CLS_FILL_MODEL`) and the event tape
where available — SIMULATED; (c) forward recorder tape once the BTC5m capture is deployed — SIMULATED. The 122
current-build windows may only be shown as a labelled IN-SAMPLE description (train = model-fit windows, test =
out of time for the fit but hypothesis-generating); never as evidence.

## 5. Metrics and decision (per data set, windows as clusters, paired arms on common random numbers, 5 seeds)

Report for every arm minus C (and S minus RS): total settled net P&L, matched-pair profit, residual
(net − matched), matched contracts (inventory growth), capital, net per $ deployed — each with a 95% paired
window-bootstrap CI (B = 4,000, seed 20261206). **S passes** on a new set of ≥ 200 windows iff: net per $ S − C
CI lower > 0; total net S − C > 0; net per $ S − RS CI lower > 0; matched contracts S ≥ 0.9 × C. B is reported
(expected null). A live A/B package (default-off flags, ALTERNATE vs control, inside the shared risk room R ≈
$0.389 — not concurrent with the sports edge-taker, which goes first) may be drafted only after S passes on (b) or
(c); live data then decide per the v1 Stage-B metrics with S in place of the block rule.

## 6. Controller build (default-off, dd840d06c lineage)

`L5_BTC5M_STRADDLE_COMPLETION_GATE=SHADOW` logs, per OPEN/EXTEND candidate, the frozen v2 V, P_fill, P_c, c,
both payoffs and S's would-be multiplier, changing no order (this is the shadow evidence path for (a)). `ON`
applies arm B only (WAIT on V < 0). Size changes are NOT built into the live controller until S passes; any model
or input failure changes nothing.

The simulator was smoke-run on 3 train windows (1 seed, numbers discarded) only to check it executes; that
found a print-format bug, fixed before this freeze. No v2 arm result was looked at before this commit.
