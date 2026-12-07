# BTC5m maker hybrid: what separates winning from losing windows (offline)

Date 2026-12-07. Offline only: no deploy, no Railway, no orders. Branch
`dev/l5-btc5m-hybrid-winloss` from `dev/l5-btc5m-hybrid-econ` cb439eed3.
Script `winloss.py` -> `winloss_result.json` (about 3.5 min). Tests in `tests/test_l5_btc5m_hybrid_winloss.py`.

## Method
- Model: econ.py's MAKER_HYBRID, unchanged. It uses the attempt-level calibrated maker fill (Dec-04),
  the joint ratio, adverse drift charged once, lag-aware fair value (beta 0.043) and cent-rounded fees.
  `trace_run` adds a per-window trace and optional causal gates. With no gates it reproduces `econ.run`
  exactly (a test checks this). 40 parameter/fill seeds per window, using the same RNG streams as econ.
- Split, fixed before any results and chronological within each tape:
  TRAIN = Nov-11/12 tape first 60% (112 windows, true outcomes) + Dec-04 (55, MTM last mid).
  HELD-OUT = Nov-12 last 40% (75, true outcomes) + Dec-05 (55, MTM last mid).
- Rules: **18 one-dimensional monotone gates were tried** (plus the base). They cover open-time max/min,
  spread at open, 30 s mid path volatility, imbalance cap of 1 clip, completion pair-cost cap of 0.97/0.98,
  per-side clip cap 1/3 and mid band. Gates restrict only open/extend posts. Completion is never gated.
  The best rule on TRAIN mean is `vol30_max_6t`. Every rule is reported on held-out. Nothing was chosen there.
- Benchmarks: HOLD, the current STRADDLE, the base maker hybrid (maker-only) and HYBRID_TC. HYBRID_TC adds a
  completion-only taker capped at $0.10 notional. No offensive taker was modelled.
- Data limits: retention, cancels and post-only rejects are not modelled in the simulation (each attempt
  stands alone, and a rejection counts as no fill). They are described from the real straddle orders only.
  The Nov tape has no depth data.

## Win vs loss (traded window x seed cells; same signs on train and held-out)
Spearman correlation with net. Values are q=0.05; q=1 is the same to 2 dp.

| feature | train Nov | train Dec04 | held Nov | held Dec05 |
|---|---|---|---|---|
| end imbalance (clips) | -0.62 | -0.63 | -0.66 | -0.65 |
| completed (any pair) | +0.48 | +0.53 | +0.45 | +0.55 |
| residual (directional) P&L | +0.70 | +0.75 | +0.66 | +0.79 |
| matched-pair P&L | +0.51 | +0.63 | +0.60 | +0.61 |
| first fill time (s) | -0.19 | -0.08 | -0.16 | -0.12 |
| pre-entry 30 s mid volatility | -0.23 | -0.08 | -0.13 | -0.11 |
| post-entry move vs first side | +0.14 | +0.24 | +0.15 | +0.56 |
| spread at entry | +0.21 | +0.15 | +0.24 | +0.18 |
| replenishment count | +0.05 | +0.01 | +0.28 | -0.06 |
| max imbalance | -0.17 | -0.23 | -0.00 | -0.28 |
| completion pair cost | -0.24 | -0.49 | -0.31 | -0.47 |
| depth at entry (Dec only) | n/a | -0.09 | n/a | -0.01 |

Interpretation:
- Losing windows are the ones left **unmatched at the end** with the market moving against the first leg.
  Mean end imbalance is about 1.4 clips in losers and 0.1 to 0.5 in winners.
- In losers the first leg's side lost 74 to 85% of the time. In winners it lost 42 to 69%. That outcome is
  only known afterwards and cannot be traded.
- Losers enter later: mean first fill at 120 s vs 63 s (Nov) and 179 s vs 141 s (Dec04).
- Losers enter after more volatility in the prior 30 s.
- Completion pair cost and spread separate wins from losses only weakly and with mixed sign.
- Replenishment, depth, cancels, rejects and retention do not separate them consistently. Real straddle
  orders on Dec-05 show cancel share 0.55 vs 0.49, reject share 0.26 vs 0.24, and median life 2.0 s vs
  1.6 s in hybrid-positive vs hybrid-negative windows. All of these are small and descriptive.

## Held-out results, q = 0.05 (live clip), USD per window, 95% window-bootstrap CI

| arm | Nov last40 (true outcome) | skip | worst | capital | Dec05 (MTM) | skip | worst | capital |
|---|---|---|---|---|---|---|---|---|
| HOLD | 0 | 1.00 | 0 | 0 | 0 | 1.00 | 0 | 0 |
| STRADDLE | -0.0105 [-0.0119,-0.0090] | 0 | -0.10 | 0.30 | -0.0092 [-0.0115,-0.0068] | 0.01 | -0.11 | 0.28 |
| MAKER_HYBRID | +0.0016 [-0.0003,+0.0039] | 0.44 | -0.058 | 0.052 | -0.0004 [-0.0010,+0.0002] | 0.84 | -0.043 | 0.008 |
| HYBRID_TC (<= $0.10) | +0.0014 [-0.0005,+0.0035] | 0.44 | -0.058 | 0.055 | -0.0003 [-0.0010,+0.0003] | 0.84 | -0.048 | 0.009 |
| rule vol30_max_6t (train pick) | +0.0014 [+0.0003,+0.0029] | 0.71 | -0.058 | 0.029 | -0.00001 [-0.0001,+0.0001] | 0.99 | -0.028 | 0.001 |
| rule t_open_max_120 | +0.0011 [-0.0002,+0.0028] | 0.62 | -0.058 | 0.039 | -0.00005 [-0.0002,+0.0001] | 0.96 | -0.043 | 0.004 |
| rule side_cap_1 | +0.0007 [+0.0001,+0.0012] | 0.44 | -0.039 | 0.022 | -0.0003 [-0.0008,+0.0001] | 0.84 | -0.027 | 0.005 |

Paired against the base hybrid, the train pick gives -0.0002 [-0.0018,+0.0011] on Nov and
+0.0004 [-0.0002,+0.0010] on Dec05. Neither interval excludes zero.

At q=1.0 the picture is the same. On Nov the train pick gives +0.027 [+0.006,+0.057], against
+0.032 [-0.007,+0.077] for the base hybrid. On Dec05 the pick gives -0.0002 [-0.0016,+0.0014] and the
base hybrid gives -0.0073 [-0.019,+0.004]. The straddle gives -0.21 on Nov and -0.18 on Dec05.

## Verdict
- **No rule makes the hybrid economically positive with a CI excluding zero on both held-out tapes.**
  The train-picked `vol30_max_6t` excludes zero on Nov last40 only. That interval is not adjusted for the
  18 rules tried. The rule is not distinguishable from the base hybrid in paired tests. On Dec05 it is
  effectively HOLD (99% skip).
- The vol30 threshold also does not transfer between tapes. The tapes are sampled at different rates, so
  the same tick threshold means a different amount of activity on each.
- Gating does reliably shrink downside and capital. Worst window, p5 and peak capital fall by 2x to 10x
  against the base hybrid. Every hybrid variant beats the straddle by about 1 c/window at q=0.05.
- What separates winners from losers is mostly whether the second leg completes. That depends on the
  path after entry, which is unknown at entry. Pre-entry features (earlier entry, quieter 30 s) give
  weak monotone help only.
- The completion-only taker capped at $0.10 adds nothing. It never fires at q=1 because of the notional
  cap. At q=0.05 it changes net by -0.0003 to +0.0000.

## Data that would settle the open questions
1. **Recorder trade + depth tape for BTC5m**, aligned to the BRTI index. This would allow a
   path-conditional maker fill model in place of independent draws, which is the main reason completion
   cannot be predicted, and would measure taker-flow adverse selection.
2. **Settled outcomes for the Dec tapes**. Dec05 is currently scored by MTM last mid.
3. **Queue position / order lifetime per attempt**, joined to fills. This would let retention, cancels
   and rejects enter the simulation rather than stay descriptive.
4. More true-outcome days (weeks rather than about 190 windows), so a +0.1 c/window effect can be resolved
   after a multiplicity correction.
