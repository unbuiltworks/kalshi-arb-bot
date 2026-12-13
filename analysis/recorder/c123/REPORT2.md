# C1–C3 study 2: opening quality, defensive completion, accumulation (Arms A and B)

Date: 2026-12-13. Offline and read-only. Same data as `REPORT.md`: 120 BTC5m windows over the whole 10 h export, outcomes from venue settlement, and the same verification.

**Labels.** Books, prints and settlement are MEASURED. Orders are SIMULATED. Not fills, not P&L.

**Acceptance metric.** Total settled net over **all** windows: matched pairs, plus every residual at settlement, plus fees (0 unless stated). Pair completion rate is not the metric.

## Execution model (ASSUMED, unchanged from study 1)

- **Order timing and queue:** an order rests 0.2 s after the decision (1.0 and 2.0 s as checks). Queue ahead = the displayed size at our price at placement.
- **What fills an order:**
  - an at-price print with the aggressor on our side first consumes the queue ahead, and only the excess fills us;
  - a strictly-through print fills the whole remaining size;
  - **no fill at the touch without print evidence**, and cancels ahead never help.
- **Re-pricing:** moving to a new price goes to the back of the queue.
- **Limits:** window loss 0.50 (worst-case settlement floor >= −0.50 counting every outstanding order, any subset), exposure 2.00, unmatched 0.40.
- **Controller sizing:** seed 0.75 unless stated. Re-price every 5 s.

## Arms

- **Baseline, "C4-style" pair-first.**
  - One paired seed, maker, joining the best bid, shaded to a pair <= 0.96.
  - After a one-sided fill, the filled leg's remainder keeps its price.
  - The light leg is priced min(bid, 1−d(t)−avg, mid), where d = 0.20 until 120 s, falling linearly to 0.02 at 210 s.
  - No new exposure from 210 s. One set at a time.
- **M1, opening quality:**
  - quote offset of 1–3 ticks below the bid;
  - `skip_fast`: skip or cancel the open while |Δmid over the last 15 s| exceeds a threshold (sweep 0.02–0.12).
  - The two-sided simultaneous open is the baseline.
- **M2, defensive bounded break-even:** after `def_wait` s one-sided, the light leg may rise to pair <= cap (1.00 / 0.98 / 0.96). Before that it uses the existing pricing.
- **M3 / Arm A, immediate paired accumulation.** After the initial pair, add clip pairs (0.05/0.10/0.15) **only at natural bids** whose sum + fees <= 0.96 or 0.98. Every add is a pair. Cutoff 210 or 270 s.
- **Arm B, dynamic inventory (owner's Win-Win).**
  - After the initial pair, each side independently buys clips at its current bid (prices follow a falling side down) when either:
    - (a) the bid + fee <= its own average − swing (0.03/0.05/0.10); or
    - (b) the book is balanced and the natural pair is <= cap.
  - On a reversal, the light side buys the complement when the combined average cost after fees is <= cap (0.96/0.98).
  - Asymmetry is allowed within the limits. Payoff-if-UP/DOWN and the risk capacity are recomputed after every fill.
  - The 50% retention is applied **as a floor** (floor >= −0.50 + 0.5 × locked high-water), not as a size cap.
  - Paired contracts are counted once.

## 1. Opening acquisition quality (adverse selection)

Event study on the first maker fill of each window (n = 120; `study2_opening_adverse_selection.json`).

| | +5 s | +15 s | +30 s | +60 s | +120 s |
|---|---|---|---|---|---|
| filled side value drift, baseline | **−0.017** | −0.018 | −0.013 | −0.013 | −0.017 |
| random time, random side | −0.001 | −0.001 | −0.003 | +0.001 | −0.002 |
| random time, side whose bid was just hit | −0.003 | −0.006 | −0.003 | +0.002 | −0.010 |
| baseline, windows that end one-sided (27) | −0.034 | −0.058 | −0.088 | −0.115 | |
| skip_fast 0.03 | −0.007 | −0.003 | −0.003 | −0.011 | −0.006 |
| skip_fast 0.08 | −0.015 | −0.012 | −0.004 | +0.000 | −0.010 |
| offset 2 ticks | −0.031 | −0.022 | −0.025 | −0.010 | −0.014 |

- **Yes, the filled side is systematically about to lose value.**
  - It loses about 1.7c within 5 s, against about 0.1–0.3c for the random baselines.
  - It wins at settlement only **41.7%** of the time.
  - 85% of opening fills are trade-throughs: a print strictly through our bid means the market moved through us.
  - In the same seconds the opposite best bid rises about +2c. The pair cost at the opposite bid moves from 0.992 at the fill to about 1.01 at +10 s and stays there through +120 s.
- **The 27 windows that end one-sided carry the effect** (−11.5c by +60 s). The adverse selection is concentrated, not uniform.
- **Two-sided simultaneous opens** are already the baseline; staggering was not tested.
- **Quote offset does not help:** 1–3 ticks lower gives +1.12, +0.75, +2.07 against +2.17. Deeper quotes are reached only by larger moves.
- **Skipping opens after a fast move helps.** The filled side's win rate rises to 50% at 0.03, and 8 of 9 thresholds improve on the baseline:

| skip_fast threshold | 0.02 | 0.03 | 0.04 | 0.05 | 0.06 | 0.07 | 0.08 | 0.10 | 0.12 |
|---|---|---|---|---|---|---|---|---|---|
| total net | 1.87 | 3.74 | 2.77 | 2.64 | 2.32 | 4.57 | **4.58** | 3.67 | 2.05 |
| Δ vs baseline ± paired SE | −0.30±1.94 | +1.57±1.82 | +0.60±1.66 | +0.47±1.54 | +0.15±1.43 | +2.40±1.28 | **+2.41±1.25** | +1.50±1.13 | −0.12±0.72 |

The response is not monotonic and the best threshold was chosen in-sample from 9, so the evidence is **suggestive (about 1.9σ), not confirmed**. Still:

- skip_fast 0.08 is positive in c1, c2 and c3 (+0.95 / +2.06 / +1.25) and in both chronological halves (+2.08 / +2.50);
- it survives 1 s latency (+4.60);
- with a 0.01/share fee it falls to +1.97 ± 1.93.

## 2. Bounded break-even completion (defensive)

Counterfactual over each window's first one-sided state (`study2_completion_counterfactual.csv`): a maker completion order at q = cap − heavy price, placed at the fill, with queue ahead counted, filled only by print evidence.

- **Over all 120 opening fills,** a pair <= 1.00 was executable in 114 (median 0.95 s after the fill), <= 0.98 in 109 (median 4.4 s), and <= 0.96 in 107 (median 12.9 s).
  - Completing whenever executable takes per-share hold P&L from −4.20 to −2.43 (1.00), −2.53 (0.98) or −1.20 (0.96).
  - But it **forgoes 24–26 per share in the 50 windows where holding would have won**. The relief comes almost entirely from avoided losers, which cannot be identified in advance.
- **For the 27 windows where the baseline ended one-sided (all losers),** break-even completion was executable in 21 (1.00), 16 (0.98) and 14 (0.96). At 1.00, most were executable within 0.2–14 s.
- **In the full simulation, the defensive variant is worse than the baseline in every setting.** Example: def 0.96 after 60 s gives +1.05 (Δ −1.12 ± 1.00). Def 1.00 after 15 s gives −1.27.
  - Loss windows fall (27 → 13–21), but the windows that "existing" would have completed cheaply (pair ≈ 0.80) now complete near 1.00.
  - So matched profit falls by more than the residual losses it avoids.
- **Conclusion:** break-even completion reduces variance and loss count but not net. Keep it as an optional risk tool, not a profit lever.

## 3. Profitable accumulation

**Why paired windows earn little.** A baseline paired window earns about +0.11: about 0.72 shares × about 0.16 margin, with the average pair at 0.84 (the 0.02–0.05 seen live includes smaller fills). The economics are capped by size, because the unmatched cap of 0.40 binds the seed at about 0.72. Margin cannot be scaled at natural prices either:

- natural bid pairs <= 0.96 almost never exist (Arm A was blocked by `pair_not_profitable` in 3,602 of 8,298 opportunity slots);
- cheap pairs arise only from legging, which is exactly where the adverse selection in section 1 sits.

| | total net | ±SE | Δ vs baseline ± paired SE | worst window | loss / win windows | loss-to-win $ ratio | max asymmetry (shares) | capital mean / max |
|---|---|---|---|---|---|---|---|---|
| Baseline (C4-style) | 2.17 | 2.00 | – | −0.40 | 27 / 93 | 0.79 | 0.75 | 0.53 / 0.74 |
| Arm A, cap 0.96, k 0.10, cutoff 270 | 2.20 | 2.00 | +0.03 ± 0.10 | −0.40 | 28 / 92 | 0.79 | 0.75 | 0.59 / 1.32 |
| Arm A, cap 0.98, k 0.15, seed 0.5, cutoff 270 | −0.51 | 1.43 | | −0.35 | 45 / 75 | 1.09 | 0.50 | 0.74 / 2.00 |
| Arm B, best: cap 0.96, k 0.05, swing 0.10, seed 0.5, cutoff 210 | 2.95 | 2.17 | +0.78 ± 1.63 | −0.35 | 48 / 72 | 0.72 | 2.24 | 0.71 / 1.92 |
| Arm B, cap 0.96, k 0.10, swing 0.05, cutoff 270 | 0.33 | 3.84 | | −0.40 | 77 / 42 | 0.98 | 2.93 | 1.22 / 2.00 |
| Arm B, worst: cap 0.96, k 0.15, swing 0.03, seed 0.5, cutoff 270 | −5.02 | 3.35 | | −0.35 | 87 / 33 | 1.41 | 4.35 | 1.19 / 2.00 |

Full grids are in `study2_grid_alone.csv`: 36 A arms and 108 B arms.

## Opportunity attribution

**Definition.** An opportunity slot is a 5 s slot × side where a join-bid clip would have filled within 10 s by print evidence, *and* the other side was executable within ±60 s at a price making a pair <= 0.96. Slots overlap heavily, so 8,298 slots is not 8,298 independent trades. Per window: `study2_opportunity_per_window.csv`.

| controller | slots taken | missed: one set at a time | missed: lone-leg wait | missed: fixed price | missed: late cutoff (>=210 s) | missed: retention | net |
|---|---|---|---|---|---|---|---|
| Baseline (C4-style) | 255 | 2,825 | 2,046 | 1,864 | 1,302 | 0 | 2.17 |
| Arm A (cutoff 270) | 441 | (3,602 pair not profitable) | 2,235 | 1,911 | 100 | 0 | 2.20 |
| Arm B (cutoff 210) | 1,042 | (1,602 not cheaper than own average) | 2,043* | 2,365 | 1,187 | **0** | 2.95 |
| Arm B (cutoff 270, k 0.10) | 1,308 | (1,516 not cheaper; about 1,000 risk unmatched/exposure) | 2,139* | 2,322 | 96 | **0** | 0.33 |

\* Arm B only becomes dynamic after the initial pair. Its lone-leg-wait misses come from the seed phase.

The retention floor never bound in any B run.

## Answer: is the original strategy constrained by pair-first logic?

**Yes, in opportunity capture. No, in settled net on this sample.**

- **Capture.** Pair-first logic (one set at a time, lone-leg wait, fixed prices, the 210 s cutoff) leaves about 97% of executable, pairable acquisition slots untaken. Arm B takes 4–5 times more.
- **Net.** The extra inventory is acquired exactly where prints move through our bids, which is the adverse selection in section 1:
  - Arm B's best arm improves net by only +0.78 ± 1.63;
  - it **raises loss windows from 27 to 48**, triples the asymmetry and raises the average capital in use by about 35%;
  - with a 270 s cutoff and larger clips, Arm B turns negative (down to −5.0).
- **Arm A** is indistinguishable from the baseline (+0.03 ± 0.10), because profitable natural pairs almost never exist.

## Combination table

Total net over 120 windows, fee 0, latency 0.2 s. All combinations are in `study2_combination_table.csv`, with SE, paired Δ, worst window, loss/win counts and ratio, asymmetry, capital, per-campaign net and halves.

| arm | net | Δ vs baseline | worst window | loss / win windows | loss-to-win $ ratio |
|---|---|---|---|---|---|
| Baseline | 2.17 | – | −0.40 | 27 / 93 | 0.79 |
| 1 alone (skip_fast 0.08) | **4.58** | **+2.41 ± 1.25** | −0.40 | 23 / 97 | 0.58 |
| 2 alone (defensive 0.96 after 60 s) | 1.05 | −1.12 ± 1.00 | −0.40 | 21 / 99 | 0.86 |
| 3 / A alone | 2.20 | +0.03 ± 0.10 | −0.40 | 28 / 92 | 0.79 |
| B alone (k 0.05, swing 0.10, seed 0.5, cutoff 210) | 2.95 | +0.78 ± 1.63 | −0.35 | 48 / 72 | 0.72 |
| 1 + 2 | 2.79 | | −0.40 | 18 / 102 | 0.64 |
| 1 + A | 4.61 | | −0.40 | 24 / 96 | 0.58 |
| 1 + B | 4.76 | +2.59 ± 1.96 | −0.31 | 43 / 77 | 0.58 |
| 1 + 2 + A | 2.72 | | −0.40 | 22 / 98 | 0.65 |
| 1 + 2 + B | 4.51 | | −0.31 | 45 / 75 | 0.62 |
| 2 + B | 4.11 | | −0.35 | 49 / 71 | 0.66 |

**Robustness of "1 alone"** (skip_fast 0.08):

| | latency 0.2 s | 1 s | 2 s |
|---|---|---|---|
| fee 0 | +4.58 | +4.60 | +3.04 |
| fee 0.01 | +1.97 | +1.93 | +1.50 |

The baseline under the same conditions: +2.17 / +1.87 / −0.41 at fee 0, and +0.14 at fee 0.01 with 0.2 s latency.

## Recommendation (for owner decision; arms nothing)

1. **Keep pair-first sizing**: seed 0.75, caps unchanged, join, existing completion. **Add the opening filter `skip_fast`**: do not post or refresh the opening pair while |Δmid over 15 s| > about 0.07–0.08.
   - It is the only mechanism with a consistent positive paired effect: +2.4 ± 1.25 over 10 h, positive in every campaign and in both halves.
   - It needs out-of-sample confirmation in Campaign 5 shadow data before anyone relies on it.
2. **Do not deploy Arm B as specified.** It does not convert its extra captures into net, and it nearly doubles the loss windows. If the owner wants to test B, use only the conservative form (k 0.05, swing 0.10, cutoff 210) combined with the opening filter, and treat it as a shadow measurement.
3. **Break-even completion stays defensive.** It cuts loss windows but costs net. Arm A adds nothing.
4. **Every edge here is at most about 2σ and roughly halves at a 0.01/share fee.** Campaign 5's primary value is still calibrating the fill model: one-sided rate, trade-through share, and drift after our own fills.

The simulator code for this study is not committed (task scope); its rules are fully described above.
