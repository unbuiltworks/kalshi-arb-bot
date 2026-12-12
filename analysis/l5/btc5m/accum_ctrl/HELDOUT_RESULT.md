# Held-out replay of the accumulation controller (MODELLED)

Provenance: lane STEP / CLOSE / SETTLE_RECON lines for 2026-12-11, exported read-only with the Railway get-logs tool (lane service). Campaign bounds come from the `campaign_loss` ids in the STEPs: btc5m-dsab24-20261211-1400z (markets 1400-1555z), btc5m-dsob24-20261211-1605z (1605-1800z), btc5m-dsob24-20261211-1830z (1830-2025z). FIT is btc5m-integ24-20261211-2110z (2110-2210z, 13 windows). Order ids are replaced by salted hashes and account blocks are dropped. The input logs are not committed.
Code: dev/l5-btc5m-accum-controller (c26284a0 plus the default-OFF flags `lot_completion` and `open_from_flat` in this commit). Fill models: conservative (own-side ask at least one tick through the bid) and neutral (ask reaches the bid). Fills are whole-order. Settlement uses the own-oracle outcome (UNVERIFIED). Fixed caps in every arm: max_exposure 2.00, side 1.00, unmatched 0.40, window loss 0.50, loss room 0.50, max_live 4, pair cap 0.96.
**Everything here is MODELLED. Nothing is a fill, settled result or realized P&L.**

## Verdict
Over 71 held-out windows the controller (c26284a0 behaviour, i.e. `lot` arm) is **worse than the logged baseline under both fill models**:
conservative -2.6748 vs -1.6710, neutral -2.7659 vs -1.4675. It roughly triples matched $ but adds about 70% more residual contracts and more than doubles residual losses. It also lost on the FIT campaign it was designed on (-0.7365 vs -0.3235 conservative). The FIT result is not a held-out improvement that failed to generalize: it never improved. There is no case for promotion. Columns: matched $ / residual $ = settled split of matched pairs vs unmatched inventory. Floor = min(qUP, qDOWN) - total cost.

### FIT - conservative fills (MODELLED), 13 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -0.3235 | +0.0869 | -0.4104 | 1.07 | 1.48 | 55 | 86 | 0 | 0.4119 | 0.1241 | -0.1469 | -0.0584 | 0.1499 | 0.5004 | 3 / 10 |
| + ACCUM_CTRL (c26284a0) | -0.7365 | +0.4366 | -1.1731 | 1.54 | 7.31 | 92 | 165 | 28 | 0.7035 | 0.1422 | -0.1888 | -0.0842 | 0.1908 | 1.1731 | 0 / 10 |

### FIT - neutral fills (MODELLED), 13 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -0.2251 | +0.0991 | -0.3242 | 1.23 | 1.32 | 57 | 86 | 0 | 0.4119 | 0.1241 | -0.1469 | -0.0561 | 0.1499 | 0.4142 | 3 / 10 |
| + ACCUM_CTRL (c26284a0) | -0.5742 | +0.7471 | -1.3213 | 2.40 | 7.69 | 105 | 177 | 28 | 0.7438 | 0.1725 | -0.1874 | -0.0843 | 0.2363 | 1.3213 | 0 / 10 |

### HO_1400Z - conservative fills (MODELLED), 23 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -0.3380 | +0.2153 | -0.5533 | 3.16 | 5.10 | 100 | 167 | 0 | 1.4042 | 0.1688 | -0.2437 | -0.0651 | 0.2212 | 1.2333 | 8 / 17 |
| + ACCUM_CTRL (c26284a0) | -0.9272 | +0.9255 | -1.8527 | 3.45 | 9.68 | 159 | 311 | 56 | 0.6775 | 0.1577 | -0.1541 | -0.0779 | 0.1973 | 1.8527 | 3 / 17 |

### HO_1400Z - neutral fills (MODELLED), 23 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -0.2380 | +0.2423 | -0.4803 | 3.51 | 4.75 | 103 | 167 | 0 | 1.4042 | 0.1728 | -0.2437 | -0.0647 | 0.2212 | 1.1603 | 8 / 18 |
| + ACCUM_CTRL (c26284a0) | -1.0339 | +1.0613 | -2.0952 | 4.10 | 13.77 | 177 | 326 | 55 | 0.7070 | 0.1797 | -0.1882 | -0.0849 | 0.1973 | 2.0952 | 1 / 18 |

### HO_1605Z - conservative fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -0.2679 | +0.5306 | -0.7985 | 5.53 | 7.70 | 99 | 159 | 0 | 1.7136 | 0.2689 | -0.4278 | -0.1120 | 0.4278 | 2.0285 | 4 / 16 |
| + ACCUM_CTRL (c26284a0) | -0.6659 | +0.7364 | -1.4023 | 3.15 | 11.08 | 154 | 297 | 55 | 1.0103 | 0.1942 | -0.2098 | -0.0967 | 0.2592 | 2.2523 | 0 / 15 |

### HO_1605Z - neutral fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -0.2769 | +0.5663 | -0.8432 | 5.53 | 8.00 | 100 | 159 | 0 | 1.7136 | 0.2689 | -0.4278 | -0.1127 | 0.4278 | 2.0732 | 4 / 16 |
| + ACCUM_CTRL (c26284a0) | -1.1342 | +0.8220 | -1.9562 | 4.13 | 16.25 | 177 | 315 | 54 | 0.7981 | 0.2205 | -0.2098 | -0.1138 | 0.2592 | 2.6662 | 1 / 16 |

### HO_1830Z - conservative fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -1.0651 | +0.1116 | -1.1767 | 2.81 | 4.94 | 127 | 200 | 0 | 1.2130 | 0.1426 | -0.2227 | -0.0780 | 0.2072 | 1.5167 | 6 / 18 |
| + ACCUM_CTRL (c26284a0) | -1.0817 | +0.7246 | -1.8063 | 4.01 | 9.76 | 197 | 361 | 64 | 0.9472 | 0.1705 | -0.1513 | -0.0814 | 0.1513 | 1.8263 | 3 / 18 |

### HO_1830Z - neutral fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -0.9526 | +0.1617 | -1.1143 | 3.05 | 4.70 | 131 | 200 | 0 | 1.2130 | 0.1426 | -0.2227 | -0.0711 | 0.2072 | 1.4543 | 6 / 20 |
| + ACCUM_CTRL (c26284a0) | -0.5978 | +1.2752 | -1.8730 | 6.01 | 10.22 | 221 | 377 | 62 | 0.7860 | 0.2045 | -0.1846 | -0.0872 | 0.1893 | 1.8930 | 1 / 20 |

### HELDOUT_ALL - conservative fills (MODELLED), 71 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -1.6710 | +0.8575 | -2.5285 | 11.50 | 17.74 | 326 | 526 | 0 | 1.7136 | 0.1938 | -0.4278 | -0.0853 | 0.4278 | 4.7785 | 18 / 51 |
| + ACCUM_CTRL (c26284a0) | -2.6748 | +2.3864 | -5.0612 | 10.61 | 30.52 | 510 | 969 | 175 | 1.0103 | 0.1744 | -0.2098 | -0.0854 | 0.2592 | 5.9312 | 6 / 50 |

### HELDOUT_ALL - neutral fills (MODELLED), 71 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline (logged placements) | -1.4675 | +0.9703 | -2.4378 | 12.09 | 17.45 | 334 | 526 | 0 | 1.7136 | 0.1951 | -0.4278 | -0.0831 | 0.4278 | 4.6878 | 18 / 54 |
| + ACCUM_CTRL (c26284a0) | -2.7659 | +3.1584 | -5.9243 | 14.24 | 40.24 | 575 | 1018 | 171 | 0.7981 | 0.2019 | -0.2098 | -0.0954 | 0.2592 | 6.6543 | 3 / 54 |

## Regression baseline drift (69 vs 43), resolved

* Full suite on e8fe8226 with a non-sparse tree (`data/` present) gives 29 failed + 14 errors = **43 ids**. This is the pre-existing baseline and it does not involve this branch.
* The 69 at e49fe1e20 / c26284a0 were measured in a **sparse worktree with `/data/` excluded** (because of disk space). The 26 extra ids (test_l5_book_replay_capacity x10, test_l5_held_side_add x6, test_l5_strand_policy_replay x6, test_l5_oos_append x3, test_l5_sequential_completion x1) all read checked-in `data/` fixtures:
  - e8fe8226 sparse: those 26 fail (20 failed, 6 errors);
  - e8fe8226 with `data/`: 26 passed.
* With `data/` present (byte-identical to e8fe8226; `git diff e8fe8226 f3326dc9 -- data/` is empty), the 69 ids on this branch's tip give 29 failed + 14 errors + 26 passed. The failing set is **identical to the e8fe8226 43**.
* Attribution: **0 regressions** from 8f073948 (capacity report), 1a40b574 (acq quality), 6590fa0c (headroom gate), 93d3d671 / 8dd3426bf (successor / chain), or this branch. All 26 are environmental: a sparse checkout without `data/`. Nothing to fix.
