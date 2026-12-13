.                                                                        [100%]
1 passed in 23.99s
## fill model CENTRAL
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 8 | 8 | -0.4950 | -0.0619 | -0.0619 | 0.0000 | 0.1600 | 5/8 | 0.0 | 0.0000 | -0.6550 | 0.19 | 0 | 40 | 27 | 24 | 0/0.0000 | 0/0.0000 |
| DEF_touch | 8 | 8 | -0.4150 | -0.0519 | -0.0519 | 0.0800 | 0.2400 | 5/8 | 0.0 | 0.0000 | -0.6550 | 0.18 | 0 | 33 | 20 | 17 | 2/0.4950 | 3/0.6900 |
| SR_clip10 | 8 | 8 | -0.4944 | -0.0618 | -0.0618 | 0.0006 | 0.1600 | 5/8 | 0.0 | 0.0006 | -0.6550 | 0.19 | 0 | 57 | 38 | 29 | 0/0.0000 | 0/0.0000 |
| SR_clip05 | 8 | 8 | -0.4784 | -0.0598 | -0.0598 | 0.0166 | 0.1600 | 5/8 | 0.0 | 0.0166 | -0.6550 | 0.21 | 0 | 88 | 58 | 49 | 0/0.0000 | 0/0.0000 |
| SR_clip10_q1 | 8 | 8 | -0.4919 | -0.0615 | -0.0615 | 0.0031 | 0.1600 | 5/8 | 0.0 | 0.0031 | -0.6572 | 0.19 | 0 | 62 | 35 | 28 | 0/0.0000 | 0/0.0000 |
| DEF_touch_SR_clip10 | 8 | 8 | -0.4096 | -0.0512 | -0.0512 | 0.0854 | 0.2400 | 5/8 | 0.0 | 0.0054 | -0.6515 | 0.19 | 0 | 65 | 37 | 30 | 2/0.4950 | 3/0.6900 |

## fill model PESSIMISTIC
| arm | windows | traded | net total | net/window | net/traded | vs ref | initial pair profit | initial pair completed | mean first submit s | accumulation vs hold-initial | residual | capital util | steps blocked % | submits | cancels | reprices | adverse prevented n/$ | profitable sacrificed n/$ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| D | 8 | 6 | 0.2500 | 0.0312 | 0.0417 | 0.0000 | 0.1550 | 4/8 | 0.0 | 0.0000 | 0.0950 | 0.14 | 0 | 90 | 80 | 74 | 0/0.0000 | 0/0.0000 |
| DEF_touch | 8 | 6 | 0.1350 | 0.0169 | 0.0225 | -0.1150 | 0.2400 | 5/8 | 0.0 | 0.0000 | -0.1050 | 0.15 | 0 | 77 | 66 | 61 | 1/0.2250 | 3/0.7550 |
| SR_clip10 | 8 | 6 | 0.2506 | 0.0313 | 0.0418 | 0.0006 | 0.1550 | 4/8 | 0.0 | 0.0006 | 0.0950 | 0.14 | 0 | 102 | 86 | 77 | 0/0.0000 | 0/0.0000 |
| SR_clip05 | 8 | 6 | 0.2615 | 0.0327 | 0.0436 | 0.0115 | 0.1550 | 4/8 | 0.0 | 0.0115 | 0.0950 | 0.16 | 0 | 130 | 106 | 97 | 0/0.0000 | 0/0.0000 |
| SR_clip10_q1 | 8 | 6 | 0.2545 | 0.0318 | 0.0424 | 0.0045 | 0.1550 | 4/8 | 0.0 | 0.0045 | 0.0950 | 0.14 | 0 | 108 | 86 | 77 | 0/0.0000 | 0/0.0000 |
| DEF_touch_SR_clip10 | 8 | 6 | 0.1563 | 0.0195 | 0.0260 | -0.0937 | 0.2400 | 5/8 | 0.0 | 0.0213 | -0.1010 | 0.16 | 0 | 105 | 80 | 70 | 1/0.2250 | 3/0.7550 |

Per window (CENTRAL), net by arm:
  c4-1325z: D -0.1050, DEF_touch -0.1050, SR_clip10 -0.1050, SR_clip05 -0.1050, SR_clip10_q1 -0.1050, DEF_touch_SR_clip10 -0.1050
  chop_fast: D 0.0100, DEF_touch 0.0350, SR_clip10 0.0100, SR_clip05 0.0100, SR_clip10_q1 0.0053, DEF_touch_SR_clip10 0.0352
  one_way: D -0.3250, DEF_touch -0.3250, SR_clip10 -0.3250, SR_clip05 -0.3250, SR_clip10_q1 -0.3250, DEF_touch_SR_clip10 -0.3250
  oscillating: D 0.0200, DEF_touch 0.0350, SR_clip10 0.0200, SR_clip05 0.0200, SR_clip10_q1 0.0234, DEF_touch_SR_clip10 0.0411
  synth-osc40: D 0.0500, DEF_touch 0.0650, SR_clip10 0.0502, SR_clip05 0.0601, SR_clip10_q1 0.0516, DEF_touch_SR_clip10 0.0644
  synth-osc60: D 0.0500, DEF_touch 0.0600, SR_clip10 0.0504, SR_clip05 0.0565, SR_clip10_q1 0.0523, DEF_touch_SR_clip10 0.0596
  synth-osc90_drift: D 0.0300, DEF_touch 0.0450, SR_clip10 0.0300, SR_clip05 0.0300, SR_clip10_q1 0.0305, DEF_touch_SR_clip10 0.0451
  up_trend: D -0.2250, DEF_touch -0.2250, SR_clip10 -0.2250, SR_clip05 -0.2250, SR_clip10_q1 -0.2250, DEF_touch_SR_clip10 -0.2250
