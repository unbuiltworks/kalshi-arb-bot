# Where the controller's extra residual loss comes from (MODELLED)

**MODELLED offline replay only: no fills, no settled results, no realized P&L. Replay has no demonstrated parity with live; the fill models are assumptions.** Inputs, caps, settlement and the re-export caveat are as in ABLATION.md. Harness: `attrib_eval.py --attrib`.

"Incremental" means **full controller minus logged baseline** (`full` = `lot_completion=1`, the c26284a0 behaviour), summed over windows. The arms do not share fills, so each row compares the fills that land in that bucket in each arm. Columns:

* **resid $**: settled P&L of the unmatched contracts (average-cost split, as in HELDOUT_RESULT.md);
* **incr matched $**: the same for matched contracts;
* **incr floor dF**: sum of each fill's marginal change of the worst-case settlement floor (min(qUP,qDOWN) - total cost). It is path-dependent: a fill's dF depends on what filled before it;
* **incr book EV**: sum of qty x (own-side book mid at fill - price), the book-implied expected settlement value at the moment of the fill.

Floor and EV are kept apart on purpose: a fill can lift the floor (a completion) while having negative book EV, and the other way round.

Buckets. **Action** at placement: OPENING (flat inventory), EXTENSION (logged controller order on the heavy or balanced side), REPLENISHMENT (a layer-originated add on the heavy or balanced side), COMPLETION (any order on the light side). **Lot** = fill notional. **Quote age** = fill time minus placement time. **Time left** = 300 s minus fill time. **Move** = own-side mid change over the next ~30 s. **Completion reachable** = some later book in the same window would have filled a maker bid on the other side at <= 0.96 - fill price under the same fill model. Completion at the touch at the moment of fill is never feasible in this replay: a conservative fill needs the ask to trade through the bid, so the other side's bid is at least 1.01 - price.

## Totals (conservative fills)

| set | base net | full net | incr net | incr residual $ | incr matched $ | end floor base -> full | book EV at fill base -> full |
|---|---|---|---|---|---|---|---|
| DEV 71 (inspected) | -2.2117 | -2.2269 | -0.0152 | -1.5344 | +1.5192 | -5.46 -> -3.39 (+2.07) | -2.89 -> -2.32 (+0.57) |
| FRESH 77 (holdout) | -1.6902 | -1.8952 | -0.2050 | -2.4537 | +2.2487 | -2.69 -> -2.02 (+0.68) | -1.44 -> -2.04 (-0.60) |

## FRESH holdout, conservative fills

| action | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| COMPLETION | 127 / 166 | 2.47 / 2.37 | -1.0554 / -1.2374 | -0.1820 | -0.6164 | +2.8616 | -0.2184 |
| EXTENSION | 171 / 147 | 4.09 / 1.64 | -0.3794 / -0.2256 | +0.1538 | -0.0956 | +0.9582 | +0.2838 |
| OPENING | 127 / 126 | 2.85 / 1.61 | -0.7792 / -0.6155 | +0.1637 | -0.0448 | +1.1189 | +0.2570 |
| REPLENISHMENT | 0 / 131 | 0.00 / 18.62 | +0.0000 / -2.5892 | -2.5892 | +3.0055 | -4.2637 | -0.9216 |

| source | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| controller | 425 / 396 | 9.41 / 4.08 | -2.2141 / -1.3029 | +0.9112 | +0.1523 | +2.4035 | +0.7430 |
| layer_add | 0 / 174 | 0.00 / 20.17 | +0.0000 / -3.3649 | -3.3649 | +2.0964 | -1.7285 | -1.3422 |

| lot | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| $0.05-0.10 | 16 / 17 | 0.60 / 0.57 | -0.2639 / -0.2758 | -0.0119 | -0.2818 | +1.3863 | -0.0641 |
| $0.10-0.20 | 1 / 6 | 0.06 / 0.29 | -0.0400 / -0.1650 | -0.1250 | -0.0547 | +0.4203 | -0.0925 |
| <$0.05 | 404 / 544 | 8.23 / 22.80 | -1.5484 / -3.9076 | -2.3592 | +3.1543 | -2.1149 | -0.3684 |
| >=$0.20 | 4 / 3 | 0.52 / 0.59 | -0.3619 / -0.3194 | +0.0425 | -0.5692 | +0.9833 | -0.0742 |

| quote_age | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| 20-60s | 126 / 155 | 2.73 / 6.31 | -0.7635 / -1.1390 | -0.3755 | +1.0255 | -0.8300 | +0.0435 |
| 5-20s | 251 / 352 | 5.72 / 15.63 | -1.1236 / -3.0494 | -1.9259 | +0.8682 | +1.5723 | -0.6743 |
| >60s | 48 / 63 | 0.96 / 2.31 | -0.3270 / -0.4793 | -0.1523 | +0.3550 | -0.0673 | +0.0316 |

| time_left | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| 100-200s | 149 / 198 | 2.50 / 9.64 | -0.5065 / -1.6202 | -1.1137 | +0.4491 | +1.1754 | -0.3504 |
| 30-100s | 69 / 98 | 2.91 / 6.63 | -0.8246 / -0.6966 | +0.1280 | -0.0964 | +0.3116 | -0.1599 |
| >=200s | 207 / 274 | 4.00 / 7.98 | -0.8830 / -2.3510 | -1.4680 | +1.8960 | -0.8120 | -0.0889 |

| move_30s | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| -0.03..0 | 28 / 49 | 1.37 / 5.23 | -0.1693 / -0.5239 | -0.3546 | +0.2653 | -0.5393 | -0.1686 |
| 0..+0.03 | 46 / 67 | 0.92 / 4.40 | -0.2305 / -0.5068 | -0.2763 | +0.2525 | -0.4438 | -0.0965 |
| adverse <=-0.03 | 183 / 252 | 4.30 / 10.36 | -1.6404 / -2.6446 | -1.0042 | +0.1723 | +0.6381 | -0.2242 |
| favorable >=+0.03 | 168 / 202 | 2.83 / 4.26 | -0.1738 / -0.9924 | -0.8186 | +1.5586 | +1.0200 | -0.1100 |

| completion_feasible | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| NOT reachable in window | 123 / 184 | 4.47 / 16.98 | -1.0259 / -2.4783 | -1.4523 | +0.2329 | -1.8994 | -0.3589 |
| n/a (is completion) | 127 / 166 | 2.47 / 2.37 | -1.0554 / -1.2374 | -0.1820 | -0.6164 | +2.8616 | -0.2184 |
| reachable later | 175 / 220 | 2.47 / 4.90 | -0.1327 / -0.9521 | -0.8194 | +2.6322 | -0.2872 | -0.0219 |
## DEV (inspected 71), conservative fills

| action | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| COMPLETION | 117 / 142 | 4.00 / 1.91 | -0.9676 / -0.8108 | +0.1568 | -0.0952 | +2.6416 | +0.3343 |
| EXTENSION | 159 / 138 | 12.77 / 4.40 | -1.1487 / -0.5852 | +0.5635 | -0.8262 | +2.8873 | +0.8626 |
| OPENING | 123 / 122 | 4.96 / 2.74 | -0.9755 / -0.8233 | +0.1522 | +0.2827 | +1.0949 | +0.2980 |
| REPLENISHMENT | 0 / 143 | 0.00 / 20.33 | +0.0000 / -2.4069 | -2.4069 | +2.1579 | -4.5490 | -0.9268 |

| source | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| controller | 399 / 353 | 21.73 / 8.04 | -3.0918 / -1.7905 | +1.3013 | -0.3721 | +3.7992 | +1.9300 |
| layer_add | 0 / 192 | 0.00 / 21.34 | +0.0000 / -2.8357 | -2.8357 | +1.8913 | -1.7244 | -1.3619 |

| lot | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| $0.05-0.10 | 39 / 36 | 5.22 / 2.01 | -0.8396 / -0.5426 | +0.2969 | -0.0370 | +1.4199 | +0.1948 |
| $0.10-0.20 | 45 / 11 | 6.11 / 0.35 | -1.2806 / -0.0126 | +1.2680 | +0.1069 | +2.0549 | +0.5758 |
| <$0.05 | 308 / 496 | 9.41 / 27.01 | -0.9535 / -4.0709 | -3.1174 | +1.7580 | -2.2494 | -0.4494 |
| >=$0.20 | 7 / 2 | 1.00 / 0.00 | -0.0181 / +0.0000 | +0.0181 | -0.3087 | +0.8494 | +0.2469 |

| quote_age | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| 20-60s | 111 / 150 | 6.23 / 7.41 | -0.6235 / -0.8499 | -0.2264 | +0.8357 | -1.2307 | +0.3624 |
| 5-20s | 246 / 344 | 14.48 / 20.16 | -2.3382 / -3.4582 | -1.1199 | -0.3079 | +4.1922 | +0.1124 |
| >60s | 42 / 51 | 1.01 / 1.81 | -0.1300 / -0.3181 | -0.1880 | +0.9913 | -0.8867 | +0.0932 |

| time_left | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| 100-200s | 169 / 208 | 10.00 / 8.28 | -1.3067 / -1.3618 | -0.0551 | +0.2549 | +1.1998 | +0.4090 |
| 30-100s | 47 / 72 | 3.57 / 8.01 | +0.0128 / -0.6389 | -0.6517 | -0.3524 | +1.2759 | +0.1344 |
| >=200s | 183 / 265 | 8.17 / 13.09 | -1.7978 / -2.6254 | -0.8276 | +1.6167 | -0.4009 | +0.0247 |

| move_30s | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| -0.03..0 | 29 / 49 | 2.36 / 4.28 | -0.1690 / -0.3842 | -0.2152 | +0.8800 | -0.2552 | -0.0022 |
| 0..+0.03 | 20 / 41 | 1.45 / 6.17 | -0.3294 / -0.6776 | -0.3482 | +0.0424 | -0.0758 | -0.1145 |
| adverse <=-0.03 | 189 / 259 | 13.17 / 14.29 | -3.2698 / -2.7999 | +0.4699 | +0.9348 | +1.6647 | +0.3710 |
| favorable >=+0.03 | 161 / 196 | 4.75 / 4.64 | +0.6764 / -0.7645 | -1.4409 | -0.3380 | +0.7411 | +0.3138 |

| completion_feasible | fills base / full | resid ct base / full | resid $ base / full | incr resid $ (full-base) | incr matched $ | incr floor dF $ | incr book EV $ |
|---|---|---|---|---|---|---|---|
| NOT reachable in window | 115 / 192 | 13.04 / 20.49 | -2.7499 / -2.9335 | -0.1836 | +0.3873 | -0.4263 | +0.0783 |
| n/a (is completion) | 117 / 142 | 4.00 / 1.91 | -0.9676 / -0.8108 | +0.1568 | -0.0952 | +2.6416 | +0.3343 |
| reachable later | 167 / 211 | 4.70 / 6.98 | +0.6257 / -0.8819 | -1.5076 | +1.2271 | -0.1405 | +0.1554 |
## Findings

1. **By action type, all of the incremental residual loss is replenishment.** On fresh, REPLENISHMENT adds 18.6 residual contracts and -2.59 residual $; the controller's own openings, extensions and completions lose *less* residual than in the baseline (+0.16, +0.15, -0.18), because the layer shrinks and reprices them. On dev the result is the same: replenishment -2.41, the rest +0.87. By source, layer adds account for -3.36 (fresh) / -2.56 (dev) residual $.
2. **Replenishment buys matched dollars at a residual cost of about 1:1.** Replenishment's matched gain (+3.01 fresh, +2.16 dev) is roughly cancelled by its residual loss. It lowers the summed floor by 4.3 to 4.5 and has negative book EV at fill (-0.92 on both sets). Under conservative fills it is a negative-EV trade with no compensating floor.
3. **Lot**: the extra residual is in small lots (< $0.05 notional: -2.36 fresh, -2.44 dev), which is the clip size of layer adds. Larger lots are flat or better.
4. **Quote age**: the extra loss is concentrated in fills 5-20 s after placement (-1.93 fresh, -0.69 dev). These are quotes that fill on the next one to four steps, the signature of adverse selection, not of stale quotes. Old quotes (> 60 s) contribute little.
5. **Time remaining**: on fresh the extra residual comes early (>= 200 s left: -1.47; 100-200 s: -1.11); on dev it comes from 30-100 s left (-0.66) and the first 100 s (-0.41). It is not mainly a late-window problem; min_t_left_s already blocks the last 20 s.
6. **Price after fill**: the extra residual appears both after adverse moves (fresh -1.00) and after favourable moves (fresh -0.82; dev -1.44 favourable, +0.66 adverse). The cause is not one-directional momentum. The layer adds inventory that ends unmatched whichever way the price goes.
7. **Completion reachability**: on fresh, fills whose completion was **never reachable** later in the window carry -1.45 extra residual $ (residual contracts 4.5 -> 17.0); fills whose completion *was* reachable still add -0.82 (dev: -1.51 reachable, -0.18 not reachable). Some of the residual is structural (no executable hedge existed) and some is execution (a hedge existed and was not taken: maker-only, one order per side, rate-limited reprices).
8. **Floor vs EV**: the full controller does raise the worst-case floor (+0.68 fresh, +2.07 dev), mostly through the controller-order trimming and completion rows. That floor gain **does not convert into settled P&L**: settled net is unchanged on dev (-0.02) and worse on fresh (-0.21). Book EV at fill improves on dev (+0.57) and worsens on fresh (-0.60). A better floor without positive book EV at fill is not an edge.

## Consequence for the candidate

These findings motivated the inventory-aware residual budget (ABLATION.md). It limits heavy-side additions in proportion to the prospective unmatched cost, tapers the budget with time left, and leaves light-side completions untouched. On fresh it removes most of the residual increment (residual contracts 24.25 -> 9.69; residual $ -4.67 -> -2.48) while keeping 79% of the full controller's matched contracts. Net remains negative.
