# Portfolio add selector with a simulated repair allowance (2026-12-21, corrected)

OFFLINE. Controller sources unchanged from 757ab0d33. MODELED: through-only fills on recorded top-of-book,
not fill evidence, not realized profit. The allowance values 0 / 0.01 / 0.02 / 0.04 are the owner's
predeclared sensitivity inputs (#251 7922790038), not approved limits. 239 windows are exploratory; no row
was tuned.

Supersedes `README_firstrun_SUPERSEDED.md` and the `*_SUPERSEDED` outputs. Two defects in the first wrapper:
1. a negative floor was passed as the peak, so `select()` returned `()` before evaluating any bid;
2. the filter wrapped only the engine: cheap-ladder rungs, placed after the engine on the same decision,
   bypassed it, and an engine proposal at a rung's price was passed as an already-approved resting order.
   The stop arm leaked the same way for one decision. `portfolio_239_firstrun_tagged_SUPERSEDED.json` is the
   first configuration re-run with every fill tagged by source (478 of 478 results identical to the first run).

Corrected wrapper (`tests/research_portfolio_replay.py`): protected profit = max(0, previous peak, floor);
the filter sits on the final proposal after the ladder step; a resting order passes only if the selector
admitted it or it was resting when both sides were first held. Post-pair fills without an admission in the
stop and selector arms: 0 in every run below.

Allowance ledger (`research/portfolio_ledger.py`, 6 control tests): one cumulative allowance per window; a
repair may START only from equal holdings with a negative floor and no protected profit; charge = worst floor
drop of the clip over any fill subset; outstanding and cancel-pending remainder reserved once; fills become
spend; only a confirmed unfilled remainder is released; nothing replenishes on a rebound or a restart.
Gap-reducing buys that do not lower the floor stay eligible at zero allowance.

## All 239 windows, settled sum (per window)

| arm | default | at bid |
|---|---|---|
| unchanged controller | -12.16 (-0.0509) | -9.78 (-0.0409) |
| stop after initial purchases | **-8.88 (-0.0372)** | **-6.44 (-0.0269)** |
| selector, allowance 0 | -9.04 (-0.0378) | -6.93 (-0.0290) |
| selector, allowance 0.01 | -9.04 (-0.0378) | -6.93 (-0.0290) |
| selector, allowance 0.02 | -9.10 (-0.0381) | -6.97 (-0.0292) |
| selector, allowance 0.04 | -10.14 (-0.0424) | -7.84 (-0.0328) |

One-sided windows (42 default, 33 at bid) are identical in every arm: -9.06 and -8.01.
Worst window is the same in every arm: -0.3236 default, -0.3950 at bid (both stranded openings).

## Repair of an initially losing pair

Windows whose first two-sided position has a negative floor: 114 default, 117 at bid.

| allowance | repair submissions | windows with a charged fill | both outcomes turned positive | failed repairs | settled vs allowance 0 | worst added downside |
|---|---|---|---|---|---|---|
| default 0 | 0 | 0 | 0 of 114 | - | - | - |
| default 0.01 | 7 | 0 | 0 of 114 | 0 | 0 | 0 |
| default 0.02 | 20 | 3 | 0 of 114 | 3 | -0.060 | -0.020 |
| default 0.04 | 195 | 88 | **3 of 114** | 85 | **-1.098** | -0.0396 |
| at bid 0 | 0 | 0 | 0 of 117 | - | - | - |
| at bid 0.01 | 12 | 0 | 0 of 117 | 0 | 0 | 0 |
| at bid 0.02 | 26 | 5 | 0 of 117 | 5 | -0.039 | -0.020 |
| at bid 0.04 | 213 | 90 | **6 of 117** | 84 | **-0.914** | -0.0400 |

Completed cycles (back to equal holdings after a charged fill): 0 at 0.01 and 0.02; 2 default and 5 at bid
at 0.04. Allowance spent at 0.04: 2.55 default, 2.61 at bid.

Minimum spend an edge-positive first clip needs, per losing-pair window (zero-allowance arm): median 0.021;
at most 0.01 in 6 / 11 windows; at most 0.02 in 18 / 23; at most 0.04 in all 114 / 117. That is why 0.01
admits almost nothing and 0.04 activates in every such window.

Upstream, at balanced-negative decisions (zero-allowance arm): no fresh proposal reached the selector on
1,692 / 1,904 of 4,746 / 4,988 decisions; no gate was loosened.

## Campaign F and control paths (`portfolio_F_and_controls.json`)

Six recorded Campaign F windows: the allowance is used in one (15:25 at bid, 0.04 arm: 0.0336 spent, result
-0.025 -> -0.0586). 15:15 and 15:20 are stranded and identical in every arm. Synthetic one-way and
late-reversal paths never reach two-sided inventory: no activation, identical in every arm. Partial reversal:
balanced and losing, no fresh proposal upstream, no activation.

## Campaign 8 and Campaign F historical fills (`hist_c8.json`, `hist_f.json`)

Unchanged by the corrections (no wrapper involved; the one retention case, 15:10, had a positive peak).
Campaign 8: 37 later fills, +0.1284 settled, 36 pass risk and retention; valuation unavailable (no 14 Dec
book in the research environment).

## Reading

In this model no allowance improves on stopping, and larger allowances lose more: at 0.04 a repair turns both
outcomes positive in 3 to 5 percent of losing pairs and leaves the rest worse off. The model's fills are not
validated against live fills, and Campaign 8's actual later fills were positive.
