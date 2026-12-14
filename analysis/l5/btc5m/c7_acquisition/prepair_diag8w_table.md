.                                                                        [100%]
1 passed in 19.29s
## fill model CENTRAL
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 8 | 8 | -0.4950 | -0.0619 | -0.0619 | 0.0000 | 0.1600 | 5/8 | 0.0 | 0.0000 | -0.6550 | 0.19 | 0 | 40 | 27 | 24 | 0/0.0000 | 0/0.0000 |
| PRE_a035 | 8 | 8 | -0.7701 | -0.0963 | -0.0963 | -0.2751 | 0.1523 | 5/8 | 0.0 | -0.2016 | -0.9421 | 0.25 | 0 | 90 | 49 | 38 | 0/0.0000 | 2/0.4150 |
| PRE_a050 | 8 | 8 | -0.7903 | -0.0988 | -0.0988 | -0.2953 | 0.1538 | 5/8 | 0.0 | -0.2233 | -0.9638 | 0.25 | 0 | 87 | 46 | 36 | 0/0.0000 | 2/0.4150 |

## fill model PESSIMISTIC
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 8 | 6 | 0.2500 | 0.0312 | 0.0417 | 0.0000 | 0.1550 | 4/8 | 0.0 | 0.0000 | 0.0950 | 0.14 | 0 | 90 | 80 | 74 | 0/0.0000 | 0/0.0000 |
| PRE_a035 | 8 | 6 | 0.1800 | 0.0225 | 0.0300 | -0.0700 | 0.1405 | 4/8 | 0.0 | -0.0555 | 0.0395 | 0.17 | 0 | 106 | 89 | 78 | 0/0.0000 | 1/0.2350 |
| PRE_a050 | 8 | 6 | 0.1725 | 0.0216 | 0.0288 | -0.0775 | 0.1405 | 4/8 | 0.0 | -0.0630 | 0.0320 | 0.17 | 0 | 106 | 89 | 78 | 0/0.0000 | 1/0.2350 |

Per window (CENTRAL), net by arm:
  c4-1325z: D -0.1050, PRE_a035 -0.1710, PRE_a050 -0.1950
  chop_fast: D 0.0100, PRE_a035 0.0100, PRE_a050 0.0100
  one_way: D -0.3250, PRE_a035 -0.3742, PRE_a050 -0.3719
  oscillating: D 0.0200, PRE_a035 0.0160, PRE_a050 0.0175
  synth-osc40: D 0.0500, PRE_a035 0.0500, PRE_a050 0.0500
  synth-osc60: D 0.0500, PRE_a035 0.0755, PRE_a050 0.0755
  synth-osc90_drift: D 0.0300, PRE_a035 0.0205, PRE_a050 0.0205
  up_trend: D -0.2250, PRE_a035 -0.3969, PRE_a050 -0.3969
