# Front-of-queue go/no-go harness: BTC15m LADDER tape (end-to-end test, not a sports verdict)

HYPOTHETICAL 1-share orders against recorded public books and prints. Markouts are not P&L. Nothing here is realized.

Settings: hold 300 s, cancels ahead prorata, price band 0.05-0.95, families all, control reps 5. Half split at t0 = 1796447281.

**Verdict (FRONT_IMPROVE; GO iff mo60 >= 0 and 90% CI lower > -0.5c in both halves): NO-GO** (H1: mo60 -0.28 [-0.44, -0.12]; H2: mo60 -0.46 [-0.67, -0.27])

FRONT_IMPROVE - CONTROL mo60: -0.16 c

| policy | placements | P(fill) | SURVIVED share | mo60 c [90% CI] | settled c [90% CI] | H1 mo60 | H2 mo60 |
|---|---|---|---|---|---|---|---|
| FRONT_IMPROVE | 3814 | 0.890 | 0.22 | -0.37 [-0.50, -0.24] (n 3395, mk 123) | -0.41 [-0.85, +0.03] (n 3395, mk 123) | -0.28 [-0.44, -0.12] (n 1704, mk 61) | -0.46 [-0.67, -0.27] (n 1691, mk 63) |
| FRONT_NEWLEVEL | 4223 | 0.726 | 0.25 | +0.07 [-0.14, +0.26] (n 3065, mk 123) | -0.20 [-0.94, +0.48] (n 3065, mk 123) | +0.04 [-0.23, +0.36] (n 1520, mk 61) | +0.09 [-0.19, +0.40] (n 1545, mk 63) |
| BACK_JOIN | 4570 | 0.687 | 0.23 | -0.58 [-0.79, -0.38] (n 3138, mk 123) | -0.89 [-1.81, +0.06] (n 3138, mk 123) | -0.60 [-0.90, -0.31] (n 1563, mk 61) | -0.56 [-0.83, -0.28] (n 1575, mk 63) |
| CONTROL | 17737 | 0.699 | 0.27 | -0.22 [-0.41, -0.00] (n 12402, mk 123) | -0.29 [-0.97, +0.38] (n 12402, mk 123) | -0.19 [-0.47, +0.09] (n 6290, mk 61) | -0.25 [-0.54, +0.07] (n 6112, mk 63) |

By fill class (mo60 / settled):

- FRONT_IMPROVE SURVIVED: fills 754; mo60 +0.11 [-0.47, +0.76] (n 754, mk 123); settled +0.84 [-1.32, +3.05] (n 754, mk 123)
- FRONT_IMPROVE EMPTIED: fills 2641; mo60 -0.51 [-0.75, -0.26] (n 2641, mk 123); settled -0.76 [-1.71, +0.18] (n 2641, mk 123)
- FRONT_NEWLEVEL SURVIVED: fills 760; mo60 +0.21 [-0.32, +0.75] (n 760, mk 123); settled +1.77 [-0.73, +4.24] (n 760, mk 123)
- FRONT_NEWLEVEL EMPTIED: fills 2305; mo60 +0.02 [-0.29, +0.31] (n 2305, mk 123); settled -0.85 [-2.09, +0.39] (n 2305, mk 123)
- BACK_JOIN SURVIVED: fills 730; mo60 +0.30 [-0.28, +0.78] (n 730, mk 123); settled -2.89 [-5.15, -0.89] (n 730, mk 123)
- BACK_JOIN EMPTIED: fills 2408; mo60 -0.85 [-1.13, -0.54] (n 2408, mk 123); settled -0.28 [-1.49, +1.01] (n 2408, mk 123)
- CONTROL SURVIVED: fills 3348; mo60 +0.77 [+0.34, +1.18] (n 3348, mk 123); settled +1.11 [-0.50, +2.69] (n 3348, mk 123)
- CONTROL EMPTIED: fills 9054; mo60 -0.58 [-0.85, -0.30] (n 9054, mk 123); settled -0.80 [-1.74, +0.16] (n 9054, mk 123)

By family (mo60 / settled):

- FRONT_IMPROVE BTC15m: placements 3814, fills 3395; mo60 -0.37 [-0.50, -0.24] (n 3395, mk 123); settled -0.41 [-0.85, +0.03] (n 3395, mk 123)
- FRONT_NEWLEVEL BTC15m: placements 4223, fills 3065; mo60 +0.07 [-0.14, +0.26] (n 3065, mk 123); settled -0.20 [-0.94, +0.48] (n 3065, mk 123)
- BACK_JOIN BTC15m: placements 4570, fills 3138; mo60 -0.58 [-0.79, -0.38] (n 3138, mk 123); settled -0.89 [-1.81, +0.06] (n 3138, mk 123)
- CONTROL BTC15m: placements 17737, fills 12402; mo60 -0.22 [-0.41, -0.00] (n 12402, mk 123); settled -0.29 [-0.97, +0.38] (n 12402, mk 123)
