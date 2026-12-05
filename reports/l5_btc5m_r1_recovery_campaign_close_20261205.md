# R1 BTC5m maker-recovery campaign: close report (2026-12-05 02:30–04:30Z)

The campaign ran on deployed SHA 7468d18663658a216b8100e83c3907f3ad875b58 (lane `l5-btc5m-live`, deployment ce262db1). It covered 24 consecutive BTC5m windows, 0230z through 0425z, under the owner's explicit R1 authorization:
- `L5_BTC5M_STRADDLE_RECOVERY_MODE=MAKER`;
- `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT=YES` (recovery orders only);
- recovery taker disabled.

Nothing was extended, re-armed automatically, raised in capital or done by taker recovery.

## Result

| label | value | source |
|---|---|---|
| settled, 24 windows | **−$0.0536** | Lane `settlement_pnl` per window. It equals my recomputation from venue fills and gateway outcomes in 24/24 windows. |
| **realized (cash-confirmed)** | **−$0.0536** | Account service. Cash 293.6962 → 293.6426 (Δ −0.0536); lifetime −79.2029 → −79.2565 (Δ −0.0536). Read at 02:29:08Z and 12:35:25Z. |
| fees | $0.0000 | Venue fees on all orders. |
| rewards / rebates | $0 | No BTC5m program; no Tier-1 maker rebate. |
| windows positive / negative | 9 / 15 | |
| windows ending win-win (locked floor > 0) | 9 | |
| campaign loss halt ($0.60) | not reached | Maximum drawdown was −$0.1160, after 0355z. |
| recovery locked-loss limit ($0.20) | $0 used | |

## Stop conditions O1–O5

The cumulative checker (`reports/evidence/r1_20261205/r1check.py`) found **0 violations**:
- **O1**: side 0.30, aggregate 0.55, unmatched 0.10, window loss 0.20.
- **O2**: at most one recovery order per window, always on the lower-payoff side, post-only, d_worst > 0, `EV_ACCRETIVE`, within the 0.10 budget.
- **O3**: no non-recovery order outside the 0.96 completion rule.
- **O4**: every fill attributed.
- **O5**: no `RECOVERY_ERROR` or `HISTORY_UNREADABLE`.

There were no lane BLOCKED events and no unattributed fills.

## Recovery contribution

- **Orders:** 10 recovery maker orders, one each in 10 windows. 8 filled (0.61 contracts, $0.534 cost). 2 did not fill:
  - 0310z UP 0.87: the price ran away;
  - 0320z UP 0.75.

  Maker-only means a recovery order can miss.
- **Settled P&L of the 8 filled recovery legs: +$0.0803.** All 8 were bought on the side that later won. They were priced at 0.71–0.95, and BTC fell through most of the session.
- **Without the recovery legs, the same windows would have settled at −$0.134** instead of −$0.054.
- **This is directional variance, not demonstrated edge.** Each leg was `EV_ACCRETIVE` at the mid (expected value ≈ 0 by construction). At an average price of about 0.87, winning 8 of 8 had a probability of roughly 0.3.
- **Per window:**

  | window | recovery leg | settled leg |
  |---|---|---|
  | 0230z | DOWN 0.06 @ 0.92 | +0.0048 |
  | 0240z | DOWN 0.10 @ 0.71 | +0.0290 |
  | 0250z | DOWN 0.09 @ 0.73 | +0.0243 |
  | 0305z | DOWN 0.10 @ 0.94 | +0.0060 |
  | 0315z | DOWN 0.07 @ 0.95 | +0.0035 |
  | 0325z | UP 0.02 @ 0.86 | +0.0028 |
  | 0350z | DOWN 0.07 @ 0.93 | +0.0049 |
  | 0415z | DOWN 0.10 @ 0.95 | +0.0050 |

- **Every recovery leg locked a smaller loss rather than reaching win-win.** It raised the worst outcome, as designed: d_worst > 0 in every case.

## Residual losses and accumulation

- **Losses:** 15 windows lost a total of −$0.2016; 9 won +$0.1480.
  - The losses are small and evenly spread (−0.0016 to −0.0216).
  - The window-loss cap ($0.20) never bound.
- **Same pattern as the 93-window evaluation:** matched pairs earned, while residual on the losing side and locks given back to trajectory dips cost more.
- **Accumulation:** 442 orders submitted, 220 filled; ≈ 18 submitted and 9 filled per window.

## Capital utilization

- **Volume:** filled notional $4.754 over 24 windows, ≈ $0.198 per window.
- **Peak own exposure:** $0.435 (0405z), 79% of the $0.55 aggregate cap.
- **Return:** −1.1% of filled notional.

## Reconciliation and downtime

- **Per-window settlement:** lane and recomputation agree in 24/24 windows.
- **Cash:** matches the lane total to the cent.
- **Pending notes:** each new window logged one pending-settlement note for the market that had just opened, either `VENUE_ERROR:HTTPError` (6 times) or `VENUE_SETTLEMENT_NOT_SEEN`. Every prior window then settled at the next pass. These did not stop the lane.
- **Reconciliation downtime: 0.** Every window was armed throughout: there were no BLOCKED events, and 24/24 SESSION_REPORTs show transport armed.

## Close

- **04:29:30Z:** `L5_BTC5M_CLOSE` for 0425z; nothing still open.
- **04:30:00Z:** the lane logged `L5_BTC5M_CAMPAIGN_ENDED`, armed false, and stayed resident in MONITOR.
- **04:30:45Z:** 0425z settled (−0.0101); reservations released; `can_submit: false`.
- **Operator close delayed.** This session's worker restarted, so the configuration close was applied at **12:35Z instead of 04:30Z**, 8 h 05 m late.
  - The lane could not trade in that gap. Every one of the 94 log lines from 04:45 to 12:31Z is `RESIDENT_AFTER_CAMPAIGN` with `can_submit: false` and no settlement activity.
  - The shared watchdog showed `open_orders: 0` on all registries.
- **12:35Z close set applied:**
  - recovery mode and pair-cap exemption cleared;
  - `L5_SUBMIT_PAUSE=1`, `L5_SHADOW_ONLY=1`, `L5_BTC5M_LIVE` cleared;
  - probe, campaign, approval, loss-halt and taker-completion flags cleared;
  - envelope expired.
- **Redeploy a74d9a66 (same SHA):** `L5_BTC5M_ARM armed:false ENVELOPE_EXPIRED`, `RESIDENT_DISARMED can_submit:false`, effective config `taker_completion:false`.
- **Watchdog sweeps through 12:36Z:** `open_orders: 0`. The account service shows `live 0`, `unres 0`, `gate SHADOW_ONLY_LOCK`.

The lane is disarmed with no outstanding orders. Nothing re-arms automatically.

## Evidence

`reports/evidence/r1_20261205/`:
- deduplicated lane logs (1,340 events, 02:22–04:40Z, gzip);
- checker output;
- per-window summary;
- gateway outcomes;
- applied campaign set and close set (no credentials).

The STEP coverage is 1,206 lines. A few short gaps come from inline log responses that were not saved, but all 24 SESSION_REPORTs and settlements are present.
