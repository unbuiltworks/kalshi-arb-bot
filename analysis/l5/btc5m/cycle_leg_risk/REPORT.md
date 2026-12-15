# BTC5m post-opening cycles: single-leg risk to a locked profit (OFFLINE; SIMULATED/REPLAY)

Branch `dev/l5-btc5m-cycle-leg-risk`, based on release `c2c8bb95`.

**Everything measured below is SIMULATED/REPLAY on recorded public book and trade tape. No live parity has been
shown for this replay (CLAUDE.md: offline replay failed parity with live). Nothing here is a fill, realized P&L or
evidence of an edge.** No venue, deployment, credential or network use. No account data, order ids or balances.

## 1. Summary

- **The weakness.** After the opening pair locks a profit, each further CYCLE initiating pair (`MH_INIT`, 0.5
  shares a side) risks 0.5 x its leg price (about $0.15 to $0.30) if only one leg fills, to earn about $0.01 to
  $0.025 if both fill. Live C103 18:30Z: +0.025 locked, then UP 0.36 filled alone, settled -0.155. The live guard
  setting (MODE=LATE, LATE_S=150) only acts in the last 150 s.
- **An existing switch already covers it. No decision code was changed.**
  `L5_BTC5M_CYCLE_PROFIT_GUARD_MODE=SINGLE_LEG` (or `BOTH`) with `RETAIN=0` is exactly the requested rule "a new
  cycle only while one of its legs filling alone keeps the window's worst case >= 0", at any time in the window.
- **It is not a middle setting.** With 0.5-share legs the test needs a locked profit of at least 0.5 x the dearer
  leg price (0.295 for the 18:30Z pair: twelve 0.95 pairs). In the replay it refused **every** cycle. SINGLE_LEG
  RETAIN 0, SINGLE_LEG RETAIN 0.5, BOTH/150 and "no post-opening cycles" produced **identical** net and final
  inventory in every one of the 182 window runs, with no cycle started. Choosing it means: opening pair only, once the opening is profitable.
- **Replay result (SIMULATED).** Post-opening cycles under the live setting contributed **-2.31 (THROUGH) / -2.29
  (QUEUE) over 91 windows**. Removing them moved net from -4.29 / -4.03 to -1.98 / -1.74. The paired difference
  is +2.3 with a standard error of about 1.0, and it has the same sign and size in both halves (+1.1 / +1.2 and
  +1.3 / +1.0). That is larger than this replay's noise, on one night of data. It is not a live measurement.
- **The trade-off.** The same setting removes the profitable cycles: 18:40Z would have kept +0.025 instead of
  +0.045. In the replay, 31 windows lose a positive cycle contribution (sum +1.3 / +1.6) so that 18 / 19 windows
  avoid a one-legged cycle (sum -3.6 / -3.9).
- **Logging added** (default OFF, no decision change): `L5_BTC5M_MH_LEG_FILL_LOG=ON`.

## 2. What the guard modes do with a one-legged cycle (code reading, verified by tests)

`src/l5_btc5m_cycle_profit_guard.py`, called from `Btc5mExecutor._mh_propose` only when a CYCLE plan contains
`MH_INIT` legs and `L5_BTC5M_CYCLE_PROFIT_GUARD=ON`.

- LOCKED = the window's worst-case settlement payoff, every staying order counted filled where that hurts.
- The guard acts only while LOCKED > 0.
- SINGLE_LEG test: refuse when, for either leg, that leg filling alone leaves a worst case < RETAIN x LOCKED.
  - RETAIN = 0: refuse when a lone leg would take the window's worst case below 0. **This is the requested rule
    (3), exactly**, and it does not depend on time. `test_single_leg_retain_0_is_exactly_one_leg_alone_keeps_worst_case_non_negative`
    sweeps it.
  - MODE `SINGLE_LEG` applies only that test. MODE `BOTH` applies it and the LATE test. With RETAIN = 0 the two
    modes differ only when a cycle passes the single-leg test with less than LATE_S remaining.
- The requested rule's arithmetic at the live sizes:

| locked before | cycle legs (x 0.5) | one leg alone | worst case | RETAIN 0 | RETAIN 0.5 (floor) |
|---|---|---|---|---|---|
| +0.025 (18:30Z) | UP 0.36 / DOWN 0.59 | UP | 0.025 - 0.18 = **-0.155** | refused | refused (0.0125) |
| +0.025 (18:30Z) | UP 0.36 / DOWN 0.59 | DOWN | 0.025 - 0.295 = -0.270 | refused | refused |
| +0.025 (18:40Z) | about 0.48 / 0.47 | either | about -0.21 | refused | refused |
| +0.045 (18:40Z, later) | about 0.48 / 0.47 | either | about -0.19 | refused | refused |
| +0.30 (twelve 0.95 pairs) | UP 0.36 / DOWN 0.59 | DOWN | +0.005 | allowed | refused (0.15) |

**What no mode covers:** a window with no locked profit (LOCKED <= 0). The guard then allows the cycle and only
the hard limits apply. In the replay this never arose: every initiating set that reached the guard had a locked
profit (683 / 722 allowed calls in the live-setting arm, all locked).

## 3. Replay study (SIMULATED)

Method: the 91-window harness of `analysis/l5/btc5m/open_admission_v2/replay_recorded.py`, unchanged (production
runner, controller, executor and maker-hybrid step on the e2e harness; recorded book each second; maker fills from
the public tape under THROUGH and QUEUE; taker fills at the limit; settlement on the recorded outcome). Data:
2026-12-10 23:25Z to 2026-12-11 07:00Z.

Every arm: `L5_BTC5M_MH_OPEN_STATES=ON`, opening taker fallback on, recovery cap 0.98, band 0.40/0.60, open_by_s
60, CYCLE, `ld_max_adds` 1, `ld_dynamic` true, cycle taker on (harness `MH_PARAMS` / `LIVE_ENV`).

| arm | guard settings |
|---|---|
| 0_GUARD_OFF | guard unset (reference only) |
| 1_BASE_LATE150 | ON, MODE=LATE, LATE_S=150 (**as live**) |
| 2_NO_CYCLES_LATE300 | ON, MODE=LATE, LATE_S=300: an existing-switch way to refuse every new cycle once a profit is locked |
| 2H_NO_CYCLES_HARD | study only: every MH_INIT set refused, locked or not |
| 3_SINGLE_LEG_R0 | ON, MODE=SINGLE_LEG, RETAIN=0 |
| 4_SINGLE_LEG_R0.5 | ON, MODE=SINGLE_LEG, RETAIN=0.5 |
| 5_BOTH_LATE150 | ON, MODE=BOTH, RETAIN=0, LATE_S=150 |
| 6_SINGLE_LEG_R0_CYCLEQTY0.04 | sensitivity only: arm 3 with `cycle_qty` 0.04, small enough to pass the test. Not a proposal. |

Columns: "cycles" are post-opening cycles (cycle id > 1). "One-legged" = ended the window unbalanced. H1 / H2 =
first 45 / last 46 windows in time order. "diff vs base" is paired against arm 1 on the same windows; se = standard
error of that sum. 0 errors and 0 reservation violations in all 1,456 runs.

#### THROUGH fill model (SIMULATED)

| arm | traded | opening complete / one-leg | cycles started | any fill | completed | one-legged (windows) | opening P&L | post-opening P&L | **net /91** | H1 | H2 | >0 | <0 | =0 | worst | diff vs base (se) | diff H1 / H2 | windows differing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0_GUARD_OFF | 71 | 57 / 14 | 120 | 102 | 75 | 27 (26) | -1.980 | -2.270 | **-4.250** | -1.920 | -2.330 | 37 | 34 | 20 | -0.332 | +0.043 (0.437) | +0.010 / +0.033 | 17 |
| 1_BASE_LATE150 | 71 | 57 / 14 | 100 | 81 | 63 | 18 (18) | -1.980 | -2.313 | **-4.293** | -1.930 | -2.363 | 39 | 32 | 20 | -0.332 | +0.000 (0.000) | +0.000 / +0.000 | 0 |
| 2H_NO_CYCLES_HARD | 71 | 57 / 14 | 0 | 0 | 0 | 0 (0) | -1.980 | 0.000 | **-1.980** | -0.795 | -1.185 | 57 | 14 | 20 | -0.285 | +2.313 (0.973) | +1.135 / +1.178 | 49 |
| 2_NO_CYCLES_LATE300 | 71 | 57 / 14 | 0 | 0 | 0 | 0 (0) | -1.980 | 0.000 | **-1.980** | -0.795 | -1.185 | 57 | 14 | 20 | -0.285 | +2.313 (0.973) | +1.135 / +1.178 | 49 |
| 3_SINGLE_LEG_R0 | 71 | 57 / 14 | 0 | 0 | 0 | 0 (0) | -1.980 | 0.000 | **-1.980** | -0.795 | -1.185 | 57 | 14 | 20 | -0.285 | +2.313 (0.973) | +1.135 / +1.178 | 49 |
| 4_SINGLE_LEG_R0.5 | 71 | 57 / 14 | 0 | 0 | 0 | 0 (0) | -1.980 | 0.000 | **-1.980** | -0.795 | -1.185 | 57 | 14 | 20 | -0.285 | +2.313 (0.973) | +1.135 / +1.178 | 49 |
| 5_BOTH_LATE150 | 71 | 57 / 14 | 0 | 0 | 0 | 0 (0) | -1.980 | 0.000 | **-1.980** | -0.795 | -1.185 | 57 | 14 | 20 | -0.285 | +2.313 (0.973) | +1.135 / +1.178 | 49 |
| 6_SINGLE_LEG_R0_CYCLEQTY0.04 | 71 | 57 / 14 | 121 | 87 | 62 | 25 (21) | -1.980 | -0.073 | **-2.053** | -0.910 | -1.143 | 57 | 14 | 20 | -0.285 | +2.241 (0.904) | +1.020 / +1.220 | 50 |

#### QUEUE fill model (SIMULATED)

| arm | traded | opening complete / one-leg | cycles started | any fill | completed | one-legged (windows) | opening P&L | post-opening P&L | **net /91** | H1 | H2 | >0 | <0 | =0 | worst | diff vs base (se) | diff H1 / H2 | windows differing |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0_GUARD_OFF | 71 | 58 / 13 | 120 | 104 | 77 | 27 (26) | -1.740 | -2.109 | **-3.849** | -1.822 | -2.026 | 36 | 34 | 21 | -0.332 | +0.183 (0.467) | +0.020 / +0.163 | 18 |
| 1_BASE_LATE150 | 71 | 58 / 13 | 104 | 83 | 64 | 19 (19) | -1.740 | -2.291 | **-4.031** | -1.842 | -2.189 | 39 | 32 | 20 | -0.332 | +0.000 (0.000) | +0.000 / +0.000 | 0 |
| 2H_NO_CYCLES_HARD | 71 | 58 / 13 | 0 | 0 | 0 | 0 (0) | -1.740 | 0.000 | **-1.740** | -0.555 | -1.185 | 58 | 13 | 20 | -0.285 | +2.291 (1.006) | +1.287 / +1.004 | 50 |
| 2_NO_CYCLES_LATE300 | 71 | 58 / 13 | 0 | 0 | 0 | 0 (0) | -1.740 | 0.000 | **-1.740** | -0.555 | -1.185 | 58 | 13 | 20 | -0.285 | +2.291 (1.006) | +1.287 / +1.004 | 50 |
| 3_SINGLE_LEG_R0 | 71 | 58 / 13 | 0 | 0 | 0 | 0 (0) | -1.740 | 0.000 | **-1.740** | -0.555 | -1.185 | 58 | 13 | 20 | -0.285 | +2.291 (1.006) | +1.287 / +1.004 | 50 |
| 4_SINGLE_LEG_R0.5 | 71 | 58 / 13 | 0 | 0 | 0 | 0 (0) | -1.740 | 0.000 | **-1.740** | -0.555 | -1.185 | 58 | 13 | 20 | -0.285 | +2.291 (1.006) | +1.287 / +1.004 | 50 |
| 5_BOTH_LATE150 | 71 | 58 / 13 | 0 | 0 | 0 | 0 (0) | -1.740 | 0.000 | **-1.740** | -0.555 | -1.185 | 58 | 13 | 20 | -0.285 | +2.291 (1.006) | +1.287 / +1.004 | 50 |
| 6_SINGLE_LEG_R0_CYCLEQTY0.04 | 71 | 58 / 13 | 118 | 82 | 58 | 24 (20) | -1.740 | -0.068 | **-1.808** | -0.630 | -1.178 | 58 | 13 | 20 | -0.285 | +2.223 (0.948) | +1.212 / +1.011 | 51 |

Reading:

- **Arms 2, 2H, 3, 4 and 5 are the same arm.** Identical counts and identical net in every window. The single-leg
  test refused all 1,700 / 1,763 initiating sets it saw. In the live-setting arm, the single-leg test would have
  refused **100%** of the 683 / 722 initiating sets the LATE mode allowed. The largest locked profit at any such
  point was $0.20, still below what the dearer leg alone would cost there.
- **Post-opening cycles were net negative here.** Live setting: 100 / 104 cycles started, 81 / 83 had a fill,
  63 / 64 completed, **18 / 19 ended one-legged** (22% of the filled ones).
  - The 18 / 19 windows with a one-legged cycle: cycle contribution -3.64 / -3.87, about -0.20 each. In all of
    them a positive opening result became a loss.
  - The 37 / 38 windows whose cycles all completed or never filled: +1.33 / +1.57.
  - A completed cycle earns about +0.02; a one-legged one loses about 0.20. Break-even is roughly one one-legged
    cycle in ten. Observed: about one in five.
- **Per-window distribution.** Live setting: 39 windows > 0, 32 < 0, worst -0.332. Without cycles: 57 / 58 > 0,
  14 / 13 < 0, worst -0.285. The remaining losers are the one-legged **openings**, which no cycle setting touches.
- **Split.** The difference is +1.14 / +1.18 (THROUGH) and +1.29 / +1.00 (QUEUE) in the two halves. Total +2.3,
  se about 1.0, so about 2.3 standard errors. The two fill models share the same windows and are not independent
  evidence.
- **Noise.** Guard OFF against LATE 150 (+0.04 / +0.18, se 0.44 / 0.47) is noise: this replay cannot say whether
  the live LATE 150 setting helps. Arm 6 against arms 2 to 5 (-0.07) is noise.
- **Arm 6** shows the single-leg test admitting cycles when the legs are small: 121 / 118 cycles, post-opening
  P&L -0.07. It keeps the cycling mechanics at about a twelfth of the size and earns nothing measurable.
- **Every arm still loses overall** on these windows (-1.7 to -4.3). Nothing here shows a profitable system.

## 4. The two live sequences (regression tests, `tests/test_l5_btc5m_cycle_leg_risk.py`)

Harness scenarios on the 5 s wake grid; prices as live, timing compressed.

| sequence | setting | orders | result |
|---|---|---|---|
| 18:30Z | live (LATE 150) | opening 0.47 / 0.48 fills; cycle UP 0.36 / DOWN 0.59; UP fills; DOWN worked at 0.59 then 0.62, never fills; cycle taker refused MAKER_DWELL then PAIR_ABOVE_CEILING_ALL_IN | **-0.155 if DOWN** (+0.345 if UP): the live number |
| 18:30Z | SINGLE_LEG R0, SINGLE_LEG R0.5, BOTH/150 | opening only; the cycle is refused `SINGLE_LEG_BELOW_LOCKED_FLOOR` on the first step it is proposed; no MH_INIT is ever sent | **+0.025 either way** |
| 18:40Z | live (LATE 150) | opening 0.44 / 0.51; two cycles complete; later initiating pairs rest unfilled; from < 150 s remaining every new cycle is refused LATE_WINDOW and none rests | +0.075 in the harness (its cycles complete at 0.95; live they completed nearer 0.98, +0.045) |
| 18:40Z | SINGLE_LEG R0, SINGLE_LEG R0.5, BOTH/150 | opening only | **+0.025: both profitable cycles are blocked too** |

Completion safety (owner constraint): `test_stopping_cycles_never_stops_completion_of_existing_inventory` runs the
18:30Z path with the opening left one-legged under LATE 150 and under SINGLE_LEG. Orders, placements, cancels,
steps and payoff are identical and the light side keeps being worked. The guard is only ever called for `MH_INIT`
legs; the existing `tests/test_l5_btc5m_cycle_profit_guard_completion_safety.py` covers completions, rungs and the
cycle taker with the guard on.

## 5. Recommendation: exact env values

No code change is needed for the protection. On `c2c8bb95` (or this branch), one value changes from live:

```
L5_BTC5M_CYCLE_PROFIT_GUARD=ON                 # unchanged
L5_BTC5M_CYCLE_PROFIT_GUARD_MODE=BOTH          # was LATE
L5_BTC5M_CYCLE_PROFIT_GUARD_RETAIN=0           # default; state it explicitly
L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S=150         # unchanged
# everything else as live: L5_BTC5M_MH_OPEN_STATES=ON, recovery cap 0.98, band 0.40/0.60, taker terms, all limits
# optional, this branch only (logging, no decision change):
L5_BTC5M_MH_LEG_FILL_LOG=ON
```

- BOTH rather than SINGLE_LEG: it is the single-leg rule plus the LATE rule already live, so nothing live is
  removed. In practice the two are the same (section 3).
- RETAIN 0.5 adds nothing at these sizes.
- Unchanged: the opening band, the recovery cap, taker terms and every dollar limit.
- **This is an owner decision, not a tuning step.** It turns the lane into "one opening pair per window" whenever
  the opening locks a profit. Arming it needs the owner's approval in their own words for an exact SHA.

## 6. Caveats

- **One night, 91 windows, 57 / 58 with a completed opening.** The +2.3 rests on 18 / 19 one-legged-cycle windows.
- **No live parity for this replay.** 5 s wakes, a simulated venue, fills inferred from public prints, taker fills
  at the limit. The one-legged cycle rate (about 22% here) is the number the conclusion depends on, and it is
  exactly what a fill model can get wrong. Live evidence is thin: C103 18:30Z and c99 14:25Z / 14:30Z went one-legged;
  18:40Z and C102 16:50Z completed.
- **Related earlier result.** CLAUDE.md lists "freeze at first Win-Win" as tested and not distinguishable from
  noise on the Friday campaign. This setting is close to that rule for this controller. The replay here is a
  different release and data set and shows a clearer difference, but it does not overturn that record; it should
  be confirmed on our own settled windows before being treated as established.
- **It reduces repeated accumulation to almost nothing**, against the canonical direction (continuous
  accumulation, frequency before size). It also cuts filled volume, so any reward or rebate tied to volume falls.
  No reward or rebate is counted anywhere in this study.
- **It does not address the larger loss source in the replay:** one-legged openings (14 / 13 windows, -1.98 /
  -1.74 even with no cycles), where the earlier acquisition-quality study found no pre-fill signal.
- **A real middle option does not exist as a switch.** It would be a sizing rule (cycle size limited so a lone leg
  costs no more than the locked profit, growing as profit accumulates). Arm 6 suggests it would be economically
  negligible at current profit per pair. Not implemented, not recommended, noted only.
- **Unverified:** the harness reproduces the 18:30Z prices and the -0.155 result, not the live timing (48 s, fill
  in < 1 s) or the live 0.98 cycle pairs of 18:40Z. The full test suite was not run.

## 7. Logging switch (no decision change)

`L5_BTC5M_MH_LEG_FILL_LOG` (exact `ON`; anything else OFF), in `src/l5_btc5m_execution.py`
(`Btc5mExecutor._mh_leg_fill_log`, called from the telemetry-only `_mh_report`). No new module, so the image
import closure is unchanged.

With it, the step line's `maker_hybrid.leg_fill_log` carries, per initiating pair (the opening and each cycle), on
the steps that touch the record:

| field | meaning |
|---|---|
| `cycle`, `kind`, `side`, `price` | the leg whose fill was seen first (MH_OPEN or MH_INIT) |
| `placed_t_s`, `first_fill_seen_t_s`, `placed_to_fill_s` | the row's existing telemetry stamps and their difference |
| `both_sides_same_step` | both legs' fills were first seen on the same step |
| `other_side`, `other_ask_at_fill` | the other side's best ask on the step that saw the fill |
| `other_ask_1s`, `other_ask_5s` (+ `_dt_s`) | that ask on the first step >= 1 s and >= 5 s after, with the actual offset |

Limits, stated plainly:

- Times are **step** times, not venue timestamps. With wakes every few seconds, `placed_to_fill_s` is an upper
  bound at wake resolution (a sub-second fill reads as one wake), and the "+1 s" sample is usually the next wake.
  The `_dt_s` fields say what was actually sampled.
- Notes are in memory per market; a restart drops samples still pending.
- It reads the durable rows and the step book and writes only the report. An exception inside it is caught and
  reported as `leg_fill_log_error`.

Tests: unset and a non-enabling value give identical full step reports; ON gives identical orders, placements,
venue sends, exact-id cancels, steps, plans, cycles and payoff, and step reports identical apart from the log's
own key, on both sequences under four settings. The existing base-commit parity test
(`tests/test_l5_btc5m_cycle_profit_guard_parity.py`) still passes on this tree with the switch unset.

## 8. Tests run

| run | result |
|---|---|
| `tests/test_l5_btc5m_cycle_leg_risk.py` (new) | 37 passed |
| `tests/test_l5_btc5m_open_admission_v2.py` | 27 passed |
| `tests/test_l5_btc5m_cycle_profit_guard*.py` (5 files, base-commit parity included) | 372 passed |
| the three above in one run | **436 passed**, 0 failed |
| `tests/test_l5_btc5m_dockerfile_import_closure.py`, `test_l5_btc5m_image_deps.py`, `test_l5_btc5m_e2e_acceptance.py`, `test_l5_btc5m_maker_hybrid.py` | 121 passed |
| replay (`replay_cycles.py`), 8 arms x 2 fill models x 91 windows | 1,456 items, 0 errors |

**The full test suite was not run.**

## Files

- `src/l5_btc5m_execution.py`: the logging switch only.
- `tests/test_l5_btc5m_cycle_leg_risk.py`: 37 tests (guard arithmetic, 18:30Z, 18:40Z, completion safety, logging parity).
- `analysis/l5/btc5m/cycle_leg_risk/replay_cycles.py`: the replay arms (one pytest item per arm x model x window).
- `analysis/l5/btc5m/cycle_leg_risk/aggregate.py`, `replay_results.json`: tables and per-arm totals.
