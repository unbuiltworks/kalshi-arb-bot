# BTC5m hybrid execution: live A/B package (A vs C ladder)

**STATUS: NOT APPROVED.** Nothing here arms, deploys, or authorizes taker
activity. Live use needs the owner's explicit approval, in their own words,
for an exact commit SHA (CLAUDE.md, Authority).

**Evidence verdict: the evidence does NOT support live.** The package is
written because the owner asked for it (#251 19:46Z). It is not a recommendation.

## 1. Evidence (all MODELED; nothing realized)

Source: `analysis/l5/btc5m/fill_lifecycle/HYBRID_HELDOUT_RESULT.txt` and
`HYBRID_HELDOUT.json`. These hold 547 held-out windows, conservative
trade-through fills and assumed taker depth (the tapes carry no size).

| arm | contracts | net $ | net/ct | taker legs | vs BASELINE CI95 |
|---|---|---|---|---|---|
| BASELINE | 1681.73 | -87.55 | -0.0521 | 0 | — |
| A | 1556.50 | -82.00 | -0.0527 | 0 | [+3.29, +8.04] |
| B (LOCK / EV) | = A | = A | = A | 0 | = A |
| C ladder | 808.66 | -40.69 | -0.0503 | 204 | [+39.07, +55.05] |
| C without taker | 755.96 | -40.65 | -0.0538 | 0 | [+38.63, +55.33] |

- Every arm loses on every contract.
- The arms differ from the baseline mainly by trading fewer contracts, not by trading better ones.
- The ladder's taker rung is worth about zero: the C vs C-without-taker CI95 is [-3.63, +3.86].
- Offline replay has not shown parity with live execution: the Friday parity failure is still open. So these numbers cannot count as promotion evidence.

### What would change the verdict

1. A held-out replay that reaches parity with a live campaign. Its
   tapes must carry size (lane `yes_bid_shares`/`yes_ask_shares`) and
   it must use a fill model that reproduces live fill counts.
2. In that replay, an arm with **positive** net per contract. Its CI must
   exclude zero against both a volume-matched random control and the baseline.
3. For the taker rung: settled, positive locked margin that the ladder's own
   maker alternative does not already capture.

## 2. Design, if it were approved

- Two arms:
  - **A**: competitive post-only maker. Each order chooses passive, join
    or improve by marginal economics.
  - **C**: the execution ladder. It escalates passive → competitive
    post-only → selective taker completion of filled, unmatched inventory
    only. It is reassessed every step and has no timers.
- **Alternating equal windows.** Odd 5-minute window index runs C and even runs A, using the
  same slug-parity rule as `lock_grow_arm`.
  **Not implemented:** `L5_BTC5M_HYBRID_EXEC` is process-wide today. To
  alternate inside one process needs a small, separately reviewed change, an
  `ALTERNATE` spelling that maps the window index to A or C. Without it, the only way to
  alternate is to change the env between windows, which counts as a
  deployment each time and is **not** proposed.
- **Identical risk budgets:**
  - total campaign loss budget **≤ $0.2421** (the current room), split
    equally: **$0.1210 per arm**;
  - every existing per-window loss room, cap, clip, the 2-live-order limit,
    one market at a time, the watchdog registry, durable reconciliation, exact-order
    cancel and the campaign loss halt: all unchanged.
  - The campaign halts when **either** arm reaches its half or the total
    reaches $0.2421.
- **No automatic relaunch** after a crash or completion.

## 3. Exact environment (unchanged defaults are listed for clarity)

Common to both arms:

```
L5_BTC5M_DYNAMIC_SIZING=OFF          # isolate the execution change
L5_BTC5M_MAKER_ADAPT=OFF
L5_BTC5M_STRADDLE_RECOVERY_MODE=OFF
L5_BTC5M_RECOVERY_TAKER=             # unset (recovery cross stays off)
```

Arm A windows:

```
L5_BTC5M_HYBRID_EXEC=A
L5_BTC5M_TAKER_COMPLETION=NO
envelope scope taker_allowed=false
```

Arm C windows:

```
L5_BTC5M_HYBRID_EXEC=C
L5_BTC5M_HYBRID_TAKER_POLICY=LOCK
```

Arm C also needs these **explicit taker permissions**. All three existing switches are
needed; the layer fails closed to maker-only without them.

1. Behaviour-probe verdict `ok` with `completion=PAYOFF_AWARE_BOUNDED`.
2. Standing envelope in force with `scope.taker_allowed=true`.
3. The following settings:

   ```
   L5_BTC5M_TAKER_COMPLETION=YES
   L5_BTC5M_TAKER_COMPLETION_MAX_USD=0.05   # per completion; code ceiling 1.00
   L5_BTC5M_TAKER_MIN_MARGIN=0.02           # floor 0.01 (q1 MIN_EDGE)
   L5_BTC5M_TAKER_SLIPPAGE_TICKS=1
   L5_BTC5M_TAKER_FEE_COEF_FLOOR=0.11       # observed all-in fee coefficient
   ```

The executor still re-checks every crossing order in two places:

- `completion_taker_fault`: held quantity, dearest-lot basis, working
  quantity on the completing side, depth at the 0.25 haircut, book age
  ≤ 3 s, and the 1c floor;
- `may_submit`.

A recovery cross (`STRADDLE_RECOVERY`) is **not** part of this package.

## 4. Acceptance metrics (per arm, settlement-accounted)

- Settled trading P&L, split into matched (completed) and residual.
- Taker fees, counted once. Confirmed rewards and rebates reported separately, and only once credited.
- Net per contract and net per $ of capital, with a window-bootstrap CI for C − A.
- Fills, contracts, placement rung mix (passive/join/improve), maker vs taker mix.
- Queue resets (reprices) and queue age lost, cancel/fill races, partial fills.
- Taker legs: count, quantity, locked margin, and the maker alternative the ladder rejected.
- Worst-case settlement floor per window, held.
- Pass for C over A: net per contract better with a CI excluding zero, no cap
  breach, no over-completion (taker qty ≤ unmatched filled qty in every window).
  With about 24 windows per arm this is **underpowered**. Treat it as an execution-quality check,
  not as proof of profit.

## 5. Code

- `src/l5_btc5m_hybrid_exec.py`: the layer. It is wired in
  `src/l5_btc5m_controller.py::decide` and is byte-identical when OFF.
- `tests/test_l5_btc5m_hybrid_exec.py`.
- `analysis/l5/btc5m/fill_lifecycle/hybrid_heldout.py`: the replay.
