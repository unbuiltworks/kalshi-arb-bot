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
