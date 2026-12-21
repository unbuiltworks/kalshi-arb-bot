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

**Corrected 2026-12-21 (issue #251 7921528666).** The first version retried 5 s after an unfilled 20 s bid, so a later
trade could influence an earlier submission. Now the next decision comes after the bid expires. The earlier
outputs are kept as `*_lookahead_SUPERSEDED.json`.

| cap | cheap | variant | attempts | adds filled | completed | margin | pairs | unmatched | net / 239 windows |
|---|---|---|---|---|---|---|---|---|---|
| 0.96 | 0.40 | STRICT | 943 | 822 | 82% | 4.1c | +3.36 | -5.37 | -2.01 |
| 0.96 | 0.40 | LOOSE | 1220 | 1156 | 88% | 4.1c | +5.00 | -5.20 | -0.21 |
| 0.96 | 0.25 | STRICT | 612 | 550 | 78% | 4.1c | +2.09 | -2.90 | -0.81 |
| 0.96 | 0.25 | LOOSE | 788 | 749 | 85% | 4.0c | +3.08 | -2.80 | +0.27 |
| 0.92 | 0.40 | STRICT | 691 | 604 | 75% | 8.0c | +4.38 | -5.76 | -1.38 |
| 0.92 | 0.40 | LOOSE | 769 | 732 | 80% | 8.0c | +5.60 | -5.82 | -0.22 |
| 0.92 | 0.25 | STRICT | 424 | 375 | 65% | 8.0c | +2.33 | -3.18 | -0.84 |
| 0.92 | 0.25 | LOOSE | 466 | 442 | 71% | 8.0c | +3.00 | -3.10 | -0.10 |
| 0.88 | 0.40 | STRICT | 581 | 506 | 69% | 12.0c | +5.06 | -6.06 | -1.00 |
| 0.88 | 0.40 | LOOSE | 606 | 577 | 73% | 12.0c | +6.09 | -6.01 | +0.08 |
| 0.88 | 0.25 | STRICT | 353 | 315 | 57% | 12.0c | +2.56 | -3.45 | -0.89 |
| 0.88 | 0.25 | LOOSE | 369 | 349 | 61% | 12.0c | +3.07 | -3.43 | -0.37 |
| 0.84 | 0.40 | STRICT | 505 | 448 | 62% | 16.0c | +5.36 | -6.55 | -1.20 |
| 0.84 | 0.40 | LOOSE | 508 | 486 | 66% | 16.0c | +6.12 | -6.46 | -0.34 |
| 0.84 | 0.25 | STRICT | 325 | 290 | 51% | 16.0c | +2.84 | -3.41 | -0.57 |
| 0.84 | 0.25 | LOOSE | 327 | 311 | 55% | 16.0c | +3.26 | -3.40 | -0.14 |
| 0.80 | 0.40 | STRICT | 469 | 415 | 58% | 20.0c | +5.81 | -6.64 | -0.83 |
| 0.80 | 0.40 | LOOSE | 462 | 443 | 61% | 20.0c | +6.48 | -6.65 | -0.17 |
| 0.80 | 0.25 | STRICT | 303 | 271 | 45% | 20.0c | +2.95 | -3.60 | -0.65 |
| 0.80 | 0.25 | LOOSE | 302 | 288 | 49% | 20.0c | +3.38 | -3.56 | -0.17 |

- Net ranges -2.01 to +0.27 over 239 windows; 18 of 20 settings negative. Unmatched adds won at most 1 per setting.
- Largely built in: an add stays unmatched only when the price never returns to the complement.
- The stand-in never reprices the complement and has none of the controller's gates. It does not test the controller.

Sensitivity, 5 s bid lifetime (`AC_REST=5`): net -2.12 to +0.26, 18 of 20 negative.

| cap | cheap | variant | attempts | adds filled | completed | margin | pairs | unmatched | net / 239 windows |
|---|---|---|---|---|---|---|---|---|---|
| 0.96 | 0.40 | STRICT | 1156 | 824 | 83% | 4.1c | +3.33 | -5.45 | -2.12 |
| 0.96 | 0.40 | LOOSE | 1319 | 1178 | 88% | 4.0c | +5.04 | -5.26 | -0.22 |
| 0.96 | 0.25 | STRICT | 722 | 549 | 78% | 4.0c | +2.07 | -2.88 | -0.81 |
| 0.96 | 0.25 | LOOSE | 828 | 756 | 85% | 4.0c | +3.10 | -2.84 | +0.26 |
| 0.92 | 0.40 | STRICT | 841 | 605 | 75% | 8.0c | +4.37 | -5.89 | -1.51 |
| 0.92 | 0.40 | LOOSE | 821 | 738 | 80% | 8.0c | +5.65 | -5.87 | -0.22 |
| 0.92 | 0.25 | STRICT | 501 | 374 | 65% | 8.0c | +2.34 | -3.16 | -0.82 |
| 0.92 | 0.25 | LOOSE | 486 | 446 | 71% | 8.0c | +3.04 | -3.12 | -0.08 |
| 0.88 | 0.40 | STRICT | 704 | 508 | 69% | 12.0c | +5.03 | -6.29 | -1.27 |
| 0.88 | 0.40 | LOOSE | 647 | 580 | 73% | 12.0c | +6.13 | -6.03 | +0.10 |
| 0.88 | 0.25 | STRICT | 417 | 315 | 57% | 12.0c | +2.56 | -3.48 | -0.92 |
| 0.88 | 0.25 | LOOSE | 383 | 351 | 62% | 12.0c | +3.11 | -3.42 | -0.31 |
| 0.84 | 0.40 | STRICT | 610 | 446 | 62% | 16.0c | +5.30 | -6.65 | -1.35 |
| 0.84 | 0.40 | LOOSE | 540 | 486 | 66% | 16.0c | +6.12 | -6.50 | -0.38 |
| 0.84 | 0.25 | STRICT | 384 | 290 | 51% | 16.0c | +2.86 | -3.42 | -0.56 |
| 0.84 | 0.25 | LOOSE | 338 | 312 | 55% | 16.0c | +3.28 | -3.41 | -0.13 |
| 0.80 | 0.40 | STRICT | 575 | 419 | 59% | 20.0c | +5.90 | -6.74 | -0.83 |
| 0.80 | 0.40 | LOOSE | 492 | 443 | 61% | 20.0c | +6.50 | -6.63 | -0.13 |
| 0.80 | 0.25 | STRICT | 357 | 270 | 45% | 20.0c | +2.93 | -3.63 | -0.71 |
| 0.80 | 0.25 | LOOSE | 311 | 288 | 49% | 20.0c | +3.41 | -3.55 | -0.14 |

Limits: one 20-hour sample; top-of-book only for placement; no queue model (hence STRICT/LOOSE bounds);
complement never repriced; the rule has none of the controller's gates; trade side is not published.
