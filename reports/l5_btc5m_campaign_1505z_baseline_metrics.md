## Baseline: btc5m-campaign-20261204-1505z (rc2 99e4a7bc3)

| metric | value |
|---|---|
| windows | 24 |
| windows_traded | 24 |
| boundary_latency_mean_s | 15.03 |
| first_working_order_mean_s | 27.06 |
| first_working_order_max_s | 223.98 |
| blocked_total_s | 627.2 |
| windows_blocked | 5 |
| post_only_rejects | 120 |
| book_unusable_steps | 0 |
| active_quoting_s | 2402.0 |
| active_quoting_frac | 0.334 |
| capital_usd | 3.978800 |
| capital_utilization_vs_window_cap | 0.829 |
| maker_fills | 175 |
| taker_fills | 19 |
| submitted | 379 |
| win_win_windows | 11 |
| matched_profit_usd | 0.273473 |
| residual_pnl_usd | -0.242273 |
| venue_fees_usd | 0.0000 |
| settled_net_usd | 0.031200 |
| losing_windows | 10 |
| worst_window_usd | -0.046800 |
| unsettled_windows | [] |
| cash_evidence | {"before_utc": "2026-12-04T15:04:52.589165+00:00", "before_usd": "293.7025", "after_utc": "2026-12-04T17:16:25.051572+00:00", "after_usd": "293.7337", "delta_usd": "0.0312", "settled_sum_usd": "0.031200", "unexplained_usd": "0.000000", "credits_confirmed": true} |
| rewards_rebates | none evidenced in logs |

| window | start lat s | 1st order s | blocked s | active s | rejects | capital | UP/DN qty | fills m/t | win/win | matched | residual | fees | settled | source |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1505z | 3.56 | 4.83 | 0 | 157.8 | 7 | 0.329800 | 0.38/0.32 | 15/0 | False | 0.005058 | -0.014858 | 0.0000 | -0.009800 | VENUE_SETTLEMENT_PNL |
| 1510z | 21.58 | 25.03 | 0 | 90.7 | 15 | 0.455300 | 0.48/0.48 | 22/3 | True | 0.024700 | 0.000000 | 0.0000 | 0.024700 | VENUE_SETTLEMENT_PNL |
| 1515z | 37.85 | 223.98 | 148.7 | 20.9 | 4 | 0.052100 | 0.05/0.31 | 3/0 | False | 0.000919 | -0.003019 | 0.0000 | -0.002100 | VENUE_SETTLEMENT_PNL |
| 1520z | 8.92 | 18.64 | 0 | 75.2 | 7 | 0.399000 | 0.45/0.45 | 11/0 | True | 0.051000 | 0.000000 | 0.0000 | 0.051000 | VENUE_RESOLUTION_ARITHMETIC |
| 1525z | 30.17 | 33.07 | 0 | 173.0 | 7 | 0.238900 | 0.32/0.23 | 11/1 | False | 0.018438 | -0.027338 | 0.0000 | -0.008900 | VENUE_SETTLEMENT_PNL |
| 1530z | 20.4 | 23.87 | 163.6 | 29.5 | 3 | 0.076800 | 0.08/0.08 | 2/0 | True | 0.003200 | 0.000000 | 0.0000 | 0.003200 | VENUE_SETTLEMENT_PNL |
| 1535z | 11.55 | 20.44 | 0 | 104.0 | 6 | 0.088600 | 0.09/0.11 | 5/0 | True | 0.005364 | -0.003964 | 0.0000 | 0.001400 | VENUE_SETTLEMENT_PNL |
| 1540z | 11.65 | 15.9 | 0 | 69.1 | 11 | 0.286700 | 0.30/0.41 | 16/5 | True | 0.038359 | -0.025059 | 0.0000 | 0.013300 | VENUE_SETTLEMENT_PNL |
| 1545z | 28.26 | 31.67 | 0 | 222.9 | 0 | 0.044800 | 0.07/0 | 1/0 | False | 0.000000 | -0.044800 | 0.0000 | -0.044800 | VENUE_SETTLEMENT_PNL |
| 1550z | 6.29 | 9.08 | 0 | 190.8 | 2 | 0.045900 | 0/0.09 | 1/0 | False | 0.000000 | -0.045900 | 0.0000 | -0.045900 | VENUE_RESOLUTION_ARITHMETIC |
| 1555z | 6.3 | 9.1 | 5.9 | 148.7 | 9 | 0.269000 | 0.29/0.27 | 14/1 | True | 0.012717 | -0.011717 | 0.0000 | 0.001000 | VENUE_SETTLEMENT_PNL |
| 1600z | 24.21 | 27.65 | 168.2 | 35.9 | 3 | 0.158800 | 0.16/0.18 | 9/1 | True | 0.009600 | -0.008400 | 0.0000 | 0.001200 | VENUE_SETTLEMENT_PNL |
| 1605z | 15.74 | 18.49 | 140.8 | 31.0 | 6 | 0.172200 | 0.20/0.16 | 7/2 | False | 0.010780 | 0.017020 | 0.0000 | 0.027800 | VENUE_RESOLUTION_ARITHMETIC |
| 1610z | 16.85 | 18.98 | 0 | 8.3 | 1 | 0.053000 | 0.08/0.34 | 2/1 | True | 0.030824 | -0.003824 | 0.0000 | 0.027000 | VENUE_SETTLEMENT_PNL |
| 1615z | 7.59 | 11.91 | 0 | 36.7 | 5 | 0.080400 | 0.13/0.07 | 3/0 | False | 0.007000 | -0.017400 | 0.0000 | -0.010400 | VENUE_SETTLEMENT_PNL |
| 1620z | 10.29 | 13.14 | 0 | 171.9 | 0 | 0.046800 | 0.09/0 | 1/0 | False | 0.000000 | -0.046800 | 0.0000 | -0.046800 | VENUE_SETTLEMENT_PNL |
| 1625z | 6.93 | 9.7 | 0 | 194.4 | 3 | 0.183600 | 0.17/0.23 | 8/0 | False | 0.013504 | -0.027104 | 0.0000 | -0.013600 | VENUE_SETTLEMENT_PNL |
| 1630z | 14.23 | 18.5 | 0 | 114.8 | 1 | 0.025200 | 0.07/0 | 1/0 | False | 0.000000 | -0.025200 | 0.0000 | -0.025200 | VENUE_SETTLEMENT_PNL |
| 1635z | 6.31 | 9.11 | 0 | 187.4 | 11 | 0.163700 | 0.17/0.17 | 7/1 | True | 0.006300 | 0.000000 | 0.0000 | 0.006300 | VENUE_SETTLEMENT_PNL |
| 1640z | 16.15 | 35.06 | 0 | 10.9 | 1 | 0.042300 | 0/0.09 | 1/0 | False | 0.000000 | 0.047700 | 0.0000 | 0.047700 | VENUE_SETTLEMENT_PNL |
| 1645z | 4.95 | 9.2 | 0 | 152.4 | 6 | 0.273200 | 0.28/0.30 | 15/0 | True | 0.015380 | -0.008580 | 0.0000 | 0.006800 | VENUE_SETTLEMENT_PNL |
| 1650z | 20.47 | 23.7 | 0 | 3.7 | 2 | 0.155100 | 0.17/0.15 | 5/2 | False | 0.005500 | 0.009400 | 0.0000 | 0.014900 | VENUE_SETTLEMENT_PNL |
| 1655z | 12.69 | 15.42 | 0 | 20.2 | 7 | 0.143800 | 0.15/0.17 | 7/2 | True | 0.012412 | 0.013788 | 0.0000 | 0.026200 | VENUE_SETTLEMENT_PNL |
| 1700z | 17.8 | 22.87 | 0 | 151.8 | 3 | 0.193800 | 0.22/0.18 | 8/0 | False | 0.002418 | -0.016218 | 0.0000 | -0.013800 | VENUE_RESOLUTION_ARITHMETIC |
