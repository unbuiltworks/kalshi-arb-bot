# Front-of-queue go/no-go harness: PMUS sports recorder touch tape 5 Dec 18:00-20:48Z (PREVIEW: touch only, not raw deltas)

HYPOTHETICAL 1-share orders against recorded public books and prints. Markouts are not P&L. Nothing here is realized.

Settings: hold 300 s, cancels ahead prorata, price band 0.05-0.95, families ['tennis', 'table tennis', 'TT props'], control reps 5. Half split at t0 = 1796498931.

**Verdict (FRONT_IMPROVE; GO iff mo60 >= 0 and 90% CI lower > -0.5c in both halves): NO-GO** (H1: mo60 -1.40 [-1.73, -1.02]; H2: mo60 -1.89 [-2.21, -1.57])

FRONT_IMPROVE - CONTROL mo60: +0.77 c

| policy | placements | P(fill) | SURVIVED share | mo60 c [90% CI] | settled c [90% CI] | H1 mo60 | H2 mo60 |
|---|---|---|---|---|---|---|---|
| FRONT_IMPROVE | 3373 | 0.648 | 0.06 | -1.66 [-1.92, -1.36] (n 2187, mk 131) | -1.53 [-4.14, +0.59] (n 1846, mk 122) | -1.40 [-1.73, -1.02] (n 1027, mk 83) | -1.89 [-2.21, -1.57] (n 1160, mk 62) |
| FRONT_NEWLEVEL | 2383 | 0.561 | 0.09 | -2.04 [-2.43, -1.73] (n 1337, mk 118) | -1.62 [-3.95, +0.92] (n 1145, mk 108) | -1.99 [-2.48, -1.60] (n 713, mk 73) | -2.10 [-2.67, -1.56] (n 624, mk 59) |
| BACK_JOIN | 7408 | 0.522 | 0.11 | -2.00 [-2.43, -1.63] (n 3865, mk 162) | -2.81 [-4.79, -1.05] (n 3267, mk 152) | -1.54 [-1.96, -1.17] (n 2051, mk 106) | -2.52 [-3.06, -1.98] (n 1814, mk 74) |
| CONTROL | 15142 | 0.620 | 0.11 | -2.43 [-3.25, -1.71] (n 9394, mk 111) | -3.54 [-6.96, -0.89] (n 8118, mk 102) | -1.98 [-2.74, -1.37] (n 3558, mk 65) | -2.70 [-3.99, -1.75] (n 5836, mk 59) |

By fill class (mo60 / settled):

- FRONT_IMPROVE SURVIVED: fills 124; mo60 +0.35 [-0.33, +0.98] (n 124, mk 48); settled -5.93 [-15.81, +4.22] (n 107, mk 41)
- FRONT_IMPROVE EMPTIED: fills 2063; mo60 -1.78 [-2.04, -1.49] (n 2063, mk 131); settled -1.26 [-3.89, +0.86] (n 1739, mk 122)
- FRONT_NEWLEVEL SURVIVED: fills 127; mo60 +0.66 [+0.04, +1.37] (n 127, mk 51); settled -6.53 [-12.38, -0.23] (n 105, mk 44)
- FRONT_NEWLEVEL EMPTIED: fills 1211; mo60 -2.33 [-2.75, -1.96] (n 1210, mk 112); settled -1.12 [-3.54, +1.63] (n 1040, mk 102)
- BACK_JOIN SURVIVED: fills 439; mo60 +0.33 [-0.20, +0.79] (n 439, mk 79); settled -1.95 [-8.48, +5.28] (n 328, mk 71)
- BACK_JOIN EMPTIED: fills 3430; mo60 -2.30 [-2.71, -1.93] (n 3426, mk 159); settled -2.90 [-5.02, -0.94] (n 2939, mk 150)
- CONTROL SURVIVED: fills 989; mo60 +0.48 [-0.82, +1.62] (n 989, mk 49); settled +4.34 [-7.40, +16.61] (n 862, mk 42)
- CONTROL EMPTIED: fills 8405; mo60 -2.77 [-3.68, -1.98] (n 8405, mk 111); settled -4.47 [-8.77, -1.41] (n 7256, mk 102)

By family (mo60 / settled):

- FRONT_IMPROVE TT props: placements 608, fills 408; mo60 -1.39 [-1.92, -0.97] (n 408, mk 79); settled -2.25 [-6.11, +1.37] (n 408, mk 79)
- FRONT_IMPROVE table tennis: placements 344, fills 197; mo60 -1.96 [-2.79, -1.12] (n 197, mk 27); settled +1.41 [-5.38, +7.64] (n 197, mk 27)
- FRONT_IMPROVE tennis: placements 2421, fills 1582; mo60 -1.69 [-1.98, -1.33] (n 1582, mk 25); settled -1.76 [-4.66, +1.01] (n 1241, mk 16)
- FRONT_NEWLEVEL TT props: placements 383, fills 202; mo60 -1.90 [-2.63, -1.13] (n 201, mk 68); settled +1.79 [-3.65, +6.91] (n 201, mk 67)
- FRONT_NEWLEVEL table tennis: placements 335, fills 202; mo60 -2.52 [-3.38, -1.69] (n 202, mk 25); settled +0.02 [-3.47, +3.72] (n 202, mk 25)
- FRONT_NEWLEVEL tennis: placements 1665, fills 934; mo60 -1.97 [-2.42, -1.60] (n 934, mk 25); settled -2.99 [-6.28, +0.35] (n 742, mk 16)
- BACK_JOIN TT props: placements 1570, fills 823; mo60 -1.72 [-2.34, -1.15] (n 820, mk 109); settled -1.87 [-5.84, +2.00] (n 821, mk 108)
- BACK_JOIN table tennis: placements 632, fills 354; mo60 -3.06 [-4.05, -1.95] (n 354, mk 28); settled -3.06 [-8.26, +1.49] (n 354, mk 28)
- BACK_JOIN tennis: placements 5206, fills 2692; mo60 -1.95 [-2.50, -1.44] (n 2691, mk 25); settled -3.14 [-5.66, -0.87] (n 2092, mk 16)
- CONTROL TT props: placements 2035, fills 1309; mo60 -2.29 [-3.27, -1.41] (n 1309, mk 59); settled -9.50 [-16.49, -3.62] (n 1309, mk 59)
- CONTROL table tennis: placements 1675, fills 1009; mo60 -4.01 [-6.00, -2.26] (n 1009, mk 27); settled -1.02 [-9.14, +6.95] (n 1009, mk 27)
- CONTROL tennis: placements 11432, fills 7076; mo60 -2.23 [-3.26, -1.29] (n 7076, mk 25); settled -2.63 [-6.87, +0.94] (n 5800, mk 16)
