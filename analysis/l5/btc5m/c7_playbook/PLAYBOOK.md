# Campaign 7 decision playbook: scenario-aware Win-Win inventory controller (BTC5m, PMUS)

Status: offline candidate, flag `L5_BTC5M_C7_PARAMS` default OFF. Everything here is MODELED. Nothing is realized.
Engine: arm D (C6 integrated engine, `src/l5_btc5m_dynamic_inventory.engine`) plus C7 candidates
(`src/l5_btc5m_c7.py`). This is not a second controller. Limits are the existing ones only: per side $1.20,
unmatched $0.40, window loss $0.50, retention, all-subset pending/partial-fill check, maker-only, post-only.
The owner's 100-contract example is illustrative. It authorises no capital.

## The one decision rule (every step, every state)

For each side, the engine enumerates these candidates:
- prices: the side's bid, then 1 to `rep_ticks` ticks below it;
- sizes: the minimum, 1/4 and 1/2 of `rep_qty`, `rep_qty`, the imbalance gap, and the maximum feasible size;
- HOLD.

Each candidate is scored by **incremental fill-conditioned expected net in dollars**:

```
EV = P_fill(offset, t_left) * queue * [ m * (1 - other_avg - px - fee)                    # paired part (locked)
                                       + e * ( pe*(1 - px - C - 2fee) - (1-pe)*R - A ) ]  # one-sided part
```

- `m` is the part of the clip that pairs existing imbalance. `e` is the part that adds asymmetry.
- `C` is the achievable complement price from the training table `WW.PAIR_DROP`.
- `pe = min(p, pre_pcomp)` is the **fill-conditioned** completion probability. Given that an add filled, the
  complement completed in 45-51% of train windows, against 75% in the unconditional table.
- `R = pre_resid` is the settlement loss per uncompleted residual share. D's one-sided residual loses
  0.37/share on train.
- `A = max(rep_adverse, pre_adverse)` is the adverse allowance, charged on every branch.

The trace records, for every candidate and for HOLD: settlement P&L if UP wins and if DOWN wins, the adverse
dollars, and the headroom left under the limits (`tr.c7.pre.scored`). The engine picks the highest EV that is
greater than 0. It never places the action when the best EV is ≤ 0, and it never takes a side that arm D
already quotes. Every chosen action then passes `fits()` and the engine's set check (all existing limits).
No pair is required before an add. The rule has no favourite/underdog term; mirror symmetry is tested.

## Playbook by state

| State | Action family | When it fires | When it holds |
|---|---|---|---|
| Neither side filled (any opening 50/50 to 95/05) | Arm D's two-sided seed, unchanged (`cap_opening` optional) | always (D) | — |
| UP first or DOWN first (0 < heavy, light = 0) | D quotes the complement (gap). C7 prepair scores **heavy-side EXTEND** sizes | EV > 0 under the fill-conditioned model | almost always (see economics) |
| Partial first leg | Same as one-side-filled. Size is capped by the gap and the limits | same | same |
| Both filled, balanced | Post-pair replenishment (`replenish` SEED/PAIR/MARGINAL, separate flags) | fee-safe pair ≤ 1 − rep_margin | otherwise |
| Both filled, asymmetric | Light-side top-up (paired part, locked) or heavy add (one-sided, EV-scored) | paired part fee-safe, EV > 0 | otherwise |
| Already locked profit | Retention keeps ≥ 50% of the high water. Adds must keep the floor | rarely | usually |
| Losing inventory | No averaging down unless the EV of the add itself is > 0 after R and A | rarely | the default |
| Late window (t ≥ rep_cutoff_s = 270 s) | Nothing new | never | always |

Price paths. The rule has no path-specific branches; the path enters only through the book, `P_fill`, `C` and
time left:
- falling heavy side: the add price drops, but adverse fill selection grows. Measured, these adds lose.
- rising heavy side: the bid sits above the average, adds have low `P_fill` and pairs cost more. HOLD.
- oscillating and rapid reversal: here the complement can fill. These windows are where pre-pair adds earn
  (+$9-12 on test), but the same adds lose more in the windows that stay one-sided.
- stagnant: low `P_fill`, so HOLD.

Timing:
- early (< 120 s): widest complement table;
- middle: the table narrows;
- late: `C` is unavailable or the cutoff applies, so HOLD.

## Evidence (MODELED, `analysis/l5/btc5m/c7_acquisition/prepair_tape_study.txt`)

There are 1,093 recorder windows, split chronologically: train Nov 17-18, test Nov 19-20. Fills are by
trade-through: central at the price, pessimistic one tick through. Under the **unconditional** completion model,
pre-pair adds fill in about 70% of windows and lose $6-11 per split against D:
- they gain in windows that later pair;
- they lose about twice as much in windows that stay one-sided.

The binding constraint is fill-conditioned adverse selection in the one-sided branch: the residual settles near
0. It is not price, and it is not pair safety, since the pair-safe gate does not bind. The fill-conditioned
defaults (`pre_pcomp` 0.45, `pre_resid` 0.37) price that constraint in directly. See REPORT.md for the table.

## Scenario traces and C7 vs D decomposition (MODELED)

Per-step traces: `scenario_traces.md` / `.json`. These hold inventory, averages, P&L if UP or DOWN wins,
decisions and reasons for 8 scenarios × 2 models.
- One-way move at 0.50 under the UNCOND model: 4 consecutive same-side buys before any pair, with the
  complement never filling. The worst case goes from −0.22 to −0.40. That is averaging down.
- FILL_CONDITIONED (the shipped defaults): HOLD at every step.

Structural result. In a consistent book, 1 − px − C ≤ max `PAIR_DROP` offset (≈0.47, which occurs only at
p = 0.25). With pe ≤ 0.45 and R = 0.37, a one-sided pre-pair add therefore never has positive EV. Under the
calibrated model no economically justified pre-pair heavy add exists. The justified pre-pair buy is the
paired (complement) part, and arm D already places it.

C7 vs D on identical tape and capital limits (tape study; train / test, central / pessimistic):
- C7 calibrated: net difference 0.000 on all four. Every component is 0: same orders, same fills.
- C7 UNCOND (rejected), train −10.71 / −10.00, test −6.53 / −7.47:
  - better acquisition prices: 0 (D's orders are unchanged);
  - additional inventory in windows that pair: +12.07 / +10.28 / +11.48 / +9.67;
  - residual losses: −22.78 / −20.28 / −18.00 / −17.14 (larger, not reduced);
  - fewer trades: none. There are more trades, with an add in 418 / 398 / 365 / 353 windows.
