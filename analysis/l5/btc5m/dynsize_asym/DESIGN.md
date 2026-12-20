# BTC5m dynamic sizing audit and controlled asymmetric accumulation (offline candidate)

Branch `dev/l5-btc5m-dynsize-asym`, based on release `2e76f9333`. Offline only. Nothing here is approved for
live use. No limit, cap or live default is changed.

## 1. Why dynamic sizing never activated (audit)

The switch `L5_BTC5M_DYNAMIC_SIZING` is off in every live package. The STEP field `dynamic_sizing` was null in
all 260 STEPs of the ww3 campaign. Turning the switch on would still not have resized any live order, for three
reasons. Tests in `tests/test_l5_btc5m_dynsize_asym.py`, part 1, reproduce each one.

1. **Wrong layer for seed mode (the main cause).** `DS.apply` runs inside `controller._decide_sized`, so it
   only touches the PLACE orders built by the core `decide()`. With `L5_BTC5M_WINWIN_SEED=ON` (the live
   package), the executor refuses every one of those orders with `WINWIN_MODE_OWNS_PLACEMENT`. The orders the
   seed actually sends (fixed `open_qty` opening, ladder rungs, accumulation lots, complements) are built in
   `l5_btc5m_winwin_seed` and never pass through `DS.apply`. The sizer would therefore resize orders that are
   always discarded.
2. **The formula needs a forecast.** Robust edge is `q − px − 0.02 adverse − 0.10·sqrt(q(1−q))`. For a maker
   bid at 0.49 with `p_up` = 0.50 (no forecast), that is −0.06, so the ratio is 0 and the order is dropped
   (`DYNAMIC_SIZING_ZERO:NO_POSITIVE_FEASIBLE_QTY`). Keeping the fixed 0.5 clip needs `p_up` ≥ ~0.62, which is
   an unvalidated 11-point edge. A completion's floor credit can hold it at the clip but never grow it.
3. **Probability input.** A missing `p_up` (`P_UNREADABLE`) or one older than 10 s (`P_STALE`) zeroes every PLACE.

Conclusion: repairing `DS.apply` would not help the seed path. It is the wrong place, and its growth rule
depends on predictive edge, which `p_edge_validated = 0` forbids. The candidate below sizes the seed's own
accumulation orders from the payoff vector instead, with no probability. `DS.apply` is left unchanged.

Not addressed here: in the 2 of 6 ww3 windows where the opening rested and never filled, the problem was the
fill, not the size. Sizing does not fix that.

## 2. Controlled asymmetric accumulation (`src/l5_btc5m_asym_accum.py`)

Where it runs: inside `winwin_seed.cheap_ladder` (now a thin wrapper around the unchanged
`_cheap_ladder_base`). It runs only when the executor passes `asym_ctx`, and the executor does that only when
`L5_BTC5M_ASYM_ACCUM` is set. It is not a redesign.

What it may do: grow the quantity of the ladder's top newly placed rung, up to `max_mult` × the rung size the
ladder already chose. It never:

- adds an order;
- changes a side or price;
- shrinks an order;
- crosses the spread;
- cancels anything;
- grows a rung re-quoted at an already resting price (that would lose queue position).

Admission (Win-Win payoff vector, all-in cost = price + fee per contract, no probability, no reward/rebate):

- `floor(q)`: worst settlement outcome with the rung filled at q and every other outstanding order reserved
  at its worst (`wpr_worst`). `best(q)`: best outcome with everything filled. `q0` = the ladder's own size.
- Admit q > q0 only if **(a)** `floor(q) ≥ floor(q0)` (the floor improves, e.g. a light-side complement), or
  **(b)** `floor(q) ≥ floor(q0) − floor_budget_usd`, `best(q) > best(q0)` and `floor(q) ≥ −min(window_loss, unmatched)`,
  **and** the cumulative floor given up by (b) growth in this market, plus this add's give-up
  `floor(q0) − floor(q)`, stays ≤ `window_floor_budget_usd` (default = `floor_budget_usd`, 0.05; bound [0,0.20]).
  The spend is charged when a (b) growth is admitted (whether or not it later fills: conservative) and is reset
  only when the executor's market changes (not on flat inventory). Once spent, (b) growth is refused with
  `WINDOW_FLOOR_BUDGET_SPENT` (or `WINDOW_FLOOR_BUDGET_EXCEEDED` when this add alone would overrun the room).
  (a) floor-improving growth gives up nothing and is not charged. A corrupt spend counter raises and the
  wrapper fails closed (`ERROR_NO_GROWTH`).
- And: asymmetry ratio (heavier / lighter side, filled + outstanding, after the add) ≤ `max_ratio`; window
  heavy-side reversal count ≤ `max_reversals`.
- And: the grown set passes the executor's **same** `fits` whole-set check: exposure/cumulative cap,
  any-subset `subset_risk` on unmatched_usd 0.80 / window_loss 0.80 / side_usd 1.20 (as tightened by
  `bound_limits`), extend profit guard, reserve or dynamic-inventory set check. Size therefore scales up to
  the existing caps and never above them.
- The largest qualifying q on the 0.01 grid is chosen. Otherwise the ladder's set is returned unchanged.

Fail closed: an invalid flag value, invalid parameters, the reversal bound or any exception returns the ladder's
own, already admitted set with a reason. Nothing is ever larger than the base set.

## 3. Telemetry (STEP field `asym_accum`, present only with the flag set; adds `window_floor_spent`, `window_floor_budget`, `window_floor_spent_after`)

| field | content |
|---|---|
| `reversals` | heavy-side flips this window (resets when flat) |
| `asym_ratio_before` / `_after` | heavier / lighter quantity, filled + outstanding |
| `floor_before` / `_after` | worst settlement outcome |
| `best_before` / `_after` | best settlement outcome |
| `qty_base` / `qty` | ladder size and chosen size |
| `side`, `price`, `loss_cap`, `params` | context |
| `decision`, `why` | GROW / KEEP; FLOOR_IMPROVED, FLOOR_IN_BUDGET_BEST_IMPROVED, FLOOR_BUDGET_EXCEEDED, ASYM_RATIO_BOUND, DOES_NOT_FIT_LIMITS, REVERSAL_BOUND, NO_NEW_RUNG, PARAMS_INVALID_NO_GROWTH, FLAG_INVALID_NO_GROWTH, ERROR_NO_GROWTH, LADDER_NOT_PLACED:* |

The trace is also nested in `winwin.cheap_ladder.asym`, so it appears under `winwin_dyn` when dynamic
inventory logging is on.

## 4. Flags (all default OFF / unset)

| env | values | default |
|---|---|---|
| `L5_BTC5M_ASYM_ACCUM` | `ON`; unset/`OFF` = off; anything else = INVALID (no growth) | unset |
| `L5_BTC5M_ASYM_ACCUM_PARAMS` | JSON, keys `max_mult` [1,3], `max_ratio` [1,4], `floor_budget_usd` [0,0.20], `max_reversals` [0,10], `window_floor_budget_usd` [0,0.20] (default = `floor_budget_usd`); anything else = INVALID | `{"max_mult":2,"max_ratio":3,"floor_budget_usd":0.05,"max_reversals":3}` |

Prerequisites: the layer acts only where the cheap ladder runs, i.e. `L5_BTC5M_WINWIN_SEED=ON` and
`L5_BTC5M_WW_CHEAP_LADDER` set, and the maker hybrid off.

Proposed settings for a future validation package (proposal only; needs the owner's approval for an exact SHA):

```
L5_BTC5M_ASYM_ACCUM=ON
L5_BTC5M_ASYM_ACCUM_PARAMS={"max_mult":2,"max_ratio":3,"floor_budget_usd":0.05,"max_reversals":3}
L5_BTC5M_DYNAMIC_SIZING            (leave unset: see section 1)
```

Every other flag and limit stays as in the current package: unmatched 0.80, window 0.80, side 1.20,
campaign/daily caps.

What to measure: GROW versus KEEP counts and reasons; floor give-up per GROW; filled quantity on grown rungs;
settled P&L per window split into matched and residual; reversal counts. Rewards stay excluded until credited.

## 5. Proof that off is identical

- With the flag unset the executor builds the same `_wpk` (no `asym_ctx`). `cheap_ladder` then returns
  `_cheap_ladder_base`'s exact objects (test `test_off_is_byte_identical_to_the_base_ladder`). The runner field
  is empty without the trace.
- Full regression (including the golden STEP fixtures): 30164 passed, 33 failed, 14 errors. The run was split
  into 4 sequential chunks of the 1240 test files, each with `-n 4`, because the disk filled during a single
  run while another agent was also running. Compared with the 45-name baseline there were 2 new names
  (`test_l5_btc5m_dockerfile_import_closure::test_every_transitive_src_import_is_copied`,
  `test_l5_btc5m_image_deps::test_lazy_src_imports_on_the_live_path_are_shipped`), both because the new module
  was missing from `deploy/l5_btc5m_live/Dockerfile`. That line was added and both tests now pass. Result: the
  remaining 45 FAILED/ERROR names are identical to the baseline, with none new and none fixed.

## 6. Open risks

- **Bigger losses within budget.** The heavier-side branch (b) accepts up to `floor_budget_usd` of floor
  give-up per evaluation, relative to the ladder's baseline rung. Since the per-window cap
  (`window_floor_budget_usd`), the total (b) give-up per market is capped too (default 0.05). The charge is
  modeled (not realized) floor give-up; a cancelled grown rung still counts against the cap.
- **Partial reversal count.** The counter is updated only when the ladder is evaluated with the flag on, and
  it is process-global. It resets on a flat inventory, which is fine for one market at a time.
- **Not live-tested.** No replay parity is claimed. The executor path is covered by the full regression, not
  by a dedicated SIM session with the flag on.
- **Seed opening size unchanged.** The two unfilled-opening windows are a separate fill-probability issue.
