# BTC5m: why accumulation buys the eventual losing side (2026-12-11), OFFLINE / MODELLED / conditional

Script `side_sel.py` (reuses the im_staged.py tape loader from dev/l5-btc5m-inv-mgmt), output `out.txt`.
Tapes fcvtape2/3/4 (scratchpad). 21 windows with an inferred outcome (1400-1435z on the 72f1a2a8 era, 1515z-1700z on a6c3a24e; 1630z/1650z have
no outcome). Outcome = final p_up >0.9/<0.1 after t>255 s. Nothing here is settled, source-accounted or realized; fees 0 (maker).
STEP lines carry no BTC spot or strike: the controller fair value p_up (BTC-derived; p_age_s is its age) stands in for distance-from-strike.
Market-implied p = UP-book mid (own-side book for DOWN). Order ids are not printed.

## Live fills (real fills, inferred settlement)
Live total -0.526 (matched +0.460, residual -0.986), 7/21 windows >0 (sign p=0.19). Arm A -0.054 (n=8), arm B -0.472 (n=13).
ADD fills (raise the heavier side): 50, of which 30 (60%) are on the losing side. COMPLETE fills: 29, of which 17 (59%) are on the losing side.

### Decomposition: losing-side ADDs
| cause | count view (n=30 losing of 50 ADD) | $ view (losing-ADD cost 1.366) |
|---|---|---|
| (1) pricing / side selection (buying the side the market already prices as unlikely) | expected losers at decision mid 33.3 (67%) vs observed 30 (60%): **explains all of the excess**. 28/30 (93%) losing adds were underdogs (mid<0.5) at decision, 16/30 cheap (mid<=0.25) | post-fill -1.274 is mostly the expected outcome of underdog buys; bidding below mid earned +0.100 |
| (2) maker adverse selection placement->fill | +0.9 extra expected losers (3%); 18/30 had mid fall >=0.02 before the fill | -0.192 (14%); all ADDs -0.231, COMPLETEs -0.330. **Placement->fill drift on all fills is -0.561, about the whole live loss (-0.526)** |
| (3) stale / optimistic fair value | p_age>2 s on 4/30 (13%); FV was above mid by >=0.03 on 17/30 (57%), perceived extra edge +0.243 that the market did not price. FV Brier 0.175 vs market 0.185 on ADD fills, so FV is not worse than the market | ~0 realized beyond (1); latency is not material (p_age median 1.7 s, max 2.8 s) |
| (4) post-lock 5x/15x sizing | chooses no side: 0 of the count. 10/30 losing adds (33%) were post-lock, 16/30 enlarged | 0.887 of 1.366 (65%) is size above 1x on losers, offset by +0.945 above 1x on winners: net +0.058. It is a magnifier of variance, not the cause of the sign |

As a stand-alone position, ADD inventory made +0.140. The live loss sits in the COMPLETE fills (stand-alone -0.666: adverse -0.330, post-fill -0.620).
Completions fill when the lighter side is falling, so they lock a pair that then resolves against the remaining residual.

## Are winning-side resting bids left behind? Yes.
| placed bids | winner side | loser side |
|---|---|---|
| all | 69 placed, 46% filled; mid +0.084 at +30 s; unfilled: mid ends +0.173 above our bid | 68 placed, 69% filled; mid -0.102 at +30 s |
| ADD | 36, 56% filled | 46, 70% filled |
| COMPLETE | 33, **36% filled**, unfilled ones end +0.208 above our bid | 22, **68% filled** |
A maker bid at or below the best bid fills when the price falls through it, and a falling price is evidence for the losing side.

## Strategy replay (identical limits: exposure 2.00, unmatched 0.40, window loss 0.50, maker at own bid, one order, $0.10 clip)
**No parity:** the CUR emulator (cheap-side edge rule, max_px 0.20, min_edge 0.03, t_left>=150, 0.96 completion, 5x post-lock) gives -3.61 against live -0.53.
The CUR deltas below are therefore against a strawman. Fill model "through" (book trades through our price); eqcap = total scaled linearly to CUR's average capital.
| strat | total | matched | resid | avg cap | ROC/cost | eqcap | win% of fill qty | worst W | d vs CUR [boot95] sign p | windows >0 (p) |
|---|---|---|---|---|---|---|---|---|---|---|
| CUR | -3.614 | +0.398 | -4.013 | 0.94 | -0.545 | -3.614 | 11% | -0.345 | - | 3/21 (0.00) |
| CUR1x | -1.680 | +0.359 | -2.039 | 0.55 | -0.358 | -2.893 | 20% | -0.100 | +1.94 [+0.98,+2.98] 0.00 | 3/21 |
| FAV (mid 0.55-0.90) | -0.928 | +0.118 | -1.046 | 0.70 | -0.070 | -1.259 | 47% | -0.300 | +2.69 [+0.71,+4.57] 0.03 | 13/21 (0.26) |
| MOM (30 s rise >=0.03) | -0.792 | +0.186 | -0.978 | 0.67 | -0.064 | -1.110 | 46% | -0.281 | +2.82 [+1.54,+4.11] 0.00 | 13/21 (0.26) |
| HYB (strong side + fee-safe complement <=0.96) | -0.864 | -0.685 | -0.178 | 0.74 | -0.060 | -1.094 | 50% | -0.173 | +2.75 [+1.28,+4.23] 0.01 | 8/21 (0.50) |
Sensitivity (out.txt): touch, through+1 tick and prec 0.6 keep the ordering, and every strategy stays negative. FAV vs CUR at prec 0.6: CI crosses 0.
Favourite-led fills win only 46-50% of the time although they buy at mid ~0.55-0.9: the same adverse selection. HYB's matched leg turns negative because the favourite flips and both legs are bought expensively.

## Conclusions (n=21 windows, offline, conditional)
1. The losing-side count is explained by side selection: the controller buys underdogs, and underdogs lose at about the rate the market prices.
   It is not explained by a stale fair value, and the 5x rule only scales it.
2. The money loss is maker adverse selection: placement->fill drift is -0.56 against a -0.53 live total, and winning-side bids, completions above all,
   are left behind (fill rate 36% against 68%).
3. Every alternative is negative in absolute terms and none beats no trading (sign p>=0.26). The gains over CUR come from an emulator without parity.
   That is not distinguishable from noise, and it is not evidence for a live change.
Recommendation: **no default-off candidate is supported**. Any next step should measure the fill asymmetry of completions on live fills (fill-conditional
completion pricing), not change side selection or post-lock size on this evidence. A post-lock multiplier change is a sizing/risk decision for the owner.
