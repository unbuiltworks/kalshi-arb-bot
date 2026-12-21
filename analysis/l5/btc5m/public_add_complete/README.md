# Add-then-complete on recorded public data, 12 Dec 19:00Z - 13 Dec 15:00Z

OFFLINE. Public market trades and depth from the recorder's calibration export (bucket
`l5-calib-export-tmp`, `recorder-export/20261212T1900Z_20261213T1500Z/calib/`). Not our fills, not realized
profit. A simple stand-in rule, NOT the controller.

Integrity and coverage: 20 hourly files, every SHA-256 equals the export manifest (`SHA256SUMS`); manifest
lists no gaps; 72,001 consecutive index seconds, no break; 1,289,831 trades; 241 windows, 239 used (2 lack a
strike or settle row). Trade receipt minus venue time: p50 0.044 s, p99 1.31 s, max 5.7 s.

Rule: from 30 s to 200 s, when idle, bid 0.12 on the cheaper side at its best bid if that is <= the cheap
threshold; rest 20 s. If filled, bid the complement at min(its best bid, cap - add price) until 270 s. One
sequence at a time; an unmatched add ends the window. Fill = a public trade strictly through the price
(STRICT); trades only at the price are ambiguous and count only in LOOSE. Maker fee 0, no rebate or reward.

| cap | cheap | variant | adds filled | completed | margin | pairs | unmatched | net / 239 windows |
|---|---|---|---|---|---|---|---|---|
| 0.96 | 0.40 | STRICT | 854 | 83% | 4.1c | +3.52 | -5.41 | -1.89 |
| 0.96 | 0.40 | LOOSE | 1183 | 88% | 4.1c | +5.13 | -5.22 | -0.09 |
| 0.92 | 0.40 | STRICT | 620 | 76% | 8.0c | +4.53 | -5.79 | -1.26 |
| 0.88 | 0.40 | STRICT | 514 | 70% | 12.0c | +5.16 | -6.08 | -0.93 |
| 0.88 | 0.40 | LOOSE | 581 | 73% | 12.0c | +6.15 | -6.01 | +0.14 |
| 0.84 | 0.40 | STRICT | 454 | 63% | 16.0c | +5.49 | -6.50 | -1.01 |
| 0.80 | 0.40 | STRICT | 420 | 59% | 20.0c | +5.93 | -6.65 | -0.72 |
| 0.80 | 0.40 | LOOSE | 445 | 61% | 20.0c | +6.53 | -6.65 | -0.12 |
| 0.80 | 0.25 | STRICT | 272 | 46% | 20.0c | +2.98 | -3.61 | -0.64 |

(Full grid in `sweep_20261212_13.json`.)

- Every setting nets between -1.89 and +0.35 over 239 windows; 18 of 20 are negative. No cap or threshold
  turns the stand-in clearly positive.
- Unmatched adds won 0 or 1 time in every setting (of 114-173). This is largely built in: an add stays
  unmatched only when the price never returns to the complement, i.e. when its side keeps losing.
- At cap 0.80 the profile (59-61% completed, 20c margin) resembles Campaign 8 (63%, about 22c), and nets
  about -0.2c per sequence here against C8's +0.66c per sequence over 19 sequences. The two are not
  distinguishable at that sample size.
- In 19 of 20 settings more windows lose than gain (the exception is cap 0.96, cheap 0.25, LOOSE).

Limits: one 20-hour sample; top-of-book only for placement; no queue model (hence STRICT/LOOSE bounds);
complement never repriced; the rule has none of the controller's gates; trade side is not published.
