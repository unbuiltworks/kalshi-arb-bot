"""Pre-registered grid for the owner's two-sided variants (frozen before held-out). SIMULATED.
A = single-sided track, already selected on TRAIN (t30_alt_L70_hold, grid.py).
B/C/D: open_t in {5, 30} x swing in {0.10, 0.20}; q0 = 10 per side, q_add = 5, cap_usd = 20,
D retain = 0.5.
AMENDMENT (before any held-out run, after TRAIN v1 showed opening combined median 1.02-1.03):
open_off in {0, 3} ticks below the last print on each opening bid.  Selection: per variant, highest TRAIN mean net/window (lat 2, qshare 0.5);
all four selected variants are then evaluated ONCE on held-out, plus sensitivities lat 5 / qshare 1.0."""
GRID2 = {}
for v in ("B", "C", "D"):
    for ot in (5, 30):
        for sw in (0.10, 0.20):
            for off in (0, 3):
                GRID2["%s_t%d_sw%02d_o%d" % (v, ot, int(sw * 100), off)] = dict(
                    variant=v, open_t=ot, swing=sw, q0=10.0, q_add=5.0, cap_usd=20.0, retain=0.5, open_off=off)
