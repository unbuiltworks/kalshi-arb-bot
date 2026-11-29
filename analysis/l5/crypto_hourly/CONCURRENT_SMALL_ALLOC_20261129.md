# Concurrent crypto at smaller risk allocations — 29 Nov 2026

Dev analysis only. Nothing is authorized, armed or deployed. Every figure is MODELLED;
those marked *estimate* rest on an assumption named beside them. Script:
`reward_aware/concurrent_small_alloc.py` (uses the allocator
`src/l5_reward_allocation_frontier.py` from `dev/l5-reward-allocation-frontier` @ `751870605`);
output `reward_aware/concurrent_small_alloc_20261129.json`.

## Answer

- **Money: information value only.** In every scenario the allocator keeps the full $6.50
  sports stop; crypto adds between $0.00 and $0.05 of modelled net. No crypto size inside
  the room brings the crypto date total anywhere near $1.25.
- **Best no-allowance split for the pool-basis answer: sports $3.50 + crypto $3.50
  (5 a side), touch gate off.** It is the smallest crypto size whose row can tell the bases
  apart with margin, and it costs sports about half its resting bids.
- **Soonest answer: that split inside sports Window C tonight** (row dated Eastern 29 Nov,
  readable about a day before the sequential row). **Best answer: sequential at 10 a side.**

## 1. Splits that need no extra allowance

Limits: lifetime room $7.39, daily stop $10, drawdown room $12.96. Crypto maximum loss =
0.70 × size (band ≤ 0.70, hard budget). A concurrent run lives inside a sports `window:`
lock, so it lasts at most 6 hours. Rows below are for Window C, 00:00Z–06:00Z 30 Nov:
5 hours on Eastern 29 Nov, 1 hour on Eastern 30 Nov. Share-seconds scale from the keyless
Stage 0 run at 10 a side (7.4 an hour with the touch gate, 52 without).

| Sports stop | Crypto size | Crypto max loss | Sum | Row 29 Nov, gate off: per-market / shared | Row 29 Nov, gate on | Row 30 Nov, gate off | Tells the bases apart (shared row ≥ 3¢) |
|---|---|---|---|---|---|---|---|
| $6.50 | 1 | $0.70 | $7.20 | $0.045 / $0.015 | $0.006 / $0.002 | $0.009 / $0.003 | no |
| $5.00 | 3 | $2.10 | $7.10 | $0.135 / $0.045 | $0.019 / $0.006 | $0.027 / $0.009 | gate off only |
| **$3.50** | **5** | **$3.50** | **$7.00** | **$0.226 / $0.075** | $0.032 / $0.011 | $0.045 / $0.015 | **gate off only** |
| $2.50 | 7 | $4.90 | $7.40 | $0.316 / $0.105 | $0.045 / $0.015 | $0.063 / $0.021 | gate off only |
| $0 | 10 | $7.00 | $7.00 | $0.451 / $0.150 | $0.064 / $0.021 | $0.090 / $0.030 | gate off only |

- **$2.50 + $4.90 = $7.40 does not fit** the $7.39 room by one cent.
- **The crypto family total clears $1.25 on neither date at any size** (largest: $0.45).
  If the payment floor is on the family × date total, every one of these rows is SKIPPED.
  A SKIPPED row still carries its amount, so the allocation test survives.
- **With the touch gate on, no split discriminates** (largest shared-basis row 2¢).
- **Crypto trading cost, *estimate*** (5 contracts filled an hour at 10 a side, scaled by
  size, over 6 hours): 3 / 9 / 15 / 21 / 30 contracts; at −1¢ to −3¢ a contract that is
  −$0.03 to −$0.09 at 1 a side, −$0.15 to −$0.45 at 5, −$0.30 to −$0.90 at 10.

**What a smaller stop costs sports.** Resting two-contract bids ≈ stop × 0.9 ÷ 0.94.

| Sports stop | Resting bids | Fills kept |
|---|---|---|
| $6.50 | 6 | 100% (replay: no fills lost down to about 6) |
| $5.00 | 4–5 | about 80% (*estimate*) |
| $3.50 | 3 | about 50% (*estimate*) |
| $2.50 | 2 | about 33% (*estimate*) |

Below 6 bids the replay has no measurement; the figures assume fills fall in proportion.

## 2. Allocator result

Candidates: one sports alternative per stop (reward = an *estimated* $2.80 for a 6-hour
window, from the repository's theoretical $0.47 an hour at clip 2, times fills kept) and one
crypto alternative per size; shared loss limit $7.39; floor $1.00 + $0.25 buffer on each
family × Eastern-date total; families never pool.

| Scenario | Chosen | Net |
|---|---|---|
| Floor on the family × date total — any basis, gate, cost | sports $6.50 alone | $2.80 |
| Every row paid, gate off, per-market basis, crypto cost 0 / −1¢ | sports $6.50 + crypto 1 a side | $2.85 / $2.82 |
| Every row paid, gate off, shared basis, cost 0 | sports $6.50 + crypto 1 a side | $2.82 |
| Every row paid, crypto cost −3¢, or gate on with any cost | sports $6.50 alone | $2.80 |

- The choice never moves off the full sports stop. Pool basis, crypto trading cost and the
  floor's scope together move the net by at most $0.05.
- **Sensitivity that matters is not in the allocator:** the sports figure is an estimate. If
  a sports window earns less than about $0.20 net, nothing here is worth more than nothing.
- **Honest reading: expected money ≈ 0 either way. A smaller split is bought for
  information, and paid for in sports fills.**

## 3. Variables for the best no-allowance split ($3.50 + $3.50)

Runs on the deployed release `4a70bb96f` inside a sports `window:` lock. No lane-window
commit is needed. Differences from the Stage A set at 10 a side:

```
PMUS_RN1_PILOT_LOSS_USD=3.50                  (sports stop, was 6.50)
PMUS_PORTFOLIO_LOSS_STOP_USD=7.00             (3.50 + 3.50; at most the room, rounded down)
PMUS_CRYPTO_LOSS_STOP_USD=3.5
PMUS_CRYPTO_RA_CLIP=5      PMUS_CRYPTO_QTY=5      PMUS_CRYPTO_MIN_QTY=5
PMUS_CRYPTO_PER_MARKET_UNPAIRED_USD=3.5
PMUS_CRYPTO_RA_MAX_UNPAIRED_QTY=5             PMUS_CRYPTO_RA_MAX_UNPAIRED_USD=3.50
PMUS_CRYPTO_RA_TOTAL_UNPAIRED_QTY=5
PMUS_CRYPTO_RA_MAX_OPENED_WINDOW=20           PMUS_CRYPTO_RA_MAX_OPENED_DAY=20
PMUS_CRYPTO_RA_WINDOW_LOSS_USD=3.5            PMUS_CRYPTO_RA_DAY_LOSS_USD=3.5
PMUS_CRYPTO_MAX_UNPAIRED_USD=3.5
PMUS_CRYPTO_RA_TOUCH_GATE=0
PMUS_CRYPTO_LANE_WINDOW=                      (unset)
PMUS_TWO_SIDED_SUBMISSION_LOCK=window:<the sports window>
```

Everything else as in `CRYPTO_AUTH_PACKET_20261129.md` §5. The approval block must repeat
these (`qty` 5, `loss_stop_usd` 3.5, and the `reward_aware` block).

**Confirmed in code, with a test**
(`test_a_no_allowance_concurrent_split_fits_the_shared_room`): room $7.39 − sports stop
$3.50 = $3.89 of shared room; the lane rests 5 a side (one leg ≤ $3.50) inside an open
sports window; a sports bid still passes its own stop and the $7.00 portfolio stop while
crypto rests; the lane's budget never exceeds $3.89 whatever its own stop says.

**What remains unreviewed or unmeasured:** the two lanes have never run armed together in
production (signed-request rate, the watchdog with crypto orders, reconciliation at the
window end); the touch-gate-off setting has only run in tests; the sports fill loss at 3
bids is an estimate; at the end of the sports window the lock cancels crypto orders,
including a resting completion, so an unpaired crypto leg rides up to 16 hours to the
22:00Z settlement with no completion working.

## 4. Sequential at 10 a side, or concurrent at 5 tonight?

| | Sequential, 10 a side | Concurrent, 5 a side in Window C |
|---|---|---|
| When | 08:00Z–21:58:30Z 30 Nov | 00:00Z–06:00Z 30 Nov |
| Needs | the lane-window release (`601ff91e8`, re-review) | nothing new; the deployed release |
| Row | Eastern 30 Nov; $1.27 / $0.42 (gate off) | Eastern 29 Nov; $0.23 / $0.075 (gate off) |
| Power to tell the bases apart | about 95% | about 87–95%, nearer the rounding limit |
| Row readable (13–40 h after the date ends) | 18:00Z 1 Dec – 21:00Z 2 Dec | 18:00Z 30 Nov – 21:00Z 1 Dec |
| Crypto maximum loss | $7.00 | $3.50 |
| Cost to sports | none (sports locked anyway) | about half of Window C's fills (*estimate*) |
| Residual handling | completion works to the cutoff | lock cancels the completion at 06:00Z; a leg may ride 16 h |

- **Soonest pool-basis answer: concurrent at 5 a side tonight — about 24 hours sooner.**
- **Cleaner and stronger: sequential at 10 a side** — a row five times larger, no cost to
  sports, completions working to the end; it waits on one release.
- If Window C is not run tonight, the same concurrent split in Window D (23:30Z 30 Nov)
  reads no sooner than the sequential row, and sequential is then strictly better.
