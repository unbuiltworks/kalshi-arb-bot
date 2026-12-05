# BTC15m confirmation: pass condition fixed before the replay (5 Dec 2026, ~21:05Z)

Written after the tape and the settlement table were assembled, and **before** any BTC15m controller replay or
fill simulation was run. No BTC15m replay figure had been computed when this was written.

## What is tested

The crypto study (`reports/pmus_crypto_opportunities_20261205.md` §6.3) pre-registered:
- BTC15m settled net per $ of capital ≥ BTC5m settled net per $ **+ 1 point** (1 percentage point);
- BTC15m residual loss per $ **smaller** than BTC5m's;
- both on settled outcomes.

## Data

- **BTC15m:** every complete window on the `pmus-ws-evidence-recorder` tape from 2026-12-04 14:00Z to 2026-12-05
  20:30Z (122 windows): PMUS_LADDER_ROWS (4 rungs, ~100 ms) + PMUS_TRADE_ROWS (signed). Settlement: the venue
  resolution recorded by `l5-btc15m-straddle-shadow` (`won`), cross-checked against the ladder's final mid (122/122
  agree).
- **BTC5m reference:** the current-build live windows (97 with fills), the same configuration read from the existing
  live-fill evaluation (`reports/evidence/economic_blocker_20261205/validation_baseline.txt`,
  `late_cutoff_increment_over_guard.txt`). These are settled values of actual venue fills, kept or dropped.

| Config | BTC5m settled / window | capital / window | **net per $** | **residual per $** |
|---|---|---|---|---|
| (a) current guard set: last-fill guard tol 0 + lock-and-grow (G) | +$0.0004 | $0.1262 | **+0.29%** | **−2.69%** |
| (b) (a) + extend cutoff (180 s on 5m) | +$0.0010 | $0.1212 | **+0.83%** | **−2.02%** |
| (c) lock-and-grow only (L) | −$0.0011 | $0.1621 | **−0.68%** | **−3.64%** |

## Replay (fixed now)

- Controller: `decide()` of `src/l5_btc5m_controller.py` at `8f2cbe6f6` (branch `l5-btc5m-no-avg-down`), unchanged.
- Parameters: the live BTC5m set (as recorded in `L5_BTC5M_EFFECTIVE_CONFIG` and the arm sets), resolved through the
  executor's own `effective_params()`; **only window-position parameters are multiplied by 3** (window 300→900 s,
  no-new-entry 270→810, leg max age 240→720, extend cutoff 180→540, recovery stop 270→810, recovery maker wait
  30→90). Dollar caps, clip, pair caps and fees unchanged. Step every 5.5 s, as live.
- Fill model, both reported:
  - **BACK** (pessimistic): our order joins the back of the displayed queue at its price; it fills only from signed
    trade prints at our price after the queue ahead is consumed (queue ahead never exceeds the displayed level), or
    when the book trades strictly through our price.
  - **FRONT** (optimistic): queue ahead is zero; the first print at our price fills us.
- Settled $ = payoff − cost − taker fees. Capital = cost of all fills. Matched/residual = FIFO, as the BTC5m tools.

## Pass rule

**PASS** only if, in configuration **(a)** under **both** BACK and FRONT:
1. BTC15m net per $ ≥ BTC5m (a) net per $ + 1.00 point, i.e. ≥ **+1.29%**; and
2. BTC15m residual per $ is smaller in magnitude than BTC5m's, i.e. **> −2.69%**.

Anything else is **FAIL**. (b) and (c) are reported against their own BTC5m rows as supporting evidence and cannot
turn a FAIL into a PASS. A window-clustered bootstrap CI is reported beside each figure but is not part of the rule
(the crypto study's rule is on point estimates).

Also reported, not decisive: the same harness on the BTC5m step-log books (same fill model family, top-of-book only),
the simple-replay completion and capacity claims recomputed under BACK/FRONT, and the straddle shadow's own record.

Replay figures are not realized P&L.
