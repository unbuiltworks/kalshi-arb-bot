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
