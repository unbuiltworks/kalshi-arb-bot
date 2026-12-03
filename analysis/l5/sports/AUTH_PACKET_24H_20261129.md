# Consolidated authorization packet: 29 Nov 13:15Z – 30 Nov 13:00Z

**Requests for explicit authorization. Nothing here is armed.** Deployed and locked: integrated release `4a70bb96f1b06cf703cb98571962cd5e5e32fc74` (`release/pmus-integrated-4a70bb96f`; 7,300 passed / the 26 known failures; image `sha256:2d8f66eb…`, 79/79 modules; decisions byte-identical to the Window A release with new flags unset).

## Reconciled position (12:45Z)

| | |
|---|---|
| Lifetime loss room | $7.3943 (cap $75; all-time −$67.6057) |
| Daily stop | $10; UTC-day realized +$0.31 |
| Drawdown room | $12.96 of $20 |
| Cash | $305.37 |
| Open positions / orders | 0 / 0 |

Unchanged everywhere below: 2¢ edge against the conservative independent fair; 2-contract orders; pair cap 0.97; $12 per market; $60 campaign spend; $10 aggregate unpaired; $10 daily stop; $20 drawdown limit; maker-only; exact loss-stop valuation; pause-depth; rotation; pace 3/min; moneylines for NBA, NHL, CBB, CFB, NFL; watchdog; safety latch; no automatic repeat.

## Slate facts

No eligible game is in play before 17:00Z today (two CBB tips at 17:00Z, six NFL kick-offs at 18:00Z). "Morning" therefore means the 18:00Z window already authorized; an eight-market campaign cannot start earlier than that with anything to trade.

## Request 1 — Window B at eight markets, rationed, no extra allowance

Window B is authorized at four markets (authorization 91): 29 Nov 18:00Z – 30 Nov 00:00Z, grace to 02:00Z, stop $6.50. Requested change, same release, same stop:

| Variable | Authorized | Requested |
|---|---|---|
| `PMUS_TWO_SIDED_MAX_MARKETS` | 4 | **8** |
| `PMUS_TWO_SIDED_MAX_TRACKED` | 6 | **12** (8 quoting + 4 inventory-only) |
| `PMUS_RN1_SCALE` | unset | **1** (resting-exposure budget decides which markets rest bids under the stop; it only withholds openings or releases flat markets) |

- Loss bound unchanged: the $6.50 stop counts every resting bid on the exact valuation, so about six bids rest at once whatever the slot count. Simulation at 8, 16 and 32 markets never passed a stop in true worst-case terms.
- Signed requests at eight markets: 0.7–0.85/s against the 1/s budget, as built.
- Not run live before: the allocator. Fail-closed: any latch, mismatch, 429, loop stall, or a stop figure that disagrees with the heartbeat → lock = 1.
- If not authorized, Window B runs at four markets exactly as authorized.

## Request 2 — Window C, evening/overnight

**30 Nov 00:10Z – 06:00Z**, completions-only grace to 08:00Z. Armed only after Window B is flat and reconciled; skipped if B is not reconciled by 02:15Z. Covers Sunday Night Football (01:20Z), the late NBA games and late college basketball. Same configuration as Window B as run. Stop: lower of $6.50 and the reconciled room, rounded down to $0.25.

## Request 3 — Window D, Monday evening

**30 Nov 23:30Z – 1 Dec 05:30Z**, grace to 07:30Z: about 7 NBA, 5 NHL and 10 college basketball games. Same configuration; stop by the same rule; armed only after the crypto run (Request 4) is closed out, or directly if Request 4 is not authorized.

## Request 4 — Daily crypto Stage A, alone, no extra allowance

Between sports windows, so no combined stop and no allowance is needed.
- **Window:** after Window C closes and reconciles (about 06:15Z, or 02:15Z if C is skipped) to 21:58:30Z on 30 Nov, in the daily market that opens 22:00Z tonight. It contains the whole 05:00Z–22:00Z Eastern date, the row that can tell the pool readings apart.
- **Exposure:** 10 contracts a side, one market at a time (ETH, SOL or XRP, chosen by the lane), guaranteed maximum loss **$7.00** (latched; resting bids, in-flight orders and replenishment inside the bound; maker fee assumed $0 per the schedule).
- **Settings:** as running now in production Stage 0, plus the arm key and the approval block. Crypto order size 10 and crypto-only unpaired cap $7 (sports values untouched). Touch gate off for the crypto lane (recommended) or on. `PMUS_COMBINED_MAX_EXPOSURE_USD=72` (required by the approval; a ceiling, not an increase).
- **Preconditions (fail closed):** production Stage 0 clean through Window B with both lanes running; lifetime room ≥ $7.00 at arming (so sports must not have lost more than $0.39 by then); the sports reservation released by keeping sports locked with its stop variable at 0 for the crypto run; watchdog sees the first crypto order within five minutes.
- **Stop conditions:** crypto stop tripped; any latch or mismatch; a reservation unresolved over five minutes; signed requests over 1.0/s or any 429; index stale over five minutes.
- **What it buys:** the pool basis and the trading cost. Expected reward $0.07–$1.55; not an expected profit.

## Not requested now

- Scheduler, batch create, private stream: the scheduler's opening starvation fix is in progress; the private stream's production handshake succeeded at 12:58Z but the venue rejected our subscribe message (`invalid_message`, 13 of 13 frames) — being fixed.
- Spreads and totals: 0 fills in replay under the 3¢ rule; a no-order production shadow mode is being prepared.
- Request budget 2/s: after the shared-address question is answered.

## What additional allowance would buy (evaluation, not a request)

| Step | Extra allowance | What changes | Evidence |
|---|---|---|---|
| 8 markets rationed | none | about 2× the markets watched; same six resting bids | live-scaled 94 vs 48 fills on a college-football Saturday; conservative P&L indistinguishable from zero |
| 8 markets, stop never binds | stop $10.90, lifetime +$3.5 | all eight can rest | replay shows no extra fills over rationed; not recommended |
| Crypto concurrent with sports | lifetime +$6.11, daily +$3.50, drawdown +$0.54 | about 5.75 more crypto hours tonight (a 2–17¢ row) | the sequential plan gets the informative row with no allowance; not recommended |
| 16 markets | stop $18–20, lifetime +$11–13 | about 12–14 resting bids | live-scaled 180 fills a slate; unproven; decide after eight markets run live |
| 4-contract orders at edge ≥ 3¢ | none in stops; doubles per-bid loss | larger fills where edge is widest | the only lever with a positive out-of-sample sign that scales dollars per fill (+$0.27±0.19 / +$0.61±0.42); small sample |
| Signed budget 2/s | none | completions no longer queue; 8–16 markets fit | needs the shared-address check |

No allowance level has evidence of more profit yet; each buys throughput whose value the live windows will measure.

## Revision 1 (13:35Z): no overlapping grace periods

A window's completions-only grace (7,200 s after its end) must never overlap the next campaign. Corrected schedule; each start is "the later of the stated time and the previous campaign being flat, reconciled and locked":

| Campaign | New exposure | Grace ends | Next may arm |
|---|---|---|---|
| Window B (sports) | 29 Nov 18:00Z – 30 Nov 00:00Z | 02:00Z | when flat and reconciled; no later than 02:15Z |
| Window C (sports) | from B's reconciliation, not before 00:10Z, **to 04:00Z** | 06:00Z | when flat and reconciled; no later than 06:15Z |
| Crypto Stage A | from C's reconciliation (06:15Z at the latest) to 21:58:30Z 30 Nov | market settles 22:00Z | after settlement is reconciled, about 22:30Z |
| Window D (sports) | 30 Nov 23:30Z – 1 Dec 05:30Z | 07:30Z | — |

- Window C now ends at 04:00Z (not 06:00Z) so that its grace closes at 06:00Z, before crypto starts. If Window B is still holding inventory at 00:10Z, C starts later or is skipped; it never runs alongside B's residual.
- If C is skipped, crypto may start from B's reconciliation.
- The crypto reward period is being verified (the programme row's start is 16:00Z, not midnight Eastern); the crypto block is final only after that.

## Authorization block 1 (ready now): Window B at eight markets, rationed

> I authorize Window B (29 Nov 18:00Z – 30 Nov 00:00Z, completions-only grace to 02:00Z, release `4a70bb96f1b06cf703cb98571962cd5e5e32fc74`, campaign stop $6.50) to run with `PMUS_TWO_SIDED_MAX_MARKETS=8`, `PMUS_TWO_SIDED_MAX_TRACKED=12` and `PMUS_RN1_SCALE=1`. All other settings and every financial limit stay as authorized for Window A. Fail closed; no automatic repeat.

## Authorization block 2 (ready now): Window C

> I authorize Window C on the same release and the same configuration as Window B as run, from Window B's reconciliation (not before 30 Nov 00:10Z, not armed after 02:15Z) to 30 Nov 04:00Z, completions-only grace to 06:00Z, campaign stop the lower of $6.50 and reconciled lifetime room rounded down to $0.25. Fail closed; no automatic repeat.

## Authorization block 3 (ready now): Window D

> I authorize Window D on the same release and configuration, 30 Nov 23:30Z – 1 Dec 05:30Z, completions-only grace to 07:30Z, armed only after every earlier campaign (sports and crypto) is reconciled, campaign stop by the same rule. Fail closed; no automatic repeat.
