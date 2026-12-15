# BTC5m late-cycle profit guard (OFFLINE, SIMULATED)

Branch `dev/l5-btc5m-late-cycle-guard`, built on `dev/l5-btc5m-e2e-acceptance` at
c557ccb56dda8c3ad759ac1ce7a5652e8980c37c (the release being armed live; that branch is not touched).

**Everything below is SIMULATED.** The runs use the e2e acceptance harness's simulated venue with scripted books
and fills. They show mechanism only. Nothing here is a fill, realized P&L or evidence of an edge. Payoffs are
MODELED settlement values on simulated fills, net of the harness's fee model.

## 1. Problem

Once matched profit is locked (the window's worst-case payoff > 0), the CYCLE controller can start a fresh
two-sided initiating pair (`MH_INIT`). If only one leg fills before the window ends, the locked profit is erased.

- Live, campaign c99: at 1425z the worst case went from +0.04 to −0.07; at 1430z from +0.0375 to −0.2575.
- Simulated, harness scenario (a), arm ON: the floor reached +0.05 after three pairs, and the 4th cycle
  (t = 190–255 s) ended −0.21 if UP.

`L5_BTC5M_EXTEND_PROFIT_GUARD` refuses only same-side extends. An initiating pair from balanced inventory is not an
extend, so it is not covered.

## 2. What was built (default OFF)

New module `src/l5_btc5m_cycle_profit_guard.py` (added to `deploy/l5_btc5m_live/Dockerfile`), called from
`Btc5mExecutor._mh_propose` (CYCLE branch, right after `MH.cycle_plan`) through `_cycle_profit_guard`. It runs only
when the main switch is ON and the plan contains `MH_INIT` legs.

| switch | values | default |
|---|---|---|
| `L5_BTC5M_CYCLE_PROFIT_GUARD` | exact `ON`; anything else is OFF | OFF |
| `L5_BTC5M_CYCLE_PROFIT_GUARD_MODE` | `SINGLE_LEG` \| `LATE` \| `BOTH` | `BOTH` |
| `L5_BTC5M_CYCLE_PROFIT_GUARD_RETAIN` | decimal in [0, 1] | 0 |
| `L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S` | decimal seconds in [0, 300] | 90 |

**LOCKED** is the minimum, over outcomes, of the worst-case settlement payoff. It counts filled inventory and fees,
plus every outstanding order that stays whatever is decided about the initiation:
- other strategies' pending orders (`pend`);
- the orders the planner keeps.

Each such order is counted as filled where that hurts.

While LOCKED > 0, a NEW initiating set is refused when:

- **(a) SINGLE_LEG:** for any one leg, filling that leg alone (its sibling not filling) leaves a worst case below
  RETAIN × LOCKED;
- **(b) LATE:** the remaining window time (300 − t) is below LATE_S.

Both parts are always evaluated. They are reported separately in the step report under
`maker_hybrid.cycle_profit_guard.single_leg` and `.late`, each with its own `would_refuse` flag. MODE decides which
part refuses.

Behaviour:

- **On refusal:** every `MH_INIT` leg is dropped from the wanted set (both or none, as the planner sends them). The
  plan reads `CYCLE_BLOCKED:CYCLE_PROFIT_GUARD:<reason>`. A resting, unfilled initiation of the current cycle is
  therefore no longer wanted, and the existing set step withdraws it by exact id. This happens in (a) under LATE
  at t = 215 s.
- **Never touched:** completion rungs, completions, light-side orders, ladder-down adds (still the extend guard's
  job) and the opening. The guard cannot raise any cap, size or limit.
- **Fails closed:** an invalid MODE, RETAIN or LATE_S, unreadable state, or (under LATE or BOTH) an unknown window
  time each refuse the initiation.
- **Design choice to review:** a resting initiation that is being re-priced is left out of LOCKED. Otherwise the
  guard could never fire on a re-price, because the old resting pair always makes the worst case negative.

## 3. Comparison: release arm ON vs ON + guard (SIMULATED)

Method:

- `tests/test_l5_btc5m_cycle_profit_guard_e2e.py` runs every harness scenario on the release arm ON and on
  ON + guard. That is (a)–(h) plus the four (i) pre-send variants.
- The guard is run in each mode, with RETAIN 0 and LATE_S 90, plus a LATE_S sensitivity check at 120 and 150.
- `results.json` holds the raw output. `render.py` renders the table below.

How the columns are measured:

- **Floor:** min over outcomes of (filled qty − filled cost), taken per step on filled inventory only.
- **Final floor:** the minimum of the harness's net-of-fee payoff vector.
- **"Lost":** the release arm ON minus the guarded arm.

### Summary (scenarios where any arm differs)

| scenario | arm | completed cycles | payoff if UP / DOWN | floor high-water (t) | final floor | filled lost | matched lost |
|---|---|---|---|---|---|---|---|
| (a) quiet balanced | ON | 3 | −0.2100 / 0.2900 | 0.0500 (190 s) | **−0.2100** | – | – |
| | +G SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (5 s) | 0.0300 | 2.50 | 1.00 |
| | +G LATE (90) | 3 | 0.0500 / 0.0500 | 0.0500 (190 s) | **0.0500** | 0.50 | 0.00 |
| | +G BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (5 s) | 0.0300 | 2.50 | 1.00 |
| (e) reversal | ON | 1 | −0.1625 / 0.3375 | 0.0425 (175 s) | **−0.1625** | – | – |
| | +G SINGLE_LEG | 1 | 0.0425 / 0.0425 | 0.0425 (175 s) | 0.0425 | 0.50 | 0.00 |
| | +G LATE (90) | 1 | −0.1625 / 0.3375 | 0.0425 (175 s) | −0.1625 | 0.00 | 0.00 |
| | +G LATE (120 / 150) | 1 | 0.0425 / 0.0425 | 0.0425 (175 s) | 0.0425 | 0.50 | 0.00 |
| | +G BOTH | 1 | 0.0425 / 0.0425 | 0.0425 (175 s) | 0.0425 | 0.50 | 0.00 |
| (f) falling complement | ON | 4 | 0.0600 / 0.0600 | 0.0600 (170 s) | 0.0600 | – | – |
| | +G SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (40 s) | 0.0300 | 3.00 | 1.50 |
| | +G LATE (90/120/150) | 4 | 0.0600 / 0.0600 | 0.0600 (170 s) | 0.0600 | 0.00 | 0.00 |
| | +G BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (40 s) | 0.0300 | 3.00 | 1.50 |
| (h) 1425z cap | ON | 2 | 0.0400 / 0.0400 | 0.0400 (245 s) | 0.0400 | – | – |
| | +G SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (40 s) | 0.0300 | 1.00 | 0.50 |
| | +G LATE (90/120/150) | 2 | 0.0400 / 0.0400 | 0.0400 (245 s) | 0.0400 | 0.00 | 0.00 |
| | +G BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (40 s) | 0.0300 | 1.00 | 0.50 |

The other scenarios are identical on every arm: final payoff, cycles and filled quantity.

- **(b) and (c):** the guard refuses initiations, but on these paths the release arm's later initiations never
  filled either.
- **(d) and (g):** no profit is ever locked.
- **(i) variants:** no pair completes.

### Reading (SIMULATED; no edge claimed)

- **SINGLE_LEG at RETAIN 0 effectively ends accumulation after the first completed pair.**
  - A single initiating leg costs about q × p (0.50 × ~0.5 ≈ $0.25). One leg filling alone therefore drops the
    worst case by about that much.
  - The test passes only when LOCKED exceeds roughly one leg's notional. On these paths LOCKED is $0.03–0.06.
  - Raising RETAIN only makes it stricter. It protects the floor in (a) and (e), but costs 2–3 completed cycles in
    (a), (f) and (h). In (f) the final floor falls from +0.06 to +0.03, which is worse than the unguarded arm.
- **LATE at 90 s** fixes (a), the case in the brief (final floor −0.21 → +0.05), at a cost of only the 4th cycle's
  one filled leg. It costs nothing in (f) and (h).
  - It does not catch (e). There the losing cycle starts at t = 175 s, with 125 s remaining.
  - LATE_S 120 or 150 also catches (e), still with no loss in (f) and (h).
  - LATE_S is a time heuristic, so any threshold can be beaten by a path whose unpaired leg fills earlier.
- **BOTH equals SINGLE_LEG** on every path here, because SINGLE_LEG at RETAIN 0 already refuses every
  post-lock initiation.

This is not evidence that any mode improves settled P&L. The harness paths are scripted, there are six of them that
lock profit, and the simulated fill model has no parity with live execution. The live c99 cases (1425z, 1430z)
are the motivating evidence. Settled live windows are needed before the guard is judged.

### Full table (all scenarios × all arms)

| scenario | arm | completed cycles | payoff if UP / if DOWN | floor high-water (t s) | final floor | filled UP+DOWN (lost vs ON) | matched (lost vs ON) | guard refusals (first t, reason) |
|---|---|---|---|---|---|---|---|---|
| (a) quiet balanced open | ON | 3 | -0.2100 / 0.2900 | 0.0500 (190.0) | -0.2100 | 3.50 (0.00) | 1.50 (0.00) | 0 |
| (a) quiet balanced open | ON+G_SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (5.0) | 0.0300 | 1.00 (2.50) | 0.50 (1.00) | 53 (t=5.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (a) quiet balanced open | ON+G_LATE | 3 | 0.0500 / 0.0500 | 0.0500 (190.0) | 0.0500 | 3.00 (0.50) | 1.50 (0.00) | 11 (t=215.0, LATE_WINDOW) |
| (a) quiet balanced open | ON+G_BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (5.0) | 0.0300 | 1.00 (2.50) | 0.50 (1.00) | 53 (t=5.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (a) quiet balanced open | ON+G_LATE_120 | 3 | 0.0500 / 0.0500 | 0.0500 (190.0) | 0.0500 | 3.00 (0.50) | 1.50 (0.00) | 16 (t=190.0, LATE_WINDOW) |
| (a) quiet balanced open | ON+G_LATE_150 | 3 | 0.0500 / 0.0500 | 0.0500 (190.0) | 0.0500 | 3.00 (0.50) | 1.50 (0.00) | 16 (t=190.0, LATE_WINDOW) |
| (b) one-sided open fill | ON | 1 | 0.0300 / 0.0300 | 0.0300 (80.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 0 |
| (b) one-sided open fill | ON+G_SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (80.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 38 (t=80.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (b) one-sided open fill | ON+G_LATE | 1 | 0.0300 / 0.0300 | 0.0300 (80.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 11 (t=215.0, LATE_WINDOW) |
| (b) one-sided open fill | ON+G_BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (80.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 38 (t=80.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (b) one-sided open fill | ON+G_LATE_120 | 1 | 0.0300 / 0.0300 | 0.0300 (80.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 17 (t=185.0, LATE_WINDOW) |
| (b) one-sided open fill | ON+G_LATE_150 | 1 | 0.0300 / 0.0300 | 0.0300 (80.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 23 (t=155.0, LATE_WINDOW) |
| (c) partial fill on one leg | ON | 1 | 0.0300 / 0.0300 | 0.0300 (210.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 0 |
| (c) partial fill on one leg | ON+G_SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (210.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 12 (t=210.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (c) partial fill on one leg | ON+G_LATE | 1 | 0.0300 / 0.0300 | 0.0300 (210.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 11 (t=215.0, LATE_WINDOW) |
| (c) partial fill on one leg | ON+G_BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (210.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 12 (t=210.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (c) partial fill on one leg | ON+G_LATE_120 | 1 | 0.0300 / 0.0300 | 0.0300 (210.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 12 (t=210.0, LATE_WINDOW) |
| (c) partial fill on one leg | ON+G_LATE_150 | 1 | 0.0300 / 0.0300 | 0.0300 (210.0) | 0.0300 | 1.00 (0.00) | 0.50 (0.00) | 12 (t=210.0, LATE_WINDOW) |
| (d) one-way against unfilled leg | ON | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (d) one-way against unfilled leg | ON+G_SINGLE_LEG | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (d) one-way against unfilled leg | ON+G_LATE | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (d) one-way against unfilled leg | ON+G_BOTH | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (d) one-way against unfilled leg | ON+G_LATE_120 | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (d) one-way against unfilled leg | ON+G_LATE_150 | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (e) reversal mid-window | ON | 1 | -0.1625 / 0.3375 | 0.0425 (175.0) | -0.1625 | 2.00 (0.00) | 0.75 (0.00) | 0 |
| (e) reversal mid-window | ON+G_SINGLE_LEG | 1 | 0.0425 / 0.0425 | 0.0425 (175.0) | 0.0425 | 1.50 (0.50) | 0.75 (0.00) | 19 (t=175.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (e) reversal mid-window | ON+G_LATE | 1 | -0.1625 / 0.3375 | 0.0425 (175.0) | -0.1625 | 2.00 (0.00) | 0.75 (0.00) | 0 |
| (e) reversal mid-window | ON+G_BOTH | 1 | 0.0425 / 0.0425 | 0.0425 (175.0) | 0.0425 | 1.50 (0.50) | 0.75 (0.00) | 19 (t=175.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (e) reversal mid-window | ON+G_LATE_120 | 1 | 0.0425 / 0.0425 | 0.0425 (175.0) | 0.0425 | 1.50 (0.50) | 0.75 (0.00) | 17 (t=185.0, LATE_WINDOW) |
| (e) reversal mid-window | ON+G_LATE_150 | 1 | 0.0425 / 0.0425 | 0.0425 (175.0) | 0.0425 | 1.50 (0.50) | 0.75 (0.00) | 19 (t=175.0, LATE_WINDOW) |
| (f) falling complementary prices | ON | 4 | 0.0600 / 0.0600 | 0.0600 (170.0) | 0.0600 | 4.00 (0.00) | 2.00 (0.00) | 0 |
| (f) falling complementary prices | ON+G_SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (40.0) | 0.0300 | 1.00 (3.00) | 0.50 (1.50) | 46 (t=40.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (f) falling complementary prices | ON+G_LATE | 4 | 0.0600 / 0.0600 | 0.0600 (170.0) | 0.0600 | 4.00 (0.00) | 2.00 (0.00) | 0 |
| (f) falling complementary prices | ON+G_BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (40.0) | 0.0300 | 1.00 (3.00) | 0.50 (1.50) | 46 (t=40.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (f) falling complementary prices | ON+G_LATE_120 | 4 | 0.0600 / 0.0600 | 0.0600 (170.0) | 0.0600 | 4.00 (0.00) | 2.00 (0.00) | 0 |
| (f) falling complementary prices | ON+G_LATE_150 | 4 | 0.0600 / 0.0600 | 0.0600 (170.0) | 0.0600 | 4.00 (0.00) | 2.00 (0.00) | 0 |
| (g) late-window completion | ON | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (g) late-window completion | ON+G_SINGLE_LEG | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (g) late-window completion | ON+G_LATE | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (g) late-window completion | ON+G_BOTH | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (g) late-window completion | ON+G_LATE_120 | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (g) late-window completion | ON+G_LATE_150 | 0 | 0.4050 / -0.3450 | 0 | -0.3450 | 0.75 (0.00) | 0 (0) | 0 |
| (h) 1425z cap reproduction | ON | 2 | 0.0400 / 0.0400 | 0.0400 (245.0) | 0.0400 | 2.00 (0.00) | 1.00 (0.00) | 0 |
| (h) 1425z cap reproduction | ON+G_SINGLE_LEG | 1 | 0.0300 / 0.0300 | 0.0300 (40.0) | 0.0300 | 1.00 (1.00) | 0.50 (0.50) | 46 (t=40.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (h) 1425z cap reproduction | ON+G_LATE | 2 | 0.0400 / 0.0400 | 0.0400 (245.0) | 0.0400 | 2.00 (0.00) | 1.00 (0.00) | 5 (t=245.0, LATE_WINDOW) |
| (h) 1425z cap reproduction | ON+G_BOTH | 1 | 0.0300 / 0.0300 | 0.0300 (40.0) | 0.0300 | 1.00 (1.00) | 0.50 (0.50) | 46 (t=40.0, SINGLE_LEG_BELOW_LOCKED_FLOOR) |
| (h) 1425z cap reproduction | ON+G_LATE_120 | 2 | 0.0400 / 0.0400 | 0.0400 (245.0) | 0.0400 | 2.00 (0.00) | 1.00 (0.00) | 5 (t=245.0, LATE_WINDOW) |
| (h) 1425z cap reproduction | ON+G_LATE_150 | 2 | 0.0400 / 0.0400 | 0.0400 (245.0) | 0.0400 | 2.00 (0.00) | 1.00 (0.00) | 5 (t=245.0, LATE_WINDOW) |
| (i) touch moves in gap, PDA off | ON | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) touch moves in gap, PDA off | ON+G_SINGLE_LEG | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) touch moves in gap, PDA off | ON+G_LATE | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) touch moves in gap, PDA off | ON+G_BOTH | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) touch moves in gap, PDA off | ON+G_LATE_120 | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) touch moves in gap, PDA off | ON+G_LATE_150 | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) touch moves in gap, PDA on | ON | 0 | -0.2550 / 0.2450 | 0 | -0.2550 | 0.50 (0.00) | 0 (0) | 0 |
| (i) touch moves in gap, PDA on | ON+G_SINGLE_LEG | 0 | -0.2550 / 0.2450 | 0 | -0.2550 | 0.50 (0.00) | 0 (0) | 0 |
| (i) touch moves in gap, PDA on | ON+G_LATE | 0 | -0.2550 / 0.2450 | 0 | -0.2550 | 0.50 (0.00) | 0 (0) | 0 |
| (i) touch moves in gap, PDA on | ON+G_BOTH | 0 | -0.2550 / 0.2450 | 0 | -0.2550 | 0.50 (0.00) | 0 (0) | 0 |
| (i) touch moves in gap, PDA on | ON+G_LATE_120 | 0 | -0.2550 / 0.2450 | 0 | -0.2550 | 0.50 (0.00) | 0 (0) | 0 |
| (i) touch moves in gap, PDA on | ON+G_LATE_150 | 0 | -0.2550 / 0.2450 | 0 | -0.2550 | 0.50 (0.00) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA off | ON | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA off | ON+G_SINGLE_LEG | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA off | ON+G_LATE | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA off | ON+G_BOTH | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA off | ON+G_LATE_120 | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA off | ON+G_LATE_150 | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA on | ON | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA on | ON+G_SINGLE_LEG | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA on | ON+G_LATE | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA on | ON+G_BOTH | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA on | ON+G_LATE_120 | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |
| (i) moved before pre-send read, PDA on | ON+G_LATE_150 | 0 | 0.0000 / 0.0000 | 0 | 0.0000 | 0 (0) | 0 (0) | 0 |

## 4. OFF parity and tests

`tests/test_l5_btc5m_cycle_profit_guard_parity.py` follows the style of the completion-priority parity test. It
compares three runs:

- this tree with the switch unset;
- the main switch at the non-enabling value `on`, with every sub-setting set at its most restrictive (BOTH, RETAIN 1,
  LATE_S 300);
- base c557ccb5, extracted with `git archive` and run in a subprocess.

All three must be identical on:

- seven maker-hybrid sim scenarios: venue sends without the client order id, exact-id cancels, and per-step open
  sets;
- every harness scenario (a)–(h) on both the OFF arm and the release ON arm: orders, `_place` traces, cancels,
  steps, payoffs, inventory, cycles and fees.

Further non-enabling values (`YES`, ` ON`, empty) match unset. A sanity test confirms that the driver detects a
change once the guard is ON.

Other tests:

- `tests/test_l5_btc5m_cycle_profit_guard.py` covers switch parsing, both tests, mode selection, the strict LATE
  threshold, fail-closed handling of invalid settings and unreadable state, and the executor wiring (only `MH_INIT`
  legs are dropped; other legs are untouched).
- `tests/test_l5_btc5m_cycle_profit_guard_e2e.py` is the comparison matrix above. On every guarded run it asserts:
  - refusals are `INIT` only;
  - no `_place` refusal comes from this guard;
  - no early reservation release;
  - R1 still holds.

Reproduce:

```
L5_CPG_OUT=/path/results.json python3 -m pytest -q tests/test_l5_btc5m_cycle_profit_guard_e2e.py
python3 analysis/l5/btc5m/late_cycle_guard/render.py /path/results.json
```

## 5. Authority

Nothing was deployed, armed or sent to a venue. The switch is default OFF. Turning it on in any live lane needs the
owner's explicit approval for an exact SHA.
