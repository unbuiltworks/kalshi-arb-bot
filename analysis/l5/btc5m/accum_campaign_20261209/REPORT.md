# btc5m-accum-20261209-1415z: post-campaign reconciliation

Aggregates only. Sources: lane logs (deployment 1999dc7f, release 27407d98)
and the recorder's PMUS_LADDER_ROWS. Reproduce with `reconcile.py --lane <dumps> --recorder <dumps>`.

**Labels.** Fills are venue-confirmed. **No window is venue-settled yet.**
Every traded window reads `VENUE_SETTLEMENT_NOT_SEEN` as of the 15:36Z pause.
Outcomes come from the recorder's terminal book (`TAPE_TERMINAL_BOOK`).
All net figures are **PROVISIONAL settlement arithmetic**. Venue fees were $0
on every order. Taker figures are **COUNTERFACTUAL**.

## A. Window ledger

| win | arm | outcome | UP qty@avg | DOWN qty@avg | cost | if UP | if DOWN | net (prov.) | sub/fill/cxl (rej) | one-sided |
|---|---|---|---|---|---|---|---|---|---|---|
| 1415z | BASE | DOWN | 0.09@0.53 | 0.09@0.43 | 0.0864 | +0.0036 | +0.0036 | +0.0036 | 2/2/0 (0) | 0 |
| 1420z | ACC | DOWN | 0.56@0.276 | 0.21@0.474 | 0.2540 | +0.306 | -0.044 | -0.0440 | 28/8/20 (13) | 0.35 |
| 1425z | BASE | UP | 0.10@0.48 | 0.10@0.48 | 0.0960 | +0.004 | +0.004 | +0.0040 | 6/2/4 (3) | 0 |
| 1430z | ACC | UP | 0.27@0.717 | 0.61@0.169 | 0.2965 | -0.0265 | +0.3135 | -0.0265 | 11/7/4 (2) | 0.34 |
| 1435z | BASE | UP | 0.09@0.41 | 0.09@0.55 | 0.0864 | +0.0036 | +0.0036 | +0.0036 | 3/2/1 (0) | 0 |
| 1440z | ACC | UP | 0.29@0.588 | 0.48@0.256 | 0.2936 | -0.0036 | +0.1864 | -0.0036 | 17/11/6 (2) | 0.19 |
| 1445z | BASE | UP | 0.07@0.64 | 0.07@0.32 | 0.0672 | +0.0028 | +0.0028 | +0.0028 | 3/2/1 (1) | 0 |
| 1450z | ACC | UP | 0.17@0.494 | 0.44@0.351 | 0.2382 | -0.0682 | +0.2018 | -0.0682 | 15/8/7 (3) | 0.27 |
| 1455z | BASE | DOWN | 0.08@0.36 | 0 | 0.0288 | +0.0512 | -0.0288 | -0.0288 | 2/1/1 (0) | 0.08 |
| 1500z | ACC | DOWN | 0.27@0.347 | 0.27@0.373 | 0.1945 | +0.0755 | +0.0755 | +0.0755 | 14/8/6 (5) | 0 |
| 1505z | BASE | UP | 0.07@0.69 | 0.07@0.27 | 0.0672 | +0.0028 | +0.0028 | +0.0028 | 2/2/0 (0) | 0 |
| 1510z | ACC | DOWN | 0.36@0.170 | 0.08@0.77 | 0.1229 | +0.2371 | -0.0429 | -0.0429 | 15/6/9 (4) | 0.28 |
| 1515z-1535z | | | inactive: MANDATE_WINDOW_BUDGET_SPENT (12/12) | | | | | | | |
| 1540z-1610z | | | inactive: lane paused 15:36Z (no START log) | | | | | | | |

Fills by role. A role is relative to the window's first core fill. "Accum"
means an order placed by `ACCUMULATE_EXTEND`.

| arm / role | fills | qty | avg px | net (prov.) | net/ct |
|---|---|---|---|---|---|
| BASE opening | 6 | 0.50 | 0.413 | -0.1163 | -0.233 |
| BASE completion | 5 | 0.42 | 0.537 | +0.1043 | +0.248 |
| ACC opening | 12 | 0.99 | 0.477 | +0.1981 | +0.200 |
| ACC completion | 10 | 0.77 | 0.529 | -0.0474 | -0.062 |
| ACC accum, opening side | 6 | 0.64 | 0.219 | -0.0604 | -0.094 |
| ACC accum, other side | 20 | 1.61 | 0.236 | -0.2000 | -0.124 |

| key numbers (PROVISIONAL, 0/12 venue-settled) | BASELINE | ACCUMULATION |
|---|---|---|
| windows traded | 6 | 6 |
| net | -$0.0120 | -$0.1097 |
| cost deployed | $0.432 | $1.400 |
| submitted / filled / cancelled | 18 / 11 / 7 | 100 / 48 / 52 |
| venue-rejected | 4 | 29 |
| matched qty / one-sided qty | 0.42 / 0.08 | 1.29 / 1.43 |
| Win-Win windows at close | 5 | 1 |
| accumulation fills | 0 | 26 (2.25 ct, -$0.2604) |

## B. Economics

- **Did the treatment differ from baseline?** Yes, materially. The arm was
  logged correctly in all 12 windows. The accumulation arm placed 70 EXTEND
  orders and filled 26 of them. It ran 3.2x the cost, 5.6x the submissions
  and 18x the one-sided quantity of baseline. This is negative evidence, not
  insufficient exposure. It is still only 6 windows per arm, which proves
  nothing about profitability.
- **Incremental accumulation economics.** The 26 accumulation fills average
  a price of about 0.23, mostly on the underdog side. They net -$0.260
  provisional (-$0.116/ct), negative in 4 of the 5 windows where they filled.
  The arm's core fills net +$0.151.
- **Calibration** (placement-step q against the outcome; 12 windows, so the
  bins are clustered):

  | q bin | n | mean q | hit |
  |---|---|---|---|
  | 0.0-0.2 | 18 | 0.159 | 0.000 |
  | 0.2-0.4 | 36 | 0.300 | 0.056 |
  | 0.4-0.6 | 43 | 0.501 | 0.465 |
  | 0.6-0.8 | 16 | 0.691 | 0.875 |
  | 0.8-1.0 | 5 | 0.873 | 1.000 |

  The model is under-confident at the tails, and the underdog bin is where
  accumulation bought. This is consistent with miscalibration but does not
  establish it.
- **Adverse selection** (quantity-weighted mid markout on our side; + is
  favourable):

  | role | +5s | +30s | +60s |
  |---|---|---|---|
  | opening (18) | +0.017 | +0.083 | +0.109 |
  | completion (15) | -0.009 | -0.016 | -0.032 |
  | accumulation, opening side (6) | +0.003 | +0.152 | +0.173 |

  There was no short-horizon pick-off. The loss is a terminal-outcome loss.
- **Taker counterfactual (COUNTERFACTUAL, after fees).** There were 398
  evaluations and 0 were executable. The 104 with model EV > 0 average
  -$0.065/ct settled. This does not support taker.
- **Blocked opportunities.**
  - Baseline: PAYOFF_NO_QUANTITY 163, BOOK_UNUSABLE 53,
    HEAVY_SIDE_BELOW_COST 52, STRADDLE_RESTING 41, WORST_CASE_DAILY_LOSS 12,
    RESERVATION cap 9.
  - Accumulation: ACCUM_NO_CANDIDATE 97, ACCUM_CORE_BLOCKED:BOOK_UNUSABLE 46,
    ACCUM_P_STALE 26, ACCUM_EXPOSURE_CAP 23, COMPLETION_UNFUNDABLE 60,
    HEAVY_SIDE_BELOW_COST 60, WORST_CASE_DAILY_LOSS 22,
    AUTHORIZATION_ALREADY_USED 19.

## C. Bottleneck verdict

The bottleneck is **accumulation EXTEND adding underdog inventory on a thin
modelled edge** (q - price of about 0.05-0.10), with no uncertainty or
adverse-selection allowance. It produced 1.43 ct of one-sided exposure and
-$0.26 provisional.

The evidence is **insufficient** for an evidence-supported correction, so no
economic default was changed.

On owner instruction (#251 15:47Z), a default-OFF, shrink-only dynamic
sizing layer was built. Counterfactually, on the accumulation fills, it would
have sized 1.08 ct (-$0.121) instead of 2.25 ct (-$0.260). This is
COUNTERFACTUAL: it ignores fill dependence, time, depth, loss room and slots.

## C2. Fair-value correction (held-out test)

Pre-registered in `FV_PREREGISTRATION.md` (commit f4119ea5) before any
held-out data was read. A one-parameter logit extremization was fitted on
this campaign (k = 3.2). On held-out data (BRTI 2026-11-17..20, 1,127
windows) it is **significantly worse**: log loss 0.4635 raw vs 0.5738
corrected, 95% CI of the improvement [-0.142, -0.079].

**Not supported, and not implemented.**

## C3. Improved controller vs actual campaign (COUNTERFACTUAL)

This applies the dynamic score to every actual fill, at its own q and price.
Assumptions:
- completion fills keep their clip;
- the inventory factor, slots and fill dependence are ignored;
- net is provisional settlement arithmetic.

| | BASE actual | BASE dynamic | ACC actual | ACC dynamic |
|---|---|---|---|---|
| fills (kept) | 11 | 9 | 48 | 27 |
| winning fills kept / enlarged / cut | | 4 / 0 / 1 | | 4 / 0 / 11 |
| losing fills avoided / kept / enlarged | | 1 / 4 / 1 | | 12 / 18 / 3 |
| deployed $ (per window) | 0.432 (0.072) | 0.290 (0.048) | 1.400 (0.233) | 0.738 (0.123) |
| net P&L | -0.0120 | +0.0403 | -0.1097 | **-0.2483** |

Held-out (`selection.py`, BRTI and recorder quotes 2026-11-17..20, 1,093
windows, assumed maker fills at the bid, COUNTERFACTUAL):

| rule | trades | net per ct |
|---|---|---|
| lane's accumulation rule | 2,240 | -0.0145 |
| dynamic score | 1,732 | -0.0118 |

- Relative to the lane rule, the dynamic score avoided 317 losing trades
  and also gave up 191 winning ones.
- It enlarged 154 winners and 502 losers.
- 95% CI of the net difference: [-12.2, +29.9] clip-units, i.e. **not
  significant**.

### Why this should improve realized profitability: it does not, on this evidence

The score avoids some underdog EXTEND losers and halves capital
deployed.

On the campaign, though, it **cuts the accumulation arm's winning opening
fills** and keeps the losing completion fills. The accumulation arm's net
gets worse (-0.248 vs -0.110).

On held-out data, both rules lose per contract, and the difference is not
distinguishable from zero.

The sizing layer is mechanically correct and tested: bidirectional, capped
and fail-closed. **There is no evidence that it improves selection or
realized profit.** The loss comes from which inventory is bought, and the
p_up model's edge over the venue price is not shown to be positive out of
sample. A selection rule that would improve profit has not been found, and
none is claimed.

## D. Operational fixes

1. **Recorder gate** (`src/l5_btc5m_recorder_gate.py`).
   - Default OFF. It turns on with `L5_BTC5M_RECORDER_GATE=ON` plus
     `L5_BTC5M_RECORDER_FRESHNESS_URL`.
   - It mirrors exp40 `check_recorder` and refuses `RECORDER_NOT_FRESH` in
     `arm_through_boundary` before the window claim, so no window is spent.
   - It fails closed on an unset URL, a fetch error, a malformed document, a
     missing market or a tape older than 120 s. The horizon can only be
     tightened.
   - Open: wiring a recorder endpoint that serves ladder rows. It is
     unverified.
2. **Window count.**
   - The approval said 24 and was not clamped (series ceiling 48).
     `authorize_arming` takes min(env `L5_LIVE_AUTH_MAX_WINDOWS`, campaign)
     whenever the env is set. A budget of 12 therefore implies a stale env
     value of 12; the variable itself was not read.
   - Fix: `effective_window_budget()` refuses
     `CAMPAIGN_WINDOW_BUDGET_MISMATCH` under `L5_WINDOW_BUDGET_EXACT=ON`.
   - The package now prints both variables.
   - The package validates that approval.max_windows, window_starts, the
     probe markets and the env are all equal to n.
   - New option: `--live-max-windows`.

## F. Next bounded validation proposal (limits unchanged)

- **Windows:** 24 consecutive BTC5m windows. Use exactly 24 `window_starts`,
  `L5_LIVE_AUTH_MAX_WINDOWS=24` and `L5_WINDOW_BUDGET_EXACT=ON`, from a
  validated package.
- **Arms:** BASELINE / ACCUMULATION alternating, maker-only.
- **Limits:** the campaign loss cap is the owner's fresh room (last read
  $0.2566). The $0.20 per-window cap, $0.60 exposure, 2 live orders and
  class budgets are unchanged.
- **Prerequisite:** the recorder gate ON with a verified URL.
- **What it tests:** whether the accumulation layer's settled incremental
  net per contract stays negative over 12 or more windows, and whether the
  underdog calibration gap persists.
- **Dynamic sizing:** ON in both configs (owner #251 15:53Z). It fails
  closed if sizing is unavailable, so a window where it refuses everything
  trades nothing.

## Proposed live configs (two, separate; capability only, nothing armed)

Both configs are generated by
`scripts/l5_btc5m_arming_package.py --accumulation --t0 <T0> --campaign-id <id> --deployment <L5_DEPLOYMENT_ID> --campaign-loss-usd <FRESH_ROOM>`.
Each covers exactly **24** windows, and the package validates every count.
- The **campaign loss cap is the owner's fresh remaining room**. It is
  required, has no default and is refused above the prior $0.60 ceiling.
- The per-window cap is min($0.20, room). With the last read of $0.2566,
  these come out as campaign $0.2566 and window $0.20.
- Exposure ($0.60) and the 2-live-order limit are unchanged. Every order is sized by the dynamic layer against the lane's
live `loss_room_usd`, which was $0.2566 at the last read.

**1. Maker-only (default).** The package documents with the envelope at
`taker_allowed=false`, plus:
`L5_BTC5M_CAMPAIGN=ON`, `L5_BTC5M_ACCUMULATION=ALTERNATE`,
`L5_LIVE_AUTH_MAX_WINDOWS=24`, `L5_WINDOW_BUDGET_EXACT=ON`,
`L5_BTC5M_DYNAMIC_SIZING=ON`, `L5_BTC5M_TAKER_COMPLETION=NO`,
`L5_BTC5M_RECORDER_GATE=ON` and `L5_BTC5M_RECORDER_FRESHNESS_URL=<verified recorder endpoint>`.

**2. Selective taker completion (separate authorization).** Run the same
command with `--selective-taker`. The envelope sets `taker_allowed=true`.
It has the same variables as config 1, except:
`L5_BTC5M_TAKER_COMPLETION=YES`, `L5_BTC5M_TAKER_COMPLETION_MAX_USD=0.05`,
`L5_BTC5M_TAKER_MIN_MARGIN=0.02` and `L5_BTC5M_TAKER_SLIPPAGE_TICKS=1`.
Only a STRADDLE_COMPLETION BUY can cross, and only when all of these hold:
- held quantity is unmatched;
- the locked margin is at least 0.02 after ask, slippage and venue fee;
- it is worth more than holding or resting;
- notional is at most $0.05, within 25% of depth and within the loss room;
- a live-order slot is free.

The executor's `completion_taker_fault` re-checks each order.

The campaign evidence does not support taker: the after-fee counterfactual
was negative and no evaluation was executable. Config 2 is offered as a
capability only and needs its own owner approval.


