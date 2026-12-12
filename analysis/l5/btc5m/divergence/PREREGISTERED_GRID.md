# Pre-registered grid (frozen before any held-out evaluation)

SIMULATED. Grid and comparison arms: `tools/grid.py` (this commit). Split: chronological, the 2,022 windows
2026-12-04 22:55Z to 2026-12-12 02:35Z sorted by start; first 60% (1,213 windows) TRAIN, last 40% (809) HELD-OUT.
Selection rule: the single grid policy with the highest TRAIN mean net/window at lat 2 s, qshare 0.5 is
evaluated once on HELD-OUT together with `A_proxy` and the taker arms. Selected on TRAIN (`selected.json`):
**t30_alt_L70_hold** (-0.513 $/window on TRAIN at 10-share opens; every grid policy was negative on TRAIN).
Sensitivities (lat 1/5 s, qshare 0.25/1.0) are run on held-out for the selected policy and comparators only.

## Owner clarification: two-sided variants A/B/C/D (`tools/grid2.py`, `tools/sim2.py`)

Grid: open_t {5, 30} x swing {0.10, 0.20} x open_off {0, 3 ticks} for each of B, C, D (24 configs);
open_off was added after TRAIN v1 and before any held-out run (documented in grid2.py).
A = t30_alt_L70_hold. Per-variant TRAIN selection (`selected.json`, `selected2`): B_t5_sw20_o3,
C_t5_sw20_o3, D_t5_sw20_o3. All four are evaluated once on held-out.

## v3: two-sided seed at any price split, three explicit budgets (`grid2.GRID3`)

Budgets F0 (reserved floor >= 0), PCT (>= 0.5 x high water), DOWN (>= -downside_usd, 1.0 or 2.5 at the
10-share sim scale) x open_off {0, 3, 6} ticks x swing {0.10, 0.20}; open_t 5 s, q0 10 per side, add 5, cap 20.
Frozen TRAIN selection before any held-out run of these: F0_o3_sw10, PCT_o6_sw20, DOWN1_o6_sw20.
Held-out is reported by opening price split (50/50 to >80/20) descriptively, not used for selection.
Scope frozen by the owner after this grid: no further variants.
