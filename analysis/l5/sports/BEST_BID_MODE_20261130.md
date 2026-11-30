# Best-bid execution mode — 30 Nov 2026

Branch `dev/l5-best-bid`, based on `48616a113` (`dev/l5-coherent-safe`).
One new enabling flag, **off by default**. Not deployed and not approved.

Labels: everything in section 4 is **replay / simulated**. Nothing here is
realized. Rewards are 0 throughout because none were source-credited.

## 1. Enabling it

| Variable | Value | Meaning |
|---|---|---|
| `PMUS_BEST_BID_MODE` | `1` | Turns the mode on. It implies `PMUS_RN1_ACTIVITY_SELECT`. |
| `PMUS_BEST_BID_AS_USD` | `0.01` (default) | Adverse-selection allowance per contract. Read only when the mode is on. |
| `PMUS_BEST_BID_MIN_EDGE_USD` | `0.01` (default) | Minimum net edge per contract. Read only when the mode is on. |
| `PMUS_RN1_QTY` | existing | The whole-contract clip. The mode does not apply the phase qty, the pause minimum or the vol shrink. |

The mode needs the RN1 lane on (`PMUS_TWO_SIDED_RN1=1`). Every other
existing variable keeps its meaning: per-market and unpaired caps, campaign
caps, `PMUS_RN1_PILOT_LOSS_USD`, `PMUS_RN1_JOINT_EXPOSURE`,
`PMUS_RN1_OPEN_PACE_PER_MIN`, `PMUS_RN1_PAIR_CAP` and
`PMUS_BOOK_FAIL_CLOSED`. You do not need to unset anything to use it.

## 2. What it does (`Engine._rn1_best_bid`, which `_rn1_step` calls)

The hook sits after every account-wide and market block has been computed
(`new_block`): enable, submission lock, total cap, daily stop, halt, shared
halt, account risk, pilot block, campaign marker, audit, late, scope,
open-EV gate, slots and net rank. Everything after that hook is replaced
for this mode only.

- **Admission is one inequality per side, and YES and NO are judged
  independently:**
  `fair_conservative − best_bid − maker_fee − AS + confirmed_reward ≥ min_edge`.
  - `confirmed_reward` is the literal 0, because the engine has no
    source-credited per-contract figure. Projected rewards never count.
  - This mode does not use the adaptive inventory, uncertainty or vol
    terms, the pause depth, the pause minimum size, the phase qty, quote
    search, ladders, retention or completion pricing.
- **The fair-value requirement is kept and is not loosened.**
  `rn1_directional_prob` must return a settled, fresh independent band.
  The international guard verdict, the market-type hook, the depth block
  and the pin all still apply. Anything that fails them is a *safety*
  reason.
- **Price:** the bid sits exactly at the touch and is post-only, so it is
  never at or through the ask. It must lie within `PX_MIN..PX_MAX`.
- **Queue preservation:** a resting bid is cancelled only for one of these
  reasons, and each cancel writes a `BEST_BID_CANCEL` line with the reason:
  - `economic:admission_fails`: the inequality fails at the order's own
    price.
  - `economic:touch_moved_rejoin`: the touch moved at least 1 tick above
    us, and re-joining is admissible. If re-joining is not admissible, the
    bid stays where it is.
  - `safety:<why>`: any block, no fair, the guard, depth, market type or
    the pin.
  - `one_per_side`: an extra legacy order on the same side.
- **Replenishment:** when a side has no open order, the next pass re-posts
  at the touch if the inequality and the limits allow. There is no refill
  cooldown in this mode. A partial fill keeps the remainder in the queue.
- **Inventory:** asymmetric inventory is allowed. The mode never forces a
  completion and has no urgency logic.
  - Size is the largest whole contract count ≤ `PMUS_RN1_QTY` that fits
    the per-market spend and unpaired caps, with the other side's bid
    counted.
  - Then `rn1_campaign_caps` applies.
  - Then `place()` applies: lease, latch, fail-closed book, account
    freshness, account risk, at-risk budget, submission lock, depth, scope,
    shared halt, and `final_gate`. `final_gate` covers pair cap, loss stop
    with resting orders, per-market spend and unpaired, reservations,
    joint worst case and campaign caps. The pace check is also in
    `place()`.
  - `final_gate`'s pair-cost ceiling is pre-checked so that it shows up as
    a recorded `bb_pair_cap` reason instead of a refused submission every
    loop.
- **Logs:** `BEST_BID_QUOTE` is written when the decision changes. It
  carries the admission terms per side. A flat, idle market is released
  after 120 s, as in the RN1 path.

## 3. Verification

- `tests/test_pmus_best_bid_20261130.py` has 16 tests. They cover:
  - the exact admission inequality;
  - joining one side with whole contracts;
  - keeping the queue across passes;
  - cancel when admission fails;
  - re-joining after the touch moves;
  - staying behind the touch when re-joining is not admissible;
  - safety cancels for no fair and for a halt;
  - replenishment with asymmetric inventory inside the caps;
  - partial fills keeping their queue place;
  - the writer lease;
  - the campaign cap;
  - the pair cap;
  - with the flag off, the best-bid path is never entered and the
    existing fixture's orders are unchanged.
- The coherent and coherent_safe tests are unchanged and pass:
  `tests/test_pmus_coherent_safe_20261130.py` and
  `tests/test_pmus_coherent_20261130.py`.
- **Flag-off byte equivalence against `48616a113`.** The harness is
  `analysis/l5/sports/throughput/flag_off_equivalence.py`, run with all
  `PMUS_*` variables unset. The normalised log and saved book are
  **byte-identical** in these four configurations:
  - `AB_SLOTS=3`
  - `AB_SLOTS=4 AB_PD=1 AB_ROT=1`
  - `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`
  - `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1`

## 4. A/B on identical recorded data (REPLAY / SIMULATED — not realized)

- **Script:** `analysis/l5/sports/throughput/best_bid_replay.py`.
- **Result file:** `best_bid_replay_result.json`, which includes
  per-market inventory paths.
- **Simulator:** `src/pmus_directional_backtest.py` gained an opt-in
  `best_bid` policy that mirrors the engine method. Without it the
  simulator is unchanged.
- **Data:** the recorded two-venue tapes listed below. Only CFB markets
  produced simulated fills.
  - `analysis/l5/sports_wallets/cross_venue_20261121_*` covers 21 Nov,
    3.77 recorded hours.
  - `cross_venue_20261128_1328_2255_depth` covers 28 Nov, 5.71 recorded
    hours, with depth and traded volume.
- **Fill model `queue` (conservative):**
  - An order joins behind the displayed size at its price.
  - Traded volume and level decreases advance it.
  - It fills only when volume trades beyond the queue ahead of it, or when
    its level is traded through.
  - A level that was not recorded never fills.
  - Latency is 3 s. A recording gap longer than 60 s voids resting orders.
  - Maker fee is 0.
- `touch` is shown for 28 Nov as a cross-check.
- **Settled P&L** is the recorded settlement of the simulated fills.
- **Common settings for every variant:** 3 slots, $60 campaign, open pace
  3/min.
- **Variants:**
  - `PROD` is the live trading-first policy, with pauses and ladder 2.
  - `PROD_ACT` is `PROD` plus activity slots.
  - `BEST_BID` uses AS 0.01, min edge 0.01, qty 5, $12/market, $10
    unpaired, pair cap 0.97 and activity slots.

| Set / fill | Controller | Orders | Cancels (by reason) | Fills | Matched pair P&L | Residual at settlement | Settled P&L | Worst market | Peak unpaired $ | Peak committed $ | Limit hits |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 21 Nov / queue | PROD | 108 | 92 (reprice/target; gap 3) | 0 | 0.00 | 0.00 | **0.00** | 0.00 | 0.00 | 14.74 | paced 1976, no_slot 163k |
| 21 Nov / queue | PROD_ACT | 224 | 206 | 4 | +0.13 | 0.00 | +0.13 | +0.13 | 1.12 | 16.71 | paced 1901 |
| 21 Nov / queue | BEST_BID | 391 | 370: no_fair 185, guard 88, rejoin 62, admission 35 | 22 | +3.06 | +2.31 | **+5.37** | −0.50 | 6.91 | 45.98 | paced 1666, market caps 1403, pair cap 353 |
| 28 Nov / queue | PROD | 448 | 438 (gap 3) | 3 | +0.15 | −1.59 | **−1.44** | −1.59 | 2.89 | 9.96 | paced 4420 |
| 28 Nov / queue | PROD_ACT | 510 | 500 | 3 | +0.15 | −1.59 | −1.44 | −1.59 | 2.89 | 9.96 | paced 4727 |
| 28 Nov / queue | BEST_BID | 510 | 508: no_fair 270, guard 157, admission 42, rejoin 39 | 2 | 0.00 | +1.65 | **+1.65** | −1.48 | 3.35 | 14.90 | paced 589, pair cap 689 |
| 28 Nov / touch | PROD | 454 | 446 | 1 | 0.00 | −1.59 | −1.59 | −1.59 | 1.59 | 8.60 | paced 4526 |
| 28 Nov / touch | BEST_BID | 545 | 543 | 1 | 0.00 | −1.52 | −1.52 | −1.52 | 1.52 | 11.55 | paced 770, pair cap 10 |

Fees were 0 (maker) and rewards were 0 (none credited) in every row. The
loss stop is not modelled in any variant; the same applies to all.

### Inventory paths for BEST_BID, 21 Nov queue model (YES/NO contracts at the end)

| Market | Fills | YES/NO held | Matched contracts | Matched P&L | Residual | Residual P&L |
|---|---|---|---|---|---|---|
| yale-harv | 5 | 10/12 | 10 | +0.59 | 2 NO | −1.09 |
| calpol-ucdv | 6 | 12/12 | 12 | +0.75 | 0 | 0 |
| portst-ewash | 7 | 12/13 | 12 | +1.01 | 1 NO | −0.50 |
| ausp-cark | 4 | 5/12 | 5 | +0.71 | 7 NO | +3.90 |

On 28 Nov, BEST_BID filled one-sided: uconn-wyom 5 YES (+3.13) and
grmbst-south 5 YES (−1.48).

### Reading the A/B

- Best-bid mode posts and keeps bids where production is held back by
  pauses, the adaptive need and the phase qty.
- On 21 Nov it is the only controller that builds matched pairs below the
  0.97 cap: 39 matched contracts and +$3.06 of pair economics.
- **The evidence is thin.** There are 22 fills and 2 fills, across 4 and 2
  CFB markets, over 9.5 recorded hours.
- On 28 Nov the whole difference is the residual on two one-sided 5-lots.
  That is directional variance, not demonstrated edge.
- The touch model on 28 Nov gives the same 1-fill loss to both
  controllers.
- No result here supports a P&L claim. It supports only a bounded shadow
  or probe.
- **Cancels:** most best-bid cancels are *safety* cancels (international
  fair missing, or the guard). Economic cancels are a minority: 35+62 and
  42+39.
- Queue preservation keeps cancel churn close to production even though
  best-bid mode quotes far more market-time.
- **Capital use is higher.** On 21 Nov peak committed capital was $46 of
  the $60 campaign and peak unpaired was $6.91. The per-market cap bound
  1403 times. Turning the mode on raises worst-case exposure inside the
  same hard limits.

## 5. Caveats and risks

1. With `PMUS_RN1_QTY=5` the mode removes the phase-qty cap, so orders are
   up to 5 contracts. That is larger than today's live qty of 1–2. To
   follow "frequency before size", set `PMUS_RN1_QTY=1` or `2` for a first
   probe.
2. Vol and jump pauses are ignored when `PMUS_RN1_PAUSE_DEPTH` or
   `PMUS_RN1_PAUSE_SIDE` is on, because those turn pauses into depth or
   side adjustments. A pause that sets a hard block (pause-depth and
   pause-side both off) still stops openings.
3. The guard's freshness check (20 s) and the settled band (10 s) are
   still required. In the replay they cause most cancels and most lost
   queue position.
4. No completion urgency means residuals can sit until settlement, bounded
   by $10 unpaired per market and by the campaign unpaired cap and loss
   stop. The pair cap (0.97) blocks the second side whenever
   touch + partner > 0.97, which on a 1–2 tick spread is most of the
   time.
5. The simulator models the engine method. The engine itself was not
   replayed tick by tick. Account-level gates (the loss stop with resting
   orders, the joint worst case) are enforced only in the engine.
6. The replay data has no table tennis or soccer, and only CFB filled.
