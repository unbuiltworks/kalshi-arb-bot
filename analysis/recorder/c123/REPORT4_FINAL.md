# C1–C3 final: three-way chronological protocol and the Campaign 5 configuration

Date: 2026-12-13. Offline. Scope frozen; no new arms.

**Labels.** Books, prints and settlement are MEASURED. Orders are SIMULATED, using the same execution model as studies 1–3:

- an order rests 0.2 s after the decision;
- queue ahead = the displayed size at placement;
- fills come only from at-price prints beyond the queue, or from prints strictly through our price.

Not fills, not P&L. The raw output is in `study4_three_way_protocol.json`.

## Protocol

| split | windows | time (UTC) |
|---|---|---|
| TUNE (50%) | 60 | 12-12 19:00z – 23:55z |
| SELECT (25%) | 30 | 12-13 00:00z – 02:25z |
| FINAL (25%, latest, untouched) | 30 | 12-13 02:30z – 04:55z |

1. **TUNE.** The arms already requested in study 3 (1,284 configurations: C4, BASE2, Arm A, Arm B × R-A/R-B/R-C × RR-only/speculative) were simulated on TUNE and SELECT only. The best parameters per family were chosen on TUNE, then the opening fast-move filter threshold was chosen on TUNE.
2. **SELECT.** The single winner was chosen from the 26 per-family candidates by SELECT net.
3. **FINAL.** The winner was simulated on FINAL **once**, with no changes afterwards.

## Candidates on SELECT (top of the ranking)

| candidate | TUNE | SELECT |
|---|---|---|
| **BASE2 + filter 0.07** | +2.36 | **+2.31** |
| BASE2, no filter | +1.80 | +1.87 |
| Arm A | +0.53 | +1.21 |
| C4 (audit-calibrated) | −0.02 | +0.81 |
| B, risk-reducing only + filter (R-A = R-B = R-C) | +0.98 | +0.41 |
| B, speculative (best) | +0.23 | +0.21 |
| B, speculative + filter 0.03 (TUNE winners) | +1.93…+2.01 | −0.76…−1.23 |

## Winner: metrics on TUNE / SELECT / FINAL

| metric | TUNE (60) | SELECT (30) | **FINAL (30)** | all (120) |
|---|---|---|---|---|
| total net | +2.36 | +2.31 | **+0.06** | +4.73 |
| SE of total | 1.26 | 0.75 | 1.06 | 1.82 |
| net excl. largest favourable residual | +2.36 | +2.31 | −0.00 | +4.67 |
| seed P&L / accumulation P&L | +2.36 / 0 | +2.31 / 0 | +0.06 / 0 | +4.73 / 0 |
| mean / median per window | +0.039 / +0.121 | +0.077 / +0.123 | +0.002 / +0.100 | +0.039 / +0.121 |
| profitable additions per window | 0 (no adds) | 0 | 0 | 0 |
| capital utilisation (of 2.00) | 26% | 31% | 26% | 27% |
| residual inventory losses | −3.11 | −0.80 | −2.38 | −6.28 |
| max drawdown | −0.76 | −0.40 | −1.34 | −1.34 |
| worst window | −0.40 | −0.40 | −0.40 | −0.40 |
| loss / win windows | 13 / 47 | 2 / 28 | 8 / 22 | 23 / 97 |
| loss-to-win $ ratio | 0.57 | 0.26 | 0.98 | 0.57 |
| max asymmetry (shares) | 0.83 | 0.83 | 0.83 | 0.83 |
| @ 2 s latency | +1.58 | +2.13 | −1.06 | |
| @ 0.01 fee | +0.78 | +1.57 | −0.14 | |

**Adverse selection on FINAL:**

| fill type | fills | drift at +30 s | p_mid − win | settled P&L |
|---|---|---|---|---|
| seed | 32 | −0.003 | −0.096 | +2.07 |
| completion | 26 | +0.006 | +0.151 | −2.01 |

On FINAL, completions were the losing side: they were bought on the side that later lost.

## Reading

- **FINAL shows no edge.** +0.06 ± 1.06 over 30 windows (2.5 h), negative under 2 s latency or a 0.01 fee. The TUNE/SELECT edge (about +0.04 to +0.08 per window) did **not** carry into the latest windows.
- **FINAL is too small to be decisive.** An effect of +0.04 per window would total +1.2, which is only about 1.1 SE of a 30-window FINAL. FINAL can therefore neither confirm nor rule out the TUNE/SELECT edge. A meaningful FINAL would need roughly 4–5 times as many windows. This limitation is stated explicitly, as requested.
- **The configuration is still the best by the protocol, and its downside is bounded.** The worst window is −0.40 (the unmatched cap), capital use is about 26%, and every Arm B variant and every speculative variant lost on SELECT.

## Recommended Campaign 5 configuration (for owner decision; arms nothing)

| parameter | value |
|---|---|
| controller | pair-first two-sided seed (BASE2): no adds, no single-side accumulation |
| seed | **0.86 per side requested**, cut by unmatched <= 0.40 to an effective ≈ 0.72 (0.83 maximum seen) |
| seed price | join best bid on both sides, shaded tick by tick on the dearer leg until pair <= **0.96** |
| clip | **none (0)** |
| completion | light leg at min(best bid, 1 − d(t) − heavy average, mid). d(t) = 0.20 until 120 s, linear to 0.02 at 210 s. The heavy remainder rests at its seed price; never average the heavy side down |
| new-exposure cutoff | **240 s** (seed and heavy remainder). Completion until 295 s; all orders cancelled at 295 s |
| opening filter | **skip_fast = 0.07**: do not post or refresh the opening pair while abs(mid(t) − mid(t−15 s)) > 0.07 |
| retention mode | **not applicable**: no adds, so locked profit is never reinvested. If adds are ever enabled, R-B is the default (R-A never bound) |
| speculative buys | **OFF** |
| limits | window loss 0.50, unmatched 0.40, exposure 2.00; maker only; one market; no automatic relaunch |
| fees assumed | maker 0. **Stop if a maker fee exists** (the edge disappears at 0.01/share) |

**Purpose and stop rules.** Campaign 5 should be a **calibration probe, not a profit test**. It should measure:

1. our realized one-sided rate against the simulated 19–23%;
2. the share of our fills that come from trades going through our price, and the price drift after our own fills;
3. effective order-to-rest latency (the edge disappears at about 2 s).

Stop on any of:

- one-sided rate >= 27%;
- a maker fee;
- measured latency >= 2 s.
