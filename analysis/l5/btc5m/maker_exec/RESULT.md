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
