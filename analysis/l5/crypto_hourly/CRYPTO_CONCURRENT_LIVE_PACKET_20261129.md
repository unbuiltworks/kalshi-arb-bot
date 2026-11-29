# Crypto concurrent with sports: live packet (29 Nov 2026)

Dev analysis only. Nothing here is authorized, armed or deployed. No orders were placed. Every reads
was a keyless public GET to `gateway.polymarket.us`, taken 2026-11-29 about 15:00Z. All dollar figures
are MODELLED or *estimate*. None of them is realized.
Branch `dev/l5-crypto-concurrent`, based on `9064f4b63`. Scripts: `concurrent_discovery_programs.py`
and `concurrent_discovery_books.py`, both in this directory.

## Answer

- **No crypto allowance of $3, $7 or $15 is economically viable on a conservative basis.**
  - The only family the lane can trade is daily Up/Down for ETH, SOL and XRP. None of its books
    qualifies on its own right now.
  - The families that do qualify (BTC strike and range ladders) pay well under the $1 floor at any
    size inside $15.
  - The families with large pools and empty books (alt strike and range) need about 500 contracts a
    side.
- **The only defensible step is a validation at $7 (10 a side), run concurrently.** It buys
  information on two open questions: which pool basis the venue uses, and whether the floor is
  read on the family × date total. It does not buy money.
  - If the owner wants no limit increases, the next-best choice is $3. Its row cannot clear the
    floor on any basis, so it measures fills and markouts only.
- **The new ranking (`PMUS_CRYPTO_RA_NET_RANK=1`) answers "no" on its own today.**
  - It uses the measured cost bound already in the packets: $0.05 a fill at 17 fills an hour, which
    is $0.85 an hour.
  - Every market's net score is ≤ 0, so no focus is chosen and no opening is placed.
  - For a validation run, leave it at 0 (probe mode), as the earlier packets do.

## 1. Discovery: crypto families on the US venue

Source: `/v1/events` paged, 4,800 events, then `/v1/incentives?symbols=…` and `/v1/markets/<slug>/book`.
"Depth" is the median contracts within the programme's max spread of mid, over markets with mid
between 0.10 and 0.90. The family has its own target.

| Family (per asset) | Markets BTC/ETH/SOL/XRP | Programme (pool $/period, target, max spread, discount) | Depth vs target now |
|---|---|---|---|
| updown-5m, updown-15m | 1 live each | **none** | BTC 1.6k–4.9k, alts 1–400 (no programme) |
| updown-1h | 1 live each | **none** | (hourly packet: not viable) |
| range/strike hourly | 122+121 / 68+67 / 18+17 / 12+11 | **none** | – |
| **updown-1d** | 1 each | BTC $400 daily_event, 10,000, 0.03, 0.3; alts $150, 2,000, 0.05, 0.3 | BTC 11.5k ✔; ETH 314 ✘; SOL no two-sided mid; XRP 0.05 ✘ |
| strike-daily (Above) | 59 / 27 / 27 / 9 | BTC $500, 1,500, 0.05, 0.4; alts $175, 500, 0.05, 0.4 | BTC ~1.8k ✔ (min 315); alts **0** ✘ |
| range-daily | 60 / 28 / 28 / 10 | BTC $300, 1,000, 0.05, 0.4; alts $110, 500 | BTC 1.9k/503 partly ✔; alts **0** ✘ |
| strike-weekly | 87 / 77 / 71 / 21 | BTC $400, 1,500, 0.06, 0.5; alts $150, 500 | BTC 6.7k ✔; ETH 5.9k ✔; SOL/XRP 0 ✘ |
| range-weekly | 88 / 78 / 72 / 22 | BTC $250, 1,000, 0.06, 0.5; alts $90, 500 | mostly 0 near the money |
| hit weekly / monthly | 16 each | BTC $150 / $60, 1,000; alts $60 / $25, 500 | sparse |
| `btc` (legacy) | 46 | $400 daily, 15,000, no max spread, 0.3 | ~300 ✘ |

- Every programme is `programType: liquidityProgram`.
- **No fee rebate, volume or fill incentive field exists in any row.** The fields are programId,
  start, rewardPool, status, discountFactor, targetSize, period and maxSpread.
- Markets carry `feeCoefficient`. No `volume24hr` field is exposed on the public market or event
  rows.
- **Market Maker Program: not verified.**
  - No public endpoint or field names an MM programme, its eligibility, series volume requirements
    or rebates.
  - I did not find a public docs page that confirms one.
  - Treat it as unknown. Do not plan on it.
- Alt strike/range books within the spread are empty, so we would have to supply the whole target
  (≥ 500 contracts a side) to qualify. At $0.05–0.95 a contract that is $250 or more of resting
  size, far outside $15.
- BTC families qualify on their own. With 10–21 a side, our share is about 0.7–1.4% of
  1,500–10,000. For example, BTC strike-daily works out to $500 ÷ 59 × 1.4% ≈ $0.12 a day per
  market on the per-market basis. That is under the floor. BTC is also not tradable by this lane:
  its `ASSET_PREFIX` is eth/sol/xrp updown-1d only.

## 2. What changed in code (default off)

- **`src/pmus_crypto_rewards.py`** adds:
  - `RA_NET_RANK`, set by `PMUS_CRYPTO_RA_NET_RANK`, default 0;
  - `RA_RANK_FLOOR_BUFFER_USD`, default 0.25;
  - `family_of()`, `ra_cost_per_hour()` and `ra_rank()`.
  - The score is the modelled reward per hour, counted only when that family × Eastern-date
    projection (accrued + best rate × payable hours left) reaches $1.25, **minus** the cost upper
    bound `RA_FILLS_PER_HOUR × RA_FILL_COST_USD`.
  - An unknown cost ranks nothing (fail closed). A book that does not qualify is never a candidate.
- **`src/pmus_sports_two_sided.py`**:
  - `crypto_ra_focus` re-scores only when the flag is on, through `Engine.crypto_ra_net_scores`.
  - That step is pure arithmetic over the cached-book scores, with no venue request. The feed
    thread stays the only crypto I/O.
  - Payable hours = min(time to Eastern midnight, time to the window end).
- **Not changed:**
  - Tradability is not widened to strike/range families. Discovery shows no economic case for it.
  - The existing asymmetric logic still applies: adaptive extension and `ra_extend_ok`.
  - Pairing is not forced. Completion still happens only at or under `PMUS_CRYPTO_COMPLETE_MAX_PAIR`,
    and only as a maker.
- **Tests:** `tests/test_pmus_crypto_net_rank.py`, 9 tests, all pass. Full suite: 26 failed /
  7,546 passed. The failure set is identical to `fb_f.txt` (parity).
- **Flag-off equivalence against `9064f4b63`:** the digests are identical in two runs.
  - 4 slots with pause-depth and rotation: log `95d8b1d26933b3d8`, book `09ff11bd2fa32a9e`.
  - 2 slots with rotation firing and safety: log `c8ff3637bda96648`, book `465d4e05d4a6058a`.
- **Clean image** built from `git archive HEAD`: 79/79 `src` modules import with
  `--network none`, and `RA_NET_RANK` reads False.

## 3. Allowances beside sports $6.50

Basis:

- Crypto maximum loss = 0.70 × size: band ≤ 0.70, hard budget latched.
- Concurrent hours on the owner's desired schedule for 30 Nov run from 04:00 to 24:00 ET, which is
  20 h on one Eastern date.
- Rows are scaled from the Stage 0 measurement at 10 a side: a 17-h row of $1.27 per-market and
  $0.42 shared, touch gate off. That measurement assumed qualifying books. **Today ETH's book is at
  314 of 2,000, so the qualifying fraction may be far lower.**
- Cost *estimate*: 5 contracts an hour at 10 a side, scaled by size, at −1¢ to −3¢ a contract.
  The conservative measured bound is 17 an hour at 5¢.

| Crypto allowance | Size/side | 20-h row per-market / shared | Clears $1 floor (family × date)? | Trading cost est. (1–3¢ / 5¢×17 bound) | Net, conservative |
|---|---|---|---|---|---|
| $3 | 4 | $0.60 / $0.20 | no / no | $0.40–1.20 / $6.80 | < 0 (row unpaid) |
| $7 | 10 | $1.49 / $0.49 | per-market only / no | $1.00–3.00 / $17 | −$1.51 to +$0.49 per-market; < 0 shared |
| $15 | 21 | $3.14 / $1.04 | per-market / just $1, not $1.25 | $2.10–6.30 / $35.70 | −$3.16 to +$1.04 per-market; < 0 shared |

- **Information value is highest at $7.** It is the smallest size whose per-market row clears the
  floor, so a paid row distinguishes per-market from shared and confirms the family × date floor.
  - $3 measures only fills and markouts.
  - $15 roughly doubles the risk for the same answer.
- **Exact limit changes.** The portfolio stop is `PMUS_PORTFOLIO_LOSS_STOP_USD = 6.50 + crypto`.

| Allowance | Lifetime room (now $7.39 of $75) | Daily stop (now $10) | Drawdown room (now $12.96) | `PMUS_PORTFOLIO_LOSS_STOP_USD` |
|---|---|---|---|---|
| $3 | needs $9.50 → **+$2.11** | $9.50 fits, no change | fits, no change | 9.50 |
| $7 | needs $13.50 → **+$6.11** | **+$3.50** → $13.50 | **+$0.54** → $13.50 | 13.50 |
| $15 | needs $21.50 → **+$14.11** | **+$11.50** → $21.50 | **+$8.54** → $21.50 | 21.50 |

  Every change is an owner decision. This branch weakens no limit.

## 4. Concurrent mode: independently enforced limits (integrated tree)

- **`PMUS_CRYPTO_LANE_WINDOW` stays UNSET.** That makes the run concurrent: the crypto lane
  follows the account lock, `crypto_lane_permit` returns None when unset, and crypto opens inside
  sports windows.
  - The sequential "sports_not_locked" plan applies only when a lane window is set. It is not
    used here.
- **Each lane keeps its own stop:**
  - The sports campaign stop counts sports only.
  - The crypto lane has `PMUS_CRYPTO_LOSS_STOP_USD` (latched) plus `PMUS_CRYPTO_HARD_LOSS_BUDGET=1`.
  - The portfolio stop holds the combined figure. Sports worst case + crypto worst case + the next
    order never passes it, and reserved/uncertain crypto orders count through the durable
    reservations.
- **Window boundary:**
  - Changing the sports lock restarts the service.
  - On SIGTERM every own open order is cancelled by exact id, crypto included (`on_sigterm`). The
    lock pass also cancels by id any order the lock forbids.
  - Crypto inventory persists in the saved book.
  - **A crypto completion is NOT exempt from the new-exposure lock.** Only `two_sided_complete` is
    exempt. So during `window_completions_only` grace and between windows, an unpaired crypto leg
    simply waits.
  - In the next window it is completed patiently as a maker at or under the pair cap, or it
    settles. Its worst case stays inside the latched crypto stop and the portfolio stop for the
    whole gap.
  - No taker flattening, ever.
- **Crypto stays off the sports loop:** books, index and specs come from the feed thread cache, and
  the ranking adds no request.

## 5. Variables for the $7 concurrent validation (diff from the sequential Stage A set)

```
PMUS_CRYPTO_LANE_WINDOW=                 (unset: concurrent)
PMUS_PORTFOLIO_LOSS_STOP_USD=13.50
PMUS_CRYPTO_LOSS_STOP_USD=7
PMUS_CRYPTO_RA_DAY_LOSS_USD=7
PMUS_CRYPTO_RA_WINDOW_LOSS_USD=7
PMUS_CRYPTO_QTY=10  PMUS_CRYPTO_RA_CLIP=10  PMUS_CRYPTO_MIN_QTY=10
PMUS_CRYPTO_RA_TOUCH_GATE=0
PMUS_CRYPTO_RA_PROBE=1
PMUS_CRYPTO_RA_NET_RANK=0                (1 would correctly refuse every opening today)
PMUS_COMBINED_MAX_EXPOSURE_USD=72
(all other Stage A values unchanged; sports allowance 6.50 unchanged)
Owner limit edits: lifetime +6.11, daily stop -> 13.50, drawdown -> 13.50
```

For the $3 variant, use size 4, stops 3, portfolio 9.50, and only the lifetime +$2.11 edit.

## 6. Timing, worst case, stops, success

- **Earliest feasible start:**
  - Today's first sports window, 17:00Z, if the owner authorizes the 17:00Z–05:00Z windows.
  - Otherwise 18:00Z, inside 18:00Z–00:00Z.
  - The image must first be released from this branch or a successor, and the owner limit edits
    must be live.
  - The desired 30 Nov schedule (04:00–24:00 ET, which is 09:00Z–05:00Z 1 Dec) gives one full
    Eastern-date row.
- **Worst case:** crypto −$7.00 (latched) + sports −$6.50 = **−$13.50**, held by
  `PMUS_PORTFOLIO_LOSS_STOP_USD`. The $3 variant's worst case is −$9.50.
- **Stop conditions:**
  - any latched loss stop (crypto, sports or portfolio);
  - the daily stop;
  - safety latch;
  - an index jump or stale index pauses openings;
  - window end;
  - a crypto order seen on the sports loop path (a code defect, so stop);
  - any taker fill (a defect).
- **Success criteria:**
  - zero limit breaches and zero taker orders;
  - every resting crypto order cancelled by id at each boundary (log `cancel` ids = open ids);
  - the reward row for the Eastern date appears with its amount (PAID or SKIPPED, both are
    evidence for the basis);
  - settlement-only realized P&L recorded per lane;
  - sports fills not reduced compared with a sports-only window.

## 7. Paste-ready approval block (owner fills in; not approved)

```
I, the owner, approve a CONCURRENT crypto validation on release <SHA>:
 crypto allowance $7 (10/side, ETH/SOL/XRP updown-1d, maker-only, completion <= pair cap),
 sports allowance $6.50 unchanged, PMUS_PORTFOLIO_LOSS_STOP_USD=13.50,
 lifetime limit raised by $6.11, daily stop 13.50, drawdown 13.50,
 windows: <list UTC windows>, PMUS_CRYPTO_LANE_WINDOW unset.
 This is a validation for information; expected money ~0 or negative.
 No automatic relaunch after a latched stop.  Signed: ____  Date/time UTC: ____
```

## 8. Incentive accounting reconciliation (`origin/dev/l5-incentive-evidence`, f4711cda5)

- The owner's branch adds `src/l5_incentive_evidence.py`: conservative offline incentive
  accounting with deduplication and maker-share scenarios.
- It is compatible with this branch. Both keep incentives separate from trading P&L, credit
  nothing until it is paid, and take the lower bound.
- Our `ra_rank` is a ranking only. Its amounts should be booked through that module's
  deduplicated evidence once rows are paid.
- `realized_net` adds only `venue_confirmed` credits once per `payment_id` (an id seen twice with different contents raises), on top of trading P&L that already includes fees. It knows kinds liquidity / volume / fill / maker_rebate / taker_refund. The venue's public rows show **liquidity only** today. `required_maker_notional(other, share)` is the same arithmetic as the target-share figure in §1. No conflicting definitions were found. The module is not imported here.
