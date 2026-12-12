# Arm C attribution: why floor-raising purchases helped on fcvab24 and hurt on ds/integ (2026-12-12, OFFLINE, MODELLED)

Nothing here is settled or realized. Every number is the calibrated replay (`tools/replay_abc.py`, cef0ab41 rules). The ds/integ outcomes come from the lane's own oracle, not the venue.

* **Arm C** = the profit-lock veto at retain 1.0, plus accumulation with upside_spend 0.
* At retain 1.0 the secured budget is always 0, so every C order is FLOOR_RAISING. That is identical to the live ROTATE arm C.
* **Tool:** `tools/attrib_c.py`. It is `replay_abc.sim` with instrumentation added. For every window it asserts that its B and C results equal `replay_abc`'s, and that the decomposition below adds up exactly.

## Answer in one paragraph

C's effect against B comes almost entirely from **C's own fills (ACQ)**:
* +0.0708 on fcvab24 (3 fills);
* −0.2956 on ds/integ (8 fills).

Crowding-out, capital caps and later logged fills contribute nothing on either set. The only exception is one logged order on larger24+acab24 (−0.040).

The fills were close to fair when C placed them: EV at the placement mid was +0.007 and +0.012. Both sets then show the same mechanism. **A maker bid at or below the light side's bid fills only when that side's price is falling**, so every fill is marked down at once: −0.025 on fcvab24 and −0.090 on ds/integ, with 6 of 8 ds/integ fills on the very next 5 s step.

The **sign** is set by the outcomes after the fill:
* On fcvab24 the C side won 3 times out of 3. The fill-time mids implied about 2.0 wins. The result was +0.089, about +1.3 sd.
* On ds/integ it won 3 times out of 8. The fill-time mids implied about 4.4 wins. The result was −0.218, about −1.4 sd.

Neither set is distinguishable from zero on its own.

Every C fill **raised the worst-case floor**: +0.071 and +0.374 in total. Floor-raising does exactly what it says. It swaps upside on the heavy outcome for a higher minimum. That swap is not profit, and the average pair cost it locked was above 1 (1.045 and 1.042).

## 1. Exact decomposition of net(C) − net(B), settled $ (MODELLED)

* **ACQ:** C's own fills, each valued at q·(1[side wins] − px). The maker fee is 0.
* **DISP:** logged orders admitted differently in B and C *before* C's first fill in the window. The only way to cause that is C's resting order, through its worst-case reservation in the veto. This is the crowding-out channel.
* **SUBS:** the same difference for logged orders placed *at or after* C's first fill. Here C's inventory changes the veto's verdict on what the logged controller did next.
* ACQ + DISP + SUBS = C − B, asserted per window.


| set | windows | C - B | ACQ (C's own fills) | DISP (crowding-out, before C's 1st fill) | SUBS (logged after C's 1st fill) | logged orders changed (disp/subs) |
|---|---|---|---|---|---|---|
| fcvab24 (PRIMARY, venue) | 23 | +0.0708 | +0.0708 | +0.0000 | +0.0000 | 0/0 |
| larger24+acab24 (venue) | 38 | -0.0328 | +0.0072 | +0.0000 | -0.0400 | 0/1 |
| ds/integ: dsab24+dsob24x2+integ24 (own-oracle) | 84 | -0.2956 | -0.2956 | +0.0000 | +0.0000 | 0/0 |


* **Displaced orders: none.**
  * Across 145 windows, C's resting order never caused the veto to refuse a logged order, and never let through one that B refused.
  * No C proposal was blocked by the 2-resting-order bound or by the 2.00 exposure cap.
* **Subsequent fills: nothing on ds/integ.**
  * The hypothesis that DYN_SIZE replenishment after C's fills made things worse is **not supported by the replay**.
  * One limit applies. The replay keeps the logged decision tape fixed, so the logged controller cannot *react* to C's inventory. It can only be vetoed differently.
  * In live, the baseline controller would see C's fill: its Win-Win and completion logic read inventory. So this channel is **not measurable offline**. A live C arm would expose it.
  * On larger24+acab24, one logged order placed after C's fill was admitted in C but refused in B. It lost −0.040.

## 2. Trigger frequency, capacity and capital constraints


| set | decisions/window | orders/window | % windows with a decision | % windows with an order | kept | replaced/cancelled | blocked: resting bound | blocked: exposure cap | size clipped by 0.20 cap |
|---|---|---|---|---|---|---|---|---|---|
| fcvab24 (PRIMARY, venue) | 0.48 | 0.17 | 17% | 17% | 7 | 0 | 0 | 0 | 0 |
| larger24+acab24 (venue) | 0.47 | 0.08 | 5% | 5% | 14 | 1 | 0 | 0 | 0 |
| ds/integ: dsab24+dsob24x2+integ24 (own-oracle) | 0.70 | 0.20 | 12% | 12% | 35 | 7 | 0 | 0 | 0 |


* **How to read the columns:**
  * "decisions" are steps where `propose` returned an order, including repeats of an order already resting ("kept").
  * "orders" are new placements.
  * C fires in a minority of windows: 17%, 5% and 12% of windows.
* **Capital constraints: none bound.**
  * The resting-order bound and the exposure cap never blocked a proposal.
  * No order was sized by the 0.20 max-downside or 0.40 unmatched cap. Every size was the light-side gap.

## 3. Acquisition economics and adverse selection


| set | C fills | qty | $ deployed | avg px | avg pair cost (px + other side's avg) | floor change at fill (sum) | C side won | settled value | EV at placement mid | markout at fill mid | fills on next STEP after placement |
|---|---|---|---|---|---|---|---|---|---|---|---|
| fcvab24 (PRIMARY, venue) | 3 | 0.31 | 0.2392 | 0.772 | 1.045 | +0.0708 | 3/3 | +0.0708 | +0.0070 | -0.0184 | 1/3 |
| larger24+acab24 (venue) | 1 | 0.01 | 0.0028 | 0.280 | 0.790 | +0.0072 | 1/1 | +0.0072 | +0.0000 | -0.0006 | 1/1 |
| ds/integ: dsab24+dsob24x2+integ24 (own-oracle) | 8 | 0.83 | 0.4556 | 0.549 | 1.042 | +0.3744 | 3/8 | -0.2956 | +0.0122 | -0.0776 | 6/8 |


ACQ splits as **EV at placement + mid drift from placement to fill + outcome against the fill-time mid**:

| set | ACQ | EV at placement | drift to fill (adverse selection) | outcome vs fill mid | outcome sd (Σ q²p(1−p))^½ | C side wins: actual / implied |
|---|---|---|---|---|---|---|
| fcvab24 | +0.0708 | +0.0070 | −0.0254 | +0.0892 (≈ +1.3 sd) | 0.069 | 3 / 2.0 |
| larger24+acab24 | +0.0072 | +0.0000 | −0.0006 | +0.0078 | – | 1 / 0.2 |
| ds/integ | −0.2956 | +0.0122 | −0.0898 | −0.2180 (≈ −1.4 sd) | 0.158 | 3 / 4.4 |

* **Price against lot cost.** The average pair cost (px + the other side's average cost) was **1.045** on fcvab24 and **1.042** on ds/integ.
  * The purchases did not lock cheap pairs.
  * They raised the floor by rebalancing an inventory whose heavy side had a surplus. That is a hedge, so its settled value depends on the outcome:
    * light side wins: +q(1 − px);
    * heavy side wins: −q·px.
* **Floor change.** Every fill raised the filled floor: +0.0708 in total on fcvab24 and +0.3744 on ds/integ.
  * On fcvab24 the light side always won, so the settled value equals the floor gain.
  * On ds/integ the heavy side won 5 times out of 8, so the same mechanism cost −q·px on those fills.
* **Adverse selection is consistent, not set-specific.** Both sets fill on a falling light-side mid.
  * ds/integ was worse: −0.090 against −0.025, and 6 of 8 fills came on the next step.
  * That fits the DYN_SIZE campaigns' larger and faster-moving positions: the ds/integ fill-time mid fell 0.03–0.22 from placement.
* **The +0.071 against −0.296 difference is ≈ 0.37.**
  * The outcome terms alone account for 0.307 of it, at about 1.8 combined sd.
  * The extra adverse selection accounts for 0.064.
* **Conclusion: no evidence that floor-raising purchases have positive expected settled value.**
  * Their expected effect is negative by about their adverse-selection markdown, which is about −0.008 to −0.011 per fill on the two main sets.
  * Their realised effect is dominated by which side won.

## 4. Incremental matched contracts, secured profit and capital utilisation


| set | added matched contracts | end filled floor C - B (sum) | peak exposure B / C (mean of window peaks) | avg exposure B / C | capital-time B / C $·s/window |
|---|---|---|---|---|---|
| fcvab24 (PRIMARY, venue) | +0.31 | +0.0708 | 0.165 / 0.177 | 0.109 / 0.113 | 21.0 / 21.8 |
| larger24+acab24 (venue) | +0.00 | +0.0072 | 0.138 / 0.138 | 0.096 / 0.096 | 18.1 / 18.1 |
| ds/integ: dsab24+dsob24x2+integ24 (own-oracle) | +0.83 | +0.3744 | 0.242 / 0.248 | 0.149 / 0.151 | 26.6 / 27.0 |


* **Incremental secured profit**, meaning the end-of-window filled floor of C minus B summed over windows: +0.071, +0.007 and +0.374.
  * This is worst-case improvement, not P&L.
  * On ds/integ it bought +0.374 of floor and settled −0.296.
* **Capital:** C raises the mean peak exposure by about 0.01 at most, and capital-time by about 2–4%.

## 5. Replay assumptions


| set | C - B: touch | C - B: 1 tick through (base) | C - B: 2 ticks through | ACQ: touch / base / 2 ticks |
|---|---|---|---|---|
| fcvab24 (PRIMARY, venue) | +0.0708 | +0.0708 | +0.0708 | +0.0708 / +0.0708 / +0.0708 |
| larger24+acab24 (venue) | -0.0328 | -0.0328 | -0.0328 | +0.0072 / +0.0072 / +0.0072 |
| ds/integ: dsab24+dsob24x2+integ24 (own-oracle) | -0.3058 | -0.2956 | -0.3118 | -0.3058 / -0.2956 / -0.3118 |


* **Fill-through rule.** Changing only the new orders' rule (touch, 1 tick through or 2 ticks through) moves ds/integ by about ±0.01 and leaves fcvab24 unchanged. The sign does not depend on it.
* **Missing queue position.** A maker bid at the light side's bid would in reality sit behind earlier orders at that price.
  * Both "touch" and "through" assume it fills whenever the price is crossed, which **flatters fill frequency**.
  * Because these fills are adverse (the price is falling), it also exposes C to fills it might not have received at all.
  * Without queue data the net direction is ambiguous. The fills that would be lost are mostly the sharpest-move fills, which were the worst on ds/integ.
* **No intra-step fills (5 s samples).**
  * 8 of the 12 fills land on the step right after placement. This is the most sample-sensitive part of the replay.
  * Intra-step fills would only add more fills on the same falling moves.
* **Fixed logged tape.**
  * The controller's reaction to C's inventory is not modelled (section 1). That is the largest unmodelled channel.
  * The overall replay gap (live tape − A) is +0.017 to +0.021 per window, uncorrected (RESULT.md §5). C − B is −0.0035/window on ds/integ and +0.0031/window on fcvab24, so both are well inside that gap.
* **Outcomes.** ds/integ uses own-oracle outcomes, not venue settlement prices.

## 6. Per C fill


| set | window | side | qty | px | pair cost | floor change | side won | settled value | t (s) | steps after placement | side mid at placement | side mid at fill |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fcvab24 | 2026-12-11-0610z | DOWN | 0.14 | 0.96 | 1.026 | +0.0056 | Y | +0.0056 | 246 | 2 | 0.965 | 0.945 |
| fcvab24 | 2026-12-11-0635z | UP | 0.10 | 0.60 | 1.110 | +0.0400 | Y | +0.0400 | 149 | 1 | 0.625 | 0.545 |
| fcvab24 | 2026-12-11-0720z | UP | 0.07 | 0.64 | 0.990 | +0.0252 | Y | +0.0252 | 96 | 3 | 0.695 | 0.485 |
| larger24+acab24 | 2026-12-11-0025z | UP | 0.01 | 0.28 | 0.790 | +0.0072 | Y | +0.0072 | 54 | 1 | 0.285 | 0.225 |
| ds/integ: | 2026-12-11-1510z | DOWN | 0.10 | 0.38 | 0.891 | +0.0620 | N | -0.0380 | 184 | 1 | 0.385 | 0.340 |
| ds/integ: | 2026-12-11-1605z | DOWN | 0.06 | 0.81 | 1.192 | +0.0114 | N | -0.0486 | 163 | 1 | 0.815 | 0.785 |
| ds/integ: | 2026-12-11-1715z | UP | 0.24 | 0.31 | 0.940 | +0.1656 | N | -0.0744 | 183 | 1 | 0.320 | 0.225 |
| ds/integ: | 2026-12-11-1735z | DOWN | 0.18 | 0.73 | 1.277 | +0.0486 | N | -0.1314 | 269 | 1 | 0.735 | 0.520 |
| ds/integ: | 2026-12-11-1745z | UP | 0.06 | 0.63 | 1.004 | +0.0222 | Y | +0.0222 | 176 | 1 | 0.635 | 0.505 |
| ds/integ: | 2026-12-11-1910z | DOWN | 0.04 | 0.78 | 0.972 | +0.0088 | Y | +0.0088 | 115 | 1 | 0.815 | 0.755 |
| ds/integ: | 2026-12-11-1950z | DOWN | 0.06 | 0.73 | 1.006 | +0.0162 | Y | +0.0162 | 112 | 2 | 0.755 | 0.715 |
| ds/integ: | 2026-12-11-2150z | DOWN | 0.09 | 0.56 | 0.995 | +0.0396 | N | -0.0504 | 172 | 6 | 0.615 | 0.510 |

## Consequence for the live A/B/C rotation

* C's floor-raising order is a hedge with a small negative expected value at the fill (adverse selection) and a variance-dominated realised value.
* Only settled live windows can show whether the secured floor it buys is worth that, and what the live controller does after a C fill (the unmodelled channel).
* That is the purpose of the ROTATE arm, run at the existing caps with UPSIDE_SPEND impossible. It does not establish an accumulation rule.

## Reproduce

```
python3 analysis/l5/btc5m/profit_lock/tools/attrib_c.py analysis/l5/btc5m/profit_lock/venue_settled_61.tsv <scratch>/sanitized
```
