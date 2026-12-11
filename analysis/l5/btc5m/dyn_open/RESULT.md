# BTC5m opportunity-OPEN sizing (L5_BTC5M_DYN_OPEN) — offline evaluation (2026-12-11)

**Labels.** MODELLED. Nothing deployed, armed or approved. Tape: fcvab24 STEP tape (`fcvtape/steps.json`, 24 windows,
210 orders). Replay and fill model are the dyn_sizing ones unchanged (`../dyn_sizing/sim.py`, `ev.py`): HC = fill
fraction ∝ 1/√multiplier; an order unfilled at 1x never fills larger; every cap re-checked at placement.
`orders.py` here adds p_up/bid/ask per order so the FCV edge can be computed (`open_eval.py`; output `open_eval.out`).

**Rule** (arm B only, flag `L5_BTC5M_DYN_OPEN=ON`; thresholds `L5_BTC5M_DYN_OPEN_PARAMS`, defaults
`mult=3,max_px=0.20,min_edge=0.03,min_t_left_s=150`): the window's first leg (no inventory) is enlarged to mult×
only if px ≤ max_px, FCV fill-conditioned fair − px − fee ≥ min_edge (live FCV params) and ≥ min_t_left_s remain;
then cut by every cap. Post-lock replenish (current arm B, 5x) is kept.

## Result

The rule fires in **1 of 24 windows (0650z)** at the defaults. First legs on this tape are priced 0.16–0.63, and the
only cheap one (0610z UP 0.16) had negative FCV edge. Change vs current arm B (repl5x): HC **+0.012** (3x),
+0.021 (5x). That is one window, so it cannot be told apart from noise. 0725z and 0740z are unchanged: 0740z's first leg
was 0.33 with FCV edge −0.003, so the rule does not touch the loser.

See `open_eval.out` for the full table. **No accumulation rule is established by this.**

Replenishment after completed pairs (b) was not implemented. accum_freq.md shows the post-completion gaps are mostly
`ACCUMULATE_EXTEND` orders that were placed but never filled (a fill-rate limit) and `DACC_NO_CANDIDATE`. They are not a
controller block, so a small code change would not add cycles.
