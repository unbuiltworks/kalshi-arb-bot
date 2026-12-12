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
