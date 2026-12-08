# BTC5m opening quality: the 5 stranded openings (2026-12-08)

OFFLINE research. Nothing deployed, armed or set. Completion frozen (LIVE_SIM strict, 4345c4b5). All P&L is
SETTLEMENT ARITHMETIC on live fills plus the frozen completion simulator, not realized P&L. No order ids committed.

Files: `PREREGISTRATION.md` (written before any filter result), `build_features.py` (features at creation:
order book, recorder tape, venue BRTI 1 s with a 2 s receive lag, `src/l5_btc_reference.probability_up`, de-averaged
raw nowcast), `evaluate.py`, `results.md` (full output).

## Root cause (observed, n=5, low power)
- All 5 strands were **underdog openings** (price 0.28-0.40, mean 0.35 vs 0.46 for completed; perm p=0.03),
  and all 5 lost (won_side 0/5 vs 9/31 for completed). Minimum pair cost after the fill was 0.97-1.00:
  the opposite side never cheapened because the move continued against us.
- All 5 were placed while the 60 s BRTI average was **falling against our side**: dA over 1 s from -0.32 to
  -0.42 USD (completed median -0.07), dA over 5 s from -1.1 to -2.0 (completed median -0.28). The existing FV
  already extrapolates this slope (FV mean minus average: -9 to -12 USD for strands, completed median -2), and
  still gave p_fv 0.36-0.47 above the underdog price, so the FV edge test passed.
- Signed trade flow over 15 s was **toward** our side for strands (+1450 vs -237, p=0.02): we were joining a bid
  the crowd was buying into, just before the price moved away.
- Spread (all 0.01), depth, imbalance, quote/tape age and time in window: no separation.

## FV lag (task 4)
Not supported as the mechanism. The raw nowcast was below price while the existing FV was not in 1/5 strands vs
6/31 completed. Mean (p_now - p_fv) is -0.005 for strands vs -0.015 for completed. The existing model's dA
extrapolation already captures most of the direction; the error is in level/variance, not lag.
Gemini mid was not recorded for these windows, so the Gemini anchor could not be tested.

## Pre-registered filters (train 16:30Z+18:45Z, test 21:05Z)
Baseline TEST: net/window -0.00078, matched 10, strands 2. Every filter: **REJECT**. On train the best
threshold under the matched-count tolerance (-1) was the no-op threshold for F1, F2 and F3, and was worse than baseline for F4.
Descriptively over all 36 windows, only F4 nowcast e=0 (-0.00043/win, matched 31->25) and F3 age<=0.5 s
(-0.00059/win, matched 31->25) improve net, both by giving up 6 matched pairs, so both fail the tolerance.

## Post-hoc hypothesis (NOT accepted, for forward pre-registration only)
"Do not open when the 60 s average moved >= 0.30 USD against our side in the last 1 s" would block 12 of the 36 anchors:
all 5 strands (+0.1295 avoided) and 7 completed (-0.0204), i.e. net -0.00075 -> about +0.0023 per window,
with 3/2/4 blocks (2/1/2 strands) in each campaign. The matched count falls 31 -> 24, which violates the tolerance,
and the threshold was chosen after seeing the strands. A matched pair earns about +0.003 and a strand costs about -0.025,
so a tolerance of -1 matched pair may be too strict economically; that is an owner decision. The next step is
to log this feature in shadow and pre-register the rule on fresh windows.

## Bosona (task 3)
Bosona tapes are Polymarket international fills with no book or intra-window index path (see
dev/l5-btc5m-acquisition-quality aea85667). On the comparable features, its profitable OPENs are spread across
time in window (median fill time 54 s). There is no edge from buying the side that just fell, and its edge
comes with large size and a positive 5 s markout. Our strands look like the "fell > 5c / underdog" bucket,
which has about zero edge per share for Bosona too. A book or index comparison is not possible.
