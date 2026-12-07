# BTC5m Friday floor candidate

Branch `dev/l5-btc5m-friday-floor-candidate`, base `09db3e8f4f3356cc643607d6cff6994dcc83438a`
(the Friday-compatible release commit, production deployment e7399eb8).
Offline work only. Nothing here was deployed, armed, or sent to the venue.
All counterfactual figures are **HYPOTHETICAL** replays, never realized P&L.

Line numbers below are in this branch.

## 1. What changed (all default off)

| Variable | Default | Accepts | Effect when on |
|---|---|---|---|
| `L5_BTC5M_FLOOR_PROTECT` | off | exactly `YES` | Once a window holds a positive secured win-win floor, no resting, in-flight or new buy may lower it under any fill combination. |
| `L5_BTC5M_FLOOR_PROTECT_ALLOWANCE_USD` | `0` | `[0, 0.02]`, anything else reads 0 | Permitted give-back below the secured floor. |
| `L5_BTC5M_STRANDED_COMPLETION` | off | exactly `YES` | Fee-aware taker completion of the lighter side, see section 4. |
| `L5_BTC5M_STRANDED_COMPLETION_MODE` | `FLOOR_NONNEG` | exactly `LOSS_BOUND`, else `FLOOR_NONNEG` | Which floor condition admits the completion. |
| `L5_BTC5M_STRANDED_COMPLETION_MAX_PAIR_COST` | `0.96` | `(0.50, 0.96]`; unreadable reads `0.90` | All-in completed pair cost bound. Cannot exceed 0.96 or the existing `straddle_max_completed_pair_cost`. |

Source: `src/l5_btc5m_execution.py:1136-1189` (parsers), `:1191` (`stranded_completion_fault`),
`:1252` (`optin_state`); `src/l5_btc5m_controller.py:2525-2851` (`floor_protect`,
`stranded_completion_plan`, helpers). Reporting: `L5_BTC5M_OPTIN_STATE` boot line in
`src/l5_btc5m_runner.py` directly after `L5_BTC5M_EFFECTIVE_CONFIG`.

Flags-off parity: `replay.py` reconstructs 866 Friday decision steps from the
Friday reference ledger; digests of the controller output generated on the pristine
base (`data/golden_09db3e8f4.json`) match the candidate with both flags off on
866/866 steps (`tests/test_l5_btc5m_floor_protect.py`). The reconstruction is
approximate (inventory from fills seen by each step, resting orders from
`orders.csv`): against the logged Friday decisions it reproduces the same action on
856/866 and the same placed orders on 758/866, so parity is proven for the
controller on these inputs, not for the live inputs of Friday themselves.

## 2. Existing opt-ins and their defaults (verified in code)

All in `src/l5_btc5m_execution.py`. "Friday" = the value needed for Friday-identical behaviour.

| Variable | Line | Default / off rule | Friday |
|---|---|---|---|
| `L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD` | 1018 | 0 = off, max 0.10 | `0.02` |
| `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE` | 1034 | on only for exact `YES` (or `ALTERNATE` via `lock_grow_arm` :1420) | unset |
| `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD` | 1045 | 0 | unset |
| `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL` | 1063 | unset = off | unset |
| `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM` | 1352 | unset = off | unset |
| `L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S` | 1084 | unset = off | unset |
| `L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS` | 1106 | unset = off | unset |
| `L5_BTC5M_ACTION_EVAL` | 1127 | on only for exact `SHADOW` | unset |
| `L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS` / `_ARM` | 1382-1383 | 0 / unset | unset |
| `L5_BTC5M_STRADDLE_RECOVERY_MODE` | 1447 | anything but `MAKER` / `MAKER_THEN_TAKER` = OFF | unset |
| `L5_BTC5M_RECOVERY_TAKER` | 1448 | exact `YES` | unset |
| `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT` | 1449 | exact `YES` | unset |
| `L5_BTC5M_FLOOR_PROTECT`, `L5_BTC5M_STRANDED_COMPLETION` | 1136, 1159 | exact `YES` | unset |
| `L5_BTC5M_TAKER_COMPLETION_MAX_USD` | 1807 | 0 = every taker completion refused; hard ceiling 1.00 | `0.10` |
| `L5_BTC5M_TAKER_MIN_MARGIN` | 1818 | floor 0.01 | `0.01` |
| `L5_BTC5M_TAKER_SLIPPAGE_TICKS` | 1820 | 1 | `1` |
| `L5_BTC5M_TAKER_FEE_COEF_FLOOR` | 1628 | unset | `0.11` |
| `L5_BTC5M_COMPLETION_PAIR_COST` | 331 | clamped down to 0.90 (`:361`) | `0.90` |

### Arming checklist for Friday-identical behaviour

Set exactly as on Friday (see `replay.py: FRIDAY_ENV` for the full list used by the
parity replay): STRADDLE strategy, clip 0.05, max side 0.30, max unmatched 0.10,
max window loss 0.20, book-relative ON, requote 2 ticks, leg max age 240 s, pair
ceiling 0.99, completion pair cost 0.90, max completed pair cost 0.96, taker
completion YES with cap 0.10, margin 0.01, slippage 1 tick, fee coefficient floor
0.11, payoff sizing ON, unified sizing ON, stop-add-below-cost ON, trajectory dip 0.02.

Leave UNSET: every variable marked "unset" in the table above, `L5_SUBMIT_PAUSE`
state must be deliberate (the boot line prints UNSET / PAUSED / RUNNING), all
`L5_LATE_FAVORITE_*`, `L5_SHADOW_ONLY`.

The boot line `L5_BTC5M_OPTIN_STATE` prints every one of these, the per-order taker
cap, the pause state, whether an operator halt is set, the ceiling allowance as
presence and validity only (no amounts), and a single `friday_identical` boolean
that is true only when every item above holds. It contains no keys, tokens or URLs
(asserted by test).

## 3. Floor protection

Definition. With held quantity `q_up`, `q_down` and total cost `C` (fees included),
the secured floor is `min(q_up, q_down) - C`: the net payoff whichever side wins.

When the flag is on and the floor is positive, the protected level is

    level = max(0, max(current floor, in-memory peak floor this window) - allowance)

An order is admissible only if, for every combination of the other kept working
orders and every fill quantity of each (maker fills are linear so the vertices
suffice; taker fills are enumerated at every venue increment because the fee is
cent-rounded), the resulting floor is `>= min(level, floor without this order)`.
In-flight orders are taken as given, resting orders are checked oldest first and
cancelled when inadmissible, new maker buys are trimmed to the largest admissible
size or dropped, new takers are dropped. More than 10 working orders, or any
exception, withholds all new orders (fail closed).

Protected level chosen: allowance 0, i.e. the secured floor itself, never below
zero. Rationale: the owner's requirement is that a reached win-win is not given
back; any positive allowance reproduces the Friday failure in smaller size.

Comparison with Friday's `$0.02` trajectory dip. Friday allowed an add whose
projected trajectory dipped the floor by up to $0.02. In 8 of 24 windows a positive
floor was reached and then lost through such adds filling one-sided. With the flag
on, those adds are not sent once the floor is positive.

What Friday behaviour changes with the flag on: (a) nothing before a window first
reaches a positive floor; (b) after that, same-side EXTEND and re-quote orders that
could lower the floor are withheld, so the window largely stops cycling inventory;
(c) resting orders that became floor-reducing are cancelled. This is a real
behavioural departure from the L5 thesis that EXTEND is first-class: it trades
cycling profit for certainty (section 5 shows it cost more than it saved on Friday).

Overlap. The existing `..._TRAJECTORY_LOCK_PRESERVE` opt-in is economically close.
Its A/B on 2026-12-05 was control -0.0421 vs lock-and-grow -0.0684, inside noise.
The new flag differs in checking every partial-fill combination of working orders
rather than the projected trajectory of the new order only.

### 3a. Stale inventory, cancel race, taker overshoot

The loop sleeps 5.0 s between steps and fills reach the controller's inventory
about 6-7 s after they happen (Friday reference, `LATENCY.md` at d19414a2). A
fill that creates the lock therefore cannot be acted on when it happens, and the
candidate does not change the cadence. The guard is instead applied to every
outstanding order before the lock exists (`_fp_prospective`,
`src/l5_btc5m_controller.py`):

- **Before the lock.** While the outstanding orders could between them take the
  worst outcome above zero (`_fp_lock_reachable`, an upper bound, so a doubt reads
  as reachable), nothing may be outstanding that could bring it back down by more
  than the allowance (`_fp_worst_drop`, also an upper bound): no buy on the heavier
  side, and no lighter-side quantity beyond the deficit. Lighter-side orders are
  admitted first, so a completion is kept in preference to an extension; a resting
  order that fails is cancelled, a new maker is trimmed or withheld.
- **Cancel race.** The executor hands the controller every order that is not
  terminal, including unacknowledged/uncertain ones (`_resting`,
  `src/l5_btc5m_execution.py`, "An UNCERTAIN order is included") and marks
  `cancel_pending` when a cancel was requested. `floor_protect` counts all of them
  as fillable in every combination, in both the pre-lock and the locked branch,
  and an order it cancels itself stays counted. If orders already in flight can
  break the level, `in_flight_risk: true` is reported; that exposure cannot be
  removed, only not added to.
- **First step that sees the lock.** Every resting order that could take any fill
  combination below the level is cancelled on that step.
- **Taker overshoot.** With the flag on, a crossing buy is withheld unless it is on
  the lighter side and no larger than the deficit net of every lighter-side order
  of ours not confirmed gone; working lighter-side makers are cancelled so the
  cross can follow on a later step, and no new lighter-side maker is sent beside a
  cross. The stranded-completion planner applies the same two rules on its own
  (`stranded_completion_plan`: `WAITING_FOR_OWN_ORDERS_TO_CLEAR`, deficit net of
  in-flight quantity).

**Friday code, flags off: not serialised.** The live order bound for STRADDLE is
two orders per rung, one a side (`live_order_bound`, `execution.py`), and in
unified mode the lighter side's maker leg can rest while a completion cross is
sent. I found no gate in the base code that confirms the maker's cancel before
the cross or sizes the cross net of it. With both flags off that exposure is
exactly Friday's; it is closed only when `L5_BTC5M_FLOOR_PROTECT=YES`.

What cannot be guaranteed: (a) orders already in flight when the guard first
applies; (b) the locked branch protects the last CONFIRMED floor: a fill that
raises the floor and a later fill that returns part of that rise, both inside one
unseen interval, end at or above the confirmed level but below the unseen peak;
(c) the peak is held in memory, so a restart falls back to the current floor;
(d) the check runs in the controller and is not repeated in the executor.

Behavioural cost before the lock: once a completion that would lock is resting,
no same-side extension rests beside it. That is one-sided working of inventory at
that point, a further departure from Friday. The counterfactual in section 5
passes Friday's own concurrent orders to the guard and the totals did not move,
but it cannot show fills Friday never had.

Owner-required tests (`tests/test_l5_btc5m_floor_protect.py`):

| Requirement | Test |
|---|---|
| (1) fill-triggered re-evaluation | `test_fill_that_creates_the_lock_is_guarded_before_it_happens`, `test_first_step_that_sees_the_lock_cancels_what_can_lower_it` |
| (2) pending-cancel worst case | `test_pending_cancel_orders_count_as_fillable_worst_case`, `test_an_order_in_flight_is_counted_and_never_blamed_on_a_new_one` |
| (3) taker sizing vs all outstanding lighter-side makers | `test_taker_is_sized_against_all_outstanding_lighter_side_makers` (resting, cancel pending, uncertain), `test_stranded_cross_waits_for_confirmed_cancel_and_nets_in_flight` |
| (4) every partial-fill subset at venue increments | `test_presubmission_check_enumerates_every_partial_fill_subset`, `test_invariant_over_every_partial_fill_combination` |

Requirement (1) is met ahead of the fill rather than at it: there is no fill event
in the lane to trigger on, only the next step.

## 4. Completion gate as it actually is, and the stranded-completion flag

Verified in code at the base commit:

- The completion pair cost is fixed at 0.90: `COMPLETION_PAIR_COST_MAX = D("0.90")`
  (`execution.py:361`); the environment value is clamped down to it
  (`completion_pair_cost`, `:1741`). The code comment records that it was tightened
  from 0.96 on 2026-11-16 because 0.96 measured worse than no completion on 536
  shadow windows.
- Controller basis is the **average cost of the whole heavier side**; the completion
  ceiling is `floor_to_tick(0.90 - avg)`. A cross (`_completion_cross`,
  `controller.py:2089`) needs limit = min(ceiling, ask + slippage ticks) >= ask, a
  per-share fee `coef * p * (1 - p)`, a saving of at least the taker margin (0.01),
  and avg + limit + fee <= 0.90. Quantity is the whole unmatched quantity.
- Executor (`completion_taker_fault`, `execution.py:1916`) re-checks on the
  **dearest lot** basis: `1 - basis - worst - fee(worst) >= taker margin`, the fee
  coefficient floor, notional <= `L5_BTC5M_TAKER_COMPLETION_MAX_USD` (0 refuses),
  depth, and book age <= 3 s.

So a leg whose completion would cost between 0.90 and break-even is never completed.

`L5_BTC5M_STRANDED_COMPLETION=YES` adds one path: a marketable limit on the lighter
side only, when at the executable ask and after the quantity-dependent
(cent-rounded) fee the floor strictly rises AND either the floor ends >= 0
(`FLOOR_NONNEG`) or the worst-case loss shrinks (`LOSS_BOUND`). The limit is capped
at the computed maximum price; all-in pair cost <= min(0.96, configured bound,
existing max completed pair cost). It requires the existing taker grant, uses the
existing per-order taker cap, respects venue increments, max side, max unmatched and
window loss as they are (none raised), needs known depth (haircut 0.25), cancels its
own working light-side orders first, and is re-checked in the executor
(`stranded_completion_fault`) before the unchanged `completion_taker_fault`.

Policy note: this flag admits takers above the 0.90 clamp. The 2026-11-16 evidence
in the code argues against that, and the Friday evaluation below does not support
it either.

## 5. Friday evaluation (HYPOTHETICAL, Friday data only)

Method: `evaluate.py`. Subset replay: Friday's actual fills are kept or dropped by
the candidate's own functions; settlement uses the real winner. It cannot model
fills Friday never had, queue changes, or how later decisions would have changed.
Modeled taker fills are flagged MODELED and assume the sampled ask was executable
for the quantity; **depth was not logged on Friday**. The book is known only at
decision steps (a few seconds apart); nothing is inferred between samples.

(a) Never-paired legs. Every sampled step after the fill had an all-in completion
pair cost >= 1.00:

| Window | Steps sampled after fill | Best all-in pair cost seen |
|---|---|---|
| 1545z | 43 | 1.1475 |
| 1550z | 35 | 1.0773 |
| 1620z | 33 | 1.1268 |
| 1630z | 21 | 1.0831 |

Zero sampled opportunities in (0.90, break-even]. The stranded-completion flag would
not have rescued any of these four legs. They account for -0.1627 of Friday's losses.

(b) and (c): see `data/counterfactual_table.md`. Totals over 24 windows:

| Variant | Net (USD) | Win-win at end | Losing windows |
|---|---|---|---|
| Friday as-is (settled) | +0.0312 | 11 | 10 |
| Floor-protect | -0.0474 | 19 | 4 |
| Stranded completion | +0.0257 | 11 | 10 |
| Both | -0.0506 | 19 | 4 |

Floor-protect turns six small reached-then-lost losses into small gains (for
example 1700z -0.0138 to +0.0032, 1625z -0.0136 to +0.0009) but forgoes the cycling
profit of the winners (1520z +0.0510 to +0.0036, 1605z +0.0278 to +0.0007, 1510z
+0.0247 to +0.0032). Net effect on Friday is -0.0786, and every difference is inside
campaign noise (about +-0.15 on 24 windows). Stranded completion produced 4 modeled
fills (1505z, 1605z, 1615z, 1650z), all in windows that Friday later paired by maker
anyway, for a net -0.0055.

Conclusion: on Friday's data neither flag improves expected net; floor-protect
reduces the number of losing windows from 10 to 4 and removes give-backs, at the
cost of upside. The four never-paired first legs are the dominant loss and neither
flag addresses them.

## 6. Tests

Run with `python3 -m pytest -q -p no:cacheprovider`.

| Run | Base 09db3e8f4 | Candidate 5176d569 |
|---|---|---|
| Full suite, `--continue-on-collection-errors tests` | 62 failed, 24666 passed, 28 skipped, 1 xfailed, 26 errors | 62 failed, 24721 passed, 28 skipped, 1 xfailed, 26 errors |
| Failure and error ids | 88 | the same 88, none added, none removed |
| Focused (126 files: all BTC5m plus payoff, floor, partial-fill, authorization, arming, reconciliation, settlement) | not run as a set | 3762 passed, 2 failed (both in `test_gemini_settlement_observability.py`, missing `httpx`, also failing at base) |
| `tests/test_l5_btc5m_floor_protect.py` | n/a | 55 passed |

The command as prescribed (without `--continue-on-collection-errors`) prints no
counts at either commit: three test modules fail to import `httpx` and pytest
stops at collection. The +55 passed are the new file.

The later commit that adds `L5_BTC5M_PREFLIGHT_FAST_RETRY` (see `EARLY_BOOK.md`)
is separate from the frozen SHA above; its tests are in
`tests/test_l5_btc5m_preflight_fast_retry.py`. The boot line reports
`preflight_fast_retry` and `friday_identical` is false when it is on.

See also `VENUE.md` (fees, order types) and `ENVELOPE.md` (proposal only).
