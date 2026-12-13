.                                                                        [100%]
1 passed in 10.71s
## fill model CENTRAL
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 5 | 5 | -0.6250 | -0.1250 | -0.1250 | 0.0000 | 0.0300 | 2/5 | 0.0 | 0.0000 | -0.6550 | 0.16 | 0 | 30 | 23 | 20 | 0/0.0000 | 0/0.0000 |
| R_marg15 | 5 | 5 | -0.6250 | -0.1250 | -0.1250 | 0.0000 | 0.0300 | 2/5 | 0.0 | 0.0000 | -0.6550 | 0.16 | 0 | 30 | 23 | 20 | 0/0.0000 | 0/0.0000 |
| R_marg05 | 5 | 5 | -0.6250 | -0.1250 | -0.1250 | 0.0000 | 0.0300 | 2/5 | 0.0 | 0.0000 | -0.6550 | 0.16 | 0 | 30 | 23 | 20 | 0/0.0000 | 0/0.0000 |
| R_fixed05 | 5 | 5 | -0.6250 | -0.1250 | -0.1250 | 0.0000 | 0.0300 | 2/5 | 0.0 | 0.0000 | -0.6550 | 0.16 | 0 | 30 | 23 | 20 | 0/0.0000 | 0/0.0000 |
| R_marg15_wake | 5 | 5 | -0.6250 | -0.1250 | -0.1250 | 0.0000 | 0.0300 | 2/5 | 0.0 | 0.0000 | -0.6550 | 0.16 | 0 | 30 | 23 | 20 | 0/0.0000 | 0/0.0000 |
| R_marg15_SPLIT_owner | 5 | 5 | -0.6250 | -0.1250 | -0.1250 | 0.0000 | 0.0300 | 2/5 | 0.0 | 0.0000 | -0.6550 | 0.16 | 0 | 30 | 23 | 20 | 0/0.0000 | 0/0.0000 |

## fill model PESSIMISTIC
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 5 | 3 | 0.1150 | 0.0230 | 0.0383 | 0.0000 | 0.0200 | 1/5 | 0.0 | 0.0000 | 0.0950 | 0.09 | 0 | 79 | 75 | 69 | 0/0.0000 | 0/0.0000 |
| R_marg15 | 5 | 3 | 0.1150 | 0.0230 | 0.0383 | 0.0000 | 0.0200 | 1/5 | 0.0 | 0.0000 | 0.0950 | 0.09 | 0 | 79 | 75 | 69 | 0/0.0000 | 0/0.0000 |
| R_marg05 | 5 | 3 | 0.1150 | 0.0230 | 0.0383 | 0.0000 | 0.0200 | 1/5 | 0.0 | 0.0000 | 0.0950 | 0.09 | 0 | 79 | 75 | 69 | 0/0.0000 | 0/0.0000 |
| R_fixed05 | 5 | 3 | 0.1150 | 0.0230 | 0.0383 | 0.0000 | 0.0200 | 1/5 | 0.0 | 0.0000 | 0.0950 | 0.09 | 0 | 79 | 75 | 69 | 0/0.0000 | 0/0.0000 |
| R_marg15_wake | 5 | 1 | -0.1050 | -0.0210 | -0.1050 | -0.2200 | 0.0000 | 0/5 | 0.0 | 0.0000 | -0.1050 | 0.01 | 0 | 60 | 59 | 50 | 1/0.2250 | 2/0.4450 |
| R_marg15_SPLIT_owner | 5 | 3 | 0.1150 | 0.0230 | 0.0383 | 0.0000 | 0.0200 | 1/5 | 0.0 | 0.0000 | 0.0950 | 0.09 | 0 | 79 | 75 | 69 | 0/0.0000 | 0/0.0000 |

Per window (CENTRAL), net by arm:
  c4-1325z: D -0.1050, R_marg15 -0.1050, R_marg05 -0.1050, R_fixed05 -0.1050, R_marg15_wake -0.1050, R_marg15_SPLIT_owner -0.1050
  chop_fast: D 0.0100, R_marg15 0.0100, R_marg05 0.0100, R_fixed05 0.0100, R_marg15_wake 0.0100, R_marg15_SPLIT_owner 0.0100
  one_way: D -0.3250, R_marg15 -0.3250, R_marg05 -0.3250, R_fixed05 -0.3250, R_marg15_wake -0.3250, R_marg15_SPLIT_owner -0.3250
  oscillating: D 0.0200, R_marg15 0.0200, R_marg05 0.0200, R_fixed05 0.0200, R_marg15_wake 0.0200, R_marg15_SPLIT_owner 0.0200
  up_trend: D -0.2250, R_marg15 -0.2250, R_marg05 -0.2250, R_fixed05 -0.2250, R_marg15_wake -0.2250, R_marg15_SPLIT_owner -0.2250
