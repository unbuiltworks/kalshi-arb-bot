# BTC5m post-acquisition inventory management (2026-12-11) - MODELLED, offline

Not settled, not source-accounted, not realized. Script `im_sim.py`, output `tables.out`.
Tapes: fcvtape, fcvtape2 (14:00Z, 72f1a2a8 era), fcvtape3 (1515/1545/1555/1605z; 1605z = a6c3a24e arm B).
Episodes = windows with a filled ENLARGED_POST_LOCK extend and an inferred outcome: n = 5
(1425z, 1515z, 1545z, 1555z, 1605z). Fill model: price-through on the 5 s STEP grid (own bid < px or own
ask <= px), not touch; PREC 1.0 and 0.6. Completion re-quoted each step at min(0.96 - avg heavy cost,
own bid). Fees 0 (maker). Baseline = same model with the actual single enlarged add (k=1).

Result: no variant robustly beats the a6c3a24e behaviour at equal risk.
* Q1 completion pricing: within the 0.96 ceiling the baseline already quotes the highest allowed price;
  every adaptive schedule can only lower it. -1/-3 tick and time-scheduled variants lose 1425z's
  completion (-0.15 to -0.18 total). A t>=250 s completion stop changes nothing. Tails (1545z/1555z) are
  non-reversion; no in-ceiling repricing reaches them.
* Q2/Q5 staging (k = 2/3/5 clips, next clip only after the previous one is matched): totals -0.030/+0.003/
  +0.013 vs +0.099 baseline; LOWO sign flips for every k. Smaller worst window and floor, lower total.
* Q3 ex-ante marginal EV (p_up at the add) does not rank realized marginal (1545z highest ex-ante, lost).
* Q4 no post-lock add: +0.047, worst window +0.002, LOWO always > 0, but total below baseline;
  baseline LOWO min +0.008. n = 5: not distinguishable. No rule established; no code change.

## Pass 2 (coordinator ideas, same model, same 5 episodes)
* Protect locked profit (the add may risk at most a x the pre-add locked floor): a=1 gives +0.053, worst
  window 0.000, floor 0.000; a=3 gives +0.057, floor -0.061. Both are below the baseline total (+0.099) with much lower risk.
* Staged add, next clip released on completion OR on the cheap side's bid returning to or below the stage-1
  price (one order at a time; the release add gets 15 s, then the completion resumes): k=3 gives +0.109
  (prec 0.6: +0.058 vs +0.042), worst window -0.045 vs -0.065, floor -0.155 vs -0.234, capital 0.39 vs
  0.56, LOWO min +0.011. It wins 3/5 windows and loses 1515z/1605z. The net gain (+0.01) is noise at n=5; the risk reduction is consistent.
  A first version, which left the completion unworked after a release, showed +0.37. That was luck from directional
  residual (a bug, fixed). It is a warning about how fragile these totals are.
* Completion rising to the ceiling near expiry: the baseline is already at the ceiling, so every such schedule is a
  lower quote earlier and loses fills (see the cmp rows).
* Residual-aware sizing is the protect-a family above.
Not implemented: no variant improves total net robustly. The a6c3a24e windows after 16:05Z were not ingested: one STEP line is about 10 KB, so a window is about 600 KB of
tool output, and the read-only log tool has no file sink.

## Pass 3 (2026-12-11): staged accumulation on the real a6c3a24e 15x/9x arm-B windows - MODELLED
Script `im_staged.py` (rerunnable over every file in fcvtape2/3/4; later dirs override a window), output `tables_staged.out`.
New episodes 1605z/1615z/1625z/1635z (15x post-lock) and 1645z (9x pre-lock); 1610/1620/1630/1640/1650z have no enlarged
extend fill or no outcome. Parity (model k=1 vs actual fills settled at inferred outcome): exact in 7/9 windows;
1425z +0.10 (model completes, live did not), 1515z -0.057, 1605z -0.030.
* Every staged variant (k=2/3/5 x release P, E, C and combinations, prec 1.0/0.6) beats the baseline total on fcvtape4 and on
  the expanded n=9 (best k=5 P -0.165, k=3 P -0.242 vs -0.444), with a smaller worst window/floor and higher LOWO min.
* But the gain is size, not staging: a single Q/3 clip with no later stage gives -0.178 (k=3 P -0.242), Q/5 -0.127 (k=5 P -0.165),
  no add -0.053, at lower capital. Stages 2+ have negative marginal value in this sample. Release rules E and C release more
  and lose more than P. Every variant is net negative: 7 of the 9 adds were on the losing side.
* Not implemented: staging is dominated by plain size reduction. Changing the post-lock multiplier is a sizing change for the owner.
