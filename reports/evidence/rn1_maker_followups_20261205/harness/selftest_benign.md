# Front-of-queue go/no-go harness: synthetic benign

HYPOTHETICAL 1-share orders against recorded public books and prints. Markouts are not P&L. Nothing here is realized.

Settings: hold 300 s, cancels ahead prorata, price band 0.05-0.95, families all, control reps 5. Half split at t0 = 1000851.

**Verdict (FRONT_IMPROVE; GO iff mo60 >= 0 and 90% CI lower > -0.5c in both halves): GO**

FRONT_IMPROVE - CONTROL mo60: -0.81 c

| policy | placements | P(fill) | SURVIVED share | mo60 c [90% CI] | settled c [90% CI] | H1 mo60 | H2 mo60 |
|---|---|---|---|---|---|---|---|
| FRONT_IMPROVE | 2400 | 0.992 | 0.11 | +0.96 [+0.94, +0.98] (n 2380, mk 24) | +0.91 [+0.77, +1.04] (n 2380, mk 24) | +0.96 [+0.93, +0.99] (n 1184, mk 24) | +0.95 [+0.93, +0.98] (n 1196, mk 24) |
| FRONT_NEWLEVEL | 921 | 0.901 | 0.78 | +1.80 [+1.72, +1.88] (n 830, mk 24) | +3.42 [+2.05, +4.79] (n 830, mk 24) | +1.76 [+1.67, +1.85] (n 402, mk 24) | +1.85 [+1.72, +1.98] (n 428, mk 24) |
| BACK_JOIN | 2400 | 0.901 | 0.79 | +1.75 [+1.71, +1.80] (n 2163, mk 24) | +1.49 [+0.85, +2.08] (n 2163, mk 24) | +1.77 [+1.71, +1.82] (n 1079, mk 24) | +1.74 [+1.69, +1.79] (n 1084, mk 24) |
| CONTROL | 12000 | 0.905 | 0.79 | +1.77 [+1.74, +1.80] (n 10857, mk 24) | +1.62 [+1.10, +2.16] (n 10857, mk 24) | +1.80 [+1.76, +1.84] (n 5478, mk 24) | +1.74 [+1.68, +1.80] (n 5379, mk 24) |

By fill class (mo60 / settled):

- FRONT_IMPROVE SURVIVED: fills 266; mo60 +2.11 [+1.94, +2.27] (n 266, mk 24); settled +2.36 [-3.27, +7.70] (n 266, mk 24)
- FRONT_IMPROVE EMPTIED: fills 2114; mo60 +0.81 [+0.78, +0.86] (n 2114, mk 24); settled +0.73 [+0.06, +1.45] (n 2114, mk 24)
- FRONT_NEWLEVEL SURVIVED: fills 645; mo60 +1.95 [+1.85, +2.07] (n 645, mk 24); settled +4.29 [+2.30, +6.30] (n 645, mk 24)
- FRONT_NEWLEVEL EMPTIED: fills 185; mo60 +1.29 [+1.11, +1.46] (n 185, mk 24); settled +0.38 [-4.57, +5.13] (n 185, mk 24)
- BACK_JOIN SURVIVED: fills 1710; mo60 +1.96 [+1.92, +2.01] (n 1710, mk 24); settled +3.07 [+2.18, +4.05] (n 1710, mk 24)
- BACK_JOIN EMPTIED: fills 453; mo60 +0.95 [+0.81, +1.08] (n 453, mk 24); settled -4.49 [-8.16, -1.05] (n 453, mk 24)
- CONTROL SURVIVED: fills 8598; mo60 +1.98 [+1.96, +2.00] (n 8598, mk 24); settled +2.77 [+1.89, +3.72] (n 8598, mk 24)
- CONTROL EMPTIED: fills 2259; mo60 +0.98 [+0.87, +1.10] (n 2259, mk 24); settled -2.78 [-5.41, +0.07] (n 2259, mk 24)

By family (mo60 / settled):

- FRONT_IMPROVE synth: placements 2400, fills 2380; mo60 +0.96 [+0.94, +0.98] (n 2380, mk 24); settled +0.91 [+0.77, +1.04] (n 2380, mk 24)
- FRONT_NEWLEVEL synth: placements 921, fills 830; mo60 +1.80 [+1.72, +1.88] (n 830, mk 24); settled +3.42 [+2.05, +4.79] (n 830, mk 24)
- BACK_JOIN synth: placements 2400, fills 2163; mo60 +1.75 [+1.71, +1.80] (n 2163, mk 24); settled +1.49 [+0.85, +2.08] (n 2163, mk 24)
- CONTROL synth: placements 12000, fills 10857; mo60 +1.77 [+1.74, +1.80] (n 10857, mk 24); settled +1.62 [+1.10, +2.16] (n 10857, mk 24)
