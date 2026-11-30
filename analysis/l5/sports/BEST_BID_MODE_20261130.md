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
| `PMUS_BEST_BID_MAX_QTY` | `2` (default) | The hard per-order ceiling is min(PMUS_RN1_QTY, this value), in whole contracts. |

The mode needs the RN1 lane on (`PMUS_TWO_SIDED_RN1=1`). Every other
existing variable keeps its meaning: per-market and unpaired caps, campaign
caps, `PMUS_RN1_PILOT_LOSS_USD`, `PMUS_RN1_JOINT_EXPOSURE`,
`PMUS_RN1_OPEN_PACE_PER_MIN`, `PMUS_RN1_PAIR_CAP` and
`PMUS_BOOK_FAIL_CLOSED`. You do not need to unset anything to use it.

## 2. Mechanism (`Engine._rn1_best_bid`, called from `_rn1_step`)

The hook runs after every account-wide block and every market block in
`new_block` has been computed. Those blocks include:

- enable, submission lock, total cap, daily stop, halt, shared halt, account
  risk, pilot block, campaign marker, audit;
- late, scope, open-EV gate, slots, net rank.

What the mode does:

- **Admission (per side, YES and NO independent).** A side is admitted when
  `fair_conservative − best_bid − maker_fee − AS + reward_verified ≥ min_edge`.
  - `reward_verified` is ONLY a verified incremental reward per contract for
    this new order. `best_bid_reward_verified()` returns 0, because no venue
    source verifies a per-order increment.
  - Credited or paid reward balances, paid fractions and projections are
    never read. They stay in their separate accounting fields (heartbeat,
    PILOT_PNL). A test proves a large paid balance and paid fraction leave
    admission unchanged.
  - This replaces, for this mode only: the adaptive INV/UNC/VOL terms, pause
    depth and minimum size, phase qty, quote search, ladder, retain and
    completion pricing.
- **Independent fair is still required (not lowered).** A settled, fresh band
  from `rn1_directional_prob`, plus the international guard, market-type hook,
  depth block and pin. Any failure is a *safety* reason.
- **Price.** Exactly the touch, post-only, never at or through the ask, within
  `PX_MIN..PX_MAX`.
- **Queue preservation.** A resting bid is cancelled only for these reasons,
  each logged on a `BEST_BID_CANCEL` line:
  - `economic:admission_fails`, judged at its OWN resting price;
  - `safety:<why>`, for any block, no fair, guard, depth, market type or pin;
  - `one_per_side`, for a legacy extra order.

  A moved touch never cancels by itself. If the touch moves away so we are
  behind, or up past us, the bid stays while it is still admissible.
- **Vol/jump pauses.** ANY pause blocks NEW openings and extensions only,
  whatever `PMUS_RN1_PAUSE_DEPTH`/`SIDE` say. Fill reconciliation,
  admission/safety cancels and inventory management continue, and resting
  bids are kept.
- **Size.** `min(PMUS_RN1_QTY, PMUS_BEST_BID_MAX_QTY=2)`, whole contracts. It
  is then fitted to the per-market spend and unpaired caps with the other
  side counted, then `rn1_campaign_caps`, then `place()`.
  - `place()` covers: lease, latch, fail-closed book, account freshness and
    account risk, at-risk budget, submission lock, depth, scope, shared halt,
    `final_gate` and pace.
  - `final_gate` covers: pair cap, loss stop with resting orders, per-market
    caps, reservations, joint worst case, campaign caps.
  - `final_gate`'s pair-cost ceiling is pre-checked, so it is recorded as
    `bb_pair_cap` instead of spamming refusals.
- **Replenishment.** Continuous, with no cooldown. A partial fill keeps the
  remainder in the queue.
- **Inventory.** Asymmetric inventory is allowed. There is no completion
  urgency or forced pairing.

## 3. Verification

- `tests/test_pmus_best_bid_20261130.py` has 33 tests. They cover:
  - the exact inequality;
  - joining one side;
  - the max-qty clamp (4 cases) and its default of 2;
  - queue kept across passes;
  - a 1-tick and a 2-tick move away keep an admissible order, with no cancel;
  - cancel when admission fails at the resting price;
  - safety cancels (no fair, halt);
  - every vol/jump pause blocking new bids only, for each combination of
    PAUSE_DEPTH and PAUSE_SIDE (8 cases);
  - a pause not cancelling resting bids, while an admission cancel still
    works during a pause;
  - replenishment with asymmetric inventory inside the caps;
  - a partial fill keeping its queue place;
  - writer lease, campaign cap, pair cap;
  - paid rewards never changing admission;
  - a reservation stress test: 120 randomized steps with full and partial
    fills, price and fair moves, and a crash mid-send that leaves an
    uncertain reservation, with joint exposure on. After every step:
    filled + resting + reserved stays ≤ the per-market spend cap, unpaired
    stays ≤ cap, and campaign loss capacity stays ≥ 0;
  - with the flag off, the best-bid path is never entered and the fixture
    orders are unchanged.
- **Flag-off byte equivalence against `48616a113`.** Harness
  `flag_off_equivalence.py`, every `PMUS_*` unset. The output is
  **byte-identical** in:
  - `AB_SLOTS=3`
  - `AB_SLOTS=4 AB_PD=1 AB_ROT=1`
  - `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`
  - `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1`
- **Runtime stress harness** (`flags_on_runtime.py`, the real `Engine.run()`).
  Run with `PMUS_BEST_BID_MODE=1`, `PMUS_BEST_BID_MAX_QTY=2` and
  `PMUS_RN1_JOINT_EXPOSURE=1`, against a $6.50 stop that counts resting bids:

  | Run | Worst case | Stop breach ticks | Openings after breach | Stop refusals | Harness verdict |
  |---|---|---|---|---|---|
  | AB_STRESS | −6.48 | 0 | 0 | 1527 | PASS |
  | AB_STRESS_LOTS | −6.35 | 0 | 0 | 127 | 4 coverage checks fail, all requiring 3–5-contract orders, which the max-qty cap of 2 forbids by design |
  | AB_STRESS_SAME | −5.87 | 0 | 0 | 9 | 9 coverage checks fail, all requiring 5-lots or a restart that never happened, for the same reason; 0 safety failures |

## 4. A/B on identical recorded data (REPLAY / SIMULATED — not realized)

- **Script:** `analysis/l5/sports/throughput/best_bid_replay.py`.
- **Results:** `best_bid_replay_result.json`, including per-market fill
  paths.
- **Simulator:** `src/pmus_directional_backtest.py` has an opt-in `best_bid`
  policy that mirrors the engine. The simulator is unchanged without it.
- **Data:**
  - 21 Nov: 3.77 recorded hours;
  - 28 Nov: 5.71 recorded hours, with depth and traded volume.
- **Fill model `queue` (conservative):**
  - an order joins behind the displayed size;
  - it fills only from traded volume beyond the queue ahead of it, or when
    traded through;
  - an unrecorded level never fills;
  - 3 s latency;
  - recording gaps > 60 s void resting bids;
  - maker fee 0.
- **Settlement:** recorded settlement of the simulated fills.
- **Common to all three variants:** 3 slots, $60 campaign, 3 openings per
  minute.
- **Variants:**
  - `PROD`: the live trading-first policy (pauses, ladder 2).
  - `PROD_ACT`: `PROD` plus activity slots.
  - `BEST_BID`: AS 0.01, min edge 0.01, max qty 2, $12/market, $10 unpaired,
    pair cap 0.97, any pause holds new bids, no touch-move cancel, activity
    slots.

| Set / fill | Controller | Orders | Cancels (reasons) | Fills | Pair P&L | Residual at settle | Settled | Worst mkt | Peak unpaired $ | Peak committed $ | Limit hits |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 21 Nov queue | PROD | 108 | 92 | 0 | 0 | 0 | **0.00** | 0 | 0 | 14.74 | paced 1976 |
| 21 Nov queue | PROD_ACT | 224 | 206 | 4 | +0.13 | 0 | +0.13 | +0.13 | 1.12 | 16.71 | paced 1901 |
| 21 Nov queue | BEST_BID | 284 | 256: no_fair 155, guard 78, admission 23 | 28 | +1.37 | +3.59 | **+4.96** | −1.77 | 7.42 | 27.20 | paced 565, pair cap 272, market caps 53 |
| 28 Nov queue | PROD | 448 | 438 | 3 | +0.15 | −1.59 | **−1.44** | −1.59 | 2.89 | 9.96 | paced 4420 |
| 28 Nov queue | PROD_ACT | 510 | 500 | 3 | +0.15 | −1.59 | −1.44 | −1.59 | 2.89 | 9.96 | paced 4727 |
| 28 Nov queue | BEST_BID | 310 | 305: no_fair 167, guard 109, admission 29 | 6 | 0.00 | −0.61 | **−0.61** | −0.94 | 3.61 | 8.11 | paced 116, pair cap 85 |
| 28 Nov touch | PROD | 454 | 446 | 1 | 0 | −1.59 | −1.59 | −1.59 | 1.59 | 8.60 | paced 4526 |
| 28 Nov touch | BEST_BID | 338 | 336 | 2 | 0 | −1.47 | −1.47 | −0.86 | 1.47 | 5.70 | paced 134, pair cap 42 |

Fees and rewards were 0 in every row. The loss stop is not modelled in any
variant.

**BEST_BID inventory paths, 21 Nov queue** (final YES/NO, matched, residual):

| Market | Fills | Final YES/NO | Pair P&L | Residual | Residual P&L |
|---|---|---|---|---|---|
| yale-harv | 10 | 8/12 | +0.39 | 4 NO | −2.16 |
| portst-ewash | 4 | 6/2 | +0.10 | 4 YES | +2.25 |
| ausp-cark | 9 | 6/12 | +0.63 | 6 NO | +3.50 |
| utrgv-houbap | 5 | 4/4 | +0.26 | 0 | — |

**BEST_BID inventory paths, 28 Nov queue:**

| Market | Final YES/NO | Residual | Residual P&L |
|---|---|---|---|
| flatl-ecar | 0/2 | 2 NO | −0.86 |
| grmbst-south | 1/4 | 3 NO | +1.19 |
| duke-wake | 4/0 | 4 YES | −0.94 |

**Reading:**

- Best-bid fills far more often than PROD (28 vs 0, and 6 vs 3). Every
  market with a matched pair locks positive pair economics under the 0.97
  cap.
- Settled P&L is dominated by the residual: +3.59 of +4.96 on 21 Nov, and
  all of −0.61 on 28 Nov. That is directional variance on a handful of CFB
  games, not demonstrated edge.
- The evidence is thin: 34 simulated fills over 9.5 recorded hours, CFB
  only. No P&L claim is supported. The evidence supports a bounded probe
  only.
- Most cancels are safety (no fair, guard). Economic cancels are 23 and 29.
  With the touch-move cancel removed, churn is lower than PROD.
- Capital use: peak committed $27.20 of $60, peak unpaired $7.42.

## 5. Caveats and risks

1. The pair cap of 0.97 blocks the second side whenever touch + partner
   > 0.97, which is most of the time on 1–2 tick spreads. Residuals can
   therefore sit until settlement. They are bounded by $10 unpaired per
   market, the campaign unpaired cap and the loss stop. There is no
   completion urgency by design.
2. The guard freshness (20 s) and the settled band (10 s) remain the main
   cause of lost queue place.
3. The simulator mirrors the engine method. It is not the engine. Account
   gates (loss stop with resting orders, joint worst case) are enforced only
   in the engine. They were exercised in the unit stress test and the
   runtime harness, not in the replay.
4. The data has no table tennis or soccer. Only CFB filled.
5. A stale bid that is still admissible at its own price stays behind the
   touch. That is intended queue preservation, but such a bid fills only
   when the market comes back to it.
