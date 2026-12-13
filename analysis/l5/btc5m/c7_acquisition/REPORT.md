# C7: initial acquisition and continuous replenishment (offline, flags default OFF)

Branch `dev/l5-btc5m-c7-acquisition` from `2d537d1e` (C6 integrated). Offline only: simulated venue, no network, no
credentials, no limit constants changed. Every number below is a **simulated replay on 5 diagnostic windows** (the
4 synthetic suite books plus `c4-1325z`). It is **not evidence** about the 24 Campaign 4 windows. Those recorder
tapes are not in this environment, so the 24-window held-out run has to be done by the research service with the
command at the end.

## 1. Why C6 replenishment produced zero fills (E_D_rep == D)

I instrumented `DI.engine`/`DI.propose` on every step (tests/test_l5_btc5m_c7.py documents both causes). There are
two independent blockers, and either one alone is enough:

1. **The EV gate is a directional-edge test.** Every non-BASE engine candidate must satisfy `EV > ev_margin*q`, where
   `EV = P_fill*q*(mid - 0.02 haircut - 1 tick fill-adverse - bid - fee)`. For a maker bid at the touch, `mid - bid`
   is half a spread (0.005-0.01), so `edge_if_filled` is about -0.02 on every step. The gate can never pass. On
   `oscillating`, 42/42 replenish candidates had EV <= 0. The C6 break-even completion candidate fails the same
   gate (this was intended in C6: `test_engine_does_not_force_break_even_completion`).
2. **Proposer and retention.** With `speculative` OFF, `DI.propose` admits only RISK_REDUCING single-side buys, so
   balanced post-pair inventory gives `SPECULATIVE_OFF,EV`. Even a fee-safe two-sided pair add (pair cost 0.98) is
   refused by **STRICT retention** once a small profitable pair exists. Retention keeps 50% of the high water (e.g.
   hw 0.02 needs a reserved floor >= 0.01), but one replenish leg filling alone takes the reserved floor to about
   -0.08. The hard limits (subset risk) pass. Retention is the binding gate (`c7.refused.breach == ["RETENTION"]`).
   Relaxing it (the existing `retention: SPLIT_BUDGET` mode) loosens the floor policy, so it is an **owner
   decision**. Arms that use it carry the suffix `_owner`.

## 2. What C7 adds (`L5_BTC5M_C7_PARAMS`, JSON; unset = byte-identical C6)

`src/l5_btc5m_c7.py` holds the candidates. The hook is in `DI.engine`/`DI.choose`. C7 candidates are valued by
**locked pair economics** (never a BTC direction forecast), take their side over non-C7 candidates, are not
cancelled by directional rest-scoring, and still pass every any-subset hard limit and retention check. If the C7
set is refused, the engine falls back to the unchanged C6 decision and traces the breach.

- **Initial acquisition** (stage = exactly one side ever filled). `acq_complete: "BE"` puts the light-side
  completion at `min(floor(1 - heavy_avg - fee - acq_margin), ask - 1 tick)`. It is re-evaluated every step, with
  no one-tick ladder, as the evidence in ONE_SIDED_7 (c) asks. `acq_first_leg_max` caps the opening set's
  per-leg size until something fills.
- **Continuous replenishment** (stage = both sides have filled). `replenish: "PAIR"`:
  - Balanced inventory: an **atomic** two-sided add of `rep_qty` at both bids, iff `bid_up + bid_dn + 2 fee <= 1 - rep_margin`. It is never placed as a lone leg.
  - Imbalanced inventory: a light-side top-up at the pair-safe cap.
  - Cutoff `rep_cutoff_s` 270.
- The reporting keeps them apart. `split_report.py` shows acquisition (initial inventory) net and post-pair net
  separately, plus net on the windows where D's own initial pair was one-sided.

Margins (0.00/0.01/0.02/0.04) and leg cap 0.30 are taken from prior evidence or round numbers. **None was tuned on
any window reported here.**

## 3. Diagnostic results (5 windows; not evidence)

### ALL / CENTRAL (ref D)
| arm | windows | net | vs ref | one-sided net (ref one-sided n) | paired-window net | acquisition (initial inventory) net | post-pair (replenish/accum) net | paired | worst window |
|---|---|---|---|---|---|---|---|---|---|
| D | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| F_acq_be00 | 5 | -1.0264 | -0.4014 | -0.8364 (3) | -0.1900 | -0.5500 | -0.4764 | 3 | -0.3550 |
| F_acq_be01 | 5 | -0.5374 | 0.0876 | -0.5474 (3) | 0.0100 | -0.5350 | -0.0024 | 3 | -0.3250 |
| F_acq_be02 | 5 | -0.6350 | -0.0100 | -0.6550 (3) | 0.0200 | -0.6350 | 0.0000 | 2 | -0.3250 |
| F_acq_be01_leg030 | 5 | -0.3210 | 0.3040 | -0.3270 (3) | 0.0060 | -0.3210 | 0.0000 | 3 | -0.1950 |
| G_rep02 | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| G_rep02_SPLIT_owner | 5 | -0.6520 | -0.0270 | -0.6550 (3) | 0.0030 | -0.6250 | -0.0270 | 2 | -0.3250 |
| G_rep04_SPLIT_owner | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| D_SPLIT_owner | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| H_be01_rep02 | 5 | -0.5374 | 0.0876 | -0.5474 (3) | 0.0100 | -0.5350 | -0.0024 | 3 | -0.3250 |
| H_be01_rep02_SPLIT_owner | 5 | -0.5659 | 0.0591 | -0.5474 (3) | -0.0185 | -0.5350 | -0.0309 | 3 | -0.3250 |

### ALL / PESSIMISTIC (ref D)
| arm | windows | net | vs ref | one-sided net (ref one-sided n) | paired-window net | acquisition (initial inventory) net | post-pair (replenish/accum) net | paired | worst window |
|---|---|---|---|---|---|---|---|---|---|
| D | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| F_acq_be00 | 5 | 0.0511 | -0.0639 | -0.2089 (4) | 0.2600 | 0.0000 | 0.0511 | 3 | -0.2833 |
| F_acq_be01 | 5 | -0.0950 | -0.2100 | -0.1000 (4) | 0.0050 | -0.0950 | 0.0000 | 2 | -0.1050 |
| F_acq_be02 | 5 | -0.0850 | -0.2000 | -0.0950 (4) | 0.0100 | -0.0850 | 0.0000 | 2 | -0.1050 |
| F_acq_be01_leg030 | 5 | -0.0570 | -0.1720 | -0.0600 (4) | 0.0030 | -0.0570 | 0.0000 | 2 | -0.0630 |
| G_rep02 | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| G_rep02_SPLIT_owner | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| G_rep04_SPLIT_owner | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| D_SPLIT_owner | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| H_be01_rep02 | 5 | -0.0950 | -0.2100 | -0.1000 (4) | 0.0050 | -0.0950 | 0.0000 | 2 | -0.1050 |
| H_be01_rep02_SPLIT_owner | 5 | -0.0155 | -0.1305 | -0.0940 (4) | 0.0785 | -0.0950 | 0.0795 | 2 | -0.1050 |

Held-out mechanics check on the same 5 windows (even-index = train, odd-index = test):
SELECTED ON TRAIN: F_acq_be01_leg030; TEST vs D: CENTRAL -0.0240, PESSIMISTIC -0.2140 -> DOES NOT BEAT REF ON HELD-OUT

What this shows, mechanically, and nothing more:
- **`acq_margin` 0.00 is harmful.** A pair completed at exactly 1.00 sets high water to 0. Retention is then "not
  protected", and BASE accumulates without a reserve (chop_fast -0.355 vs +0.01). Use a margin of at least 0.01.
- `F_acq_be01` turns `c4-1325z` from -0.105 into +0.003 (the complement filled at the BE cap). Under PESSIMISTIC it
  loses 0.21 on the synthetic books.
- `F_acq_be01_leg030` gains mostly through **size**: a smaller first leg shrinks one-sided losses and pair profit in
  proportion. That is not an economic improvement per unit of risk, and PESSIMISTIC is -0.17.
- `G_rep02` is identical to D (STRICT retention refuses every pair add). With `SPLIT_BUDGET` (owner decision),
  replenishment fills, but the net is -0.03 central and 0.00 pessimistic here.
- **No arm beats D on the held-out windows under both fill models in this diagnostic set.**

## 4. The 24-window run (research service, with the Campaign 4 recorder tapes)

```
python scripts/l5_btc5m_c6_ablation.py <C4_TAPE_DIR> \
  --arms-file analysis/l5/btc5m/c7_acquisition/arms_c7.json --ref D \
  --json c7_24w.json > c7_24w_table.md
python analysis/l5/btc5m/c7_acquisition/split_report.py c7_24w.json --ref D > c7_24w_split.md
```
Selection rule (fixed in advance):
- Choose an arm only on the **even-index (train)** windows, and only if it beats D there under **both** CENTRAL and
  PESSIMISTIC.
- Report the arm's **odd-index (test)** result without changing anything.
- An arm counts as better than D only if its test result is above D under both fill models.
- `_owner` arms loosen the retention floor policy. They are diagnostics and need explicit owner approval before any
  promotion.

Labels: everything here is a historical replay or a simulation. None of it is realized.
