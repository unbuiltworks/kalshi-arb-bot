# Friday reference: is the opening quote adversely selected?

Campaign `btc5m-campaign-20261204-1505z`, 24 windows, 15:05-17:05Z 2026-12-04. Offline and descriptive.
Script: `opening_selection.py` (reads only `data/steps.csv`, `data/fills.csv`, `data/windows.csv`).
Outputs: `data/opening_selection.csv`, `data/opening_selection.json`.

**Status of the claim: HYPOTHESIS, described, not tested.** Nothing here is fitted, no threshold is
proposed, and the settled winner is not an input anywhere. Settled net is venue-confirmed and is used
only to label the outcome group. Everything else is reconstructed from the lane's own step records.

## 1. What the 24 openings show

- **Before the fill, the three outcome groups are not visibly different** in any field the step record
  holds: limit, spread, quote distance, displayed depth, top-of-book imbalance, immediate completion
  cost, or quote-to-fill time. Every range overlaps almost completely (section 3).
- **After the fill, the never-paired windows are different.** In all 5 the own-side mid was 4.5 to 11.5
  ticks below our limit at the first step after the fill (2.4 to 6.0 s later) and kept falling. But 5 of
  the 13 paired winners were also below the limit at that step, so a drop at the first step does not
  identify a never-paired window.
- **Across all 24 there is no average adverse drift at the first step after the fill**: median mid
  minus limit is +0.25 ticks, and 11 of 24 are below the limit. A bid-side fill with no information in
  it would sit at +0.5 to +1 tick. What exists is a tail of 5 windows with a fast move against the
  filled side, not a systematic one.
- **The post-fill contrast is partly circular.** A window fails to pair when the opposite side never
  gets cheap, which is the same thing as the filled side falling. It describes the never-paired
  windows; it does not explain them.
- n = 5 / 6 / 13. **All three groups are too small to support any inference**, and the never-paired
  group in particular (4 losers and 1 winner, 1640z) cannot carry a threshold or a filter.

## 2. Per-opening table

"Opening" is the first fill of the window. All 24 were maker fills. Prices are for the filled side;
the lane records only the YES top of book, so the DOWN side is its complement (DOWN bid = 1 - YES ask,
with the YES ask size). One tick = $0.01. Moves are signed for the filled side: negative = it got
cheaper. Groups: NEVER_PAIRED = no matched quantity by the end of the window; PAIRED_LOSER /
PAIRED_WINNER by sign of settled net.

| Window | Side @ limit | Spread (ticks) | Limit vs bid / ask / mid (ticks) | Step stamp to venue insert (s) | Prior steps | Move since prev step (ticks / s) | 5 s / 15 s / 30 s move (ticks) | Own bid / ask shares | Bid share of top | Taker pair cost at insert (fee 0 / 0.11) | Quote-to-fill (s) | Mid minus limit at next 3 steps (ticks @ s after fill) | Fills | Group | Settled net |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1505z | UP 0.21 | 1 | 0 / 1 / -0.5 | 1.27 | 0 | NA / NA | NA / NA / NA | 15.0000 / 1151.0000 | 0.013 | 1.0000 / 1.0182 | 1.377 | 1.5 @ 5.2; 2.5 @ 12.2; -0.5 @ 17.7 | 15 | PAIRED_LOSER | -0.0098 |
| 1510z | UP 0.41 | 2 | 0 / 2 / -1 | 3.45 | 0 | NA / NA | NA / NA / NA | 426.8400 / 275.9200 | 0.607 | 1.0000 / 1.0266 | 2.306 | 3.5 @ 4.2; -12.5 @ 9.7; -3.5 @ 17.1 | 25 | PAIRED_WINNER | 0.0247 |
| 1515z | UP 0.97 | 1 | 0 / 1 / -0.5 | 0.36 | 5 | -1 / 10.5 | -1 / 4 / 19 | 1273.8600 / 541.9100 | 0.702 | 1.0000 / 1.0032 | 0.209 | 1.5 @ 6.1 | 3 | PAIRED_LOSER | -0.0021 |
| 1520z | UP 0.48 | 1 | 0 / 1 / -0.5 | 0.45 | 1 | 4 / 9.3 | 4 / NA / NA | 250.0000 / 283.1500 | 0.469 | 1.0000 / 1.0275 | 0.131 | -10.5 @ 6.4; -12.5 @ 12.1; -17.5 @ 17.6 | 11 | PAIRED_WINNER | 0.0510 |
| 1525z | UP 0.34 | 1 | 0 / 1 / -0.5 | 0.34 | 2 | 10.5 / 5.4 | 10.5 / NA / NA | 1129.6900 / 311.8800 | 0.784 | 1.0000 / 1.0247 | 2.231 | 0.5 @ 4.3; 6.5 @ 9.7; 11.5 @ 16.6 | 12 | PAIRED_LOSER | -0.0089 |
| 1530z | UP 0.38 | 1 | 0 / 1 / -0.5 | 3.47 | 0 | NA / NA | NA / NA / NA | 301.8400 / 68.5400 | 0.815 | 1.0000 / 1.0259 | 0.819 | -7.5 @ 5.8; -10 @ 11.3; -13.5 @ 16.6 | 2 | PAIRED_WINNER | 0.0032 |
| 1535z | UP 0.70 | 1 | 0 / 1 / -0.5 | 8.89 | 0 | NA / NA | NA / NA / NA | 1211.0000 / 10.0000 | 0.992 | 1.0000 / 1.0231 | 4.127 | 2.5 @ 2.3; 8.5 @ 8.2; 9.5 @ 15.2 | 5 | PAIRED_WINNER | 0.0014 |
| 1540z | UP 0.48 | 1 | 0 / 1 / -0.5 | 0.39 | 2 | 3 / 5.3 | 3 / NA / NA | 15.4200 / 438.0000 | 0.034 | 1.0000 / 1.0275 | 0.117 | 0 @ 6.4; 8.5 @ 13.8; 14 @ 20.8 | 21 | PAIRED_WINNER | 0.0133 |
| 1545z | UP 0.64 | 1 | 0 / 1 / -0.5 | 3.41 | 0 | NA / NA | NA / NA / NA | 313.6000 / 8.0000 | 0.975 | 1.0000 / 1.0253 | 1.029 | -11.5 @ 5.5; -19 @ 10.8; -22.5 @ 16.7 | 1 | NEVER_PAIRED | -0.0448 |
| 1550z | DOWN 0.51 | 1 | 0 / 1 / -0.5 | 1.84 | 2 | -10 / 5.3 | -10 / NA / NA | 231.9000 / 430.0000 | 0.35 | 1.0000 / 1.0275 | 2.618 | -4.5 @ 2.4; -7.5 @ 8.3; -14.5 @ 13.5 | 1 | NEVER_PAIRED | -0.0459 |
| 1555z | UP 0.55 | 1 | 0 / 1 / -0.5 | 2.8 | 0 | NA / NA | NA / NA / NA | 835.4400 / 32.5000 | 0.963 | 1.0000 / 1.0272 | 0.527 | 11.5 @ 6; 25.5 @ 13.1; 21.5 @ 19.7 | 15 | PAIRED_WINNER | 0.0010 |
| 1600z | UP 0.42 | 2 | 0 / 2 / -1 | 3.44 | 0 | NA / NA | NA / NA / NA | 460.2600 / 346.0000 | 0.571 | 1.0000 / 1.0268 | 0.114 | 5.5 @ 6.4; 9 @ 13.4; 9.5 @ 19.9 | 10 | PAIRED_WINNER | 0.0012 |
| 1605z | UP 0.65 | 1 | 0 / 1 / -0.5 | 2.75 | 0 | NA / NA | NA / NA / NA | 1101.8400 / 1.0000 | 0.999 | 1.0000 / 1.0250 | 0.073 | -0.5 @ 6.5; -14.5 @ 13.5; -24.5 @ 20 | 9 | PAIRED_WINNER | 0.0278 |
| 1610z | UP 0.60 | 2 | 0 / 2 / -1 | 2.13 | 0 | NA / NA | NA / NA / NA | 190.9200 / 385.0000 | 0.332 | 1.0000 / 1.0264 | 0.236 | -6.5 @ 6.3; 37.5 @ 179.4; 38.5 @ 184.8 | 3 | PAIRED_WINNER | 0.0270 |
| 1615z | UP 0.29 | 1 | 0 / 1 / -0.5 | 0.36 | 2 | -1.5 / 5.4 | -1.5 / NA / NA | 103.5100 / 969.5600 | 0.096 | 1.0000 / 1.0226 | 0.201 | 9.5 @ 6.4; 9 @ 12.3; 11.5 @ 17.7 | 3 | PAIRED_LOSER | -0.0104 |
| 1620z | UP 0.52 | 2 | 0 / 2 / -1 | 2.85 | 0 | NA / NA | NA / NA / NA | 528.9400 / 158.8900 | 0.769 | 1.0000 / 1.0275 | 0.622 | -9.5 @ 6; -27.5 @ 11.3; -25.5 @ 16.9 | 1 | NEVER_PAIRED | -0.0468 |
| 1625z | UP 0.46 | 1 | 0 / 1 / -0.5 | 0.48 | 2 | -3 / 10.5 | -3 / -1 / NA | 1050.0000 / 45.9300 | 0.958 | 1.0000 / 1.0273 | 1.21 | 4.5 @ 5.3; 14.5 @ 12.3; 8.5 @ 17.6 | 8 | PAIRED_LOSER | -0.0136 |
| 1630z | UP 0.36 | 1 | 0 / 1 / -0.5 | 0.41 | 2 | 3 / 5.3 | 3 / NA / NA | 347.8800 / 520.5000 | 0.401 | 1.0000 / 1.0253 | 0.7 | -6.5 @ 5.9; -5.5 @ 11.6; -12.5 @ 17.2 | 1 | NEVER_PAIRED | -0.0252 |
| 1635z | UP 0.57 | 1 | 0 / 1 / -0.5 | 0.43 | 2 | 0 / 5.4 | 0 / NA / NA | 275.4300 / 869.7300 | 0.241 | 1.0000 / 1.0270 | 0.756 | -0.5 @ 5.8; -2.5 @ 11.6; 5.5 @ 18.5 | 8 | PAIRED_WINNER | 0.0063 |
| 1640z | DOWN 0.47 | 1 | 0 / 1 / -0.5 | 18.91 | 0 | NA / NA | NA / NA / NA | 1246.0000 / 14.9500 | 0.988 | 1.0000 / 1.0274 | 0.596 | -11.5 @ 4.4; -10.5 @ 10.3 | 1 | NEVER_PAIRED | 0.0477 |
| 1645z | UP 0.57 | 1 | 0 / 1 / -0.5 | 0.38 | 4 | 6 / 7.2 | 6 / 6 / NA | 268.5700 / 348.9000 | 0.435 | 1.0000 / 1.0270 | 0.876 | 0.5 @ 5.6; -2.5 @ 12.6; -4.5 @ 18 | 15 | PAIRED_WINNER | 0.0068 |
| 1650z | UP 0.45 | 1 | 0 / 1 / -0.5 | 3.23 | 0 | NA / NA | NA / NA / NA | 1050.0000 / 80.0000 | 0.929 | 1.0000 / 1.0272 | 0.088 | 3.5 @ 6.5; 11.5 @ 13.3; 9.5 @ 19 | 7 | PAIRED_WINNER | 0.0149 |
| 1655z | UP 0.48 | 1 | 0 / 1 / -0.5 | 2.73 | 0 | NA / NA | NA / NA / NA | 219.2900 / 1048.0000 | 0.173 | 1.0000 / 1.0275 | 0.524 | 0.5 @ 6.2; 41.5 @ 178.9; 44.5 @ 185.6 | 9 | PAIRED_WINNER | 0.0262 |
| 1700z | DOWN 0.56 | 1 | 0 / 1 / -0.5 | 5.07 | 0 | NA / NA | NA / NA / NA | 9.3000 / 174.7300 | 0.051 | 1.0000 / 1.0271 | 0.701 | -4 @ 4.3; 0.5 @ 10; 7.5 @ 17.6 | 8 | PAIRED_LOSER | -0.0138 |

How to read the columns:

- **Quote distance.** Every opening limit was exactly the best bid of its side in the placing step's
  book (0 ticks from the bid, in 24 of 24). There is no variation to contrast.
- **Step stamp to venue insert.** The step's in-window stamp (our clock) to the venue insert time of
  the opening order. It is an upper bound on how old the priced book was when the quote reached the
  book; the exact book-read time is not recorded and the two clocks have unmeasured skew below about
  0.5 s (LATENCY.md). It was 0.34 to 1.84 s (median 0.40) for the 10 openings placed in a later step and
  1.27 to 18.91 s (median 3.32) for the 14 placed in the first step of the window.
- **Look-back.** The step record has no price history of its own; the only look-back is earlier steps
  of the same window. 14 of 24 openings were placed in the window's first step and have none. A 5 s
  look-back exists for 10 openings (it is the previous step, actually 5.3 to 10.5 s earlier), a 15 s
  look-back for 3, and a 30 s look-back for 1 (1515z).
- **Depth.** Top-of-book size only, one level per side, at the placing step. "Bid share of top" is
  own-bid size / (own-bid + own-ask size). The own-bid size is also what was displayed ahead of us at
  the price we joined.
- **Taker pair cost at insert.** Our limit plus the opposite ask in the same snapshot, then with the
  executor's 0.11 fee coefficient. Because the two sides are complements and we quote at the bid, the
  pre-fee figure is 1.0000 in every window by construction. It carries no information about selection.
- **Quote-to-fill.** Venue insert time to venue last-transact time, both on the venue clock.
- **Path after the fill.** Own-side mid minus our limit at the next three steps after the fill, with
  the seconds after the fill. Where a decision gap intervened the second and third samples are much
  later (1610z, 1655z).

## 3. Contrasts between groups (descriptive)

| Metric (median [min, max]) | NEVER_PAIRED (n=5) | PAIRED_LOSER (n=6) | PAIRED_WINNER (n=13) | ALL (n=24) |
|---|---|---|---|---|
| limit | 0.51 [0.36, 0.64] (n=5) | 0.4 [0.21, 0.97] (n=6) | 0.48 [0.38, 0.7] (n=13) | 0.48 [0.21, 0.97] (n=24) |
| spread_ticks | 1 [1, 2] (n=5) | 1 [1, 1] (n=6) | 1 [1, 2] (n=13) | 1 [1, 2] (n=24) |
| limit_minus_bid_ticks | 0 [0, 0] (n=5) | 0 [0, 0] (n=6) | 0 [0, 0] (n=13) | 0 [0, 0] (n=24) |
| step stamp to venue insert (s) | 2.85 [0.41, 18.91] (n=5) | 0.42 [0.34, 5.07] (n=6) | 2.75 [0.38, 8.89] (n=13) | 2.43 [0.34, 18.91] (n=24) |
| move_prev_step_ticks | -3.5 [-10, 3] (n=2) | -1.25 [-3, 10.5] (n=4) | 3.5 [0, 6] (n=4) | 1.5 [-10, 10.5] (n=10) |
| move_15s_ticks | NA | 1.5 [-1, 4] (n=2) | 6 [6, 6] (n=1) | 4 [-1, 6] (n=3) |
| own_bid_shares | 347.88 [231.9, 1246] (n=5) | 576.755 [9.3, 1273.86] (n=6) | 301.84 [15.42, 1211] (n=13) | 330.74 [9.3, 1273.86] (n=24) |
| own_ask_shares | 158.89 [8, 520.5] (n=5) | 426.895 [45.93, 1151] (n=6) | 283.15 [1, 1048] (n=13) | 297.515 [1, 1151] (n=24) |
| own_bid_share_of_top | 0.769 [0.35, 0.988] (n=5) | 0.399 [0.013, 0.958] (n=6) | 0.571 [0.034, 0.999] (n=13) | 0.589 [0.013, 0.999] (n=24) |
| pair_cost_taker_fee011 | 1.027 [1.0253, 1.0275] (n=5) | 1.024 [1.0032, 1.0273] (n=6) | 1.027 [1.0231, 1.0275] (n=13) | 1.027 [1.0032, 1.0275] (n=24) |
| quote_to_fill_s | 0.7 [0.596, 2.618] (n=5) | 0.956 [0.201, 2.231] (n=6) | 0.524 [0.073, 4.127] (n=13) | 0.661 [0.073, 4.127] (n=24) |
| post1_dt_s | 5.5 [2.4, 6] (n=5) | 5.25 [4.3, 6.4] (n=6) | 6.2 [2.3, 6.5] (n=13) | 5.85 [2.3, 6.5] (n=24) |
| post1_mid_minus_limit_ticks | -9.5 [-11.5, -4.5] (n=5) | 1.5 [-4, 9.5] (n=6) | 0.5 [-10.5, 11.5] (n=13) | 0.25 [-11.5, 11.5] (n=24) |
| post2_mid_minus_limit_ticks | -10.5 [-27.5, -5.5] (n=5) | 6.5 [0.5, 14.5] (n=5) | 8.5 [-14.5, 41.5] (n=13) | 0.5 [-27.5, 41.5] (n=23) |
| post3_mid_minus_limit_ticks | -18.5 [-25.5, -12.5] (n=4) | 8.5 [-0.5, 11.5] (n=5) | 9.5 [-24.5, 44.5] (n=13) | 6.5 [-25.5, 44.5] (n=22) |
| settled_net_usd | -0.045 [-0.0468, 0.0477] (n=5) | -0.01 [-0.0138, -0.0021] (n=6) | 0.013 [0.001, 0.051] (n=13) | 0.001 [-0.0468, 0.051] (n=24) |
| post1_mid_below_limit (count) | 5 | 1 | 5 | 11 |
| post1_bid_below_limit (count) | 5 | 1 | 6 | 12 |
| no_prior_step (count) | 3 | 2 | 9 | 14 |
| side_up (count) | 3 | 5 | 13 | 21 |

Plainly:

- **Never-paired vs the rest, before the fill:** nothing separates them. Their limit, spread, depth
  and rest time all sit inside the paired winners' range. The median bid share of top is higher
  (0.77 vs 0.57 and 0.40) but the ranges are 0.35-0.99, 0.03-1.00 and 0.01-0.96. With n = 5 that is not
  a difference.
- **Pre-insert movement:** available for only 2 never-paired, 4 paired-loser and 4 paired-winner
  openings. The two never-paired values are -10 and +3 ticks. No statement is possible.
- **Paired losers vs paired winners:** no visible difference at the opening, before or after the
  fill. The paired losers' losses come later in the window (post-lock rungs, see LOSS_FIXES.md), not
  from the opening.
- **Side:** all 3 DOWN openings are in the two losing or unpaired groups (1550z, 1640z, 1700z). n = 3.
- **Rest time:** 8 of 24 filled within 0.25 s of insert and 17 within 1 s. Fast fills are spread
  across all groups (never-paired 0.60 to 2.62 s; paired winners 0.07 to 4.13 s).

## 4. What existing telemetry cannot show

| Missing | Consequence |
|---|---|
| Book between steps (the lane reads it once per step, about every 5 s) | No view of the book at insert, between insert and fill, or at the fill. All "pre-entry" values are the placing step's snapshot. |
| Trade tape in the lane log | Cannot tell whether our fill was one small print or part of a sweep through the level, nor the size or direction of the trades around it. |
| Depth beyond the top level, and the DOWN book as served | Queue behind and below our price unknown; DOWN is inferred as the complement of YES. |
| Our queue position | Only the displayed size at our price in a snapshot taken up to 18.9 s before insert. |
| Price history before the first step of a window | No look-back at all for 14 of 24 openings; no true 5/15/30 s series for any. |
| Venue timestamp of the book that was priced, and book-read time inside the step | Book age at insert is only bounded (column above). |
| Underlying BTC spot or reference price in the step record | Cannot relate the fill to a move in the underlying. |
| Send and ack timestamps; clock skew | As in LATENCY.md. |
| Per-execution times for multi-execution orders | One `lastTransactTime` per order. Not material for the openings (single small fills). |
| The unfilled twin quote's fate between steps | The straddle places both sides; which side fills first is itself the selection event, and the other side's book at that instant is not recorded. |

**Recorder check (read-only logs).** `pmus-ws-evidence-recorder` was running during the campaign
(deployment `2e2f9a6f`), but it was **not** subscribed to the 5-minute markets. Its log has no line
containing `updown-5m` between 15:05Z and 17:05Z; it held 1 to 2 subscriptions, the
`cpc-btc-updown-15m` markets (1600z, 1645z, 1700z seen in samples). For those it logged an
authenticated top-of-book tape at about 0.1 s spacing, a 4-level ladder tape and a trade tape with
taker direction and book-at-trade.

What could be joined, if someone chose to: the 15-minute BTC book and trade tape as a sub-second proxy
for the direction of the same underlying around each of the 24 inserts and fills. It is a different
market with a different strike and horizon, so it cannot give the 5-minute book, queue or trades. The
log tapes are also capped per market per line, so continuity over two hours is not guaranteed. No
replay was started.

## 5. Link to LATENCY.md: what an event-driven wakeup could see

Quote-to-fill is 0.66 s median (0.07 to 4.13 s) against a loop that looks once every 5.17 s. In all
24 openings there was no decision step between insert and fill, so the current loop sees nothing.

Structurally, a maker order joined at the back of the best bid can only fill after the size ahead of
it at that price has traded or been cancelled, or the level has been swept. An event-driven loop on
the same authenticated socket would therefore receive, before our fill:

- the book updates showing size ahead of us at our price shrinking, or the level becoming the only
  thing left at the bid;
- trades printing at our price, if the trade channel is subscribed;
- changes on the opposite side (the completion price) in the same interval.

What it could not do, on the evidence here:

- **Know that it would have helped.** Whether those updates arrived early enough to act is not
  measurable from Friday's logs: there is no book or tape between steps for these markets.
- **Beat a sweep.** 8 of 24 openings filled within 0.25 s of insert. Any reaction needs a cancel to
  reach the venue first, and LATENCY.md has no send or ack timestamps to bound that. If the fill is
  one aggressive order taking the whole level, the updates and the fill arrive together.
- **Fix the first-step delay by itself.** For the 14 first-step openings the quote reached the book
  1.3 to 18.9 s after the step stamp. An event-driven wakeup shortens the wait between looks, not
  the time a step takes to send.

What it would change for certain is observability: the first look after the fill would come at the
fill event instead of 2.3 to 6.5 s later (median 5.9 s). In the never-paired windows the filled side
was already 4.5 to 11.5 ticks lower by that first look.

## 6. What this does and does not support

- It is consistent with the hypothesis for a tail of openings (5 of 24), and shows no average adverse
  drift across all 24.
- It does not identify any pre-fill field that marks those 5. No filter is proposed.
- To test the hypothesis rather than describe it, the missing inputs are the 5-minute book and trade
  tape between steps around each opening. They were not recorded on Friday.
