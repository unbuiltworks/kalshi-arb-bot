# Accumulation controller: component ablation and residual-budget candidate (MODELLED)

**Everything here is MODELLED offline replay. Nothing is a fill, a settled result or realized P&L. Replay has never shown parity with live execution. Both fill models are assumptions.**

Code: `dev/l5-btc5m-accum-controller`, `src/l5_btc5m_accum_ctrl.py` plus the default-ON/OFF switches added in this commit. Harness: `attrib_eval.py` (reuses the `replay_eval.py` books, fill models and settlement unchanged; its base/full net reproduces `heldout_eval.py` base/lot exactly on the same input).
Fixed caps in every arm: max_exposure 2.00, side 1.00, unmatched 0.40, window loss 0.50, loss room 0.50, max_live 4, pair cap 0.96. Settlement uses the own-oracle outcome (UNVERIFIED). Matched/residual split is the average-cost split used in HELDOUT_RESULT.md.

## Inputs and a reproducibility warning

The inputs were re-exported read-only with the Railway get-logs tool in 30-minute slices (lane service, STEP and SETTLE_RECON lines), sorted by timestamp, de-duplicated, with order ids replaced by salted hashes and account blocks dropped. They are not committed.
The previous job's input files no longer exist. On the re-export the 71 "held-out" windows (1400z/1605z/1830z on 2026-12-11) give **different numbers from HELDOUT_RESULT.md**: same 526 logged orders, but the logged baseline fills more often (conservative 399 fills vs 326), so baseline net is -2.21 (was -1.67) and the full controller -2.23 (was -2.67). The cause is in the earlier export, which can no longer be inspected (most likely missing or misordered STEP lines). All tables below use the re-export, for every arm. The earlier conclusion that the controller is *much* worse than the baseline does not reproduce on it; that it is no better still does.

## Arms

| arm | ACCUM_CTRL params |
|---|---|
| base | layer OFF (logged controller placements only) |
| full | `lot_completion=1` (c26284a0 behaviour, the HELDOUT_RESULT "lot" arm) |
| null_on | layer ON with refresh, replenish and dynsize all 0 (only the cap fitting of controller orders remains) |
| +X | layer ON with only component X (refresh / replenish / dynsize / lot completion) |
| -X | full with component X removed (`-lotcompl(avg)` = completion priced on the window average) |
| full+budget0.10 | full + `resid_budget=0.10,resid_taper=0.25` (the candidate) |

Component definitions: **refresh** = cancel/requote of resting orders and repricing of controller orders; **replenishment** = every layer-originated add (heavy-side extension and light-side completion); **dynamic sizing** = score-based size multiplier; **completion pricing** = per-lot vs window-average pair-cap basis. Note that "+lotcompl" alone barely differs from null_on: without refresh or replenishment, completion pricing only changes cap trimming.

## Development set: the 71 previously inspected windows (1400z + 1605z + 1830z)

The candidate's budget (0.10) was chosen here from {0.10, 0.15, 0.20}, before the fresh holdout was run.

### Conservative fills

| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 71 | -2.2117 | +0.8801 | -3.0918 | 28.48 | 21.73 | 399 | 526 | 0 | -5.4617 | -2.8902 |
| full | 71 | -2.2269 | +2.3993 | -4.6262 | 22.16 | 29.38 | 545 | 923 | 185 | -3.3869 | -2.3222 |
| null_on | 71 | -2.8623 | +0.7252 | -3.5875 | 26.26 | 21.85 | 399 | 526 | 0 | -5.7623 | -2.6679 |
| +refresh | 71 | -2.8917 | +0.4886 | -3.3803 | 20.26 | 17.02 | 348 | 557 | 81 | -4.7717 | -2.0216 |
| +replenish | 71 | -4.7451 | +8.1119 | -12.8570 | 63.28 | 100.45 | 638 | 839 | 0 | -8.7951 | -7.2120 |
| +dynsize | 71 | -1.3634 | +0.4067 | -1.7701 | 13.96 | 10.57 | 399 | 526 | 0 | -2.7734 | -1.4165 |
| +lotcompl | 71 | -2.7239 | +0.7188 | -3.4427 | 26.04 | 21.78 | 399 | 526 | 0 | -5.7339 | -2.6514 |
| -refresh | 71 | -2.0728 | +4.1688 | -6.2416 | 31.86 | 55.03 | 653 | 866 | 0 | -4.8528 | -3.8380 |
| -replenish | 71 | -0.8825 | +0.4121 | -1.2946 | 12.98 | 8.41 | 370 | 546 | 52 | -2.1125 | -1.2800 |
| -dynsize | 71 | -3.6782 | +4.5069 | -8.1851 | 48.72 | 57.79 | 510 | 980 | 300 | -6.8582 | -4.6716 |
| -lotcompl(avg) | 71 | -2.1482 | +2.5350 | -4.6832 | 25.36 | 29.38 | 543 | 908 | 170 | -3.2582 | -2.5968 |
| full+budget0.10 | 71 | -1.3796 | +1.5242 | -2.9038 | 19.00 | 12.05 | 518 | 778 | 96 | -1.6996 | -1.5116 |
| full+budget0.15 | 71 | -1.4469 | +1.9046 | -3.3515 | 21.16 | 16.75 | 538 | 829 | 122 | -2.1169 | -1.7808 |
| full+budget0.20 | 71 | -1.9432 | +2.1298 | -4.0730 | 21.10 | 22.46 | 546 | 856 | 143 | -2.8232 | -2.0025 |

### Neutral fills

| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 71 | -2.0040 | +0.9964 | -3.0004 | 29.36 | 21.63 | 409 | 526 | 0 | -5.2940 | -2.5507 |
| full | 71 | -2.3964 | +2.9398 | -5.3362 | 28.74 | 37.67 | 610 | 967 | 174 | -3.3664 | -2.3819 |
| null_on | 71 | -2.6546 | +0.8355 | -3.4901 | 27.14 | 21.75 | 409 | 526 | 0 | -5.5946 | -2.3284 |
| +refresh | 71 | -2.6495 | +0.6007 | -3.2502 | 22.98 | 17.43 | 369 | 551 | 69 | -4.7095 | -1.8264 |
| +replenish | 71 | -4.5479 | +8.9017 | -13.4496 | 66.36 | 120.61 | 680 | 873 | 0 | -9.6279 | -6.2938 |
| +dynsize | 71 | -1.2590 | +0.4599 | -1.7189 | 14.38 | 10.52 | 409 | 526 | 0 | -2.6890 | -1.2520 |
| +lotcompl | 71 | -2.5270 | +0.8291 | -3.3561 | 26.92 | 21.70 | 409 | 526 | 0 | -5.5770 | -2.3208 |
| -refresh | 71 | -1.7843 | +4.9334 | -6.7177 | 35.84 | 69.74 | 711 | 915 | 0 | -5.0543 | -3.4786 |
| -replenish | 71 | -0.8084 | +0.3906 | -1.1990 | 12.62 | 8.45 | 385 | 539 | 40 | -2.1684 | -0.9885 |
| -dynsize | 71 | -3.8652 | +5.7596 | -9.6248 | 60.58 | 75.77 | 569 | 1014 | 284 | -7.7552 | -4.8950 |
| -lotcompl(avg) | 71 | -2.2158 | +3.0876 | -5.3034 | 29.02 | 39.09 | 598 | 943 | 159 | -3.5858 | -2.5494 |
| full+budget0.10 | 71 | -1.2534 | +1.6770 | -2.9304 | 22.30 | 11.76 | 565 | 807 | 83 | -1.4934 | -1.3986 |
| full+budget0.15 | 71 | -1.2766 | +2.1034 | -3.3800 | 24.84 | 17.16 | 585 | 860 | 107 | -1.9366 | -1.6378 |
| full+budget0.20 | 71 | -1.7648 | +2.4523 | -4.2171 | 25.64 | 24.03 | 601 | 890 | 124 | -2.6248 | -1.8872 |

## FRESH chronological holdout: 77 windows never used to design or tune this controller

Campaigns found in the lane logs before the inspected ones (the logs reach back to 2026-12-10 17:38Z): btc5m-hybridcycle20-20261210-1810z (15 settled windows with steps; it stopped placing after 1910z), btc5m-dom20-20261210-2205z (1 window), btc5m-larger24-20261210-2325z (21), btc5m-acab24-20261211-0315z (17; the campaign skipped some windows), btc5m-fcvab24-20261211-0550z (23). Windows are the campaign-tagged ones with a SETTLE_RECON outcome. Other branches may have read these campaigns for other purposes; none were used for this controller, its ablations or its budget choice. The candidate and its parameter were fixed before this run. Different campaigns ran different controller arms, so "base" is a different strategy in each campaign; the comparison is always paired within the window.

### Conservative fills

| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 77 | -1.6902 | +0.5239 | -2.2141 | 14.68 | 9.41 | 425 | 559 | 0 | -2.6902 | -1.4383 |
| full | 77 | -1.8952 | +2.7726 | -4.6678 | 19.60 | 24.25 | 570 | 910 | 129 | -2.0152 | -2.0376 |
| null_on | 77 | -1.4992 | +0.4689 | -1.9681 | 14.68 | 8.52 | 425 | 559 | 0 | -2.4292 | -1.4090 |
| +refresh | 77 | -1.0894 | +0.4701 | -1.5595 | 13.06 | 6.86 | 389 | 574 | 50 | -2.0694 | -1.1788 |
| +replenish | 77 | -4.3677 | +6.5575 | -10.9252 | 42.10 | 87.25 | 632 | 837 | 0 | -7.5977 | -5.7334 |
| +dynsize | 77 | -0.7198 | +0.2327 | -0.9525 | 7.80 | 4.33 | 425 | 559 | 0 | -1.2498 | -0.7240 |
| +lotcompl | 77 | -1.3904 | +0.4774 | -1.8678 | 14.58 | 8.17 | 425 | 559 | 0 | -2.2004 | -1.3590 |
| -refresh | 77 | -1.7414 | +3.6752 | -5.4166 | 22.84 | 44.28 | 639 | 851 | 0 | -3.2914 | -2.9714 |
| -replenish | 77 | -0.5934 | +0.2062 | -0.7996 | 7.14 | 3.19 | 401 | 566 | 22 | -0.9334 | -0.6290 |
| -dynsize | 77 | -3.2583 | +5.4696 | -8.7279 | 38.34 | 51.47 | 530 | 970 | 244 | -4.7283 | -4.2704 |
| -lotcompl(avg) | 77 | -2.2001 | +2.8085 | -5.0086 | 18.90 | 25.51 | 568 | 893 | 118 | -2.3201 | -2.0502 |
| full+budget0.10 | 77 | -1.0607 | +1.4150 | -2.4757 | 15.56 | 9.69 | 545 | 815 | 83 | -1.1407 | -1.3284 |

### Neutral fills

| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 77 | -1.5003 | +0.5375 | -2.0378 | 15.90 | 8.84 | 437 | 559 | 0 | -2.5203 | -1.3432 |
| full | 77 | -1.4316 | +3.5739 | -5.0055 | 25.30 | 27.60 | 619 | 941 | 128 | -1.5516 | -2.1046 |
| null_on | 77 | -1.3035 | +0.4859 | -1.7894 | 15.90 | 7.95 | 437 | 559 | 0 | -2.2535 | -1.3142 |
| +refresh | 77 | -1.1014 | +0.5085 | -1.6099 | 14.16 | 7.07 | 406 | 571 | 43 | -1.9214 | -1.1154 |
| +replenish | 77 | -4.7810 | +8.8601 | -13.6411 | 50.12 | 112.13 | 686 | 872 | 0 | -7.0810 | -5.6218 |
| +dynsize | 77 | -0.6309 | +0.2396 | -0.8705 | 8.40 | 4.08 | 437 | 559 | 0 | -1.1809 | -0.6895 |
| +lotcompl | 77 | -1.2404 | +0.5000 | -1.7404 | 15.18 | 7.86 | 437 | 559 | 0 | -2.0704 | -1.2526 |
| -refresh | 77 | -1.0040 | +5.9680 | -6.9720 | 29.50 | 59.47 | 696 | 890 | 0 | -2.0940 | -3.1669 |
| -replenish | 77 | -0.4722 | +0.2492 | -0.7214 | 7.54 | 3.37 | 415 | 565 | 21 | -0.8122 | -0.5862 |
| -dynsize | 77 | -3.4043 | +7.1016 | -10.5059 | 50.42 | 66.13 | 588 | 1000 | 227 | -4.2643 | -4.6037 |
| -lotcompl(avg) | 77 | -1.6764 | +3.7472 | -5.4236 | 24.04 | 29.83 | 616 | 926 | 121 | -1.7964 | -2.1138 |
| full+budget0.10 | 77 | -0.9194 | +1.7550 | -2.6744 | 18.52 | 10.66 | 584 | 817 | 68 | -0.9894 | -1.3438 |

### Per campaign (base / full / candidate), plus FIT (inspected) for reference

## FR_1810Z - conservative fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 15 | -0.0374 | +0.0086 | -0.0460 | 0.40 | 0.32 | 21 | 36 | 0 | -0.1174 | -0.0400 |
| full | 15 | -0.2887 | +0.0157 | -0.3044 | 0.12 | 1.89 | 29 | 60 | 8 | -0.3187 | -0.0652 |
| full+budget0.10 | 15 | -0.2475 | +0.0150 | -0.2625 | 0.12 | 1.09 | 28 | 53 | 5 | -0.2775 | -0.0508 |
## FR_1810Z - neutral fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 15 | -0.0022 | +0.0170 | -0.0192 | 0.52 | 0.28 | 22 | 36 | 0 | -0.1022 | -0.0408 |
| full | 15 | -0.3020 | +0.0156 | -0.3176 | 0.12 | 2.08 | 30 | 61 | 8 | -0.3320 | -0.0594 |
| full+budget0.10 | 15 | -0.2599 | +0.0119 | -0.2718 | 0.12 | 0.93 | 28 | 52 | 4 | -0.2899 | -0.0488 |
## FR_2205Z - conservative fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 1 | +0.0573 | +0.0026 | +0.0547 | 0.18 | 0.09 | 5 | 5 | 0 | -0.0327 | -0.0158 |
| full | 1 | +0.0362 | +0.0362 | +0.0000 | 0.48 | 0.00 | 7 | 9 | 1 | +0.0362 | -0.0259 |
| full+budget0.10 | 1 | +0.0362 | +0.0362 | +0.0000 | 0.48 | 0.00 | 7 | 7 | 0 | +0.0362 | -0.0259 |
## FR_2205Z - neutral fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 1 | +0.0573 | +0.0026 | +0.0547 | 0.18 | 0.09 | 5 | 5 | 0 | -0.0327 | -0.0158 |
| full | 1 | +0.0362 | +0.0362 | +0.0000 | 0.48 | 0.00 | 7 | 9 | 1 | +0.0362 | -0.0259 |
| full+budget0.10 | 1 | +0.0362 | +0.0362 | +0.0000 | 0.48 | 0.00 | 7 | 7 | 0 | +0.0362 | -0.0259 |
## FR_2325Z - conservative fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 21 | -0.7102 | +0.1227 | -0.8329 | 3.72 | 3.71 | 126 | 173 | 0 | -0.8402 | -0.4342 |
| full | 21 | -0.8563 | +1.0772 | -1.9335 | 5.92 | 10.15 | 177 | 284 | 33 | -0.8563 | -0.7668 |
| full+budget0.10 | 21 | -0.5642 | +0.4141 | -0.9783 | 4.42 | 3.82 | 164 | 246 | 19 | -0.5642 | -0.4638 |
## FR_2325Z - neutral fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 21 | -0.6741 | +0.1239 | -0.7980 | 4.10 | 3.52 | 130 | 173 | 0 | -0.8041 | -0.3913 |
| full | 21 | -0.9311 | +1.2182 | -2.1493 | 7.08 | 11.74 | 195 | 298 | 39 | -0.9311 | -0.7562 |
| full+budget0.10 | 21 | -0.5235 | +0.5348 | -1.0583 | 5.58 | 4.42 | 178 | 249 | 17 | -0.5235 | -0.4908 |
## FR_0315Z - conservative fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 17 | -0.1977 | +0.2020 | -0.3997 | 3.80 | 2.03 | 106 | 135 | 0 | -0.4777 | -0.3386 |
| full | 17 | -0.3530 | +0.7481 | -1.1011 | 5.80 | 5.25 | 149 | 235 | 41 | -0.3530 | -0.5594 |
| full+budget0.10 | 17 | -0.3155 | +0.3134 | -0.6289 | 3.56 | 2.45 | 142 | 207 | 26 | -0.3155 | -0.3148 |
## FR_0315Z - neutral fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 17 | -0.1482 | +0.1995 | -0.3477 | 4.06 | 1.92 | 111 | 135 | 0 | -0.4282 | -0.3096 |
| full | 17 | +0.2570 | +1.2071 | -0.9501 | 9.74 | 5.08 | 166 | 246 | 36 | +0.2570 | -0.6868 |
| full+budget0.10 | 17 | -0.1126 | +0.4618 | -0.5744 | 4.94 | 2.19 | 155 | 209 | 20 | -0.1126 | -0.3374 |
## FR_0550Z - conservative fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 23 | -0.8022 | +0.1879 | -0.9901 | 6.58 | 3.26 | 167 | 210 | 0 | -1.2222 | -0.6097 |
| full | 23 | -0.4334 | +0.8954 | -1.3288 | 7.28 | 6.96 | 208 | 322 | 46 | -0.5234 | -0.6202 |
| full+budget0.10 | 23 | +0.0303 | +0.6363 | -0.6060 | 6.98 | 2.33 | 204 | 302 | 33 | -0.0197 | -0.4730 |
## FR_0550Z - neutral fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 23 | -0.7331 | +0.1945 | -0.9276 | 7.04 | 3.03 | 169 | 210 | 0 | -1.1531 | -0.5856 |
| full | 23 | -0.4917 | +1.0968 | -1.5885 | 7.88 | 8.70 | 221 | 327 | 44 | -0.5817 | -0.5764 |
| full+budget0.10 | 23 | -0.0596 | +0.7104 | -0.7700 | 7.40 | 3.12 | 216 | 300 | 27 | -0.0996 | -0.4410 |
## FIT_2110Z - conservative fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 13 | -0.3347 | +0.0945 | -0.4292 | 2.42 | 2.11 | 66 | 86 | 0 | -0.6047 | -0.2148 |
| full | 13 | -0.8063 | +0.3862 | -1.1925 | 2.66 | 7.29 | 100 | 159 | 26 | -0.8063 | -0.3566 |
| full+budget0.10 | 13 | -0.3935 | +0.2570 | -0.6505 | 2.32 | 2.52 | 92 | 133 | 15 | -0.3935 | -0.2162 |
## FIT_2110Z - neutral fills (MODELLED)
| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | sum end floor $ | sum book EV at fill $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| base | 13 | -0.2363 | +0.1076 | -0.3439 | 2.74 | 1.95 | 68 | 86 | 0 | -0.5063 | -0.1898 |
| full | 13 | -0.7077 | +0.6313 | -1.3390 | 3.80 | 8.06 | 113 | 166 | 23 | -0.7077 | -0.3657 |
| full+budget0.10 | 13 | -0.2710 | +0.3440 | -0.6150 | 2.90 | 2.47 | 101 | 137 | 14 | -0.2710 | -0.1954 |

### Paired per-window differences (bootstrap 95% CI of the summed difference, 4000 resamples; win/lose = windows better/worse)

| set / fills | comparison | sum diff $ | 95% CI | win / lose |
|---|---|---|---|---|
| DEV 71 / conservative | candidate - base | +0.832 | [-1.349, +2.922] | 42 / 29 |
| DEV 71 / conservative | candidate - full | +0.847 | [-0.270, +1.807] | 50 / 12 |
| DEV 71 / conservative | full - base | -0.015 | [-2.291, +2.322] | 31 / 40 |
| DEV 71 / neutral | candidate - full | +1.143 | [+0.042, +2.106] | 48 / 16 |
| FRESH 77 / conservative | candidate - base | +0.629 | [-0.612, +2.225] | 36 / 34 |
| FRESH 77 / conservative | candidate - full | +0.835 | [+0.104, +1.579] | 39 / 11 |
| FRESH 77 / conservative | -replenish - base | +1.097 | [+0.237, +2.270] | 46 / 22 |
| FRESH 77 / conservative | full - base | -0.205 | [-1.704, +1.490] | 31 / 39 |
| FRESH 77 / neutral | candidate - base | +0.581 | [-0.597, +1.978] | 36 / 34 |
| FRESH 77 / neutral | candidate - full | +0.512 | [-0.684, +1.529] | 40 / 14 |
| FRESH 77 / neutral | -replenish - base | +1.028 | [+0.107, +2.315] | 44 / 24 |

Candidate windows with positive net: 27 of 77 (fresh, either fill model).

## Reading

1. **Replenishment is the loss engine.** Alone it roughly doubles the loss (fresh conservative -4.37 vs base -1.69) while tripling matched $; removed from the full controller it gives the least-negative arm in every set (fresh -0.59 conservative, -0.47 neutral).
2. **Dynamic sizing helps only by shrinking.** "+dynsize" halves matched and residual contracts (min_mult 0.5 binds when the modelled score is small). Its improvement is less exposure, not better selection. "-dynsize" is the worst full variant: without it replenishment runs at full clip.
3. **Quote refresh** has no consistent sign. Alone, versus null_on: dev conservative -2.89 vs -2.86, dev neutral -2.65 vs -2.65, fresh -1.09 vs -1.50 (conservative) and -1.10 vs -1.30 (neutral). Removing it from full improves net in every set (it then fills more, with a larger residual and larger matched $), because without refresh the replenishment orders rest and fill more often.
4. **Per-lot vs average completion** is within noise: lot is better on fresh (-1.90 vs -2.20 conservative) and worse on dev (-2.23 vs -2.15).
5. **null_on vs base**: cap fitting of controller orders alone changes results (dev worse, fresh better), so even the "neutral" layer is not neutral under replay.
6. **Candidate (residual budget 0.10, side-specific replenishment)**: on the fresh holdout it improves net over the full controller under both fill models (conservative +0.84, CI excludes 0; neutral +0.51, CI includes 0) and over the logged baseline (+0.63 / +0.58, CI includes 0). It keeps matched contracts above the baseline (15.56 vs 14.68 conservative) but at 79% of the full controller's matched contracts and 51% of its matched $. It is still a net loss (-1.06 conservative, -0.92 neutral over 77 windows), and it is beaten by simply removing replenishment (-0.59 / -0.47), which keeps less matched volume (7.14 matched ct).

## Verdict

**No edge survives.** Every arm loses money in modelled replay on both the inspected and the fresh windows, under both fill models. The residual budget is a real improvement *relative to the full controller* and keeps useful matched volume, which meets the bar set for the candidate, but it does not turn the system positive. The arms that lose least are the ones that trade least. This is consistent with no exploitable per-trade edge in these books at these fill assumptions, not with a tuning gap. Nothing here supports promotion, arming or live use. No further tuning was done after the fresh run.
