# BTC5m release candidate B: adaptive completion repricing

Status: **offline candidate. Not deployed, not armed, not approved.** Railway was not touched.

- Branch: `dev/l5-btc5m-adaptive-completion`
- Base: owner-approved safety release `077cf208efa4cc349724a91c5f58ee2877bcc4f1`
- Final SHA: the commit that adds this file (`git log -1 -- analysis/l5/btc5m/econ2/adaptive_completion`). Approval would apply to that exact SHA only.
- Kept separate from `dev/l5-btc5m-hard-expiry`. The only shared file is `src/l5_btc5m_execution.py`, where this branch adds a function and three small report/param insertions.

## What changed

| File | Change |
|---|---|
| `src/l5_btc5m_adaptive_completion.py` | new module: the HOLD vs REPRICE decision and its trace |
| `src/l5_btc5m_controller.py` | 4 Params fields (`adaptive_completion=False`, `ac_loss_budget_usd=0.05`, `ac_min_dwell_s=20`, `ac_ev_margin_usd=0.002`). `decide()` calls the module after the hybrid layer, and only when the flag is True. |
| `src/l5_btc5m_execution.py` | `adaptive_completion_arm(market)` (env `L5_BTC5M_ADAPTIVE_COMPLETION` = unset/OFF, ON or ALTERNATE; budget/dwell/margin envs). The STEP report gets `adaptive_completion_arm` and `adaptive_completion`. Reason `ADAPTIVE_COMPLETION` is attributed to STRADDLE. |
| `deploy/l5_btc5m_live/Dockerfile` | COPY of the new module |
| `scripts/l5_btc5m_arming_package.py` | `--adaptive-completion {ALTERNATE,ON}` and a required `--ac-budget-usd` (validated to be at most the 0.50 window ceiling) |
| `tests/test_l5_btc5m_adaptive_completion.py` (+ fixture) | 12 tests |

**Arm A (flag unset):** `decide()` returns the core decision object unchanged, and Params are not modified. The tests check this as byte-identical JSON on 34 recorded live steps.

**Arm B, run every step while inventory is unbalanced:**
- **HOLD.** Score the current inventory's EV under the controller's p_up, both payoffs, and the existing resting completion weighted by its fill probability.
- **REPRICE.** Consider one post-only BUY of the light side, for exactly the unmatched quantity, at JOIN (the side's best bid) or PASSIVE (one tick below). It never crosses.
- **Fill probability.** Base 0.60 for JOIN and 0.35 for PASSIVE, halved for each further tick below. This is multiplied by a queue factor from the recorded touch depth, 50/(50+depth), and by a time factor, time_left/120.
- **Adverse selection.** A fill is valued after fill-conditioned adverse selection: 2.5c at JOIN, 2.0c at PASSIVE. This follows the live measurement that 62–66% of completions saw a move of 2 ticks or more against them within 10 s.
- **Holding stays allowed.** If the held side is favoured, holding wins and the asymmetric position is kept. Pairing is never forced.
- **Conditions to reprice.** All of these must hold:
  - EV(reprice) > EV(hold) + 0.002.
  - If the order fills, the whole-inventory floor is at least −budget.
  - Worst case stays within the existing window loss cap (0.50) and within the campaign loss room the executor passes. The budget uses that same room; it is not added on top of it.
  - Exposure stays within `max_exposure_usd`.
- **Churn guards.**
  - The core leg must have rested at least 20 s before it is replaced.
  - Our own order keeps its queue place unless the target moves 2 ticks or more after 20 s.
  - Replacement cancels first and places on a later step, once no other light-side order is working (including cancel-pending ones).
  - While our order works, the core's duplicate light-side PLACEs are stripped.
  - Our order is cancelled if its quantity exceeds the unmatched quantity, if inventory is balanced, or if it is no longer worth more than holding.
- **Restart safety.** The module keeps no state of its own. Everything is derived from inventory, resting orders, the book and p_up each step.
- **Unchanged.** Maker-only, taker disabled, and no limit changed. The executor's existing caps, watchdog, consecutive-loss stop, reconciliation and exact-order cancel are untouched.
- **Failure handling.**
  - Exceptions fall back to the arm A decision, with an `AC_ERROR` trace.
  - An unreadable config makes the window arm A.

## Tests (Python 3.13, one suite at a time; `--basetemp` under scratchpad)

| Suite | 077cf208 | candidate B |
|---|---|---|
| test_l5_btc5m_execution | 187 passed | 187 passed |
| test_l5_btc5m_exec_hygiene | 19 passed | 19 passed |
| test_l5_btc5m_runner | 80 passed | 80 passed |
| test_l5_btc5m_runner_scenarios | 80 passed | 80 passed |
| test_l5_persistent_arm | 38 passed | 38 passed |
| test_l5_persistent_mode | 68 passed | 68 passed |
| test_l5_persistent_latch_reset | 100 passed | 100 passed |
| test_l5_persistent_rollover | 24 passed | 24 passed |
| test_l5_btc5m_consecutive_loss_stop | 17 passed | 17 passed |
| test_l5_btc5m_larger_package | 21 passed | 21 passed |
| test_l5_btc5m_dynamic_accum | 42 passed | 42 passed |
| test_l5_btc5m_controller | 93 passed | 93 passed |
| test_l5_btc5m_accumulation | 64 passed, 1 failed | 64 passed, 1 failed (same pre-existing generator test) |
| test_l5_btc5m_dockerfile_import_closure | 1 passed | 1 passed |
| test_l5_btc5m_adaptive_completion | n/a | 12 passed |

No new failures. A Python 3.11 import smoke test passes (`src.l5_btc5m_adaptive_completion`, `controller`, `execution`, `runner`, `l5_5m_fleet`).

## Offline evaluation (MODELED, not realized)

`offline_eval.py` produces `offline_eval_results.md`:
- **A** is the recorded fills.
- **B** is the same fills plus the module's simulated completion. That completion counts as filled only if a later recorded light-side ask is at or below its price.
- A B fill replaces the same quantity of later actual light-side fills.

| Corpus | A | B | B−A | Windows changed |
|---|---|---|---|---|
| Live 2026-12-10 23:25Z–00:44Z (own-index outcome, UNVERIFIED) | +0.0060 | −0.0031 | −0.0091 | 1 (0010z: completed at 0.51, lost 0.0091) |
| Friday 2026-12-04 (venue-settled winners) | +0.0312 | +0.0625 | +0.0313 | 3 (1520z +0.0093, 1620z +0.0252, 1650z −0.0032) |

- **Windows where the unmatched side won** (Friday 1605z, 1640z, 1650z, 1655z):
  - B left 1605z, 1640z and 1655z alone; holding won.
  - It completed 1650z late at 0.40 and gave up 0.0032 of the win.
  - Live 2335z (the motivating case): p_up was about 0.40 and the held DOWN side was favoured, so B held. The 0.40 bid was never re-priced to 0.46+, which matches the guidance.
- **Caveats:**
  - Only 4 windows changed in total, and the sign differs between the two corpora.
  - The snapshots are 5 s apart.
  - Queue and fill probabilities are pre-registered constants, not fitted.
  - Replay has **not** shown parity with live, so none of this is evidence for promotion. It only shows that B behaves as designed and that its exposure is bounded and small.

## Live approval package (placeholder; no real times)

`package_PLACEHOLDER.json` (from `args.txt`) passes the generator's own validation (`ok: true`). It uses T0 = 2099-01-01T00:00Z, campaign id `btc5m-acab-PLACEHOLDER` and `--day-realized-usd 0.00`; the owner must regenerate it with real values.

**Design:** one 24-window campaign with `L5_BTC5M_ADAPTIVE_COMPLETION=ALTERNATE`.
- The arm is a pure function of the slug's 5-minute index, the same as `open_offset_arm`: odd windows are B, even windows are A.
- It is deterministic and survives restarts. An unparseable slug gives arm A.
- Each STEP carries `adaptive_completion_arm` (and, in B, the `adaptive_completion` trace: payoffs, EVs, candidates, chosen action).

**Limits are UNCHANGED:**
- campaign loss 2.00, window loss 0.50, exposure 2.00, unmatched 0.40, daily 5.00
- maker-only, `L5_BTC5M_TAKER_COMPLETION=NO`
- consecutive-loss stop 3 × 0.15
- 40 orders/window, 960 submissions/replaces

**New variables only:**
- `L5_BTC5M_ADAPTIVE_COMPLETION=ALTERNATE`
- `L5_BTC5M_AC_LOSS_BUDGET_USD=0.05` (proposed; the owner sets the value; it must be ≤ 0.50 and sits inside the window and campaign room)
- optional, defaults shown: `L5_BTC5M_AC_MIN_DWELL_S=20`, `L5_BTC5M_AC_EV_MARGIN_USD=0.002`

**Measurement, per arm, settled basis only:**
- settled net P&L split into matched and residual
- worst-case floor reached
- the completion orders: count, fill rate, post-fill 10 s adverse move, and the completion loss locked
- unmatched exposure at window end
- maker/taker mix (it must be 100% maker)
- cancels and refusals

Report the per-window table A vs B, including the windows where the residual side won. With about 12 windows per arm this is a behavioural and safety check, not a significance test. No promotion without repeated settled evidence.

## Residual risks

- Fill-probability and adverse constants are not fitted. The EV gate may reprice too rarely or too often.
- Cancel-first replacement costs at least one step (about 5 s) without a working completion on that side.
- After a restart, if the stored order reason is lost, our order looks like a core order. It can then be cancelled and re-placed once (churn, not risk).
- While our order works, the core's light-side PLACE is suppressed, so a core REPLENISH on that side waits.
- `src/l5_btc5m_execution.py` also changes on `dev/l5-btc5m-hard-expiry`. A merge must be re-tested.
- The pre-existing accumulation generator test failure remains.
