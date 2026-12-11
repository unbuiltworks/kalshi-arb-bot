# BTC5m Win-Win residual stop: gate and MODELLED replay (2026-12-11)

Branch `dev/l5-btc5m-resid-stop`, from bd3bfbe9. Offline only. Nothing was deployed or armed and no variable was set.

## Gate

`L5_BTC5M_WINWIN_RESID_STOP_QTY=X` (unset = off, byte-identical). Inside `_winwin_narrow_accumulation`, before
Win-Win evaluates the accumulation PLACEs, any add on a side whose unmatched qty is already >= X is dropped. Unmatched
qty is own side minus other side, counting held inventory plus every resting order, including core PLACEs queued in the
same step. A completion (an order on the side that is strictly behind) can never be blocked. Core orders are not touched.
Garbage, 0, negative or non-finite values fail closed to 0, so no add goes on a level or leading side and completions
still pass. The evaluation carries `accumulation.resid_stop` only when the gate is set.

How it differs from d2529d29 (`L5_BTC5M_DACC_RESIDUAL_EXTEND_MAX_QTY`, rejected in
`residual_control/RESULT.md`):
- this gate sits in the Win-Win narrow step, not in DACC;
- it counts resting orders;
- it refuses the add outright and does not cap its size.

The economic question is the same, so the same test applies: does it beat random thinning?

## Evaluation (MODELLED counterfactual; fills and venue settlement are real, the removals are not)

Data: the fcv campaign, 05:50 to 07:45Z Dec 11, 24 windows, 113 venue fills, 42 of them `ww_directional`
(`fcvwork/fills.json`). Outcomes come from the last STEP mid. 0605z is still pending at the venue and is taken as UP.
The base model gives +0.1338, close to the venue's +0.1400 for the 22 settled windows plus 0605z.

Method (`eval_resid_stop.py`; output in `result.json`):
- Walk each window's fills in order and remove a `ww_directional` fill when the counterfactual unmatched qty of its
  side is >= X.
- Trim each later completion by the completion deficit the removals created. These are the "lost completions".
- Random thinning removes the same number of ww_directional fills at random from the campaign (5000 draws), with the
  same trimming.

Limitation: the fills tape has no resting orders. The live gate also counts them, so live it would block at least as
often as modelled here.

| X | blocked WW fills | settled value of blocked fills | lost completions (qty, value) | Δ net (modelled) | random thin Δ mean [p5, p95] | P(random ≥ rule) |
|---|---|---|---|---|---|---|
| 0.10 | 6: 0550z DOWN 0.10@0.11; 0725z DOWN 0.14@0.08, 0.12@0.09; 0740z UP 0.04@0.21, 0.05@0.21, 0.20@0.06 | +0.1961 | 0550z UP 0.10@0.77 (+0.0230), 0725z UP 0.26@0.79 (−0.2054); total −0.1824 | **−0.0137** (0550z −0.0120, 0725z −0.0326, 0740z +0.0309) | −0.0114 [−0.043, +0.020] | 0.54 |
| 0.20 | 1: 0725z DOWN 0.12@0.09 | +0.1092 | 0725z UP 0.12@0.79 (−0.0948) | **−0.0144** (0725z only) | −0.0020 [−0.014, +0.011] | 0.95 |
| 0.30 | 0 | 0 | none | 0 | 0 | — |

Window 0740z (UP 0.39 unmatched, settled −0.0624, outcome DOWN): UP fills were 0.07 straddle, then directional
0.03@0.28, 0.04@0.21, 0.05@0.21 and 0.20@0.06, so unmatched reached 0.10, 0.14, 0.19 before each later add.
- X=0.10 blocks the last three, saving +0.0309. The residual falls from 0.39 to 0.10 and the window from −0.0624 to −0.0315.
- X=0.20 blocks nothing in 0740z, because unmatched was 0.19 before the 0.20 add (filled inventory). Counting resting
  orders, live could differ.
- X=0.30 blocks nothing.

Window 0725z (settled +0.059, fully matched): the DOWN adds ran ahead of the UP completions (0.39@0.79 at t=244 s).
Each blocked cheap DOWN lot (0.08 to 0.09) cost a pair worth about +0.12 to +0.13. The gate removes profitable pair
formation here.

## Reading

- At X=0.10 the gate saves 0740z (+0.031) but gives back more in 0725z and 0550z (−0.045). Its net −0.014 equals
  random thinning (P=0.54). It does not tell bad accumulation from good.
- At X=0.20 it trims only profitable accumulation (0725z) and does worse than 95% of random draws.
- At X=0.30 it never fires on this tape.
- This agrees with residual_control/RESULT.md (38 windows): rules that gate extends on residual do not beat random
  thinning. Whether an open residual ends as a loss or as a cheap pair depends on whether the completion later fills.
  The unmatched qty at add time does not tell the two apart.
- n is small: 3 windows are affected at most. Every Δ is about 1/1000 of $5/window.

## Recommendation

Do not arm, and do not A/B this gate on this evidence. Keep it default-off in code only as a shadow diagnostic. It
should be re-evaluated only if a new campaign shows residual losses concentrated in adds made after unmatched ≥ X,
without 0725z-type profitable lead-adds. The binding problem remains completion fill (see residual_control §1), not
the add count.
