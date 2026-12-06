# Gonzaga–UCLA edge-taker campaign — close and reconciliation

Campaign on d40c7ebc1, market `aec-cbb-gnzg-ucla-2026-12-05`, window 2026-12-06 04:35–06:35Z. Limits: $0.09 entry, $0.36 cumulative stop, $0.05 per-trip stop, 10 trades.

## Result

| Item | Value |
|---|---|
| Orders submitted | **0** (no `TAKER_TRADE` line from 04:00 to 12:27Z) |
| Fills | 0 |
| Positions held | 0 |
| Settled / realized P&L | **$0.00**, with nothing to settle (SETTLED = REALIZED = 0, since no position ever existed) |
| Halts / refusals / depth mismatches / tracebacks | none |
| Entry evaluations | All `edge_below_threshold`. Best logged edge +1.38c against 3c; best expected round trip −2.31c against the +0.5c minimum. See `opportunity_verification/README.md` |

**In-play gate.** Tip-off was delayed. The engine held in `KICKOFF_HOLD` (`not_confirmed_live`) until the venue listed the game live at 04:49:28Z, and `KICKOFF_RESUME` fired at 04:49:51Z. An external poll confirmed the game was live (`inplay_poll.txt`).

## Close sequence — and a delay that must be disclosed

- **Planned close:** apply the close set right after 06:35Z.
- **What happened:** the session's container restarted after 06:35Z. The close set was applied at **12:26:50Z**, about 5 h 52 min late.
- **Exposure during the delay: none.** The engine's own window lock enforced the end of the window throughout. Every probe heartbeat after 06:35Z reported:
  - `submission_lock {new_exposure_locked: true, completions_locked: true, why: "window_ended"}`;
  - capital, resting and unpaired $0;
  - `risk.filled_inventory_worst_usd` 0.

  No order line exists from 06:30 to 12:27Z. The armed variables stayed set until 12:26Z but could not submit, and the exit grace was irrelevant because no position existed.
- **Close set applied at 12:26:50Z** to `pmus-spring-l5-probe` only (package §4 step 6):

  | Variable | Value |
  |---|---|
  | `PMUS_TWO_SIDED_SUBMISSION_LOCK` | `1` |
  | `PMUS_EDGE_TAKER` | `0` |
  | `PMUS_TWO_SIDED_ALLOW_TAKER` | `0` |
  | `PMUS_RN1_PIN` | `""` |

- **Redeploy:** `0d66287a` (d40c7ebc1). The 12:27:48Z boot logged `EDGE_TAKER_CONFIG`:
  - `inert ["PMUS_EDGE_TAKER_not_1"]`;
  - `locked_now {new: true, all: true}`;
  - `taker false`, `allow_taker false`;
  - persisted `trades 0`, `halt null`;
  - `open_worst_usd 0`.

  Every market logs `block submission_lock:locked`.

**Lesson.** A money-moving close must not rely on this session staying alive. The engine's window lock is what kept the account flat, as designed. Future windows should keep that lock as the primary stop and treat the variable close as cleanup.

## Reconciliation at 12:27–12:29Z

**Account heartbeat** (`l5-pmus-live`, 12:27:33Z; `close_account_heartbeat_1229.json`):

| Field | Value |
|---|---|
| `live_orders` | 0 |
| `exposure` | 0 |
| `unres_acct` / `unres_cb` | 0 / 0 |
| latch | CLEAR |
| operator_halt | false |
| eq_room | **0.3891** (identical to the 04:00Z preflight, R = 0.3891) |

**Watchdog** (`l5-halt-watchdog`, sweeps at 12:28–12:29Z):
- `open_orders 0`, `halted null`;
- all three registries OK (probe, btc5m, pmus-live);
- nothing cancelled, overdue or unverified.

**Venue positions:** the probe ledger is flat (pos YES 0 / NO 0) and no order ever existed for the slug.

## BTC5m Approvals A/B: not executed

The approval required that we "deploy and arm only after sports is disarmed, fully settled and reconciled … If any preflight fails or the approved start is missed, remain disarmed. No fallback window."

- Sports was disarmed and reconciled only at 12:29Z, after the approved 07:30–08:30Z window.
- So **neither dd840d06c (Approval A) nor the 12-window calibration (Approval B) was deployed or armed.**
- `l5-btc5m-live` remains on `8ebe8d42` (8f2cbe6f6). At 12:29Z it logged `L5_BTC5M_RESIDENT_DISARMED can_submit false (ENVELOPE_EXPIRED)`.
- The release branch tip is unchanged.
- Any new calibration window needs a fresh owner approval.
