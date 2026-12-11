# BTC5m opportunity sizing for pair completions (2026-12-11)

Labels: per-window results are settlement arithmetic on venue-confirmed fills. Every counterfactual is **MODELLED**.
Data: the same 38 settled windows as `residual_control/RESULT.md` (deploys 9a98961f and a36714fa). STEP lines exist
for 17 of them (681 sampled steps). Scripts: `q1.py`, `q1b.py` (why the next cycle stops), `q2.py` (clip-bound states,
treatment vs control). They read the session's saved Railway dumps through `residual_control/ld2.py`.

## 1. What stops a second complementary cycle after the first pair locks

| post-lock step (held min(UP,DOWN) > 0, t < 270 s, 309 unique steps) | count |
|---|---|
| step `why` = ACCUMULATE_EXTEND / PAYOFF_NO_QUANTITY (entry refused) | 148 |
| PAYOFF_NO_QUANTITY | 127 |
| HEAVY_SIDE_BELOW_COST | 30 |

Per-side payoff_sizing reasons on those steps: `HOLD:negative_edge_not_a_hedge` with trajectory
`TRAJECTORY_NO_ROOM_ABOVE_FLOOR` 494, with `TRAJECTORY_PAIR_COST_ABOVE_CAP` 39, `WIN_WIN` 19.
straddle_repeat, max_resting_entries 4, live_order_bound 2, no_new_entry_after_s 270 and leg max age 240 s never
appear as the binding reason in a post-lock step.

Why the valuation refuses: a new straddle cycle placed at the makers' touch costs bid_UP + bid_DOWN = 1 − spread.
The post-lock spread was 0.01 in 227 steps, 0.02 in 77, 0.03 in 4 and 0.04 in 1. A pair cost ≤ 0.96 was available at
placement in **1 of 309 steps (0.3%)**. The 0.934 average pair cost came from sequential legging (one leg fills, the
other side cheapens), which is the same path that leaves the residual lots (21/21 lost). Modelled value of an extra
touch-priced cycle when both legs fill: +$0.01–0.02 per pair, before the residual of the cycles where only one leg fills.
There is no evidence-backed second-cycle rule to add.

## 2. Does the $0.05 clip stop completions from accumulating?

No. Of 124 completion orders (side light at order creation), **0 were smaller than the unmatched quantity** they faced.
The completion path already sizes to the whole unmatched quantity, and WIN_WIN legs to the max-min quantity
(0.13–0.20 ct, above the clip, in several windows). The clip binds only OPEN/EXTEND legs. Those grow the
imbalance until completed, and that class was already rejected (803e5650, 0/9). Scaling OPEN/EXTEND fills ×4 (reference
only, rejected class): +$0.0046/window [95% CI −0.039, +0.049].

## 3. Implementation (default off)

`src/l5_btc5m_opp_sizing.py`, `L5_BTC5M_OPP_SIZING=ON|ALTERNATE` (odd UTC 5-minute slot = arm B). Applied last in
`decide`. It enlarges only a maker PLACE that completes a pair (light side, net of resting and queued orders), only
up to the remaining unmatched quantity, and only when lock = 1 − basis − px − fee ≥ 0.04 and
p_fill·(lock − 0.01) > 0. The multiplier is clamp(EV/0.01, 1, 4) × the controller's qty, with ≤ 10% of the touch depth. It
then shrinks until max_exposure_usd, loss_room_usd, the straddle side cap and the window-loss cap all hold, and the worst-case loss
does not rise. It never changes price, maker flag or order count. Trace: `opp_sizing` in STEP. With the flag unset, the
byte-identity harness output equals bd3bfbe9's.

## 4. Offline evaluation (MODELLED)

| arm | states changed | added notional | Δ settled $/window |
|---|---|---|---|
| opportunity sizing | 0 | $0 | 0.0000 (no state qualifies) |
| risk-matched random control | — | $0 | 0.0000 |

The layer would not have changed one order in 38 windows. It is safe and inert, with no measurable economic effect.

## 5. $5/window arithmetic (no limit change proposed or authorized)

- Observed: 0.114 pair-ct/window × $0.066 = $0.0075; residual −$0.0063; net ≈ $0.0011/window.
- $5/window at $0.066/pair with zero residual = 76 pairs/window ≈ $71 of pair cost per window, 665× today. $480/day at
  $5/window = 96 windows (4 two-hour campaigns).
- Hard ceiling from the caps, with perfect fills: side cap $1.20 / ~0.47 average leg price ≈ 2.6 pairs/window, or
  exposure $2 / 0.934 ≈ 2.1 pairs at once. That is ≈ $0.14–0.17/window at today's margin, 30–35× short of $5.
- Order count: at ~0.07 ct legs and a 58% fill rate, 76 pairs ≈ 2,200 fills and ≈ 3,800 orders per window, against a
  960-submission budget per campaign.
- What binds, in order: (1) the pair margin at placement (touch pair 0.98–0.99), so ≤ 0.96 needs legging with
  adverse residual; (2) the opening-leg size (clip), whose growth is the rejected imbalance class; (3) the side and exposure caps;
  (4) the submission budget; (5) depth (median touch 148 shares) last. Relaxing (2)/(3) needs settled evidence that
  the residual cost per opening contract is below the pair margin per opening contract. Today it is −0.241 against +0.284,
  so the net is positive but statistically indistinguishable from zero.
