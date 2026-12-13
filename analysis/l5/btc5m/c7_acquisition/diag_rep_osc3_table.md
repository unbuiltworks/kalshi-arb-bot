.                                                                        [100%]
1 passed in 7.96s
## fill model CENTRAL
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 3 | 3 | 0.1300 | 0.0433 | 0.0433 | 0.0000 | 0.1300 | 3/3 | 0.0 | 0.0000 | 0.0000 | 0.23 | 0 | 10 | 4 | 4 | 0/0.0000 | 0/0.0000 |
| R_marg15 | 3 | 3 | 0.1535 | 0.0512 | 0.0512 | 0.0235 | 0.1300 | 3/3 | 0.0 | 0.0235 | 0.0000 | 0.34 | 0 | 45 | 11 | 11 | 0/0.0000 | 0/0.0000 |
| R_marg05 | 3 | 3 | 0.1531 | 0.0510 | 0.0510 | 0.0231 | 0.1300 | 3/3 | 0.0 | 0.0231 | 0.0000 | 0.33 | 0 | 45 | 11 | 11 | 0/0.0000 | 0/0.0000 |
| R_fixed05 | 3 | 3 | 0.1370 | 0.0457 | 0.0457 | 0.0070 | 0.1300 | 3/3 | 0.0 | 0.0070 | -0.0000 | 0.29 | 0 | 24 | 4 | 4 | 0/0.0000 | 0/0.0000 |
| R_marg15_wake | 3 | 3 | 0.1440 | 0.0480 | 0.0480 | 0.0140 | 0.1300 | 3/3 | 0.0 | 0.0140 | 0.0000 | 0.34 | 0 | 39 | 5 | 5 | 0/0.0000 | 0/0.0000 |
| R_marg15_SPLIT_owner | 3 | 3 | 0.2095 | 0.0698 | 0.0698 | 0.0795 | 0.1300 | 3/3 | 0.0 | 0.0795 | 0.0000 | 0.54 | 0 | 44 | 12 | 11 | 0/0.0000 | 0/0.0000 |

## fill model PESSIMISTIC
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 3 | 3 | 0.1350 | 0.0450 | 0.0450 | 0.0000 | 0.1350 | 3/3 | 0.0 | 0.0000 | 0.0000 | 0.23 | 0 | 11 | 5 | 5 | 0/0.0000 | 0/0.0000 |
| R_marg15 | 3 | 3 | 0.1585 | 0.0528 | 0.0528 | 0.0235 | 0.1350 | 3/3 | 0.0 | 0.0235 | 0.0000 | 0.34 | 0 | 46 | 12 | 12 | 0/0.0000 | 0/0.0000 |
| R_marg05 | 3 | 3 | 0.1581 | 0.0527 | 0.0527 | 0.0231 | 0.1350 | 3/3 | 0.0 | 0.0231 | 0.0000 | 0.33 | 0 | 46 | 12 | 12 | 0/0.0000 | 0/0.0000 |
| R_fixed05 | 3 | 3 | 0.1420 | 0.0473 | 0.0473 | 0.0070 | 0.1350 | 3/3 | 0.0 | 0.0070 | -0.0000 | 0.28 | 0 | 25 | 5 | 5 | 0/0.0000 | 0/0.0000 |
| R_marg15_wake | 3 | 1 | 0.0100 | 0.0033 | 0.0100 | -0.1250 | 0.0100 | 1/3 | 0.0 | 0.0000 | 0.0000 | 0.08 | 0 | 30 | 28 | 24 | 3/0.6500 | 3/0.7850 |
| R_marg15_SPLIT_owner | 3 | 3 | 0.2382 | 0.0794 | 0.0794 | 0.1032 | 0.1350 | 3/3 | 0.0 | 0.1032 | 0.0000 | 0.58 | 0 | 49 | 13 | 13 | 0/0.0000 | 0/0.0000 |

Per window (CENTRAL), net by arm:
  synth-osc40: D 0.0500, R_marg15 0.0644, R_marg05 0.0640, R_fixed05 0.0540, R_marg15_wake 0.0578, R_marg15_SPLIT_owner 0.0965
  synth-osc60: D 0.0500, R_marg15 0.0591, R_marg05 0.0591, R_fixed05 0.0530, R_marg15_wake 0.0562, R_marg15_SPLIT_owner 0.0830
  synth-osc90_drift: D 0.0300, R_marg15 0.0300, R_marg05 0.0300, R_fixed05 0.0300, R_marg15_wake 0.0300, R_marg15_SPLIT_owner 0.0300
