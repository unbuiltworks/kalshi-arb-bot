# Campaign chain + authorization schedule (2026-11-29, dev only)

Branch `dev/l5-campaign-chain` (from `dev/l5-integrated-review` 34b4dd296).
Not deployed. Every new behaviour is default OFF; with no new variable set
the bot is byte-identical (flag_off_equivalence.py, 4 configurations).

## What it changes

| Before (9ca74a1bb) | With the chain |
|---|---|
| each `window:<s>/<e>` start becomes the campaign marker; a new window's stop, meter, caps and allocator ignore earlier windows' markets and carried legs | the marker is the **chain start**, fixed in a ledger on the volume; it never moves at a window change |
| operator re-computes a cumulative $6.50 allowance at each boundary | `PMUS_CAMPAIGN_CHAIN_ALLOWANCE_USD` is the whole-chain allowance; stop in force = min(window stop if `PMUS_RN1_PILOT_LOSS_USD`>0, allowance) |
| a window change = redeploy (SIGTERM, completion gap) | lock value `schedule` + one list of windows; the running bot walks them, no redeploy |
| | gains never raise the room above the allowance (settled net floored at 0, unrealized pair edge not counted) |

Final gate, chain on (openings/extensions only; completions never refused):
`min(0, settled chain net) + Σ open chain markets min(0, min(y,n) − cost)
− own_resting_worst(all resting + reserved bids, carried completions
included, exact valuation, + this order) <= −stop` → `chain_allowance_with_resting`.
The existing `campaign_loss_stop_with_resting`, `pilot_loss_at_risk*`,
latched `pilot_loss_stop` (now also tagged with the chain id), daily stop
and account room all keep running with the chain marker and `stop`.

Fail closed (no new exposure, completions continue): ledger missing,
unreadable or corrupt; chain id, allowance or `..._SINCE` different from the
ledger; wall clock more than 120 s behind the last ledger write; marker not
the ledger's start; meter stale/unconfirmed (as before). A ledger of another
chain is never overwritten: to start a new chain, delete
`$PMUS_TWO_SIDED_STATE_DIR/campaign_chain.json` on purpose (or use a new
chain id with the old ledger removed).

Schedule: each window 0 < len <= `PMUS_TWO_SIDED_WINDOW_MAX_S` (6 h),
strictly ordered, non-overlapping, at most 48, contiguous or gapped.
Before the first: fully locked. Inside: open. In a gap: completions only
(maker completion bids keep resting; new-exposure orders are cancelled by
exact id). After the last end: completions only for
`PMUS_TWO_SIDED_WINDOW_COMPLETE_GRACE_S`, then fully locked for good (finite,
no repeat). Malformed list, or `schedule` without a chain: fully locked.

Survives: restart (ledger + book), UTC midnight (the daily stop is separate
and unchanged), session termination (nothing depends on a human or AI
session), interrupted cancellation (reservations stay counted in
`own_resting_worst`; orphan adoption on boot unchanged).

Logs: `CAMPAIGN_CHAIN_STATE` (block changes), `SCHEDULE_WINDOW` (window
index / state changes), `CAMPAIGN_CLOSEOUT` (ported from f7a4ad573, now
also on `schedule_ended`) and `CHAIN_CLOSEOUT` (whole-chain line), both
with `PMUS_CAMPAIGN_CLOSEOUT=1`. Ledger figures are written after each
successful `PILOT_PNL` audit.

## Watchdog independence

`origin/release/l5-halt-watchdog-f6a5900eb` (`src/l5_watchdog.py`,
`scripts/l5_halt_watchdog.py`) reads only the venue's open orders and the
bot's registry document over HTTP (`readable`, `as_of_utc` freshness,
`orders[].venue_order_id`). It imports nothing from the sports bot and reads
no lock, window or campaign variable, so it needs no change. The registry
still lists **every** open own order (all markets, not filtered by the
marker, so carried completions are included) plus the 60 s "closing" grace;
with the chain or schedule on it adds an additive `campaign_chain` key
(`lock_now` computed at read time, readable even if the loop stalls, and the
engine's last chain status). `submission_disabled` follows `lock_state()`
and so is true before the first window and after the schedule ends.

## A chained day: example variables (2026-11-30)

09:00Z–15:00Z tennis, 17:00Z–23:00Z and 23:00Z–05:00Z major sports (gap
15:00–17:00 = completions only), 30 min final grace, one $6.50 allowance:

```
PMUS_TWO_SIDED_SUBMISSION_LOCK=schedule
PMUS_TWO_SIDED_SUBMISSION_SCHEDULE=window:2026-11-30T09:00:00Z/2026-11-30T15:00:00Z,window:2026-11-30T17:00:00Z/2026-11-30T23:00:00Z,window:2026-11-30T23:00:00Z/2026-12-01T05:00:00Z
PMUS_TWO_SIDED_WINDOW_COMPLETE_GRACE_S=1800
PMUS_CAMPAIGN_CHAIN=l5-chain-20261130
PMUS_CAMPAIGN_CHAIN_ALLOWANCE_USD=6.50
PMUS_CAMPAIGN_CHAIN_SINCE=2026-11-30T09:00:00Z
PMUS_CAMPAIGN_CLOSEOUT=1
# unchanged: PMUS_RN1_PILOT_LOSS_USD (if set and smaller it still binds),
# daily stop, account limit, pair cap, per-market caps, halt/watchdog
```

Caveat: competitions/slate are one deployment-wide setting; the schedule
does not switch tennis vs major sports per window. Either both are allowed
across the chain (inventory, caps and allowance are shared) or a per-window
competition list is a follow-up change.


## Authorization text it would need

> I authorize campaign chain `l5-chain-20261130` on the PMUS sports bot,
> build `<SHA>`: new exposure only inside these UTC windows —
> 2026-11-30 09:00–15:00, 17:00–23:00, 23:00–2026-12-01 05:00 — with maker
> completions only in the 15:00–17:00 gap and for 30 minutes after 05:00,
> then fully locked with no repeat. One cumulative allowance of $6.50 for
> the whole chain from 2026-11-30 09:00Z (realized loss plus the worst case
> of all chain inventory and resting bids); every other limit unchanged.

Status: dev only, not deployed, no live evidence. Nothing here is realized
P&L.
