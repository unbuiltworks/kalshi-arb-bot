# BTC5m opportunity-based dynamic sizing: post-lock replenish (2026-12-11)

**Labels.** Per-window 1x figures are settlement arithmetic on venue-confirmed fills from the STEP tape. Every other
figure is **MODELLED** with conservative execution: no new orders, no new fills that the tape lacks, and a fill haircut
for larger orders. Nothing here is deployed, armed or approved.

**Data.** The STEP tape of campaign `btc5m-fcvab24-20261211-0550z` (release bd3bfbe9): 1,094 rows, 24 windows, 210
of our orders, 113 fills. The 1x replay reproduces the venue's settled P&L in every window except 0730z, where the tape is
missing one 0.01 DOWN fill (+0.0008 against the venue's +0.0044). Outcomes are taken from the venue table in `fcv_analysis.md`.
0605z was still pending there, so it is settled here as UP (last mid 0.965).
Scripts: `orders.py` (order table from the tape), `sim.py` (replay), `ev.py` (rules and summary), `tables.py`.

## 1. Why the prior attempt (dev/l5-btc5m-opp-sizing2 @ f4aa07a7) was inert

It enlarged only **pair-completing** orders, up to the unmatched quantity. In 124 completion orders the controller
had already sized every one to the whole unmatched quantity (0 were smaller), so there was never any room to enlarge
them. What binds is the size of the opening and extend legs. A completion can only be as large as the inventory it
completes. That module is reused here unchanged as part 2, and it stays inert.

## 2. Model (stated assumptions)

* **What scales.** Only maker OPEN/EXTEND PLACE orders the controller actually placed (straddle legs, Win-Win adds).
  Completion orders are re-sized to the *scaled* unmatched quantity (qty × U_m/U_1), because that is what the
  controller does. Prices, timing, order count (≤ 40/window) and cancels are unchanged.
* **Caps** are re-checked at every placement in the scaled world: exposure $2 (held cost + resting + this order),
  unmatched $0.40 (`_prospective_unmatched_usd` arithmetic: heavy average cost × unmatched, every same-side resting
  order assumed filled), and window worst-case loss $0.50 (exhaustive over the subsets of resting orders). The order is
  cut down to whatever fits. The campaign loss $2, daily loss $5 and the 3 × ≤ −$0.15 consecutive stop are checked on the
  window sequence, and none of them triggers in any run below. The $0.05 adaptive-completion budget is not modelled
  (1 adaptive fill in the tape).
* **Fills.** An order that did not fill at 1x does not fill at any multiplier. The tape has **no trade prints**, only touch
  bid/ask and touch sizes. Touch sizes are a median of 346 shares (p10 23) against our 0.05–2 ct orders, so neither
  displayed depth nor queue position (our size behind the displayed size) binds at these sizes. What does bind is adverse
  selection, so two fill models are reported:
  * **HC (primary, conservative):** fill fraction ∝ 1/√r, where r = scaled qty / 1x qty. Filled qty = min(scaled
    qty, √r × the 1x filled qty), with the same timing.
  * **LIN (upper bound):** the 1x fill fraction holds at every size.
* **Not modelled:** extra orders or cycles that a larger inventory would make the controller send, Win-Win/FCV
  decisions changing with inventory, and market impact.

## 3. Rules tested (multiplier on OPEN/EXTEND only)

* `uniN`: every OPEN/EXTEND × N.
* `cheapN`: × N only when px ≤ 0.25.
* `replN` (**post-lock replenish**): × N only once the window holds a locked pair (min(UP, DOWN) held > 0). Before the
  first lock, the opening leg stays at 1x.

## 4. Window 07:25Z (B's big winner) and 07:40Z (A's loser)

07:25Z: straddle DOWN 0.08@0.41 → UP completion 0.08@0.55 (lock) → six cheap DOWN adds at 0.08–0.18 → UP completions
0.10@0.66 and 0.39@0.79. 07:40Z: UP 0.07@0.33 and four cheap UP adds (0.39 ct, $0.0624). None of the DOWN completions at
0.63–0.80 filled, and DOWN won.

| window | rule | fill | settled | matched | residual | UP q | DN q | cost | caps that bound (orders) |
|---|---|---|---|---|---|---|---|---|---|
| 0725z | 1x | HC | +0.0590 | +0.0590 | +0.0000 | 0.57 | 0.57 | 0.5110 | - |
| 0725z | repl2x | HC | +0.1672 | +0.0727 | +0.0945 | 0.66 | 0.77 | 0.6058 | window_loss 1 |
| 0725z | repl3x | HC | +0.3164 | +0.0767 | +0.2397 | 0.65 | 0.93 | 0.6123 | window_loss 1 |
| 0725z | repl5x | HC | +0.5664 | +0.0797 | +0.4867 | 0.61 | 1.18 | 0.6093 | window_loss 1 |
| 0725z | uni2x | HC | +0.1639 | +0.0717 | +0.0922 | 0.70 | 0.81 | 0.6422 | - |
| 0725z | uni3x | HC | +0.2525 | +0.0796 | +0.1730 | 0.78 | 0.99 | 0.7347 | - |
| 0725z | uni5x | HC | +0.6208 | +0.0751 | +0.5457 | 0.57 | 1.23 | 0.6072 | window_loss 1, unmatched 2, exposure 1 |
| 0725z | repl2x | LIN | +0.2728 | +0.1017 | +0.1711 | 0.86 | 1.06 | 0.7872 | window_loss 1 |
| 0725z | repl3x | LIN | +0.7078 | +0.1213 | +0.5865 | 0.87 | 1.55 | 0.8422 | exposure 2 |
| 0725z | repl5x | LIN | +1.3131 | +0.1227 | +1.1904 | 0.58 | 1.97 | 0.6569 | exposure 4 |
| 0725z | uni5x | LIN | +1.3350 | +0.1876 | +1.1474 | 0.90 | 2.30 | 0.9650 | exposure 4 |
| 0740z | 1x / repl2x / repl3x / repl5x | both | −0.0624 | 0 | −0.0624 | 0.39 | 0 | 0.0624 | - (never locked → never scaled) |
| 0740z | uni2x | HC | −0.0882 | 0 | −0.0882 | 0.55 | 0 | 0.0882 | - |
| 0740z | uni3x | HC | −0.1081 | 0 | −0.1081 | 0.68 | 0 | 0.1081 | - |
| 0740z | uni5x | HC | −0.1395 | 0 | −0.1395 | 0.87 | 0 | 0.1395 | window_loss 1 |
| 0740z | uni2x / 3x / 5x | LIN | −0.125 / −0.187 / −0.312 | 0 | same | 0.78 / 1.17 / 1.95 | 0 | | window_loss (on a completion); exposure at 5x |

**Does the $0.40 unmatched cap limit the 07:40Z blowup? No.** Under uniform scaling the loss grows linearly (LIN) or
as √N (HC). The unmatched cost reaches $0.31 at 5x LIN, still below $0.40, and the cap would first bind at about 6.4x.
Only the post-lock condition prevents the scaling: no pair was ever locked in 0740z.

In 07:25Z most of the extra profit is **residual**, not matched. Matched profit rises by +0.014 (HC 2x) to +0.06 (LIN 5x).
The residual is extra cheap DOWN that happened to win. The same mechanism loses whenever the cheap side loses.

## 5. All 24 windows

(Full table in `tables.md`. Δ = per-window mean difference vs 1x. CI = 5,000-draw window bootstrap.)

| rule | fill | mean $/win | Δ vs 1x | 95% CI Δ | mean ex-0725z | worst | P(loss>0.15) | matched Σ | residual Σ | caps bound |
|---|---|---|---|---|---|---|---|---|---|---|
| 1x | — | +0.0056 | 0 | — | +0.0033 | −0.0624 | 0.00 | +0.2673 | −0.1335 | - |
| uni2x | HC | +0.0123 | +0.0067 | [−0.0008, +0.0174] | +0.0057 | −0.0882 | 0.00 | +0.3191 | −0.0233 | unmatched 1 |
| uni3x | HC | +0.0177 | +0.0121 | [−0.0016, +0.0317] | +0.0075 | −0.1081 | 0.00 | +0.3695 | +0.0547 | unmatched 6 |
| uni5x | HC | +0.0346 | +0.0290 | [−0.0040, +0.0828] | +0.0091 | −0.1395 | 0.00 | +0.3979 | +0.4318 | unmatched 25, window_loss 5, exposure 1 |
| cheap2x | HC | +0.0105 | +0.0049 | [−0.0010, +0.0148] | +0.0037 | −0.0752 | 0.00 | +0.3116 | −0.0595 | window_loss 1 |
| cheap5x | HC | +0.0270 | +0.0215 | [−0.0038, +0.0664] | +0.0036 | −0.1006 | 0.00 | +0.3689 | +0.2800 | window_loss 1 |
| **repl2x** | HC | +0.0100 | +0.0044 | [−0.0013, +0.0143] | +0.0031 | **−0.0624** | 0.00 | +0.2942 | −0.0546 | window_loss 1 |
| repl3x | HC | +0.0159 | +0.0104 | [−0.0023, +0.0332] | +0.0029 | −0.0624 | 0.00 | +0.3103 | +0.0721 | window_loss 1 |
| repl5x | HC | +0.0262 | +0.0206 | [−0.0036, +0.0651] | +0.0027 | −0.0624 | 0.00 | +0.3297 | +0.2996 | unmatched 2, window_loss 1 |
| uni5x | LIN | +0.0645 | +0.0589 | [−0.0228, +0.1817] | +0.0092 | −0.3120 | 0.04 | +1.0333 | +0.5140 | unmatched 20, window_loss 10, exposure 6 |
| repl2x | LIN | +0.0152 | +0.0097 | [−0.0010, +0.0288] | +0.0040 | −0.0624 | 0.00 | +0.3781 | −0.0126 | window_loss 1 |
| repl5x | LIN | +0.0608 | +0.0552 | [−0.0041, +0.1650] | +0.0064 | −0.0624 | 0.00 | +0.5881 | +0.8714 | unmatched 2, exposure 4 |

No rule triggers the campaign halt (3 consecutive windows ≤ −$0.15), the $2 campaign loss or the $5 daily loss.


## 5b. Owner's policy comparison: uniform (every order) vs opportunity-based, same caps

`allN` scales every order, opening and completion alike (completions are bounded by the scaled unmatched quantity, so it
equals `uniN` above). Opportunity policies: `replN` (post-lock replenish) and `cheapN`. All policies run under the same
existing caps. Return on acquisition = net / $ spent acquiring. "+cycles" counts completion fills that raised
min(UP, DOWN) while the average pair cost was < 1 (locked positive margin). The marginal return is Δnet / Δcontracts
acquired vs 1x. "gain:loss" = (0725z gain) / (0740z extra loss). The first binding constraint is the first cap that cut
an order in each window, counted across windows. Fill and queue assumptions are as in §2: displayed size is not
execution, and HC is the primary model. (`pol.py`, `policies.md`)


**Fill model HC**

| policy | net $/win | net Σ | acq $ Σ | return on acq | matched Σ | residual Σ | +cycles Σ | Δnet / Δcontracts vs 1x ($/ct) | 0725 Δ | 0740 Δ | gain:loss ratio | worst | P(loss>0.15) | first binding constraint (count) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1x | +0.0056 | +0.1338 | 3.166 | +4.2% | +0.2673 | -0.1335 | 48 | - | +0.0000 | -0.0000 | - | -0.0624 | 0.00 | - |
| all2x | +0.0123 | +0.2958 | 3.938 | +7.5% | +0.3191 | -0.0233 | 53 | +0.0801 | +0.1049 | -0.0258 | 4.1 | -0.0882 | 0.00 | {'unmatched': 1} |
| all3x | +0.0177 | +0.4242 | 4.615 | +9.2% | +0.3695 | +0.0547 | 53 | +0.0765 | +0.1935 | -0.0457 | 4.2 | -0.1081 | 0.00 | {'unmatched': 2} |
| all5x | +0.0346 | +0.8298 | 5.012 | +16.6% | +0.3979 | +0.4318 | 48 | +0.1311 | +0.5618 | -0.0771 | 7.3 | -0.1395 | 0.00 | {'unmatched': 7, 'window_loss': 2} |
| repl2x | +0.0100 | +0.2396 | 3.409 | +7.0% | +0.2942 | -0.0546 | 53 | +0.1395 | +0.1082 | -0.0000 | inf (0740 unchanged) | -0.0624 | 0.00 | {'window_loss': 1} |
| repl3x | +0.0159 | +0.3823 | 3.554 | +10.8% | +0.3103 | +0.0721 | 53 | +0.1897 | +0.2574 | -0.0000 | inf (0740 unchanged) | -0.0624 | 0.00 | {'window_loss': 1} |
| repl5x | +0.0262 | +0.6294 | 3.754 | +16.8% | +0.3297 | +0.2996 | 51 | +0.2310 | +0.5074 | -0.0000 | inf (0740 unchanged) | -0.0624 | 0.00 | {'unmatched': 1, 'window_loss': 1} |
| cheap2x | +0.0105 | +0.2521 | 3.468 | +7.3% | +0.3116 | -0.0595 | 48 | +0.1141 | +0.1082 | -0.0128 | 8.5 | -0.0752 | 0.00 | {'window_loss': 1} |
| cheap3x | +0.0168 | +0.4031 | 3.623 | +11.1% | +0.3361 | +0.0670 | 48 | +0.1542 | +0.2574 | -0.0226 | 11.4 | -0.0850 | 0.00 | {'window_loss': 1} |
| cheap5x | +0.0270 | +0.6489 | 3.851 | +16.9% | +0.3689 | +0.2800 | 48 | +0.1809 | +0.5074 | -0.0382 | 13.3 | -0.1006 | 0.00 | {'window_loss': 1} |

**Fill model LIN**

| policy | net $/win | net Σ | acq $ Σ | return on acq | matched Σ | residual Σ | +cycles Σ | Δnet / Δcontracts vs 1x ($/ct) | 0725 Δ | 0740 Δ | gain:loss ratio | worst | P(loss>0.15) | first binding constraint (count) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1x | +0.0056 | +0.1338 | 3.166 | +4.2% | +0.2673 | -0.1335 | 48 | - | +0.0000 | -0.0000 | - | -0.0624 | 0.00 | - |
| all2x | +0.0167 | +0.3997 | 6.050 | +6.6% | +0.5077 | -0.1080 | 48 | +0.0391 | +0.2091 | -0.0624 | 3.4 | -0.1248 | 0.00 | {'unmatched': 1, 'window_loss': 2} |
| all3x | +0.0434 | +1.0416 | 8.538 | +12.2% | +0.7312 | +0.3104 | 48 | +0.0690 | +0.8053 | -0.1248 | 6.5 | -0.1872 | 0.04 | {'window_loss': 2, 'unmatched': 3, 'exposure': 1} |
| all5x | +0.0645 | +1.5473 | 11.833 | +13.1% | +1.0333 | +0.5140 | 41 | +0.0645 | +1.2760 | -0.2496 | 5.1 | -0.3120 | 0.04 | {'unmatched': 4, 'window_loss': 3, 'exposure': 2} |
| repl2x | +0.0152 | +0.3655 | 4.125 | +8.9% | +0.3781 | -0.0126 | 48 | +0.0938 | +0.2138 | -0.0000 | inf (0740 unchanged) | -0.0624 | 0.00 | {'window_loss': 1} |
| repl3x | +0.0341 | +0.8184 | 4.862 | +16.8% | +0.4622 | +0.3562 | 47 | +0.1469 | +0.6488 | -0.0000 | inf (0740 unchanged) | -0.0624 | 0.00 | {'exposure': 1} |
| repl5x | +0.0608 | +1.4595 | 6.041 | +24.2% | +0.5881 | +0.8714 | 46 | +0.1623 | +1.2541 | -0.0000 | inf (0740 unchanged) | -0.0624 | 0.00 | {'unmatched': 1, 'exposure': 1} |
| cheap2x | +0.0160 | +0.3841 | 4.216 | +9.1% | +0.3992 | -0.0151 | 48 | +0.0854 | +0.2138 | -0.0309 | 6.9 | -0.0933 | 0.00 | {'window_loss': 1} |
| cheap3x | +0.0355 | +0.8512 | 5.049 | +16.9% | +0.5071 | +0.3441 | 48 | +0.1281 | +0.6488 | -0.0618 | 10.5 | -0.1242 | 0.00 | {'exposure': 1} |
| cheap5x | +0.0634 | +1.5207 | 6.419 | +23.7% | +0.6842 | +0.8365 | 47 | +0.1377 | +1.2541 | -0.1236 | 10.1 | -0.1860 | 0.04 | {'exposure': 2} |

**Does intelligent sizing beat scaling every order?** At equal multiplier, `repl` captures as much of 0725z as `all`
(HC 2x: +0.108 vs +0.105; 5x: +0.507 vs +0.562), with **zero** extra 0740z loss against −0.026/−0.046/−0.077 for
all2x/3x/5x. It also earns a higher marginal return per added contract (HC +0.14 to +0.23 $/ct vs +0.08 to +0.13) and
uses less acquisition capital. The uniform policies have a higher total net at the same N, but only by adding
residual, and they have the worse worst window. Profitable cycle counts barely move (48 → 53 at most), so sizing does
not create cycles. It enlarges the ones that already exist. Caveat as in §5: without 0725z every policy is within
±$0.006/window of 1x and every CI includes 0. The ranking rests mainly on one winner and one loser.

**What scales and what doesn't.**
* Scales: the size of the cheap-side accumulation in windows that trend after a lock (0725z, 0645z, 0640z, 0650z), and
  with it the residual, in either direction.
* Does not scale: matched pair profit. Completions fill at most √N as often in HC. Under HC, matched profit rises only
  from 0.267 to 0.294 (2x) and 0.330 (5x) over 24 windows. The pair margin at placement (touch pair 0.98–0.99), the order
  count and the 1x fill opportunities are unchanged.
* Every Δ CI includes 0. Without 0725z, every replenish arm is at or below 1x (+0.0027 to +0.0031 vs +0.0033) and
  uniform arms are +0.002 to +0.006. **The apparent gain is one window's residual.**

**Distance to $5/window.** The best defensible arm (repl2x, HC) models +$0.010/window, about 500× short. The best
upper-bound arm (uni5x LIN) models +$0.065/window, 77× short, with a 5x worse worst window. At these caps the ceiling
computed in `opp_sizing/RESULT.md` (≈ $0.14–0.17/window at today's margin) still applies. Sizing cannot close the gap.
Only pair margin and opportunity count could.

## 6. Selected rule and implementation (default off)

**Post-lock replenish, up to 5x** (`OppParams.post_lock_mult = 5`; completion max_mult 5), in the reused
`src/l5_btc5m_opp_sizing.py`. **Owner direction 2026-12-11:** B runs up to 5x base for a bounded 24-window live A/B, to
get real execution evidence at larger size. Offline, 2x was the most defensible choice; the reasoning for that is
kept below.
2x is the smallest multiplier tested. It is the only family that leaves the worst window unchanged (−0.0624), because it
never scales an opening leg before a pair is locked. 3x and 5x add mean only through more residual in one window. This is
an **opportunity condition on inventory state**, not a residual gate: an asymmetric EXTEND after a lock is still
allowed and enlarged.

* Per step, per maker OPEN/EXTEND PLACE: if min(UP, DOWN) held > 0, target = 5 × qty, capped by 10% of visible depth.
  It is then reduced until exposure, loss room (added cost and added worst-case loss), the side cap, the unmatched-$ cap
  (`_prospective_unmatched_usd` with resting and queued orders), and the window worst-case loss cap all hold. If
  `straddle_max_unmatched_usd` or `straddle_max_window_loss_usd` is not configured (0), nothing is enlarged (fail closed).
* Completion part (prior rule): unchanged, and inert on this tape.
* The rule never changes price, post_only, side, intent or order count, never adds or drops an order, and never touches
  a taker order (`NOT_MAKER`).
* Reassessed every step from inventory (lock state, unmatched room), price (via the dollar caps) and remaining loss
  room. **Volatility and time remaining are not inputs**: no tested rule using them (e.g. linear time decay, `timeN` in
  `ev.py`) beat replenish, and adding untested inputs would not be evaluated evidence.
* Arm: `L5_BTC5M_DYN_SIZE=ON|ALTERNATE`. ALTERNATE means an odd UTC 5-minute slot index is arm B (same rule as FCV). The
  executor reports `dyn_size_arm`, and the runner logs `dyn_size_arm` and the per-order `opp_sizing` trace on every STEP.

**Campaign env (when the owner approves one, for an exact SHA):** `L5_BTC5M_DYN_SIZE=ALTERNATE`,
`L5_BTC5M_WINWIN_FCV=ON` (not ALTERNATE: FCV must be on in both arms), `L5_BTC5M_ADAPTIVE_COMPLETION=ON`, and all
other variables as in btc5m-fcvab24 (STRADDLE_MAX_UNMATCHED_USD=0.40, STRADDLE_MAX_WINDOW_LOSS_USD=0.50,
L5_ACCOUNT_MAX_EXPOSURE_USD=2.00, campaign loss 2.00, daily 5.00, MAX_ORDERS_PER_WINDOW=40, AC_LOSS_BUDGET_USD=0.05,
TAKER_COMPLETION=NO).

## 7. Recommendation

(Owner 2026-12-11: run B at up to 5x as a live measurement. Modelled repl5x HC: +$0.026/window, worst window −0.0624
(unchanged), all caps binding. The gain is one window's residual.)


**Not ready to claim an economic improvement. Safe to A/B as a measurement.** The modelled gain, +$0.004/window (HC)
to +$0.010/window (LIN), is within noise and rests on one window's residual. Under this model the risk profile is
unchanged from 1x (worst window equal), and every cap stays binding. Expect about 12 B windows per 24-window campaign. Detecting
+$0.004/window against a per-window SD of about $0.02 needs on the order of 200 windows per arm. A single campaign can
check execution (enlarged orders placed, caps binding, fill fraction of enlarged orders against the √ haircut). It
cannot settle the economics.
