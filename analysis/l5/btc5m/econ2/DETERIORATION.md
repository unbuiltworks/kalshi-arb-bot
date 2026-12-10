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

## MARKET_DOMINANCE v2: independent completion and directional paths (owner architectural correction, #251)

**Problem fixed:** v1 reached the opposite side mainly through the short-side completion logic, so after a first leg (e.g. DOWN 1 @ 0.55) the pair ceiling anchored it. v2 keeps two independent acquisition paths behind the same flag. The flag is still default off and byte-identical when unset (tested).

### The two paths

| path | rule | size | refusal reason |
|---|---|---|---|
| (a) pair completion | Short side only. Long-side average cost + px + fee ≤ 1 − min_ev, the existing hybrid-cycle completion limit. | The deficit | `DACC_PAIR_CEILING`, on the completion path only |
| (b) directional accumulation | Any side. Judged on the whole-inventory settlement payoff vector: `payoff_table` gives hold / +1 / +2 / +3 / +5 contracts, with every resting or queued order counted as cost. Uses a **conservative** probability: side mid − FILL_EV class delta (0.021 at the touch). The own-model calibration is not used, because it failed out of sample. | EV-scaled up to the clip, then every existing cap, reservation, window cap and campaign room | `DACC_NEGATIVE_MARGINAL_EV` when marginal EV ≤ 0; `DACC_ROOM_EXHAUSTED` when no allowed size fits |

- **The pair ceiling never blocks (b).**
- **Eligibility for (b):** before 60 s, both sides. After that, only the market-favoured side (mid ≥ 0.5) whose mid is not falling; otherwise `DACC_NOT_MARKET_FAVOURED`.
- **Reversal:** a resting add on the side that stops qualifying is cancelled by exact id, and the new favourite is then accumulated at maker prices.
- **Unchanged:** no taker, and the no-new-entry cutoff at t_left < 45 s.

### Tests

The tests are in `tests/test_l5_btc5m_deterioration.py`, all 25 passing.

- **The 0.55 / 0.65 example:** UP @ 0.65 is placed on path (b) while path (a) reports `DACC_PAIR_CEILING`. The payoff table comes from the payoff-vector code:
  - hold: UP −0.55 / DOWN +0.45;
  - +1 UP: −0.20 / −0.20;
  - +5 UP: UP +1.20.
- **Reversal:** exact-id cancel of the DOWN add, then UP adds, continuing up to a 0.86 maker price.
- **Inventory path:** DOWN-heavy → balanced → UP-heavy, with a profitable completion preferred when its pair cost is within the limit.
- **Distinct refusals:** room exhausted vs negative EV.
- **Completion:** the pair ceiling still governs it, and the deficit is never exceeded.
- **Limits:** caps, the late cutoff and cancel-pending races are respected.

### Held-out result: the new row in `arms_out.txt`

| arm | window set | fills | net | diff vs A [CI] |
|---|---|---|---|---|
| SRC DOM v2 two-path | TEST (7) | **0** | 0.0000 | +0.0181 [+0.0063, +0.0299] |
| SRC DOM v2 two-path | ALL (13) | **0** | 0.0000 | +0.0106 [+0.0027, +0.0199] |

For comparison, v1 on TEST had 108 fills and a net of +0.0031 [−0.0004, +0.0065].

v2 never trades on these windows. Under the mandated conservative probability, an at-touch maker buy has a per-contract EV of half-spread − 0.021, which is positive only when the spread is ≥ 5 ticks.

| measure | value |
|---|---|
| book snapshots | 13,863 |
| median spread | 1 tick |
| 90th-percentile spread | 2 ticks |
| snapshots with spread ≥ 5 ticks | 0.14 % |

Completion (path a) never fires either, because no first leg is ever acquired. Its "diff vs A" is simply A's loss avoided.

**Verdict on v2: no credible improvement, and in practice no trading.** The architecture is now what the owner specified, and it is tested. But with the conservative fill-conditioned probability, the replay finds no positive-EV maker add on real BTC5m books. v1's apparent edge came from its sizing pseudo-edge, not from a measured probability advantage.

Loosening the delta would assume the edge we have not measured, so it was not done. Any change to the conservative probability needs new settled fill evidence and owner approval.

## MARKET_DOMINANCE v3: the EV term sizes, it does not veto (owner follow-up, #251)

v2's conservative gate (mid − COMPETITIVE delta at the touch) was as restrictive as the pair ceiling: 0 fills. v3 changes the valuation as the owner directed. It is still behind the same default-off flag. No cap, limit, reservation or cutoff changed, and there is no taker.

### What changed from v2

- **Maker fill value:** the side mid at decision time minus the fill-conditioned FILL_EV class delta only. That is COMPETITIVE 0.021 at the touch and PASSIVE 0.001 one tick behind. There are no other haircuts and no own-model calibration.
- **Price:** the touch when its EV is ≥ 0, otherwise one tick behind (PASSIVE).
- **Acceptance:** the whole-inventory marginal EV must be ≥ 0. The payoff vector still comes from `payoff_table`.
- **Sizing (no veto):** share of clip = max(0.2, dominance weight × max(0.5, EV/full_ev)).
  - The dominance weight is 0.2 for both sides before 60 s, and for the non-favoured or a falling side.
  - For the favoured side it grows with mid dominance × elapsed time.
  - So when EV is near zero the order is small but present, and the favoured side gets the size.
- **Selection:** both sides are re-evaluated every step with no anchoring. A completion inside the ceiling comes first, then the market-favoured side.
- **Reversal:** a resting add on a falling long side is cancelled by exact id.
- **Stopping:** only when a cap, the loss room or a cutoff binds.

### Recorded windows

`dom_replay.py` → `dom_replay_out.txt`. All 13 eligible windows, BACK-queue simulated fills, same caps as every arm.

```
#   y   evalB  plcB  plcA fillO  rev  aftP     pair    resid      net  econ  room  ceil   cut   oth   idle
1   UP     80    12     7    10    3     6  +0.0178  -0.0250  -0.0072     0     0    26    12     3    30%
2   UP    102    25     6    20    4    18  +0.0103  +0.0043  +0.0146     0     0    18     9     1    18%
3   UP    102    19    12    16    1    12  +0.0217  -0.0325  -0.0108     0     0    23     3     0     6%
4   UP    102    13    14    17    7    15  +0.0070  -0.0097  -0.0027     0     0    32    14     1    27%
5   UP    100    21     9    19    7    17  +0.0197  -0.0211  -0.0014     0     0    33     9     1    18%
6   UP    102    20     8    17    5    13  +0.0083  +0.0000  +0.0083     0     0    13    10     2    20%
7   DN    102    17     1    11    0     0  +0.0000  -0.0863  -0.0863     0    13    50    13     0    51%
8   DN    102    20    16    22    2    19  +0.0027  -0.0398  -0.0371     0     0    41     0     0     0%
9   UP    102    20    11    19    5    17  +0.0103  +0.0000  +0.0103     0     0    13     7     2    14%
10  DN    102    14    11    11    2     7  +0.0035  -0.0022  +0.0013     0     0    30    11     2    22%
11  DN    102    22    13    27    2    25  +0.0224  -0.0923  -0.0699     0     0    36     8     1    16%
12  UP    102    16    10    12    3    10  +0.0012  +0.0000  +0.0012     0     0    13     9     5    18%
13  DN    102    15    15    17    2    15  +0.0254  -0.0512  -0.0258     0     0    39     5     5    10%
TOTAL    1302   234   133   218   43   174  +0.1502  -0.3557  -0.2055     0    13   367   110    23    19%
```

**Column key:**

| column | meaning |
|---|---|
| evalB | side-steps where the directional path was evaluated |
| plcB | directional PLACEs |
| plcA | completion PLACEs |
| fillO | distinct orders that filled under BACK |
| rev | net-inventory sign flips |
| aftP | fills while already paired |
| econ | refusal steps: negative marginal EV |
| room | refusal steps: room exhausted or a cap |
| ceil | side-steps whose *completion* path was refused by the pair ceiling |
| cut | both sides outside the existing 0.05–0.95 price boundary. The replay stops at t = 255 s, before the 45 s no-entry cutoff. |
| oth | other refusal steps |
| idle | share of steps with no resting order and no PLACE |

**Behaviour now present on real books:**

| behaviour | measured |
|---|---|
| two-sided presence | yes |
| net-direction reversals | 43, in 12 of 13 windows |
| fills after pairing | 174 |
| completions placed | 133 |
| directional placements | 234 |
| orders that would fill | 218 |
| idle share | 19 % |
| economic refusals | 0 |

- The pair ceiling refused the completion path on 367 side-steps, and the directional path was still evaluated on every one of those steps.
- Most idle steps (110) are books outside the existing 0.05–0.95 price boundary.
- Window 7 hit the room limit after one-sided DOWN-side loss: residual −0.086, which is within the window cap.

### Held-out comparison row (`arms_out.txt`, "SRC DOM v2 two-path" label = this v3 code)

| window set | fills / ct | net [CI] | diff vs A [CI] | pair | residual | capital | maxDD | settle − px per ct [CI] | markout 1 / 5 / 15 s |
|---|---|---|---|---|---|---|---|---|---|
| TEST (7) | 119 / 3.20 | −0.0295 [−0.0558, −0.0050] | −0.0113 [−0.0277, +0.0026] | +0.0094 | −0.0388 | 0.187 | −0.206 | −0.065 [−0.128, −0.009] | −0.008 / −0.014 / −0.012 |
| ALL (13) | 218 / 5.66 | −0.0158 [−0.0336, −0.0013] | −0.0052 [−0.0153, +0.0031] | +0.0116 | −0.0274 | 0.186 | −0.213 | −0.036 [−0.075, −0.002] | −0.006 / −0.014 / −0.014 |

**Verdict on v3: no improvement; it is likely worse than A.**

- It now behaves as specified on real windows: present on both sides, switching, accumulating through balance, and refusing only for room and boundary reasons.
- Its net is negative with a CI below zero, and its paired difference vs A is negative, with a CI that includes zero.
- Pair economics are positive (+0.0116 per window). The residual directional inventory loses more than that (−0.0274 per window).
- Fill-conditioned value is negative: −0.036 per contract, with markouts negative at every horizon. Fills accumulated on the market-favoured side are adversely selected.
- Over 13 windows, following market dominance at maker prices does not pay for its residual.
- This is the honest result of removing the veto. It is not a reason to add risk or loosen any cap.
- Keep the flag OFF.

## Fill lifecycle classification and one lifecycle fix (owner #251 19:32Z)

- **Script:** `fill_lifecycle.py`. **Output:** `fill_lifecycle_out.txt` (after the fix). The before-fix output is `lifecycle_before_fix.txt`.
- **Fills:** the replay's directional fills, completions excluded. **No tuning** on the 13 windows.
- **Matched/residual split per fill:** the fill's settled P&L is split by its side's end-of-window matched fraction.

### Classes

Each directional fill gets exactly one class:

1. **WRONG-SIDE AT SUBMISSION:** at submit the side's mid was < 0.5, or the side was flagged falling.
2. **STALE RESTING:** not class 1. The order rested more than N s, and before the fill the side mid was at least 1 tick below its mid at submit.
3. **ADVERSE DESPITE A CORRECT, FRESH SUBMISSION:** neither 1 nor 2, and settle − px < 0.
4. **GOOD:** neither 1 nor 2, and settle − px ≥ 0.

### Before the fix (8c8a9dc8, 140 directional fill events)

The table is identical for N = 5, 15 and 30.

| class | fills | spend | matched | residual | net | markout 1 / 5 / 15 s |
|---|---|---|---|---|---|---|
| 1 WRONG-SIDE | 115 | 0.950 | +0.046 | −0.275 | −0.230 | −0.009 / −0.017 / −0.013 |
| 2 STALE | 0 | – | – | – | – | – |
| 3 ADVERSE (fresh, correct) | 2 | 0.012 | −0.004 | −0.008 | −0.012 | +0.025 / +0.035 / +0.050 |
| 4 GOOD | 23 | 0.282 | +0.087 | +0.001 | +0.088 | +0.007 / +0.019 / +0.033 |

Of the 115 WRONG-SIDE fills:

- 95 were submitted into a side already flagged falling.
- 90 had a mid below 0.5; only 30 of those came in the early two-sided phase.

The STALE class is empty because every fill came within one 5 s decision step of submission (mean rest about 1.8 s). In 68 fills the mid had moved at least 1 tick against the order before it filled, all inside 5 s. The step cadence cannot cancel those, so this is a latency limit rather than a requote defect.

### Concrete defect and fix

**Defect:** v3's "minimum presence" let the controller submit directional adds into a side whose mid was already falling. Those fills carried almost all of the residual loss.

**Fix (smallest, behind the same flag):** a directional (path b) add into a falling side is refused with `DACC_SIDE_FALLING`.

- Completion into it, inside the pair ceiling and sized to the deficit, stays allowed.
- Nothing else changed.
- New test: `test_no_directional_add_into_falling_side_but_completion_allowed`.

### After the fix (replay re-run once)

| class | fills | spend | matched | residual | net | markout 1 / 5 / 15 s |
|---|---|---|---|---|---|---|
| 1 WRONG-SIDE | 37 | 0.320 | +0.034 | −0.034 | 0.000 | −0.005 / +0.005 / −0.006 |
| 2 STALE (N = 5) | 2 | 0.026 | −0.003 | −0.004 | −0.006 | −0.015 / −0.050 / −0.088 |
| 3 ADVERSE | 5 | 0.044 | −0.041 | −0.003 | −0.044 | +0.019 / +0.038 / +0.048 |
| 4 GOOD | 47 | 0.539 | +0.178 | +0.003 | +0.181 | −0.005 / +0.001 / +0.016 |

The remaining WRONG-SIDE fills are mid < 0.5 presence orders. They net to about zero.

### Recorded-window totals (`dom_replay_out.txt`)

| measure | value |
|---|---|
| directional placements | 153 |
| completion placements | 134 |
| filled orders | 174 |
| reversals | 26 |
| fills after pairing | 148 |
| pair P&L | +0.0207 |
| residual P&L | −0.0483 |
| net | −0.0276 (was −0.2055) |
| idle share | 36 % (was 19 %); the "oth" column now includes `DACC_SIDE_FALLING` refusals |

### Held-out comparison row (the `arms_out.txt` row whose name starts with "SRC" is this fixed code)

| window set | fills / ct | net [CI] | diff vs A [CI] | pair | residual | capital | maxDD | settle − px per ct | markout 1 / 5 / 15 s |
|---|---|---|---|---|---|---|---|---|---|
| TEST (7) | 92 / 2.02 | −0.0022 [−0.0070, +0.0024] | +0.0159 [+0.0037, +0.0286] | +0.0025 | −0.0047 | 0.127 | −0.018 | −0.008 | −0.003 / +0.005 / −0.008 |
| ALL (13) | 174 / 3.60 | −0.0021 [−0.0061, +0.0016] | +0.0085 [−0.0006, +0.0180] | +0.0016 | −0.0037 | 0.128 | −0.032 | −0.008 | −0.005 / +0.002 / −0.017 |

### Execution ablation, normalised per $1 of spend (from `arms_out.txt`; net / pair / residual)

| arm | TEST | ALL |
|---|---|---|
| A FILL_EV | −0.058 / +0.030 / −0.088 | −0.040 / +0.013 / −0.053 |
| X1 C-dom passive 2-tick (= C-dom) | +0.016 / +0.013 / +0.004 | +0.012 / +0.002 / +0.009 |
| X1 + DET requote | +0.026 / +0.013 / +0.013 | −0.006 / +0.004 / −0.010 |
| X2 C-dom at touch | +0.011 / 0.000 / +0.011 | +0.008 / −0.002 / +0.010 |
| X3 X2 + DET requote | +0.010 / −0.001 / +0.011 | −0.008 / −0.009 / 0.000 |
| v3 + falling fix (SRC) | −0.017 / +0.020 / −0.037 | −0.016 / +0.012 / −0.029 |

### Verdict

- **The defect was real.** Directional adds into a falling side were the dominant loss. The fix removes about 87 % of v3's replay loss (−0.2055 → −0.0276 over 13 windows).
- **The fixed controller is still not profitable.** Net is about −0.002 per window, with CIs including zero. The residual is still negative, and per $1 it is below the simpler C-dom/X2 arms.
- **No credible improvement over zero.** Keep OFF.
