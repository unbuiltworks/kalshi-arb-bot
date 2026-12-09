# BTC5m frozen-controller replay: pre-registration (2026-12-09, OFFLINE, before any TAPE-mode result)

Directive: #251 comment 7537831469; follows `analysis/l5/btc5m_replay_parity/README.md` (87f9c37a), whose L3
failed because the replay controller was not the lane's controller. No orders, deploys, arming, limit or
variable changes. No Railway variable was listed or read. Aggregates only are committed.

## Driver (`frozen_replay.py`)
Runs the release's own code from a `git archive 7c53618e src` tree (decision code identical to c4565cbc):
`l5_btc5m_controller.decide()` (core + Win-Win, `L5_BTC5M_WINWIN_DECIDE=ON`), `Btc5mExecutor.effective_params`,
`open_offset_arm`, behaviour-probe EV waiver + completion taker (`with_ev_waiver`, `with_completion_taker`),
`open_after_reject_block` (30 s), `auth_post_only_guard`, `completion_taker_fault`, and the executor's
CANCEL_PENDING / MAX_LIVE_ORDERS (2) / window-order-cap / exposure-cap / DECISION_STALE_FILL_DURING_CANCEL
place gates. `l5_btc_reference.probability_up` gives p_up. Only the venue and the market inputs are simulated.

Lane configuration: the logged `L5_BTC5M_EFFECTIVE_CONFIG` (16:23Z, 17:42Z), exp40 `fixed_vars.json`, the
20:50Z package (guard 30 s), STEP logs (open offset 1 tick, ALTERNATE). Three values are not attested in any
log: `TRAJECTORY_DIP_USD`, `TRAJECTORY_LOCK_PRESERVE`, `TRAJECTORY_LOCK_MIN_USD`. They were fixed **before
this file** by an INPUT-mode calibration (below): dip 0.02, lock preserve YES, lock min unset. Frozen now.

### Modes
- **INPUT (calibration only, already run):** the lane's own logged step book (bid/ask/top sizes) and logged
  p_up at each logged step. Tests decision code + configuration, not replay. Result (dip 0.02/lock/min unset):
  openings 34/36 (34/34 on the logged windows; the 2 misses are the template windows), P&L diff -$0.051, 32/36 windows within $0.002.
  Alternatives tried: dip 0 (rests-at-cap disabled; 35/36 openings, -$0.015 but completions priced wrong),
  dip 0.02 + lock min 0.01 (accumulates after lock: 302 orders vs 106 live), no lock preserve (484 orders).
- **TAPE (the parity test):** book = recorder tape B ladder top (bid, ask, top sizes) as of step start + 0.398 s;
  p_up = `probability_up` on the venue BRTI 1 s series (gateway asset-prices history, fetched 2026-12-09)
  with the poller's bucket = floor(now - 1.35), strike = venue priceToBeat, none on a window's first step
  (the lane logged STRIKE_NOT_FETCHED_YET on the first step of all 34 logged windows).
- **Step schedule (primary):** the lane's logged step start times, its BOOK_UNUSABLE steps (auth-book
  verification refused, a lane-side state the tape cannot carry) and its logged binding exposure ceiling,
  for the 34 windows with STEP logs. The 2 windows without (1630Z, 1635Z) use the TEMPLATE.
- **TEMPLATE (secondary, fully offline):** median step offsets by step index over the 34 logged windows,
  every book usable, median ceiling.

### Venue model (fixed)
- Step start -> venue create: 0.45 s (median measured over 99 live orders: p10 0.38, p90 0.57, max 6.0).
  Sensitivity: 0.38 and 0.57.
- Post-only REJECT if, at venue create, the tape ladder offer on our side <= our price, OR a venue-time print
  in [create - 0.5 s, create] where a taker bought our side at side-equivalent <= our price. (Calibrated at
  order level on the 106 live orders: 13/17 rejects, 6 false. Disclosed; order level only.)
- FILL: first venue-time (`trade_time`) print after create at side-equivalent <= limit (PRINT_ONLY_TOUCH,
  65/67 at order level in 87f9c37a). Known to the lane at the next step's poll.
- CANCEL effective at decision + 0.45 s; a print before that fills it.
- Taker completion: fills at the venue-time ask if ask <= limit, fee 0.11 p(1-p) per share rounded up to $0.01.

## Parity criteria (PASS/FAIL, fixed now)
Live = the 106 lane orders in exp40 rows (e0f8d6b1), 36 windows, C1630/C1845/C2105 2026-12-08.
- **O (openings):** replay first order vs live first order per window: same side, same price, replay
  decision within 5.6 s (one step) of the live create time. PASS iff >= 30/36.
- **P (window P&L, L3):** settlement arithmetic (venue priceToBeat vs settlement) on simulated fills vs live
  fills. PASS iff |sum replay - sum live| <= $0.010 AND >= 32/36 windows within $0.002.
- Parity = O and P both PASS on the primary (TAPE, logged schedule, 0.45 s). TEMPLATE and latency variants
  are reported, not used for the decision.

## Residual mismatches
Each failing window is attributed by swapping one TAPE input for the lane's logged one: book (tape -> lane
book), p_up (BRTI -> lane p_up), schedule (template -> logged), venue reject/fill outcome of the opening.
Causes reported as: FV input timing, book/account-state reads, step jitter, rejects, fills.

## Comparison (only if parity passes; identical existing limits, no forced pairing)
Frozen baseline; queue-aware maker; selective taker (actual fees, executable depth); genuine same-side
accumulation. Conditional-on-fill value, latency, uncertainty (window-clustered bootstrap) and marginal
portfolio downside. Hypothetical orders behind displayed size may not fill (no venue queue data): report a
TOUCH bound (print at price fills) and a STRICT bound (needs print volume at our price beyond the displayed
size ahead of us at placement). If parity fails: STOP, no ranking.
