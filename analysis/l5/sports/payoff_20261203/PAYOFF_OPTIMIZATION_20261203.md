# L5 dynamic inventory payoff optimisation (3 Dec 2026, issue #251)

Branch `claude/l5-dynamic-inventory-payoff-bh8snk`, from `release/pmus-edge-taker-86601f8a8` (0942596).
Development only: nothing deployed, armed or traded; production and Railway untouched.

## 1. What existed vs what was missing
* Existing: favourite ladder + pairing hedge admitted when `px + held-side avg <= PAIR_CAP 0.97`, sized to the unpaired
  contracts; brain `inventory_action` models a position as one "unpaired qty + avg cost"; admission = conservative fair - px
  - fee - AS + verified reward (0).
* Missing: P&L under **each** settlement outcome, sizing against it, lock recognition, profit protection, and refusal of
  value-destroying hedges / averaging down.

## 2. What was added (one module + one flag; no new controller/service)
* `src/pmus_l5_payoff.py` (pure): `pnl_if_yes = pos_yes - C`, `pnl_if_no = pos_no - C` (C = both costs; SELL proceeds already
  in cost; identical under PMUS netting). `buy_plan` maximises `J = q*edge + risk*min(outcomes)`; opening clip at `open_risk`
  (0 = engine admission decides); hedges capped at `hedge_max_cost`/contract and never past equalisation; once locked, no buy
  below `keep * locked`. Owner example (15Y@.45, 18N@.50, YES at .30) -> buys exactly 3, both outcomes +$1.35 (tested).
* Engine: `PMUS_L5_PAYOFF=1` (default **off**) re-sizes the single-level bid (openings, extensions, pairing hedges) and every
  simple-profile ladder addition. **Shrink/drop only**: price, side, all caps, pair-cost ceiling, final_gate, pauses, stops,
  lock unchanged. No fair / error -> engine decision stands. Logs `PAYOFF_DECISION`, `PAYOFF_LOCKED/UNLOCKED`.
* Not done (needs explicit approval): the 0.97 pair-cost ceiling in final_gate blocks portfolio-valid locks above
  `0.97 - avg`; measured as counterfactual `PX_*` only (small effect on this data).

## 3. Replay (SIMULATED; `sim_payoff.py`, harness vendored verbatim from the 3 Dec ATP replay)
Recorded public PMUS books (3 levels + traded shares) + intl fair from `data/l5-sports-evidence`; venue settlement for all
45 selectable markets; conservative queue-aware fills, no lookahead, nothing fills in >30 s gaps; failed accumulations,
adverse selection and residuals are all in the numbers. FIT = 28 Nov CFB live (17 mkts, 27 mh); TEST = 22 Nov NFL/NBA live
(7 mkts, 18 mh; intl age assumed 0, optimistic) and 29 Nov pregame (19 mkts, 0 trades in **every** config).

Settled trading P&L, USD (maker fees 0; rewards excluded: payable ~0 at this size):

| Config | FIT 28 Nov | TEST 22 Nov | Total | worst market |
|---|---|---|---|---|
| Existing controller, vol off | -0.178 | -1.625 | **-1.803** | -0.979 |
| Existing controller, vol on | +0.126 | -1.671 | **-1.546** | -0.985 |
| **Pre-registered pick** (best FIT net with FIT worst mkt >= -0.25): payoff r0.02 h0.02 AS 0.5c, vol off | +0.581 | **-0.488** | +0.093 | -0.580 |
| payoff r0.05 h0.02 AS 1c, vol off | +0.461 | +0.042 | +0.503 | -0.156 |
| payoff r0.05 h0.02 AS 1c, vol on | +0.156 | +0.111 | +0.267 | 0 |
| payoff r0 (pure EV) | +1.041 | -1.756 | -0.715 | -0.966 |
| Edge-accum existing / + payoff, vol off | -0.102 / +0.071 | | | |

Full grid (70 configs) in `result.json`.

## 4. Conclusion (plain)
* The payoff logic removes most of the existing controller's loss, which is **residual loss from averaging into a falling
  favourite** (existing residual -$1.95 vs pair cash +$0.15). The out-of-sample loss shrinks from -$1.63 to -$0.49 for the
  pre-registered pick, and turns slightly positive for neighbouring settings.
* It does **not** demonstrate material positive profit: positive settings trade 1-4 contracts over ~45 market-hours; cents of
  net; 2 live test days; no CI excludes 0. Opening edges after the conservative fair are ~0-5c and adverse selection eats them.
* Recommendation: if a maker campaign runs at all, run it with `PMUS_L5_PAYOFF=1` (it is strictly loss-reducing on this
  evidence and only shrinks orders). Do not expect it to make the maker lane profitable on its own.

## 5. Bounded live validation candidate (NOT authorized; requires explicit owner approval)
Existing release + this branch's flag only: `PMUS_L5_PAYOFF=1 PMUS_L5_PAYOFF_RISK=0.05 PMUS_L5_PAYOFF_HEDGE_MAX_COST=0.02
PMUS_L5_PAYOFF_AS_USD=0.01 PMUS_L5_PAYOFF_OPEN_RISK=0 PMUS_L5_PAYOFF_KEEP=0.5`, maker-only, existing $1 residual cap, $12 per
market, 0.2 clip, existing loss stop unchanged, one live slate, no concurrent change; success = settled net >= existing-
controller expectation and zero `PAYOFF_ERROR`. Must not overlap the active taker campaign without separate authorization.

## A / B / C: active payoff-driven generation (PMUS_L5_PAYOFF_ACTIVE)

All figures are **simulated, settled-outcome replay P&L** on public executable
books with the vendored conservative queue-aware fill model. No lookahead and no
favourable fills. Failed accumulations, adverse selection and residuals are
included. None of this is realized profit. FIT = 28 Nov CFB (c09/c10); TEST =
22 Nov NFL/NBA. The 29 Nov pregame set produced no trades in any config.

* **A**: the existing controller.
* **B**: payoff can only shrink or drop admitted orders (`PMUS_L5_PAYOFF=1`).
* **C**: B plus active generation (`PMUS_L5_PAYOFF_ACTIVE=1`). For each side,
  the brain scans the touch and up to 4 ticks deeper. It bids the price and
  quantity that most improve the whole position: locks, worst-case repair, or
  positive value. Quantity is max(clip, gap on the light side). After every
  fill the position is recomputed and the bid replenished or re-priced. Pair
  cap, campaign caps, price band, pauses and final_gate are unchanged.
  `C_only` = C with the legacy ladder off.

| config | FIT 28 Nov | TEST 22 Nov | total | contracts | locked-end mkts | failed seq | residual loss | pair cash | capital $·h | worst mkt |
|---|---|---|---|---|---|---|---|---|---|---|
| A_existing_voloff | -0.178 | -1.625 | -1.803 | 22.0 | 9 | 5 | -2.130 | +0.145 | 33.9 | -0.979 |
| B_shrink_r0.02_as0.005_voloff | +0.581 | -0.488 | +0.093 | 5.6 | 4 | 3 | -0.798 | +0.109 | 13.1 | -0.580 |
| C_active_r0.02_as0.005_voloff | +0.200 | -0.147 | +0.053 | 9.8 | 10 | 5 | -0.433 | +0.487 | 18.3 | -0.185 |
| B_shrink_r0.05_as0.01_voloff | +0.461 | +0.042 | +0.503 | 3.0 | 3 | 1 | -0.156 | +0.042 | 7.0 | -0.156 |
| C_active_r0.05_as0.01_voloff | +0.084 | -0.018 | +0.067 | 5.4 | 7 | 2 | -0.207 | +0.111 | 10.3 | -0.156 |
| C_active_r0.05_as0.02_voloff | +0.095 | +0.133 | +0.228 | 3.8 | 3 | 1 | -0.086 | +0.170 | 7.2 | -0.086 |
| C_active_r0.1_as0.01_voloff | +0.124 | +0.044 | +0.168 | 4.0 | 6 | 2 | -0.207 | +0.141 | 8.2 | -0.156 |
| C_active_r0.02_as0.01_voloff | +0.344 | +0.131 | +0.474 | 7.0 | 7 | 2 | -0.207 | +0.519 | 14.4 | -0.156 |
| C_only_r0.05_as0.01_voloff | +0.062 | +0.073 | +0.135 | 3.2 | 7 | 1 | -0.051 | +0.083 | 6.5 | -0.051 |
| A_existing_volon | +0.126 | -1.671 | -1.546 | 14.2 | 8 | 3 | -1.766 | +0.156 | 27.7 | -0.985 |
| B_shrink_r0.02_as0.005_volon | -0.091 | +0.182 | +0.091 | 3.0 | 3 | 2 | -0.218 | +0.050 | 10.6 | -0.109 |
| C_active_r0.02_as0.005_volon | -0.092 | -0.132 | -0.225 | 5.7 | 7 | 5 | -0.464 | +0.149 | 15.5 | -0.185 |
| B_shrink_r0.05_as0.01_volon | +0.156 | +0.111 | +0.267 | 2.2 | 2 | 0 | +0.000 | +0.044 | 6.1 | +0.000 |
| C_active_r0.05_as0.01_volon | +0.203 | -0.019 | +0.184 | 4.2 | 6 | 1 | -0.051 | +0.115 | 9.1 | -0.051 |
| C_active_r0.05_as0.02_volon | +0.006 | +0.102 | +0.108 | 2.2 | 1 | 1 | -0.086 | +0.048 | 6.0 | -0.086 |
| C_active_r0.1_as0.01_volon | +0.169 | +0.043 | +0.212 | 2.8 | 5 | 1 | -0.051 | +0.070 | 7.1 | -0.051 |
| C_active_r0.02_as0.01_volon | +0.201 | +0.149 | +0.350 | 4.2 | 5 | 1 | -0.051 | +0.106 | 12.3 | -0.051 |
| C_only_r0.05_as0.01_volon | +0.055 | -0.029 | +0.026 | 2.6 | 6 | 1 | -0.051 | +0.076 | 5.8 | -0.051 |
**Pre-registered pick.** The rule: best FIT net with worst market ≥ −0.25. It
picked `C_active_r0.02_as0.01_voloff` before TEST was scored.

| | A | C pick |
|---|---|---|
| FIT | −0.178 | +0.344 |
| TEST (out of sample) | −1.625 | **+0.131** |
| Total | −1.803 | **+0.474** |
| Markets locked (profit under both outcomes) at end | 9 | 7 |
| Failed accumulation sequences | 5 | 2 |
| Residual loss | −2.13 | −0.21 |
| Pair cash | +0.15 | **+0.52** |
| Capital-hours | 33.9 | 14.4 |
| Worst market | −0.98 | −0.16 |

* **C vs A.** C turns the controller's losses into small gains with about 2.3×
  less capital-time. Most of the improvement comes from avoided residual loss.
  The rest is pair cash that C actively generated.
* **C vs B.** At the same pre-registration, B is +0.09 and C is +0.47. The
  best B row (r0.05/as0.01, +0.50) is about equal to C, but it trades
  almost nothing: 3 contracts and 3 locked markets, against C's 7 contracts
  and 7 locked markets. C keeps a positive TEST result across more of the
  grid (vol on and off).
* **Scale.** Everything is in cents: about 30 market-hours, 10 traded markets
  and a few contracts. The CIs span zero. This is a direction, not proof.

### Legacy restrictions reported separately (C pick, both sets; not overridden for limits)
- **Favourite rule.** 14,277 C candidates are bids the legacy favourite rule
  would not have quoted. C places them, and the engine logs the refusal as
  `PAYOFF_ACTIVE legacy_refusal=...`. This is a strategy restriction, not a
  limit.
- **Pair cap.** The 0.97 pair cap (`final_gate`) blocked 383 attractive
  candidates, worth about $0.38 of objective value in total. The pair cap is
  a safety limit and is **kept**.
- **Candidate types.** 1,000 candidates would have locked both outcomes, and
  1,338 hedge candidates were lock-forming.
- **Churn.** The replay re-prices about 22.6k times on these books. Live, this
  needs hysteresis or a request budget before arming. In the engine, a
  resting bid is kept only while it sits at exactly the chosen price.

### Bounded live validation candidate (NOT armed, NOT deployed)
`PMUS_L5_PAYOFF=1 PMUS_L5_PAYOFF_ACTIVE=1 PMUS_L5_PAYOFF_RISK=0.02
PMUS_L5_PAYOFF_AS_USD=0.01`, on the existing simple best-bid profile, with
every existing cap. The next step is realtime shadow, scored action by action.
After that comes a one-market maker probe under the spring discipline.
Re-price hysteresis must be added first. Arming requires explicit
authorization.

## C under venue mechanics: repricing, request limits, latency, attribution, size

All figures are **simulated, settled-outcome replay P&L**: no lookahead and a
conservative fill model. Nothing here is realized.

Two **corrections** were made to the replay before the numbers below. The
earlier A/B/C section overstated C's churn.

1. **Ladder side.** The legacy ladder owns its side in the engine, where no
   ACTIVE bid is generated. The replay now does the same.
2. **Legacy cancels.** The vendored legacy `maker_pass` cancelled every
   payoff bid on the non-ladder side on every pass, and C then re-placed it.
   That caused about 80% of the churn. In the engine the payoff reconcile
   branch runs first, and the replay now matches.

**Venue models.** The production signed budget is 1 request/s for the whole
account, about 70% used live.

* **V1:** 0.1 requests/s per market, burst 3.
* **V2:** 0.05 requests/s per market, burst 2.

Every placement and every cancel spends a request. Cancels are never
deferred, while placements over budget are deferred. Latency is modelled on
the 3 s samples:

* a new bid rests from the next sample, with queue-ahead measured at that
  point;
* a cancelled bid can still fill for one more sample.

**Hysteresis** (`PO.retain`, engine `_payoff_retain`). A resting ACTIVE bid
keeps its queue place unless one of these holds:

* it adds no value at its own price, or there is no fair;
* it is larger than the position wants;
* a candidate beats it by more than max($0.01, 25%);
* its remainder is below half of what the position wants (replenish).

A touch move of up to 2 ticks costs a resting bid nothing. The knobs are
`PMUS_L5_PAYOFF_REPRICE_MIN_USD` and `PMUS_L5_PAYOFF_QUEUE_TICKS`.

Table columns, after the config name:

* FIT 28 Nov, TEST 22 Nov and total;
* contracts;
* locked-at-end markets;
* failed sequences;
* residual loss;
* pair cash;
* capital $·h;
* worst market;
* requests per market-hour;
* deferred placements;
* fills after cancel.

| config | FIT | TEST | total | ct | lockE | fail | resid loss | pair | cap$h | worst | req/mh | deferred | fill-after-cxl |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A_existing_ideal_voloff | -0.178 | -1.625 | -1.803 | 22.0 | 9 | 5 | -2.130 | +0.145 | 33.9 | -0.979 | 217 | 0 | 0 |
| A_existing_V1_voloff | +0.166 | -1.772 | -1.607 | 27.8 | 12 | 5 | -2.185 | +0.300 | 33.5 | -0.960 | 135 | 6259 | 37 |
| A_size1_V1_voloff | +0.140 | -1.860 | -1.720 | 20.0 | 3 | 2 | -1.980 | +0.260 | 23.5 | -0.990 | 10 | 131 | 3 |
| A_size5_V1_voloff | +0.700 | -9.300 | -8.600 | 100.0 | 3 | 2 | -9.900 | +1.300 | 117.6 | -4.950 | 10 | 131 | 3 |
| A_size10_V1_voloff | +1.400 | -18.600 | -17.200 | 200.0 | 3 | 2 | -19.800 | +2.600 | 235.3 | -9.900 | 10 | 131 | 3 |
| A_existing_ideal_volon | +0.126 | -1.671 | -1.546 | 14.2 | 8 | 3 | -1.766 | +0.156 | 27.7 | -0.985 | 151 | 0 | 0 |
| A_existing_V1_volon | -0.296 | -1.609 | -1.905 | 18.0 | 7 | 5 | -2.053 | +0.148 | 27.4 | -0.973 | 99 | 3117 | 27 |
| A_size1_V1_volon | +0.080 | -0.930 | -0.850 | 10.0 | 2 | 1 | -0.990 | +0.140 | 13.9 | -0.990 | 6 | 56 | 1 |
| A_size5_V1_volon | +0.400 | -4.650 | -4.250 | 50.0 | 2 | 1 | -4.950 | +0.700 | 69.7 | -4.950 | 6 | 56 | 1 |
| A_size10_V1_volon | +0.800 | -9.300 | -8.500 | 100.0 | 2 | 1 | -9.900 | +1.400 | 139.4 | -9.900 | 6 | 56 | 1 |
| C_nohyst_ideal_voloff | +0.297 | +0.129 | +0.426 | 6.6 | 7 | 2 | -0.207 | +0.470 | 12.3 | -0.156 | 205 | 0 | 0 |
| C_nohyst_V1_voloff | -0.196 | -0.407 | -0.603 | 7.2 | 8 | 7 | -1.055 | +0.230 | 11.7 | -0.314 | 128 | 4816 | 16 |
| C_hyst_ideal_voloff | +0.198 | +0.182 | +0.381 | 6.2 | 5 | 3 | -0.287 | +0.455 | 12.6 | -0.156 | 171 | 0 | 0 |
| C_hyst_V1_voloff | +0.035 | +0.025 | +0.060 | 6.7 | 7 | 6 | -0.625 | +0.250 | 11.8 | -0.244 | 105 | 3416 | 17 |
| C_hyst_V2_voloff | +0.084 | -0.027 | +0.057 | 6.5 | 8 | 7 | -0.664 | +0.119 | 10.9 | -0.270 | 65 | 5807 | 21 |
| C_hyst_V1_fixedqty_voloff | +0.077 | +0.025 | +0.103 | 7.0 | 6 | 5 | -0.623 | +0.072 | 11.9 | -0.244 | 106 | 3506 | 17 |
| C_hyst_V1_favonly_voloff | +0.231 | +0.085 | +0.316 | 5.0 | 6 | 2 | -0.258 | +0.198 | 8.9 | -0.156 | 94 | 2744 | 8 |
| C_size1_V1_voloff | +0.090 | -2.872 | -2.783 | 47.1 | 5 | 6 | -5.253 | +1.916 | 61.4 | -1.000 | 67 | 2591 | 13 |
| C_size5_V1_voloff | -5.817 | -20.276 | -26.093 | 214.8 | 3 | 8 | -35.891 | +6.986 | 298.4 | -5.000 | 80 | 4015 | 11 |
| C_size10_V1_voloff | -11.566 | -40.551 | -52.117 | 429.3 | 3 | 8 | -71.718 | +13.972 | 593.8 | -10.000 | 82 | 4117 | 11 |
| C_nohyst_ideal_volon | +0.147 | +0.148 | +0.295 | 4.8 | 6 | 5 | -0.217 | +0.114 | 11.0 | -0.085 | 192 | 0 | 0 |
| C_nohyst_V1_volon | +0.093 | +0.008 | +0.101 | 5.6 | 7 | 6 | -0.340 | +0.131 | 10.6 | -0.085 | 101 | 2889 | 10 |
| C_hyst_ideal_volon | +0.051 | +0.001 | +0.052 | 5.9 | 5 | 7 | -0.389 | +0.116 | 11.3 | -0.121 | 184 | 0 | 0 |
| C_hyst_V1_volon | +0.500 | -0.060 | +0.440 | 7.8 | 10 | 7 | -0.298 | +0.297 | 10.8 | -0.070 | 86 | 2331 | 10 |
| C_hyst_V2_volon | -0.045 | -0.066 | -0.111 | 6.9 | 8 | 7 | -0.515 | +0.171 | 10.2 | -0.166 | 58 | 4093 | 15 |
| C_hyst_V1_fixedqty_volon | +0.502 | -0.063 | +0.439 | 8.0 | 7 | 7 | -0.401 | +0.208 | 11.1 | -0.070 | 88 | 2386 | 11 |
| C_hyst_V1_favonly_volon | +0.323 | +0.070 | +0.393 | 4.2 | 5 | 0 | +0.000 | +0.090 | 8.3 | +0.000 | 74 | 1555 | 9 |
| C_size1_V1_volon | -1.140 | -2.493 | -3.633 | 76.3 | 7 | 10 | -7.903 | +1.349 | 72.7 | -1.000 | 65 | 2806 | 17 |
| C_size5_V1_volon | -20.398 | -23.393 | -43.792 | 339.9 | 5 | 11 | -49.021 | +4.693 | 347.5 | -5.000 | 64 | 2825 | 15 |
| C_size10_V1_volon | -35.929 | -35.663 | -71.592 | 716.1 | 6 | 10 | -83.265 | +10.598 | 674.1 | -9.999 | 66 | 2956 | 16 |

### Findings
* **Churn is fixed.** C ideal fell from 833 to 171 requests per market-hour.
  Under V1, C makes 86–106 requests per market-hour against 99–135 for A.
  C is now no heavier on the request budget than the existing controller.
* **Positive economics only partly survive realistic limits.** The full C
  with hysteresis under V1 made:
  * +0.06 with the vol pause off (TEST +0.025);
  * +0.44 with the vol pause on (TEST −0.06);
  * at V2, +0.06 and −0.11.

  That is still about $1.7–2.3 better than A (−1.6 / −1.9) under the same
  limits, but it is roughly break-even, not a demonstrated edge. The 0–1
  sample of latency costs C most of its ideal pair cash: placements are
  deferred and filled after cancel 10–21 times.
* **Attribution of C vs A under V1 with hysteresis** (vol pause off / on):

  | component | pause off | pause on |
  |---|---|---|
  | C − A total | +1.67 | +2.35 |
  | avoided residual loss (residual C − A) | +1.56 | +1.76 |
  | locked-payoff / pair cash (C − A) | −0.05 | +0.15 |
  | adaptive sizing (C − C with fixed clip qty) | −0.04 | +0.00 |
  | side selection (C − C restricted to legacy fav/pairing sides) | −0.26 | +0.05 |

  Almost the entire gain is **avoided residual loss**, which means not
  building the one-sided inventory the controller builds. Adaptive sizing
  is neutral. Generating bids on sides the legacy rule would not quote is
  neutral to negative.
* **The best variant is C with legacy side selection (`favonly`), V1:**

  | pause | FIT | TEST | total | failed sequences | worst market |
  |---|---|---|---|---|---|
  | off | +0.23 | +0.09 | +0.32 | 2 | −0.16 |
  | on | +0.32 | +0.07 | +0.39 | 0 | +0.00 |

  It is the only configuration positive on both FIT and TEST under both
  pause settings with realistic limits. It is exposed as
  `PMUS_L5_PAYOFF_ACTIVE_SIDES=legacy`.
* **Order size.** This is sim-only: residual cap 1× and per-market cap 12×
  the order size, with production limits untouched. Results get **worse,
  not better**, with size:

  | order size | C | A |
  |---|---|---|
  | $1 | −2.8 / −3.6 | −1.7 / −0.9 |
  | $5 | −26 / −44 | −8.6 / −4.3 |
  | $10 | −52 / −72 | −17 / −8.5 |

  Larger clips fill deeper into adverse moves, and the residual losses
  scale super-linearly while pair cash scales sub-linearly. Fills and
  profitability are **not** linear in size. Nothing supports sizing up.

### Release candidate (disarmed) and the bounded validation proposed for approval
The flags are default OFF and nothing is armed. If approved after the taker
campaign ends, the validation is:

* `PMUS_L5_PAYOFF=1 PMUS_L5_PAYOFF_ACTIVE=1 PMUS_L5_PAYOFF_ACTIVE_SIDES=legacy`
* `PMUS_L5_PAYOFF_RISK=0.02 PMUS_L5_PAYOFF_AS_USD=0.01`
* the existing simple best-bid profile with the vol pause on;
* every existing limit unchanged: $1 residual cap, $12 per market, 0.97
  pair cap, price band, loss stops;
* the production clip (not $1+);
* one market, maker-only, no taker, no automatic relaunch;
* settlement-audited, with labels simulated → submitted → filled →
  settled → realized.

**Stop rules:** the first settled loss beyond −$0.50, any cap breach, or
request deferrals above 20% of placements.

## After the lock: stop, continue under the floor, or reuse profit as risk? And is entry the cause of failed sequences?

**Scope.** This is replay only. The release candidate (RC1 = `a462a6c`
behaviour) is unchanged. The new `floor_abs` option in `PO.buy_plan`
defaults to None, and the engine never sets it.

**Base.** RC = C, legacy sides, hysteresis, V1 request budget/latency, with
the vol pause off and on. V2 (half the budget, longer latency) is included
for two variants. All numbers are simulated, settled replay results.

**Partial fills.** The worst outcome is the minimum of two linear functions
of the quantity, so it is concave. A quantity that holds the floor holds it
at every partial fill. Same-side resting bids count as filled ahead, and an
opposite-side bid is never assumed to fill. Fees are PMUS maker fees, which
are $0 in every row.

**Policies compared.**

* **stop**: no buy once locked.
* **full floor**: ratcheted floor equal to the peak locked worst outcome.
* **risk50**: floor = 50% of the peak.
* **new cycle 10c**: risk $0.10 below the peak, inside the existing caps.
  This one is replay only.

Table columns:

* config
* FIT 28 Nov, TEST 22 Nov and net
* locked-end markets
* final locked $
* peak lock $
* peak inventory (largest single market)
* failed sequences
* residual loss
* capital $·h
* fees
* requests per market-hour

| config | FIT | TEST | net | lockE | final locked $ (sum worst_end>0) | peak lock $ | peak inv (max mkt) | failed | resid loss | cap$h | fees | req/mh |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| RC_candidate_voloff | +0.231 | +0.085 | +0.316 | 6 | +0.198 | 0.198 | 1.20 | 2 | -0.258 | 8.9 | 0.000 | 94 |
| L_stop_at_lock_voloff | +0.231 | +0.085 | +0.316 | 6 | +0.198 | 0.198 | 1.20 | 2 | -0.258 | 8.9 | 0.000 | 92 |
| L_continue_full_floor_voloff | +0.231 | +0.085 | +0.316 | 6 | +0.198 | 0.198 | 1.20 | 2 | -0.258 | 8.9 | 0.000 | 92 |
| L_continue_risk50_voloff | +0.231 | +0.085 | +0.316 | 6 | +0.198 | 0.198 | 1.20 | 2 | -0.258 | 8.9 | 0.000 | 94 |
| E_payoff_entry_voloff | +0.128 | -0.095 | +0.034 | 6 | +0.080 | 0.085 | 0.41 | 1 | -0.135 | 5.6 | 0.000 | 28 |
| E_payoff_entry_full_floor_voloff | +0.123 | -0.095 | +0.028 | 6 | +0.085 | 0.085 | 0.40 | 1 | -0.135 | 5.6 | 0.000 | 25 |
| RC_V2_voloff | +0.023 | +0.138 | +0.161 | 3 | +0.026 | 0.026 | 0.60 | 4 | -0.634 | 8.6 | 0.000 | 59 |
| L_continue_full_floor_V2_voloff | +0.023 | +0.138 | +0.161 | 3 | +0.026 | 0.026 | 0.60 | 4 | -0.634 | 8.6 | 0.000 | 59 |
| RC_candidate_volon | +0.323 | +0.070 | +0.393 | 5 | +0.090 | 0.090 | 1.20 | 0 | +0.000 | 8.3 | 0.000 | 74 |
| L_stop_at_lock_volon | +0.323 | +0.070 | +0.393 | 5 | +0.090 | 0.090 | 1.20 | 0 | +0.000 | 8.3 | 0.000 | 70 |
| L_continue_full_floor_volon | +0.323 | +0.070 | +0.393 | 5 | +0.090 | 0.090 | 1.20 | 0 | +0.000 | 8.3 | 0.000 | 70 |
| L_continue_risk50_volon | +0.323 | +0.070 | +0.393 | 5 | +0.091 | 0.091 | 1.20 | 0 | +0.000 | 8.3 | 0.000 | 73 |
| E_payoff_entry_volon | +0.001 | -0.079 | -0.077 | 5 | +0.107 | 0.152 | 0.46 | 3 | -0.318 | 5.5 | 0.000 | 37 |
| E_payoff_entry_full_floor_volon | -0.014 | -0.079 | -0.092 | 5 | +0.152 | 0.152 | 0.40 | 3 | -0.318 | 5.5 | 0.000 | 36 |
| RC_V2_volon | +0.022 | +0.070 | +0.092 | 6 | +0.135 | 0.161 | 1.20 | 2 | -0.300 | 8.0 | 0.000 | 52 |
| L_continue_full_floor_V2_volon | +0.018 | +0.070 | +0.088 | 6 | +0.160 | 0.160 | 1.20 | 2 | -0.300 | 8.0 | 0.000 | 49 |
| L_new_cycle_risk10c_voloff | +0.231 | -0.129 | +0.102 | 5 | +0.192 | 0.198 | 1.20 | 3 | -0.466 | 9.5 | 0.000 | 101 |
| L_new_cycle_risk10c_volon | +0.323 | +0.141 | +0.465 | 4 | +0.072 | 0.090 | 1.20 | 0 | +0.000 | 9.0 | 0.000 | 83 |

### Findings
* **Continuing under the protected floor is allowed but almost never
  possible.** Stop, full floor and risk50 give identical results to the
  cent:

  | vol pause | net | failed sequences |
  |---|---|---|
  | off | +0.316 | 2 |
  | on | +0.393 | 0 |

  The floor blocked 3,700–5,400 post-lock bids. The reason is the economics
  of the locks themselves:
  * Every lock is a balanced pair of 0.2/0.2 or 0.6/0.6 contracts, worth
    0.6–3.6¢ (12.8¢ once).
  * At equal outcomes there is no surplus. Any one-leg buy lowers the other
    outcome by px × qty, about 9¢ for one 0.2 clip at 0.45.
  * Even 50% of the profit as risk capital funds only 0.006–0.13 contracts.

  So repeated accumulation *funded by locked profit* does not happen at the
  current clip: the profit cushion is 3–15× smaller than one leg.
* **New cycles risking fresh capital are mixed, not better.**

  | vol pause | new cycle 10c net | RC net | change | failed sequences |
  |---|---|---|---|---|
  | on | +0.465 | +0.393 | +0.07 | 0 (unchanged) |
  | off | +0.102 | +0.316 | −0.21 | 3 (RC: 2) |

  With the pause off, one locked market broke into a residual loss. This is
  ordinary re-entry risk, not protected accumulation. Nothing supports
  adopting it.
* **Locks repeat within a market only when the market fluctuates enough.**
  Navy–Charlotte cycled to 0.6/0.6 across three lock rounds under the
  existing rules. Elsewhere the second leg did not fill before settlement
  at a fee-safe price.
* **Entry is the source of every failed sequence.** Across all RC variants,
  each failed sequence:
  * opened with the legacy fixed clip;
  * filled one side only;
  * never locked.

  Failed accumulation is a failure to *complete*, not a failure in managing
  locked inventory.
* **Payoff-generated entry is not the fix.** Replacing the fixed-clip
  ladder opening with payoff-brain entries (ladder off):

  | vol pause | failed sequences | net | RC net |
  |---|---|---|---|
  | off | 1 (RC: 2) | +0.03 | +0.32 |
  | on | 3 (RC: 0) | −0.08 | +0.39 |

  Inventory management has improved, but how we *initiate* has not. The
  binding problem is entry selection: when an opening's second leg will
  fill inside the pair cap. Entry sizing is not the problem.

### Answer
Yes: a locked position is not a terminal state. With `floor_abs`, the brain
keeps buying while the ratcheted floor, every cap and positive objective
hold, including at every partial fill. On real fluctuations with realistic
execution, though, profit-funded repeat accumulation is essentially never
reachable at the current clip, because each lock earns cents and one more
leg risks more than that. Repeating needs new risk capital (re-entry),
which did not improve results. The next lever is the opening-entry
decision, not post-lock sizing. RC1 is unaffected and remains the
validation candidate.

## Maker accumulation / taker payoff completion (replay only)

`PO.taker_complete` is a pure function. Given the visible opposite-side asks,
it returns the IOC quantity that maximises the guaranteed (worst-outcome)
P&L. The trade is taken only if both outcomes stay at least +$0.005 after
the venue taker fee (`pmus_fees.taker_fee_order`). No fair value is used, and
no later fill is assumed.

The replay decides on every maker pass, after fills and book updates. It
does the following:

* **Execution.** The IOC executes against the *next* sample's book, one
  ~3 s sample of latency, at or below the planned limit, with partial fills
  allowed.
* **Requests.** Each IOC spends one request from the V1/V2 budget, and is
  deferred if no token is free.
* **Limits.** The 0.97 pair-cost cap and every market/residual cap are kept.
* **Netting.** PMUS netting is outcome-invariant: buying NO against held
  YES is a YES sell in venue terms, with the same two outcomes.
* **Rebates.** Maker rebates and the API taker rebate are *not* counted.

Configs, all on top of RC:

* **M**: maker-only completion, with lock opportunities counted in shadow.
* **T**: taker completion.
* **T_feeceil**: taker completion with the fee stressed to the exact
  theta·C·p(1−p) rounded *up* to the cent.
* **T_V2**: taker completion at half the request budget.
* **T_lat0**: taker completion at zero latency (an optimistic bound).
* **A ± taker**: the existing controller with and without taker completion.

All results are simulated, settled replay P&L.

| config | FIT | TEST | net | locked-end mkts | failed | resid loss | pair cash | cap$h | fees | taker orders | filled / partial / no-fill | locked after | lock opportunities (episodes) | deferred | blocked cap/pair |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| M_maker_only_RC_voloff | +0.231 | +0.085 | +0.316 | 6 | 2 | -0.258 | +0.198 | 8.9 | 0.000 | 0 | 0 / 0 / 0 | 0 | 13 | 0 | 0/96 |
| T_taker_complete_voloff | +0.149 | +0.040 | +0.189 | 13 | 0 | +0.000 | +0.140 | 9.0 | 0.010 | 13 | 13 / 0 / 0 | 13 | 13 | 44 | 0/41 |
| T_taker_complete_feeceil_voloff | -0.020 | +0.028 | +0.008 | 12 | 1 | -0.156 | +0.115 | 9.0 | 0.090 | 9 | 9 / 0 / 0 | 9 | 10 | 28 | 0/0 |
| T_taker_complete_V2_voloff | +0.226 | +0.094 | +0.320 | 14 | 0 | +0.000 | +0.252 | 8.8 | 0.010 | 14 | 14 / 0 / 0 | 14 | 14 | 63 | 0/46 |
| T_taker_complete_lat0_voloff | +0.149 | +0.040 | +0.189 | 13 | 0 | +0.000 | +0.140 | 9.0 | 0.010 | 13 | 13 / 0 / 0 | 13 | 13 | 44 | 0/41 |
| A_maker_only_V1_voloff | +0.166 | -1.772 | -1.607 | 12 | 5 | -2.185 | +0.300 | 33.5 | 0.000 | 0 | 0 / 0 / 0 | 0 | 17 | 0 | 0/292 |
| A_taker_complete_V1_voloff | +0.162 | -1.746 | -1.584 | 15 | 4 | -2.027 | +0.371 | 33.6 | 0.030 | 13 | 13 / 0 / 0 | 13 | 16 | 125 | 0/256 |
| M_maker_only_RC_volon | +0.323 | +0.070 | +0.393 | 5 | 0 | +0.000 | +0.090 | 8.3 | 0.000 | 0 | 0 / 0 / 0 | 0 | 8 | 0 | 0/76 |
| T_taker_complete_volon | +0.159 | +0.012 | +0.171 | 9 | 0 | +0.000 | +0.096 | 8.4 | 0.000 | 8 | 8 / 0 / 0 | 8 | 8 | 10 | 0/41 |
| T_taker_complete_feeceil_volon | +0.166 | +0.020 | +0.186 | 9 | 0 | +0.000 | +0.111 | 8.7 | 0.070 | 7 | 7 / 0 / 0 | 7 | 7 | 14 | 0/0 |
| T_taker_complete_V2_volon | +0.134 | +0.012 | +0.146 | 12 | 0 | +0.000 | +0.146 | 8.2 | 0.010 | 12 | 12 / 0 / 0 | 12 | 12 | 38 | 0/41 |
| T_taker_complete_lat0_volon | +0.159 | +0.012 | +0.171 | 9 | 0 | +0.000 | +0.096 | 8.4 | 0.000 | 8 | 8 / 0 / 0 | 8 | 8 | 10 | 0/41 |
| A_maker_only_V1_volon | -0.296 | -1.609 | -1.905 | 7 | 5 | -2.053 | +0.148 | 27.4 | 0.000 | 0 | 0 / 0 / 0 | 0 | 6 | 0 | 0/166 |
| A_taker_complete_V1_volon | -0.163 | -1.540 | -1.703 | 8 | 4 | -1.891 | +0.189 | 28.4 | 0.030 | 7 | 7 / 0 / 0 | 7 | 7 | 2 | 0/216 |

### Findings
* **Completion works mechanically.** All 8–14 IOCs per run filled in full,
  and every one left the market locked. With the 0.2-contract clip and
  visible depth, latency did not matter: lat0 is identical to one-sample
  latency.
* **It removes failed sequences.**

  | metric | RC maker-only | RC + taker completion |
  |---|---|---|
  | failed sequences (pause off / on) | 2 / 0 | 0 / 0 |
  | residual loss (pause off) | −0.26 | 0 |
  | markets locked at end, V1 | 6 / 5 | 13 / 9 |
  | markets locked at end, V2 | — | 14 / 12 |

* **It lowers net in this sample.**

  | pause | T, V1 | T, V2 | M (maker-only) |
  |---|---|---|---|
  | off | +0.19 | +0.32 | +0.32 |
  | on | +0.17 | +0.15 | +0.39 |

  Maker-only kept open residuals that happened to settle favourably
  (net residual about +0.12 / +0.30). Taker completion converts those
  into small certain locks. The CLAUDE.md evidence is that residual
  direction has no skill, so that residual gain is luck, not expected
  value.
* **Guaranteed component (pair cash, pause off / on).**

  | config | pair cash |
  |---|---|
  | M (maker-only) | 0.198 / 0.090 |
  | T, V1 | 0.140 / 0.096 |
  | T, V2 | 0.252 / 0.146 |

  Taker locks are priced worse than maker completions that eventually
  happen, so the expected-value gain is about zero. The change is a
  variance and tail reduction, not more profit.
* **Fees decide it.** At 0.2 contracts the venue's banker's rounding makes
  most taker fees $0.00 ($0.00–0.01 total). With the ceil-to-the-cent
  stress fee:
  * pause off falls to +0.008 (one failed sequence returns);
  * pause on gives +0.19.

  The lock margins (1–4¢) are about the size of one cent of fee, so the
  economics sit on fee rounding.
* **The legacy restriction, reported separately.** The 0.97 pair-cost cap
  blocked 41–46 taker-lock decisions per run where the after-fee lock was
  positive (pair cost between 0.97 and about 0.995). The cap is a safety
  limit and was kept.
* **Taker completion does not fix the existing controller.**

  | pause | A maker-only | A + taker completion |
  |---|---|---|
  | off | −1.61 | −1.58 |
  | on | −1.91 | −1.70 |

  Failed sequences go from 5 to 4. Most of A's one-sided inventory never
  becomes lockable inside the cap, so its problem stays entry selection.
* **Missed opportunities.** Maker-only had 13 / 8 lock-available episodes
  (pause off / on). The taker version took 13 / 8 of them; 44 / 10 passes
  were deferred by the request budget and executed on a later pass.

### Answer
Taker completion is mechanically sound and removes residual losses and
failed sequences. In this sample it does not add net profit: it trades
lucky residual outcomes for certain cent-sized locks, and its edge depends
on taker-fee rounding at tiny sizes. Recommendations:

* RC1 stays maker-only and unchanged.
* Selective taker completion is a candidate *risk control*, using
  `min_lock` at least 1¢ above the after-fee break-even. It is not a profit
  engine.
* No engine wiring or taker authorization is proposed on this evidence.

## Completion policy comparison: maker-only / taker now / adaptive / pair-cap replacement (replay only)

**Base.** RC (C, legacy sides, hysteresis, V1 request budget/latency). Each
policy is run with the venue fee rounding and with a conservative fee (exact
fee rounded up to the cent). The IOC executes on the next ~3 s book with
partial fills allowed. Rebates are excluded. All results are simulated,
settled replay P&L.

* **guaranteed** = pair cash, the locked P&L independent of the outcome.
* **directional** = the residual's settlement P&L.

**Policies.**

* **A**: maker-only completion (RC1).
* **B**: taker completion as soon as an after-fee lock of at least $0.005
  exists.
* **C**: adaptive. Take now only if the executable lock is at least the
  value of waiting:
  `p_fill·maker_lock − (1−p_fill)·0.15·unmatched$`, where:
  * `p_fill = 1−exp(−λ·T_rem)`;
  * λ is the market's own maker fill rate so far, with a 0.8/h prior;
  * T_rem is time to the scheduled end (the tape end is used as a proxy,
    capped at 2 h);
  * directional value is set to 0.
* **D**: B without the 0.97 pair cap for inventory-reducing taker
  completions, replaced by a minimum guaranteed after-fee profit of $0.01
  or $0.005. Replay only.

Table columns (no-fill orders are counted in the IOC column):

* config, net, FIT / TEST
* guaranteed, directional
* worst market, residual loss, failed sequences
* locked-end markets, lock cycles
* capital $·h, fees
* IOC filled / locked
* C wait passes
* cap-blocked opportunities taken under D: filled / locked / worst after $

| config | net | FIT / TEST | guaranteed (pair cash) | directional (residual) | worst mkt | residual loss | failed | locked-end mkts | lock cycles | cap$h | fees | IOC filled / locked | wait (C) | cap-D filled / locked / worst-after $ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A_maker_only_venue_voloff | +0.316 | +0.231 / +0.085 | +0.198 | +0.118 | -0.156 | -0.258 | 2 | 6 | 6 | 8.9 | 0.00 | 0 / 0 | 0 | 0 / 0 / +0.000 |
| B_taker_now_venue_voloff | +0.189 | +0.149 / +0.040 | +0.140 | +0.049 | +0.000 | +0.000 | 0 | 13 | 13 | 9.0 | 0.01 | 13 / 13 | 0 | 0 / 0 / +0.000 |
| C_adaptive_venue_voloff | +0.264 | +0.224 / +0.040 | +0.215 | +0.049 | +0.000 | +0.000 | 0 | 13 | 13 | 9.0 | 0.01 | 13 / 13 | 245 | 0 / 0 / +0.000 |
| D_nocap_min1c_venue_voloff | +0.052 | +0.004 / +0.048 | +0.159 | -0.107 | -0.156 | -0.156 | 1 | 12 | 12 | 9.0 | 0.01 | 11 / 11 | 0 | 0 / 0 / +0.000 |
| A_maker_only_ceil_voloff | +0.316 | +0.231 / +0.085 | +0.198 | +0.118 | -0.156 | -0.258 | 2 | 6 | 6 | 8.9 | 0.00 | 0 / 0 | 0 | 0 / 0 / +0.000 |
| B_taker_now_ceil_voloff | +0.008 | -0.020 / +0.028 | +0.115 | -0.107 | -0.156 | -0.156 | 1 | 12 | 12 | 9.0 | 0.09 | 9 / 9 | 0 | 0 / 0 / +0.000 |
| C_adaptive_ceil_voloff | +0.083 | +0.055 / +0.028 | +0.190 | -0.107 | -0.156 | -0.156 | 1 | 12 | 12 | 8.9 | 0.09 | 9 / 9 | 250 | 0 / 0 / +0.000 |
| D_nocap_min1c_ceil_voloff | +0.118 | +0.086 / +0.032 | +0.125 | -0.007 | -0.156 | -0.156 | 1 | 11 | 11 | 9.0 | 0.07 | 7 / 7 | 0 | 0 / 0 / +0.000 |
| A_maker_only_venue_volon | +0.393 | +0.323 / +0.070 | +0.090 | +0.302 | +0.000 | +0.000 | 0 | 5 | 5 | 8.3 | 0.00 | 0 / 0 | 0 | 0 / 0 / +0.000 |
| B_taker_now_venue_volon | +0.171 | +0.159 / +0.012 | +0.096 | +0.075 | +0.000 | +0.000 | 0 | 9 | 9 | 8.4 | 0.00 | 8 / 8 | 0 | 0 / 0 / +0.000 |
| C_adaptive_venue_volon | +0.171 | +0.159 / +0.012 | +0.096 | +0.075 | +0.000 | +0.000 | 0 | 9 | 9 | 8.4 | 0.00 | 8 / 8 | 0 | 0 / 0 / +0.000 |
| D_nocap_min1c_venue_volon | +0.199 | +0.178 / +0.021 | +0.124 | +0.075 | +0.000 | +0.000 | 0 | 9 | 9 | 8.4 | 0.00 | 7 / 7 | 0 | 0 / 0 / +0.000 |
| A_maker_only_ceil_volon | +0.393 | +0.323 / +0.070 | +0.090 | +0.302 | +0.000 | +0.000 | 0 | 5 | 5 | 8.3 | 0.00 | 0 / 0 | 0 | 0 / 0 / +0.000 |
| B_taker_now_ceil_volon | +0.186 | +0.166 / +0.020 | +0.111 | +0.075 | +0.000 | +0.000 | 0 | 9 | 10 | 8.7 | 0.07 | 7 / 7 | 0 | 0 / 0 / +0.000 |
| C_adaptive_ceil_volon | +0.193 | +0.173 / +0.020 | +0.118 | +0.075 | +0.000 | +0.000 | 0 | 9 | 10 | 8.7 | 0.06 | 6 / 6 | 5 | 0 / 0 / +0.000 |
| D_nocap_min1c_ceil_volon | +0.209 | +0.181 / +0.028 | +0.134 | +0.075 | +0.000 | +0.000 | 0 | 9 | 9 | 8.4 | 0.04 | 4 / 4 | 0 | 0 / 0 / +0.000 |
| D_nocap_min05c_venue_voloff | +0.181 | +0.141 / +0.040 | +0.132 | +0.049 | +0.000 | +0.000 | 0 | 13 | 13 | 9.0 | 0.01 | 13 / 13 | 0 | 4 / 4 / +0.021 |
| D_nocap_min05c_ceil_voloff | +0.008 | -0.020 / +0.028 | +0.115 | -0.107 | -0.156 | -0.156 | 1 | 12 | 12 | 9.0 | 0.09 | 9 / 9 | 0 | 0 / 0 / +0.000 |
| D_nocap_min05c_venue_volon | +0.165 | +0.153 / +0.011 | +0.089 | +0.075 | +0.000 | +0.000 | 0 | 9 | 9 | 8.4 | 0.00 | 8 / 8 | 0 | 4 / 4 / +0.021 |
| D_nocap_min05c_ceil_volon | +0.186 | +0.166 / +0.020 | +0.111 | +0.075 | +0.000 | +0.000 | 0 | 9 | 10 | 8.7 | 0.07 | 7 / 7 | 0 | 0 / 0 / +0.000 |

### Findings
* **C (adaptive) is the best taker policy, and the only one whose guaranteed
  profit beats maker-only.**
  * Venue fees, pause off: net +0.264, guaranteed +0.215 against A's
    +0.198, with 0 failed sequences, 0 residual loss and worst market
    0.000 (A: 2 failed, −0.258, −0.156).
  * Pause on, C equals B: +0.171, guaranteed +0.096 against A's +0.090,
    with 0 failed sequences.
  * C waited on 245–250 passes. Waiting let maker completions happen where
    they were likely, and the taker locked the rest.
* **A's extra net is directional.** A's net edge over the taker policies is
  its directional residual: +0.118 with the pause off and +0.302 with it on.
  On guaranteed P&L, C is at least as good as A.
* **The conservative fee hurts the pause-off runs.** One market's lock
  margin falls below a cent, so its taker completion is skipped and a
  −0.156 failed sequence returns:

  | config | net, ceil fee, pause off |
  |---|---|
  | B | +0.008 |
  | C | +0.083 |

  With the pause on, every taker variant gives +0.19 to +0.21 and 0 failed
  sequences under the ceil fee.
* **D: the 41–46 cap-blocked decisions are 4 actual opportunities**,
  repeated across passes. Re-executed against the real next-sample book,
  depth and fees:
  * at venue rounding, all 4 filled and locked, for a total guaranteed
    +$0.021;
  * with the conservative fee, none qualified;
  * at a $0.01 minimum, none qualified at the 0.2 clip, because
    0.2 × (1 − 0.97..0.995) is under 1¢.

  Net is slightly *lower* than B (+0.181 vs +0.189; +0.165 vs +0.171).
  Locking early at a 0.97–0.995 pair cost forecloses a cheaper maker
  completion. Replacing the cap gains nothing at this size. The cap stays.
* **Repeatable cycles.** Lock cycles equal locked-end markets in every run,
  one cycle per market. After a lock the RC brain does not open a new
  cycle in the same market (see the post-lock study). The
  maker-accumulate / taker-lock *cycle* is achieved once per market, not
  repeated.

### Answer
Use **C (adaptive maker/taker completion)** as the completion policy
candidate:

* It eliminated failed sequences and residual losses in 3 of the 4 runs.
  In the 4th, under the conservative fee, one sub-cent-margin lock was
  skipped and a −0.156 failed sequence returned.
* Its guaranteed P&L is at least A's in all four runs.
* It uses no extra capital: 8.9–9.0 capital-hours against A's 8.3–8.9.

Keep RC1 as the first validation and keep the 0.97 cap. C would be a
follow-on probe (RC2) needing separate taker authorization.
