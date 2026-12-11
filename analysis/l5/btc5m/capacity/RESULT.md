# BTC5m capacity report: campaign `btc5m-integ24-20261211-2110z` (partial, collected so far)

Generated offline by `scripts/l5_btc5m_capacity_report.py` (base commit e8fe8226) from Railway deploy logs of
deployment 05338ded (read-only), 21:05Z to 22:05:25Z on 2026-12-11. Twelve campaign windows:
2110z to 2205z. 2205z was still open when the logs end. No account data and no order ids appear here.

## Labels
- **SETTLED (own-oracle outcome, UNVERIFIED)**: logged fills applied to `outcome_own` from `L5_BTC5M_SETTLE_RECON`.
  The venue outcome was `UNREADABLE` in every window (`settlement_verification: UNVERIFIED`).
  For the 10 windows 2110z–2155z, the arithmetic matches the lane's own logged venue `settlement_pnl`
  (`L5_BTC5M_MIDWINDOW_SETTLEMENT`) to the cent. 2200z is computed but its venue settlement is not in the logs yet.
- **MODELLED**: worst-case payoff of the filled inventory, and all order-size scenarios.
- **NOT EXECUTABLE-PROVEN**: scenario quantity above what was observed to fill. Its only evidence is displayed depth.

## Headline (SETTLED, own-oracle outcome, UNVERIFIED; 11 closed windows; sizes are 0.01–0.2 contracts)
| arm | windows | fills | SETTLED matched | SETTLED residual | SETTLED net | logged venue settlement_pnl (10 windows) |
|---|---|---|---|---|---|---|
| ALL | 11 closed (+1 open) | 44 | +0.0731 | −0.1622 | **−0.0891** | −0.0499 |
| open_offset C | 6 | 25 | +0.0442 | −0.0457 | −0.0015 | +0.0377 |
| open_offset T | 5 closed | 19 | +0.0289 | −0.1165 | −0.0876 | −0.0876 |
| EXTEND.A CONTROL / JOIN | 6 / 5 | 25 / 19 | +0.0461 / +0.0270 | −0.0065 / −0.1557 | +0.0396 / −0.1287 | |
| COMPLETE.B CONTROL / FAST | 5 / 6 | 21 / 23 | +0.0371 / +0.0360 | −0.0065 / −0.1557 | +0.0306 / −0.1197 | |

- Matched inventory was positive in every paired window. Pair cost ranged from 0.857 to 0.993.
  The whole loss comes from residual windows: 2110z, 2125z, 2145z, 2155z and 2200z.
  2145z, 2155z and 2200z had only one side filled.
- Per-arm differences come from 5–7 windows, each of a few cents. The residual loss moves them all.
  **None is distinguishable from noise.** The cell assignment is per window, so a cell is labelled
  even in windows where that role never acted.
- Fees in the fills were 0 (all maker). Adverse-selection charge: p75 of (fill px − mid_at_fill)
  = 0.015 $/contract, from only 6 `winwin_lifecycle` fills that have a mid.

## Order-size scenarios (MODELLED; NOT EXECUTABLE-PROVEN above $0.05)
Method:
- OPEN and EXTEND orders are re-sized to $S each.
- COMPLETE orders are sized to the unmatched quantity.
- Proven quantity is at most the observed fill.
- Any extra quantity is capped at 10% of the displayed same-level queue at placement, and pays the 0.015 adverse charge.

There is no linear scaling of fills. Summed over the 11 settled windows:

| $/order | net | marginal vs observed | summed worst case | windows with display-only qty |
|---|---|---|---|---|
| 0.05 | −0.38 | −0.29 | −0.43 | 9/12 |
| 0.25 | −2.06 | −1.97 | −2.31 | 12/12 |
| 1 | −7.98 | −7.89 | −9.01 | 12/12 |
| 5 | −22.42 | −22.33 | −27.57 | 12/12 |
| 10 | −41.55 | −41.46 | −51.86 | 12/12 |
| 25 | −81.99 | −81.90 | −111.76 | 12/12 |
| 50 | −131.93 | −131.84 | −187.47 | 12/12 |

Binding limit per active window:

| order size | what binds |
|---|---|
| $0.05 | nothing in 11/12 windows |
| $0.25 | `max_window_loss_usd` (0.50) in 3, liquidity in 2 |
| $1 | `entry_cap_usd` (2.00) in 9, window loss cap in 6 |
| $5 and up | every controller cap binds, and displayed liquidity binds in 7–11/12 |

So the **controller limits bind before displayed liquidity up to about $1/order**, and both bind from $5.

The negative scenario sign comes from the residual windows. In those windows a bigger OPEN or EXTEND scales the unpaired loss. No completion evidence exists beyond what was observed.

**This is not evidence that size is profitable. It is evidence that, in this sample, size scales the residual loss.**

---
## Full generated report
# L5 BTC5m capacity report (generated, offline)

Labels: MODELLED = arithmetic on logged fills/depth; SETTLED = fills applied to an outcome (source per window: SUPPLIED file, or LOGGED_UNVERIFIED own-oracle outcome from L5_BTC5M_SETTLE_RECON); venue_pnl = logged L5_BTC5M_MIDWINDOW_SETTLEMENT settlement_pnl. NOT EXECUTABLE-PROVEN = some quantity rests only on displayed depth.

Adverse-selection charge: 0.0150 $/ct (p75 of max(0, fill px - mid_at_fill) over 6 logged fills). Depth haircut: 0.10 of displayed same-level queue.

## Per window

| window | idx | open_offset | cells OPEN/EXTEND/COMPLETE (A,B) | fills | UP qty | DOWN qty | matched | residual | pair cost | fees | worst MODELLED | outcome (src) | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl | seg_class | binding |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2110z | 254 | C | CONTROL,FAST / CONTROL,FAST / CONTROL,CONTROL | 5 | 0.09 | 0.11 | 0.09 | 0.02 DOWN | 0.9928 | 0.0000 | -0.0059 | UP (LOGGED_UNVERIFIED) | 0.0006 | -0.0065 | -0.0059 | -0.0059 | {'open': 1, 'ext_pre': 1, 'ext_dir': 3, 'ext_hedge': 1} | {'unmatched': 4, 'multiplier': 1} |
| 2115z | 255 | T | JOIN,FAST / CONTROL,CONTROL / JOIN,FAST | 4 | 0.12 | 0.12 | 0.12 | 0.00 | 0.9250 | 0.0000 | 0.0090 | DOWN (LOGGED_UNVERIFIED) | 0.0090 | 0.0000 | 0.0090 | 0.0090 | {'open': 2, 'ext_pre': 1, 'ext_dir': 2} | {'unmatched': 2} |
| 2120z | 256 | C | CONTROL,FAST / JOIN,CONTROL / CONTROL,FAST | 6 | 0.15 | 0.15 | 0.15 | 0.00 | 0.8967 | 0.0000 | 0.0155 | DOWN (LOGGED_UNVERIFIED) | 0.0155 | 0.0000 | 0.0155 | 0.0155 | {'open': 1, 'ext_pre': 1, 'ext_hedge': 1} | {'unmatched': 4, 'multiplier': 1} |
| 2125z | 257 | T | JOIN,FAST / JOIN,FAST / JOIN,FAST | 7 | 0.08 | 0.20 | 0.08 | 0.12 DOWN | 0.8568 | 0.0000 | -0.0576 | UP (LOGGED_UNVERIFIED) | 0.0115 | -0.0691 | -0.0576 | -0.0576 | {'open': 2, 'ext_dir': 3, 'ext_hedge': 1} | {'unmatched': 4, 'multiplier': 1} |
| 2130z | 258 | C | JOIN,CONTROL / CONTROL,FAST / CONTROL,CONTROL | 4 | 0.2 | 0.2 | 0.2 | 0.0 | 0.9550 | 0.0000 | 0.0090 | UP (LOGGED_UNVERIFIED) | 0.0090 | 0.0000 | 0.0090 | 0.0090 | {'open': 12, 'ext_hedge': 3} | {'unmatched': 2, 'multiplier': 3} |
| 2135z | 259 | T | CONTROL,CONTROL / CONTROL,CONTROL / JOIN,CONTROL | 4 | 0.11 | 0.11 | 0.11 | 0.00 | 0.9236 | 0.0000 | 0.0084 | DOWN (LOGGED_UNVERIFIED) | 0.0084 | 0.0000 | 0.0084 | 0.0084 | {'open': 4, 'ext_dir': 1} | {'unmatched': 2} |
| 2140z | 260 | C | JOIN,FAST / CONTROL,CONTROL / CONTROL,CONTROL | 6 | 0.14 | 0.14 | 0.14 | 0.00 | 0.8893 | 0.0000 | 0.0155 | DOWN (LOGGED_UNVERIFIED) | 0.0155 | 0.0000 | 0.0155 | 0.0155 | {'open': 4, 'ext_dir': 2} | {'unmatched': 3} |
| 2145z | 261 | T | CONTROL,FAST / JOIN,CONTROL / JOIN,FAST | 2 | 0 | 0.10 | 0 | 0.10 DOWN | - | 0.0000 | -0.0236 | UP (LOGGED_UNVERIFIED) | 0.0000 | -0.0236 | -0.0236 | -0.0236 | {'open': 1, 'ext_pre': 1} | {'unmatched': 1} |
| 2150z | 262 | C | JOIN,CONTROL / CONTROL,FAST / JOIN,CONTROL | 2 | 0.09 | 0.09 | 0.09 | 0.00 | 0.9600 | 0.0000 | 0.0036 | UP (LOGGED_UNVERIFIED) | 0.0036 | 0.0000 | 0.0036 | 0.0036 | {'open': 2} | {'unmatched': 2} |
| 2155z | 263 | T | CONTROL,CONTROL / JOIN,FAST / CONTROL,FAST | 1 | 0.07 | 0 | 0 | 0.07 UP | - | 0.0000 | -0.0238 | DOWN (LOGGED_UNVERIFIED) | 0.0000 | -0.0238 | -0.0238 | -0.0238 | {'open': 1, 'ext_pre': 3} | {'unmatched': 1} |
| 2200z | 264 | C | CONTROL,CONTROL / JOIN,CONTROL / CONTROL,FAST | 2 | 0.14 | 0 | 0 | 0.14 UP | - | 0.0000 | -0.0392 | DOWN (LOGGED_UNVERIFIED) | 0.0000 | -0.0392 | -0.0392 | - | {'open': 1, 'ext_pre': 1} | {'unmatched': 3} |
| 2205z (open) | 265 | T | CONTROL,FAST / JOIN,FAST / JOIN,FAST | 1 | 0 | 0.1 | 0 | 0.1 DOWN | - | 0.0000 | -0.0490 | unknown (NONE) | - | - | - | - | {'open': 1} | {'unmatched': 1} |

## Fills by side / role / price (MODELLED from logged fills)

- 2110z: DOWN 0.07@0.3000 [OPEN]; UP 0.07@0.6700 [COMPLETE]; DOWN 0.02@0.3800 [EXTEND]; UP 0.02@0.6500 [COMPLETE]; DOWN 0.02@0.3700 [EXTEND]
- 2115z: DOWN 0.09@0.4500 [OPEN]; UP 0.09@0.5100 [COMPLETE]; UP 0.03@0.3300 [EXTEND]; DOWN 0.03@0.4900 [COMPLETE]
- 2120z: UP 0.09@0.4400 [OPEN]; DOWN 0.09@0.4400 [COMPLETE]; UP 0.01@0.5300 [EXTEND]; DOWN 0.01@0.4500 [COMPLETE]; DOWN 0.05@0.5000 [EXTEND]; UP 0.05@0.4100 [COMPLETE]
- 2125z: UP 0.07@0.2800 [OPEN]; DOWN 0.07@0.6800 [COMPLETE]; DOWN 0.01@0.6800 [EXTEND]; UP 0.01@0.2900 [COMPLETE]; DOWN 0.01@0.6900 [EXTEND]; DOWN 0.01@0.6800 [EXTEND]; DOWN 0.1@0.4700 [EXTEND]
- 2130z: DOWN 0.1@0.5000 [OPEN]; UP 0.1@0.4600 [COMPLETE]; DOWN 0.1@0.4800 [EXTEND]; UP 0.1@0.4700 [COMPLETE]
- 2135z: UP 0.1@0.4900 [OPEN]; DOWN 0.1@0.4300 [COMPLETE]; DOWN 0.01@0.5100 [EXTEND]; UP 0.01@0.4500 [COMPLETE]
- 2140z: DOWN 0.1@0.4900 [OPEN]; UP 0.1@0.4000 [COMPLETE]; UP 0.01@0.5400 [EXTEND]; DOWN 0.01@0.4600 [COMPLETE]; UP 0.03@0.2800 [EXTEND]; DOWN 0.03@0.5700 [COMPLETE]
- 2145z: DOWN 0.06@0.2400 [OPEN]; DOWN 0.04@0.2300 [EXTEND]
- 2150z: DOWN 0.09@0.5300 [OPEN]; UP 0.09@0.4300 [COMPLETE]
- 2155z: UP 0.07@0.3400 [OPEN]
- 2200z: UP 0.08@0.3700 [OPEN]; UP 0.06@0.1600 [EXTEND]
- 2205z: DOWN 0.1@0.4900 [OPEN]

## Per arm: ALL (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| ALL | 12 | 12 | 44 | 11 | 0.0731 | -0.1622 | -0.0891 | -0.0499 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| ALL | 0.05 | -0.3818 | -0.2926 | -0.4308 | 9/12 |
| ALL | 0.25 | -2.0588 | -1.9697 | -2.3148 | 12/12 |
| ALL | 1 | -7.9768 | -7.8876 | -9.0054 | 12/12 |
| ALL | 5 | -22.4182 | -22.3292 | -27.5678 | 12/12 |
| ALL | 10 | -41.5540 | -41.4648 | -51.8595 | 12/12 |
| ALL | 25 | -81.9864 | -81.8974 | -111.7600 | 12/12 |
| ALL | 50 | -131.9284 | -131.8392 | -187.4670 | 12/12 |

## Per arm: open_offset_arm (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| C | 6 | 6 | 25 | 6 | 0.0442 | -0.0457 | -0.0015 | 0.0377 |
| T | 6 | 6 | 19 | 5 | 0.0289 | -0.1165 | -0.0876 | -0.0876 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| C | 0.05 | -0.1148 | -0.1132 | -0.1148 | 4/6 |
| C | 0.25 | -0.6684 | -0.6669 | -0.6684 | 6/6 |
| C | 1 | -2.7428 | -2.7414 | -2.7428 | 6/6 |
| C | 5 | -12.6156 | -12.6140 | -12.6156 | 6/6 |
| C | 10 | -27.6530 | -27.6514 | -27.6530 | 6/6 |
| C | 25 | -61.0265 | -61.0250 | -65.0365 | 6/6 |
| C | 50 | -115.2719 | -115.2704 | -119.2819 | 6/6 |
| T | 0.05 | -0.2670 | -0.1794 | -0.3160 | 5/6 |
| T | 0.25 | -1.3904 | -1.3028 | -1.6464 | 6/6 |
| T | 1 | -5.2339 | -5.1463 | -6.2626 | 6/6 |
| T | 5 | -9.8027 | -9.7151 | -14.9522 | 6/6 |
| T | 10 | -13.9010 | -13.8134 | -24.2066 | 6/6 |
| T | 25 | -20.9600 | -20.8724 | -46.7236 | 6/6 |
| T | 50 | -16.6564 | -16.5688 | -68.1852 | 6/6 |

## Per arm: cell:OPEN.A (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| CONTROL | 7 | 7 | 21 | 6 | 0.0245 | -0.0931 | -0.0686 | -0.0294 |
| JOIN | 5 | 5 | 23 | 5 | 0.0486 | -0.0691 | -0.0205 | -0.0205 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| CONTROL | 0.05 | -0.2941 | -0.2255 | -0.3431 | 6/7 |
| CONTROL | 0.25 | -1.4955 | -1.4269 | -1.7516 | 7/7 |
| CONTROL | 1 | -5.9977 | -5.9291 | -7.0264 | 7/7 |
| CONTROL | 5 | -25.9692 | -25.9006 | -31.1186 | 7/7 |
| CONTROL | 10 | -40.3486 | -40.2800 | -50.6542 | 7/7 |
| CONTROL | 25 | -45.6414 | -45.5728 | -75.4150 | 7/7 |
| CONTROL | 50 | -45.6414 | -45.5728 | -101.1800 | 7/7 |
| JOIN | 0.05 | -0.0876 | -0.0672 | -0.0876 | 3/5 |
| JOIN | 0.25 | -0.5633 | -0.5428 | -0.5633 | 5/5 |
| JOIN | 1 | -1.9790 | -1.9586 | -1.9790 | 5/5 |
| JOIN | 5 | 3.5509 | 3.5714 | 3.5509 | 5/5 |
| JOIN | 10 | -1.2053 | -1.1848 | -1.2053 | 5/5 |
| JOIN | 25 | -36.3451 | -36.3246 | -36.3451 | 5/5 |
| JOIN | 50 | -86.2870 | -86.2665 | -86.2870 | 5/5 |

## Per arm: cell:OPEN.B (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| CONTROL | 5 | 5 | 13 | 5 | 0.0210 | -0.0630 | -0.0420 | -0.0028 |
| FAST | 7 | 7 | 31 | 6 | 0.0521 | -0.0992 | -0.0471 | -0.0471 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| CONTROL | 0.05 | -0.1364 | -0.0943 | -0.1364 | 3/5 |
| CONTROL | 0.25 | -0.7318 | -0.6898 | -0.7318 | 5/5 |
| CONTROL | 1 | -2.9597 | -2.9177 | -2.9597 | 5/5 |
| CONTROL | 5 | -12.2252 | -12.1832 | -12.2252 | 5/5 |
| CONTROL | 10 | -25.9037 | -25.8617 | -25.9037 | 5/5 |
| CONTROL | 25 | -60.4478 | -60.4058 | -60.4478 | 5/5 |
| CONTROL | 50 | -112.2942 | -112.2522 | -112.2942 | 5/5 |
| FAST | 0.05 | -0.2454 | -0.1983 | -0.2944 | 6/7 |
| FAST | 0.25 | -1.3270 | -1.2798 | -1.5830 | 7/7 |
| FAST | 1 | -5.0170 | -4.9700 | -6.0458 | 7/7 |
| FAST | 5 | -10.1930 | -10.1460 | -15.3426 | 7/7 |
| FAST | 10 | -15.6502 | -15.6032 | -25.9558 | 7/7 |
| FAST | 25 | -21.5387 | -21.4916 | -51.3123 | 7/7 |
| FAST | 50 | -19.6342 | -19.5871 | -75.1729 | 7/7 |

## Per arm: cell:EXTEND.A (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| CONTROL | 6 | 6 | 25 | 6 | 0.0461 | -0.0065 | 0.0396 | 0.0396 |
| JOIN | 6 | 6 | 19 | 5 | 0.0270 | -0.1557 | -0.1287 | -0.0895 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| CONTROL | 0.05 | 0.0083 | -0.0313 | 0.0083 | 4/6 |
| CONTROL | 0.25 | -0.0599 | -0.0995 | -0.0599 | 6/6 |
| CONTROL | 1 | -0.3164 | -0.3560 | -0.3164 | 6/6 |
| CONTROL | 5 | -2.1786 | -2.2182 | -2.1786 | 6/6 |
| CONTROL | 10 | -13.0048 | -13.0444 | -13.0048 | 6/6 |
| CONTROL | 25 | -41.8041 | -41.8437 | -41.8041 | 6/6 |
| CONTROL | 50 | -91.7460 | -91.7856 | -91.7460 | 6/6 |
| JOIN | 0.05 | -0.3900 | -0.2614 | -0.4390 | 5/6 |
| JOIN | 0.25 | -1.9989 | -1.8702 | -2.2550 | 6/6 |
| JOIN | 1 | -7.6604 | -7.5316 | -8.6890 | 6/6 |
| JOIN | 5 | -20.2397 | -20.1110 | -25.3892 | 6/6 |
| JOIN | 10 | -28.5492 | -28.4204 | -38.8547 | 6/6 |
| JOIN | 25 | -40.1824 | -40.0536 | -69.9560 | 6/6 |
| JOIN | 50 | -40.1824 | -40.0536 | -95.7210 | 6/6 |

## Per arm: cell:EXTEND.B (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| CONTROL | 6 | 6 | 24 | 6 | 0.0484 | -0.0628 | -0.0144 | 0.0248 |
| FAST | 6 | 6 | 20 | 5 | 0.0247 | -0.0994 | -0.0747 | -0.0747 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| CONTROL | 0.05 | -0.1381 | -0.1237 | -0.1381 | 6/6 |
| CONTROL | 0.25 | -0.7858 | -0.7714 | -0.7858 | 6/6 |
| CONTROL | 1 | -3.2234 | -3.2090 | -3.2234 | 6/6 |
| CONTROL | 5 | -12.5519 | -12.5375 | -12.5519 | 6/6 |
| CONTROL | 10 | -13.4808 | -13.4664 | -13.4808 | 6/6 |
| CONTROL | 25 | -6.2014 | -6.1870 | -10.2114 | 6/6 |
| CONTROL | 50 | -4.2970 | -4.2826 | -8.3070 | 6/6 |
| FAST | 0.05 | -0.2436 | -0.1690 | -0.2926 | 3/6 |
| FAST | 0.25 | -1.2730 | -1.1982 | -1.5290 | 6/6 |
| FAST | 1 | -4.7534 | -4.6787 | -5.7821 | 6/6 |
| FAST | 5 | -9.8664 | -9.7916 | -15.0158 | 6/6 |
| FAST | 10 | -28.0732 | -27.9984 | -38.3787 | 6/6 |
| FAST | 25 | -75.7850 | -75.7103 | -101.5486 | 6/6 |
| FAST | 50 | -127.6314 | -127.5567 | -179.1601 | 6/6 |

## Per arm: cell:COMPLETE.A (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| CONTROL | 6 | 6 | 24 | 6 | 0.0406 | -0.0695 | -0.0289 | 0.0103 |
| JOIN | 6 | 6 | 20 | 5 | 0.0325 | -0.0927 | -0.0602 | -0.0602 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| CONTROL | 0.05 | -0.1706 | -0.1416 | -0.1706 | 5/6 |
| CONTROL | 0.25 | -0.9374 | -0.9086 | -0.9374 | 6/6 |
| CONTROL | 1 | -3.8071 | -3.7782 | -3.8071 | 6/6 |
| CONTROL | 5 | -17.9336 | -17.9046 | -17.9336 | 6/6 |
| CONTROL | 10 | -35.4312 | -35.4022 | -35.4312 | 6/6 |
| CONTROL | 25 | -56.4910 | -56.4621 | -60.5010 | 6/6 |
| CONTROL | 50 | -104.6706 | -104.6416 | -108.6806 | 6/6 |
| JOIN | 0.05 | -0.2112 | -0.1510 | -0.2602 | 4/6 |
| JOIN | 0.25 | -1.1214 | -1.0612 | -1.3774 | 6/6 |
| JOIN | 1 | -4.1696 | -4.1094 | -5.1984 | 6/6 |
| JOIN | 5 | -4.4847 | -4.4245 | -9.6342 | 6/6 |
| JOIN | 10 | -6.1228 | -6.0626 | -16.4284 | 6/6 |
| JOIN | 25 | -25.4954 | -25.4352 | -51.2590 | 6/6 |
| JOIN | 50 | -27.2578 | -27.1976 | -78.7865 | 6/6 |

## Per arm: cell:COMPLETE.B (inactive windows count as zero)

| arm | windows | active | fills | settled windows | SETTLED matched | SETTLED residual | SETTLED net | venue_pnl |
|---|---|---|---|---|---|---|---|---|
| CONTROL | 5 | 5 | 21 | 5 | 0.0371 | -0.0065 | 0.0306 | 0.0306 |
| FAST | 7 | 7 | 23 | 6 | 0.0360 | -0.1557 | -0.1197 | -0.0805 |

Order-size scenarios (sum over windows): SETTLED-arithmetic net with adverse charge on display-only qty; worst = sum of per-window worst-case payoff.

| arm | $/order | net | marginal net vs observed | worst (downside) | windows w/ NOT EXECUTABLE-PROVEN qty |
|---|---|---|---|---|---|
| CONTROL | 0.05 | -0.0189 | -0.0495 | -0.0189 | 3/5 |
| CONTROL | 0.25 | -0.1831 | -0.2137 | -0.1831 | 5/5 |
| CONTROL | 1 | -0.7967 | -0.8273 | -0.7967 | 5/5 |
| CONTROL | 5 | -4.7676 | -4.7982 | -4.7676 | 5/5 |
| CONTROL | 10 | -18.3108 | -18.3414 | -18.3108 | 5/5 |
| CONTROL | 25 | -54.5991 | -54.6297 | -54.5991 | 5/5 |
| CONTROL | 50 | -108.8445 | -108.8751 | -108.8445 | 5/5 |
| FAST | 0.05 | -0.3628 | -0.2432 | -0.4118 | 6/7 |
| FAST | 0.25 | -1.8757 | -1.7560 | -2.1318 | 7/7 |
| FAST | 1 | -7.1800 | -7.0604 | -8.2088 | 7/7 |
| FAST | 5 | -17.6506 | -17.5309 | -22.8001 | 7/7 |
| FAST | 10 | -23.2432 | -23.1234 | -33.5487 | 7/7 |
| FAST | 25 | -27.3874 | -27.2676 | -57.1610 | 7/7 |
| FAST | 50 | -23.0838 | -22.9642 | -78.6226 | 7/7 |

## Binding limit vs liquidity per scenario (count of active windows)

| $/order | binding counts |
|---|---|
| 0.05 | {'none': 11, 'liquidity': 1} |
| 0.25 | {'liquidity': 2, 'none': 7, 'max_window_loss_usd': 3, 'entry_cap_usd': 1} |
| 1 | {'max_window_loss_usd': 6, 'entry_cap_usd': 9, 'liquidity': 3, 'campaign_max_loss_usd': 3, 'none': 1} |
| 5 | {'max_window_loss_usd': 5, 'entry_cap_usd': 12, 'campaign_max_loss_usd': 5, 'gross_ceiling_usd': 7, 'liquidity': 7} |
| 10 | {'max_window_loss_usd': 8, 'entry_cap_usd': 12, 'campaign_max_loss_usd': 7, 'gross_ceiling_usd': 11, 'liquidity': 9} |
| 25 | {'max_window_loss_usd': 10, 'entry_cap_usd': 12, 'campaign_max_loss_usd': 9, 'gross_ceiling_usd': 11, 'liquidity': 11} |
| 50 | {'max_window_loss_usd': 10, 'entry_cap_usd': 12, 'campaign_max_loss_usd': 9, 'gross_ceiling_usd': 11, 'liquidity': 11} |
