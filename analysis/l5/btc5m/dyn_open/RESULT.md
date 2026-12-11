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

## Owner scope update: base budget × mode (HC, conservative), `budget_eval.py` / `budget_eval.out`

Base $ is the arm-B clip override `L5_BTC5M_DYN_CLIP_USD`, modelled as a mult of clip/0.05 on every OPEN/EXTEND.
Modes: A = base only. B = base × post-lock 5x (current arm B). B+open = B plus pre-lock opportunity adds, with no lock
required (3x when px ≤ 0.20, FCV edge ≥ 0.03 and ≥ 150 s left).

| base $ | mode | total | worst | neg | matched | resid | 0725z | 0740z | caps bound (orders) |
|---|---|---|---|---|---|---|---|---|---|
| 0.05 | A | +0.1338 | -0.0624 | 5 | +0.2673 | -0.1335 | +0.0590 | -0.0624 | - |
| 0.05 | B | +0.6294 | -0.0624 | 5 | +0.3297 | +0.2996 | +0.5664 | -0.0624 | unmatched 2, window_loss 1 |
| 0.05 | B+open | +0.6414 | -0.0624 | 5 | +0.3331 | +0.3083 | +0.5664 | -0.0624 | unmatched 2, window_loss 1 |
| 0.10 | A | +0.2958 | -0.0882 | 3 | +0.3191 | -0.0233 | +0.1639 | -0.0882 | unmatched 1 |
| 0.10 | B | +0.6213 | -0.0882 | 7 | +0.3652 | +0.2562 | +0.5297 | -0.0882 | unmatched 14, window_loss 2 |
| 0.10 | B+open | +0.6331 | -0.0882 | 7 | +0.3704 | +0.2627 | +0.5297 | -0.0882 | unmatched 15, window_loss 2 |
| 0.15 | A | +0.4242 | -0.1081 | 3 | +0.3695 | +0.0547 | +0.2525 | -0.1081 | unmatched 6 |
| 0.15 | B | +0.5757 | -0.1081 | 6 | +0.4259 | +0.1498 | +0.3836 | -0.1081 | unmatched 30, window_loss 4 |
| 0.15 | B+open | +0.6005 | -0.1081 | 6 | +0.4307 | +0.1698 | +0.3836 | -0.1081 | unmatched 30, window_loss 4 |
| 0.25 | A | +0.8298 | -0.1395 | 6 | +0.3979 | +0.4318 | +0.6208 | -0.1395 | unmatched 25, window_loss 5, exposure 1 |
| 0.25 | B | +0.5157 | -0.1395 | 6 | +0.4190 | +0.0967 | +0.3251 | -0.1395 | unmatched 55, window_loss 8 |
| 0.25 | B+open | +0.6128 | -0.1395 | 6 | +0.4173 | +0.1955 | +0.3251 | -0.1395 | unmatched 56, window_loss 11 |

The $0.40 unmatched cap binds first at every size; the window-loss cap binds next. Matched profit peaks at
$0.15 B+open. Residual is directional noise: most of these windows settled DOWN.

## Conservative-EV rejections (`cons_ev.py` / `cons_ev.out`)

317 unique dropped candidates (cluster × side) across 22 windows. The proxy fill is "the side's ask touches px
within 60 s". It is EVIDENCE_NOT_FILL: these are not fills. Proxy-filled drops settle at **−0.103/ct**. Drops with
positive FCV standalone edge settle at −0.005/ct (n=39 touched). Cheap drops (px ≤ 0.20) settle at +0.083/ct, but n is
only 9. The rejections are mostly correct, so **no relaxation is implemented**. The cheap-side signal is already
covered by `L5_BTC5M_DYN_OPEN`.

Maker-execution work (join vs improve, queue, reprice cadence) was deferred: there was not enough time.
