# BTC5m segmented (per-class) sizing, 2026-12-11. MODELLED, offline

This is a model. Nothing here is settled, source-accounted or realized. The script is `seg_sim.py`. The output is in
`tables.out` (fcvtape2/3/4) and `tables_fcvtape4.out` (a6c3a24e only).

## Method: decision-anchored rescale replay
The live controller's placed orders are kept with their side, price, placement time and cancel time.
Only the quantity changes. It becomes the controller's base qty (opp_sizing `fixed_qty`, or the placed qty
in arm-A windows) times a per-class multiplier. The class is decided on the simulated inventory at placement:

| class | definition | sizing |
|---|---|---|
| COMPLETE (a) | light side (sim unmatched > 0) | = sim unmatched, as the controller already does (ALREADY_COMPLETES) |
| EXT_HEDGE (b) | post-lock EXTEND whose completion is executable now: px + other side's own bid <= 0.96 - gap | m_hedge |
| OPEN (c) | no inventory | m_open |
| EXT_DIR_PRE / EXT_DIR_POST (d) | every other EXTEND (it grows unmatched) | m_pre / m_dir |

**Fill model (anchored).** The part of a simulated order up to the qty the live order actually filled fills
when and as it did live, credited at 1.0. Size beyond the live order fills only after the live order has
filled in full, on price-through on the 5 s STEP grid (own bid < px or own ask <= px), as in
`inv_mgmt/im_sim.py`. That extra size is credited at PREC, which is 1.0, with 0.6 as a sensitivity.
A live order that never filled never fills in the simulation. Only one order is outstanding at a time.

**Equal-risk caps for every variant.** The window worst-case loss is capped at <= 0.50 and the unmatched
notional at <= 0.40. Settlement is at the outcome inferred from the final p_up. Fees are 0 (maker).

**Parity.** The replica of the live sizing (a6c3a24e arm B 3/3/15/15; 72f1a2a8 arm B 1/1/5/5; arm A 1x)
reproduces the actual deduped fills, settled at the inferred outcome, exactly in 22 of 23 windows.
The exception is 1430z (arm A): model +0.037 vs actual +0.006. 1630z and 1650z have no outcome and are excluded.
The a6c3a24e arm-B replica totals -0.429 (matched +0.218, residual -0.647), as observed.

## Results, arm-B windows, n = 13 (1405-1555z on 72f1a2a8, 1605-1655z on a6c3a24e), PREC 1.0
| variant (open/pre/hedge/dir) | total | matched | resid | worstW | worstFl | maxCap | LOWO min,max |
|---|---|---|---|---|---|---|---|
| A live 15x (3/3/15/15) | -0.599 | +0.461 | -1.060 | -0.139 | -0.139 | 1.30 | -0.725,-0.460 |
| B base1 open3 post5 (3/1/5/5) | -0.226 | +0.358 | -0.585 | -0.105 | -0.124 | 1.21 | -0.315,-0.121 |
| **SEG 3/1/5/1** | **-0.044** | +0.206 | -0.250 | -0.105 | -0.124 | 0.31 | **-0.111,+0.061** |
| SEG 3/1/1/1 (no hedge class) | -0.089 | +0.161 | -0.250 | -0.105 | -0.124 | 0.31 | -0.114,+0.016 |
| SEG 3/1/5/3 | -0.135 | +0.294 | -0.429 | -0.105 | -0.124 | 0.75 | -0.213,-0.030 |
| SEG 3/1/5/5, directional add gated by floor >= min(floor,0) | -0.049 | +0.208 | -0.257 | -0.105 | -0.124 | 0.39 | -0.116,+0.056 |
| SEG 1/1/5/1 | -0.004 | +0.166 | -0.170 | -0.041 | -0.042 | 0.28 | -0.071,+0.037 |
| all 1x | -0.049 | +0.122 | -0.170 | -0.041 | -0.042 | 0.28 | -0.071,-0.008 |

* At PREC 0.6, arm-B: A -0.547, B -0.226, SEG 3/1/5/1 -0.044. This is identical because the extra size in these
  variants is almost all live-observed.
* All 21 windows, with arm A rescaled from 1x, PREC 1.0: A -0.721, B -0.328, SEG -0.146 (worst floor -0.124 = B,
  LOWO min -0.213 vs B -0.417). At PREC 0.6: A -0.625, B -0.292, SEG -0.110.
* a6c3a24e only (fcvtape4, arm B, n = 6): A -0.429, B -0.183, SEG -0.089 (LOWO min -0.113 vs B -0.223).

## Reading
* The decision rule is met on every cut. SEG 3/1/5/1 beats A and B on total, its worst floor equals B's, and its
  LOWO min is above B's.
* **The gain is almost entirely from not enlarging directional extends.** The class (b) EXT_HEDGE triggered
  once in 13 windows (1515z, +0.045). Every a6c3a24e post-lock 15x add was a cheap-side EXTEND with no
  executable hedge (px + other bid > 0.96). With a 0.02 gap the hedge class never fires, and the variant equals 3/1/1/1.
* Class (a) completions are already sized to the full unmatched qty, so a completion multiplier is inert.
  Over-completion (2x/3x the unmatched) is a directional bet on the light side, and its totals are luck (see tables).
* Matched profit is **not** retained: SEG +0.206 vs B +0.358 vs A +0.461. In this sample, larger matched profit
  came only from larger directional adds that were later completed, and the uncompleted ones cost more. No
  segmentation found here keeps the matched gain without the residual.
* All 1x and SEG 1/1/5/1 are as good or better. The evidence is still "buy less directional", not "buy more
  where attractive". n = 13 is small, and every total is negative or near zero.

## Implementation: reference patch only, not in src
This follows the coordinator's direction (one combined candidate, which the side-selection branch will merge).
`seg_sizing_reference.patch` adds part 4 to `src/l5_btc5m_opp_sizing.py`:

* `L5_BTC5M_SEG_SIZING=ON|ALTERNATE`, with parameters in
  `L5_BTC5M_SEG_SIZING_PARAMS="open=3,ext_pre=1,ext_hedge=5,ext_dir=1,hedge_gap=0"`. Each multiplier is
  bounded to [1,5] and hedge_gap to [0,0.20]. Anything invalid turns the rule off, so it fails closed.
* `Params.seg_sizing` and a `seg_sizing_arm` report are added in the executor for ALTERNATE.
* The COMPLETE path is unchanged, and every enlarged order goes through `_cut`.
* It includes 11 tests. The 3 opp/dyn test files pass (96). The full regression was not run because the disk was full.

Per-class multipliers to merge, as a multiple of the controller's base qty:

| class | multiplier |
|---|---|
| COMPLETE | = unmatched (unchanged) |
| OPEN | 3 (1 also tested: better, -0.004) |
| pre-lock EXTEND | 1 |
| post-lock EXTEND with an executable hedge (px + other side's own bid <= 0.96) | 5 (fired once in 13 windows) |
| post-lock directional EXTEND | 1 |
