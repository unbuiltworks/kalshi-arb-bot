# Crypto Stage A — authorization request (29 Nov 2026)

**Status: a request. Nothing below is authorized, deployed or armed. No limit is raised by
this document.** Crypto fills confirmed by the venue: 0. Crypto rewards credited: $0.
Evidence and analysis: `CRYPTO_VALIDATION_PACKET_20261129.md` (same directory, on
`dev/l5-crypto-reward-aware`).

## 1. What is requested

A 10-contract-a-side, one-market-at-a-time, daily ETH/SOL/XRP reward calibration probe,
concurrent with the authorized sports Window B, whose purpose is one earnings row that
shows how the $150 pool is allocated and whether a small crypto row is paid.

| | |
|---|---|
| Release | **`98fc0777ffe1e48a88fd396b25ef8dc7fd01a435`** (branch `dev/l5-crypto-final`) = reviewed RC `bbb79cf40` + 2 source commits (§2). **It needs re-review and a new release cut before any deploy.** |
| Market | `cpc{eth,sol,xrp}-…-updown-1d-2026-11-29-2200z`; the controller picks the one that qualifies |
| Crypto window | first quote ≈ 23:15Z 29 Nov (programme row lists ≈ 22:44Z, then 30 min of observation) → openings pulled 21:58:30Z 30 Nov |
| Sports Window B (already authorized) | 29 Nov 18:00Z → 30 Nov 00:00Z, grace to 02:00Z, stop $6.50 |
| Size | 10 a side, clip 10 for this lane only |
| **Maximum crypto campaign loss, guaranteed by code** | **$7.00**, latched |
| Capital | ≤ $9.70 resting, ≤ $12 in the market |
| Expected reward | 17-hour row: $0.07–$0.22 (touch gate on) or $0.52–$1.55 (off); shared / per-market basis |

## 2. Release

`bbb79cf40` (integrated sports + crypto, reviewed; 7,082 passed) plus, on `dev/l5-crypto-final`:

| Commit | What | Changes for sports |
|---|---|---|
| `35146bd13` | durable in-flight reservations; crypto-lane per-market unpaired cap | one extra book write before each order is sent. With no reservation outstanding the book and the watchdog document are unchanged |
| `98fc0777f` | crypto-lane touch-gate setting (default: gate applied) | none |

Tests on `98fc0777f`: 7,096 passed; the same 26 failures as the baseline
(`test_pmus_sports_fills_feed.py::test_it_is_served_beside_the_registry` failed once in a
concurrent run and passes alone). Image: clean no-cache build, 75 of 75 copied modules
import with no network; `pmus_crypto_hourly_fair` is not loaded.

**Durable reservations — what was true and what changed.** Before: a reservation lived in
the book's memory and was written only when a send failed without an answer; a process
killed between "sent" and "answered" lost it. Restore-on-boot and release-only-on-reconcile
already existed. Now:
- the reservation is written to the book **before** the request leaves; if it cannot be
  written, nothing is sent;
- a reservation found on boot is counted at face value in every cap and stop (sports
  campaign stop, crypto campaign bound, portfolio stop), listed for the watchdog under
  `reservations`, and **blocks new openings in its own market** until an account read at
  least 5 s newer shows no unknown venue order there and a complete positions walk equal
  to the book;
- reservation ids are never reused; a replayed venue order id does not reset a booked order;
- `PMUS_TWO_SIDED_RESERVATION_WAL=0` restores the old order of writes.

## 3. Risk: the numbers

**Crypto alone.** Every opening is tested against: closed losses + every unpaired leg
worthless + every resting bid on the losing side + reserved and uncertain submissions +
the order about to be sent ≥ −$7.00. Repeated fills and replenishment are inside it
(tested). Other bounds: unpaired ≤ 10 contracts and ≤ $7.00 per market and lane-wide;
≤ 40 contracts opened per window and per day; per-window and per-day stops $7.00.

**Concurrent with sports stop $6.50.** Live figures: lifetime room $7.2743, drawdown room
$12.84, daily stop $10.

| | Needed | Have | **Additional allowance** |
|---|---|---|---|
| Combined portfolio stop (`PMUS_PORTFOLIO_LOSS_STOP_USD`) | $13.50 | — | new setting |
| Lifetime loss room | $13.50 | $7.2743 | **+$6.2257** |
| Daily stop | $13.50 | $10.00 | **+$3.50** |
| Drawdown room | $13.50 | $12.84 | **+$0.66** |

**If sports Window B loses L:** the lane sizes inside (published loss room − $6.50). A
sports loss lowers the room and so the crypto budget by the same L: at L = $2.00 crypto
may risk $5.00, which no longer holds a 10-contract leg above 0.50; at L ≥ $4.00 crypto
rests nothing new. The combined $13.50 is never passed.

**No-allowance alternative: crypto alone from ≈ 02:30Z 30 Nov** (after sports grace) to
21:58:30Z. Rule: sports Window B losses ≤ $7.2743 − $7.00 = **$0.2743**, and the sports stop
reservation released (`PMUS_TWO_SIDED_PILOT_LOSS_USD` no longer reserving $6.50), else the
lane rests nothing. It covers the informative 17-hour Eastern date whole. If sports loses
more than $0.27, this alternative needs +(L − $0.2743) of lifetime room.

## 4. Touch gate for the crypto lane — recommendation: OFF for this probe

Keyless Stage 0 run of the real lane at clip 10, 03:16Z–05:35Z (2.32 h), market
`…-1d-2026-11-28-2200z`:

| | Gate ON (as today) | Gate OFF |
|---|---|---|
| Quotable time: ETH / SOL / XRP | 0% / 20% / 17% | 0% / 86% / 65% |
| Focus market qualified, share of the span | 25.5% | about 65–86% |
| Share-seconds in 2.32 h (best market) | 17.2 | about 122 |
| Projected 17-hour row, per-market / shared | $0.22 / $0.07 | $1.55 / $0.52 |
| Projected 5.75-hour row | $0.07 / $0.02 | $0.52 / $0.17 |
| Probability the row identifies the basis (σ 0.15) | 72–96%, fails under 2¢ | 87–97% |

Recorded books for the whole window so far (22:00Z–03:00Z) agree: quotable 7% / 14% / 7%
with the gate, 27% / 66% / 66% without.

- ON: rows of 2–22 cents; the shared-basis row sits near the cent-rounding limit.
- OFF: about seven times the share-seconds for the same $7.00 guaranteed maximum loss. The
  gate guards against being the only real size at a best price; here that exposure is
  already bounded by the price band, the jump pulls and the hard stop.
- The gate-off figure is modelled from what each market would have quoted; the harness
  itself ran with the gate on.

Stage 0 against its thresholds (keyless, interim): focus qualified ≥ 25% — **pass** (25.5%);
feed and index fresh ≥ 99% — **pass** (99.06%); zero step errors — **pass**; nothing signed
or placed — **pass** (0 attempts, 0 orders); step time under 20 ms — **fail on the maximum**
(median 3–7 ms, 99th percentile 21 ms, maximum 639 ms once; the sandbox was also running
test suites and image builds). Final verdict after the 22:00Z settlement:

```
python3 analysis/l5/crypto_hourly/reward_aware/stage0_report.py \
  /tmp/claude-0/-home-user-kalshi-arb-bot/dfd6c478-98b1-5b09-ba6a-de4e42bef2ef/scratchpad/stage0/run out.json
```

## 5. Exact variables (concurrent operation)

```
PMUS_CRYPTO_REWARDS=1
PMUS_CRYPTO_RA=1
PMUS_CRYPTO_RA_SERIES=1d
PMUS_CRYPTO_ASSETS=eth,sol,xrp
PMUS_CRYPTO_RA_PROBE=1
PMUS_CRYPTO_RA_CONCENTRATE=1
PMUS_CRYPTO_RA_ADAPTIVE=1
PMUS_CRYPTO_RA_ALLOCATION=
PMUS_CRYPTO_RA_PAID_VERIFIED=
PMUS_CRYPTO_RA_TOUCH_GATE=0
PMUS_CRYPTO_RA_CLIP=10
PMUS_CRYPTO_QTY=10
PMUS_CRYPTO_MIN_QTY=10
PMUS_CRYPTO_DEPTH_TICKS=0
PMUS_CRYPTO_RA_DEPTH_MAX=4
PMUS_CRYPTO_RA_PX_MIN=0.30
PMUS_CRYPTO_RA_PX_MAX=0.70
PMUS_CRYPTO_PER_MARKET_UNPAIRED_USD=7
PMUS_CRYPTO_RA_MAX_UNPAIRED_QTY=10
PMUS_CRYPTO_RA_MAX_UNPAIRED_USD=7.00
PMUS_CRYPTO_RA_TOTAL_UNPAIRED_QTY=10
PMUS_CRYPTO_RA_MAX_OPENED_WINDOW=40
PMUS_CRYPTO_RA_MAX_OPENED_DAY=40
PMUS_CRYPTO_LOSS_STOP_USD=7
PMUS_CRYPTO_HARD_LOSS_BUDGET=1
PMUS_CRYPTO_RA_WINDOW_LOSS_USD=7
PMUS_CRYPTO_RA_DAY_LOSS_USD=7
PMUS_CRYPTO_PER_MARKET_USD=12
PMUS_CRYPTO_TOTAL_USD=12
PMUS_CRYPTO_MAX_UNPAIRED_USD=7
PMUS_CRYPTO_MAX_MARKETS=3
PMUS_CRYPTO_MARKET_DAYS=1
PMUS_CRYPTO_MAX_OPEN_ORDERS=2
PMUS_CRYPTO_PAIR_CAP=0.97
PMUS_CRYPTO_COMPLETE_MAX_PAIR=0.97
PMUS_CRYPTO_ALLOC_MODE=concentrate
PMUS_CRYPTO_FILL_COOLDOWN_S=900
PMUS_CRYPTO_RA_REENTER_S=60
PMUS_CRYPTO_RA_FOCUS_DWELL_S=300
PMUS_CRYPTO_RA_FOCUS_SWITCH_RATIO=1.5
PMUS_CRYPTO_RA_PULL_S=90
PMUS_CRYPTO_RA_OPEN_DELAY_S=60
PMUS_CRYPTO_RA_JUMP_BPS=10
PMUS_CRYPTO_RA_JUMP_WINDOW_S=10
PMUS_CRYPTO_RA_JUMP_PAUSE_S=30
PMUS_CRYPTO_RA_REQUIRE_INDEX=1
PMUS_CRYPTO_RA_QUALIFY_FRAC=0.5
PMUS_CRYPTO_RA_FILL_COST_USD=0.05
PMUS_CRYPTO_RA_FILLS_PER_HOUR=17
PMUS_CRYPTO_RA_MIN_NET_USD=0
PMUS_CRYPTO_STATUS_MIN_S=30
PMUS_CRYPTO_TAPE=1
PMUS_PORTFOLIO_LOSS_STOP_USD=13.50
PMUS_COMBINED_MAX_EXPOSURE_USD=72
```

Not set until step 4 of §6: `PMUS_CRYPTO_ARM=YES`, `PMUS_CRYPTO_PILOT_APPROVAL`.
`PMUS_COMBINED_MAX_EXPOSURE_USD=72` is $60 sports campaign + $12 crypto; the owner sets it.
For the no-allowance alternative: leave `PMUS_PORTFOLIO_LOSS_STOP_USD` unset.
With the touch gate kept on: `PMUS_CRYPTO_RA_TOUCH_GATE=1` (and `"touch_gate": true` below).

Sports settings are unchanged. The sports per-market unpaired cap is untouched; the crypto
lane uses its own $7 cap for its own orders only.

## 6. Arming sequence and gates

1. **Re-review `98fc0777f` and cut the release.** CI on the release SHA.
2. **Disarmed deploy** of that SHA with no crypto variable: heartbeat shows
   `crypto: {"on": false}`; sports unchanged.
3. **Production Stage 0** — set every variable in §5, no arm key. Must hold for ≥ 60 min
   with sports running:
   - `crypto.arm.armed` false; no `ORDER` line for a crypto market;
   - signed requests (heartbeat `venue_requests`) ≤ 1.0/s **with both lanes**, zero 429;
   - `crypto.step_ms.max` < 20 ms; `crypto.feed.alive` true; book and index ages < 30 s;
   - `CRYPTO_FOCUS` names a market and `CRYPTO_QUOTE` shows a would-quote of 10 a side;
   - zero `CRYPTO_STEP_ERROR`; sports heartbeat cadence unchanged;
   - account loss room and `crypto_shared_room` read as expected (room − 6.50).
4. **Arm** (owner only), after the allowances in §3 are in place and the room shows them:
   `PMUS_CRYPTO_ARM=YES` and `PMUS_CRYPTO_PILOT_APPROVAL=` the block in §7.
5. **First five minutes armed:** the first crypto order appears in the registry document
   and the watchdog's reconciliation matches the venue's open orders; `CRYPTO_QUOTE.armed`
   true; no latch. Anything else: remove the arm key.
6. **Stop conditions:** crypto stop tripped; any latch; `venue_inventory_mismatch` or
   `venue_order_unknown`; a reservation unresolved for more than 5 minutes; signed requests
   over 1.0/s or any 429; index stale more than 5 minutes.
7. No repeat after this market-day without a new decision.

## 7. Approval block (ready to paste; fill `approved_by` and the deployed SHA)

```json
{"approved_by": "<owner>", "release_sha": "<first 12+ chars of the deployed SHA>", "not_before": "2026-11-29T23:00:00Z", "not_after": "2026-11-30T22:00:00Z", "assets": ["eth", "sol", "xrp"], "qty": "10", "per_market_usd": "12", "total_usd": "12", "loss_stop_usd": "7", "market_days": 1, "depth_ticks": 0, "max_markets": 3, "hard_loss_budget": true, "alloc_mode": "concentrate", "pool_allocation": {}, "payout_scope": null, "combined_max_exposure_usd": "72", "taker": false, "reward_aware": {"series": ["1d"], "allocation": "", "paid_verified": "", "probe": true, "max_unpaired_qty": "10", "depth_max": 4, "pull_s": 90.0, "open_delay_s": 60.0, "qualify_frac": "0.5", "fill_cost_usd": "0.05", "fills_per_hour": "17", "min_net_usd": "0", "jump_bps": 10.0, "jump_window_s": 10.0, "jump_pause_s": 30.0, "require_index": true, "clip": "10", "px_min": "0.30", "px_max": "0.70", "max_unpaired_usd": "7.00", "concentrate": true, "focus_dwell_s": 300.0, "focus_switch_ratio": 1.5, "reenter_s": 60.0, "window_loss_usd": "7", "day_loss_usd": "7", "adaptive": true, "total_unpaired_qty": "10", "max_opened_window": "40", "max_opened_day": "40", "per_market_unpaired_usd": "7", "touch_gate": false}}
```

Every field must equal the running configuration or nothing is placed.

## 8. Success criteria

| Measured | Pass | Fail / stop |
|---|---|---|
| A crypto row for each Eastern date quoted ≥ 4 h | present within 72 h | none: crypto is not scored for us |
| Allocation: R = row ÷ (recorded share-seconds × $150 ÷ 86,400) | 0.75–1.35 → pool per market; 0.22–0.45 → shared | otherwise unresolved; one repeat day at most |
| Payment | status and amount recorded; PAID under $1 on a date sports paid ≥ $1 → floor is on the account's date total | SKIPPED still carries the amount: allocation is answered either way |
| Maker fee | $0.00 on every fill | any fee: stop |
| Trading cost | no worse than −5¢ a contract over ≥ 20 contracts | fewer: no conclusion; worse: do not scale |
| Safety | zero latch, mismatch or order above the clip; loss ≤ $7.00 | any one: stop |
| Request budget | ≤ 1.0/s signed, zero 429 | else raise `PMUS_CRYPTO_STATUS_MIN_S`, or stop |

Payout qualification, from 135 resolved sports rows: the account's date total reaching
about $1.00 explains 125 rows (98% of dollars); a $0.07–$1.55 crypto row is probably PAID
on a date sports earns over $1 and probably SKIPPED otherwise. Confidence: moderate on the
date total, low on whether crypto is pooled with sports. All 49 SKIPPED rows carry amounts.

## 9. What the owner must explicitly approve

1. Re-review and release of `98fc0777f` (two source commits on the reviewed RC).
2. A disarmed deploy and production Stage 0.
3. Crypto exposure: 10 contracts a side, one market at a time, daily ETH/SOL/XRP, one
   market-day, maximum loss $7.00.
4. A crypto-lane clip of 10 (sports clip stays 2) and a crypto-lane per-market unpaired
   cap of $7 (sports cap unchanged).
5. **Either** the allowances for concurrent operation — lifetime room +$6.2257, daily stop
   +$3.50, drawdown +$0.66, combined portfolio stop $13.50 — **or** the no-allowance
   alternative (crypto alone from ≈ 02:30Z 30 Nov, only if sports lost ≤ $0.2743).
6. Touch gate OFF for the crypto lane for this probe (recommended), or ON.
7. `PMUS_COMBINED_MAX_EXPOSURE_USD=72`.
8. The arm key and the signed approval block.
