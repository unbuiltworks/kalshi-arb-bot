# BTC5m core acquisition and component study

**Everything here is SIMULATED: an offline census and a controller replay on 91 recorded windows of one night
(2026-12-10 23:25Z to 2026-12-11 06:55Z). No live parity, no venue evidence, nothing realized.** Analysis only: no
`src/` change, no configuration change, C104 is not affected. Arms and the reading rule were written into
`PREREG.md` (addenda 1 and 2) before any result of this study existed. One fidelity change was made after the first
run and applies to every arm alike: taker decisions are taken on the controller's 5 s step (the first run decided
every second; that version is kept as sensitivity table T4).

## Answers

1. **Does more reliable two-sided acquisition offset the extra taker cost on this night? No.** No method beats
   today's maker/maker opening by more than 1 se in either fill model, and most are worse. Per 91 windows against
   baseline A (REAL execution, THROUGH / QUEUE):

   | method | two-sided of 71 | mean all-in pair | net per 91 (se) | diff vs A (se) | worst window |
   |---|---|---|---|---|---|
   | A maker/maker, recovery cap 0.98 (today) | 61 / 62 | 95.2c | -1.010 (0.79) / -0.780 (0.77) | - | -0.285 |
   | B taker both at t0 | 71 / 71 | 107.4c | -2.625 (0.15) / -2.625 (0.15) | -1.615 (0.79) / -1.845 (0.77) | -0.045 |
   | C maker first, taker the other, cap 1.02 | 63 / 63 | 97.7c | -1.275 (0.71) / -1.250 (0.71) | -0.265 (0.36) / -0.470 (0.29) | -0.285 |
   | C cap 1.06 | 64 / 64 | 101.1c | -2.085 (0.64) / -2.035 (0.64) | -1.075 (0.47) / -1.255 (0.42) | -0.285 |
   | C no cap | 71 / 71 | 104.2c | -1.505 (0.29) / -1.455 (0.29) | -0.495 (0.70) / -0.675 (0.67) | -0.115 |
   | D maker both 20 s, then taker what is unfilled, no cap | 71 / 71 | 103.0c / 102.6c | -1.055 (0.47) / -0.935 (0.47) | -0.045 (0.64) / -0.155 (0.63) | -0.155 |
   | E taker the cheaper leg at t0, maker the other 20 s | 71 / 71 | 105.3c / 104.9c | -1.875 (0.39) / -1.755 (0.37) | -0.865 (0.82) / -0.975 (0.81) | -0.170 |

   The best guaranteed-two-sided method (D, 20 s, no cap) lands at break-even with today's opening: it removes all
   10 one-legged cores (about +2.5) and pays about the same back in taker premiums. What it changes is the spread of
   outcomes, not the mean: worst window -0.155 instead of -0.285, se 0.47 instead of 0.79.

2. **Maximum justified initial acquisition cost: about 1.02 to 1.03 all-in per pair, averaged over all cores.**
   That is the cost at which a core that is always two-sided equals today's opening over the night
   (1.020-1.028 census; 1.026-1.033 from the controller replay with 1 s latency). A single completion can be worth
   far more than that after an adverse fill (every one-legged core lost its whole cost, so on this night completing
   beat not completing up to 1.50), but the premium has to be paid on every core that needs it, not only on the ones
   that would have lost.

3. **Accumulation does not fund a premium above that.** The measured accumulation value is zero to negative in the
   real controller and not distinguishable from zero in the continuous-quoting model:

   | component, on top of the core | whole-night contribution (se) | sign stable across fill models? |
   |---|---|---|
   | C1 planner default (real controller, cap 0.98) | -0.320 (0.14) / -0.342 (0.15) with 1 s latency; +0.091 (0.08) / +0.109 (0.08) standard | no |
   | C2 planner, risk budget 0.05 (C104 setting) | -0.588 (0.34) / -0.807 (0.34); +0.189 (0.24) / +0.164 (0.24) | no |
   | C3 planner at its parameter bounds (budget 0.40, clip 0.50, 20 adds) | -1.458 (0.87) / -1.881 (0.88); +0.161 (0.52) / -0.106 (0.53) | no |
   | C4 continuous two-sided quoting, k = 2, clip 0.50, limits only (model) | -0.305 (2.37) / -0.335 (2.37) | yes, both near zero |
   | C4, all 72 arms per fill model | from -3.16 to +0.55 THROUGH; from -2.72 to +1.10 QUEUE; none positive by more than 1 se | - |
   | C5 = C4 + selective taker at 0.98 / 1.00 / 1.02 (k = 2, clip 0.50, limits only) | -0.799 / -0.534 / -0.464 (2.4) | taker does not help |

   **No combination is net positive.** All 288 quoting arms (core + quoting, with and without taker, both fill
   models, 71 or 91 windows) have a negative whole-night net; the best is -1.53 (2.29), which is 0.7 se below zero,
   and the typical arm is 1 to 2 se below zero. With the core placed in every window (ALL91) every arm's
   accumulation is negative (-0.26 to -5.2).

4. **Smallest change a later release would need: none is justified by net.** If the owner wants the reliability for
   its lower variance, the shape is D (maker both about 20 s, then taker the unfilled leg or legs) and it needs
   three things, none implemented here and each an owner decision:
   - the opening recovery cap raised above the approved 0.98. `L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP` admits up to 1.12;
     completing every core on this night needed up to 1.31, so full coverage also needs the code bound moved;
   - the max loss per order of 0.10 holds for a 0.50 core up to an all-in of 1.20; the worst cores here lost
     0.115-0.160, so either a few stay one-legged or that term changes;
   - a default-off switch so the opening state machine waits `fb_wait_s` before crossing (today it crosses at once
     on the first fill and ignores the wait), and a taker for both legs when neither filled (the existing H1
     `taker_pair_last_resort` does this but its pair cap is bounded at 1.06).

## What the clarified strategy's economics hinge on

- **The fee at this size.** A 0.50-share taker order pays 0.01 (about 2c a share; 0.02 with the controller's
  round-up). A taker/taker core costs 105c before latency and 107c with 1 s latency and one tick. At 5 shares the
  same core costs 108.9c (T5).
- **Capped recoveries are the worst of both.** A cap of 1.02-1.10 pays a premium on 26-50 cores that would mostly
  have completed anyway and still leaves the 5-8 worst runaways one-legged. Only no cap, or a wait before crossing,
  gets back to break-even.
- **Unmatched inventory at settlement.** Continuous quoting does buy pairs below 1.00 (average matched pair
  93.8-96.4c including a 107c core), worth roughly +5 a night, and then loses 9-11 a night on the shares left
  unmatched (20-40 shares over 71 windows at k = 2, clip 0.50).
- **Which fills you get.** A resting bid filled while its side is below its opening bid settled +3.6c (2.7) a share;
  one filled while its side is at or above it settled -7.1c (3.9); fills after 180 s settled -4.5c (4.8). Over all
  fills the edge is -0.1c (2.2): a fair bet, with the loss concentrated in fills on the rising side and late fills.
- **The approved limits end "continuous" quoting early.** With a 0.50 core, per-side 1.20 and exposure 2.00 are
  reached after about 1.3 extra pairs; 352 of 454 maker fills (k = 2) happen in the first 60 s and the PER_SIDE and
  EXPOSURE refusals are the bulk of all refused quotes. This is reported, not a proposal to change a limit.
- **Sample.** The quoting se is about 2.4 per night against effects of a few tenths. One night cannot separate a
  small positive accumulation edge from a small negative one; it does exclude a large one.

## Existing terms each core method would need changed (not changed here)

| method | approved opening recovery <= 0.98 all-in | max loss 0.10 per order | 1 retry | unmatched 0.40 | window loss 0.50 | expressible with existing parameters |
|---|---|---|---|---|---|---|
| A | holds | holds | holds | holds (max one leg 0.285) | holds | yes (today) |
| B | **needs 1.09**; H1 taker-open pair cap is bounded at 1.06 in code | holds (0.045) | holds | holds | holds | H1 taker opening exists (`L5_BTC5M_TAKER_OPEN`), not at this cap |
| C cap 1.00-1.10 | **needs the cap value**; up to 1.12 is admitted by `L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP` | holds (<= 0.05) | holds | holds | holds | yes, by that env (run in T7) |
| C no cap | **needs up to 1.23**, above the 1.12 code bound | **exceeded: 0.115** | holds | holds | holds | no |
| D no cap | **needs up to 1.23-1.32** | **exceeded: 0.115-0.160** | holds | holds | holds | no: the state machine has no wait before crossing and no taker when neither leg filled |
| E | **needs up to 1.34-1.38** | **exceeded: 0.17-0.19** | holds | holds (max one leg 0.26-0.32) | holds | no: a single taker leg at t0 does not exist |

## Real controller (T7): what existing parameters admit

- `L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP` accepts 0.80-1.12 on the cent grid; `..._MAX_LOSS_USD` at most 0.10. Run at
  0.98, 1.02, 1.06, 1.12 with the planner at default, at 0.05 (C104 setting) and at its bounds.
- Cap 1.02: +0.10 (0.10) opening-only; no extra core completes (60 / 61 two-sided either way). Cap 1.06: -0.79
  (0.38) / -1.01 (0.45). With the C104 setting, cap 1.12 against 0.98: **-1.33 (0.48) / -1.36 (0.44)** with 1 s
  latency and -1.45 (0.50) / -1.44 (0.50) standard, negative in both halves; 63 of 71 two-sided, 8 still one-legged
  (above 1.12 or above the loss cap at the 5 s step).
- **The opening-only rows above 0.98 are not core-only.** Once a core costs more than 1.00 the late-cycle profit
  guard no longer suppresses the fixed cycles, so the "opening-only" arm starts buying (at 1.12: 42 initiating-leg
  fills, 15 ladder-down fills, subsequent P&L -7.9). The opening-only 1.12 row (-3.8) and the "planner minus
  opening-only" column at 1.06 and 1.12 are therefore confounded and must not be read as accumulation value. The
  clean accumulation comparison is at 0.98 and 1.02; the clean core-cost comparison is the census (T1-T4) and the
  planner rows against themselves.
- Limits in the controller runs: no reservation violation; held inventory at most 1.19 on a side and 2.00 total
  (planner at its bounds), 0.50 shares unmatched at settlement in the planner arms.

## Which parts are a model of behaviour the controller does not implement

- **C4 / C5 (continuous two-sided quoting with replenishment, selective taker on the newest unmatched lot).** The
  current planner places at most one add per side, only on a side whose bid is within `max_depth_ticks` of a price
  keyed to that side's own cost (`ladder_step` under the lower of its average and cheapest unmatched lot), only with
  `min_remaining_s` left, only while the worst case stays above matched value minus `risk_budget_usd`, and at most
  `max_adds` times; it never quotes the side that has risen. A two-sided quoter needs a new default-off mode that
  prices both sides off the touch and gates only on the window limits and an inventory rule. Not implemented.
- **Methods D and E** as described in the table above.
- **C0 "ALL91"** places a core outside the 0.40-0.60 band in 20 windows; the live band is not changed.

## Unverified

- No live parity. Maker fills are tape rules (THROUGH / QUEUE), not our queue position; taker fills assume the
  displayed size one second later plus one tick.
- Fee rounding to the nearest cent rests on one live fill (0.5 @ 0.39 charged 0.01). With fees rounded up every
  taker method is 0.1-1.4 worse per night (last column of T1).
- One night. Standard errors are window-bootstrap and ignore dependence between neighbouring windows.
- The census uses the controller's opening second and prices but not its code path; T7 is the code path.
- The 5-share rows reuse the 0.50-share maker fill rule and are for taker depth only.

## Files

`core_acquisition.py` (census), `core_tables.py` (these tables), `core_results.json`, `core_controller_results.json`,
`open_t.json` (the controller's opening second per window), `replay_open.py` (controller arms `O|cap`, `WD|cap`,
`W05|cap`, `WMAX|cap`), `PREREG.md`, `tests/test_l5_btc5m_core_acquisition_study.py` (pins the helpers and headlines).

# Tables (generated by `core_tables.py`)

Column notes: "pairs over 0.98 with a taker leg" counts completed cores that the approved recovery term would not
have allowed; "max loss of one core" is the largest loss of a completed core that used a taker (negative = a gain);
net is per 91 windows with unopened windows at zero; H1 = first 45 windows, H2 = last 46.

### T1. Core methods, 0.50 shares a side, REAL execution, 5 s decision step, maker fills THROUGH

| method | two-sided / one-leg (of 71) | pair cost c: mean / median / p90 / max | taker orders / fees | pairs over 0.98 with a taker leg | max loss of one core | max one-leg $ | net per 91 (se) | diff vs A (se) | H1 / H2 diff | worst window | net, fees rounded up |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A_mm_cap0.98 | 61 / 10 | 95.2 / 95 / 98 / 98 | 11 / 0.11 | 0 | -0.010 | 0.285 | -1.010 (0.79) | 0.000 (0.00) | 0.00 / 0.00 | -0.285 | -1.120 |
| B_taker_both_t0 | 71 / 0 | 107.4 / 107 / 108 / 109 | 142 / 1.42 | 71 | 0.045 | 0.000 | -2.625 (0.15) | -1.615 (0.79) | -1.19 / -0.42 | -0.045 | -4.045 |
| C_mm_cap1.00 | 61 / 10 | 96.1 / 95 / 100 / 100 | 22 / 0.22 | 12 | 0.000 | 0.285 | -1.280 (0.78) | -0.270 (0.07) | -0.14 / -0.14 | -0.285 | -1.500 |
| C_mm_cap1.02 | 63 / 8 | 97.7 / 98 / 102 / 102 | 36 / 0.36 | 26 | 0.010 | 0.285 | -1.275 (0.71) | -0.265 (0.35) | -0.10 / -0.17 | -0.285 | -1.635 |
| C_mm_cap1.04 | 63 / 8 | 99.3 / 101 / 104 / 104 | 44 / 0.44 | 37 | 0.020 | 0.285 | -1.770 (0.69) | -0.760 (0.38) | -0.38 / -0.39 | -0.285 | -2.210 |
| C_mm_cap1.06 | 64 / 7 | 101.1 / 102 / 106 / 106 | 50 / 0.50 | 45 | 0.030 | 0.285 | -2.085 (0.64) | -1.075 (0.47) | -0.31 / -0.77 | -0.285 | -2.585 |
| C_mm_cap1.10 | 66 / 5 | 102.5 / 103 / 108 / 110 | 55 / 0.55 | 50 | 0.050 | 0.285 | -2.030 (0.54) | -1.020 (0.59) | -0.59 / -0.43 | -0.280 | -2.580 |
| C_mm_capnone | 71 / 0 | 104.2 / 104 / 112 / 123 | 60 / 0.60 | 55 | 0.115 | 0.285 | -1.505 (0.29) | -0.495 (0.70) | -0.50 / 0.01 | -0.115 | -2.095 |
| D_mm5s_cap1.02 | 63 / 8 | 97.7 / 98 / 102 / 102 | 36 / 0.36 | 26 | 0.010 | 0.285 | -1.275 (0.71) | -0.265 (0.35) | -0.10 / -0.17 | -0.285 | -1.635 |
| D_mm5s_cap1.06 | 64 / 7 | 101.1 / 102 / 106 / 106 | 50 / 0.50 | 45 | 0.030 | 0.285 | -2.085 (0.64) | -1.075 (0.47) | -0.31 / -0.77 | -0.285 | -2.585 |
| D_mm5s_capnone | 71 / 0 | 104.3 / 105 / 112 / 123 | 66 / 0.66 | 55 | 0.115 | 0.285 | -1.539 (0.28) | -0.529 (0.71) | -0.51 / -0.01 | -0.115 | -2.189 |
| E_cheap_taker_t0_mk5s | 71 / 0 | 105.5 / 104 / 116 / 123 | 101 / 1.01 | 68 | 0.115 | 0.260 | -1.960 (0.28) | -0.950 (0.84) | -0.92 / -0.03 | -0.115 | -2.960 |
| E_dear_taker_t0_mk5s | 71 / 0 | 106.1 / 105 / 115 / 125 | 107 / 1.07 | 67 | 0.125 | 0.320 | -2.174 (0.29) | -1.164 (0.70) | -0.75 / -0.41 | -0.125 | -3.244 |
| D_mm10s_cap1.02 | 62 / 9 | 96.6 / 95 / 101 / 102 | 23 / 0.23 | 17 | 0.010 | 0.285 | -1.200 (0.76) | -0.190 (0.24) | 0.01 / -0.20 | -0.285 | -1.430 |
| D_mm10s_cap1.06 | 64 / 7 | 99.2 / 98 / 105 / 106 | 35 / 0.35 | 31 | 0.030 | 0.285 | -1.460 (0.67) | -0.450 (0.45) | -0.08 / -0.37 | -0.285 | -1.810 |
| D_mm10s_capnone | 71 / 0 | 103.4 / 102 / 115 / 132 | 45 / 0.45 | 42 | 0.160 | 0.285 | -1.200 (0.38) | -0.190 (0.66) | -0.41 / 0.21 | -0.160 | -1.650 |
| E_cheap_taker_t0_mk10s | 71 / 0 | 105.4 / 103 / 119 / 123 | 92 / 0.92 | 67 | 0.115 | 0.260 | -1.915 (0.32) | -0.905 (0.82) | -0.92 / 0.01 | -0.115 | -2.835 |
| E_dear_taker_t0_mk10s | 71 / 0 | 105.3 / 103 / 113 / 138 | 95 / 0.95 | 67 | 0.190 | 0.320 | -1.880 (0.32) | -0.870 (0.65) | -0.65 / -0.23 | -0.190 | -2.830 |
| D_mm20s_cap1.02 | 61 / 10 | 95.4 / 95 / 99 / 102 | 11 / 0.11 | 8 | 0.010 | 0.285 | -1.085 (0.79) | -0.075 (0.09) | -0.01 / -0.06 | -0.285 | -1.195 |
| D_mm20s_cap1.06 | 61 / 10 | 96.9 / 95 / 104 / 106 | 17 / 0.17 | 16 | 0.030 | 0.285 | -1.530 (0.79) | -0.520 (0.17) | -0.24 / -0.28 | -0.285 | -1.700 |
| D_mm20s_capnone | 71 / 0 | 103.0 / 95 / 119 / 131 | 31 / 0.31 | 31 | 0.155 | 0.285 | -1.055 (0.47) | -0.045 (0.64) | -0.41 / 0.36 | -0.155 | -1.315 |
| E_cheap_taker_t0_mk20s | 71 / 0 | 105.3 / 102 / 119 / 134 | 87 / 0.87 | 65 | 0.170 | 0.260 | -1.875 (0.39) | -0.865 (0.82) | -1.04 / 0.18 | -0.170 | -2.695 |
| E_dear_taker_t0_mk20s | 71 / 0 | 105.0 / 102 / 118 / 137 | 86 / 0.86 | 63 | 0.185 | 0.320 | -1.775 (0.37) | -0.765 (0.63) | -0.53 / -0.24 | -0.185 | -2.635 |

### T2. Same, maker fills QUEUE

| method | two-sided / one-leg (of 71) | pair cost c: mean / median / p90 / max | taker orders / fees | pairs over 0.98 with a taker leg | max loss of one core | max one-leg $ | net per 91 (se) | diff vs A (se) | H1 / H2 diff | worst window | net, fees rounded up |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A_mm_cap0.98 | 62 / 9 | 95.2 / 95 / 98 / 98 | 12 / 0.12 | 0 | -0.010 | 0.285 | -0.780 (0.77) | 0.000 (0.00) | 0.00 / 0.00 | -0.285 | -0.900 |
| B_taker_both_t0 | 71 / 0 | 107.4 / 107 / 108 / 109 | 142 / 1.42 | 71 | 0.045 | 0.000 | -2.625 (0.15) | -1.845 (0.77) | -1.42 / -0.42 | -0.045 | -4.045 |
| C_mm_cap1.00 | 62 / 9 | 96.1 / 95 / 100 / 100 | 23 / 0.23 | 12 | 0.000 | 0.285 | -1.050 (0.76) | -0.270 (0.07) | -0.14 / -0.14 | -0.285 | -1.280 |
| C_mm_cap1.02 | 63 / 8 | 97.7 / 98 / 102 / 102 | 36 / 0.36 | 25 | 0.010 | 0.285 | -1.250 (0.71) | -0.470 (0.29) | -0.30 / -0.17 | -0.285 | -1.610 |
| C_mm_cap1.04 | 63 / 8 | 99.2 / 100 / 104 / 104 | 44 / 0.44 | 36 | 0.020 | 0.285 | -1.745 (0.69) | -0.965 (0.31) | -0.58 / -0.39 | -0.285 | -2.185 |
| C_mm_cap1.06 | 64 / 7 | 101.0 / 102 / 106 / 106 | 50 / 0.50 | 44 | 0.030 | 0.285 | -2.035 (0.64) | -1.255 (0.42) | -0.49 / -0.77 | -0.285 | -2.535 |
| C_mm_cap1.10 | 66 / 5 | 102.4 / 102 / 108 / 110 | 55 / 0.55 | 49 | 0.050 | 0.285 | -1.980 (0.54) | -1.200 (0.56) | -0.77 / -0.43 | -0.280 | -2.530 |
| C_mm_capnone | 71 / 0 | 104.1 / 104 / 112 / 123 | 60 / 0.60 | 54 | 0.115 | 0.285 | -1.455 (0.29) | -0.675 (0.67) | -0.68 / 0.01 | -0.115 | -2.045 |
| D_mm5s_cap1.02 | 63 / 8 | 97.7 / 98 / 102 / 102 | 36 / 0.36 | 25 | 0.010 | 0.285 | -1.250 (0.71) | -0.470 (0.29) | -0.30 / -0.17 | -0.285 | -1.610 |
| D_mm5s_cap1.06 | 64 / 7 | 101.0 / 102 / 106 / 106 | 50 / 0.50 | 44 | 0.030 | 0.285 | -2.035 (0.64) | -1.255 (0.42) | -0.49 / -0.77 | -0.285 | -2.535 |
| D_mm5s_capnone | 71 / 0 | 104.1 / 104 / 112 / 123 | 64 / 0.64 | 54 | 0.115 | 0.285 | -1.459 (0.29) | -0.679 (0.68) | -0.69 / 0.01 | -0.115 | -2.089 |
| E_cheap_taker_t0_mk5s | 71 / 0 | 105.3 / 103 / 116 / 123 | 99 / 0.99 | 68 | 0.115 | 0.260 | -1.880 (0.28) | -1.100 (0.82) | -1.09 / -0.01 | -0.115 | -2.860 |
| E_dear_taker_t0_mk5s | 71 / 0 | 106.1 / 105 / 115 / 125 | 107 / 1.07 | 67 | 0.125 | 0.320 | -2.174 (0.29) | -1.394 (0.66) | -0.98 / -0.41 | -0.125 | -3.244 |
| D_mm10s_cap1.02 | 62 / 9 | 96.3 / 95 / 101 / 102 | 21 / 0.21 | 15 | 0.010 | 0.285 | -1.130 (0.76) | -0.350 (0.11) | -0.15 / -0.20 | -0.285 | -1.340 |
| D_mm10s_cap1.06 | 64 / 7 | 98.9 / 98 / 105 / 106 | 33 / 0.33 | 29 | 0.030 | 0.285 | -1.365 (0.67) | -0.585 (0.39) | -0.21 / -0.37 | -0.285 | -1.695 |
| D_mm10s_capnone | 71 / 0 | 103.1 / 101 / 115 / 132 | 43 / 0.43 | 40 | 0.160 | 0.285 | -1.105 (0.39) | -0.325 (0.62) | -0.54 / 0.21 | -0.160 | -1.535 |
| E_cheap_taker_t0_mk10s | 71 / 0 | 105.1 / 102 / 119 / 123 | 90 / 0.90 | 67 | 0.115 | 0.260 | -1.820 (0.32) | -1.040 (0.80) | -1.05 / 0.01 | -0.115 | -2.720 |
| E_dear_taker_t0_mk10s | 71 / 0 | 105.3 / 103 / 113 / 138 | 95 / 0.95 | 67 | 0.190 | 0.320 | -1.880 (0.32) | -1.100 (0.61) | -0.88 / -0.23 | -0.190 | -2.830 |
| D_mm20s_cap1.02 | 62 / 9 | 95.4 / 95 / 99 / 102 | 11 / 0.11 | 8 | 0.010 | 0.285 | -0.845 (0.77) | -0.065 (0.09) | -0.01 / -0.06 | -0.285 | -0.955 |
| D_mm20s_cap1.06 | 62 / 9 | 96.9 / 95 / 104 / 106 | 17 / 0.17 | 16 | 0.030 | 0.285 | -1.290 (0.77) | -0.510 (0.17) | -0.23 / -0.28 | -0.285 | -1.460 |
| D_mm20s_capnone | 71 / 0 | 102.6 / 95 / 118 / 131 | 30 / 0.30 | 30 | 0.155 | 0.285 | -0.935 (0.47) | -0.155 (0.63) | -0.52 / 0.36 | -0.155 | -1.185 |
| E_cheap_taker_t0_mk20s | 71 / 0 | 104.9 / 102 / 118 / 134 | 86 / 0.86 | 65 | 0.170 | 0.260 | -1.755 (0.37) | -0.975 (0.81) | -1.16 / 0.18 | -0.170 | -2.565 |
| E_dear_taker_t0_mk20s | 71 / 0 | 105.0 / 102 / 118 / 137 | 86 / 0.86 | 63 | 0.185 | 0.320 | -1.775 (0.37) | -0.995 (0.59) | -0.76 / -0.24 | -0.185 | -2.635 |

### T3. Sensitivity: IDEAL execution (no latency, no slippage), THROUGH

| method | two-sided / one-leg (of 71) | pair cost c: mean / median / p90 / max | taker orders / fees | pairs over 0.98 with a taker leg | max loss of one core | max one-leg $ | net per 91 (se) | diff vs A (se) | H1 / H2 diff | worst window | net, fees rounded up |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A_mm_cap0.98 | 61 / 10 | 95.0 / 95 / 95 / 98 | 6 / 0.06 | 0 | -0.010 | 0.285 | -0.955 (0.79) | 0.000 (0.00) | 0.00 / 0.00 | -0.285 | -1.015 |
| B_taker_both_t0 | 71 / 0 | 105.3 / 105 / 106 / 107 | 142 / 1.42 | 71 | 0.035 | 0.000 | -1.899 (0.11) | -0.944 (0.80) | -0.90 / -0.04 | -0.035 | -3.319 |
| C_mm_cap1.00 | 62 / 9 | 96.3 / 95 / 100 / 100 | 22 / 0.22 | 17 | 0.000 | 0.285 | -1.105 (0.76) | -0.150 (0.24) | 0.01 / -0.17 | -0.285 | -1.325 |
| C_mm_cap1.02 | 63 / 8 | 97.7 / 98 / 102 / 102 | 35 / 0.35 | 30 | 0.010 | 0.285 | -1.265 (0.71) | -0.310 (0.36) | -0.20 / -0.10 | -0.285 | -1.615 |
| C_mm_cap1.04 | 64 / 7 | 99.5 / 100 / 104 / 104 | 44 / 0.44 | 41 | 0.020 | 0.285 | -1.550 (0.65) | -0.595 (0.46) | -0.13 / -0.47 | -0.285 | -1.990 |
| C_mm_cap1.06 | 64 / 7 | 100.5 / 101 / 106 / 106 | 47 / 0.47 | 44 | 0.030 | 0.285 | -1.890 (0.65) | -0.935 (0.48) | -0.27 / -0.67 | -0.285 | -2.360 |
| C_mm_cap1.10 | 66 / 5 | 102.6 / 103 / 108 / 110 | 55 / 0.55 | 52 | 0.050 | 0.285 | -2.045 (0.54) | -1.090 (0.60) | -0.55 / -0.55 | -0.280 | -2.595 |
| C_mm_capnone | 71 / 0 | 103.5 / 104 / 111 / 115 | 60 / 0.60 | 57 | 0.075 | 0.285 | -1.250 (0.25) | -0.295 (0.74) | -0.40 / 0.10 | -0.075 | -1.850 |
| D_mm5s_cap1.02 | 63 / 8 | 97.7 / 98 / 102 / 102 | 35 / 0.35 | 30 | 0.010 | 0.285 | -1.265 (0.71) | -0.310 (0.36) | -0.20 / -0.10 | -0.285 | -1.615 |
| D_mm5s_cap1.06 | 65 / 6 | 100.9 / 102 / 106 / 106 | 54 / 0.54 | 46 | 0.030 | 0.285 | -1.810 (0.62) | -0.855 (0.52) | -0.34 / -0.52 | -0.285 | -2.350 |
| D_mm5s_capnone | 71 / 0 | 103.6 / 105 / 111 / 115 | 66 / 0.66 | 58 | 0.075 | 0.285 | -1.270 (0.24) | -0.315 (0.75) | -0.43 / 0.12 | -0.075 | -1.930 |
| E_cheap_taker_t0_mk5s | 71 / 0 | 104.2 / 100 / 113 / 120 | 101 / 1.01 | 71 | 0.100 | 0.255 | -1.500 (0.25) | -0.545 (0.85) | -0.68 / 0.14 | -0.100 | -2.510 |
| E_dear_taker_t0_mk5s | 71 / 0 | 104.7 / 103 / 113 / 118 | 107 / 1.07 | 71 | 0.090 | 0.305 | -1.669 (0.25) | -0.714 (0.72) | -0.65 / -0.06 | -0.090 | -2.739 |
| D_mm10s_cap1.02 | 62 / 9 | 96.9 / 95 / 102 / 102 | 25 / 0.25 | 21 | 0.010 | 0.285 | -1.305 (0.75) | -0.350 (0.25) | -0.07 / -0.28 | -0.285 | -1.555 |
| D_mm10s_cap1.06 | 64 / 7 | 99.2 / 100 / 105 / 106 | 35 / 0.35 | 32 | 0.030 | 0.285 | -1.455 (0.67) | -0.500 (0.46) | -0.08 / -0.42 | -0.285 | -1.805 |
| D_mm10s_capnone | 71 / 0 | 102.6 / 101 / 114 / 130 | 45 / 0.45 | 42 | 0.150 | 0.285 | -0.915 (0.35) | 0.040 (0.66) | -0.29 / 0.33 | -0.150 | -1.365 |
| E_cheap_taker_t0_mk10s | 71 / 0 | 103.9 / 100 / 116 / 121 | 92 / 0.92 | 71 | 0.105 | 0.255 | -1.385 (0.29) | -0.430 (0.83) | -0.69 / 0.26 | -0.105 | -2.305 |
| E_dear_taker_t0_mk10s | 71 / 0 | 104.0 / 100 / 111 / 135 | 95 / 0.95 | 71 | 0.175 | 0.305 | -1.429 (0.31) | -0.474 (0.66) | -0.50 / 0.03 | -0.175 | -2.379 |
| D_mm20s_cap1.02 | 61 / 10 | 95.8 / 95 / 100 / 102 | 12 / 0.12 | 11 | 0.010 | 0.285 | -1.195 (0.79) | -0.240 (0.10) | -0.11 / -0.13 | -0.285 | -1.315 |
| D_mm20s_cap1.06 | 61 / 10 | 97.2 / 95 / 104 / 106 | 18 / 0.18 | 18 | 0.030 | 0.285 | -1.605 (0.79) | -0.650 (0.17) | -0.27 / -0.39 | -0.285 | -1.785 |
| D_mm20s_capnone | 71 / 0 | 102.5 / 95 / 119 / 130 | 31 / 0.31 | 31 | 0.150 | 0.285 | -0.870 (0.46) | 0.085 (0.65) | -0.35 / 0.43 | -0.150 | -1.130 |
| E_cheap_taker_t0_mk20s | 71 / 0 | 103.9 / 100 / 116 / 133 | 87 / 0.87 | 71 | 0.165 | 0.255 | -1.400 (0.37) | -0.445 (0.84) | -0.84 / 0.40 | -0.165 | -2.220 |
| E_dear_taker_t0_mk20s | 71 / 0 | 103.9 / 100 / 117 / 135 | 86 / 0.86 | 71 | 0.175 | 0.305 | -1.369 (0.35) | -0.414 (0.62) | -0.41 / -0.01 | -0.175 | -2.229 |

### T4. Sensitivity: taker decisions every second (REAL_1s), THROUGH

| method | two-sided / one-leg (of 71) | pair cost c: mean / median / p90 / max | taker orders / fees | pairs over 0.98 with a taker leg | max loss of one core | max one-leg $ | net per 91 (se) | diff vs A (se) | H1 / H2 diff | worst window | net, fees rounded up |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A_mm_cap0.98 | 61 / 10 | 96.4 / 97 / 98 / 98 | 45 / 0.45 | 0 | -0.010 | 0.285 | -1.365 (0.78) | 0.000 (0.00) | 0.00 / 0.00 | -0.285 | -1.815 |
| B_taker_both_t0 | 71 / 0 | 107.4 / 107 / 108 / 109 | 142 / 1.42 | 71 | 0.045 | 0.000 | -2.625 (0.15) | -1.260 (0.77) | -1.07 / -0.19 | -0.045 | -4.045 |
| C_mm_cap1.00 | 61 / 10 | 98.3 / 99 / 100 / 100 | 56 / 0.56 | 36 | 0.000 | 0.285 | -1.970 (0.76) | -0.605 (0.09) | -0.38 / -0.23 | -0.285 | -2.530 |
| C_mm_cap1.02 | 63 / 8 | 100.4 / 101 / 102 / 102 | 60 / 0.60 | 54 | 0.010 | 0.285 | -2.110 (0.68) | -0.745 (0.36) | -0.39 / -0.36 | -0.285 | -2.710 |
| C_mm_cap1.04 | 63 / 8 | 101.8 / 102 / 104 / 104 | 61 / 0.61 | 58 | 0.020 | 0.285 | -2.550 (0.66) | -1.185 (0.37) | -0.67 / -0.52 | -0.285 | -3.160 |
| C_mm_cap1.06 | 66 / 5 | 103.1 / 104 / 106 / 106 | 64 / 0.64 | 61 | 0.030 | 0.285 | -2.175 (0.51) | -0.810 (0.59) | -0.57 / -0.24 | -0.260 | -2.815 |
| C_mm_cap1.10 | 70 / 1 | 104.4 / 105 / 109 / 110 | 68 / 0.68 | 66 | 0.050 | 0.285 | -1.745 (0.25) | -0.380 (0.71) | -0.52 / 0.14 | -0.200 | -2.425 |
| C_mm_capnone | 71 / 0 | 104.7 / 105 / 109 / 115 | 69 / 0.69 | 67 | 0.075 | 0.285 | -1.670 (0.20) | -0.305 (0.72) | -0.56 / 0.25 | -0.075 | -2.360 |
| D_mm5s_cap1.02 | 63 / 8 | 99.2 / 100 / 102 / 102 | 51 / 0.51 | 42 | 0.010 | 0.285 | -1.755 (0.69) | -0.390 (0.36) | -0.17 / -0.21 | -0.285 | -2.265 |
| D_mm5s_cap1.06 | 64 / 7 | 101.8 / 104 / 106 / 106 | 52 / 0.52 | 47 | 0.030 | 0.285 | -2.295 (0.64) | -0.930 (0.47) | -0.34 / -0.59 | -0.285 | -2.815 |
| D_mm5s_capnone | 71 / 0 | 104.3 / 105 / 112 / 123 | 66 / 0.66 | 55 | 0.115 | 0.285 | -1.539 (0.28) | -0.174 (0.70) | -0.39 / 0.22 | -0.115 | -2.189 |
| E_cheap_taker_t0_mk5s | 71 / 0 | 105.5 / 104 / 116 / 123 | 101 / 1.01 | 68 | 0.115 | 0.260 | -1.960 (0.28) | -0.595 (0.83) | -0.80 / 0.20 | -0.115 | -2.960 |
| E_dear_taker_t0_mk5s | 71 / 0 | 106.1 / 105 / 115 / 125 | 107 / 1.07 | 67 | 0.125 | 0.320 | -2.174 (0.29) | -0.809 (0.68) | -0.63 / -0.17 | -0.125 | -3.244 |
| D_mm10s_cap1.02 | 62 / 9 | 97.9 / 98 / 102 / 102 | 35 / 0.35 | 30 | 0.010 | 0.285 | -1.610 (0.74) | -0.245 (0.26) | -0.04 / -0.21 | -0.285 | -1.960 |
| D_mm10s_cap1.06 | 64 / 7 | 99.9 / 100 / 106 / 106 | 37 / 0.37 | 34 | 0.030 | 0.285 | -1.695 (0.67) | -0.330 (0.46) | -0.07 / -0.26 | -0.285 | -2.065 |
| D_mm10s_capnone | 71 / 0 | 103.4 / 102 / 115 / 132 | 45 / 0.45 | 42 | 0.160 | 0.285 | -1.200 (0.38) | 0.165 (0.64) | -0.28 / 0.45 | -0.160 | -1.650 |
| E_cheap_taker_t0_mk10s | 71 / 0 | 105.4 / 103 / 119 / 123 | 92 / 0.92 | 67 | 0.115 | 0.260 | -1.915 (0.32) | -0.550 (0.81) | -0.80 / 0.25 | -0.115 | -2.835 |
| E_dear_taker_t0_mk10s | 71 / 0 | 105.3 / 103 / 113 / 138 | 95 / 0.95 | 67 | 0.190 | 0.320 | -1.880 (0.32) | -0.515 (0.63) | -0.53 / 0.01 | -0.190 | -2.830 |
| D_mm20s_cap1.02 | 61 / 10 | 96.6 / 95 / 102 / 102 | 20 / 0.20 | 19 | 0.010 | 0.285 | -1.435 (0.78) | -0.070 (0.15) | -0.06 / -0.01 | -0.285 | -1.635 |
| D_mm20s_cap1.06 | 61 / 10 | 97.7 / 95 / 106 / 106 | 20 / 0.20 | 19 | 0.030 | 0.285 | -1.775 (0.79) | -0.410 (0.21) | -0.23 / -0.18 | -0.285 | -1.975 |
| D_mm20s_capnone | 71 / 0 | 103.0 / 95 / 119 / 131 | 31 / 0.31 | 31 | 0.155 | 0.285 | -1.055 (0.47) | 0.310 (0.63) | -0.29 / 0.60 | -0.155 | -1.315 |
| E_cheap_taker_t0_mk20s | 71 / 0 | 105.3 / 102 / 119 / 134 | 87 / 0.87 | 65 | 0.170 | 0.260 | -1.875 (0.39) | -0.510 (0.81) | -0.93 / 0.41 | -0.170 | -2.695 |
| E_dear_taker_t0_mk20s | 71 / 0 | 105.0 / 102 / 118 / 137 | 86 / 0.86 | 63 | 0.185 | 0.320 | -1.775 (0.37) | -0.410 (0.61) | -0.41 / -0.01 | -0.185 | -2.635 |

### T5. Depth realism only: 5 shares a side, REAL, THROUGH (dollar columns are for 5 shares; no limit admits this size)

| method | two-sided / one-leg (of 71) | pair cost c: mean / median / p90 / max | taker orders / fees | pairs over 0.98 with a taker leg | max loss of one core | max one-leg $ | net per 91 (se) | diff vs A (se) | H1 / H2 diff | worst window | net, fees rounded up |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A_mm_cap0.98 | 61 / 10 | 94.9 / 95 / 95 / 98 | 4 / 0.55 | 0 | -0.120 | 2.850 | -9.100 (7.93) | 0.000 (0.00) | 0.00 / 0.00 | -2.850 | -9.110 |
| B_taker_both_t0 | 71 / 0 | 108.9 / 109 / 110 / 111 | 142 / 19.37 | 71 | 0.530 | 0.000 | -31.540 (1.78) | -22.440 (7.99) | -14.75 / -7.69 | -0.530 | -31.980 |
| C_mm_cap1.00 | 61 / 10 | 95.6 / 95 / 99 / 100 | 14 / 1.93 | 11 | -0.010 | 2.850 | -11.420 (7.87) | -2.320 (0.66) | -0.71 / -1.61 | -2.850 | -11.450 |
| C_mm_cap1.02 | 61 / 10 | 97.0 / 95 / 102 / 102 | 27 / 3.67 | 24 | 0.090 | 2.850 | -15.500 (7.79) | -6.400 (1.17) | -3.57 / -2.83 | -2.850 | -15.610 |
| C_mm_cap1.04 | 63 / 8 | 98.9 / 99 / 104 / 104 | 39 / 5.34 | 37 | 0.190 | 2.850 | -16.451 (7.00) | -7.351 (3.73) | -3.52 / -3.83 | -2.850 | -16.561 |
| C_mm_cap1.06 | 64 / 7 | 100.4 / 102 / 105 / 106 | 47 / 6.40 | 45 | 0.290 | 2.850 | -18.671 (6.49) | -9.571 (4.59) | -3.28 / -6.29 | -2.850 | -18.821 |
| C_mm_cap1.10 | 66 / 5 | 103.0 / 104 / 109 / 110 | 55 / 7.44 | 54 | 0.480 | 2.850 | -21.811 (5.42) | -12.711 (5.94) | -7.04 / -5.67 | -2.800 | -21.991 |
| C_mm_capnone | 71 / 0 | 104.8 / 105 / 113 / 123 | 60 / 7.98 | 59 | 1.170 | 2.850 | -17.051 (2.95) | -7.951 (7.08) | -6.24 / -1.71 | -1.170 | -17.251 |
| D_mm5s_cap1.02 | 61 / 10 | 97.0 / 95 / 102 / 102 | 27 / 3.67 | 24 | 0.090 | 2.850 | -15.500 (7.79) | -6.400 (1.17) | -3.57 / -2.83 | -2.850 | -15.610 |
| D_mm5s_cap1.06 | 64 / 7 | 100.4 / 102 / 105 / 106 | 47 / 6.40 | 45 | 0.290 | 2.850 | -18.671 (6.49) | -9.571 (4.59) | -3.28 / -6.29 | -2.850 | -18.821 |
| D_mm5s_capnone | 71 / 0 | 105.0 / 106 / 113 / 123 | 66 / 8.79 | 59 | 1.170 | 2.850 | -17.589 (2.94) | -8.489 (7.17) | -6.49 / -2.00 | -1.170 | -17.849 |
| E_cheap_taker_t0_mk5s | 71 / 0 | 106.5 / 105 / 117 / 124 | 101 / 13.68 | 70 | 1.180 | 2.600 | -23.260 (2.98) | -14.160 (8.47) | -11.23 / -2.93 | -1.180 | -23.560 |
| E_dear_taker_t0_mk5s | 71 / 0 | 107.2 / 106 / 116 / 126 | 107 / 14.48 | 70 | 1.310 | 3.200 | -25.569 (3.06) | -16.469 (7.06) | -9.71 / -6.76 | -1.310 | -25.969 |
| D_mm10s_cap1.02 | 61 / 10 | 96.4 / 95 / 101 / 102 | 20 / 2.69 | 17 | 0.090 | 2.850 | -13.820 (7.85) | -4.720 (1.08) | -2.74 / -1.98 | -2.850 | -13.930 |
| D_mm10s_cap1.06 | 63 / 8 | 98.9 / 98 / 105 / 106 | 33 / 4.46 | 31 | 0.290 | 2.850 | -16.371 (7.11) | -7.271 (3.81) | -1.31 / -5.96 | -2.850 | -16.501 |
| D_mm10s_capnone | 71 / 0 | 103.8 / 103 / 115 / 132 | 45 / 5.79 | 44 | 1.610 | 2.850 | -13.351 (3.88) | -4.251 (6.57) | -5.03 / 0.78 | -1.610 | -13.541 |
| E_cheap_taker_t0_mk10s | 71 / 0 | 106.3 / 104 / 120 / 124 | 92 / 12.39 | 69 | 1.210 | 2.600 | -22.420 (3.36) | -13.320 (8.27) | -11.10 / -2.22 | -1.210 | -22.660 |
| E_dear_taker_t0_mk10s | 71 / 0 | 106.2 / 104 / 115 / 139 | 95 / 12.77 | 70 | 1.940 | 3.200 | -22.171 (3.34) | -13.071 (6.54) | -8.38 / -4.69 | -1.940 | -22.561 |
| D_mm20s_cap1.02 | 61 / 10 | 95.5 / 95 / 100 / 102 | 10 / 1.38 | 8 | 0.090 | 2.850 | -10.920 (7.92) | -1.820 (0.80) | -0.68 / -1.14 | -2.850 | -10.940 |
| D_mm20s_cap1.06 | 61 / 10 | 96.7 / 95 / 104 / 106 | 16 / 2.17 | 15 | 0.280 | 2.850 | -14.760 (7.91) | -5.660 (1.51) | -3.08 / -2.58 | -2.850 | -14.800 |
| D_mm20s_capnone | 71 / 0 | 103.2 / 95 / 119 / 131 | 31 / 3.79 | 31 | 1.560 | 2.850 | -11.240 (4.79) | -2.140 (6.39) | -4.72 / 2.58 | -1.560 | -11.330 |
| E_cheap_taker_t0_mk20s | 71 / 0 | 106.1 / 103 / 120 / 134 | 87 / 11.64 | 67 | 1.710 | 2.600 | -21.770 (3.92) | -12.670 (8.22) | -12.18 / -0.49 | -1.710 | -21.940 |
| E_dear_taker_t0_mk20s | 71 / 0 | 105.8 / 103 / 119 / 138 | 86 / 11.52 | 67 | 1.890 | 3.200 | -20.710 (3.79) | -11.610 (6.37) | -6.99 / -4.62 | -1.890 | -21.070 |

### T6. Break-even inputs from method A (0.50 core)

| fill / execution | A net per 91 | A one-legged | one-leg loss per share | completing beats staying one-legged up to (observed) | always-two-sided core matches A at |
|---|---|---|---|---|---|
| THROUGH|IDEAL | -0.955 | 10 | 0.495 | 1.495 | 1.0269 |
| THROUGH|REAL | -1.010 | 10 | 0.495 | 1.495 | 1.0284 |
| THROUGH|REAL_1s | -1.365 | 10 | 0.495 | 1.495 | 1.0385 |
| QUEUE|IDEAL | -0.715 | 9 | 0.502 | 1.502 | 1.0201 |
| QUEUE|REAL | -0.780 | 9 | 0.502 | 1.502 | 1.0220 |
| QUEUE|REAL_1s | -1.115 | 9 | 0.502 | 1.502 | 1.0314 |

### T7. Production controller replay: recovery cap x accumulation setting

| arm | recovery cap | fill | opened | two-sided | one-leg | taker windows / fees | net per 91 (se) | vs same arm at 0.98 (se) | H1 / H2 | planner - opening-only at this cap (se) | H1 / H2 | worst |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| O | 0.98 | THROUGH_L1 | 71 | 60 | 11 | 0 / 0.00 | -1.165 (0.82) | 0.000 (0.00) | 0.00 / 0.00 | - | - | -0.285 |
| O | 0.98 | QUEUE_L1 | 71 | 61 | 10 | 0 / 0.00 | -0.925 (0.80) | 0.000 (0.00) | 0.00 / 0.00 | - | - | -0.285 |
| O | 0.98 | THROUGH | 71 | 57 | 14 | 0 / 0.00 | -1.980 (0.89) | 0.000 (0.00) | 0.00 / 0.00 | - | - | -0.285 |
| O | 0.98 | QUEUE | 71 | 58 | 13 | 0 / 0.00 | -1.740 (0.87) | 0.000 (0.00) | 0.00 / 0.00 | - | - | -0.285 |
| O | 1.02 | THROUGH_L1 | 71 | 60 | 11 | 11 / 0.14 | -1.062 (0.83) | 0.102 (0.10) | 0.10 / 0.00 | - | - | -0.285 |
| O | 1.02 | QUEUE_L1 | 71 | 61 | 10 | 11 / 0.14 | -0.823 (0.81) | 0.102 (0.10) | 0.10 / 0.00 | - | - | -0.285 |
| O | 1.06 | THROUGH_L1 | 71 | 62 | 9 | 36 / 0.47 | -1.959 (0.91) | -0.794 (0.38) | -0.56 / -0.23 | - | - | -0.379 |
| O | 1.06 | QUEUE_L1 | 71 | 62 | 9 | 37 / 0.48 | -1.938 (0.91) | -1.013 (0.45) | -0.79 / -0.22 | - | - | -0.379 |
| O | 1.06 | THROUGH | 71 | 57 | 14 | 28 / 0.38 | -2.380 (0.88) | -0.400 (0.13) | -0.23 / -0.17 | - | - | -0.285 |
| O | 1.06 | QUEUE | 71 | 58 | 13 | 24 / 0.33 | -2.158 (0.86) | -0.418 (0.12) | -0.25 / -0.17 | - | - | -0.285 |
| O | 1.12 | THROUGH_L1 | 71 | 63 | 8 | 53 / 0.71 | -4.942 (1.26) | -3.777 (1.02) | -2.40 / -1.38 | - | - | -0.412 |
| O | 1.12 | QUEUE_L1 | 71 | 63 | 8 | 53 / 0.71 | -4.750 (1.22) | -3.825 (1.00) | -2.63 / -1.19 | - | - | -0.412 |
| O | 1.12 | THROUGH | 71 | 60 | 11 | 47 / 0.65 | -4.399 (1.11) | -2.419 (0.99) | -1.00 / -1.42 | - | - | -0.410 |
| O | 1.12 | QUEUE | 71 | 61 | 10 | 44 / 0.62 | -4.011 (1.12) | -2.271 (1.00) | -0.99 / -1.28 | - | - | -0.410 |
| WD | 0.98 | THROUGH_L1 | 71 | 60 | 11 | 0 / 0.00 | -1.485 (0.82) | 0.000 (0.00) | 0.00 / 0.00 | -0.320 (0.14) | -0.30 / -0.02 | -0.285 |
| WD | 0.98 | QUEUE_L1 | 71 | 61 | 10 | 0 / 0.00 | -1.267 (0.80) | 0.000 (0.00) | 0.00 / 0.00 | -0.342 (0.15) | -0.30 / -0.04 | -0.285 |
| WD | 0.98 | THROUGH | 71 | 57 | 14 | 4 / 0.00 | -1.889 (0.90) | 0.000 (0.00) | 0.00 / 0.00 | 0.091 (0.08) | 0.02 / 0.07 | -0.285 |
| WD | 0.98 | QUEUE | 71 | 58 | 13 | 4 / 0.00 | -1.631 (0.88) | 0.000 (0.00) | 0.00 / 0.00 | 0.109 (0.08) | 0.04 / 0.07 | -0.285 |
| WD | 1.12 | THROUGH_L1 | 71 | 63 | 8 | 53 / 0.70 | -2.696 (0.68) | -1.211 (0.48) | -0.35 / -0.86 | 2.246 (1.06) | 1.75 / 0.50 | -0.285 |
| WD | 1.12 | QUEUE_L1 | 71 | 63 | 8 | 53 / 0.70 | -2.685 (0.68) | -1.418 (0.43) | -0.59 / -0.83 | 2.065 (1.02) | 1.74 / 0.33 | -0.285 |
| W05 | 0.98 | THROUGH_L1 | 71 | 60 | 11 | 0 / 0.00 | -1.753 (0.85) | 0.000 (0.00) | 0.00 / 0.00 | -0.588 (0.34) | -0.57 / -0.02 | -0.285 |
| W05 | 0.98 | QUEUE_L1 | 71 | 61 | 10 | 0 / 0.00 | -1.732 (0.82) | 0.000 (0.00) | 0.00 / 0.00 | -0.807 (0.34) | -0.67 / -0.14 | -0.285 |
| W05 | 0.98 | THROUGH | 71 | 57 | 14 | 9 / 0.01 | -1.791 (0.93) | 0.000 (0.00) | 0.00 / 0.00 | 0.189 (0.24) | 0.06 / 0.13 | -0.285 |
| W05 | 0.98 | QUEUE | 71 | 58 | 13 | 7 / 0.01 | -1.576 (0.92) | 0.000 (0.00) | 0.00 / 0.00 | 0.164 (0.24) | 0.04 / 0.13 | -0.285 |
| W05 | 1.02 | THROUGH_L1 | 71 | 60 | 11 | 11 / 0.14 | -1.686 (0.87) | 0.067 (0.22) | 0.19 / -0.12 | -0.623 (0.36) | -0.48 / -0.14 | -0.285 |
| W05 | 1.02 | QUEUE_L1 | 71 | 61 | 10 | 11 / 0.14 | -1.622 (0.85) | 0.110 (0.24) | 0.23 / -0.12 | -0.799 (0.37) | -0.53 / -0.27 | -0.285 |
| W05 | 1.06 | THROUGH_L1 | 71 | 62 | 9 | 36 / 0.48 | -2.026 (0.78) | -0.273 (0.33) | -0.24 / -0.04 | -0.067 (0.56) | -0.25 / 0.18 | -0.285 |
| W05 | 1.06 | QUEUE_L1 | 71 | 62 | 9 | 37 / 0.48 | -2.150 (0.78) | -0.418 (0.30) | -0.37 / -0.05 | -0.212 (0.56) | -0.25 / 0.03 | -0.285 |
| W05 | 1.06 | THROUGH | 71 | 57 | 14 | 31 / 0.38 | -2.537 (0.91) | -0.746 (0.19) | -0.42 / -0.33 | -0.156 (0.27) | -0.14 / -0.02 | -0.285 |
| W05 | 1.06 | QUEUE | 71 | 58 | 13 | 27 / 0.32 | -2.352 (0.89) | -0.776 (0.19) | -0.46 / -0.32 | -0.194 (0.27) | -0.17 / -0.03 | -0.285 |
| W05 | 1.12 | THROUGH_L1 | 71 | 63 | 8 | 53 / 0.71 | -3.081 (0.72) | -1.329 (0.48) | -0.48 / -0.85 | 1.861 (0.95) | 1.35 / 0.52 | -0.285 |
| W05 | 1.12 | QUEUE_L1 | 71 | 63 | 8 | 53 / 0.71 | -3.091 (0.72) | -1.359 (0.44) | -0.57 / -0.79 | 1.658 (0.93) | 1.40 / 0.26 | -0.285 |
| W05 | 1.12 | THROUGH | 71 | 60 | 11 | 50 / 0.63 | -3.236 (0.80) | -1.446 (0.50) | -0.70 / -0.75 | 1.162 (0.85) | 0.35 / 0.81 | -0.285 |
| W05 | 1.12 | QUEUE | 71 | 61 | 10 | 47 / 0.59 | -3.012 (0.79) | -1.436 (0.50) | -0.67 / -0.76 | 0.999 (0.88) | 0.36 / 0.64 | -0.285 |
| WMAX | 0.98 | THROUGH_L1 | 71 | 60 | 11 | 5 / 0.01 | -2.623 (1.12) | 0.000 (0.00) | 0.00 / 0.00 | -1.458 (0.87) | -1.12 / -0.34 | -0.285 |
| WMAX | 0.98 | QUEUE_L1 | 71 | 61 | 10 | 4 / 0.01 | -2.806 (1.10) | 0.000 (0.00) | 0.00 / 0.00 | -1.881 (0.88) | -1.17 / -0.71 | -0.285 |
| WMAX | 0.98 | THROUGH | 71 | 57 | 14 | 10 / 0.03 | -1.819 (1.03) | 0.000 (0.00) | 0.00 / 0.00 | 0.161 (0.52) | -0.13 / 0.30 | -0.285 |
| WMAX | 0.98 | QUEUE | 71 | 58 | 13 | 9 / 0.03 | -1.846 (1.00) | 0.000 (0.00) | 0.00 / 0.00 | -0.106 (0.53) | -0.15 / 0.04 | -0.285 |
| WMAX | 1.12 | THROUGH_L1 | 71 | 63 | 8 | 54 / 0.71 | -5.942 (1.44) | -3.319 (0.93) | -2.05 / -1.27 | -1.000 (0.96) | -0.77 / -0.23 | -0.413 |
| WMAX | 1.12 | QUEUE_L1 | 71 | 63 | 8 | 54 / 0.71 | -5.444 (1.37) | -2.638 (0.85) | -1.88 / -0.76 | -0.695 (0.94) | -0.41 / -0.28 | -0.413 |

### T8-THROUGH. C4 / C5 census model, core in the 71 opened windows, k = 2, maker fills THROUGH

| k | clip | rule | arm | net per 91 (se) | core net | accumulation (se) | H1 / H2 accum | worst window | maker fills / qty | taker qty / fees | mean matched pairs | avg matched pair cost c | unmatched qty / its result | max cost held |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | 0.25 | R0 | C4 | -4.637 (2.62) | -2.625 | -2.012 (2.60) | -1.12 / -0.89 | -0.455 | 910 / 227.5 | 0.0 / 0.00 | 1.80 | 96.6 | 43.5 / -8.96 | 2.00 |
| 2 | 0.25 | R0 | C5@0.98 | -5.177 (2.49) | -2.625 | -2.553 (2.47) | -0.42 / -2.13 | -0.455 | 849 / 212.2 | 12.2 / 0.41 | 1.80 | 97.5 | 39.5 / -8.39 | 2.00 |
| 2 | 0.25 | R0 | C5@1.00 | -5.782 (2.30) | -2.625 | -3.157 (2.29) | -1.19 / -1.97 | -0.455 | 817 / 204.2 | 19.2 / 0.58 | 1.81 | 97.7 | 38.0 / -8.72 | 2.00 |
| 2 | 0.25 | R0 | C5@1.02 | -4.630 (2.38) | -2.625 | -2.005 (2.37) | -0.99 / -1.02 | -0.455 | 777 / 194.2 | 30.0 / 0.91 | 1.81 | 97.8 | 38.2 / -7.45 | 2.00 |
| 2 | 0.25 | R1 | C4 | -4.220 (1.78) | -2.625 | -1.595 (1.76) | -0.73 / -0.86 | -0.260 | 850 / 212.5 | 0.0 / 0.00 | 1.82 | 98.8 | 25.0 / -5.73 | 2.00 |
| 2 | 0.25 | R1 | C5@0.98 | -4.130 (1.82) | -2.625 | -1.505 (1.80) | -0.26 / -1.25 | -0.260 | 821 / 205.2 | 7.5 / 0.16 | 1.83 | 98.8 | 24.2 / -5.65 | 2.00 |
| 2 | 0.25 | R1 | C5@1.00 | -4.495 (1.87) | -2.625 | -1.870 (1.85) | -0.36 / -1.51 | -0.260 | 802 / 200.5 | 11.0 / 0.25 | 1.81 | 99.3 | 25.5 / -5.44 | 2.00 |
| 2 | 0.25 | R1 | C5@1.02 | -3.932 (1.88) | -2.625 | -1.307 (1.87) | -0.20 / -1.10 | -0.360 | 777 / 194.2 | 19.5 / 0.53 | 1.82 | 98.9 | 26.8 / -5.34 | 2.00 |
| 2 | 0.25 | R2 | C4 | -4.082 (0.84) | -2.625 | -1.457 (0.81) | -0.65 / -0.81 | -0.238 | 811 / 202.8 | 0.0 / 0.00 | 1.84 | 99.3 | 12.8 / -5.00 | 2.00 |
| 2 | 0.25 | R2 | C5@0.98 | -4.302 (0.83) | -2.625 | -1.677 (0.80) | -0.66 / -1.02 | -0.238 | 784 / 196.0 | 5.8 / 0.13 | 1.83 | 99.6 | 12.2 / -4.78 | 2.00 |
| 2 | 0.25 | R2 | C5@1.00 | -4.335 (0.83) | -2.625 | -1.710 (0.79) | -0.69 / -1.02 | -0.238 | 775 / 193.8 | 8.0 / 0.19 | 1.83 | 99.7 | 12.2 / -4.79 | 2.00 |
| 2 | 0.25 | R2 | C5@1.02 | -4.202 (0.81) | -2.625 | -1.577 (0.78) | -0.72 / -0.86 | -0.238 | 744 / 186.0 | 16.2 / 0.47 | 1.84 | 100.1 | 11.2 / -4.03 | 2.00 |
| 2 | 0.50 | R0 | C4 | -2.930 (2.38) | -2.625 | -0.305 (2.37) | 0.47 / -0.78 | -0.465 | 454 / 227.0 | 0.0 / 0.00 | 1.82 | 94.2 | 39.0 / -10.51 | 2.00 |
| 2 | 0.50 | R0 | C5@0.98 | -3.424 (2.38) | -2.625 | -0.799 (2.36) | 0.14 / -0.94 | -0.465 | 422 / 211.0 | 14.0 / 0.24 | 1.84 | 94.5 | 35.0 / -10.63 | 2.00 |
| 2 | 0.50 | R0 | C5@1.00 | -3.159 (2.36) | -2.625 | -0.534 (2.35) | 0.07 / -0.60 | -0.465 | 410 / 205.0 | 19.5 / 0.35 | 1.84 | 94.7 | 33.5 / -10.10 | 2.00 |
| 2 | 0.50 | R0 | C5@1.02 | -3.089 (2.46) | -2.625 | -0.464 (2.44) | -0.47 / 0.01 | -0.465 | 397 / 198.5 | 26.0 / 0.48 | 1.83 | 94.7 | 35.5 / -9.93 | 2.00 |
| 2 | 0.50 | R1 | C4 | -2.900 (2.22) | -2.625 | -0.275 (2.21) | 1.04 / -1.32 | -0.465 | 443 / 221.5 | 0.0 / 0.00 | 1.83 | 95.3 | 32.5 / -8.94 | 2.00 |
| 2 | 0.50 | R1 | C5@0.98 | -3.384 (2.21) | -2.625 | -0.759 (2.20) | 0.68 / -1.44 | -0.465 | 417 / 208.5 | 11.5 / 0.21 | 1.84 | 95.7 | 30.0 / -9.03 | 2.00 |
| 2 | 0.50 | R1 | C5@1.00 | -3.954 (2.15) | -2.625 | -1.329 (2.14) | 0.61 / -1.94 | -0.465 | 404 / 202.0 | 16.5 / 0.31 | 1.84 | 96.1 | 28.5 / -9.03 | 2.00 |
| 2 | 0.50 | R1 | C5@1.02 | -4.144 (2.15) | -2.625 | -1.519 (2.14) | 0.10 / -1.62 | -0.465 | 391 / 195.5 | 22.5 / 0.42 | 1.83 | 96.0 | 29.0 / -9.35 | 2.00 |
| 2 | 0.50 | R2 | C4 | -3.895 (1.25) | -2.625 | -1.270 (1.22) | -0.80 / -0.47 | -0.360 | 423 / 211.5 | 0.0 / 0.00 | 1.84 | 96.4 | 20.5 / -8.66 | 2.00 |
| 2 | 0.50 | R2 | C5@0.98 | -4.044 (1.23) | -2.625 | -1.419 (1.21) | -0.87 / -0.55 | -0.360 | 396 / 198.0 | 10.5 / 0.20 | 1.84 | 97.4 | 17.5 / -7.39 | 2.00 |
| 2 | 0.50 | R2 | C5@1.00 | -4.134 (1.23) | -2.625 | -1.509 (1.21) | -0.94 / -0.56 | -0.360 | 383 / 191.5 | 17.0 / 0.33 | 1.84 | 97.5 | 17.5 / -7.44 | 2.00 |
| 2 | 0.50 | R2 | C5@1.02 | -4.034 (1.24) | -2.625 | -1.409 (1.21) | -0.97 / -0.43 | -0.360 | 368 / 184.0 | 26.0 / 0.50 | 1.85 | 97.2 | 18.0 / -7.72 | 2.00 |

### T8-QUEUE. C4 / C5 census model, core in the 71 opened windows, k = 2, maker fills QUEUE

| k | clip | rule | arm | net per 91 (se) | core net | accumulation (se) | H1 / H2 accum | worst window | maker fills / qty | taker qty / fees | mean matched pairs | avg matched pair cost c | unmatched qty / its result | max cost held |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2 | 0.25 | R0 | C4 | -4.667 (2.60) | -2.625 | -2.042 (2.59) | -0.91 / -1.14 | -0.455 | 909 / 227.2 | 0.0 / 0.00 | 1.80 | 96.6 | 42.8 / -8.97 | 2.00 |
| 2 | 0.25 | R0 | C5@0.98 | -4.977 (2.52) | -2.625 | -2.353 (2.50) | -0.47 / -1.89 | -0.455 | 853 / 213.2 | 11.8 / 0.39 | 1.80 | 97.3 | 40.0 / -8.39 | 2.00 |
| 2 | 0.25 | R0 | C5@1.00 | -5.345 (2.34) | -2.625 | -2.720 (2.33) | -1.00 / -1.72 | -0.455 | 823 / 205.8 | 18.8 / 0.56 | 1.81 | 97.5 | 39.0 / -8.56 | 2.00 |
| 2 | 0.25 | R0 | C5@1.02 | -4.652 (2.39) | -2.625 | -2.027 (2.38) | -1.00 / -1.03 | -0.455 | 783 / 195.8 | 29.5 / 0.90 | 1.81 | 97.5 | 39.2 / -7.83 | 2.00 |
| 2 | 0.25 | R1 | C4 | -4.390 (1.79) | -2.625 | -1.765 (1.78) | -0.79 / -0.97 | -0.260 | 852 / 213.0 | 0.0 / 0.00 | 1.83 | 98.6 | 24.5 / -6.17 | 2.00 |
| 2 | 0.25 | R1 | C5@0.98 | -4.522 (1.83) | -2.625 | -1.897 (1.82) | -0.56 / -1.34 | -0.260 | 821 / 205.2 | 7.5 / 0.17 | 1.83 | 98.8 | 24.2 / -6.09 | 2.00 |
| 2 | 0.25 | R1 | C5@1.00 | -4.512 (1.87) | -2.625 | -1.887 (1.85) | -0.34 / -1.55 | -0.260 | 802 / 200.5 | 10.8 / 0.26 | 1.81 | 99.2 | 25.2 / -5.52 | 2.00 |
| 2 | 0.25 | R1 | C5@1.02 | -4.192 (1.89) | -2.625 | -1.567 (1.88) | -0.17 / -1.40 | -0.360 | 775 / 193.8 | 19.5 / 0.54 | 1.82 | 98.9 | 26.2 / -5.57 | 2.00 |
| 2 | 0.25 | R2 | C4 | -3.935 (0.85) | -2.625 | -1.310 (0.82) | -0.55 / -0.76 | -0.238 | 812 / 203.0 | 0.0 / 0.00 | 1.84 | 99.1 | 13.0 / -5.14 | 2.00 |
| 2 | 0.25 | R2 | C5@0.98 | -4.185 (0.83) | -2.625 | -1.560 (0.80) | -0.56 / -0.99 | -0.238 | 787 / 196.8 | 5.2 / 0.12 | 1.83 | 99.4 | 12.5 / -4.92 | 2.00 |
| 2 | 0.25 | R2 | C5@1.00 | -4.252 (0.83) | -2.625 | -1.627 (0.80) | -0.63 / -0.99 | -0.238 | 777 / 194.2 | 8.0 / 0.20 | 1.83 | 99.4 | 12.8 / -5.03 | 2.00 |
| 2 | 0.25 | R2 | C5@1.02 | -4.085 (0.82) | -2.625 | -1.460 (0.78) | -0.64 / -0.82 | -0.238 | 749 / 187.2 | 16.0 / 0.47 | 1.84 | 99.7 | 12.2 / -4.53 | 2.00 |
| 2 | 0.50 | R0 | C4 | -2.960 (2.38) | -2.625 | -0.335 (2.37) | 0.48 / -0.82 | -0.465 | 456 / 228.0 | 0.0 / 0.00 | 1.82 | 93.8 | 40.0 / -10.94 | 2.00 |
| 2 | 0.50 | R0 | C5@0.98 | -3.409 (2.37) | -2.625 | -0.784 (2.36) | 0.15 / -0.93 | -0.465 | 427 / 213.5 | 13.5 / 0.23 | 1.84 | 93.8 | 36.0 / -11.58 | 2.00 |
| 2 | 0.50 | R0 | C5@1.00 | -3.144 (2.36) | -2.625 | -0.519 (2.35) | 0.08 / -0.59 | -0.465 | 415 / 207.5 | 19.0 / 0.34 | 1.85 | 94.0 | 34.5 / -11.05 | 2.00 |
| 2 | 0.50 | R0 | C5@1.02 | -3.099 (2.46) | -2.625 | -0.474 (2.45) | -0.49 / 0.02 | -0.465 | 401 / 200.5 | 26.0 / 0.48 | 1.84 | 94.0 | 36.5 / -10.89 | 2.00 |
| 2 | 0.50 | R1 | C4 | -2.885 (2.21) | -2.625 | -0.260 (2.20) | 1.10 / -1.36 | -0.465 | 444 / 222.0 | 0.0 / 0.00 | 1.82 | 95.2 | 34.0 / -9.03 | 2.00 |
| 2 | 0.50 | R1 | C5@0.98 | -3.304 (2.20) | -2.625 | -0.679 (2.19) | 0.75 / -1.43 | -0.465 | 420 / 210.0 | 11.5 / 0.21 | 1.84 | 95.1 | 31.5 / -9.65 | 2.00 |
| 2 | 0.50 | R1 | C5@1.00 | -3.874 (2.14) | -2.625 | -1.249 (2.13) | 0.68 / -1.93 | -0.465 | 407 / 203.5 | 16.5 / 0.31 | 1.84 | 95.6 | 30.0 / -9.65 | 2.00 |
| 2 | 0.50 | R1 | C5@1.02 | -4.119 (2.15) | -2.625 | -1.494 (2.13) | 0.12 / -1.61 | -0.465 | 393 / 196.5 | 23.0 / 0.43 | 1.83 | 95.5 | 30.5 / -9.99 | 2.00 |
| 2 | 0.50 | R2 | C4 | -3.590 (1.22) | -2.625 | -0.965 (1.19) | -0.48 / -0.48 | -0.360 | 427 / 213.5 | 0.0 / 0.00 | 1.85 | 95.9 | 21.5 / -9.03 | 2.00 |
| 2 | 0.50 | R2 | C5@0.98 | -3.729 (1.21) | -2.625 | -1.104 (1.18) | -0.55 / -0.56 | -0.360 | 399 / 199.5 | 10.5 / 0.20 | 1.85 | 97.1 | 18.0 / -7.59 | 2.00 |
| 2 | 0.50 | R2 | C5@1.00 | -3.819 (1.21) | -2.625 | -1.194 (1.18) | -0.62 / -0.57 | -0.360 | 386 / 193.0 | 17.0 / 0.33 | 1.85 | 97.1 | 18.0 / -7.64 | 2.00 |
| 2 | 0.50 | R2 | C5@1.02 | -3.764 (1.22) | -2.625 | -1.139 (1.19) | -0.70 / -0.44 | -0.360 | 369 / 184.5 | 27.0 / 0.52 | 1.86 | 96.8 | 18.5 / -7.93 | 2.00 |

### T9. C4 only (no taker), every k and clip, THROUGH, 71 opened windows

| k | clip | rule | arm | net per 91 (se) | core net | accumulation (se) | H1 / H2 accum | worst window | maker fills / qty | taker qty / fees | mean matched pairs | avg matched pair cost c | unmatched qty / its result | max cost held |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 0.25 | R0 | C4 | -4.445 (2.48) | -2.625 | -1.820 (2.47) | -1.10 / -0.72 | -0.460 | 911 / 227.8 | 0.0 / 0.00 | 1.82 | 96.7 | 40.2 / -8.66 | 2.00 |
| 1 | 0.25 | R1 | C4 | -3.747 (1.84) | -2.625 | -1.122 (1.83) | 0.09 / -1.21 | -0.285 | 864 / 216.0 | 0.0 / 0.00 | 1.84 | 98.4 | 25.0 / -5.82 | 2.00 |
| 1 | 0.25 | R2 | C4 | -3.692 (0.83) | -2.625 | -1.067 (0.80) | -0.67 / -0.40 | -0.220 | 822 / 205.5 | 0.0 / 0.00 | 1.86 | 99.4 | 12.0 / -4.43 | 2.00 |
| 1 | 0.50 | R0 | C4 | -2.260 (2.23) | -2.625 | 0.365 (2.23) | -0.09 / 0.46 | -0.415 | 450 / 225.0 | 0.0 / 0.00 | 1.85 | 94.9 | 33.0 / -8.99 | 2.00 |
| 1 | 0.50 | R1 | C4 | -2.080 (2.11) | -2.625 | 0.545 (2.10) | 0.21 / 0.33 | -0.405 | 440 / 220.0 | 0.0 / 0.00 | 1.84 | 95.7 | 29.0 / -7.78 | 2.00 |
| 1 | 0.50 | R2 | C4 | -3.745 (1.36) | -2.625 | -1.120 (1.34) | -0.81 / -0.31 | -0.325 | 427 / 213.5 | 0.0 / 0.00 | 1.83 | 95.6 | 24.5 / -9.48 | 2.00 |
| 2 | 0.25 | R0 | C4 | -4.637 (2.62) | -2.625 | -2.012 (2.60) | -1.12 / -0.89 | -0.455 | 910 / 227.5 | 0.0 / 0.00 | 1.80 | 96.6 | 43.5 / -8.96 | 2.00 |
| 2 | 0.25 | R1 | C4 | -4.220 (1.78) | -2.625 | -1.595 (1.76) | -0.73 / -0.86 | -0.260 | 850 / 212.5 | 0.0 / 0.00 | 1.82 | 98.8 | 25.0 / -5.73 | 2.00 |
| 2 | 0.25 | R2 | C4 | -4.082 (0.84) | -2.625 | -1.457 (0.81) | -0.65 / -0.81 | -0.238 | 811 / 202.8 | 0.0 / 0.00 | 1.84 | 99.3 | 12.8 / -5.00 | 2.00 |
| 2 | 0.50 | R0 | C4 | -2.930 (2.38) | -2.625 | -0.305 (2.37) | 0.47 / -0.78 | -0.465 | 454 / 227.0 | 0.0 / 0.00 | 1.82 | 94.2 | 39.0 / -10.51 | 2.00 |
| 2 | 0.50 | R1 | C4 | -2.900 (2.22) | -2.625 | -0.275 (2.21) | 1.04 / -1.32 | -0.465 | 443 / 221.5 | 0.0 / 0.00 | 1.83 | 95.3 | 32.5 / -8.94 | 2.00 |
| 2 | 0.50 | R2 | C4 | -3.895 (1.25) | -2.625 | -1.270 (1.22) | -0.80 / -0.47 | -0.360 | 423 / 211.5 | 0.0 / 0.00 | 1.84 | 96.4 | 20.5 / -8.66 | 2.00 |
| 3 | 0.25 | R0 | C4 | -4.542 (2.20) | -2.625 | -1.918 (2.19) | -1.17 / -0.75 | -0.415 | 899 / 224.8 | 0.0 / 0.00 | 1.79 | 96.5 | 41.8 / -8.98 | 2.00 |
| 3 | 0.25 | R1 | C4 | -4.625 (1.66) | -2.625 | -2.000 (1.65) | -1.49 / -0.51 | -0.328 | 830 / 207.5 | 0.0 / 0.00 | 1.78 | 98.7 | 25.5 / -6.22 | 2.00 |
| 3 | 0.25 | R2 | C4 | -4.227 (0.77) | -2.625 | -1.602 (0.74) | -0.89 / -0.71 | -0.230 | 792 / 198.0 | 0.0 / 0.00 | 1.81 | 100.0 | 11.5 / -4.18 | 2.00 |
| 3 | 0.50 | R0 | C4 | -3.390 (2.36) | -2.625 | -0.765 (2.35) | 0.28 / -1.04 | -0.445 | 444 / 222.0 | 0.0 / 0.00 | 1.84 | 95.3 | 31.0 / -9.58 | 2.00 |
| 3 | 0.50 | R1 | C4 | -3.765 (2.04) | -2.625 | -1.140 (2.03) | 0.15 / -1.29 | -0.440 | 433 / 216.5 | 0.0 / 0.00 | 1.84 | 96.0 | 25.5 / -9.03 | 2.00 |
| 3 | 0.50 | R2 | C4 | -4.440 (1.31) | -2.625 | -1.815 (1.28) | -0.21 / -1.60 | -0.450 | 416 / 208.0 | 0.0 / 0.00 | 1.83 | 97.5 | 19.0 / -7.67 | 2.00 |

### T10. C4 only, core in every window (ALL91), THROUGH

| k | clip | rule | arm | net per 91 (se) | core net | accumulation (se) | H1 / H2 accum | worst window | maker fills / qty | taker qty / fees | mean matched pairs | avg matched pair cost c | unmatched qty / its result | max cost held |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 0.25 | R0 | C4 | -6.864 (3.26) | -3.327 | -3.537 (3.26) | -2.50 / -1.03 | -0.460 | 1190 / 297.5 | 0.0 / 0.00 | 1.75 | 96.9 | 69.0 / -11.81 | 2.00 |
| 1 | 0.25 | R1 | C4 | -5.447 (2.38) | -3.327 | -2.120 (2.38) | -0.24 / -1.88 | -0.393 | 1075 / 268.8 | 0.0 / 0.00 | 1.76 | 99.2 | 39.8 / -6.71 | 2.00 |
| 1 | 0.25 | R2 | C4 | -5.367 (0.82) | -3.327 | -2.040 (0.82) | -1.51 / -0.53 | -0.220 | 1006 / 251.5 | 0.0 / 0.00 | 1.79 | 99.8 | 16.5 / -5.70 | 2.00 |
| 1 | 0.50 | R0 | C4 | -6.337 (3.23) | -3.327 | -3.010 (3.23) | -1.90 / -1.11 | -0.492 | 593 / 296.5 | 0.0 / 0.00 | 1.77 | 95.3 | 65.5 / -13.85 | 2.00 |
| 1 | 0.50 | R1 | C4 | -5.667 (3.09) | -3.327 | -2.340 (3.09) | -1.58 / -0.76 | -0.465 | 572 / 286.0 | 0.0 / 0.00 | 1.77 | 96.0 | 55.0 / -12.04 | 2.00 |
| 1 | 0.50 | R2 | C4 | -7.257 (1.41) | -3.327 | -3.930 (1.41) | -2.25 / -1.68 | -0.330 | 527 / 263.5 | 0.0 / 0.00 | 1.76 | 96.4 | 34.5 / -13.07 | 2.00 |
| 2 | 0.25 | R0 | C4 | -6.067 (3.22) | -3.327 | -2.740 (3.22) | -2.33 / -0.41 | -0.455 | 1182 / 295.5 | 0.0 / 0.00 | 1.74 | 96.6 | 69.5 / -11.46 | 2.00 |
| 2 | 0.25 | R1 | C4 | -5.552 (2.21) | -3.327 | -2.225 (2.22) | -1.03 / -1.19 | -0.405 | 1081 / 270.2 | 0.0 / 0.00 | 1.76 | 98.7 | 40.2 / -7.65 | 2.00 |
| 2 | 0.25 | R2 | C4 | -5.707 (0.84) | -3.327 | -2.380 (0.84) | -1.19 / -1.20 | -0.238 | 992 / 248.0 | 0.0 / 0.00 | 1.77 | 100.0 | 17.5 / -5.71 | 2.00 |
| 2 | 0.50 | R0 | C4 | -7.337 (3.13) | -3.327 | -4.010 (3.13) | -1.75 / -2.27 | -0.465 | 588 / 294.0 | 0.0 / 0.00 | 1.75 | 95.3 | 67.0 / -14.84 | 2.00 |
| 2 | 0.50 | R1 | C4 | -6.782 (2.86) | -3.327 | -3.455 (2.86) | -1.04 / -2.41 | -0.465 | 567 / 283.5 | 0.0 / 0.00 | 1.76 | 96.3 | 54.5 / -12.70 | 2.00 |
| 2 | 0.50 | R2 | C4 | -5.507 (1.44) | -3.327 | -2.180 (1.43) | -1.82 / -0.36 | -0.360 | 525 / 262.5 | 0.0 / 0.00 | 1.77 | 96.8 | 30.5 / -10.68 | 2.00 |
| 3 | 0.25 | R0 | C4 | -4.622 (2.99) | -3.327 | -1.295 (2.99) | -1.64 / 0.34 | -0.425 | 1146 / 286.5 | 0.0 / 0.00 | 1.73 | 96.4 | 62.0 / -10.27 | 2.00 |
| 3 | 0.25 | R1 | C4 | -5.005 (2.28) | -3.327 | -1.677 (2.27) | -1.64 / -0.04 | -0.388 | 1055 / 263.8 | 0.0 / 0.00 | 1.74 | 98.6 | 38.8 / -7.25 | 2.00 |
| 3 | 0.25 | R2 | C4 | -5.185 (0.80) | -3.327 | -1.857 (0.80) | -1.14 / -0.72 | -0.230 | 980 / 245.0 | 0.0 / 0.00 | 1.76 | 100.1 | 15.5 / -5.04 | 2.00 |
| 3 | 0.50 | R0 | C4 | -6.167 (3.07) | -3.327 | -2.840 (3.07) | -1.21 / -1.64 | -0.445 | 579 / 289.5 | 0.0 / 0.00 | 1.76 | 95.5 | 59.5 / -13.34 | 2.00 |
| 3 | 0.50 | R1 | C4 | -6.157 (2.80) | -3.327 | -2.830 (2.79) | -0.95 / -1.88 | -0.440 | 558 / 279.0 | 0.0 / 0.00 | 1.76 | 96.4 | 49.0 / -11.90 | 2.00 |
| 3 | 0.50 | R2 | C4 | -6.122 (1.37) | -3.327 | -2.795 (1.37) | -1.50 / -1.30 | -0.450 | 521 / 260.5 | 0.0 / 0.00 | 1.77 | 97.1 | 29.5 / -10.81 | 2.00 |

OPENED71 THROUGH: 72 arms; accumulation min -3.157 (OPENED71|THROUGH|k2|q0.25|R0|C5@1.00), max 0.545 (OPENED71|THROUGH|k1|q0.50|R1|C4); arms positive by more than 1 se: 0; arms with whole-window net > 0: 0

OPENED71 QUEUE: 72 arms; accumulation min -2.720 (OPENED71|QUEUE|k2|q0.25|R0|C5@1.00), max 1.095 (OPENED71|QUEUE|k1|q0.50|R0|C4); arms positive by more than 1 se: 0; arms with whole-window net > 0: 0

ALL91 THROUGH: 72 arms; accumulation min -5.195 (ALL91|THROUGH|k3|q0.50|R1|C5@1.02), max -1.198 (ALL91|THROUGH|k3|q0.25|R1|C5@1.02); arms positive by more than 1 se: 0; arms with whole-window net > 0: 0

ALL91 QUEUE: 72 arms; accumulation min -4.710 (ALL91|QUEUE|k3|q0.50|R1|C5@1.02), max -0.258 (ALL91|QUEUE|k3|q0.25|R1|C5@1.02); arms positive by more than 1 se: 0; arms with whole-window net > 0: 0

### T11. Adverse selection of C4 maker fills (R0, clip 0.50), OPENED71|THROUGH|k1

| fills | n | mean price c | win rate | settlement - price, c per share (se) |
|---|---|---|---|---|
| ALL | 450 | 44.1 | 0.442 | 0.2 (2.3) |
| fallen | 292 | 36.9 | 0.414 | 4.5 (2.8) |
| fallen|t:0-60 | 221 | 41.2 | 0.484 | 7.2 (3.4) |
| fallen|t:120-180 | 13 | 21.3 | 0.154 | -5.9 (10.7) |
| fallen|t:180-270 | 24 | 11.5 | 0.083 | -3.1 (5.1) |
| fallen|t:60-120 | 34 | 33.0 | 0.294 | -3.6 (7.0) |
| not_fallen | 158 | 57.3 | 0.494 | -7.9 (4.0) |
| not_fallen|t:0-60 | 152 | 57.4 | 0.487 | -8.8 (4.1) |
| not_fallen|t:60-120 | 6 | 54.0 | 0.667 | 12.7 (17.6) |
| side:DOWN | 229 | 43.7 | 0.424 | -1.3 (3.2) |
| side:UP | 221 | 44.4 | 0.462 | 1.7 (3.3) |
| t:0-60 | 373 | 47.8 | 0.485 | 0.7 (2.6) |
| t:120-180 | 13 | 21.3 | 0.154 | -5.9 (10.7) |
| t:180-270 | 24 | 11.5 | 0.083 | -3.1 (5.1) |
| t:60-120 | 40 | 36.1 | 0.350 | -1.1 (6.5) |

### T11. Adverse selection of C4 maker fills (R0, clip 0.50), OPENED71|THROUGH|k2

| fills | n | mean price c | win rate | settlement - price, c per share (se) |
|---|---|---|---|---|
| ALL | 454 | 43.3 | 0.432 | -0.1 (2.2) |
| fallen | 295 | 35.4 | 0.390 | 3.6 (2.7) |
| fallen|t:0-60 | 206 | 41.0 | 0.471 | 6.1 (3.5) |
| fallen|t:120-180 | 17 | 14.7 | 0.176 | 2.9 (9.6) |
| fallen|t:180-270 | 29 | 11.4 | 0.069 | -4.5 (4.8) |
| fallen|t:60-120 | 43 | 32.7 | 0.302 | -2.4 (6.3) |
| not_fallen | 159 | 58.1 | 0.509 | -7.1 (3.9) |
| not_fallen|t:0-60 | 146 | 57.6 | 0.507 | -6.9 (4.2) |
| not_fallen|t:60-120 | 13 | 63.1 | 0.538 | -9.2 (10.4) |
| side:DOWN | 230 | 43.7 | 0.422 | -1.5 (3.2) |
| side:UP | 224 | 42.9 | 0.442 | 1.3 (3.2) |
| t:0-60 | 352 | 47.9 | 0.486 | 0.7 (2.7) |
| t:120-180 | 17 | 14.7 | 0.176 | 2.9 (9.6) |
| t:180-270 | 29 | 11.4 | 0.069 | -4.5 (4.8) |
| t:60-120 | 56 | 39.7 | 0.357 | -4.0 (5.4) |

### T11. Adverse selection of C4 maker fills (R0, clip 0.50), OPENED71|THROUGH|k3

| fills | n | mean price c | win rate | settlement - price, c per share (se) |
|---|---|---|---|---|
| ALL | 444 | 44.3 | 0.439 | -0.3 (2.3) |
| fallen | 280 | 35.9 | 0.393 | 3.4 (2.8) |
| fallen|t:0-60 | 180 | 41.2 | 0.461 | 5.0 (3.8) |
| fallen|t:120-180 | 19 | 22.7 | 0.211 | -1.7 (8.3) |
| fallen|t:180-270 | 19 | 11.3 | 0.000 | -11.3 (2.9) |
| fallen|t:60-120 | 62 | 32.2 | 0.371 | 4.9 (6.1) |
| not_fallen | 164 | 58.6 | 0.518 | -6.7 (3.9) |
| not_fallen|t:0-60 | 135 | 57.6 | 0.504 | -7.3 (4.4) |
| not_fallen|t:120-180 | 2 | 73.5 | 0.500 | -23.5 (32.5) |
| not_fallen|t:60-120 | 27 | 62.1 | 0.593 | -2.9 (8.2) |
| side:DOWN | 224 | 43.7 | 0.420 | -1.7 (3.2) |
| side:UP | 220 | 44.9 | 0.459 | 1.1 (3.3) |
| t:0-60 | 315 | 48.2 | 0.479 | -0.3 (2.9) |
| t:120-180 | 21 | 27.6 | 0.238 | -3.8 (8.0) |
| t:180-270 | 19 | 11.3 | 0.000 | -11.3 (2.9) |
| t:60-120 | 89 | 41.2 | 0.438 | 2.6 (4.9) |

### T11. Adverse selection of C4 maker fills (R0, clip 0.50), OPENED71|QUEUE|k2

| fills | n | mean price c | win rate | settlement - price, c per share (se) |
|---|---|---|---|---|
| ALL | 456 | 43.1 | 0.430 | -0.1 (2.2) |
| fallen | 296 | 35.4 | 0.392 | 3.8 (2.7) |
| fallen|t:0-60 | 211 | 40.9 | 0.469 | 6.0 (3.4) |
| fallen|t:120-180 | 18 | 15.1 | 0.167 | 1.6 (9.2) |
| fallen|t:180-270 | 28 | 12.3 | 0.107 | -1.6 (5.6) |
| fallen|t:60-120 | 39 | 31.5 | 0.282 | -3.3 (6.7) |
| not_fallen | 160 | 57.5 | 0.500 | -7.5 (3.9) |
| not_fallen|t:0-60 | 146 | 57.5 | 0.500 | -7.5 (4.2) |
| not_fallen|t:180-270 | 1 | 1.0 | 0.000 | -1.0 (0.0) |
| not_fallen|t:60-120 | 13 | 61.5 | 0.538 | -7.6 (11.0) |
| side:DOWN | 231 | 43.5 | 0.420 | -1.5 (3.2) |
| side:UP | 225 | 42.7 | 0.440 | 1.3 (3.2) |
| t:0-60 | 357 | 47.7 | 0.482 | 0.5 (2.7) |
| t:120-180 | 18 | 15.1 | 0.167 | 1.6 (9.2) |
| t:180-270 | 29 | 11.9 | 0.103 | -1.6 (5.4) |
| t:60-120 | 52 | 39.0 | 0.346 | -4.3 (5.7) |

Quote refusals summed over every C4/C5 arm (steps x sides): {"EXPOSURE": 530217, "JOINT": 14816, "PER_SIDE": 624664, "R1_PAIR": 148080, "R2_IMBALANCE": 203230, "UNMATCHED": 81629, "WINDOW_LOSS": 740}
