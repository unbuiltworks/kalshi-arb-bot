# BTC5m dynamic accumulation: deterioration vs temporary book weakness (OFFLINE, 2026-12-10)

This work is offline only. Nothing was deployed, armed or traded. No cap, limit or risk setting changed.

**Verdict: no credible improvement** (this deterioration candidate; for the shared arm comparison see the last section). The candidate is mechanically correct and default off, but on held-out windows its effect on net P&L cannot be told apart from zero. Do not promote it.

## What was built

- **Flag:** `L5_BTC5M_DACC_DETERIORATION`. Unset or empty means OFF, and the step is byte-identical (tested). `ON` turns it on. Any other value fails closed with `DACC_DETERIORATION_CONFIG_INVALID`: no add, and our own accumulation order is withdrawn.
- **Module:** `src/l5_btc5m_deterioration.py`, hooked into `src/l5_btc5m_dynamic_accum.py`. The Dockerfile now COPYs the module.

### How the signal works

The signal is causal: it uses only data from this window up to the current step. For each side it checks two things:

1. **The midpoint fell.** The side's book midpoint dropped at least 2 ticks from its maximum within the last 30 s.
2. **The probability fell.** The controller's own probability input for that side also fell, by at least 0.5 × the midpoint drop. That input is the settlement-filter P(UP) carried in the arm when it is fresh; otherwise it is the reference `p_up` (BTC vs strike vs time to expiry).

The step acts on the result as follows:

| condition | state | what happens |
|---|---|---|
| midpoint fell and the probability fell | `DETERIORATION` | OPEN/EXTEND on that side is refused (`DACC_DETERIORATION`). Our resting OPEN/EXTEND order there is cancelled by exact id (`ACCUM_DETERIORATION`). An order already cancel-pending or already queued for cancel is not cancelled twice. |
| midpoint fell and the probability held | `TEMPORARY_WEAKNESS` | No change: the step behaves exactly as with the flag off. |
| midpoint fell and the probability is unavailable | `DETERIORATION` | Treated conservatively: hold. |

What the flag never does:

- It never refuses a completion (a buy on the short side), so the hybrid-cycle pair completion at 1 − min_ev is preserved.
- It never adds, sizes up, crosses or takes.

The opposite side and the completion are reached through the unchanged candidate selection. Repeated replenishment resumes once the drop leaves the lookback window. Asymmetric inventory is unchanged.

## Evaluation (`deterioration_sim.py` → `deterioration_out.txt`)

### Setup

- **Harness:** the same as `hybrid_cycle_sim.py`. It drives the real `src` step and uses the BACK-queue fill convention: we join the back of the displayed queue, and only aggressor prints at our level consume it. STRICT is a sensitivity check.
- **Same risk for every arm:** clip 0.05, side 0.30, unmatched 0.10, window loss 0.20, loss room 0.087, exposure 0.60. Every arm uses the FILL_EV valuation, the hybrid cycle and passive k=2 (k=1 is also shown).
- **Data:** 13 settled BTC5m windows (12-09) with an L2 book and a public tape. These are all the windows available.
- **Split:** chronological. TRAIN is the first 6 windows and TEST is the last 7.
- **Calibration:** parameters were chosen on TRAIN only. The grid was L ∈ {20, 30, 60} s, k ∈ {1, 2, 3} ticks and share ∈ {.25, .5, 1}. The probability proxy is econ2 `psettle`, built from candles at or before each step, so it uses no lookahead.
- **CIs:** 95 %, 2,000-resample window bootstrap. The difference vs BASE is paired per window.

### Arms

| arm | rule |
|---|---|
| BASE | flag off |
| MIDONLY | refuse when the midpoint trajectory alone fell (no probability check) |
| CAND | the candidate: both the midpoint and the probability fell |

### TEST windows, BACK fills, passive k=2

| arm | fills / ct | net per window [CI] | diff vs BASE [CI] | pair | residual | capital | settle − px per filled ct [CI] | 30 s markout per ct [CI] |
|---|---|---|---|---|---|---|---|---|
| BASE | 92 / 4.80 | −0.0181 [−0.0300, −0.0069] | – | +0.0092 | −0.0274 | 0.312 | −0.0264 [−0.0459, −0.0087] | +0.0243 [−0.036, +0.081] |
| MIDONLY (L30, k1) | 63 / 2.71 | −0.0077 [−0.0162, +0.0012] | +0.0105 [−0.0055, +0.0256] | −0.0025 | −0.0051 | 0.191 | −0.0198 [−0.049, +0.003] | −0.0117 |
| CAND (train-chosen L20, k3, s1.0) | 96 / 4.68 | −0.0162 [−0.0253, −0.0075] | +0.0019 [−0.0059, +0.0089] | −0.0011 | −0.0151 | 0.325 | −0.0242 [−0.040, −0.013] | −0.0137 |
| CAND (default L30, k2, s0.5) | 96 / 4.94 | −0.0159 [−0.0207, −0.0113] | +0.0023 [−0.0134, +0.0164] | +0.0121 | −0.0280 | 0.306 | −0.0225 [−0.034, −0.017] | −0.0100 |

- **k=1:** CAND is +0.0012 [−0.0003, +0.0037] vs BASE and MIDONLY is +0.0084 [−0.0013, +0.0182].
- **STRICT fills:** the results are essentially the same. See `deterioration_out.txt`.

### Fill-conditioned check

BASE fills are tagged by the default classifier in shadow, according to the state at order insert.

| state at insert | TRAIN settle − px per ct | TEST settle − px per ct |
|---|---|---|
| STABLE | +0.42 (19 fills) | −0.21 (22 fills) |
| TEMPORARY_WEAKNESS | +0.40 (14 fills) | −0.22 (13 fills) |
| DETERIORATION | +0.49 (2 fills) | −0.27 (8 fills) |

The ordering does not hold across the two splits. In TRAIN, DETERIORATION fills were the *best*. In TEST they were the worst, but the CIs overlap. Per-fill value is dominated by which side won each window, and there are only 13 windows.

## Reading

1. **No arm's paired CI excludes zero.** The candidate's point gain is about +0.002 per window on a base of about −0.018.
2. **MIDONLY looks better on TEST (+0.010), mostly by trading less.** It uses 40 % less capital and has 30 % fewer fills. But it was *worse* than BASE on TRAIN (−0.0073 vs −0.0018), so its TEST gain is not a calibrated effect.
3. **The probability check matters little in practice.** On these windows the settle proxy rarely moves with the book within 20–30 s, so CAND seldom differs from BASE. Fill coverage is about the same as BASE.
4. **Fill-conditioned value is negative in every arm on TEST.** The adverse selection of passive accumulation fills is not removed by this gate.
5. **Limits of this evidence:**
   - There are only 13 windows, all from one day.
   - The fills are simulated, and the replay has not shown parity with live execution.
   - The live settlement filter could not be replayed. The `psettle` proxy stands in for it.

**Verdict: no credible improvement.** Keep the flag OFF. The code is a harmless, tested, default-off capability. Revisit only with materially more settled windows that have a tape, or with live fill evidence.

## Shared equal-risk arm comparison (owner scope amendment, #251 18:54Z / 18:56Z)

- **Script:** `arms_sim.py`. **Output:** `arms_out.txt`.
- **Harness:** the same as above. Every arm runs the real `src` step with BACK-queue fills and identical caps and cutoffs: clip 0.05, side 0.30, unmatched 0.10, window loss 0.20, loss room 0.087, exposure 0.60, t_left ≥ 45 s, px ≤ 0.95.
- **Common settings:** passive k=2, maker only. The hybrid cycle is on, so pair completion at ≤ 1 − min_ev is preserved in every arm.
- **Windows:** all 13 eligible windows. The data and split are those described in the Evaluation section; D's calibration was fitted on TRAIN only. Every input is causal.

### What changes between arms

Arms differ **only** in the valuation or sizing hook. The arm valuations B, C-dom, D and the controls are offline harness objects. They are not env-selectable in `src`, so nothing new is armable. C uses the existing default-off `L5_BTC5M_DACC_PAYOFF_SIZING`.

- **Inventory ratio** is never a signal in any arm.
- **Directional EV** is reported as calibrated p − price (reporting only). (1 − price) × shares is never used.

| arm | rule |
|---|---|
| A | FILL_EV (baseline) |
| B | Admit every add at min EV: no directional EV gate. Repeated 0.2-clip passive adds. |
| C | Payoff-vector half-Kelly sizing on FILL_EV |
| C-dom | Small passive presence on both sides before t = 60 s. After that, add only on the side the **market** favours (mid ≥ 0.5 and not down ≥ 2 ticks in 30 s), sized by mid dominance × elapsed time. The opposite side is reached only through completion. |
| D | Value = Platt-calibrated settle proxy − DELTA. Size scales with p_cal − px. |
| DET | A plus the deterioration flag |
| FIXED | Full clip on both sides |
| FAV-only | Full clip on the side with mid ≥ 0.5 |
| DOG-only | Full clip on the side with mid < 0.5 |
| BALANCED | Fixed 0.6-clip on both sides |

### TEST windows (last 7), BACK fills

- Net is settled P&L per window. The diff vs A is paired by window.
- maxDD is computed on the cumulative per-window sequence.
- AS is adverse selection: settle − px per filled contract.

| arm | fills / ct | net [CI] | diff vs A [CI] | pair | residual | capital | maxDD | AS: settle − px per ct [CI] | p_cal − px per ct |
|---|---|---|---|---|---|---|---|---|---|
| A FILL_EV | 92 / 4.80 | −0.0181 [−0.0300, −0.0069] | – | +0.0092 | −0.0274 | 0.312 | −0.127 | −0.026 [−0.046, −0.009] | +0.022 |
| B no-EV-gate | 95 / 2.49 | −0.0052 [−0.0097, −0.0017] | +0.0129 [+0.0027, +0.0242] | +0.0005 | −0.0057 | 0.172 | −0.037 | −0.015 [−0.029, −0.005] | +0.026 |
| C payoff | 18 / 0.25 | +0.0003 [−0.0008, +0.0014] | +0.0185 [+0.0055, +0.0314] | +0.0004 | −0.0000 | 0.017 | −0.003 | +0.009 [−0.024, +0.035] | +0.037 |
| C-dom | 69 / 2.02 | +0.0023 [−0.0032, +0.0071] | +0.0205 [+0.0086, +0.0332] | +0.0019 | +0.0005 | 0.143 | −0.010 | +0.008 [−0.019, +0.018] | +0.007 |
| D cal-p | 47 / 3.36 | −0.0589 [−0.0862, −0.0289] | −0.0407 [−0.0637, −0.0141] | +0.0071 | −0.0660 | 0.212 | −0.412 | −0.123 [−0.240, −0.042] | +0.154 |
| DET | 96 / 4.94 | −0.0159 [−0.0207, −0.0114] | +0.0023 [−0.0124, +0.0162] | +0.0121 | −0.0280 | 0.306 | −0.111 | −0.023 [−0.034, −0.017] | +0.020 |
| FIXED | 79 / 5.78 | −0.0276 [−0.0416, −0.0139] | −0.0095 [−0.0230, +0.0022] | +0.0022 | −0.0298 | 0.392 | −0.193 | −0.033 | +0.042 |
| FAV-only | 86 / 4.83 | +0.0059 [−0.0031, +0.0144] | +0.0240 [+0.0078, +0.0397] | +0.0001 | +0.0058 | 0.351 | −0.022 | +0.009 [−0.005, +0.020] | −0.005 |
| DOG-only | 37 / 3.10 | −0.0725 [−0.0868, −0.0465] | −0.0544 [−0.0781, −0.0205] | +0.0154 | −0.0879 | 0.165 | −0.508 | −0.164 | +0.197 |
| BALANCED | 89 / 5.11 | −0.0193 [−0.0296, −0.0089] | −0.0012 [−0.0089, +0.0076] | −0.0005 | −0.0188 | 0.356 | −0.135 | −0.027 | +0.045 |

The all-13-window table is in `arms_out.txt`. On all 13 windows:

| arm | diff vs A [CI] | net [CI] |
|---|---|---|
| C-dom | +0.0121 [+0.0036, +0.0212] | +0.0015 [−0.0044, +0.0062] |
| C | +0.0109 [+0.0022, +0.0202] | +0.0003 |
| B | +0.0073 [+0.0006, +0.0148] | −0.0033 [−0.0066, −0.0006] |
| FAV-only | +0.0051 [−0.0168, +0.0249] | −0.0055 |

### Reading

1. **B, C and C-dom beat A on the paired difference with CIs excluding zero, but only by losing less.** A loses about −0.018 per window on TEST.
   - None has an absolute net CI above zero.
   - C barely trades: about 5 % of A's capital, 18 fills.
   - B and C-dom deploy about half of A's capital.
   - Most of the "gain" is less exposure to A's negative adverse selection. It is not a demonstrated edge.
2. **C-dom is the only arm whose point estimate is positive on both TEST and ALL.** Its pair and residual components are both small: +0.0019 / +0.0005 per window on TEST. Its CI includes zero.
   - Its favourite bias is mirrored by the FAV-only control. FAV-only is +0.006 on TEST but −0.006 on ALL, so the bias is not stable across splits.
3. **The calibrated-p arms (D, DOG-only) are clearly worse,** with CIs below A. Calibrated p − px is most positive exactly where realised settle − px is most negative. On 6 TRAIN windows, the settle proxy's calibration does not transfer: it rewards cheap underdogs that then lose.
4. **The deterioration arm (DET) is indistinguishable from A** (see above).
5. **Limits:** 13 windows from one day, 7 of them held out, and simulated fills from a replay without demonstrated live parity.

**Verdict for the amendment: nothing credibly beats A in absolute terms.** B, C and C-dom are "less negative than A" with paired CIs excluding zero. That supports trading less, or only alongside the market-favoured side, as a hypothesis for the next bounded validation. It is not a profit claim. No arm is promoted, no default changed, and nothing is wired to env beyond the default-off deterioration flag.

## C-dom execution ablation (owner amendment #251 19:03Z)

This runs in the same harness, script and output file (`arms_sim.py` → `arms_out.txt`), with the same caps, cutoffs, completion at ≤ 1 − min_ev and replenishment. There is no taker and no risk change.

**Fill-conditioned markouts** are added for every arm: the side mid at +1 s, +5 s and +15 s after each simulated fill, minus our price, per contract. A positive value means the mid moved in our favour.

**RNG note:** the arm list grew, so the bootstrap RNG draws differ. CIs in the earlier arm table can differ from `arms_out.txt` in the 3rd–4th decimal, and point estimates are unchanged. `arms_out.txt` is authoritative.

### Execution variants

| variant | execution |
|---|---|
| X1 | C-dom with two-tick passive on both sides. Identical to the C-dom arm above. |
| X1 + DET | X1 plus deterioration cancel/requote: the default-off flag's signal and its exact-id cancel |
| X2 | Competitive post-only maker that joins the best bid (k=0) on the market-supported side. The opposite side gets the early (< 60 s) small presence; after that it is reached only through pair completion. |
| X3 | X2 plus deterioration cancel/requote |

**Approximation in X2:** the shared step applies one passive offset to both sides. So X2's "limited passive opposite-side presence" is at the touch, not 2 ticks back. A per-side offset would need a `src` change, which this offline ablation does not make.

### TEST windows (last 7)

| variant | net [CI] | diff vs A [CI] | pair | residual | capital | maxDD | settle − px per ct [CI] | markout 1 s | markout 5 s | markout 15 s |
|---|---|---|---|---|---|---|---|---|---|---|
| A | −0.0181 [−0.0300, −0.0069] | – | +0.0092 | −0.0274 | 0.312 | −0.127 | −0.026 [−0.046, −0.009] | −0.0080 [−0.015, −0.003] | −0.0132 [−0.026, −0.007] | −0.0071 [−0.023, +0.002] |
| X1 C-dom | +0.0023 [−0.0027, +0.0072] | +0.0205 [+0.0087, +0.0337] | +0.0019 | +0.0005 | 0.143 | −0.010 | +0.008 [−0.018, +0.019] | −0.0057 [−0.011, −0.001] | −0.0089 [−0.015, −0.006] | −0.0201 [−0.030, −0.010] |
| X1 + DET | +0.0039 [−0.0020, +0.0093] | +0.0220 [+0.0106, +0.0340] | +0.0020 | +0.0019 | 0.152 | −0.010 | +0.013 [−0.008, +0.025] | −0.0048 | −0.0055 | −0.0158 [−0.029, +0.001] |
| X2 at-touch | +0.0027 [−0.0005, +0.0059] | +0.0209 [+0.0077, +0.0335] | +0.0001 | +0.0026 | 0.247 | −0.004 | +0.006 [−0.001, +0.011] | −0.0066 [−0.010, −0.004] | −0.0018 [−0.010, +0.004] | +0.0008 [−0.009, +0.012] |
| X3 X2 + DET | +0.0024 [−0.0008, +0.0056] | +0.0205 [+0.0088, +0.0328] | −0.0003 | +0.0027 | 0.248 | −0.004 | +0.005 [−0.002, +0.010] | −0.0061 | −0.0011 | +0.0013 |
| FAV-only control (full clip) | +0.0059 [−0.0035, +0.0142] | +0.0240 [+0.0088, +0.0395] | +0.0001 | +0.0058 | 0.351 | −0.022 | +0.009 [−0.005, +0.020] | −0.0135 | −0.0081 | −0.0079 |

### ALL 13 windows

| variant | net [CI] | diff vs A [CI] | maxDD |
|---|---|---|---|
| X1 | +0.0015 [−0.004, +0.006] | +0.0121 [+0.004, +0.021] | −0.024 |
| X1 + DET | −0.0008 [−0.013, +0.007] | +0.0098 [−0.002, +0.021] | −0.064 |
| X2 | +0.0019 [−0.0014, +0.0051] | +0.0125 [+0.005, +0.021] | −0.015 |
| X3 | −0.0020 [−0.013, +0.005] | +0.0086 [−0.003, +0.020] | −0.063 |

### Reading

1. **Execution matters more than the deterioration gate.**
   - X2 (at the touch on the supported side) has the tightest CI and the smallest drawdown. It is also the only variant whose 15 s markout is not negative: +0.0008 on TEST and −0.0017 on ALL. X1's two-tick passive fills show −0.020 at 15 s.
   - This matches ECON2's observation that queue-back passive fills are reached by moves against us.
2. **The deterioration requote (X1 + DET, X3) helps a little on TEST but hurts on ALL,** with larger drawdown. It is not a stable improvement.
3. **No variant has a net CI above zero.** Every one "beats A" only because A is negative.
   - The FAV-only control matches them at a higher capital.
   - Favourite selection alone is not edge: the earlier late-favourite study was negative.
4. **The taker counterfactual was skipped.** The replay has no measured latency model for submitting into this tape; ECON2/LATENCY found that the replay sign depends on assumed latency. The 12-04 campaign's 19 taker fills are too few to calibrate one. Fees alone would not make it credible.

**Verdict for the amendment: no credible absolute improvement over zero.** X2 (C-dom with at-touch execution on the market-supported side) is the most defensible candidate *for a future bounded shadow/probe hypothesis* only. It is not wired into `src`, not promoted, and needs owner approval for any further step.

## Implemented candidate: `L5_BTC5M_DACC_MARKET_DOMINANCE` (owner priority update)

The strongest arm was X2: C-dom with at-touch post-only maker execution. It had the tightest CI, the smallest drawdown, and was the only one with a non-negative 15 s markout. It is now implemented in `src/l5_btc5m_dynamic_accum.py` behind one default-off flag.

### Flag behaviour

| flag value | behaviour |
|---|---|
| unset or empty | OFF; the step is byte-identical |
| `ON` | on |
| anything else | `DACC_DOMINANCE_CONFIG_INVALID`: no add, own accumulation order withdrawn |

### What it does

- **Valuation and execution:** replaces the valuation and forces the hybrid cycle with passive offset 0. It joins the own-side bid, post-only. It never crosses and never takes.
- **Continuous two-sided accumulation:** before t = 60 s it keeps a small presence on both sides (0.2 clip).
- **Dynamic side selection and sizing:** after that it adds only on the side the market favours (book mid ≥ 0.5). Size grows with mid dominance and elapsed time, up to the clip.
- **Reduced accumulation into deteriorating inventory:** no adds on a side whose mid fell ≥ 2 ticks within 30 s. This uses the causal `src/l5_btc5m_deterioration` tracker, mid-only.
- **Repeated pair completion:** the other side is reached only through pair completion at ≤ 1 − min_ev, the existing hybrid-cycle completion target that preserves the ≤ 0.96 discipline. Completion can repeat.
- **Asymmetric accumulation after pairing** continues.

### What stays unchanged

- Own inventory ratio is never an input, and (1 − price) is never used as EV.
- Every existing cap, reservation, cutoff, the one-order-at-a-time rule and exact-id cancel are unchanged.

### Markout justification and limits

Competitive (at-touch) execution is justified only by this replay's markouts: X2 is about 0 at 15 s, against −0.020 for two-tick passive. There is no live markout check in the step; that would need live fills.

The SRC row below is the `src` flag driven through the same harness (`arms_out.txt`). It differs slightly from the harness X2 object because of tick-tolerant drop detection and tracker timing.

| window set | fills / ct | net [CI] | diff vs A [CI] | pair | residual | capital | maxDD | settle − px per ct | markout 1 / 5 / 15 s |
|---|---|---|---|---|---|---|---|---|---|
| TEST (7) | 108 / 3.22 | +0.0031 [−0.0004, +0.0065] | +0.0212 [+0.0096, +0.0331] | +0.0003 | +0.0027 | 0.234 | −0.004 | +0.0066 | −0.0056 / −0.0020 / +0.0009 |
| ALL (13) | 202 / 6.27 | +0.0020 [−0.0017, +0.0054] | +0.0126 [+0.0051, +0.0216] | −0.0005 | +0.0025 | 0.245 | −0.015 | +0.0042 | −0.0047 / −0.0030 / −0.0018 |

**Honest label:** this is the best default-off candidate from this comparison. It beats A only on the paired difference, and A itself loses. The absolute net CI includes zero, the data is 13 simulated-fill windows from one day, and the replay has no live parity. It is not evidence of profitability and not a promotion. Any shadow or probe needs owner approval for an exact SHA.
