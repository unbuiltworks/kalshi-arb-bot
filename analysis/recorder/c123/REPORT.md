# Recorder export C1–C3: verification and BTC5m settled-net study

Date: 2026-12-13. Branch `research/recorder-c123-analysis`. Offline and read-only. Nothing was deployed, armed or traded, and no limit was changed.

**Labels.** Market data (books, trades, settlement) is **MEASURED**. Our orders are **SIMULATED**, using an **ASSUMED** fill model (section 3). None of the numbers below are fills or realized P&L. They are *settled net of simulated orders against measured prints*.

## 1. Download and verification

- **Export.** Prefix `recorder-export/20261212T1900Z_20261213T0500Z/`, window 2026-12-12T19:00Z to 2026-12-13T05:00Z.
- **Downloaded.** 46 bucket objects:
  - 22 data objects, 547,280,285 bytes (11 calib hours and 11 md parts; one of them, `calib/btc5m_20261212_18.jsonl`, is legitimately 0 bytes);
  - 22 `.stats.json` sidecars;
  - `MANIFEST.json` and `COMPLETE.json`.
- **Location.** A private dir outside git (chmod 700).
- **Manifest sha256.** `8aec0ceae0886331d12e07be5013f54ae6f285f34395060fbae074e50dba6c7c`, as expected.
- **Verifier.** `scripts/verify_calib_download.py` was run with campaigns c1 = 12-12 19:00–21:00Z, c2 = 12-13 00:20–02:20Z, c3 = 12-13 03:30–04:40Z. It exits 0 with **22/22 objects OK** (bytes, sha256, record counts, per-hour counts, window bounds, no decode errors), `COMPLETE.json` matches the manifest, and **c1/c2/c3 covered** with no unexplained gap (`verification.txt`). Total: 5,298,070 records.
- **Campaign windows.** The runbook does not list them, so the windows given in the task were used. Every hour of the whole 10 h export is present and gap-free, so any campaign inside 19:00–05:00Z is complete whatever its exact bounds.
- **BTC5m-specific completeness:**
  - 45 venue reconnects of about 2 s each (all recorded as gap markers);
  - 1 silence of 162 s on the 02:35z market, starting at 02:40:10, which is after that window closed;
  - the out-of-order markers are ordering flags, not data loss.
- **Settlement.**
  - Venue `settle` rows (settlement_price >= price_to_beat ⇒ UP) exist for 119 of the 120 complete windows (19:00z–04:55z).
  - Window 04:55z settles after the export ends. It uses the last-trade rule, which agrees with the venue on 119/119 windows.
  - Outcomes: 70 UP, 50 DOWN.

## 2. Scope

- **Markets.** All 120 BTC5m windows fully inside the export: c1 has 24 windows, c2 24, c3 14, and the other 58 fall outside the campaign windows. Results are reported as **total (120)** and **per campaign**.
- **Data.** Books are md_capture full-depth snapshots (top 10 levels kept). Trades are public prints with the taker side (`ORDER_SIDE_BUY` prints at the ask in 30.7k of 41k checks, which confirms it is the taker side).
- **Not covered.** BTC15m and the other markets in the parts were not analysed.

## 3. Fill model (ASSUMED)

- **Order timing and queue.** An order goes live 0.2 s after the decision. Queue ahead of us = the displayed size at our price at placement × queue_mult (1.0; 2.0 as a check).
- **What fills a bid:**
  - **At our price:** a print with the aggressor on our side (sells for an UP bid, UP-buys for a DOWN bid at 1-q) first consumes the queue ahead, and only the excess fills us.
  - **Through our price:** a print strictly through our price fills our whole remaining size (price priority).
  - **Never:** a fill on quotes alone, or from cancels ahead of us (pessimistic).
- **Re-pricing.** Moving to a new price rejoins at the back of the queue. Resting at the same price keeps the queue position.
- **Timing grid.** Re-price every 5 s from t=5 s. No new exposure after t=240 s. All orders are cancelled at t=295 s.
- **Fees.** Maker fee 0 (the repo default `maker_fee_per_share=0`). Sensitivity at 0.01/share is in section 5.
- **Policy (one window, maker only, at most one order per side):**
  - **Seed:** a paired seed of S per leg at the mode price, shaded so the pair is <= 0.96. S is cut to the 0.01 step until any-subset risk passes: unmatched <= $0.40 and per side <= $1.20.
  - **Seed remainder:** the heavy leg's remainder keeps resting at its seed price (no averaging down).
  - **Light leg:** priced by the completion policy.
  - **Clips:** once flat-matched, repeated clip pairs of k shares per leg, gated on pair cost after fees <= min(0.94, realized seed pair cost).
  - **Settlement:** unmatched shares settle at the venue outcome.
- **Settled net per window** = matched-pair P&L + residual at actual settlement. Adverse selection = the drift of the filled leg's mid at +30/+60 s and at settlement.

## 4. Results (120 windows, about 10 h; queue_mult 1.0; fee 0)

The standard error (SE) of the total is stdev(per-window net) × √n.

### (a) Seed size

Setup: completion = existing T(t)-avg, join, no clips.

| seed S | total net | ±SE | c1 (24) | c2 (24) | c3 (14) | median effective seed | worst window | one-sided median loss |
|---|---|---|---|---|---|---|---|---|
| 0.5 | +1.47 | 1.42 | +0.39 | +1.12 | −0.39 | 0.50 | −0.35 | −0.22 |
| 0.75 | +2.17 | 2.00 | +0.46 | +1.56 | −0.40 | 0.72 (cut in 73 windows) | −0.40 | −0.33 |
| 1.0 | +2.24 | 2.06 | +0.46 | +1.57 | −0.40 | 0.72 (cut in 124 decisions) | −0.40 | −0.33 |

The $0.40 unmatched cap binds: a seed of 1.0 is almost always cut to about 0.70–0.83, so 0.75 and 1.0 behave the same. Net scales with size, but so does the SE. **Pairs settle at an average cost of about 0.84** (matched +10.32 on 65.6 matched shares).

### (b) Accumulation clips

Setup: S=0.75, join. Clips are k shares per leg, gated on pair cost <= min(0.94, seed cost).

| completion | k=0 | k=0.05 | k=0.10 | k=0.15 |
|---|---|---|---|---|
| existing | **+2.17** | +1.65 | +1.14 | +0.62 |
| hold | −0.81 | −1.47 | −2.14 | −2.63 |
| break-even | −1.27 | −2.75 | −3.55 | −3.47 |

**Every clip size lowers settled net in every policy and every campaign.** Under "existing", each extra 0.05/leg adds about +0.81 of matched-clip P&L but about −1.33 of residual. One-sided windows rise from 27 to 95 of 120. The cause is the shading itself: to fit a pair <= 0.94 next to the market, the dear leg rests far below its bid. It fills only when that side collapses, and the cheap leg fills first when it is about to lose.

### (c) Completion pricing after a one-sided fill

Setup: S=0.75.

| completion | join net | below net | windows paired (join) | one-sided windows (join) | completion-fill drift +30 s (join) |
|---|---|---|---|---|---|
| existing: min(bid, 1−d(t)−avg, mid); d = 0.20 → 0.02 over 120–210 s | **+2.17** | +1.13 | 93 | 27 | +0.044 |
| break-even: pair <= 1.00 | −1.27 | −1.66 | 114 | 6 | −0.002 |
| EV-aware: q <= mid, pair <= 1.10 | −1.79 | −1.99 | 119 | 1 | −0.015 |
| hold: original leg only | −0.81 | −0.22 | 107 | 13 | n/a |

- **Chasing the completion** (break-even or EV) almost removes one-sided windows but locks pairs near or above $1. Its completion fills are adversely selected (negative +30 s drift), so matched P&L turns negative.
- **"Existing"** gets cheap early pairs (about 0.80) but leaves 22.5% of windows one-sided.
- **Break-even arithmetic for "existing":** a paired window earns about +0.11 and a one-sided window loses about −0.30, so the policy breaks even at about 27% one-sided windows. The measured rate is 22.5%, which leaves a thin margin.

### (d) Queue position

- **Join best bid vs one tick below:** join is better in the "existing" policy (+2.17 vs +1.13 at S=0.75; +2.24 vs +1.20 at S=1.0). Join is slightly worse for hold and break-even.
- **queue_mult 2.0:** changes nothing material. Results move by at most 0.15. In the existing-policy arms, 56–81% of fills are trade-through fills, which do not depend on the queue.

### (e) One-sided risk and adverse selection

Setup: existing, join, S=0.75.

- **One-sided windows:** 27/120 (c1 5/24, c2 2/24, c3 5/14). **27/27 lost.** The residual never won.
- **Size of the losses:**
  - sum −8.15;
  - median −0.33;
  - worst −0.399, which is the unmatched cap.
- **Why the residual always loses.** The light completion fails to fill exactly when the light side rallies, which means the heavy side is losing. This is structural selection, not bad luck.
- **Per-fill drift (filled leg's mid):**
  - +30 s: +0.016 average;
  - +60 s: +0.019;
  - fill price vs settlement: +0.054.
  - So the *average* fill is not adversely selected. The loss sits entirely in the subset that stays unmatched.
- **c3 is negative in every arm** (−0.40). It had the highest one-sided rate (36%).

## 5. Robustness of the leading arm (existing, join)

| latency | fee/share | S=0.75 net ± SE | S=1.0 net |
|---|---|---|---|
| 0.2 s | 0 | +2.17 ± 2.00 | +2.24 |
| 1.0 s | 0 | +1.87 ± 2.01 | +1.93 |
| 2.0 s | 0 | −0.41 ± 2.13 | −0.40 |
| 0.2 s | 0.01 | +0.14 ± 2.08 | +0.18 |
| 1.0 s | 0.01 | +0.20 ± 2.09 | +0.24 |

**No configuration is statistically distinguishable from zero.** The best total, +2.24 over 120 windows (about +$0.019 per window, about $0.22/h at seed ≈ 0.72), is about 1.1 SE. It disappears with a fee of 0.01/share or with a 2 s effective order latency.

## 6. Recommended Campaign 5 configuration (for owner decision; arms nothing)

| parameter | value | why |
|---|---|---|
| seed per leg | **0.75** | Same as 1.0 once the $0.40 unmatched cap binds; it does not request more than the cap allows. |
| unmatched cap / side cap | **0.40 / 1.20** (unchanged) | These bound the worst window at −0.40. |
| seed pair ceiling | **0.96** (spring discipline) | Unchanged. |
| accumulation clips | **OFF (k=0)** | Clips were negative in every policy and campaign. |
| completion pricing | **existing T(t)−avg**: min(bid, 1−d(t)−avg, mid), d = 0.20 → 0.02 over 120–210 s | Best total. Do not chase to break-even or EV. |
| queue placement | **join best bid** | +1.0 vs one tick below under "existing". |
| maker only, one market, no automatic relaunch | unchanged | |

**Expectation to state honestly:** about +$0.02 per window SIMULATED, ±$0.017 SE per window, with no statistical edge. Campaign 5 is therefore a **fill-model calibration probe**, not a profit test. Its acceptance evidence should be:

1. the realized one-sided rate against the simulated 22.5% (break-even is about 27%);
2. real queue and trade-through fills against the model (the share of fills that are trade-through);
3. any venue fee, which kills the edge at 0.01/share.

If the realized one-sided rate is ≥ 27%, or a maker fee exists, stop this policy.

## 7. Files

- `verification.txt`: verifier output.
- `grid_summary.csv`: 192 arms (mode × queue_mult × completion × seed × clip). Columns: totals, SE, per-campaign net, residual, one-sided count, adverse-selection stats.
- `per_window_recommended.csv`: the recommended arm, per window.
- `recommended_summary.json`: meta and the recommended arm's summary.
- `robustness.json`: the latency × fee sensitivity runs.

The raw data stays private and outside git. The simulator was written for this study using the same queue and print-hit rules as `src/l5_pair_ceiling_sim.py`. Differences:

- the trade side `ORDER_SIDE_*` is parsed; the old loader read it as unknown, which counts every at-price print against both sides;
- outcomes come from venue settlement rows;
- a trade-through fills the whole remaining size;
- the seed remainder keeps resting.

Per the task scope it is not committed; it can be added on request.
