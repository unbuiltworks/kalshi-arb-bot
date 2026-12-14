# btc5m-armd2u-20261214-0330z — settlement reconciliation, replay validation, 03:40 late start

Offline, read-only analysis, done 2026-12-14. Lane service 09271601, windows 03:30 to 03:55Z (6 windows), halted 03:56:34Z.
Sources: lane `L5_BTC5M_SESSION_REPORT` (venue-confirmed orders with createTime and lastTransactTime), lane START, STEP and
SETTLE_RECON lines, public recorder a5b3695d `BTC5M_SETTLED`, and pmus-ws-evidence-recorder 71b6ea99 `PMUS_LADDER_ROWS`
and `PMUS_TRADE_ROWS`. Script: `recon_replay.py`. Output: `replay_output.txt`. Raw exports are not committed because they
carry order ids.

**Labels:** fills and costs are venue-confirmed. The winners are **DERIVED** (recorder `BTC5M_SETTLED`). The venue settle
lines were all `UNVERIFIED`, with `venue_settle` null, so every P&L figure below is **PROVISIONAL**, not realized. No
redemption credit has been source-accounted. Venue fees were 0 on all fills, every order was post-only maker, and no
rewards or rebates are counted.

## 1. Settlement reconciliation

| window | fills (orders) | UP qty | DOWN qty | cost $ | matched | residual | locked floor $ | winner (DERIVED) | own-feed outcome | P&L $ (PROVISIONAL) |
|---|---|---|---|---|---|---|---|---|---|---|
| 03:30 | 3 | 0.50 | 0.62 | 0.4728 | 0.50 | 0.12 DOWN | +0.0272 | UP | UP | +0.0272 |
| 03:35 | 2 | 0.50 | 0.50 | 0.4500 | 0.50 | 0 | +0.0500 | UP | null | +0.0500 |
| 03:40 | 1 | 0 | 0.50 | 0.0650 | 0 | 0.50 DOWN | −0.0650 | UP | UP | −0.0650 |
| 03:45 | 3 | 0.50 | 0.62 | 0.4678 | 0.50 | 0.12 DOWN | +0.0322 | UP | UP | +0.0322 |
| 03:50 | 12 | 1.10 | 1.10 | 0.9778 | 1.10 | 0 | +0.1222 | DOWN | DOWN | +0.1222 |
| 03:55 | 4 | 0.62 | 0.62 | 0.5434 | 0.62 | 0 | +0.0766 | DOWN | DOWN | +0.0766 |
| **total** | **25** | 3.22 | 3.96 | **2.9768** | 3.22 | | **+0.2432** | | | **+0.2432** |

- Five of the six windows reached Win-Win. In those five the P&L equals the floor whichever side won. The residuals in
  03:30 and 03:45 were 0.12 DOWN on UP-won markets, so they paid nothing; they cost $0.0228 and $0.0228.
- 03:40 is the only loss. It is the late-start window: DOWN filled at 0.13 and the UP completions at 0.78 and 0.85 never
  filled. The window cost $0.065.
- Split: matched-pair economics are +$0.3082 (3.22 matched shares). Residual inventory cost −$0.0650 (03:40) and −$0.0456
  in total for the two 0.12 DOWN residuals, which are already netted inside the floors above. The arithmetic matches the
  per-window `payoff_if_up_usd` / `payoff_if_down_usd` in the lane session reports.
- Own-feed `outcome_own` agrees with the recorder on all five windows where it was readable. 03:35 own was null; the lane
  separately booked `settlement_pnl 0.05000` for 03:35 in its mid-window settlement at 03:41:14.

## 2. Replay validation (Arm D fill rule at the actual live submits)

Engine: the Arm D maker-fill rule from `analysis/l5/btc5m/preopen/w0320_reconstruct.py` (branch
`dev/l5-btc5m-c8-acq-quality`, a22fd802):
- an UP bid at p fills on the first public trade with px < p, or px = p with dir=sell;
- a DOWN bid at q fills on the first UP-leg trade with px > 1−q, or px = 1−q with dir=buy.

It is driven here by each **actual** live order: side, price, venue createTime, and the live cancel time for cancelled
orders, otherwise window end. Trades come from the ws-evidence recorder, deduplicated, at tick-level timestamps.

| window | orders | fill/no-fill agree | first-fill side live / replay | pair completion live / replay | cost live / replay | P&L live / replay |
|---|---|---|---|---|---|---|
| 03:30 | 4 | 4/4 | DOWN@7.7 / DOWN@8.1 | yes / yes | 0.4728 / 0.4728 | +0.0272 / +0.0272 |
| 03:35 | 3 | 3/3 | **UP@13.7 / DOWN@17.1** | yes / yes | 0.4500 / 0.4500 | +0.0500 / +0.0500 |
| 03:40 | 3 | 3/3 | DOWN@79.8 / DOWN@79.9 | no / no | 0.0650 / 0.0650 | −0.0650 / −0.0650 |
| 03:45 | 6 | 6/6 | UP@13.2 / UP@13.3 | yes / yes | 0.4678 / 0.4678 | +0.0322 / +0.0322 |
| 03:50 | 12 | 12/12 | UP@10.8 / UP@11.4 | yes / yes | 0.9778 / 0.9778 | +0.1222 / +0.1222 |
| 03:55 | 4 | 4/4 | UP@28.7 / UP@28.8 | yes / yes | 0.5434 / 0.5434 | +0.0766 / +0.0766 |
| **total** | **32** | **32/32** (25 both filled, 7 neither) | 5/6 agree | 5/6 both | identical | **+0.2432 / +0.2432** |

Fill-time error, replay minus live, over the 25 filled orders: median +0.1 s, range −5.1 to +5.0 s. 19 of 25 are within ±0.5 s.
The outliers:
- 03:35 UP 0.34: replay +5.0 s late, which flips the first-fill side.
- 03:50 DOWN 0.31: replay −5.1 s early.
- 03:50 UP 0.26: +3.0 s.
- 03:45 DOWN 0.19: −2.1 s.

**Verdict:** conditioned on the live order path, the trade-through rule reproduced fill/no-fill, pair completion, cost and
P&L exactly on this campaign. Timing has no systematic bias (median +0.1 s): it is neither optimistic nor pessimistic.
- *Optimistic* cases (replay earlier, by up to 5 s): the rule assumes a qualifying print fills us immediately. In reality
  we sit behind queue at our price, and a print at our level with the "right" aggressor direction may fill someone ahead
  of us.
- *Pessimistic* cases (replay later, by up to 5 s): we were filled by flow the public tape did not show as a
  trade-through, for example our order matching against a crossing order before a public print at a strictly better
  price, or a print missing from the recorder's buffer (the lane's own shadow reported 1 print lost in the 03:35 window).
- The 2 s top-of-book cadence does not enter the fill decision, because fills are keyed on tick-stamped trades. It only
  affects the "book at submit" column. Orders were 0.12 to 0.50 shares, so queue depth is barely material at this size.

**Scope limit (important):** this validates the *fill model* given live decisions. It does **not** validate an
independent policy replay. The submits, reprices and cancels here were the live controller's, which reacted to live fills.
The earlier Friday failure, in which paired replay gave −2.82 against live +0.2735, was a full-policy replay. This result
does not overturn it, and it is no basis for promoting any replay arm. Six windows and n=25 fills are small. The result
supports using the trade-through rule as the fill model inside a policy replay at ≤0.5-share size; it says nothing about
larger size.

## 3. The 03:40 late start (START at 03:41:13.9 inside the process; logged 03:41:20)

Lane lines from 03:39:30 to 03:41:30:
- 03:39:30 `L5_BTC5M_CLOSE` for 03:35: clean, nothing open.
- 03:40:07 `L5_BTC5M_SETTLE_RECON_UNVERIFIED` for 03:35 (`status UNREADABLE`, own and venue settle null), then
  `L5_BTC5M_PERSISTENT_WINDOW` with `pending_count 1`, `VENUE_SETTLEMENT_NOT_SEEN`, and `reserved_usd 0.4500` still held
  for 03:35. This uses the two-unsettled allowance, so it did not block the window by itself.
- `L5_BTC5M_START.preflight_attempts`:
  1. `t_in_window_s 37.33`: **`PreflightFailed`, failed `["account_readable"]`**.
  2. `t_in_window_s 73.69`: PASSED. `L5_BTC5M_RECORDER_GATE` ok at 73.75; START ok at ~73.9 s, `transport_armed true`.
- The process's signed-call RTT summary, in the 03:40:10 `OWN_FILL_SHADOW` line, shows **`GET /v1/orders/open` max 15.04 s
  and `POST /v1/order/preview` max 15.05 s**. Every other call was ≤0.16 s. Those are two ~15 s client timeouts or stalls.
- At 03:41:14 the mid-window settlement booked 03:35 (`settlement_pnl 0.05`) and released the $0.45 reservation.

**Cause:** the first preflight did not even begin until about 37 s into the window. The start-of-window settlement
recovery for the still-unsettled 03:35 window, with its 3 settle-recon attempts, plus ~15 s signed-call stalls, used that
time. Then `account_readable` failed, most likely the stalled open-orders/account read. The retry came about 36 s later,
at 73.7 s, and passed. Net cost: the window opened at t=76 s with the UP market already at 0.83. The DOWN leg filled at
0.13, the UP completions (0.78, then 0.85) were never hit, and the window took the campaign's only loss (−$0.065).

Suggested follow-ups, not implemented and not authorized here: run the preflight before the settlement-recovery attempts,
or in parallel with them; retry an `account_readable` failure on a short backoff (a few seconds) instead of the next
~36 s cycle; and report the timeout cause in the refusal line.
