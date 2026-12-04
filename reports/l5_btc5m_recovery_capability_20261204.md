# BTC5m opt-in whole-position recovery: capability (development branch, NOT active)

**Status:** development only. It is **default OFF**, nothing is deployed or armed, and the live 0.96 pair rule is unchanged.

**Hypothesis:** frozen separately, at main-branch commit `270240fca`, in `reports/l5_btc5m_recovery_preregistration_20261204.md`. This capability implements the same trigger and sizing with the protections the live system needs. Its existence is not evidence for the hypothesis.

## What it does

### Switches

There are three switches. All are default OFF, and each needs an exact spelling; anything else is OFF.

| Env | Effect |
|---|---|
| `L5_BTC5M_STRADDLE_RECOVERY_MODE=MAKER` | At most one maker recovery order per window. |
| `L5_BTC5M_STRADDLE_RECOVERY_MODE=MAKER_THEN_TAKER` | Adds at most one crossing recovery after the maker wait. It is granted only together with `L5_BTC5M_RECOVERY_TAKER=YES`; without that it is reduced to MAKER. |
| `L5_BTC5M_RECOVERY_TAKER=YES` | The executor's own gate for a recovery cross. The envelope's `taker_allowed` is still required separately. |
| `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT=YES` | Lets a recovery price above the live pair cap (0.96 − held average). **Unset, the 0.96 rule binds recovery exactly as it binds everything else.** |

Activating any of these is a separate authorization. In particular, the pair-cap exemption *is* a relaxation of the live 0.96 restriction for recovery orders, and is named as such.

### Trigger (frozen)

All of the following must hold:
- t < 270 s;
- inventory is held;
- the whole-position mark at mid is ≤ −0.01, where mark = mid·payoff_up + (1−mid)·payoff_down, with fees in cost.

### Side

The side whose settlement outcome is lower. That is always the light side, so recovery never buys the side already held and never averages down.

It is not "the favourite": an over-paid heavy favourite makes the underdog the lower outcome, and the underdog is then bought (see `test_plan_hedges_the_lower_outcome_even_when_it_is_the_underdog`).

### Quantity (dynamic)

The quantity is the 0.01-grid buy that **maximises the worst settlement outcome**. The worst case is taken over every fill state of every other order that can still fill:
- resting orders;
- cancel-pending orders;
- UNCERTAIN orders;
- this step's other places.

The recovery itself is assumed filled. Outcomes are linear in every fill fraction, so the vertices are sufficient, and partial fills are covered.

The quantity must **strictly** raise that worst case, and it is bounded by each of:
- the per-window recovery budget of $0.10, less what earlier recovery orders filled (maker and taker share one budget);
- the unmatched deficit, net of everything working on that side, so recovery never goes past flat and never double-counts a resting hedge;
- the paced side cap, the exposure cap, and the unmatched and window-loss ceilings, re-checked at the chosen size;
- for a cross, 0.75 × displayed depth.

Every bound is recorded in the step's `recovery_eval.bounds`, and the binding one names the refusal (`NO_ROOM:<bound>`).

Within those bounds the max-min quantity can reach the deficit, which makes the position flat. That happens only when flat really is the best guaranteed outcome, at an executable price, after a frozen deterioration trigger. It is never forced on a timer and never repeated.

### Execution and economics

| Kind | When | Classification |
|---|---|---|
| Maker at the side's own bid, fee 0 | First. Kept while it still raises the worst case, withdrawn after 30 s (frozen) or at the horizon. | `EV_ACCRETIVE`: d_ev_mid ≥ 0 is required. |
| Taker at the offer, fee `max(0.11, taker_fee_coef)·p(1−p)` | Only in MAKER_THEN_TAKER, only after the maker's wait, only with budget left, only while the trigger still holds, and once per window. | `LOSS_REDUCTION` whenever d_ev_mid < 0. It is refused when the expected cost at mid exceeds 10% of the worst-case improvement it buys (`TAKER_COST_RATIO`). |

Each decision records `d_ev_mid` (expected profitability) separately from `d_worst` (worst-case loss reduction).

The 10% ratio was chosen a priori and not fitted. It is what stops paying spread plus fee for an expensive favourite: in a run into a 0.77 favourite it refuses, while at 0.64 it admits.

### One episode, outstanding orders

**One episode per window:** at most one maker and one taker recovery order. The executor derives the history from its own ledger (`recovery_history`). An unreadable history means no recovery.

**Outstanding orders:**
- While any cancel is in flight, recovery waits and suppresses this step's other buys on its side. The executor sends no PLACE until the cancel clears anyway.
- Two recovery orders resting at once are both withdrawn.
- A cheaper core leg resting on the recovery side is withdrawn **only if a valid recovery order then follows**. Otherwise it stays and is counted, so a recovery that cannot proceed never disturbs the core.
- While a recovery order is working, the core's own places on that side are dropped. The two never stack.
- A pair completion in flight stands recovery down: it is the cheaper hedge.

### The rest of the controller

- When recovery takes no action, the step is identical to OFF. This is asserted at every step of an end-to-end run (`test_no_action_steps_are_identical_to_off_and_legs_resume`).
- The straddle keeps quoting and accumulating under its own rules before, between and after the episode.
- Recovery relaxes no cap.
- A failure inside the recovery computation adds nothing and removes nothing (`RECOVERY_ERROR`, fail closed).

## Verification

**OFF is byte-identical.** The same 24 randomized production-profile windows were run on base `e085b4347` and on this branch with every recovery variable unset. They cover random walks, full and partial fills, 526 orders sent, and trajectory dip both off and on. Every step report and every venue send is identical (`diff -rq`: no difference).

**New tests:** `tests/test_l5_btc5m_recovery_optin.py`, 33 tests, all passing.

| Requirement | Tests |
|---|---|
| Runaway losses | One bounded maker on the light side at its own bid; withdrawn at the wait; never repeated; a filled recovery raises the worst outcome; with the 0.96 rule binding, nothing is sent and the run equals OFF. |
| Temporary reversals | After a reversal there is no taker and no second maker. |
| Recovering winners | Never triggered; venue sends equal OFF. |
| Partial fills | Half-filled maker → one cross for the remainder, within the remaining budget, `LOSS_REDUCTION`, through every executor and envelope gate. Its remainder is withdrawn and nothing more is sent. An expensive favourite is not chased. |
| Pending cancellations | Another order's cancel in flight → wait and block the side. Our own cancel in flight → never replaced early. An UNCERTAIN light order is counted, never doubled. A cheaper core leg is superseded only when recovery follows. Heavy-side orders count in every fill state. |
| Repeated recovery attempts | Maker-only episode done; taker done; maker wait; unreadable history; two resting recovery orders withdrawn. |
| Caps | Budget, side cap, exposure cap, depth and the cost ratio each bind and are named. Window-loss and side caps are re-checked after every end-to-end step. |
| Crossing gates | The controller suppresses a recovery cross outside MAKER_THEN_TAKER. The executor refuses one without `L5_BTC5M_RECOVERY_TAKER=YES`. `recovery_taker_fault` checks reason, stale book, depth, notional (clamped to $0.10), deficit net of working orders, and worst-case improvement. |

**Full suite:** 24417 passed against 24384 on base `e085b4347`. The 33 extra passes are exactly the new file, and both trees fail the same 41 pre-existing test IDs (27 failed and 14 errors).

## What this does not show

- **No profit evidence.** The capability is plumbing for a hypothesis that is not yet confirmed (in-sample P = 0.12 for H1 and 0.23 for H2).
- **Pair-cap interaction.** In-sample, the live pair cap blocked 1,008 of 1,122 whole-position-improving buys. So recovery with the exemption unset will rarely act. Recovery with the exemption set relaxes the 0.96 rule for these orders, and that needs its own authorization.
- **No new measurement data.** Measurement continues only through the frozen evaluator on normal campaign STEP/SESSION_REPORT logs, run from a detached worktree of `270240fca`. When the capability is on, each step also logs a `recovery_eval` block. There is no shadow service and no extra venue polling.
