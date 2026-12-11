# BTC5m maker execution: placement, repricing, queue, replenishment (2026-12-11)

**Labels.** MODELLED / offline. Nothing deployed, armed or approved. Fills below are STEP-log fills;
window outcome is inferred from the final `p_up` (>0.9 UP, <0.1 DOWN, else unknown). Not settled,
not source-accounted, not realized.

Tapes: fcvab24 (`fcvtape/steps.json`, 24 windows, 210 orders) and the 14:00Z live campaign
(`fcvtape2/steps.json`, deployment 8fd9e3c7, 10-minute `L5_BTC5M_STEP` slices, built by `mx_load.py`).
Full output: `tables.out`. Scripts: `mx_*.py` (read the tapes from the session scratchpad).

## Code change (default OFF): `L5_BTC5M_MAKER_IMPROVE=ON`

`src/l5_btc5m_maker_exec.py`, hooked into the DACC per-side price in `l5_btc5m_dynamic_accum._step`.
It quotes own bid + 1 tick only when the quote would sit at the touch, the own spread is ≥ 2 ticks,
bid+tick < own ask, bid+tick ≤ px_hi, and value(bid+tick) − (bid+tick) − fee ≥ 0. The order stays
post-only. Quantity, caps, Win-Win, the 0.96 target and the one-order rule are unchanged and are
re-applied to the improved price. Unset or empty is byte-identical to the current behaviour. Any
other value fails closed (`DACC_MAKER_IMPROVE_CONFIG_INVALID`). Tests: `tests/test_l5_btc5m_maker_exec.py`.

## Findings

1. **Placement vs fill (conservative, actual fills).** JOIN 32/52 (fcvab24) and 10/16 (14:00Z) filled.
   One tick behind: 49/99 and 15/20. Being at the touch is not clearly better than one tick behind.
2. **IMPROVE is almost never admissible.** JOIN orders with spread ≥ 2 ticks: 15 (fcvab24) and 5 (14:00Z).
   The improved price still cleared EV in only 2 of them, and both had already filled at the join
   price. Delta −$0.0006 (paying the extra tick), and 0 new fills. Expected effect of the flag ≈ 0.
3. **Repricing cadence already runs at step cadence (~5 s).** The DACC path cancels and re-quotes
   (`ACCUM_REQUOTE`) whenever the resting price ≠ current own touch. Of the unfilled orders, 94/97 and
   15/17 saw the touch run away ≥ 1 tick (we were outbid or the side rose). A standalone "stale
   re-quote" counterfactual (cadence 5/10/20 s, EV re-checked, fill credited at 0.6 × proxy because
   the proxy's precision is about 0.6) settles at −0.074/−0.004/−0.019 (fcvab24) and +0.032/+0.035/+0.026
   (14:00Z). Chasing a rising side is about zero net, which matches the −10c/ct touched-drop finding.
   No change implemented.
4. **Queue position.** The STEP depth at our own touch, bucketed, does not separate fill rates
   (`<50` 4/6, `50–200` 4/10, `200–500` 16/21, `≥500` 8/15). The 5 s snapshots cannot resolve queue
   position. No queue model implemented.
5. **Replenishment / frequency.** After a fill the same side is re-quoted after a median of 39 s
   (fcvab24) or 47 s (14:00Z). In between, the steps show a resting order on the other side
   (`ACCUMULATE_EXTEND`, 556/198 steps) or `DACC_NO_CANDIDATE` (487/177). Immediate same-side
   replenishment would need a second outstanding order, which the one-outstanding-order rule forbids.
   Not implemented (it would change a limit). `BOOK_UNUSABLE` (AUTH_BOOK_NOT_READ) blocks
   148/105 steps, all at t ≥ 120 s. That is a separate execution gap and is not addressed here.

## Total modelled net (matched + residual), actual STEP fills

| tape | windows w/ outcome | placed | fills | matched | residual | **total** |
|---|---|---|---|---|---|---|
| fcvab24 | 19 | 158 | 83 | +0.1539 | −0.1335 | **+0.0204** |
| 14:00Z (1400–1435z) | 8 | 49 | 32 | +0.0920 | −0.1152 | **−0.0232** |

No maker-execution variant measured here changes the total by more than noise. **No execution rule
is established by this.**

## Pre-lock acquisition (coordinator midpoint note; `mx_lock.py`)

Time to the first lock (both sides held): 14:00Z median **39 s** (7/8 windows locked; 1435z never
locked, with BOOK_UNUSABLE in 24 steps), fcvab24 median **49 s** (22/23). Before the lock: 2–4
placements. The first fill comes at 19–27 s. Pre-lock execution is not slow. What stays small
pre-lock is size: multiplier 1, NO_LOCKED_PAIR. That is a sizing choice (base clip /
`L5_BTC5M_DYN_OPEN`, already on a6c3a24e), not a maker-execution one, and it needs a limit/arm
decision by the owner. After a fill, re-quoting waits on the one-outstanding-order rule
(median 39–47 s gap, see 5).

## Book-unreadable gap (root cause)

`AUTH_BOOK_NOT_READ` comes with `depth.reason=NO_SNAPSHOT` (148 steps on fcvab24, 105 on 14:00Z).
`l5_pmus_auth_book.snapshot` returns None unless the authenticated book is connected **and
two-sided** (`book_invalid`). Of these steps, 137/148 and 102/105 have p_up < 0.05 or > 0.95, and
`late.yes_bid` is None in all of them. The book is one-sided because the window is decided. This is
a correct fail-closed. Accumulating there would only buy near-0/1 lottery or near-certain
residual. **No fix proposed.** The 11 + 3 mid-p steps are too few to act on.

## Replenish within one outstanding order (`mx_repl.py`)

Rule: right after a fill on side S, if our only resting order is on the other side and S's candidate
edge (value − maker_px, EV ≥ 0) beats the resting side's, cancel it and quote S. The replacement
fill counts at 0.6 × trade-through proxy, and the cancelled order's actual later fill is forgone.

| tape | replaces | repl fills | forgone fills | gain | forgone P&L | **Δ total** |
|---|---|---|---|---|---|---|
| fcvab24 | 11 | 8 | 5 | +0.0296 | −0.0053 | **+0.0349** |
| 14:00Z | 4 | 2 | 3 | −0.0233 | −0.0540 | **+0.0307** |

Base totals (matched + residual): +0.0204 and −0.0232. With the rule: about **+0.055** and **+0.008**.
The whole delta is directional/residual: it cancels completion legs that settled as losers. With
n = 11 and 4 replaces, this is not distinguishable from noise and adds imbalance. **Not implemented.**

## 1425z-like accumulation: which states, and can we reach them more often (`mx_1425.py`, `mx_fall.py`)

After the lock, a cheap side (own bid ≤ 0.20, ≥ 60 s left, candidate EV ≥ 0) shows up in nearly every
window (14:00Z: 7/7 locked windows; fcvab24: 22/22). Orders are placed in only a few of those steps.
Why the controller held back:

| tape | DACC_SIDE_FALLING | DACC_BOUNDARY_PRICE (px < 0.05) | other |
|---|---|---|---|
| fcvab24 | 134 | 88 | 14 |
| 14:00Z | 62 | 38 | 11 |

1425z was a window where the cheap side was **not** falling, so the extends were admitted (arm B, 5x).
Counterfactual for admitting the blocked states (fill at 0.6 × trade-through proxy, settle at
outcome, $0.40 unmatched cap):

| tape | block relaxed | mult | placed | proxy-filled | won | **modelled total** |
|---|---|---|---|---|---|---|
| fcvab24 | SIDE_FALLING | 1 | 41 | 38 | 3 | **−0.651** |
| fcvab24 | SIDE_FALLING | 5 | 18 | 16 | 1 | **−1.566** |
| fcvab24 | BOUNDARY_PRICE | 1 | 24 | 16 | 0 | **−0.481** |
| 14:00Z | SIDE_FALLING | 1 | 22 | 21 | 0 | **−0.630** |
| 14:00Z | SIDE_FALLING | 5 | 7 | 7 | 0 | **−1.049** |
| 14:00Z | BOUNDARY_PRICE | 1 | 9 | 5 | 0 | **−0.150** |

Both blocks are correct. Cheap falling sides fill almost surely and almost never win. The 1425z
pattern cannot be reached more often by relaxing either gate. It depends on a cheap side that is
not falling, which is already admitted, and on arm-B sizing. **No change implemented.**
