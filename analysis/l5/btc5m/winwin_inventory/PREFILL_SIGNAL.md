# Does the market just before a fill tell a fluctuation from a sustained move? (DESCRIPTIVE / SIMULATED; one night; no live parity; analysis only)

Recorded book and public tape of 91 windows; no controller. Events, features, outcomes, the survival criterion and the model were fixed in the docstring of `prefill_signal.py` before any result was produced; nothing was added or dropped afterwards. **BTC spot is not in the recording**, so no spot feature could be tested. The tape has no aggressor flag; it is inferred from the prevailing quote. Pinned by `tests/test_l5_btc5m_ww_inventory_prefill.py`. **Nothing here is a fill or realized P&L.**

## Falling-side fills (D = 5-30c under the opening bid)

621 events (H1 289, H2 332). Completed at <= 0.96 within 10 s 54%, within 30 s 67%, ever 79%; side wins 31%; lost in full 7%. EV per share under the 0.96 completion rule: -2.48 (0.84) cents.

#### Univariate separation: outcome rates by tercile of each feature (low / middle / high)

| feature | tercile cuts | completed ever [95%]: low / middle / high | z high-low, all | z in H1 | z in H2 | survives (|z| >= 2, same sign, both halves) | completed within 30 s: low / mid / high (z) | lost in full: low / mid / high (z) | side wins: low / mid / high (z) | EV per share: low / mid / high |
|---|---|---|---|---|---|---|---|---|---|---|
| bid size now / 5 s earlier | 0.47 / 1.90 | 80% [74-85] / 82% [76-86] / 76% [70-82] | -1.0 | -1.2 | -0.3 | no | 66% / 71% / 64% (-0.5) | 7% / 6% / 8% (+0.6) | 32% / 33% / 29% (-0.8) | -2.2 / -2.1 / -3.1 |
| bid size 1 s before the fill | 166.38 / 412.64 | 78% [72-83] / 80% [74-85] / 80% [74-85] | +0.3 | +0.0 | +0.6 | no | 63% / 71% / 67% (+0.8) | 7% / 6% / 8% (+0.4) | 28% / 35% / 31% (+0.6) | -2.5 / -2.9 / -2.0 |
| largest print / volume, last second | 0.29 / 0.42 | 76% [70-81] / 80% [74-85] / 83% [77-87] | +1.7 | +1.2 | +1.3 | no | 64% / 71% / 67% (+0.6) | 8% / 8% / 5% (-1.2) | 23% / 35% / 36% (+3.0) | -3.2 / -2.1 / -2.2 |
| fall depth D (c) | 10.00 / 15.00 | 84% [79-88] / 83% [76-89] / 70% [64-76] | -3.5 | -3.0 | -2.0 | YES | 69% / 70% / 63% (-1.4) | 5% / 8% / 9% (+1.6) | 39% / 29% / 22% (-3.9) | -1.9 / -1.7 / -3.8 |
| |mid - 50| at the fill (c) | 8.50 / 21.50 | 84% [79-89] / 85% [80-90] / 67% [60-74] | -4.0 | -1.6 | -4.0 | no | 72% / 71% / 58% (-2.9) | 6% / 5% / 10% (+1.4) | 43% / 35% / 14% (-6.4) | -3.6 / -1.6 / -2.1 |
| mid change, prior 1 s (c) | -3.00 / -0.50 | 75% [69-81] / 81% [75-86] / 82% [76-87] | +1.7 | +0.4 | +1.9 | no | 66% / 67% / 69% (+0.5) | 7% / 7% / 7% (+0.1) | 26% / 35% / 32% (+1.4) | -4.2 / -1.8 / -1.4 |
| mid change, prior 10 s (c) | -11.00 / -6.00 | 74% [68-80] / 84% [79-89] / 80% [74-85] | +1.3 | -0.8 | +2.6 | no | 63% / 72% / 66% (+0.7) | 9% / 5% / 6% (-1.1) | 20% / 37% / 37% (+3.7) | -4.3 / -0.9 / -2.1 |
| mid change, prior 3 s (c) | -5.50 / -2.00 | 77% [71-82] / 82% [76-86] / 80% [74-85] | +0.9 | -1.3 | +2.6 | no | 69% / 65% / 67% (-0.4) | 7% / 5% / 9% (+0.8) | 25% / 31% / 38% (+2.9) | -4.2 / -1.5 / -1.5 |
| mid change, prior 30 s (c) | -19.00 / -9.50 | 74% [67-80] / 76% [69-82] / 78% [71-84] | +0.8 | -0.9 | +1.9 | no | 67% / 64% / 62% (-1.0) | 8% / 9% / 9% (+0.6) | 19% / 27% / 35% (+3.2) | -3.7 / -3.5 / -3.1 |
| mid change, prior 5 s (c) | -8.00 / -3.50 | 82% [76-87] / 73% [66-78] / 84% [78-88] | +0.4 | -1.0 | +1.6 | no | 72% / 59% / 71% (-0.3) | 6% / 8% / 7% (+0.5) | 26% / 34% / 34% (+1.8) | -2.0 / -4.7 / -0.7 |
| consecutive 1 s mid declines before the fill | 1.00 / 2.00 | 79% [74-83] / 78% [70-84] / 83% [75-88] | +1.0 | +1.8 | -0.4 | no | 67% / 62% / 74% (+1.5) | 7% / 10% / 5% (-0.7) | 31% / 35% / 29% (-0.3) | -2.6 / -3.5 / -1.3 |
| sell minus buy share of volume, prior 1 s | 0.42 / 0.98 | 82% [76-86] / 76% [70-82] / 80% [74-85] | -0.4 | -0.6 | +0.2 | no | 67% / 65% / 70% (+0.7) | 6% / 10% / 5% (-0.4) | 37% / 28% / 29% (-1.9) | -2.1 / -3.4 / -1.9 |
| sell minus buy share of volume, prior 10 s | 0.00 / 0.36 | 79% [73-84] / 78% [72-83] / 81% [75-86] | +0.4 | +0.4 | +0.2 | no | 68% / 65% / 68% (-0.1) | 8% / 7% / 6% (-0.7) | 28% / 30% / 36% (+1.8) | -3.2 / -3.1 / -1.2 |
| sell minus buy share of volume, prior 3 s | 0.13 / 0.64 | 80% [74-85] / 78% [72-83] / 80% [74-85] | +0.1 | -0.5 | +0.6 | no | 66% / 66% / 69% (+0.6) | 8% / 8% / 5% (-1.0) | 28% / 33% / 32% (+0.8) | -2.9 / -2.5 / -2.1 |
| sell minus buy share of volume, prior 30 s | -0.03 / 0.18 | 83% [77-87] / 81% [75-86] / 74% [68-80] | -2.1 | -0.9 | -2.4 | no | 71% / 66% / 65% (-1.2) | 9% / 4% / 9% (+0.0) | 32% / 31% / 31% (-0.4) | -1.9 / -2.7 / -2.8 |
| sell minus buy share of volume, prior 5 s | 0.03 / 0.48 | 79% [73-84] / 82% [76-87] / 77% [71-82] | -0.4 | -0.4 | -0.1 | no | 68% / 66% / 68% (+0.0) | 9% / 5% / 7% (-0.9) | 33% / 29% / 32% (-0.2) | -3.0 / -1.8 / -2.6 |
| spread at the fill (c) | 1.00 / 1.00 | 80% [77-84] / n/a / 76% [69-82] | -1.0 | -0.2 | -1.4 | no | 67% / n/a / 68% (+0.3) | 7% / n/a / 6% (-0.5) | 33% / n/a / 26% (-1.5) | -2.2 / n/a / -3.5 |
| seconds left at the fill | 202.39 / 258.61 | 72% [66-78] / 78% [72-83] / 88% [83-92] | +4.0 | +2.4 | +3.6 | YES | 68% / 61% / 72% (+0.8) | 12% / 5% / 4% (-2.7) | 20% / 32% / 42% (+5.0) | -3.2 / -3.4 / -0.8 |
| traded volume, prior 1 s | 239.44 / 577.02 | 79% [73-84] / 83% [77-87] / 76% [70-82] | -0.8 | -0.1 | -1.2 | no | 67% / 68% / 67% (+0.0) | 7% / 8% / 7% (+0.0) | 33% / 35% / 26% (-1.4) | -3.8 / -1.3 / -2.3 |
| traded volume, prior 10 s | 3445.27 / 5358.90 | 78% [72-83] / 82% [76-87] / 78% [72-83] | +0.1 | +0.6 | -0.7 | no | 61% / 73% / 67% (+1.5) | 8% / 5% / 8% (+0.0) | 31% / 34% / 29% (-0.4) | -4.1 / -1.6 / -1.8 |
| traded volume, prior 3 s | 876.66 / 1610.32 | 79% [73-84] / 78% [72-83] / 81% [75-85] | +0.3 | +1.9 | -1.8 | no | 65% / 65% / 71% (+1.3) | 6% / 8% / 8% (+0.8) | 34% / 33% / 27% (-1.5) | -3.8 / -2.6 / -1.0 |
| traded volume, prior 30 s | 10107.58 / 13840.64 | 80% [74-85] / 77% [71-82] / 81% [75-86] | +0.3 | -0.7 | +0.9 | no | 65% / 67% / 69% (+0.8) | 6% / 7% / 9% (+1.2) | 34% / 29% / 30% (-0.9) | -3.1 / -3.0 / -1.4 |
| traded volume, prior 5 s | 1517.49 / 2812.74 | 76% [70-82] / 83% [77-88] / 79% [73-84] | +0.5 | +1.9 | -1.3 | no | 62% / 70% / 70% (+1.9) | 9% / 5% / 7% (-0.5) | 31% / 36% / 27% (-0.8) | -5.1 / -1.0 / -1.3 |

Multiple comparisons: 23 features tested on the primary outcome. 4 have |z| >= 2 on all events (about 1.0 expected by chance alone if the features were independent; they are not, the horizons overlap). 2 survive in both halves. A Bonferroni threshold for 23 tests is |z| >= 3.1.

#### Pre-registered logistic model for completion at <= 0.96, fitted on H1 (289 events), scored on H2 (332 events)

AUC in sample (H1) 0.675; **AUC out of sample (H2) 0.619** (0.5 = no information). H2 base rate 82%.

Standardised coefficients (H1): bid_size +0.05, depth_d -0.40, dist50 -0.32, dmid_30 -0.37, dmid_5 -0.14, imb_10 +0.18, spread -0.10, t_rem +0.22, vol_10 +0.05.

| H2 group by predicted completion | events (participation) | mean predicted | completed (observed) | lost in full | **EV per share (se)** |
|---|---|---|---|---|---|
| top tercile (take only these) | 112 (34%) | 88% | 88% [80-92] | 5% | **-0.72 (1.45)** |
| middle tercile | 110 (33%) | 79% | 84% [76-89] | 5% | **-1.51 (1.59)** |
| bottom tercile (skip these) | 110 (33%) | 60% | 75% [66-82] | 7% | **-1.96 (1.23)** |
| all H2 events | 332 (100%) | - | 82% [77-86] | 6% | **-1.39 (0.98)** |

## Opening-price fills (D = 0; census proxy for an opening first leg)

175 events (H1 85, H2 90). Completed at <= 0.96 within 10 s 44%, within 30 s 65%, ever 83%; side wins 48%; lost in full 2%. EV per share under the 0.96 completion rule: -4.10 (1.34) cents.

#### Univariate separation: outcome rates by tercile of each feature (low / middle / high)

| feature | tercile cuts | completed ever [95%]: low / middle / high | z high-low, all | z in H1 | z in H2 | survives (|z| >= 2, same sign, both halves) | completed within 30 s: low / mid / high (z) | lost in full: low / mid / high (z) | side wins: low / mid / high (z) | EV per share: low / mid / high |
|---|---|---|---|---|---|---|---|---|---|---|
| bid size now / 5 s earlier | 0.55 / 1.40 | 83% [72-91] / 81% [69-89] / 84% [73-92] | +0.2 | +0.4 | -0.9 | no | 59% / 66% / 69% (+1.1) | 0% / 0% / 7% (+2.1) | 53% / 45% / 47% (-0.6) | -3.7 / -5.2 / -3.4 |
| bid size 1 s before the fill | 223.00 / 511.00 | 86% [75-93] / 83% [71-90] / 79% [67-88] | -1.0 | -0.6 | -1.4 | no | 64% / 67% / 62% (-0.3) | 0% / 2% / 5% (+1.8) | 47% / 50% / 47% (-0.1) | -2.3 / -4.7 / -5.3 |
| largest print / volume, last second | 0.31 / 0.45 | 81% [70-89] / 81% [69-89] / 86% [75-93] | +0.7 | +2.1 | -1.7 | no | 61% / 66% / 67% (+0.7) | 2% / 3% / 2% (+0.0) | 47% / 48% / 48% (+0.1) | -5.5 / -4.3 / -2.4 |
| |mid - 50| at the fill (c) | 7.50 / 17.50 | 84% [72-91] / 81% [69-89] / 84% [72-91] | +0.0 | +0.4 | -0.3 | no | 59% / 67% / 68% (+1.0) | 2% / 2% / 4% (+0.7) | 46% / 50% / 48% (+0.3) | -4.6 / -6.3 / -1.2 |
| mid change, prior 1 s (c) | -1.00 / 0.50 | 82% [71-90] / 75% [63-84] / 92% [82-97] | +1.6 | +1.5 | +0.8 | no | 66% / 52% / 77% (+1.3) | 2% / 2% / 4% (+0.7) | 55% / 32% / 58% (+0.4) | -4.5 / -7.6 / +0.3 |
| mid change, prior 10 s (c) | -5.50 / 3.00 | 73% [60-83] / 88% [77-94] / 88% [77-94] | +2.0 | +1.9 | +0.8 | no | 59% / 66% / 68% (+1.0) | 5% / 2% / 0% (-1.7) | 36% / 51% / 58% (+2.4) | -7.3 / -2.3 / -2.6 |
| mid change, prior 3 s (c) | -1.50 / 1.00 | 80% [69-88] / 80% [68-88] / 89% [78-95] | +1.3 | +1.8 | -0.2 | no | 70% / 52% / 72% (+0.2) | 2% / 3% / 2% (+0.1) | 36% / 50% / 59% (+2.5) | -4.9 / -4.8 / -2.4 |
| mid change, prior 30 s (c) | -8.00 / -3.00 | 67% [30-90] / 80% [38-96] / 100% [57-100] | +1.4 | +0.6 | +1.5 | no | 67% / 80% / 80% (+0.5) | 0% / 0% / 0% (+0.0) | 0% / 0% / 60% (+2.2) | -13.2 / +0.2 / +4.0 |
| mid change, prior 5 s (c) | -3.00 / 2.00 | 77% [65-86] / 87% [77-93] / 84% [72-92] | +1.0 | +1.2 | +0.0 | no | 64% / 62% / 69% (+0.5) | 5% / 0% / 2% (-0.8) | 39% / 48% / 59% (+2.1) | -5.7 / -1.7 / -5.1 |
| consecutive 1 s mid declines before the fill | 0.00 / 1.00 | 86% [77-91] / 83% [70-91] / 72% [54-85] | -1.7 | -0.5 | -1.9 | no | 66% / 65% / 59% (-0.8) | 3% / 2% / 0% (-1.0) | 48% / 62% / 24% (-2.3) | -2.6 / -5.2 / -7.2 |
| sell minus buy share of volume, prior 1 s | -0.23 / 0.73 | 90% [80-95] / 79% [67-88] / 79% [67-88] | -1.6 | -0.6 | -1.6 | no | 73% / 62% / 59% (-1.6) | 2% / 2% / 3% (+0.6) | 49% / 43% / 52% (+0.3) | -1.6 / -4.6 / -6.2 |
| sell minus buy share of volume, prior 10 s | -0.17 / 0.17 | 83% [72-91] / 95% [86-98] / 71% [58-81] | -1.6 | -1.0 | -1.3 | no | 71% / 66% / 57% (-1.6) | 2% / 2% / 3% (+0.6) | 46% / 55% / 43% (-0.3) | -4.5 / +0.7 / -8.5 |
| sell minus buy share of volume, prior 3 s | -0.31 / 0.34 | 85% [73-92] / 83% [71-90] / 81% [69-89] | -0.5 | +0.1 | -0.9 | no | 64% / 66% / 64% (-0.1) | 3% / 0% / 3% (+0.0) | 44% / 53% / 47% (+0.3) | -3.5 / -4.7 / -4.1 |
| sell minus buy share of volume, prior 30 s | -0.15 / 0.08 | 83% [72-91] / 83% [71-90] / 83% [71-90] | -0.0 | -0.3 | -0.1 | no | 71% / 64% / 59% (-1.4) | 3% / 3% / 0% (-1.4) | 51% / 50% / 43% (-0.8) | -5.4 / -4.0 / -2.9 |
| sell minus buy share of volume, prior 5 s | -0.20 / 0.23 | 86% [75-93] / 84% [73-92] / 78% [65-86] | -1.2 | -0.5 | -1.5 | no | 63% / 67% / 64% (+0.1) | 2% / 2% / 3% (+0.6) | 53% / 45% / 47% (-0.6) | -3.3 / -3.2 / -5.7 |
| spread at the fill (c) | 1.00 / 1.00 | 83% [76-88] / n/a / 83% [65-92] | -0.0 | +1.0 | -1.3 | no | 66% / n/a / 59% (-0.7) | 3% / n/a / 0% (-0.9) | 47% / n/a / 55% (+0.8) | -4.4 / n/a / -2.8 |
| seconds left at the fill | 278.48 / 279.72 | 83% [72-91] / 78% [65-86] / 88% [77-94] | +0.7 | -0.3 | +1.7 | no | 63% / 64% / 67% (+0.5) | 2% / 3% / 2% (+0.0) | 44% / 41% / 59% (+1.6) | -3.5 / -6.8 / -1.9 |
| traded volume, prior 1 s | 209.59 / 456.61 | 81% [70-89] / 91% [81-96] / 76% [63-85] | -0.7 | -0.6 | -0.5 | no | 64% / 69% / 60% (-0.5) | 0% / 3% / 3% (+1.4) | 41% / 59% / 45% (+0.5) | -4.5 / +0.1 / -7.8 |
| traded volume, prior 10 s | 4023.91 / 5513.32 | 81% [70-89] / 79% [67-88] / 88% [77-94] | +1.0 | -0.2 | +1.5 | no | 63% / 69% / 62% (-0.1) | 2% / 5% / 0% (-1.0) | 46% / 43% / 55% (+1.0) | -5.5 / -5.3 / -1.5 |
| traded volume, prior 3 s | 930.34 / 1551.69 | 76% [64-85] / 91% [81-96] / 81% [69-89] | +0.6 | +0.1 | +0.6 | no | 61% / 71% / 62% (+0.1) | 2% / 5% / 0% (-1.0) | 41% / 59% / 45% (+0.5) | -6.9 / -0.4 / -5.0 |
| traded volume, prior 30 s | 7534.56 / 10396.84 | 81% [70-89] / 81% [69-89] / 86% [75-93] | +0.7 | -0.6 | +2.0 | no | 66% / 64% / 64% (-0.3) | 3% / 2% / 2% (-0.6) | 53% / 36% / 55% (+0.3) | -5.6 / -3.9 / -2.8 |
| traded volume, prior 5 s | 1734.10 / 2753.87 | 78% [66-87] / 83% [71-90] / 88% [77-94] | +1.4 | +0.6 | +1.3 | no | 56% / 72% / 66% (+1.1) | 3% / 3% / 0% (-1.4) | 41% / 48% / 55% (+1.6) | -7.1 / -3.3 / -1.9 |

Multiple comparisons: 22 features tested on the primary outcome. 1 have |z| >= 2 on all events (about 1.0 expected by chance alone if the features were independent; they are not, the horizons overlap). 0 survive in both halves. A Bonferroni threshold for 22 tests is |z| >= 3.1.

#### Pre-registered logistic model for completion at <= 0.96, fitted on H1 (85 events), scored on H2 (90 events)

AUC in sample (H1) 0.723; **AUC out of sample (H2) 0.501** (0.5 = no information). H2 base rate 88%.

Standardised coefficients (H1): bid_size -0.11, dist50 +0.05, dmid_30 +0.85, dmid_5 +0.48, imb_10 -0.14, spread +0.87, t_rem -0.23, vol_10 -0.24.

| H2 group by predicted completion | events (participation) | mean predicted | completed (observed) | lost in full | **EV per share (se)** |
|---|---|---|---|---|---|
| top tercile (take only these) | 30 (33%) | 90% | 87% [70-95] | 0% | **-1.70 (3.03)** |
| middle tercile | 30 (33%) | 78% | 87% [70-95] | 0% | **-2.00 (2.74)** |
| bottom tercile (skip these) | 30 (33%) | 63% | 90% [74-97] | 3% | **-0.07 (2.26)** |
| all H2 events | 90 (100%) | - | 88% [79-93] | 1% | **-1.26 (1.53)** |

## Reading (DESCRIPTIVE / SIMULATED; one night; no live parity)

**No usable pre-fill signal on this night.** None of the market-behaviour features measured just before a fill (how far and how fast the mid moved over 1-30 s, consecutive down-ticks, traded volume, sell/buy imbalance, bid size and its depletion, spread, print concentration) separates fills that complete from fills that do not in both halves of the night, for falling-side fills or for opening-price fills.

**What does separate, for falling-side fills, is state, not behaviour:** how deep the fall is (completed 84% / 83% / 70% from shallow to deep; z -3.5, -3.0 in H1, -2.0 in H2) and how much time is left (72% / 78% / 88% from least to most; z +4.0, +2.4, +3.6). Both were already in the reversal census. Distance from 50c is strong overall (z -4.0) but fails in H1 (-1.6). Of 23 features, 4 reach |z| >= 2 overall where about 1 is expected by chance; 2 survive in both halves, and they are these two.

**The pre-registered model has weak out-of-sample information and does not turn the EV positive.** Falling-side fills: AUC 0.675 in sample, 0.619 out of sample. Taking only the top third by predicted completion keeps 34% of the fills and gives -0.72 (1.45) cents a share against -1.39 (0.98) for all and -1.96 (1.23) for the bottom third. The top-minus-bottom gap, about 1.2c, is smaller than its standard error (about 1.9c), and the top third is still negative. Its largest coefficients are fall depth, the 30 s mid change, distance from 50c and time left: state again. Opening-price fills: AUC 0.723 in sample, 0.501 out of sample, i.e. nothing; the bottom third did better than the top.

**"Side wins" moves strongly with several features (distance from 50c z -6.4, time left +5.0, 10 s mid change +3.7), but that is the price:** a side bought cheaper wins less often, and the EV column already nets that out. It is not a signal.

**One post hoc observation, not a finding:** the fills that arrive on the sharpest drop (the lowest third of mid change over the prior 1, 3 and 10 s) have the worst EV per share in the table (-4.2 to -4.3 against -0.9 to -2.1 for the other two thirds). EV by tercile was not the pre-registered test, there is no interval on it, and the 5 s horizon does not show it (-2.0 / -4.7 / -0.7). It is the one thing here worth checking on C104 fills.

**What a signal of this size would change.** If the out-of-sample ranking were real, skipping the bottom third would improve EV by about 0.3c a share on the fills kept (from -1.39 to about -1.1) at a cost of a third of the participation, and would still be negative. To distinguish a 1.2c top-versus-bottom gap from zero at 2 se needs roughly ten times the H2 sample: about 2,000-2,500 falling-side fills.

**BTC spot** was not recorded and could not be tested; it is the obvious missing input for telling a fluctuation from a sustained move.

**C104 telemetry that would test this (existing fields; no change proposed).**
- `leg_fill_log` (switch `L5_BTC5M_MH_LEG_FILL_LOG=ON`) already records, per first-filled leg: `kind`, `side`, `price`, `placed_t_s`, `first_fill_seen_t_s`, `placed_to_fill_s`, `both_sides_same_step`, `other_ask_at_fill`, `other_ask_1s`, `other_ask_5s`. It gives the post-fill path of the other side (completion reachability at 1 s and 5 s) and the time left. It covers `MH_OPEN` / `MH_INIT` legs only, not the planner's `MH_WW_ADD` fills, and has no pre-fill field.
- For `MH_WW_ADD` fills: the order rows (`mh_kind`, `price`, `mh_placed_t`, `mh_first_fill_t`) give fill price, time left and fall depth against the core cost. The planner trace (`ww_inventory` candidates: `best_bid`, `ladder_key`, `price`, `binding_price`) gives the quote at each step before the fill.
- The pre-fill features themselves (mid change over the prior 1-10 s, volume, imbalance) are not in the executor's telemetry. They can be computed offline by joining the C104 fill times to the recorder's book and tape for the same windows, with the script here unchanged. That is a join of existing recordings, not new infrastructure.
- The settled split (`mh_settled_split`: matched and residual P&L, created-then-matched against still-unmatched) gives the outcome labels.
