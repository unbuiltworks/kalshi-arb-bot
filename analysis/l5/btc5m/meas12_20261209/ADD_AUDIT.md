# BTC5m meas12 accumulation-add audit (`btc5m-meas12-20261209-2320z`)

Offline and read-only. The source is the Railway deploy logs of `l5-btc5m-live`, deployment a6006479, lane SHA `8b953f75`. The logs read are L5_BTC5M_STEP (628 lines), SESSION_REPORT, MIDWINDOW_SETTLEMENT and EFFECTIVE_CONFIG. Code line numbers refer to `8b953f75`. Labels follow CLAUDE.md. "Settled" means the lane's MIDWINDOW_SETTLEMENT record exists. "MODELED" means arithmetic only. Raw venue order ids are deliberately left out. The derived data is in `add_audit_data.json`.

## 1. Add decision funnel (accumulation windows; 2325z was lost to RECORDER_NOT_FRESH)

Step-level outcome of `accumulation_eval`. There is about 1 step per 5 s, which gives 50–52 steps per window.

| window | steps | no candidate | P stale/unreadable | core blocked (BOOK_UNUSABLE / cancelling) | too late | size<min | decided, refused by envelope | **placed** |
|---|---|---|---|---|---|---|---|---|
| 2335z | 51 | 28 | 7 | 14 | 0 | 0 | 0 | **2** |
| 2345z | 50 | 39 | 5 | 1 | 1 | 0 | 3 (`ENVELOPE:WORST_CASE_DAILY_LOSS`) | **1** |
| 2355z | 50 | 36 | 11 | 0 | 2 | 1 | 0 | **0** |
| 0005z | 51 | 35 | 3 | 12 | 0 | 0 | 0 | **1** |
| 0015z | 51 | 37 | 7 | 6 | 0 | 0 | 0 | **1** |

Why there was no candidate (candidate rows, both sides, summed over the 5 windows):

| reason | rows |
|---|---|
| `ACCUM_MARGINAL_EV_BELOW_MIN` (q_fill − bid < 0.01) | 170 |
| `ACCUM_NOT_HELD` (side not yet opened) | 69 |
| `ACCUM_SEL_DEEP_UNDERDOG` (mid < 0.35) | 64 |
| `ACCUM_SEL_UNDERDOG_WOULD_BE_HEAVY` | 32 |
| `ACCUM_BOUNDARY_PRICE` | 14 |
| `ACCUM_CORE_ORDER_ON_SIDE` / `SIDE_HAS_RESTING` | 7 |
| `ACCUM_CANDIDATE` | 9 |

Envelope refusals, all `WORST_CASE_DAILY_LOSS`, numbered 3, all in 2345z. No add was stopped by the side, unmatched, window-loss or exposure caps inside `_accumulate`, because `fits()` never halved a size.

## 2. Adds placed (5 placed, 4 filled; fees 0 on every order, maker 0 bp, venue-confirmed)

| window | side | px sent | qty | q / q_fill at decision | EV/ct decision | q at fill | EV/ct at fill (q_fill − px) | filled | completed later by core at | marginal pair |
|---|---|---|---|---|---|---|---|---|---|---|
| 2335z | UP | 0.60 | 0.02 | 0.652 / 0.614 | +0.0138 | 0.611 | −0.0276 | yes | DOWN 0.33 | 0.93 |
| 2335z | UP | 0.88 (decided 0.89; hybrid rung) | 0.01 | 0.931 / 0.906 | +0.0156 | – | – | no | – | – |
| 2345z | UP | 0.74 | 0.02 | 0.800 / 0.767 | +0.0274 | 0.792 | +0.0186 | yes | DOWN 0.28 | **1.02** |
| 0005z | DOWN | 0.57 | 0.01 | 0.625 / 0.586 | +0.0158 | 0.664 | +0.0563 | yes | UP 0.13 | 0.70 |
| 0015z | DOWN | 0.52 | 0.03 | 0.578 / 0.539 | +0.0187 | 0.529 | −0.0308 | yes | UP 0.47 | **0.99** |

"q at fill" is p_up at the first STEP after the fill. All candidate EVs are thin, between 0.014 and 0.027 per contract against the 0.01 minimum. Two of the four fills were below zero on the controller's own haircut measure by the time they filled, which is consistent with adverse selection.

## 3. Why an add is 0.01–0.03 contracts

- `clip_usd` = **0.05**. This is EFFECTIVE_CONFIG, from `L5_BTC5M_CLIP_USD`, overriding the default of 0.10 at `src/l5_btc5m_controller.py:99`.
- Size is computed at `src/l5_btc5m_controller.py:4748-4752`: `want = floor(clip * min(1, ev/0.05) * max(min(1,(t_left-45)/120), 0.25) / px)`. The constants are `full_edge_per_ct` 0.05 (:4531), `taper_s` 120 (:4537) and `min_t_left_s` 45.
- Worked example, 2345z: 0.05 × (0.0274/0.05 = 0.548) × ((120.4 − 45)/120 = 0.628) / 0.74 = 0.023, which floors to **0.02**. In 0015z: 0.05 × 0.374 × 1 / 0.52 = 0.036, giving 0.03.
- The underdog cap at :4754-4759 did not bind on any placed add. Every add was on the leader side, with mid ≥ 0.50.
- `fits()` at :4761-4788 never halved. Payoff sizing does not size the add: `sizing.payoff_sizing` sizes only core legs.
- So with this clip, edges of 0.014–0.027 give 28–55 % of a $0.05 clip.

## 4. Does the underdog-heavy guard force pairing?

The guard removed **96 candidate rows**: 64 deep-underdog and 32 would-be-heavy. Both checks run after the EV check, so every removed row had EV ≥ 0.01. On **91 steps** the guard removed the only side that qualified on EV. Its shrink path (:4754-4759) cut no placed add.

The guard does not create the pairs. Every one of the 4 filled adds was later completed by the **core straddle completion** (`STRADDLE_LEG` / `UNIFIED_MAKER_VIA_LEG`), which rebalances any unmatched inventory to 1:1. All 11 traded windows ended exactly matched. The guard only means that what gets added is the leader, so the completing leg is the underdog.

## 5. The 2345z pair at 1.02: individually justified, but the completion is a cap defect

- The add was UP 0.02 @ 0.74. At decision, EV was +0.0274/ct (q_fill 0.767), so under the controller's own model it was individually justified. The floor moved from +0.0040 to −0.0108, which is within the 0.0807 loss cap.
- The completion was DOWN 0.02 @ 0.28. The plan priced it at cap_price **0.42** = 0.96 − 0.5317. The figure 0.5317 is the **blended** UP average, which includes the 0.10 UP already matched at 0.49 (`src/l5_btc5m_controller.py:2963-2964`). The hybrid passive rung then posted it at 0.28.
- The marginal pair was therefore 1.02, and the window's whole-inventory pair cost was 0.1164/0.12 = **0.970 > `straddle_max_completed_pair_cost` 0.96**. 0015z repeats this at 0.1257/0.13 = **0.967** (marginal pair 0.99).
- The add path has no pair-cost check by design, because asymmetric inventory is allowed. The check that should have stopped it is the completion pair cap, applied to the whole inventory. Under that rule the cap price is (0.96 × 0.12 − 0.0638 − 0.047)/0.02 = **0.22**, so 0.28 is not bid. In 0015z the inventory rule gives 0.44 instead of 0.47.
- Settled consequence: the 2345z window settled +0.0036 (Win-Win) instead of +0.0040 for the matched pair alone. The add plus its completion cost −$0.0004.

## 6. Dynamic-sizing counterfactual (MODELED, not realized)

The model calls `l5_btc5m_dynamic_sizing.apply` on each add decision, using the same price, inventory reconstructed from fills, `resting=[]` and loss room 0.0807.

| decision | fixed qty | dynamic qty | robust edge/ct |
|---|---|---|---|
| 2335z UP 0.60 | 0.02 | **0** | −0.0156 |
| 2335z UP 0.89 | 0.01 | **0** | −0.0046 |
| 2345z UP 0.74 | 0.02 | **0** | +0.0002 |
| 2345z UP 0.70 (envelope-refused) | 0.04 | 0.01 | +0.0311 |
| 2345z DOWN 0.62 (envelope-refused) | 0.02 | 0.03 | +0.0799 |
| 2345z DOWN 0.76 (envelope-refused) | 0.01 | 0 | +0.0369 |
| 0005z DOWN 0.57 | 0.01 | **0** | −0.0139 |
| 0015z DOWN 0.52 | 0.03 | **0** | −0.0112 |

Dynamic sizing would have placed **none of the five adds that were actually sent**. The executor envelope would still have refused the 2345z decisions above.

## 7. Spend and caps

- Gross filled notional over 12 windows is **$0.9843**, from SESSION_REPORT `fills_cost_usd`. Against a $10 budget that is 9.8 %. Accumulation adds account for $0.0481 of it.
- EFFECTIVE_CONFIG: account cap 0.60; max_exposure 0.60; window loss 0.0807; side 0.30; unmatched 0.10; clip 0.05; completed-pair cap 0.96; completion pair 0.90; pair ceiling 0.99; live orders 2; max resting entries 4; no new entry after 270 s; taker completion off. Submission budgets: OPEN 150, COMPLETE 450, REPLACE 900.
- The **campaign figure 0.2421** is 3 × 0.0807. It is the starting loss room. STEP `binding_exposure_usd` = min(0.60 ceiling, loss room), which ran from 0.2055 to 0.2627 and rose by each settled profit.
- `entry.cap_usd` values from 0.13 to 0.96 appeared on 108 STEP lines; the 0.60/0.66 values are among them. **They are a reporting defect, not a cap breach.** At `src/l5_btc5m_controller.py:3558` the completion code reassigns `_cap` to a price (`completion ask − 1 tick`), and that price is what :4023 logs as `cap_usd`. The real exposure room had already been computed at :2891 from `max_exposure_usd`, and every order is still held by the executor to `binding_exposure_usd` and 0.60.

## 8. Incentives and rebates

None were credited. Every order reports `venue_fees` 0.0000 and `makerCommissionsBasisPoints` 0. No reward, rebate or incentive line appears in the deploy logs (filtered search, 23:15–00:23Z).

## 9. Settlement per window (MIDWINDOW_SETTLEMENT `settlement_pnl`)

Every window ended exactly matched (UP qty = DOWN qty), so the **residual is 0 everywhere** and all P&L is matched-pair P&L.

| arm | window | qty/side | cost | settled |
|---|---|---|---|---|
| BASE | 2320z | 0.08 | 0.0768 | +0.0032 |
| BASE | 2330z | 0.08 | 0.0768 | +0.0032 |
| BASE | 2340z | 0.09 | 0.0864 | +0.0036 |
| BASE | 2350z | 0.08 | 0.0768 | +0.0032 |
| BASE | 0000z | 0.08 | 0.0776 | +0.0024 |
| BASE | 0010z | 0.08 | 0.0768 | +0.0032 |
| ACC | 2325z | – | 0 | 0 (not armed) |
| ACC | 2335z | 0.10 | 0.0962 | +0.0038 |
| ACC | 2345z | 0.12 | 0.1164 | +0.0036 |
| ACC | 2355z | 0.10 | 0.0950 | +0.0050 |
| ACC | 0005z | 0.09 | 0.0798 | +0.0102 |
| ACC | 0015z | 0.13 | 0.1257 | +0.0043 **arithmetic; settlement not yet seen at 00:20Z** |

- Baseline settled: **+$0.0188** over 6 windows, +0.0031 per window.
- Accumulation settled: **+$0.0226** over 4 windows (+$0.0269 including the unsettled 0015z arithmetic), +0.0054 per armed window.
- The marginal contribution of add plus completion was: 2335z +0.0014, 2345z −0.0004, 0005z +0.0030, 0015z +0.0003. That totals **+$0.0043 MODELED**, on 4 fills. This is not distinguishable from noise.

## Correction (branch `dev/l5-btc5m-accum-add-audit`)

1. `L5_BTC5M_PAIR_CAP_BASIS=INVENTORY` (**default unset, byte-identical**). The maker completion cap price becomes `min(blended rule, price that keeps the whole inventory's pair cost <= straddle_max_completed_pair_cost)`. It can only lower a completion price. It is not switched on by default because it leaves more residual unmatched, which is a risk trade-off for the owner, not a pure safety guard.
2. The `_cap` shadowing is renamed to `_ask_in`, which is logging only: STEP `entry.cap_usd` now reports the exposure cap.

Tests are in `tests/test_l5_btc5m_pair_cap_inventory_basis.py`. All 3561 btc5m tests pass. Nothing was deployed, and enabling the flag requires owner approval for an exact SHA.
