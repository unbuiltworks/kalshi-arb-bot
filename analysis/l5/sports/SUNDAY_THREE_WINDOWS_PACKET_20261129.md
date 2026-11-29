# Sunday 29 Nov: three consecutive sports campaigns — authorization packet

**Request for explicit authorization. Nothing here is armed.** Production now: release `4a70bb96f1b06cf703cb98571962cd5e5e32fc74`, locked (`why: locked`), eight-market variables set (authorization 92), crypto lane on and unarmed.

## Release

`9ca74a1bb87ec4c583a9aeed3d581599b9fed72b` (`release/pmus-integrated-9ca74a1bb`): reviewed integrated tree, 7,459 passed / the 26 known failures, clean image (80/80 modules). With every new flag unset its decisions are identical to `4a70bb96f`. The difference that matters today: the allocator (`PMUS_RN1_SCALE`) fails closed on a calculation error (withholds and pulls openings; completions, cancels and reconciliation untouched). Scheduler, batch, private stream, spreads/totals trading, soccer, fair-value changes and crypto trading stay off.

## Windows (UTC; Eastern in brackets)

| Window | New exposure | In play (moneylines with start time) |
|---|---|---|
| S1 | 17:00Z – 21:00Z (noon – 4 PM) | CBB 2 tip 17:00, 10 by 18:30, 15 at 19:00; NFL 6 at 18:00; NHL 1 at 18:00, 1 at 19:00 |
| S2 | 21:00Z – 01:00Z (4 – 8 PM) | NFL 3 at 21:05–21:25; NBA 1 at 20:30, 2 at 21:00, 1 at 22:00, 4 at 23:00; CBB ~16 from 21:00; NHL 1 at 22:00 |
| S3 | 01:00Z – 05:00Z (8 PM – midnight) | NFL 1 at 01:20 (Sunday night); NBA 2 at 01:30–02:00 plus late NBA from 23:00 still in play; CBB 2 |

- Consecutive: S2 is set at 21:00Z and S3 at 01:00Z without locking in between; each window change restarts the service (resting bids are cancelled by exact id; inventory, reservations, spend and the loss meter carry over; completions resume after the first account read, openings after the post-boot audit, about 5 minutes).
- **No forced liquidation at a boundary:** unpaired inventory is held across the boundary and keeps its completion working in the next window.
- After S3: completions-only grace to 07:00Z (2 AM ET), then lock = 1 and close-out. No automatic repeat.
- The six-hour window guard is not changed; each window is four hours.

## Configuration

Unchanged from authorization 92: `PMUS_TWO_SIDED_MAX_MARKETS=8`, `PMUS_TWO_SIDED_MAX_TRACKED=12`, `PMUS_RN1_SCALE=1`, pause-depth, rotation, pace 3/min, NFL included, exact loss stop, 2c edge vs the conservative independent fair, 2-contract orders, pair cap 0.97, $12 per market, $60 campaign spend, $10 aggregate unpaired, $10 daily stop, $20 drawdown, maker-only, watchdog, plain request budget (1/s).

**One cumulative $6.50 sports allowance across S1–S3.** Each window's campaign stop is set at its start:

- S1 stop = min($6.50, lifetime room, daily-stop headroom, drawdown room) = **$6.50**.
- S2 stop = min($6.50 − sports realized loss since 17:00Z − worst case of inventory carried into S2 (unpaired legs as worthless), lifetime room − carried worst case, daily headroom − carried worst case, drawdown room − carried worst case), rounded down to $0.25.
- S3 stop = the same formula with realized loss since 17:00Z and inventory carried into S3.
- Realized gains do not raise the allowance above $6.50. If a window's stop is under $1.00 it is not armed; carried inventory only completes.
- This is applied by the operator from reconciled figures at each boundary, because the code resets the campaign marker at each window start (a chain marker is a later code change). Carried inventory stays counted by the account ledger and drawdown limit throughout, and its completion keeps working.

## Preflight (16:30Z) and gates — any failure keeps the lock at 1

Deployed SHA; `why: locked`; boot shows max_markets 8, max_tracked 12, `scale` block present, allow_sports incl. nfl; scheduler, private stream, batch, market types, soccer off; international guard connected; latch off; watchdog 0 orders; `INVENTORY_RECONCILE` 0/0; lifetime room ≥ $6.50; drawdown room ≥ $6.50; daily headroom; signed rps and 429s; crypto lane unarmed (switched off if it shows any error or request-rate concern).

In-window checks every 60–90 minutes: scope, post-only, fills, inventory and worst case against the stop, fair coverage ≥ 80% of candidates in play, allocator (`rest_room_usd` ≈ $5.85 when flat, `rest_used` ≤ room, no repeated final-gate stop refusals, `scale.error` absent), tracked ≤ 12, signed rps, 429s, watchdog. Any anomaly: lock = 1.

Measured at each boundary and at close-out (`window_report.py`): capital use, eligible vs active vs resting markets, resting time, quote distance, fills per hour and per slot-hour, markouts, missed opportunities (edge passed but no slot / allocator denied / pause), rewards, settled net. Changes between windows only with evidence and tests; none planned.

## Authorization block

> I authorize the disarmed deployment of `9ca74a1bb87ec4c583a9aeed3d581599b9fed72b` with the submission lock held, production preflight, and three consecutive sports windows on it: 29 Nov 17:00Z–21:00Z, 21:00Z–30 Nov 01:00Z and 01:00Z–05:00Z, completions-only grace to 07:00Z, with the eight-market configuration and all limits of authorization 92, and one cumulative sports loss allowance of $6.50 across the three windows: each window's campaign stop is $6.50 less sports realized losses since 17:00Z less the worst case of inventory carried into it, and no higher than remaining lifetime room, daily-stop headroom or drawdown room less that carried worst case, rounded down to $0.25 (a window is not armed if that is under $1.00). This supersedes Window B (18:00Z–00:00Z). Fail closed; no automatic repeat.

If not authorized, Window B runs as already authorized: `4a70bb96f`, 18:00Z–00:00Z, grace to 02:00Z.
