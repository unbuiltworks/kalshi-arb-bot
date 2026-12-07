# Does the current controller preserve the Friday behaviour?

Compared, decision logic only:

| Tag | Commit | What it is |
|---|---|---|
| FRI | `99e4a7bc3ebc908bb97abd38ea2e4deb55981909` | Friday reference (`release/l5-btc5m-fill-price-rc2`) |
| PROD | `09db3e8f4f3356cc643607d6cff6994dcc83438a` | current production, `release/l5-btc5m-commodity-rc`, deployment `e7399eb8-…` |
| HYB | `decaea09a` (head of `release/l5-btc5m-maker-hybrid-rc`) | maker-hybrid release candidate |

History is linear: FRI is an ancestor of PROD, and PROD is an ancestor of HYB.

## Short answer

- **PROD, with the opt-in settings off: yes, preserved.** FRI → PROD adds 809 lines to
  `src/l5_btc5m_controller.py` and 648 to `src/l5_btc5m_execution.py` and removes 7. Every function
  that implements the five Friday behaviours is either byte-identical or changed only behind a
  default-off parameter. The boot line `L5_BTC5M_EFFECTIVE_CONFIG` of the current deployment
  (2026-12-07T02:24:58Z) is identical, key for key and value for value, to Friday's.
- **PROD, as configured: not proven.** The service now carries variables for opt-in features that did
  not exist on Friday (names only were read, not values):
  `L5_BTC5M_STRADDLE_RECOVERY_MODE`, `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT`,
  `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM`, `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL`,
  `L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM`, `L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS`,
  `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE`, `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD`,
  `L5_BTC5M_ACTION_EVAL`. None of them is reported in `EFFECTIVE_CONFIG`. If any is set to an
  active value, the corresponding behaviour below changes. Reproducing Friday requires each to be
  unset or at its off value; that has to be confirmed at arming time, not assumed.
- **HYB with `L5_BTC5M_MAKER_HYBRID` off: identical to PROD** for the straddle
  (`src/l5_btc5m_controller.py` is byte-identical between PROD and HYB).
- **HYB with `L5_BTC5M_MAKER_HYBRID=YES`: no.** The straddle `decide` is not called at all. It is a
  different controller that keeps one of the five behaviours, tightens one and drops three.

## The five Friday behaviours

Line numbers are `file:line` at FRI / PROD. HYB controller lines equal PROD; HYB execution lines are PROD + 3.

### 1. Heavy side held (no averaging down on the larger side)

| | |
|---|---|
| Friday evidence | 417 steps held `HEAVY_SIDE_BELOW_COST`; 5 of 194 fills added to the larger side |
| Code | `src/l5_btc5m_controller.py` hold branch at 2281–2285 / 2926–2930 (flags `_hu`, `_bc` set from 2134, 2143 / 2779, 2788); switch `straddle_stop_adding_below_cost`, `src/l5_btc5m_execution.py:1038–1043` / `1363–1368` |
| PROD | **Preserved.** The hold block is unchanged. New and default-off: no-averaging-down guard (`controller:3532–3552`, `Params.straddle_no_avg_down_tol = None`) and late-extend cutoff (`controller:3553–3580`, `Params.straddle_extend_cutoff_s = None`). Both only remove or trim orders, so if switched on they make the hold stricter, not looser. |
| HYB (maker hybrid on) | **Changed.** `src/l5_btc5m_maker_hybrid.py:133` refuses a side only once it is 2 clips heavier; below that it extends the same side whenever `fair − bid − 0.0233 > 0` (line 139). There is no below-cost test. |

### 2. Floor guard (worst-case P&L may dip at most $0.02 per cycle; completions never lower it)

| | |
|---|---|
| Friday evidence | 77 post-open fills lowered the floor, every one by ≤ $0.02; 90 sizing refusals `HOLD:negative_edge_not_a_hedge` |
| Code | `trajectory_floor` `controller:1505–1520` / `1728–1751`; `trajectory_quantity` `1523–1587` / `1754–1818`; `payoff_quantity` `1590–1641` / `1821–1885`; `win_win_quantity` `1402–1449` / `1536–1583`; `_lock_protect` `1452–1502` / `1586–1636`; refusal `PAYOFF_NO_QUANTITY` at `2345` / `2990`; dip setting `straddle_trajectory_dip_usd`, `execution:1020–1029` / `1022–1031` |
| PROD | **Preserved by default.** `trajectory_quantity`, `win_win_quantity` and `_lock_protect` are byte-identical. `payoff_quantity` gains a report-only field (`trajectory_why`). `trajectory_floor` gains an opt-in branch (`controller:1743–1750`): with `straddle_trajectory_lock_preserve` on, a lock at or above `straddle_trajectory_lock_min_usd` gets no dip at all. That is stricter than Friday and is **off unless `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE` is exactly `YES`** (`execution:1037–1043`) or an A/B arm resolves it per window (`lock_grow_arm`, `execution:1223`). |
| HYB (maker hybrid on) | **Removed.** No payoff floor, no dip. Bounds are a per-side cap of 6 clips (`maker_hybrid.py:131`) and the 2-clip skew rule. |

Not changed anywhere: the opening fill is not floor-guarded (Friday: up to −$0.0495 on the opening
clip). PROD adds an opt-in opening price offset when flat (`controller:2683–2708`,
`Params.straddle_open_offset_ticks = 0`), which moves the opening price, not its size.

### 3. Completion admitted by taker only at pair cost ≤ 0.90

| | |
|---|---|
| Friday evidence | 19 taker fills, pair cost against held average basis 0.63–0.8561; 21 crosses refused `TAKER_PAIR_NOT_PROFITABLE` |
| Code | `COMPLETION_PAIR_COST_MAX = D("0.90")` `execution:361` / `361`; `completion_pair_cost` (clamps down to it) `execution:1219–1235` / `1544–1560`; `completion_taker_fault` `execution:1394–1519` / `1719–1844`; `pmus_q1_executor.taker_completion_ok` `src/pmus_q1_executor.py:218–222` (both); controller side `_completion_cross` `controller:1785–1861` / `2059–2135`, reason `STRADDLE_COMPLETING_CROSS` at `2861` / `3506` |
| PROD | **Preserved for completions.** All of the above are byte-identical. **New crossing path, opt-in:** `_crossing_admitted` (`controller:1772–1782` / `2039–2056`) also lets a `STRADDLE_RECOVERY` buy cross when `straddle_recovery_mode` is `MAKER_THEN_TAKER`; it has its own gate (`recovery_taker_fault`, `execution:1283`) and an optional exemption from the pair cap (`recovery_pair_cap_exempt`, `execution:1277`). Default `straddle_recovery_mode = "OFF"`; the recovery block is skipped entirely when off (`controller:3781–3786`). With recovery on, a taker fill above 0.90 pair cost becomes possible, which Friday never did. |
| HYB (maker hybrid on) | **Removed.** No taker. A maker completion is posted when `bid + avg(opposite) + 0.0233 < 1` (`maker_hybrid.py:136`), i.e. pair cost up to about 0.976, against Friday's 0.96 resting cap and 0.90 taker cap. |

Note carried over from the Friday audit: the 0.90 test is against the **held average basis**, not the
marginal unmatched leg. That is unchanged in PROD.

### 4. Taker notional cap of $0.10 per order

| | |
|---|---|
| Friday evidence | largest taker order $0.0210; the cap never bound |
| Code | `taker_completion_max_usd` `execution:1355–1362` / `1680–1687`, read from `L5_BTC5M_TAKER_COMPLETION_MAX_USD`; code ceiling `TAKER_COMPLETION_MAX_USD_CEILING = D("1.00")` at `execution:1286` / `1611`; default 0 refuses every completion |
| PROD | **Mechanism preserved; value is configuration.** The function is byte-identical. The $0.10 is not in code and not in `EFFECTIVE_CONFIG`; the code allows up to $1.00. The variable is present on the service (value not read). Recovery, if on, has a separate bound (`Params.straddle_recovery_max_usd = 0.10`, `controller:780–858`). |
| HYB (maker hybrid on) | **Tightened to zero.** Taker is hard-off; setting `L5_BTC5M_MAKER_HYBRID_TAKER` makes the lane hold and cancel (fail closed). |

### 5. No forced pairing

| | |
|---|---|
| Friday evidence | 13 windows ended unbalanced and rode to settlement; no late forced completion in 379 orders |
| Code | absence of any timer-driven completion in the STRADDLE branch of `decide` (`controller:1864–3315` / `2492–4120`); `_aged_leg_cancels` (`controller:887–909` / `1021–1043`, `straddle_leg_max_age_s` 240) only cancels a stale resting leg; `no_new_entry_after_s` 270 stops new orders |
| PROD | **Preserved by default.** `_aged_leg_cancels` is byte-identical and both settings have Friday's values. The opt-in recovery mode (`recovery_plan`, `controller:2138–2491`) is the one feature that adds an order aimed at reducing a losing unmatched position (maker first, then optionally taker, after a mark trigger of −$0.01 and before 270 s). It is bounded and off by default, but when on it is a departure from "ride the residual". |
| HYB (maker hybrid on) | **Preserved.** "No taker, no sells, no forced rebalance: residual is held to settlement" (`maker_hybrid.py`, module docstring). |

## Summary table

| Friday behaviour | PROD, opt-ins off | PROD, if opt-ins on | HYB, maker hybrid on |
|---|---|---|---|
| Heavy side held | preserved | stricter (no-avg-down, late cutoff) | changed (2-clip skew rule) |
| Floor guard, $0.02 dip | preserved | stricter (lock-preserve) | removed |
| Taker completion at pair ≤ 0.90 | preserved | recovery can cross outside it | removed (no taker; maker pair up to ~0.976) |
| $0.10 taker cap | mechanism preserved, value is a variable | separate recovery bound | tightened to no taker |
| No forced pairing | preserved | recovery adds a bounded loss-reducing order | preserved |

## What freezing the reference requires in practice

1. Code: PROD (or HYB with maker hybrid off) is acceptable; FRI itself is not required.
2. The 37 keys of `L5_BTC5M_EFFECTIVE_CONFIG` equal to the values in `REFERENCE.md` §2a. They do today.
3. Recovery mode OFF; no-averaging-down tolerance unset; open offset 0; lock-preserve not `YES` and no
   A/B arm document; late-extend cutoff unset; maker hybrid not `YES`. These are not visible in the
   boot line, so the arming checklist has to read them.
4. Trajectory dip 0.02 and stop-adding-below-cost on (visible in STEP records, see `REFERENCE.md` §2b).
5. Taker completion cap $0.10, minimum margin 0.01, slippage 1 tick, fee-coefficient floor 0.11.
6. After any run, check the ledger against invariants R1–R9 in `REFERENCE.md` with `rebuild_windows.py`.

Observation, not a change: the current deployment's own log shows `L5_BTC5M_CAMPAIGN_ENDED`
(armed false, state MONITOR) at 2026-12-07T04:00:00Z and no window start on this deployment.
Nothing was touched.
