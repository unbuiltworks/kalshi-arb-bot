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
| `L5_BTC5M_CYCLE_PROFIT_GUARD_MODE` | `SINGLE_LEG` \| `LATE` \| `BOTH` \| `ADAPTIVE` (§7) | `BOTH` |
| `L5_BTC5M_CYCLE_PROFIT_GUARD_RETAIN` | decimal in [0, 1] | 0 |
| `L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S` | decimal seconds in [0, 300] | 90 |
| `L5_BTC5M_CYCLE_PROFIT_GUARD_PCOMPLETE` | ADAPTIVE only: JSON `[[min_remaining_s, p], ...]` | `DEFAULT_PCOMPLETE` (§7) |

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

## 5. Completion is never blocked (owner requirement)

Stopping new cycles must never prevent an economically beneficial completion of existing inventory. That covers
maker completion, completion rungs, the light side, the opening recovery and the approved cycle-taker fallback.

**Why it holds by construction.**

- `MH.cycle_plan` emits `MH_INIT` legs only in the BALANCED state (no side holds ≥ 0.01 unmatched). With
  unmatched inventory it emits completion rungs (and at most one ladder-down add), never `MH_INIT`.
- The guard is called only when the plan contains `MH_INIT` legs, and it can only remove `MH_INIT` legs.
- The fallback, cycle-taker, init-recovery and `_place` paths never reference the guard.

**What the tests check** (`tests/test_l5_btc5m_cycle_profit_guard_completion_safety.py`). The tests run
trajectories over every harness scenario (a)–(h), plus the two re-price scenarios (e1) and (e2) of §6. They cover
the guard OFF and the guard ON in every mode at every cutoff: LATE and BOTH at LATE_S 60/90/120/150, plus
SINGLE_LEG and ADAPTIVE. Those two do not read LATE_S, which a separate test pins.

On every step of every trajectory, the executor's maker-hybrid proposal (`_mh_propose`) is evaluated again on the
identical state under five settings:

- guard OFF;
- the trajectory's own setting;
- the most refusing setting of each test: SINGLE_LEG at RETAIN 1, LATE at LATE_S 300, and ADAPTIVE at P = 0.

The tests assert the following:

- **Unmatched state:** whenever either side holds ≥ 0.01 more filled shares than the other, the wanted set is
  identical to the guard-OFF set under every setting. That means the same kinds, sides, prices, quantities and
  order: completion rungs, light-side bids, ladder-down adds, kept opening legs and recovery-filtered sets.
- **Any state:** every non-`MH_INIT` leg is identical to the guard-OFF leg, in the same order.
- **Guard calls:** every call to the guard happens on a balanced state.
- **Trajectory before the first refusal:** until the guard's first refusal, each guarded trajectory has the same
  plans, fallback, cycle-taker and init-recovery outcomes, and step states, as the OFF run. After it, every refusal
  is `INIT`.
- **`_place`:** no `_place` call is ever refused by this guard, and no reservation is released early.
- **Pure read:** the re-evaluation does not perturb the run. A run with it and a plain OFF run give identical
  orders, payoffs and steps.
- **Structural:** the guard module is consulted at exactly one site, in the CYCLE branch of `_mh_propose`.

Result: all pass (counts in §9). Every scenario passes through unmatched states on the OFF trajectory, and the test
insists that it does.

## 6. Re-price dependence of the LATE cutoff (scenario (e))

**What happened in (e) with LATE_S 120 (SIMULATED).** The trace comes from the harness, release arm ON.

| t (s) | remaining | release arm ON (guard OFF) | ON + LATE_120 |
|---|---|---|---|
| 175 | 125 | cycle 2 proposed and placed: UP 0.50 / DOWN 0.44 (`MH_INIT`, 0.50 each); locked floor +0.0425 | same: 125 ≥ 120, the guard passes |
| 180 | 120 | the book moved: the plan re-prices the pair to UP 0.53 / DOWN 0.41; both resting legs are cancelled by exact id (the venue confirms after one more read) | same (120 is not < 120) |
| 185 | 115 | the re-priced pair UP 0.53 / DOWN 0.41 is placed | the re-priced pair is a NEW initiation with 115 s left: **refused** (`LATE_WINDOW`); nothing is placed |
| 195 | 105 | DOWN 0.41 fills alone; UP 0.53, then completion rungs UP 0.57 / 0.53, never fill | flat at +0.0425 |
| end | | **−0.1625 if UP** / +0.3375 if DOWN | **+0.0425 / +0.0425** |

LATE_120 therefore did not stop the cycle proposed at t = 175 s. It stopped the replacement pair that the re-price
would have placed at t = 185 s. The catch depends on three accidents of this path:

1. the book moved enough at t = 180 s to trigger a re-price;
2. the re-price withdraws and re-places, so the replacement counts as a new initiation;
3. neither original leg filled before it was withdrawn.

There is also a design detail. A resting initiation that is being re-priced is left out of LOCKED (§2). Without
that, the guard could not have fired on the re-price.

**New scenarios: the leg fills before the cutoff.** These are (e1) and (e2) in the completion-safety module, with
the same book path as (e):

- **(e1):** the t = 175 s DOWN 0.44 initiation fills at t = 177 s, before the re-price.
- **(e2):** the same leg fills in the race with the t = 180 s re-price cancel. The venue fills it just before the
  cancel reaches it.

| scenario | arm | payoff if UP / DOWN | first guard refusal | what happens |
|---|---|---|---|---|
| (e) | ON / LATE_90 | −0.1625 / +0.3375 | – | as above |
| (e) | LATE_120 | +0.0425 / +0.0425 | t = 185 (the re-price) | caught only through the re-price |
| (e) | LATE_150, SINGLE_LEG, ADAPTIVE | +0.0425 / +0.0425 | t = 175 | refused at proposal |
| (e1) | ON / LATE_90 / **LATE_120** | **−0.1775 / +0.3225** | – | DOWN 0.44 fills at 177. The state is IMBALANCED, so the planner emits completion rungs (UP 0.54 from t = 185; 0.54 / 0.50 at t = 250), identical on every arm. They never fill: UP rallies to 0.60. One-legged at the close. |
| (e1) | LATE_150, SINGLE_LEG, ADAPTIVE | +0.0425 / +0.0425 | t = 175 | the pair is never placed |
| (e2) | ON / LATE_90 / **LATE_120** | **−0.1775 / +0.3225** | – | identical to (e1): the fill in the race leaves the same IMBALANCED state, and the same rungs are placed |
| (e2) | LATE_150, SINGLE_LEG, ADAPTIVE | +0.0425 / +0.0425 | t = 175 | never placed |

Reading:

- A LATE cutoff protects only cycles proposed after it, plus, by accident, a re-placement after it. Once a leg of a
  pair proposed before the cutoff has filled, the guard rightly does nothing: that state needs completion, and
  completion is never blocked (§5).
- The completion rungs are placed exactly as with the guard OFF. On this path they do not fill, so the outcome is
  the unguarded one.
- To catch (e) without relying on a re-price, the cutoff must exceed the remaining time at proposal: here
  LATE_S > 125 s, e.g. 150.

## 7. Cutoff study on recorded market paths (SIMULATED / REPLAY)

**All numbers in this section are SIMULATED REPLAY on recorded books. Fill-model parity with live is NOT
established, and §7.2 shows it is poor.** Nothing here is a fill, a settlement or realized P&L.

### 7.1 Tool

There are three parts:

- **`analysis/l5/btc5m/late_cycle_guard/extract_paths.py`** reads saved Railway exports (`deploy` or `rows` lists of
  `{timestamp, message}`). From each window it keeps only:
  - per `L5_BTC5M_STEP`: `t_in_window_s`, the UP bid and ask, and the touch depth;
  - the own fills' time, side, price and quantity (used for the diagnostic only);
  - the settlement outcome, when a session report carries one.

  It writes no order, fill, client or account id, and no balance. The c99 extraction is committed as
  `paths/c99.json`.
- **`tests/test_l5_btc5m_cycle_guard_replay.py`** drives the e2e acceptance harness, which runs the production
  runner, controller and executor on the release arm ON. The book at simulated time t is the last recorded book at
  or before t.
  - Arms: guard OFF, LATE 60/90/120/150 and ADAPTIVE.
  - Fill models (a resting maker BUY at px):
    - **TOUCH:** the harness default. The side's ask ≤ px, or its bid < px.
    - **THROUGH2:** the side's bid ≤ px − 2 ticks. This is pessimistic: a queue proxy.
    - **NEAR1:** the side's ask ≤ px + 1 tick, or its bid ≤ px. This is optimistic: fills that happen between two
      recorded books.
    - **PARTIAL:** TOUCH, but each qualifying step fills half of the remainder.
  - Outputs: `$L5_CGR_OUT`, rendered by `render_replay.py`. Windows with fewer than 10 two-sided books, or a first
    book after 30 s, are skipped and listed.
- **`pcomplete.py`** estimates P(complete | ≥ 1 leg filled) by remaining time. It also runs the live-fill
  diagnostic.

Reproduce:

```
python3 analysis/l5/btc5m/late_cycle_guard/extract_paths.py analysis/l5/btc5m/late_cycle_guard/paths/c99.json EXPORTS...
L5_CGR_OUT=/tmp/r.json python3 -m pytest -q tests/test_l5_btc5m_cycle_guard_replay.py
python3 analysis/l5/btc5m/late_cycle_guard/render_replay.py /tmp/r.json
python3 analysis/l5/btc5m/late_cycle_guard/pcomplete.py analysis/l5/btc5m/late_cycle_guard/paths/*.json
```

### 7.2 Fill-model diagnostic against live fills (c99)

Each own live maker fill of c99 1425z (seven fills, all in the exports) was checked against the recorded book just
before the step that reported it, and the book at that step:

| model | live fills it would detect on the recorded books |
|---|---|
| TOUCH (harness default) | 2 / 7 |
| THROUGH2 | 2 / 7 |
| NEAR1 | 6 / 7 |

Five of the seven live fills happened while the recorded book, sampled about every 5.5 s, never reached the
order's price under TOUCH. The fills occur inside the sampling interval. Replay on sampled books therefore
under-fills relative to live, for both the second leg and the lone leg.

There is a second symptom. Live, 1425z went from +0.04 to −0.07. The TOUCH replay of the same books completes four
cycles and ends +0.055. The replay does not reproduce live, and this is the reason every number below is
SIMULATED.

### 7.3 Results on c99 paths

Four windows were replayed (1400z, 1405z, 1410z, 1425z). 1415z and 1430z have one and two books only. 1400z is
truncated at 107 s and held flat after that. The proxy outcome is UP if and only if the last recorded UP mid is
above 0.5; it is NOT a settlement (no export carries one).

**Aggregate over 4 replayed windows (SIMULATED / REPLAY)**

| fill model | arm | completed cycles | sum final floor | sum payoff at last-book proxy | windows ending one-legged | windows where arm differs from OFF | guard-refused windows |
|---|---|---|---|---|---|---|---|
| TOUCH | OFF | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| TOUCH | LATE_60 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| TOUCH | LATE_90 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| TOUCH | LATE_120 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| TOUCH | LATE_150 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| TOUCH | ADAPTIVE | 3 | -0.2925 | -0.2925 | 1/4 | 2 | 2 |
| THROUGH2 | OFF | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| THROUGH2 | LATE_60 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| THROUGH2 | LATE_90 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| THROUGH2 | LATE_120 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| THROUGH2 | LATE_150 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| THROUGH2 | ADAPTIVE | 3 | -0.2925 | -0.2925 | 1/4 | 2 | 2 |
| NEAR1 | OFF | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| NEAR1 | LATE_60 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| NEAR1 | LATE_90 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| NEAR1 | LATE_120 | 5 | -0.3925 | -0.3925 | 2/4 | 0 | 0 |
| NEAR1 | LATE_150 | 3 | -0.4125 | -0.4125 | 2/4 | 1 | 1 |
| NEAR1 | ADAPTIVE | 3 | -0.2925 | -0.2925 | 1/4 | 2 | 2 |
| PARTIAL | OFF | 1 | -0.5661 | -0.5661 | 3/4 | 0 | 0 |
| PARTIAL | LATE_60 | 1 | -0.5661 | -0.5661 | 3/4 | 0 | 0 |
| PARTIAL | LATE_90 | 1 | -0.5661 | -0.5661 | 3/4 | 0 | 0 |
| PARTIAL | LATE_120 | 1 | -0.5661 | -0.5661 | 3/4 | 0 | 0 |
| PARTIAL | LATE_150 | 1 | -0.3155 | -0.3155 | 2/4 | 1 | 1 |
| PARTIAL | ADAPTIVE | 1 | -0.3155 | -0.3155 | 2/4 | 1 | 1 |

<details><summary>Per window, every arm and fill model (c99)</summary>

| window | books (t first-last) | fill model | arm | cycles | payoff if UP / DOWN | final floor | floor high-water (t) | proxy outcome: payoff | filled / matched | first guard refusal |
|---|---|---|---|---|---|---|---|---|---|---|
| 1400z | 19 (4.24-107.58) | TOUCH | OFF | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_60 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_90 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_120 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_150 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (30.0) | DOWN: 0.0250 | 1.00 / 0.50 | t=30.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1400z | 19 (4.24-107.58) | THROUGH2 | OFF | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_60 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_90 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_120 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_150 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (30.0) | DOWN: 0.0250 | 1.00 / 0.50 | t=30.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1400z | 19 (4.24-107.58) | NEAR1 | OFF | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_60 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_90 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_120 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_150 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (30.0) | DOWN: 0.0250 | 1.00 / 0.50 | t=30.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1400z | 19 (4.24-107.58) | PARTIAL | OFF | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_60 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_90 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_120 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_150 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | ADAPTIVE | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | OFF | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_60 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_90 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_120 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_150 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | ADAPTIVE | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | OFF | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_60 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_90 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_120 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_150 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | ADAPTIVE | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | OFF | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_60 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_90 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_120 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_150 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | ADAPTIVE | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | OFF | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_60 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_90 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_120 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_150 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | ADAPTIVE | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | OFF | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_60 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_90 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_120 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_150 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | ADAPTIVE | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=35.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1425z | 45 (6.56-266.88) | THROUGH2 | OFF | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_60 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_90 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_120 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_150 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | ADAPTIVE | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=35.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1425z | 45 (6.56-266.88) | NEAR1 | OFF | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_60 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_90 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_120 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_150 | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=160.0 LATE_WINDOW |
| 1425z | 45 (6.56-266.88) | NEAR1 | ADAPTIVE | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=35.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1425z | 45 (6.56-266.88) | PARTIAL | OFF | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_60 | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_90 | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_120 | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_150 | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (175.0) | UP: 0.0250 | 1.00 / 0.50 | t=175.0 LATE_WINDOW |
| 1425z | 45 (6.56-266.88) | PARTIAL | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (175.0) | UP: 0.0250 | 1.00 / 0.50 | t=175.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |

</details>

Skipped (fewer than 10 two-sided books, or first book after t=30 s): 1415z (books=1 first_t=4.12), 1430z (books=2 first_t=4.27)

Reading:

- **No post-lock cycle in c99 is late enough for a cutoff ≤ 120 s to matter.** Under every fill model, LATE
  60/90/120 changed no window.
  - The one-legged outcomes on these paths come from cycles started EARLY:
    - **1400z:** a cycle proposed at t ≈ 30 s with 270 s left; one leg fills and the window ends at −0.095 if
      DOWN.
    - **1405z:** the opening leg never completes.
  - No time cutoff can catch these.
- **LATE_150 is sensitive to the fill model.**
  - Under NEAR1 it refuses at t = 160 s in 1425z and gives up two completed cycles: final floor +0.055 → +0.035.
  - Under PARTIAL it refuses at t = 175 s in 1425z and avoids a one-legged end: −0.2256 → +0.025.
  - Under TOUCH and THROUGH2 it changes nothing.
- **ADAPTIVE** (default table, §7.4) refuses early, at t = 30–35 s:
  - It fixes 1400z (−0.095 → +0.025) under every model except PARTIAL.
  - It costs 1425z two cycles (+0.055 → +0.035) under TOUCH, THROUGH2 and NEAR1.
  - It saves 1425z under PARTIAL (−0.2256 → +0.025).
  - Summed over windows it is the best arm under every fill model here, but the sample is four windows.
- **The TOUCH and THROUGH2 rows are identical in aggregate.** BTC5m books move several ticks between 5.5 s
  samples, so whenever the touch condition holds, the two-ticks-through condition usually holds too.
- **The sensitive assumption is fill completeness (PARTIAL), not the fill price rule.**

### 7.4 ADAPTIVE rule (`L5_BTC5M_CYCLE_PROFIT_GUARD_MODE=ADAPTIVE`, default OFF)

While LOCKED > 0, a new initiation pair is allowed only if

    P(remaining) × EDGE  ≥  (1 − P(remaining)) × LOSS

where:

- **EDGE** = the pair's locked edge if both legs fill: q × (1 − p_UP − p_DOWN) − fees.
- **LOSS** = LOCKED minus the worst case if the worse leg fills alone. This is the floor a one-legged outcome
  gives up, with current inventory and every staying order included.
- **P(remaining)** = P(the pair completes | at least one leg fills), read from a step table at the remaining window
  time.

EDGE ≤ 0 refuses. The book enters through the leg prices, which set EDGE and LOSS. P depends on remaining time
only, because there are too few windows to condition on more. The SINGLE_LEG and LATE tests are still evaluated
and reported beside it.

- **The table is overridable.** `L5_BTC5M_CYCLE_PROFIT_GUARD_PCOMPLETE` accepts a JSON
  `[[min_remaining_s, p], ...]`.
- **It fails closed.** An invalid table refuses (`CONFIG_UNREADABLE`), and so does an unknown time
  (`STATE_UNREADABLE`).
- **Parity tests** (`tests/test_l5_btc5m_cycle_profit_guard_adaptive.py`):
  - ADAPTIVE with P ≡ 1 is identical to the unguarded release arm on every harness scenario.
  - ADAPTIVE with P ≡ 0 is identical to LATE with LATE_S 300.
  - OFF parity against c557ccb5 is unchanged.

**The break-even P is high.** With pair ceiling 0.96, EDGE ≥ 0.02 on q = 0.50. LOSS ≈ q × the dearer leg's price
≈ 0.25. Break-even is P ≥ LOSS / (EDGE + LOSS) ≈ 0.90–0.93. ADAPTIVE is therefore close to "no new cycle after the
first lock, unless completion is nearly certain or the pair is unusually cheap". This follows directly from
valuing a one-legged outcome at its floor cost. Valuing it at expected settlement, where a fairly priced lone leg
has EV ≈ 0 before adverse selection, would allow almost every cycle. The floor view is what this guard exists to
protect.

**Estimated P (`pcomplete.py`, c99).** Proposals are 5 s apart in each replayable window (books from ≤ 30 s to
≥ 240 s). The legs are priced as the planner prices them (best bid − 2 ticks, shaded to ≤ 0.96) and rest
unchanged. Late proposals are censored, because the books end before 300 s.

own live maker fills: 7; seen on the recorded books by TOUCH 2, THROUGH2 2, NEAR1 6
windows used: 2 (1405z, 1425z)
| fill model | remaining s | events (>= 1 leg filled) | completed | P(complete) | 90% Wilson | windows with events |
|---|---|---|---|---|---|---|
| TOUCH | >= 0 | 5 | 2 | 0.40 | [0.14, 0.73] | 1 |
| TOUCH | >= 60 | 8 | 5 | 0.62 | [0.35, 0.84] | 2 |
| TOUCH | >= 90 | 12 | 5 | 0.42 | [0.22, 0.64] | 2 |
| TOUCH | >= 120 | 12 | 8 | 0.67 | [0.43, 0.84] | 2 |
| TOUCH | >= 150 | 58 | 54 | 0.93 | [0.85, 0.97] | 2 |
| THROUGH2 | >= 0 | 5 | 2 | 0.40 | [0.14, 0.73] | 1 |
| THROUGH2 | >= 60 | 7 | 5 | 0.71 | [0.41, 0.90] | 2 |
| THROUGH2 | >= 90 | 12 | 4 | 0.33 | [0.16, 0.57] | 2 |
| THROUGH2 | >= 120 | 12 | 8 | 0.67 | [0.43, 0.84] | 2 |
| THROUGH2 | >= 150 | 58 | 53 | 0.91 | [0.83, 0.96] | 2 |
| NEAR1 | >= 0 | 5 | 2 | 0.40 | [0.14, 0.73] | 1 |
| NEAR1 | >= 60 | 12 | 6 | 0.50 | [0.29, 0.71] | 2 |
| NEAR1 | >= 90 | 12 | 5 | 0.42 | [0.22, 0.64] | 2 |
| NEAR1 | >= 120 | 12 | 8 | 0.67 | [0.43, 0.84] | 2 |
| NEAR1 | >= 150 | 58 | 54 | 0.93 | [0.85, 0.97] | 2 |

`DEFAULT_PCOMPLETE` takes the lowest of the fill models per bucket, then the non-decreasing lower envelope in
remaining time:

| remaining ≥ (s) | 0 | 60 | 90 | 120 | 150 |
|---|---|---|---|---|---|
| P | 0.33 | 0.33 | 0.33 | 0.67 | 0.91 |

It rests on **two windows** (1405z and 1425z). Proposals within a window are strongly dependent, so the 90 % Wilson
intervals shown understate the uncertainty.

<!-- C102_BEGIN -->
### 7.5 Update with c102 exports (SIMULATED / REPLAY)

c102 windows replayed so far: 1625z. 1625z is an export truncated at 154 s (held flat after), so it counts only in the all-windows aggregate.

**Aggregate over 5 replayed windows (SIMULATED / REPLAY)**

| fill model | arm | completed cycles | sum final floor | sum payoff at last-book proxy | windows ending one-legged | windows where arm differs from OFF | guard-refused windows |
|---|---|---|---|---|---|---|---|
| TOUCH | OFF | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| TOUCH | LATE_60 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| TOUCH | LATE_90 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| TOUCH | LATE_120 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| TOUCH | LATE_150 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| TOUCH | ADAPTIVE | 3 | -0.6075 | -0.6075 | 2/5 | 2 | 2 |
| THROUGH2 | OFF | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| THROUGH2 | LATE_60 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| THROUGH2 | LATE_90 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| THROUGH2 | LATE_120 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| THROUGH2 | LATE_150 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| THROUGH2 | ADAPTIVE | 3 | -0.6075 | -0.6075 | 2/5 | 2 | 2 |
| NEAR1 | OFF | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| NEAR1 | LATE_60 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| NEAR1 | LATE_90 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| NEAR1 | LATE_120 | 5 | -0.7075 | -0.7075 | 3/5 | 0 | 0 |
| NEAR1 | LATE_150 | 3 | -0.7275 | -0.7275 | 3/5 | 1 | 1 |
| NEAR1 | ADAPTIVE | 3 | -0.6075 | -0.6075 | 2/5 | 2 | 2 |
| PARTIAL | OFF | 1 | -0.7861 | -0.7861 | 4/5 | 0 | 0 |
| PARTIAL | LATE_60 | 1 | -0.7861 | -0.7861 | 4/5 | 0 | 0 |
| PARTIAL | LATE_90 | 1 | -0.7861 | -0.7861 | 4/5 | 0 | 0 |
| PARTIAL | LATE_120 | 1 | -0.7861 | -0.7861 | 4/5 | 0 | 0 |
| PARTIAL | LATE_150 | 1 | -0.5355 | -0.5355 | 3/5 | 1 | 1 |
| PARTIAL | ADAPTIVE | 1 | -0.5355 | -0.5355 | 3/5 | 1 | 1 |

<details><summary>Per window, every arm and fill model (c99 + c102)</summary>

| window | books (t first-last) | fill model | arm | cycles | payoff if UP / DOWN | final floor | floor high-water (t) | proxy outcome: payoff | filled / matched | first guard refusal |
|---|---|---|---|---|---|---|---|---|---|---|
| 1400z | 19 (4.24-107.58) | TOUCH | OFF | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_60 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_90 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_120 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | LATE_150 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | TOUCH | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (30.0) | DOWN: 0.0250 | 1.00 / 0.50 | t=30.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1400z | 19 (4.24-107.58) | THROUGH2 | OFF | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_60 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_90 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_120 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | LATE_150 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | THROUGH2 | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (30.0) | DOWN: 0.0250 | 1.00 / 0.50 | t=30.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1400z | 19 (4.24-107.58) | NEAR1 | OFF | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_60 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_90 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_120 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | LATE_150 | 1 | 0.4050 / -0.0950 | -0.0950 | 0.0250 (30.0) | DOWN: -0.0950 | 1.50 / 0.50 | - |
| 1400z | 19 (4.24-107.58) | NEAR1 | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (30.0) | DOWN: 0.0250 | 1.00 / 0.50 | t=30.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1400z | 19 (4.24-107.58) | PARTIAL | OFF | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_60 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_90 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_120 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | LATE_150 | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1400z | 19 (4.24-107.58) | PARTIAL | ADAPTIVE | 0 | 0.0913 / -0.0387 | -0.0387 | 0.0185 (35.0) | DOWN: -0.0387 | 0.87 / 0.37 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | OFF | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_60 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_90 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_120 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | LATE_150 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | TOUCH | ADAPTIVE | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | OFF | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_60 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_90 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_120 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | LATE_150 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | THROUGH2 | ADAPTIVE | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | OFF | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_60 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_90 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_120 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | LATE_150 | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | NEAR1 | ADAPTIVE | 0 | -0.3525 / 0.3975 | -0.3525 | 0 (None) | UP: -0.3525 | 0.75 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | OFF | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_60 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_90 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_120 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | LATE_150 | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1405z | 44 (4.16-244.07) | PARTIAL | ADAPTIVE | 0 | -0.3018 / 0.3182 | -0.3018 | 0 (None) | UP: -0.3018 | 0.62 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | TOUCH | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | THROUGH2 | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | NEAR1 | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | OFF | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_60 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_90 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_120 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | LATE_150 | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1410z | 27 (4.04-145.92) | PARTIAL | ADAPTIVE | 0 | 0.0000 / 0.0000 | 0.0000 | 0 (None) | DOWN: 0.0000 | 0 / 0 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | OFF | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_60 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_90 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_120 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | LATE_150 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | TOUCH | ADAPTIVE | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=35.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1425z | 45 (6.56-266.88) | THROUGH2 | OFF | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_60 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_90 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_120 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | LATE_150 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (160.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | THROUGH2 | ADAPTIVE | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=35.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1425z | 45 (6.56-266.88) | NEAR1 | OFF | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_60 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_90 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_120 | 4 | 0.0550 / 0.0550 | 0.0550 | 0.0550 (195.0) | UP: 0.0550 | 4.00 / 2.00 | - |
| 1425z | 45 (6.56-266.88) | NEAR1 | LATE_150 | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=160.0 LATE_WINDOW |
| 1425z | 45 (6.56-266.88) | NEAR1 | ADAPTIVE | 2 | 0.0350 / 0.0350 | 0.0350 | 0.0350 (160.0) | UP: 0.0350 | 2.00 / 1.00 | t=35.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1425z | 45 (6.56-266.88) | PARTIAL | OFF | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_60 | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_90 | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_120 | 1 | -0.2256 / 0.1444 | -0.2256 | 0.0250 (175.0) | UP: -0.2256 | 1.37 / 0.50 | - |
| 1425z | 45 (6.56-266.88) | PARTIAL | LATE_150 | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (175.0) | UP: 0.0250 | 1.00 / 0.50 | t=175.0 LATE_WINDOW |
| 1425z | 45 (6.56-266.88) | PARTIAL | ADAPTIVE | 1 | 0.0250 / 0.0250 | 0.0250 | 0.0250 (175.0) | UP: 0.0250 | 1.00 / 0.50 | t=175.0 ADAPTIVE_EV_BELOW_ONE_LEG_LOSS |
| 1625z | 26 (6.12-142.3) | TOUCH | OFF | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | TOUCH | LATE_60 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | TOUCH | LATE_90 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | TOUCH | LATE_120 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | TOUCH | LATE_150 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | TOUCH | ADAPTIVE | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | THROUGH2 | OFF | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | THROUGH2 | LATE_60 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | THROUGH2 | LATE_90 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | THROUGH2 | LATE_120 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | THROUGH2 | LATE_150 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | THROUGH2 | ADAPTIVE | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | NEAR1 | OFF | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | NEAR1 | LATE_60 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | NEAR1 | LATE_90 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | NEAR1 | LATE_120 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | NEAR1 | LATE_150 | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | NEAR1 | ADAPTIVE | 0 | 0.4350 / -0.3150 | -0.3150 | 0 (None) | DOWN: -0.3150 | 0.75 / 0 | - |
| 1625z | 26 (6.12-142.3) | PARTIAL | OFF | 0 | 0.2800 / -0.2200 | -0.2200 | 0 (None) | DOWN: -0.2200 | 0.50 / 0 | - |
| 1625z | 26 (6.12-142.3) | PARTIAL | LATE_60 | 0 | 0.2800 / -0.2200 | -0.2200 | 0 (None) | DOWN: -0.2200 | 0.50 / 0 | - |
| 1625z | 26 (6.12-142.3) | PARTIAL | LATE_90 | 0 | 0.2800 / -0.2200 | -0.2200 | 0 (None) | DOWN: -0.2200 | 0.50 / 0 | - |
| 1625z | 26 (6.12-142.3) | PARTIAL | LATE_120 | 0 | 0.2800 / -0.2200 | -0.2200 | 0 (None) | DOWN: -0.2200 | 0.50 / 0 | - |
| 1625z | 26 (6.12-142.3) | PARTIAL | LATE_150 | 0 | 0.2800 / -0.2200 | -0.2200 | 0 (None) | DOWN: -0.2200 | 0.50 / 0 | - |
| 1625z | 26 (6.12-142.3) | PARTIAL | ADAPTIVE | 0 | 0.2800 / -0.2200 | -0.2200 | 0 (None) | DOWN: -0.2200 | 0.50 / 0 | - |


</details>

Skipped (fewer than 10 two-sided books, or first book after t=30 s): 1415z (books=1 first_t=4.12), 1430z (books=2 first_t=4.27)

**P(complete | >= 1 leg filled), c99 + c102 paths:**

own live maker fills: 9; seen on the recorded books by TOUCH 3, THROUGH2 3, NEAR1 8
windows used: 2 (1405z, 1425z)
| fill model | remaining s | events (>= 1 leg filled) | completed | P(complete) | 90% Wilson | windows with events |
|---|---|---|---|---|---|---|
| TOUCH | >= 0 | 5 | 2 | 0.40 | [0.14, 0.73] | 1 |
| TOUCH | >= 60 | 8 | 5 | 0.62 | [0.35, 0.84] | 2 |
| TOUCH | >= 90 | 12 | 5 | 0.42 | [0.22, 0.64] | 2 |
| TOUCH | >= 120 | 12 | 8 | 0.67 | [0.43, 0.84] | 2 |
| TOUCH | >= 150 | 58 | 54 | 0.93 | [0.85, 0.97] | 2 |
| THROUGH2 | >= 0 | 5 | 2 | 0.40 | [0.14, 0.73] | 1 |
| THROUGH2 | >= 60 | 7 | 5 | 0.71 | [0.41, 0.90] | 2 |
| THROUGH2 | >= 90 | 12 | 4 | 0.33 | [0.16, 0.57] | 2 |
| THROUGH2 | >= 120 | 12 | 8 | 0.67 | [0.43, 0.84] | 2 |
| THROUGH2 | >= 150 | 58 | 53 | 0.91 | [0.83, 0.96] | 2 |
| NEAR1 | >= 0 | 5 | 2 | 0.40 | [0.14, 0.73] | 1 |
| NEAR1 | >= 60 | 12 | 6 | 0.50 | [0.29, 0.71] | 2 |
| NEAR1 | >= 90 | 12 | 5 | 0.42 | [0.22, 0.64] | 2 |
| NEAR1 | >= 120 | 12 | 8 | 0.67 | [0.43, 0.84] | 2 |
| NEAR1 | >= 150 | 58 | 54 | 0.93 | [0.85, 0.97] | 2 |
<!-- C102_END -->

## 8. Recommended next-campaign setting (SIMULATED basis; owner decision)

**Recommendation:** if the guard is enabled for the next campaign, use
`L5_BTC5M_CYCLE_PROFIT_GUARD=ON`, `_MODE=LATE`, `_LATE_S=150`. Leave `_RETAIN` and `_PCOMPLETE` unset (in LATE mode, RETAIN only
sets the reported SINGLE_LEG floor).

Keep SINGLE_LEG, BOTH and ADAPTIVE off for live:

- **SINGLE_LEG and BOTH** end accumulation after the first lock (§3).
- **ADAPTIVE** behaves close to that too, because its break-even P is about 0.9. Its table also rests on two
  windows.

Enabling anything needs the owner's approval for an exact SHA. Nothing here is that approval.

**Why 150 rather than 90 or 120.**

- Harness (§3, §6): LATE_150 is the only cutoff that catches (a), (e), (e1) and (e2) without relying on a re-price.
  It costs nothing in (f) and (h).
- LATE_90 misses (e), (e1) and (e2). LATE_120 catches (e) only through the re-price, and misses (e1) and (e2).
- Recorded paths (§7.3, §7.5): LATE 60/90/120 changed no replayed window under any fill model. Nothing in the
  recorded data argues for those values over 150.

**What it may cost.** On recorded paths LATE_150 changes one window (c99 1425z), and the sign depends on the fill
model:

- under PARTIAL, +0.25 (it avoids a one-legged end);
- under NEAR1, −0.02 (it gives up two completed cycles);
- under TOUCH and THROUGH2, 0.

**Uncertainty: large.**

- **Sample.** Only two to three complete recorded windows have post-lock activity.
- **Fill model.** Fill-model parity with live is not established. The default TOUCH model sees only 3 of the 9 live
  maker fills in the exports on the sampled books. The replay of c99 1425z ends +0.055, against live −0.07.
- **What a cutoff cannot fix.** The one-legged losses on recorded paths come mostly from cycles started early
  (1400z at about 30 s, and the 1405z opening), which no time cutoff touches.
- **Expected size of the effect.** Expect the cutoff's effect on settled P&L to be small and of uncertain sign. Its
  value is protecting the floor in the specific case "lock, then a late new pair".

**Measurement priority.** To judge the guard, the next campaign's exports should include every
`L5_BTC5M_STEP` through t ≈ 300 s for every window. Rerun `extract_paths.py`, the replay and `pcomplete.py` on them.
Then compare each live window's locked-then-one-legged events against what the guard's `would_refuse` flags
reported. When the guard is ON, the flags of every test (SINGLE_LEG, LATE and, under ADAPTIVE, the adaptive test)
are logged under `maker_hybrid.cycle_profit_guard`, whichever test MODE uses to refuse.

## 9. Tests run (this commit)

Run with a private `--basetemp`. All pass:

| file | tests | result |
|---|---|---|
| `tests/test_l5_btc5m_cycle_profit_guard_completion_safety.py` | 214 | pass |
| `tests/test_l5_btc5m_cycle_profit_guard_parity.py` (OFF vs c557ccb5), `_e2e.py`, unit tests, `_adaptive.py`, `tests/test_l5_btc5m_dockerfile_import_closure.py`, `tests/test_l5_btc5m_image_deps.py` | 163 | pass |
| `tests/test_l5_btc5m_cycle_guard_replay.py` (c99 paths × 6 arms × 4 fill models) | 96 | pass |

The completion-safety module covers 110 trajectories (10 scenarios × 11 settings) and 5,940 steps. 3,693 of those
steps hold unmatched inventory, and each was re-evaluated under 5 settings: OFF, the trajectory's own, SINGLE_LEG
RETAIN 1, LATE 300 and ADAPTIVE P = 0. Every unmatched step emitted exactly the guard-OFF wanted set.

Unmatched steps per scenario on the OFF trajectory:

| (a) | (b) | (c) | (d) | (e) | (e1) | (e2) | (f) | (g) | (h) |
|---|---|---|---|---|---|---|---|---|---|
| 24 | 15 | 41 | 53 | 49 | 52 | 51 | 28 | 53 | 42 |

## 10. Authority

Nothing was deployed, armed or sent to a venue. The switch is default OFF. Turning it on in any live lane needs the
owner's explicit approval for an exact SHA.
