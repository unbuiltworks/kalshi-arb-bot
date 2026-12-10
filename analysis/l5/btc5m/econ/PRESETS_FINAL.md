# BTC5m integrated-controller presets: final economic comparison (OFFLINE, 2026-12-10)

Offline only. No deploys, no trading. Script: `presets_final.py`. Outputs: `presets_final_out.txt` (taker fee θ 0.095) and `presets_final_out_011.txt` (θ 0.11). Inputs are the 108 settled BTC5m windows (12-04 1505z to 12-10 1400z) with 4,206 logged decision steps that have a book, depth and timing. They are read from a local data directory (`ECON_DATA`) and are not committed. Outcomes come from the venue `outcomePrices`.

## What is simulated

The five `L5_BTC5M_POLICY_VARIANT` presets are reimplemented with the constants in `src/l5_btc5m_dynamic_accum.py`: `EARLY_S` 180, `LATE_HIGH_T_LEFT_S` 150 and `LATE_HIGH_MIN_P` 0.80, with half-size clips for CLIPPED_REPEAT and for early EARLY_PROBE probes.

- **Execution:** hypothetical taker fills at the contemporaneous ask, capped by displayed depth, plus the taker fee. These are **not** our maker fills.
- **Direction:** taken from the market lean (mid ≥ .5).
- **Admission rule:** settlement-aware p (shrunk) − ask − fee > 0.02.

This p is worse than the mid in Brier score (0.194 against 0.167). That point matters for reading every row below.

## Controls

Each control uses 500 seeds, applied to every window in which the preset traded.

| control | how it is built |
|---|---|
| **thin-vol** | The same number of buys, at uniformly random steps of the same window, on a random side, with the same contracts. |
| **thin-risk** | As thin-vol, but with the same $ cost. For unpaired buys, cost equals worst-case loss. |
| **rand-side** | The same steps and quantities as the preset, but on a random side. |
| **lean-thin** | Random steps of the same window, always on the **market-lean** side, with the same contracts. This is the control that answers "is the rule better than just buying the favourite at random times?" |

The 95 % CI is a window bootstrap (2,000 resamples). The pct columns give the share of controls the preset beats.

## Results (θ 0.095, 1-contract units)

| preset | buys / windows | settled P&L | matched | residual | resid/ct | 95 % CI | halves (chrono) | thin-vol mean (pct) | thin-risk mean (pct) | rand-side pct | lean-thin mean (pct) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| EARLY_PROBE_LATE_RESIDUAL | 325 / 88 | **+7.68** | 0 | +7.68 | +0.034 | −14.1, +28.5 | −0.53 / +8.20 | −5.07 (0.99) | −21.8 (0.97) | 1.00 | **+8.04 (0.47)** |
| CLIPPED_REPEAT | 425 / 99 | −7.22 | −6.07 | −1.15 | −0.007 | −25.4, +9.8 | −8.20 / +0.97 | −4.85 (0.31) | −3.63 (0.39) | 0.35 | −5.82 (0.33) |
| ECONOMIC_PAIRING | 417 / 99 | −1.83 | **+21.66** | **−23.48** | −0.494 | −17.0, +12.2 | +1.58 / −3.41 | −12.85 (0.78) | −17.6 (0.78) | 0.75 | −0.61 (0.44) |
| LATE_HIGH_PROB | 191 / 71 | −12.05 | 0 | −12.05 | −0.065 | −33.0, +6.9 | −8.43 / −3.62 | −4.38 (0.09) | +0.38 (0.28) | 0.09 | −3.28 (**0.02**) |
| SETTLE_HYBRID | 586 / 99 | −18.00 | +9.69 | −27.68 | −0.138 | −43.9, +6.1 | −8.92 / −9.08 | −17.0 (0.48) | −16.2 (0.51) | 0.49 | −4.12 (0.14) |

At θ 0.11 the ordering is unchanged. EARLY_PROBE falls to +3.18 (lean-thin pct 0.33). LATE_HIGH_PROB is −12.48 (lean-thin pct 0.02), and SETTLE_HYBRID is −20.72.

## Reading

1. **No preset beats its fair control.**
   - EARLY_PROBE_LATE_RESIDUAL is the only positive row. It beats the random-side and random-thinning controls (pct 0.97–1.00), but it is exactly at the median of lean-side random thinning (+7.68 against +8.04, pct 0.47).
   - Its "edge" is therefore entirely *buying the market favourite*, which any random-timed lean-side buy also earns in this sample. The rule adds nothing to that.
   - Its CI spans zero, and its first chronological half is negative.
2. **ECONOMIC_PAIRING shows the usual split.** Completions at or below 0.96 lock +$21.7 of matched economics. The legs that never complete lose −$23.5, about −$0.49 per residual contract, so the net is −$1.8, which is noise.
3. **LATE_HIGH_PROB is the worst rule relative to its control.** It is below 98 % of lean-side random thinning. Late, high-price favourites are over-priced in this sample (see `CUTOFF33.md`).
4. **SETTLE_HYBRID combines (2) and (3)** and inherits both losses.
5. **Multiple testing.** Five presets and four controls were run on one 108-window sample. A single pct of 0.97–0.99 against the weaker controls is not significant after that many comparisons, and it disappears against the lean control anyway.

## Observed maker fills (bounds, from the earlier run)

These come from the cf.py fill set: 32 windows and 125 ACQUIRE fills, analysed in `PRESETS.md` (i). Every rule used as a filter on our real fills was at or below random thinning of the same count (pct 0.12–0.61). Nothing new was added here.

## Conclusion

**None of the five presets beats volume- and risk-matched random-thinning controls once the control is allowed to follow the market lean.** No preset should be promoted, and no live limit should change. The only economically real component remains the matched-pair lock from ≤0.96 completions. Its value is consumed by residual loss on legs that never complete. Reducing that residual (the completion fill rate, see `FILLPROB.md`) is the lever, not the choice of preset.
