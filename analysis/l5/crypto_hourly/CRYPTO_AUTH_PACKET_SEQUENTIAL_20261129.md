# Crypto Stage A, SEQUENTIAL — authorization request (29 Nov 2026, 13:40Z)

**Status: a request. Nothing here is authorized or armed, and production was not touched.**
This supersedes the concurrent plan in `CRYPTO_AUTH_PACKET_20261129.md`: crypto alone,
sports locked, no extra allowance, no portfolio stop.

## 1. The blocking fact

**The deployed release `4a70bb96f` cannot run crypto alone while sports is locked.** The
submission lock is account-wide: at `PMUS_TWO_SIDED_SUBMISSION_LOCK=1` the crypto lane is
refused (`submission_lock`) and its resting orders are cancelled. The only unlock is a
`window:` value, which unlocks sports too and is capped at 6 hours. And the lane sizes
inside loss room − sports stop: production reads **$0.8943** ($7.3943 − $6.50), under one
10-contract leg.

**Sequential Stage A therefore needs one more source commit, re-reviewed and released:**
`601ff91e8` on `dev/l5-crypto-final` (= deployed source `ea1be7cc0` + `601ff91e8`).

| Commit | What | Effect when unset |
|---|---|---|
| `601ff91e8` | `PMUS_CRYPTO_LANE_WINDOW=window:<start>/<end>` | none: the account lock stops both lanes as today |

With it set, the crypto lane's own maker orders — nothing else — pass the lock **only
while** the lock is `1`, the time is inside the window, and sports is flat (no open sports
order, no unpaired sports inventory in an unsettled market, no sports reservation). Then
the sports stop is not reserved against the room (sports cannot lose while locked and
flat), so the lane sees the full $7.3943. Outside the window, in any other lock state
(including a sports `window:`), or with sports not flat, crypto is refused and the lock
cancels its orders. Sports code paths are unchanged: at lock `1` sports cannot place, and
no sports variable is edited. Tests: 12 in `tests/test_pmus_durable_reservations.py`
(`test_crypto_alone_runs_while_sports_is_locked_and_flat`, `…_never_runs_beside_an_open_sports_lock`,
`…_does_not_open_until_sports_is_flat`, `…_window_ends_and_everything_is_cancelled`,
`test_sequential_room_is_the_full_room_only_while_the_lane_is_active`).

Suite on `601ff91e8`: 7,309 passed, the same 26 failures as the baseline (the known
port-collision test failed once in a concurrent run and passes alone). No image build was
run for this commit.

## 2. The reward period

**Answer: the Eastern calendar date, 05:00Z → 05:00Z (EST).** Not the programme start hour,
not the market window, not UTC midnight.

| Evidence | Finding | Level |
|---|---|---|
| Venue docs, period "Daily (per event)" | "running midnight to midnight Eastern Time" | PUBLISHED |
| Venue docs, earnings API | "Each daily entry represents rewards earned from midnight-to-midnight ET"; `date` is Eastern | PUBLISHED |
| Programme `start` across programmes | 02:00Z, 04:00Z, 05:00Z, 16:00Z, 18:00Z — each within an hour or two of its `createdAt`. `live` and `day_of` programmes carry 18:00Z starts although their periods are event-relative. 440 `daily_event` rows of several products share the 10 Nov 16:00Z start: one batch launch, 35 minutes after creation | PUBLISHED; `start` is an effective-from stamp, not a daily anchor |
| Our 145 sports rows vs each market's game start | 142 rows are dated the Eastern date of the game's start. Of the 15 games starting 00:00–05:00Z, where the UTC and Eastern dates differ, 12 are dated the Eastern date; the other 3 are late MLB games that ran past midnight Eastern and are dated the next Eastern date. **UTC dating fails 12 of 15** | PAID (sports) |
| Same rows | no market has rows on two dates; a game crossing midnight Eastern got one row, dated where it ended | PAID (sports) |

- **Confidence: high** that rows are dated in Eastern time; **moderate** that the crypto
  `daily_event` pool accrues midnight-to-midnight Eastern (published, no crypto row yet).
- **`pacing: daily_24h`, `period_s: 86400`, `pool_rate_usd_s: 0.001736`** in the production
  log are this bot's own model of the row ($150 ÷ 86,400 s), not venue fields.
- **Unverified:** whether a daily market spanning two Eastern dates gets two rows or one row
  dated where it ends (the sports pattern); whether a 16:00Z anchor exists (nothing supports
  it). The Stage A test is built to read either: R is computed per row date and for the
  whole window.

**Which hours carry which row** — market `…-1d-2026-11-29-2200z` (22:00Z 29 Nov → 22:00Z 30 Nov):

| Clock | Eastern date | Sports | Crypto |
|---|---|---|---|
| 22:00Z–05:00Z | 29 Nov (7 h) | Window B to 00:00Z (grace 02:00Z), then Window C | locked |
| 05:00Z–08:00Z | 30 Nov | Window C to 06:00Z, grace to 08:00Z | locked |
| **08:00Z–21:58:30Z** | **30 Nov (13.97 h)** | locked, flat | **Stage A** |
| 21:58:30Z–22:00Z | 30 Nov | locked | openings pulled; a completion may rest |
| 22:00Z | — | — | settlement; unpaired rides to it |
| 23:30Z | — | Window D | must be reconciled before this |

- **All of Stage A falls on one Eastern date (30 Nov): one row, up to 14 hours of our
  share-seconds.** That is the informative interval.
- **Earliest start:** 08:00Z, once sports is flat and reconciled. If Window C does not run:
  05:00Z (the start of the Eastern date); 02:00Z–05:00Z would only add a weak row on 29 Nov.
- **Latest sensible start:** 19:00Z with the touch gate off (needs about 1 hour at the
  measured 52 share-seconds an hour; 3 hours allowed); **15:00Z with the gate on** (needs
  about 7 hours at 7.4 share-seconds an hour).
- Projected row for 14 hours, per-market / shared basis: gate off $1.27 / $0.42; gate on
  $0.18 / $0.06.

## 3. Production Stage 0: what is correct now, and what proves a pass

`economics.by_market … eligible:false, reason reward_scope_unverified:allocation_unset` is
the **correct pre-arming state**. That figure is the lane's economics evaluation, which is
always computed and logged; with `PMUS_CRYPTO_RA_PROBE=1` it does not gate an opening.

**You will not see a 10-a-side would-quote in production today.** With the room at $0.8943
the lane sizes a leg to 1 contract, under the 10 minimum, so `CRYPTO_QUOTE` shows
`want: {YES: null, NO: null}` with `why` = `loss_budget` (or `block` =
`combined_cap_unset` if `PMUS_COMBINED_MAX_EXPOSURE_USD` is unset, or `submission_lock`
while the lock is 1). `CRYPTO_QUOTE` is logged only when the decision changes.

| Log | Field | Expect |
|---|---|---|
| heartbeat `crypto.arm` | `armed` / `why` | `false` / `not_armed` |
| heartbeat `crypto.feed` | `alive`, `errors`, `book_age_s`, `index_age_s` | `true`; errors not climbing; ages under 30 s |
| heartbeat `crypto.step_ms` | `mean`, `max` | about 60 / under 150 ms. **The 20 ms threshold was a sandbox number; use: mean under 150 ms and the sports heartbeat cadence unchanged** |
| `CRYPTO_SELECTED` | `program`, `window_end` | the row you quoted; `window_end` `2026-11-30T22:00:00Z` for the next market |
| `CRYPTO_FOCUS` | `slug`, `scores` | a market named and at least one score above 0 for ≥ 25% of the time (this is the qualifying measure; it does not depend on the room) |
| `CRYPTO_QUOTE` | `best`, `eligibility.pays`, `why` | `pays` true when the focus scores; `why` as above |
| `CRYPTO_STEP_ERROR` | — | none |
| `ORDER`, `place_refused_crypto` for a `cpc…` slug | — | none (the step does not call place while disarmed) |
| heartbeat `venue_requests` | signed rate | unchanged by the lane while it has no order |
| tape `crypto_tape/` | rows | one per market per 30 s |

## 4. Exact variables (sequential)

Differences from the concurrent set: **no** `PMUS_PORTFOLIO_LOSS_STOP_USD`; **add**
`PMUS_CRYPTO_LANE_WINDOW`. Sports variables are not changed; `PMUS_TWO_SIDED_SUBMISSION_LOCK`
stays `1` for the whole crypto window and `PMUS_RN1_PILOT_LOSS_USD` stays as it is.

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
PMUS_COMBINED_MAX_EXPOSURE_USD=72
PMUS_CRYPTO_LANE_WINDOW=window:2026-11-30T08:00:00Z/2026-11-30T22:00:00Z
PMUS_TWO_SIDED_SUBMISSION_LOCK=1      (unchanged; must be exactly 1 from 08:00Z to 22:00Z)
```

Arm (owner only, last): `PMUS_CRYPTO_ARM=YES` and `PMUS_CRYPTO_PILOT_APPROVAL=` the block
in §6. `PMUS_COMBINED_MAX_EXPOSURE_USD=72` = $60 sports campaign + $12 crypto, so it does not
bind Window D; it is my proposal, not an existing value.

Touch gate: the set above has it **off** for the crypto lane (recommended, §2). To keep it
on: `PMUS_CRYPTO_RA_TOUCH_GATE=1`, `"touch_gate": true`, and start by 15:00Z.

## 5. Sequence, limits, stops

1. Re-review and release `601ff91e8`; disarmed deploy; confirm §3 on the new SHA.
2. After Window C's grace (08:00Z): sports flat and reconciled — no open sports order, no
   unpaired sports inventory, no reservation, campaign meter final; lock `1`.
3. Confirm `shared_loss_room_after_sports_stop` now reads the full room (≈ $7.39 less any
   sports loss) and is **at least $7.00**. Rule: sports Windows B + C lost no more than
   room − $7.00 = **$0.3943**. If they lost more, Stage A does not run at 10 a side.
4. Arm. First five minutes: `CRYPTO_QUOTE.armed` true, the first crypto order is in the
   registry document and the watchdog's reconciliation matches the venue, no latch.
5. **Hard end:** openings pulled 21:58:30Z; the lane window closes 22:00:00Z and the lock
   cancels anything still resting; unpaired contracts ride to the 22:00Z settlement.
6. **Before Window D (23:30Z):** market resolved and its settlement price read; crypto
   meter fresh with positions checked; venue shows no crypto position and no crypto order;
   no reservation; arm key removed; loss room re-read. Window D's stop must fit the room
   that remains (room − crypto loss).

| Limit | Value |
|---|---|
| Maximum crypto loss, guaranteed by code | **$7.00**, latched |
| Size | 10 a side, one market at a time |
| Unpaired | ≤ 10 contracts and ≤ $7.00, per market and lane-wide |
| Opened | ≤ 40 contracts in the window |
| Capital | ≤ $12 |

**Stop conditions:** crypto stop tripped; any latch; `venue_inventory_mismatch` or
`venue_order_unknown`; a reservation unresolved for more than 5 minutes; signed requests
over 1.0/s or any 429; index stale more than 5 minutes; `sports_not_locked` or any
`sports_*` reason appearing (the lane stops itself).

## 6. Approval block (paste-ready)

`release_sha` must be the first 12 characters of the SHA actually deployed. On the current
release that would be `4a70bb96f1b0`, **but that release cannot run this plan (§1)**; use
the new release's SHA.

```json
{"approved_by": "<owner>", "release_sha": "<first 12 chars of the deployed SHA>", "not_before": "2026-11-30T08:00:00Z", "not_after": "2026-11-30T22:00:00Z", "assets": ["eth", "sol", "xrp"], "qty": "10", "per_market_usd": "12", "total_usd": "12", "loss_stop_usd": "7", "market_days": 1, "depth_ticks": 0, "max_markets": 3, "hard_loss_budget": true, "alloc_mode": "concentrate", "pool_allocation": {}, "payout_scope": null, "combined_max_exposure_usd": "72", "taker": false, "reward_aware": {"series": ["1d"], "allocation": "", "paid_verified": "", "probe": true, "max_unpaired_qty": "10", "depth_max": 4, "pull_s": 90.0, "open_delay_s": 60.0, "qualify_frac": "0.5", "fill_cost_usd": "0.05", "fills_per_hour": "17", "min_net_usd": "0", "jump_bps": 10.0, "jump_window_s": 10.0, "jump_pause_s": 30.0, "require_index": true, "clip": "10", "px_min": "0.30", "px_max": "0.70", "max_unpaired_usd": "7.00", "concentrate": true, "focus_dwell_s": 300.0, "focus_switch_ratio": 1.5, "reenter_s": 60.0, "window_loss_usd": "7", "day_loss_usd": "7", "adaptive": true, "total_unpaired_qty": "10", "max_opened_window": "40", "max_opened_day": "40", "per_market_unpaired_usd": "7", "touch_gate": false, "lane_window": "window:2026-11-30T08:00:00Z/2026-11-30T22:00:00Z"}}
```

## 7. Success criteria (unchanged)

A crypto row for Eastern 30 Nov within 72 h (sports rows appeared 13–40 h after the date
ended); R = row ÷ (recorded share-seconds × $150 ÷ 86,400) in 0.75–1.35 → pool per market,
0.22–0.45 → shared; maker fee $0.00; trading cost no worse than −5¢ a contract over ≥ 20
contracts; zero latch or mismatch; loss ≤ $7.00.

## 8. What the owner must explicitly approve

1. Re-review and release of `601ff91e8` (one source commit on the deployed source).
2. Crypto exposure: 10 a side, one market at a time, one market-day, maximum loss $7.00.
3. Crypto-lane clip 10 and crypto per-market unpaired cap $7 (sports values unchanged).
4. The crypto lane window `2026-11-30T08:00:00Z → 22:00:00Z` with the account lock at `1`.
5. Touch gate off for the crypto lane (recommended), or on with a start by 15:00Z.
6. `PMUS_COMBINED_MAX_EXPOSURE_USD=72`.
7. The arm key and the signed approval block.
