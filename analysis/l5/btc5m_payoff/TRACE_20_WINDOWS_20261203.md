
### WIN cpc-btc-updown-5m-2026-11-17-1650z net=0.0008 outcome=DOWN ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 3 | DECIDE bid 0.59 ask 0.6 PLACE UP 0.59x0.08 STRADDLE_LEG; PLACE DOWN 0.40x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 5 | FILL_MAKER STRADDLE_LEG | DOWN | 0.4 | 0.08 | 0.00/0.08 | (0.0, 0.0) | (-0.032, 0.048) | |
| 9 | FILL_MAKER STRADDLE_LEG | UP | 0.59 | 0.08 | 0.08/0.08 | (-0.032, 0.048) | (0.0008, 0.0008) | |
| 9 | DECIDE bid 0.54 ask 0.56  | | | | 0.08/0.08 | (0.0008, 0.0008) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-20-0710z net=0.0032 outcome=UP ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.43 ask 0.44 PLACE UP 0.43x0.08 STRADDLE_LEG; PLACE DOWN 0.56x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 4 | FILL_MAKER STRADDLE_LEG | UP | 0.43 | 0.08 | 0.08/0.00 | (0.0, 0.0) | (0.0456, -0.0344) | |
| 9 | DECIDE bid 0.44 ask 0.45 CANCEL  x ; PLACE DOWN 0.53x0.08 STRADDLE_COMPLETION | | | | 0.08/0.00 | (0.0456, -0.0344) | | STRADDLE_COMPLETING UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 15 | DECIDE bid 0.43 ask 0.44  | | | | 0.08/0.00 | (0.0456, -0.0344) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge DOWN:HOLD:negative_edge_not_a_hedge worst None->None UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 23 | FILL_MAKER STRADDLE_COMPLETION | DOWN | 0.53 | 0.08 | 0.08/0.08 | (0.0456, -0.0344) | (0.0032, 0.0032) | |
| 23 | DECIDE bid 0.48 ask 0.49  | | | | 0.08/0.08 | (0.0032, 0.0032) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-17-0735z net=0.0032 outcome=UP ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.61 ask 0.62 PLACE UP 0.61x0.08 STRADDLE_LEG; PLACE DOWN 0.38x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 6 | FILL_MAKER STRADDLE_LEG | UP | 0.61 | 0.08 | 0.08/0.00 | (0.0, 0.0) | (0.0312, -0.0488) | |
| 8 | DECIDE bid 0.58 ask 0.59 CANCEL  x ; PLACE DOWN 0.35x0.08 STRADDLE_COMPLETION | | | | 0.08/0.00 | (0.0312, -0.0488) | | STRADDLE_COMPLETING  |
| 15 | DECIDE bid 0.5 ask 0.51  | | | | 0.08/0.00 | (0.0312, -0.0488) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |
| 84 | DECIDE bid 0.64 ask 0.65  | | | | 0.08/0.00 | (0.0312, -0.0488) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge DOWN:HOLD:negative_edge_not_a_hedge worst None->None UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 96 | DECIDE bid 0.53 ask 0.54  | | | | 0.08/0.00 | (0.0312, -0.0488) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |
| 104 | DECIDE bid 0.64 ask 0.65  | | | | 0.08/0.00 | (0.0312, -0.0488) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge DOWN:HOLD:negative_edge_not_a_hedge worst None->None UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 112 | DECIDE bid 0.55 ask 0.57  | | | | 0.08/0.00 | (0.0312, -0.0488) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |
| 236 | FILL_MAKER STRADDLE_COMPLETION | DOWN | 0.35 | 0.08 | 0.08/0.08 | (0.0312, -0.0488) | (0.0032, 0.0032) | |
| 240 | DECIDE bid 0.97 ask 0.98  | | | | 0.08/0.08 | (0.0032, 0.0032) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-18-1145z net=0.0032 outcome=UP ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 3 | DECIDE bid 0.62 ask 0.64 PLACE UP 0.62x0.08 STRADDLE_LEG; PLACE DOWN 0.36x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 5 | FILL_MAKER STRADDLE_LEG | DOWN | 0.36 | 0.08 | 0.00/0.08 | (0.0, 0.0) | (-0.0288, 0.0512) | |
| 9 | DECIDE bid 0.61 ask 0.62 CANCEL  x ; PLACE UP 0.60x0.08 STRADDLE_COMPLETION | | | | 0.00/0.08 | (-0.0288, 0.0512) | | STRADDLE_COMPLETING DOWN:HOLD:negative_edge_not_a_hedge worst None->None |
| 15 | DECIDE bid 0.59 ask 0.6  | | | | 0.00/0.08 | (-0.0288, 0.0512) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |
| 17 | FILL_MAKER STRADDLE_COMPLETION | UP | 0.6 | 0.08 | 0.08/0.08 | (-0.0288, 0.0512) | (0.0032, 0.0032) | |
| 23 | DECIDE bid 0.48 ask 0.49  | | | | 0.08/0.08 | (0.0032, 0.0032) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-17-1420z net=0.0040 outcome=DOWN ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 4 | DECIDE bid 0.49 ask 0.5 PLACE UP 0.49x0.10 STRADDLE_LEG; PLACE DOWN 0.50x0.10 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 6 | FILL_MAKER STRADDLE_LEG | DOWN | 0.5 | 0.1 | 0.00/0.10 | (0.0, 0.0) | (-0.05, 0.05) | |
| 10 | DECIDE bid 0.51 ask 0.52 CANCEL  x ; PLACE UP 0.46x0.10 STRADDLE_COMPLETION | | | | 0.00/0.10 | (-0.05, 0.05) | | STRADDLE_COMPLETING  |
| 16 | DECIDE bid 0.51 ask 0.52  | | | | 0.00/0.10 | (-0.05, 0.05) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |
| 42 | DECIDE bid 0.47 ask 0.48  | | | | 0.00/0.10 | (-0.05, 0.05) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |
| 63 | FILL_MAKER STRADDLE_COMPLETION | UP | 0.46 | 0.1 | 0.10/0.10 | (-0.05, 0.05) | (0.004, 0.004) | |
| 63 | DECIDE bid 0.23 ask 0.24  | | | | 0.10/0.10 | (0.004, 0.004) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-19-2145z net=0.0028 outcome=DOWN ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.67 ask 0.69 PLACE UP 0.67x0.07 STRADDLE_LEG; PLACE DOWN 0.31x0.07 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 4 | FILL_MAKER STRADDLE_LEG | DOWN | 0.31 | 0.07 | 0.00/0.07 | (0.0, 0.0) | (-0.0217, 0.0483) | |
| 8 | DECIDE bid 0.72 ask 0.73 CANCEL  x ; PLACE UP 0.65x0.07 STRADDLE_COMPLETION | | | | 0.00/0.07 | (-0.0217, 0.0483) | | STRADDLE_COMPLETING  |
| 14 | DECIDE bid 0.72 ask 0.73  | | | | 0.00/0.07 | (-0.0217, 0.0483) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |
| 104 | DECIDE bid 0.64 ask 0.65  | | | | 0.00/0.07 | (-0.0217, 0.0483) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |
| 106 | FILL_MAKER STRADDLE_COMPLETION | UP | 0.65 | 0.07 | 0.07/0.07 | (-0.0217, 0.0483) | (0.0028, 0.0028) | |
| 110 | DECIDE bid 0.67 ask 0.68  | | | | 0.07/0.07 | (0.0028, 0.0028) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-19-1435z net=0.0040 outcome=UP ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 3 | DECIDE bid 0.5 ask 0.51 PLACE UP 0.50x0.10 STRADDLE_LEG; PLACE DOWN 0.49x0.10 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 5 | FILL_MAKER STRADDLE_LEG | UP | 0.5 | 0.1 | 0.10/0.00 | (0.0, 0.0) | (0.05, -0.05) | |
| 10 | DECIDE bid 0.51 ask 0.52 CANCEL  x ; PLACE DOWN 0.46x0.10 STRADDLE_COMPLETION | | | | 0.10/0.00 | (0.05, -0.05) | | STRADDLE_COMPLETING UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 16 | DECIDE bid 0.3 ask 0.32  | | | | 0.10/0.00 | (0.05, -0.05) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |
| 54 | DECIDE bid 0.49 ask 0.5  | | | | 0.10/0.00 | (0.05, -0.05) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge DOWN:HOLD:negative_edge_not_a_hedge worst None->None |
| 62 | FILL_MAKER STRADDLE_COMPLETION | DOWN | 0.46 | 0.1 | 0.10/0.10 | (0.05, -0.05) | (0.004, 0.004) | |
| 62 | DECIDE bid 0.63 ask 0.64  | | | | 0.10/0.10 | (0.004, 0.004) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-19-1835z net=0.0032 outcome=DOWN ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 4 | DECIDE bid 0.39 ask 0.4 PLACE UP 0.39x0.08 STRADDLE_LEG; PLACE DOWN 0.60x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 8 | FILL_MAKER STRADDLE_LEG | UP | 0.39 | 0.08 | 0.08/0.00 | (0.0, 0.0) | (0.0488, -0.0312) | |
| 10 | DECIDE bid 0.31 ask 0.33 CANCEL  x ; PLACE DOWN 0.57x0.08 STRADDLE_COMPLETION | | | | 0.08/0.00 | (0.0488, -0.0312) | | STRADDLE_COMPLETING  |
| 16 | DECIDE bid 0.27 ask 0.28  | | | | 0.08/0.00 | (0.0488, -0.0312) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |
| 63 | DECIDE bid 0.41 ask 0.42  | | | | 0.08/0.00 | (0.0488, -0.0312) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge DOWN:HOLD:negative_edge_not_a_hedge worst None->None UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 67 | FILL_MAKER STRADDLE_COMPLETION | DOWN | 0.57 | 0.08 | 0.08/0.08 | (0.0488, -0.0312) | (0.0032, 0.0032) | |
| 69 | DECIDE bid 0.51 ask 0.52  | | | | 0.08/0.08 | (0.0032, 0.0032) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### WIN cpc-btc-updown-5m-2026-11-20-2045z net=0.0024 outcome=DOWN ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.25 ask 0.26 PLACE UP 0.25x0.06 STRADDLE_LEG; PLACE DOWN 0.74x0.06 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 4 | FILL_MAKER STRADDLE_LEG | DOWN | 0.74 | 0.06 | 0.00/0.06 | (0.0, 0.0) | (-0.0444, 0.0156) | |
| 8 | DECIDE bid 0.37 ask 0.38 CANCEL  x ; PLACE UP 0.22x0.06 STRADDLE_COMPLETION | | | | 0.00/0.06 | (-0.0444, 0.0156) | | STRADDLE_COMPLETING  |
| 14 | DECIDE bid 0.34 ask 0.36  | | | | 0.00/0.06 | (-0.0444, 0.0156) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |
| 254 | FILL_MAKER STRADDLE_COMPLETION | UP | 0.22 | 0.06 | 0.06/0.06 | (-0.0444, 0.0156) | (0.0024, 0.0024) | |
| 254 | DECIDE bid 0.14 ask 0.16  | | | | 0.06/0.06 | (0.0024, 0.0024) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |
| 274 | DECIDE bid 0.05 ask 0.08  | | | | 0.06/0.06 | (0.0024, 0.0024) | | ENTRY_WINDOW_CLOSED  |

### WIN cpc-btc-updown-5m-2026-11-19-0505z net=0.0016 outcome=UP ww_reached=True ww_lost=False maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 3 | DECIDE bid 0.39 ask 0.41 PLACE UP 0.39x0.08 STRADDLE_LEG; PLACE DOWN 0.59x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 7 | FILL_MAKER STRADDLE_LEG | DOWN | 0.59 | 0.08 | 0.00/0.08 | (0.0, 0.0) | (-0.0472, 0.0328) | |
| 9 | FILL_MAKER STRADDLE_LEG | UP | 0.39 | 0.08 | 0.08/0.08 | (-0.0472, 0.0328) | (0.0016, 0.0016) | |
| 9 | DECIDE bid 0.37 ask 0.38  | | | | 0.08/0.08 | (0.0016, 0.0016) | | PAYOFF_NO_QUANTITY UP:HOLD:negative_edge_not_a_hedge worst None->None DOWN:HOLD:negative_edge_not_a_hedge worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-20-1810z net=-0.0414 outcome=DOWN ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 3 | DECIDE bid 0.46 ask 0.47 PLACE UP 0.46x0.09 STRADDLE_LEG; PLACE DOWN 0.53x0.09 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 5 | FILL_MAKER STRADDLE_LEG | UP | 0.46 | 0.09 | 0.09/0.00 | (0.0, 0.0) | (0.0486, -0.0414) | |
| 9 | DECIDE bid 0.38 ask 0.39 CANCEL  x ; PLACE DOWN 0.50x0.09 STRADDLE_COMPLETION | | | | 0.09/0.00 | (0.0486, -0.0414) | | STRADDLE_COMPLETING  |
| 15 | DECIDE bid 0.43 ask 0.45  | | | | 0.09/0.00 | (0.0486, -0.0414) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-17-2330z net=-0.0192 outcome=DOWN ww_reached=True ww_lost=True maker_feasible=True taker_feasible=True

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 4 | DECIDE bid 0.38 ask 0.39 PLACE UP 0.38x0.08 STRADDLE_LEG; PLACE DOWN 0.61x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 6 | FILL_MAKER STRADDLE_LEG | DOWN | 0.61 | 0.08 | 0.00/0.08 | (0.0, 0.0) | (-0.0488, 0.0312) | |
| 12 | DECIDE bid 0.44 ask 0.45 CANCEL  x ; PLACE UP 0.35x0.08 STRADDLE_COMPLETION | | | | 0.00/0.08 | (-0.0488, 0.0312) | | STRADDLE_COMPLETING  |
| 14 | FILL_MAKER STRADDLE_LEG | UP | 0.38 | 0.08 | 0.08/0.08 | (-0.0488, 0.0312) | (0.0008, 0.0008) | |
| 18 | FILL_MAKER STRADDLE_COMPLETION | UP | 0.35 | 0.08 | 0.16/0.08 | (0.0008, 0.0008) | (0.0528, -0.0272) | |
| 18 | DECIDE bid 0.29 ask 0.3 PLACE DOWN 0.59x0.08 STRADDLE_LEG; PLACE DOWN 0.59x0.08 STRADDLE_COMPLETION | | | | 0.16/0.08 | (0.0528, -0.0272) | | STRADDLE_COMPLETING DOWN:WIN_WIN worst -0.0272->0.0056 |
| 24 | DECIDE bid 0.34 ask 0.35  | | | | 0.16/0.08 | (0.0528, -0.0272) | | HEAVY_SIDE_BELOW_COST  |
| 39 | DECIDE bid 0.39 ask 0.4  | | | | 0.16/0.08 | (0.0528, -0.0272) | | PAYOFF_NO_QUANTITY UP:HOLD:hedge_too_expensive worst None->None |
| 45 | DECIDE bid 0.34 ask 0.35  | | | | 0.16/0.08 | (0.0528, -0.0272) | | HEAVY_SIDE_BELOW_COST  |
| 49 | FILL_MAKER STRADDLE_LEG | DOWN | 0.59 | 0.08 | 0.16/0.16 | (0.0528, -0.0272) | (0.0056, 0.0056) | |
| 49 | FILL_MAKER STRADDLE_COMPLETION | DOWN | 0.59 | 0.08 | 0.16/0.24 | (0.0056, 0.0056) | (-0.0416, 0.0384) | |
| 53 | DECIDE bid 0.46 ask 0.47 PLACE UP 0.36x0.08 STRADDLE_LEG; PLACE UP 0.36x0.08 STRADDLE_COMPLETION | | | | 0.16/0.24 | (-0.0416, 0.0384) | | STRADDLE_COMPLETING UP:WIN_WIN worst -0.0416->0.0096 |
| 59 | DECIDE bid 0.51 ask 0.52  | | | | 0.16/0.24 | (-0.0416, 0.0384) | | HEAVY_SIDE_BELOW_COST  |
| 73 | FILL_MAKER STRADDLE_LEG | UP | 0.36 | 0.08 | 0.24/0.24 | (-0.0416, 0.0384) | (0.0096, 0.0096) | |
| 73 | FILL_MAKER STRADDLE_COMPLETION | UP | 0.36 | 0.08 | 0.32/0.24 | (0.0096, 0.0096) | (0.0608, -0.0192) | |
| 73 | DECIDE bid 0.28 ask 0.29 PLACE DOWN 0.59x0.08 STRADDLE_LEG; PLACE DOWN 0.59x0.08 STRADDLE_COMPLETION | | | | 0.32/0.24 | (0.0608, -0.0192) | | STRADDLE_COMPLETING DOWN:WIN_WIN worst -0.0192->0.0136 |
| 79 | DECIDE bid 0.31 ask 0.32  | | | | 0.32/0.24 | (0.0608, -0.0192) | | HEAVY_SIDE_BELOW_COST  |
| 85 | DECIDE bid 0.37 ask 0.38  | | | | 0.32/0.24 | (0.0608, -0.0192) | | PAYOFF_NO_QUANTITY UP:HOLD:hedge_too_expensive worst None->None |
| 94 | DECIDE bid 0.29 ask 0.3  | | | | 0.32/0.24 | (0.0608, -0.0192) | | HEAVY_SIDE_BELOW_COST  |

### LOSS cpc-btc-updown-5m-2026-11-17-1215z net=-0.0480 outcome=UP ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 3 | DECIDE bid 0.5 ask 0.52 PLACE UP 0.50x0.10 STRADDLE_LEG; PLACE DOWN 0.48x0.10 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 7 | FILL_MAKER STRADDLE_LEG | DOWN | 0.48 | 0.1 | 0.00/0.10 | (0.0, 0.0) | (-0.048, 0.052) | |
| 9 | DECIDE bid 0.58 ask 0.59 CANCEL  x ; PLACE UP 0.48x0.10 STRADDLE_COMPLETION | | | | 0.00/0.10 | (-0.048, 0.052) | | STRADDLE_COMPLETING  |
| 15 | DECIDE bid 0.57 ask 0.58  | | | | 0.00/0.10 | (-0.048, 0.052) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-19-0510z net=-0.0312 outcome=DOWN ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 3 | DECIDE bid 0.39 ask 0.4 PLACE UP 0.39x0.08 STRADDLE_LEG; PLACE DOWN 0.60x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 9 | DECIDE bid 0.38 ask 0.39 CANCEL  x  | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 15 | DECIDE bid 0.39 ask 0.4 PLACE UP 0.39x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 17 | FILL_MAKER STRADDLE_LEG | UP | 0.39 | 0.08 | 0.08/0.00 | (0.0, 0.0) | (0.0488, -0.0312) | |
| 23 | DECIDE bid 0.33 ask 0.34 CANCEL  x ; PLACE DOWN 0.57x0.08 STRADDLE_COMPLETION | | | | 0.08/0.00 | (0.0488, -0.0312) | | STRADDLE_COMPLETING  |
| 30 | DECIDE bid 0.25 ask 0.26  | | | | 0.08/0.00 | (0.0488, -0.0312) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-17-0335z net=-0.0336 outcome=UP ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.56 ask 0.58 PLACE UP 0.56x0.08 STRADDLE_LEG; PLACE DOWN 0.42x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 4 | FILL_MAKER STRADDLE_LEG | DOWN | 0.42 | 0.08 | 0.00/0.08 | (0.0, 0.0) | (-0.0336, 0.0464) | |
| 8 | DECIDE bid 0.66 ask 0.67 CANCEL  x ; PLACE UP 0.54x0.08 STRADDLE_COMPLETION | | | | 0.00/0.08 | (-0.0336, 0.0464) | | STRADDLE_COMPLETING  |
| 14 | DECIDE bid 0.58 ask 0.59  | | | | 0.00/0.08 | (-0.0336, 0.0464) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 23 | DECIDE bid 0.84 ask 0.85  | | | | 0.00/0.08 | (-0.0336, 0.0464) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |
| 276 | DECIDE bid 0.97 ask 0.98  | | | | 0.00/0.08 | (-0.0336, 0.0464) | | ENTRY_WINDOW_CLOSED  |

### LOSS cpc-btc-updown-5m-2026-11-18-1945z net=-0.0472 outcome=DOWN ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.59 ask 0.6 PLACE UP 0.59x0.08 STRADDLE_LEG; PLACE DOWN 0.40x0.08 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 4 | FILL_MAKER STRADDLE_LEG | UP | 0.59 | 0.08 | 0.08/0.00 | (0.0, 0.0) | (0.0328, -0.0472) | |
| 8 | DECIDE bid 0.49 ask 0.5 CANCEL  x ; PLACE DOWN 0.37x0.08 STRADDLE_COMPLETION | | | | 0.08/0.00 | (0.0328, -0.0472) | | STRADDLE_COMPLETING  |
| 14 | DECIDE bid 0.39 ask 0.4  | | | | 0.08/0.00 | (0.0328, -0.0472) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit DOWN:HOLD:protect_locked_profit worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-19-0035z net=-0.0405 outcome=UP ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 5 | DECIDE bid 0.54 ask 0.55 PLACE UP 0.54x0.09 STRADDLE_LEG; PLACE DOWN 0.45x0.09 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 9 | FILL_MAKER STRADDLE_LEG | DOWN | 0.45 | 0.09 | 0.00/0.09 | (0.0, 0.0) | (-0.0405, 0.0495) | |
| 13 | DECIDE bid 0.64 ask 0.65 CANCEL  x ; PLACE UP 0.51x0.09 STRADDLE_COMPLETION | | | | 0.00/0.09 | (-0.0405, 0.0495) | | STRADDLE_COMPLETING  |
| 19 | DECIDE bid 0.71 ask 0.72  | | | | 0.00/0.09 | (-0.0405, 0.0495) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-19-2235z net=-0.0144 outcome=UP ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.74 ask 0.76 PLACE UP 0.74x0.06 STRADDLE_LEG; PLACE DOWN 0.24x0.06 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 4 | FILL_MAKER STRADDLE_LEG | DOWN | 0.24 | 0.06 | 0.00/0.06 | (0.0, 0.0) | (-0.0144, 0.0456) | |
| 8 | DECIDE bid 0.84 ask 0.85 CANCEL  x ; PLACE UP 0.72x0.06 STRADDLE_COMPLETION | | | | 0.00/0.06 | (-0.0144, 0.0456) | | STRADDLE_COMPLETING  |
| 14 | DECIDE bid 0.85 ask 0.86  | | | | 0.00/0.06 | (-0.0144, 0.0456) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-20-1350z net=-0.0252 outcome=UP ww_reached=False ww_lost=False maker_feasible=False taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 4 | DECIDE bid 0.63 ask 0.64 PLACE UP 0.63x0.07 STRADDLE_LEG; PLACE DOWN 0.36x0.07 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 8 | FILL_MAKER STRADDLE_LEG | DOWN | 0.36 | 0.07 | 0.00/0.07 | (0.0, 0.0) | (-0.0252, 0.0448) | |
| 10 | DECIDE bid 0.69 ask 0.7 CANCEL  x ; PLACE UP 0.60x0.07 STRADDLE_COMPLETION | | | | 0.00/0.07 | (-0.0252, 0.0448) | | STRADDLE_COMPLETING  |
| 16 | DECIDE bid 0.73 ask 0.74  | | | | 0.00/0.07 | (-0.0252, 0.0448) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |

### LOSS cpc-btc-updown-5m-2026-11-20-1420z net=-0.0405 outcome=UP ww_reached=False ww_lost=False maker_feasible=True taker_feasible=False

| t | event | side | px | qty | UP/DOWN after | payoff if UP/DOWN before | after | why |
|--|--|--|--|--|--|--|--|--|
| 2 | DECIDE bid 0.54 ask 0.55 PLACE UP 0.54x0.09 STRADDLE_LEG; PLACE DOWN 0.45x0.09 STRADDLE_LEG | | | | 0.00/0.00 | (0.0, 0.0) | | STRADDLE_RESTING  |
| 4 | FILL_MAKER STRADDLE_LEG | DOWN | 0.45 | 0.09 | 0.00/0.09 | (0.0, 0.0) | (-0.0405, 0.0495) | |
| 9 | DECIDE bid 0.61 ask 0.62 CANCEL  x ; PLACE UP 0.51x0.09 STRADDLE_COMPLETION | | | | 0.00/0.09 | (-0.0405, 0.0495) | | STRADDLE_COMPLETING  |
| 15 | DECIDE bid 0.58 ask 0.59  | | | | 0.00/0.09 | (-0.0405, 0.0495) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |
| 29 | DECIDE bid 0.53 ask 0.56  | | | | 0.00/0.09 | (-0.0405, 0.0495) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 43 | DECIDE bid 0.64 ask 0.65  | | | | 0.00/0.09 | (-0.0405, 0.0495) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |
| 63 | DECIDE bid 0.55 ask 0.56  | | | | 0.00/0.09 | (-0.0405, 0.0495) | | PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge UP:HOLD:negative_edge_not_a_hedge worst None->None |
| 69 | DECIDE bid 0.58 ask 0.59  | | | | 0.00/0.09 | (-0.0405, 0.0495) | | PAYOFF_NO_QUANTITY:HOLD:protect_locked_profit UP:HOLD:protect_locked_profit worst None->None |
