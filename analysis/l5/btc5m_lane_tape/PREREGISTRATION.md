# BTC5m lane-tape parity: pre-registration (2026-12-09, OFFLINE, before any LANE-TAPE result)

Follows `analysis/l5/btc5m_frozen_replay/` (0383c14a, pre-registration 4d4e60cb). Same frozen driver
(`git archive 7c53618e src`), same configuration, same live reference (106 orders, 36 windows, exp40 rows
e0f8d6b1). No orders, deploys, arming, limit or variable changes; Railway read-only get-logs only.

## Input tape (new)
Rebuilt from the lane's own `L5_BTC5M_STEP` logs, re-pulled 2026-12-09 for all 36 windows of C1630/C1845/C2105
(tag filter, pages <= 204 lines). Per step: logged start time, BOOK_UNUSABLE flag, binding exposure ceiling,
authenticated-WS book (bid, ask, top sizes from `depth_at_decision`) and logged p_up. Fills: the first venue-time
(`trade_time`) recorder print at side-equivalent <= limit after venue create (rule validated at 87f9c37a).

## Venue reject model (primary = LANE)
- **LANE (primary):** post-only REJECT iff, at venue create (decision + 0.45 s), the lane's latest own book
  observation at or before that time has the offer on our side <= our price, OR a venue-time recorder print in
  [create - 0.5 s, create] where a taker bought our side at side-equivalent <= our price. No recorder ladder.
- TAPE_LADDER (secondary, = 4d4e60cb rule): the recorder ladder at create instead of the lane book.
- PRINT_ONLY and NEVER reported as bounds.

## Tolerance (unchanged from 4d4e60cb; no new tolerance)
O: >= 30/36 openings (side, price, within 5.6 s). P: |sum replay - sum live| <= $0.010 AND >= 32/36 windows
within $0.002. Parity = O and P PASS on the primary (LANE input tape, logged schedule, LANE reject, 0.45 s).

## If parity passes
Run the #251 comment 7537831469 comparison (frozen baseline, queue-aware maker, selective taker, same-side
accumulation), identical limits, no forced pairing, TOUCH/STRICT bounds, measured latency; hypothetical prices
away from the lane's actual quotes have print evidence only. If it fails: STOP, list missing evidence, propose
logging-only change.
