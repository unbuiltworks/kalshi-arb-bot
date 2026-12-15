# Today 14:00-14:20Z (e652c6f5, C99_1400 settings): every opening opportunity, first refusing gate

Derived from STEP lines (regress_in/). No order ids, balances or account data. `dec->step-end` = STEP `utc` minus `decision_utc` (upper bound of decision->pre-send read). `auth updates in gap` = authenticated book counter at step end minus at decision (same socket, same market). Steps after open_by (t>60 s) with no opening are omitted except the first.

| window | t_in_window_s | decision book UP b/a (upd#, age s) | want UP/DOWN | dec->step-end s | auth updates in gap | fresh own-side at presend | post-step book UP b/a | first refusing gate |
|---|---|---|---|---|---|---|---|---|
| 1400z | 4.24 | 0.4600/0.4700 (34, 0.012) | UP@0.44 DOWN@0.51 | 2.74 | 27 | UP WOULD_CROSS px 0.44 >= own ask 0.4400; DOWN TOUCH_MOVED own bid 0.5300->0.5600 | 0.4300/0.4400 | PRESEND (pair withheld: OPEN_PAIR_PREVALIDATE both-or-neither) |
| 1400z | 12.18 | 0.4600/0.4700 (111, 0.021) | UP@0.44 DOWN@0.51 | 1.30 | 13 | UP TOUCH_MOVED own bid 0.4600->0.5000; DOWN WOULD_CROSS px 0.51 >= own ask 0.5000 | 0.5000/0.5100 | PRESEND (pair withheld: OPEN_PAIR_PREVALIDATE both-or-neither) |
| 1400z | 18.69 | 0.5000/0.5100 (176, 0.075) | UP@0.48 DOWN@0.47 | 1.36 | 13 | UP TOUCH_MOVED own bid 0.5000->0.4800; DOWN PRESEND_SIBLING_STALE | 0.4500/0.4700 | PRESEND (pair withheld: OPEN_PAIR_PREVALIDATE both-or-neither) |
| 1400z | 25.36 | 0.3100/0.3200 (241, 0.066) | - | 0.34 | 3 | - | 0.3100/0.3200 | OUTSIDE_OPEN_BAND |
| 1400z | 30.97 | 0.2600/0.2700 (295, 0.055) | - | 0.37 | 4 | - | 0.2400/0.2500 | OUTSIDE_OPEN_BAND |
| 1400z | 36.54 | 0.1900/0.2000 (351, 0.03) | - | 0.26 | 2 | - | 0.1900/0.2000 | OUTSIDE_OPEN_BAND |
| 1400z | 42.04 | 0.1800/0.1900 (405, 0.009) | - | 0.23 | 1 | - | 0.1800/0.1900 | OUTSIDE_OPEN_BAND |
| 1400z | 47.47 | 0.2100/0.2200 (458, 0.039) | - | 0.68 | 6 | - | 0.2000/0.2100 | OUTSIDE_OPEN_BAND |
| 1400z | 53.31 | 0.1700/0.1800 (516, 0.002) | - | 0.23 | 1 | - | 0.1700/0.1800 | OUTSIDE_OPEN_BAND |
| 1400z | 58.7 | 0.2000/0.2100 (568, 0.031) | - | 0.22 | 2 | - | 0.1900/0.2100 | OUTSIDE_OPEN_BAND |
| 1400z | 64.1 | 0.2400/0.2500 (621, 0.04) | - | 0.23 | 2 | - | 0.2300/0.2500 | ['OPEN_PAST_OPEN_BY'] |
| 1405z | 4.16 | 0.4500/0.4700 (34, 0.047) | UP@0.44 DOWN@0.52 | 2.76 | 28 | UP TOUCH_MOVED own bid 0.4500->0.5700; DOWN WOULD_CROSS px 0.52 >= own ask 0.4300 | 0.5700/0.5800 | PRESEND (pair withheld: OPEN_PAIR_PREVALIDATE both-or-neither) |
| 1405z | 12.08 | 0.6300/0.6400 (112, 0.015) | - | 0.29 | 2 | - | 0.6300/0.6400 | OUTSIDE_OPEN_BAND |
| 1405z | 17.54 | 0.6000/0.6100 (166, 0.004) | - | 0.23 | 1 | - | 0.6000/0.6100 | OUTSIDE_OPEN_BAND |
| 1405z | 22.98 | 0.6800/0.6900 (220, 0.062) | - | 0.23 | 2 | - | 0.6700/0.6800 | OUTSIDE_OPEN_BAND |
| 1405z | 28.38 | 0.6500/0.6600 (273, 0.022) | - | 0.28 | 3 | - | 0.6500/0.6600 | OUTSIDE_OPEN_BAND |
| 1405z | 33.84 | 0.6300/0.6400 (326, 0.077) | - | 0.96 | 10 | - | 0.6400/0.6600 | OUTSIDE_OPEN_BAND |
| 1405z | 39.95 | 0.5900/0.6100 (386, 0.005) | UP@0.58 DOWN@0.38 | 1.65 | 16 | UP TOUCH_MOVED own bid 0.5900->0.6400; DOWN WOULD_CROSS px 0.38 >= own ask 0.3600 | 0.6500/0.6700 | PRESEND (pair withheld: OPEN_PAIR_PREVALIDATE both-or-neither) |
| 1405z | 46.76 | 0.7200/0.7400 (452, 0.085) | - | 0.29 | 3 | - | 0.7000/0.7200 | OUTSIDE_OPEN_BAND |
| 1405z | 52.22 | 0.7500/0.7700 (507, 0.087) | - | 0.23 | 2 | - | 0.7600/0.7700 | OUTSIDE_OPEN_BAND |
| 1405z | 57.66 | 0.7700/0.7800 (560, 0.037) | - | 0.26 | 2 | - | 0.7700/0.7800 | OUTSIDE_OPEN_BAND |
| 1405z | 63.12 | 0.7700/0.7900 (613, 0.011) | - | 0.24 | 3 | - | 0.7700/0.7800 | ['OPEN_PAST_OPEN_BY'] |
| 1410z | 4.04 | 0.2000/0.2300 (32, 0.005) | - | 0.25 | 1 | - | 0.2000/0.2100 | OUTSIDE_OPEN_BAND |
| 1410z | 9.46 | 0.2300/0.2400 (80, 0.026) | - | 0.68 | 6 | - | 0.2200/0.2300 | OUTSIDE_OPEN_BAND |
| 1410z | 15.31 | 0.1500/0.1600 (137, 0.004) | - | 0.21 | 1 | - | 0.1400/0.1500 | OUTSIDE_OPEN_BAND |
| 1410z | 20.66 | 0.1600/0.1800 (189, 0.01) | - | 0.24 | 2 | - | 0.1700/0.1800 | OUTSIDE_OPEN_BAND |
| 1410z | 26.05 | 0.1700/0.1800 (239, 0.02) | - | 0.21 | 1 | - | 0.1700/0.1800 | OUTSIDE_OPEN_BAND |
| 1410z | 31.43 | 0.1100/0.1200 (291, 0.019) | - | 0.33 | 3 | - | 0.1100/0.1200 | OUTSIDE_OPEN_BAND |
| 1410z | 36.91 | 0.0500/0.0600 (347, 0.009) | - | 0.75 | 7 | - | 0.0500/0.0600 | OUTSIDE_OPEN_BAND |
| 1410z | 42.83 | 0.0800/0.0900 (405, 0.04) | - | 0.27 | 3 | - | 0.0800/0.0900 | OUTSIDE_OPEN_BAND |
| 1410z | 48.27 | 0.1100/0.1200 (459, 0.022) | - | 0.28 | 2 | - | 0.1100/0.1200 | OUTSIDE_OPEN_BAND |
| 1410z | 53.73 | 0.0900/0.1000 (513, 0.071) | - | 0.25 | 3 | - | 0.0800/0.0900 | OUTSIDE_OPEN_BAND |
| 1410z | 59.24 | 0.0800/0.0900 (567, 0.054) | - | 0.22 | 2 | - | 0.0800/0.0900 | OUTSIDE_OPEN_BAND |
| 1410z | 64.66 | 0.0600/0.0700 (619, 0.061) | - | 0.20 | 2 | - | 0.0600/0.0700 | ['OPEN_PAST_OPEN_BY'] |
| 1415z | 4.12 | 0.5300/0.5500 (32, 0.035) | UP@0.52 DOWN@0.44 | 2.73 | 26 | UP TOUCH_MOVED own bid 0.5300->0.6100; DOWN WOULD_CROSS px 0.44 >= own ask 0.3900 | 0.6300/0.6400 | PRESEND (pair withheld: OPEN_PAIR_PREVALIDATE both-or-neither) |
