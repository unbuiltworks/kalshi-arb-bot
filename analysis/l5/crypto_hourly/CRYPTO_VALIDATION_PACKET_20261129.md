# Crypto validation packet, reconciled — 29 Nov 2026 (DRAFT; NOT an authorization)

Branch `dev/l5-crypto-reward-aware` (PR #250 head `2502595f3` merged in) and the integrated
branch `dev/l5-integrated-sports-crypto` (that plus sports `dev/l5-four-market` `c173371c9`).
**Nothing is deployed, armed or proposed for arming. No limit is raised. No order was
placed.** Venue-confirmed crypto fills: 0. Credited crypto rewards: $0. Every dollar figure
is MODELLED from public books; every allocation is INFERRED; nothing is PAID.

This packet reconciles with, and does not replace, the PR #250 session's
`analysis/l5/rewards/CRYPTO_VALIDATION_PACKET_20261129.md`. Where the two differ it says so.

## 1. Verdict

- **No crypto configuration is a profit case today**, daily or hourly, at any size examined.
  Same verdict as the PR #250 packet.
- **A meaningful validation does not fit the shared loss room.** $7.24 of lifetime room less
  the $6.50 sports stop leaves $0.74. The smallest validation that can tell the allocation
  bases apart (5 contracts a side) has a $3.50 worst case and needs **$2.76 more lifetime
  room**; the better one (10 a side) needs **$6.26 more**. §6 has the arithmetic. These are
  owner decisions; none is assumed.
- **Hourly stays disarmed.** It cannot break even at any size on two of the three
  allocation bases, and on the third only XRP models positive, inside its error bars, with
  ~$970 of capital and a ~$700–950 worst case per window. §4.
- **Strongest single opportunity:** a daily alt market whose book qualifies at the time.
  Which asset that is changes between samples (ETH, SOL and XRP have each led). The
  controller now picks it itself (§5); a packet cannot name it in advance.

## 2. What the other session got wrong or lacked, and what this one adds

| Point | PR #250 packet | This packet |
|---|---|---|
| Hourly programmes | "no liquidity programme; research only" | They exist: `crypto_alt_updown_1h_20261110` ($8, target 1,000, 5¢) and `crypto_btc_updown_1h_20261110` ($25, 5,000, 3¢). The row is listed ~44 min after the market opens (measured on 3 hourly rolls and the daily roll), so an early look sees none |
| Daily cutoff | 20:00Z (2 h) measured from `endDate` | `endDate` is 30 min after the fixing. Reward-aware mode uses `assetPriceTerms.windowEnd` and pulls 90 s before it |
| Pair cap | "best price" rows assume both bids at the best price | The 0.97 pair cap forces both bids about one tick back on a 1–2¢ spread; the replay here applies it |
| Allocation evidence | "whole" vs "equal", unverified | Same two (plus per-window for hourly). Our own PAID sports rows favour "whole" (§3) |
| Probe mode | "needs an explicitly authorized probe mode" | Built: `PMUS_CRYPTO_RA_PROBE`, in the signed approval, is the only thing that passes the lane's economics gate. The shared-room cap, loss stops and every cap still bind |
| Touch gate | applied | applied here too (it was missing from my 28 Nov tables; those are superseded) |

## 3. Allocation and payout qualification

**PUBLISHED**

- Programme rows: pool, target, max spread, DF 0.3, period `daily_event`, no end, no
  per-window field. The pool figure is identical across windows and across the assets of a
  programme.
- polymarket.us/rewards: "Reward pool — the total amount paid out for a time period, shared
  across the program's markets — never summed per market."
- Period label "Daily (per event)": "a per-day pool on an event … midnight to midnight ET."
- Earnings rows are one per (market, Eastern date). "Rewards under $1.00 are not paid out."
- No public earnings or leaderboard endpoint: `/v1/incentives/earnings` answers 401 without
  credentials; `statuses=closed` and `program_type=volumeProgram` return nothing for these
  markets.

**What our own PAID sports rows say** (145 distinct rows recovered, 8 Sep – 25 Nov;
`analysis/l5/sports/reward_rows_recovered_20261127.json` and the earlier recovery):

- **Rows of one cent are listed and paid.** Smallest PAID row $0.01 (21 PAID rows of $0.01);
  smallest SKIPPED row $0.01 (12 of them). Largest SKIPPED row $0.40. So the $1.00 floor is
  **not** a per-row test: 82 of 86 PAID rows are under $1.
- **PAID / SKIPPED goes mostly by date.** Dates with a recovered total of $1.00 or more were
  paid (9 Sep, 10 Sep, 14, 15, 16, 18, 22 Nov); dates under $0.90 were skipped (11–15 Sep,
  21 Nov). Exceptions: 8 Sep ($0.02, paid) and 17 Nov ($0.88 total: tennis $0.40 paid,
  esports $0.48 skipped). Recovery is incomplete (145 of at least 197 rows), so this is a
  pattern, not a rule. If the floor is tested on the account's day, a crypto row of cents is
  paid on a day sports earns over $1.
- **One market was paid far more than an equal split of its programme allows.**
  `aec-setkameua-khevse-helval-2026-11-18` was PAID $3.40 on one date; nine setkameua
  markets were PAID $5.53 that date. The table-tennis moneyline programmes are published at
  $5 (day-of, 378 markets) and $17 (live, 166 markets). An equal split of one pool across
  the programme's markets would cap a market at cents. A pool per market fits. The nine
  rows do not sum above the two pools combined ($22); they do exceed the day-of pool alone.
  Caveats: rows carry no programme id; pool sizes on 18 Nov are taken from today's rows of
  the same programme id.
- Rows first appear 13–40 hours after the Eastern date ends (median 37); rows dated 18 Nov
  were already PAID on 19 Nov.

**INFERRED for crypto**

| Basis | Support | Alt daily | Alt hourly |
|---|---|---|---|
| `shared_program_et_day` ("equal") | the rewards-page sentence | $50 a market-day | $0.11 a market-hour |
| `per_contract_et_day` ("whole") | "per event" label; our PAID table-tennis rows | $150 | $0.33 |
| `per_contract_window` | nothing published | $150 | $8.00 |

**Only a PAID crypto row can settle:** which basis applies to `daily_event` crypto
programmes; how a shared pool would be split between ETH, SOL and XRP; whether the reward
day is the Eastern date; whether an hourly market is paid for its hour or pro rata of a
day; whether the $1.00 floor is tested per row, per programme period or per account day.

## 4. Minimum viable size and capital

Replay of the lane's own quoting rule (`ra_quotes`: inside the scoring walk, pair cap 0.97,
our own size counted toward Target Size, 10-contract touch gate, unpaired cap = one clip)
over recorded books. Reward × 0.858 paid fraction, quoting the whole window. Capital =
both bids resting (q × 0.97). Worst case = one clip filled alone and settled worthless
(q × 0.95 as recorded; q × 0.70 with the proposed 0.30–0.70 price band).

### Daily (per market, per day)

Two samples bracket it: 22 Nov 03:29–03:49Z (books qualified 77%) and 28 Nov 22:00Z →
29 Nov 03:00Z (2.7 h observed; books qualified 4–8% for the alts, 68% for BTC).

| Market | q a side | Share | Reward/day "equal" | Reward/day "whole" | Capital | Worst case (band 0.70) |
|---|---|---|---|---|---|---|
| ETH | 2 | 0.02% – 0.10% | $0.01 – $0.04 | $0.03 – $0.13 | $2 | $1.40 |
| ETH | 5 | 0.06% – 0.25% | $0.03 – $0.11 | $0.08 – $0.32 | $5 | $3.50 |
| ETH | 10 | 0.11% – 0.49% | $0.05 – $0.21 | $0.14 – $0.63 | $10 | $7.00 |
| ETH | 25 | 0.26% – 1.2% | $0.11 – $0.52 | $0.33 – $1.56 | $24 | $17.50 |
| ETH | 100 | 0.80% – 4.5% | $0.34 – $1.95 | $1.03 – $5.84 | $97 | $70 |
| ETH | 500 | 2.0% – 17% | $0.86 – $7.40 | $2.57 – $22.19 | $485 | $350 |
| SOL | 10 | 0.04% – 1.1% | $0.02 – $0.45 | $0.06 – $1.35 | $10 | $7.00 |
| SOL | 100 | 0.40% – 8.7% | $0.17 – $3.74 | $0.52 – $11.23 | $97 | $70 |
| XRP | 10 | 0.01% – 0.51% | $0.01 – $0.22 | $0.02 – $0.65 | $10 | $7.00 |
| XRP | 100 | 0.13% – 3.9% | $0.06 – $1.66 | $0.17 – $4.97 | $96 | $70 |
| BTC ($400, one market) | 10 | 0.03% | $0.09 | $0.09 | $17 | $7.00 |
| BTC | 100 | 0.40% | $1.38 | $1.38 | $97 | $70 |
| BTC | 500 | 1.9% | $6.37 | $6.37 | $485 | $350 |

- **Smallest q whose daily reward reaches $1.00:**
  - "equal": ETH 50, SOL 25, XRP 100 in the good sample; **none up to 500** in the current
    one (ETH 500 → $0.86).
  - "whole": ETH 25, SOL 10, XRP 25 in the good sample; ETH 100, SOL 250, XRP over 500 in
    the current one.
  - BTC daily: 100 (current sample). BTC is not in the lane's table and is shown for
    comparison only.
- **Modelled fills, daily alts: zero in both samples** once the touch gate is applied (the
  whole market traded 47–166 contracts in the window's first hour). BTC daily: 10–23
  contracts an hour, marked +$0.19 to +$0.58 an hour (not settled; noise).
- **Daily trading cost on a settlement basis is still unmeasured.** The window
  `…-1d-2026-11-28-2200z` settles at 22:00Z on 29 Nov; the recorders run through it and the
  rerun command is in `data/pmus_crypto_rewards_20261129/MANIFEST.json`.
- **Break-even is therefore conditional.** A daily alt market trades 1,300–3,500 contracts a
  day. At q = 100, absorbing 5% of that at the hourly markets' measured −2¢ to −6¢ a
  contract costs $1.30 – $10.50 a day, against $0.34 – $1.95 ("equal") or $1.03 – $5.84
  ("whole"). **Not established on either basis; plausible only on "whole" in a qualifying
  book.** The PR #250 tables reach the same place with a different cost model (10% of the
  dear leg once a day).
- **Payout qualification:** a daily window covers two Eastern dates (7 h and 17 h), so two
  rows. If the floor is per row, each must reach $1; if per account-day (§3), cents count.

### Hourly (per market; reward and trading per day = 24 windows)

Four to five windows per asset (2000z, 2100z, 2200z on 28 Nov; 0100z, 0200z on 29 Nov),
3.1–3.3 h observed each.

| Market | q a side | Share | Seconds qualifying | Reward/day equal / whole / per-window | Trading/day (± s.e.) | Capital | Worst case per window |
|---|---|---|---|---|---|---|---|
| ETH | ≤ 500 | 0 | 0% | $0 / $0 / $0 | — | — | — |
| ETH | 1,000 | 10% | 11% | $0.22 / $0.67 / $16.01 | −$47 (± $164) | $976 | $700 – $950 |
| SOL | 1,000 | 17% | 18% | $0.36 / $1.09 / $26.18 | −$310 (± $444) | $963 | $700 – $950 |
| XRP | 1,000 | 25% | 27% | $0.56 / $1.68 / $40.21 | −$10 (± $21) | $966 | $700 – $950 |
| BTC | ≤ 2,000 | 0 | 0% | $0 | — | — | — |

- **Depth we must add ourselves:** the alt books hold 45–75 contracts within 5¢ of mid
  against a 1,000 target, so about 950 a side; BTC about 4,150 a side (not reached at 2,000).
- Doubling to 2,000 a side adds 2% of share: once we are the book, more size earns nothing.
- Even at 1,000 a side the book qualifies only 11–27% of the time: any fill leaves the
  filled side short of the target until it is topped up, and the price leaves the middle.
- **Adverse selection, 2-contract reference bid, volume-confirmed fills, settlement basis:**
  BTC −2.1¢ a contract (± 1.7¢), ETH +0.6¢ (± 2.7¢), SOL −8.6¢ (± 5.1¢), XRP −1.7¢ (± 7.7¢);
  60 s markout −1.0¢ to −2.6¢; pair completed at ≤ 0.97 in 71–81% of fills.
- **Arithmetic of the ceiling.** A 100% share all day pays a market $2.67 ("equal"),
  $8.00 ("whole") or $192 (per window). Qualifying at all needs ~$970 resting and puts
  $700–950 at risk each window.
  - "equal" and "whole": **cannot break even at any size.** The ceiling ($2.67 / $8.00 a
    day) is below the modelled trading loss of every asset ($10 – $310 a day).
  - per-window: ETH and SOL negative; **XRP alone models +$30 a day (+$40 − $10), with a
    standard error of $21 on the trading leg**, on the basis nothing published supports.
- **So: hourly works only on `per_contract_window`, only for XRP in this sample, only at
  about 1,000 contracts a side.** Not proposed. It stays disarmed.

## 5. What the controller now does (all default off)

Reused: the existing crypto lane, its feed thread, choke point, arming and economics gate.

| Flag | Default | Effect |
|---|---|---|
| `PMUS_CRYPTO_RA_CLIP` | 2 | largest crypto-lane order, separate from the sports clip. Refused (lane quotes nothing, reason names the cap) unless per-market spend, campaign spend, per-market and campaign unpaired caps, the crypto loss stops and the unpaired-contracts cap all allow it. Final gate and safety latch hold crypto-lane orders to it and everything else to the account's clip |
| `PMUS_CRYPTO_RA_PX_MIN` / `_PX_MAX` | 0.05 / 0.95 | opening bids only inside this band; bounds one clip's loss |
| `PMUS_CRYPTO_RA_MAX_UNPAIRED_QTY` / `_USD` | 4 / unset | unpaired contracts and dollars per market. The heavier side is topped up only to the cap |
| `PMUS_CRYPTO_RA_CONCENTRATE` | 0 | one market at a time: the one whose book qualifies now (our size included) and models the most; `_FOCUS_DWELL_S` 300, `_FOCUS_SWITCH_RATIO` 1.5 |
| `PMUS_CRYPTO_RA_ADAPTIVE` | 0 | inventory is accumulated past the first fill only while the net estimate is positive on the named basis, even in a probe |
| `PMUS_CRYPTO_RA_REENTER_S` | 0 | after any pull, openings return only after this long quotable without a break |
| `PMUS_CRYPTO_RA_WINDOW_LOSS_USD` / `_DAY_LOSS_USD` | 0 / 0 | per-window (latched for that market) and per-Eastern-day stops, in addition to the latched `PMUS_CRYPTO_LOSS_STOP_USD` |
| `PMUS_CRYPTO_STATUS_MIN_S` | 0 | pacing of signed order-status reads; an order is still read at once when the venue's traded count changes |
| `PMUS_CRYPTO_RA_PROBE` | 0 | the explicit evidence probe: passes the lane's economics gate; bounded by the shared room, stops and caps |

- **Quote only while the book qualifies**, counting our own size toward Target Size.
- **Completion** at the pair cap or better, never forced, never a taker.
- **At the cutoff** (90 s before `windowEnd`): openings are cancelled; a resting completion
  stays until the venue closes the market; whatever is unpaired rides to settlement. There
  is no taker path.
- **Pulls:** index jump (10 bps in 10 s on the venue's public index), venue-mid jump (the
  engine's existing thresholds), stale index, the lane's 15-minute fill cooldown.
- **From the PR #250 head, unchanged:** economics gate, period observation before quoting,
  fill cooldown, shared-room cap (`crypto_shared_room` = account loss room − sports stop).
- `src/pmus_crypto_hourly_fair.py` is not imported by any of this and is not in the image.

## 6. Shared portfolio risk budget

Inputs (owner, 29 Nov): lifetime loss room ≈ $7.24 of $75; sports campaign stop = lower of
$6.50 and the room; daily stop $10; drawdown room ≈ $12.80; cash ≈ $305.

**Rule: sports stop + crypto worst case ≤ lifetime room, ≤ daily stop, ≤ drawdown room.**
Enforced in code: the crypto lane sizes inside `loss room − sports stop`; unreadable room
is zero.

| Crypto validation | Crypto worst case | Sports stop | Sum | Lifetime room $7.24 | Daily stop $10 | Drawdown $12.80 |
|---|---|---|---|---|---|---|
| none (today) | $0 | $6.50 | $6.50 | fits | fits | fits |
| 1 contract a side, band ≤ 0.70 | $0.70 | $6.50 | $7.20 | **fits** | fits | fits |
| 2 a side | $1.40 | $6.50 | $7.90 | short $0.66 | fits | fits |
| **5 a side** | $3.50 | $6.50 | $10.00 | **short $2.76** | fits exactly | fits |
| **10 a side** | $7.00 | $6.50 | $13.50 | **short $6.26** | short $3.50 | short $0.70 |
| 25 a side | $17.50 | $6.50 | $24.00 | short $16.76 | short $14.00 | short $11.20 |

- **What fits today:** 1 contract a side. Its predicted rows are $0.00–$0.02 a day on either
  basis: they cannot tell the bases apart. It would only show whether a crypto row exists
  and what a maker fill is charged.
- **Smallest validation that can separate the bases:** 5 a side (predicted ETH rows
  $0.03–$0.11 "equal" against $0.08–$0.32 "whole"). Needs lifetime room of $10.00: **$2.76
  more than exists**, or a sports stop of $3.74 instead of $6.50.
- **Recommended validation size:** 10 a side (rows $0.05–$0.21 against $0.14–$0.63). Needs
  **$6.26 more lifetime room, $3.50 more daily stop and $0.70 more drawdown room** beside a
  $6.50 sports stop — or run it on a day with no sports campaign, where it needs none of
  the three ($7.00 against $7.24).
- Capital is not the constraint: $10–$25 resting against $305 cash.
- Existing order caps it would also need: per-market spend $12 holds 10 a side ($9.70);
  per-market unpaired must allow $7.00 (the code default is $3; the production value was
  not read); aggregate unpaired $10 holds it; campaign spend $60 holds it.

## 7. Staged validation (design only)

**Stage 0 — disarmed observation, zero risk, no decision needed beyond deploying a disarmed
SHA.** `PMUS_CRYPTO_REWARDS=1`, `PMUS_CRYPTO_RA=1`, `PMUS_CRYPTO_RA_CONCENTRATE=1`, no arm
key. One full daily window. Measures over 24 h what three samples only sketch.

- Pass to Stage A: the focus market qualified ≥ 25% of the window; `crypto.step_ms.max`
  under 20 ms; feed and index ages under 30 s for ≥ 99% of passes; zero
  `CRYPTO_STEP_ERROR`; sports heartbeat cadence unchanged.

**Stage A — calibration probe, one daily alt market at a time, one market-day.**

Window: market `cpc{eth|sol|xrp}-…-updown-1d-<date>-2200z`. Opens 22:00Z; programme row
listed ≈ 22:44Z; the lane observes 30 min; first quote ≈ 23:15Z; openings pulled 21:58:30Z
next day. Reward dates: 23:15Z–05:00Z (5.75 h) on the first Eastern date, 05:00Z–21:58Z
(17 h) on the second.

```
PMUS_CRYPTO_REWARDS=1                 PMUS_CRYPTO_RA=1
PMUS_CRYPTO_RA_SERIES=1d              PMUS_CRYPTO_RA_PROBE=1
PMUS_CRYPTO_RA_CONCENTRATE=1          PMUS_CRYPTO_RA_ADAPTIVE=1
PMUS_CRYPTO_RA_CLIP=<q>               PMUS_CRYPTO_QTY=<q>          PMUS_CRYPTO_MIN_QTY=<q>
PMUS_CRYPTO_RA_MAX_UNPAIRED_QTY=<q>   PMUS_CRYPTO_RA_MAX_UNPAIRED_USD=<0.70 x q>
PMUS_CRYPTO_RA_PX_MIN=0.30            PMUS_CRYPTO_RA_PX_MAX=0.70
PMUS_CRYPTO_RA_WINDOW_LOSS_USD=<0.70 x q>   PMUS_CRYPTO_RA_DAY_LOSS_USD=<0.70 x q>
PMUS_CRYPTO_LOSS_STOP_USD=<0.70 x q>  PMUS_CRYPTO_HARD_LOSS_BUDGET=1
PMUS_CRYPTO_RA_REENTER_S=60           PMUS_CRYPTO_STATUS_MIN_S=30
PMUS_CRYPTO_RA_PULL_S=90              PMUS_CRYPTO_RA_OPEN_DELAY_S=60
PMUS_CRYPTO_RA_JUMP_BPS=10            PMUS_CRYPTO_RA_REQUIRE_INDEX=1
PMUS_CRYPTO_DEPTH_TICKS=0             PMUS_CRYPTO_MAX_MARKETS=3    PMUS_CRYPTO_MARKET_DAYS=1
PMUS_CRYPTO_MAX_OPEN_ORDERS=2         PMUS_CRYPTO_PER_MARKET_USD=12  PMUS_CRYPTO_TOTAL_USD=12
PMUS_CRYPTO_ALLOC_MODE=concentrate    PMUS_CRYPTO_RA_ALLOCATION=   (empty: nothing credited)
PMUS_COMBINED_MAX_EXPOSURE_USD=<owner>
PMUS_CRYPTO_ARM=YES + PMUS_CRYPTO_PILOT_APPROVAL=<signed, repeating all of the above>   (owner only)
```

`<q>` is the owner's choice from §6: 1 fits today; 5 and 10 need the stated allowance.
`MAX_MARKETS=3` lets the controller watch all three; it opens in one.

| Measured | How | Pass | Fail / stop |
|---|---|---|---|
| A crypto row exists | earnings rows naming the market, by 72 h after each Eastern date | a row for each date quoted ≥ 4 h | no row by 72 h: crypto is not being scored for us; stop |
| Allocation basis | R = row ÷ (recorded share-seconds × $150 ÷ 86,400) | R in 0.75–1.35 → "whole"; 0.22–0.45 → "equal" | anything else: unresolved; one repeat day, then stop |
| Floor scope | row status vs its amount and that day's sports total | PAID under $1 on a day sports paid ≥ $1 → account-day | SKIPPED under $1 on such a day → per row or per programme |
| Maker fee | venue fill rows | $0.00 on every fill | any non-zero fee: stop |
| Trading cost | settled result ÷ contracts filled | ≥ −5¢ a contract over ≥ 20 contracts | under 20 contracts: no conclusion; worse than −5¢: do not scale |
| Safety | logs | zero latch, zero `venue_inventory_mismatch`, zero order above the clip, crypto stop not tripped | any one: stop |
| Request budget | heartbeat `venue_requests` | signed total ≤ 1.0/s, zero 429 | over budget or any 429: raise `STATUS_MIN_S`, else stop |

Expected, Stage A at 10 a side, one day: reward $0.05–$0.63; trading result unmeasured,
bounded at −$7.00; capital $10–$12.

**Stage B — scale to the smallest q whose row reaches $1 on the basis Stage A found.** Only
if all of: basis identified; crypto rows PAID ≥ 80% by value; (PAID reward − settled trading
loss) ≥ $0 over ≥ 3 market-days; trading cost no worse than −5¢ a contract on ≥ 60
contracts. Sizes and capital from §4 (ETH 25–100 on "whole": $24–$97 resting, $17.50–$70
worst case). Stage B needs its own packet and its own room.

**Hourly:** no stage proposed. Reopen if an hourly book is seen qualifying without us, or a
PAID daily row establishes a per-window basis.

## 8. Running beside sports (same service)

| Concern | In code | Test |
|---|---|---|
| Submission lock | account-wide: cancels and refuses both lanes | `test_global_protections_still_bind`, `test_the_sports_submission_lock_withdraws_and_refuses_crypto` |
| Emergency halt | `shared_halt` blocks crypto openings; the campaign path cancels everything | `test_an_emergency_halt_stops_both_lanes` |
| Slots | crypto holds no sports slot; sports markets do not count toward `PMUS_CRYPTO_MAX_MARKETS` | `test_crypto_and_sports_hold_separate_slots` |
| Loss gates | daily halt covers both lanes; crypto has its own latched, per-day and per-window stops; crypto sizes inside room − sports stop | `test_the_probe_is_still_bounded_by_the_shared_loss_room`, `test_per_day_…`, `test_per_window_…` |
| Clip and latch | sports orders held to the account's clip even when the crypto clip is larger | `test_a_sports_order_above_the_account_clip_still_trips_the_latch` |
| Reconciliation | the crypto lane answers for crypto markets; an unknown venue order there stops crypto only | `test_an_unknown_venue_order_on_a_crypto_market_stops_only_crypto` |
| Watchdog registry | every crypto order listed, at the larger clip too | `test_the_registry_lists_every_crypto_order_at_the_larger_clip` |
| Signed-request budget | sports at four markets ≈ 0.8/s of 1/s. Two resting crypto orders read every 5 s pass add 0.40/s (measured in-process): over budget. Paced at 15 s: 0.13/s; at the proposed 30 s: ≈ 0.07/s plus one read per order per venue trade | `test_status_reads_are_paced_inside_the_shared_request_budget`, `test_a_paced_lane_still_sees_a_fill` |
| Engine loop | crypto reads public data on its own thread; the loop only reads a cache | existing PR #250 tests |

Not measured in production: the real signed-request rate with both lanes live, and the
watchdog service's own handling of crypto orders (only the registry document is tested).

## 9. Attribution

Crypto is reported apart from sports: `CRYPTO_PNL.attribution` and heartbeat
`crypto.attribution` by series (`1d`, `1h`) — fills, contracts, cost, pairs, pair edge,
residual, settled residual result, modelled maker fees, modelled reward, and venue reward
rows split paid / awaiting / skipped. `CRYPTO_QUOTE.reward_aware` carries the estimate
under all three bases with its evidence level. Only a PAID row is reward money.

## 10. Tests and image

| | Passed | Failed |
|---|---|---|
| Baseline `0ae288cf5` | 6,409 | 26 |
| `dev/l5-crypto-reward-aware` | 6,634 | the same 26 |
| `dev/l5-integrated-sports-crypto` | 6,877 | the same 26 |

Image (integrated branch): clean no-cache build; 72 of 72 copied modules import with no
network; lane and reward-aware mode off by default; `pmus_crypto_hourly_fair` absent.

Merge notes: `dev/l5-four-market` conflicted in `src/pmus_sports_two_sided.py` at three
places. Resolved so crypto stays out of the sports slate — `live_sports` keeps the new
events cache but no longer appends crypto targets, and `guard_tracked` and the live-first
bound count sports markets only.

## 11. Owner decisions required (none assumed)

1. Whether to run Stage 0 (disarmed observation) on the next release. No risk.
2. Stage A size: 1 (fits), 5 (+$2.76 lifetime room or a $3.74 sports stop) or 10 (+$6.26
   lifetime, +$3.50 daily stop, +$0.70 drawdown — or a day without a sports campaign).
3. Per-market unpaired cap high enough for one clip at 0.70 ($3.50 at 5, $7.00 at 10).
4. Whether the 10-contract touch gate should apply to crypto. With it, the alt dailies were
   quotable 4–8% of the current window; it is a sports protection against joining dust.
5. Whether a crypto clip above the sports clip is acceptable at all (the gate and latch
   change is default-inert at 2).
6. The combined exposure ceiling and the signed approval.
7. For the sports owner: the rewards page says pools are shared across a programme's
   markets; our PAID rows say otherwise. The `contract_period` scope stands on the rows.
