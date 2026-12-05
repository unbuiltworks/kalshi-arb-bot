# Front-of-queue go/no-go harness: synthetic toxic

HYPOTHETICAL 1-share orders against recorded public books and prints. Markouts are not P&L. Nothing here is realized.

Settings: hold 300 s, cancels ahead prorata, price band 0.05-0.95, families all, control reps 5. Half split at t0 = 1000851.

**Verdict (FRONT_IMPROVE; GO iff mo60 >= 0 and 90% CI lower > -0.5c in both halves): NO-GO** (H1: mo60 -0.43 [-0.74, -0.12]; H2: mo60 -0.63 [-0.90, -0.36])

FRONT_IMPROVE - CONTROL mo60: +0.24 c

| policy | placements | P(fill) | SURVIVED share | mo60 c [90% CI] | settled c [90% CI] | H1 mo60 | H2 mo60 |
|---|---|---|---|---|---|---|---|
| FRONT_IMPROVE | 2400 | 0.698 | 0.01 | -0.53 [-0.70, -0.35] (n 1676, mk 24) | +0.96 [+0.03, +1.87] (n 1676, mk 24) | -0.43 [-0.74, -0.12] (n 822, mk 24) | -0.63 [-0.90, -0.36] (n 854, mk 24) |
| FRONT_NEWLEVEL | 1968 | 0.476 | 0.08 | -0.28 [-0.60, +0.04] (n 937, mk 24) | -1.05 [-2.98, +0.80] (n 937, mk 24) | -0.45 [-0.87, -0.02] (n 455, mk 24) | -0.12 [-0.54, +0.30] (n 482, mk 24) |
| BACK_JOIN | 2400 | 0.468 | 0.09 | -0.31 [-0.65, +0.06] (n 1122, mk 24) | +1.74 [-0.17, +3.67] (n 1122, mk 24) | -0.39 [-0.93, +0.19] (n 544, mk 24) | -0.23 [-0.60, +0.16] (n 578, mk 24) |
| CONTROL | 12000 | 0.418 | 0.05 | -0.77 [-1.04, -0.50] (n 5022, mk 24) | -0.58 [-1.98, +0.71] (n 5022, mk 24) | -0.63 [-0.96, -0.31] (n 2476, mk 24) | -0.90 [-1.32, -0.45] (n 2546, mk 24) |

By fill class (mo60 / settled):

- FRONT_IMPROVE SURVIVED: fills 23; mo60 +2.00 [-0.25, +4.04] (n 23, mk 17); settled +10.00 [-2.26, +22.73] (n 23, mk 17)
- FRONT_IMPROVE EMPTIED: fills 1653; mo60 -0.56 [-0.74, -0.38] (n 1653, mk 24); settled +0.83 [-0.17, +1.82] (n 1653, mk 24)
- FRONT_NEWLEVEL SURVIVED: fills 78; mo60 +1.37 [+0.32, +2.42] (n 78, mk 24); settled -10.17 [-16.34, -4.01] (n 78, mk 24)
- FRONT_NEWLEVEL EMPTIED: fills 859; mo60 -0.43 [-0.80, -0.06] (n 859, mk 24); settled -0.23 [-2.06, +1.49] (n 859, mk 24)
- BACK_JOIN SURVIVED: fills 97; mo60 +3.25 [+2.37, +4.26] (n 97, mk 23); settled +2.57 [-4.35, +9.05] (n 97, mk 23)
- BACK_JOIN EMPTIED: fills 1025; mo60 -0.64 [-1.04, -0.23] (n 1025, mk 24); settled +1.66 [-0.52, +3.86] (n 1025, mk 24)
- CONTROL SURVIVED: fills 251; mo60 +2.48 [+1.63, +3.34] (n 251, mk 24); settled +4.00 [-0.71, +9.19] (n 251, mk 24)
- CONTROL EMPTIED: fills 4771; mo60 -0.94 [-1.23, -0.65] (n 4771, mk 24); settled -0.82 [-2.29, +0.61] (n 4771, mk 24)

By family (mo60 / settled):

- FRONT_IMPROVE synth: placements 2400, fills 1676; mo60 -0.53 [-0.70, -0.35] (n 1676, mk 24); settled +0.96 [+0.03, +1.87] (n 1676, mk 24)
- FRONT_NEWLEVEL synth: placements 1968, fills 937; mo60 -0.28 [-0.60, +0.04] (n 937, mk 24); settled -1.05 [-2.98, +0.80] (n 937, mk 24)
- BACK_JOIN synth: placements 2400, fills 1122; mo60 -0.31 [-0.65, +0.06] (n 1122, mk 24); settled +1.74 [-0.17, +3.67] (n 1122, mk 24)
- CONTROL synth: placements 12000, fills 5022; mo60 -0.77 [-1.04, -0.50] (n 5022, mk 24); settled -0.58 [-1.98, +0.71] (n 5022, mk 24)
