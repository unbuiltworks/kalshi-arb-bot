# BTC5m held-inventory management (`L5_BTC5M_INVENTORY_MGMT`, default OFF)

Status: **research / disarmed only. Not promoted. No Railway change.**
Base: `49df6654dee94bfd9d4f94b68af338863537730b`. Code: `src/l5_btc5m_inventory_mgmt.py`,
wired last in `controller.decide()`. Tests: `tests/test_l5_btc5m_inventory_mgmt.py`.

## Defect found in the live campaign (fills, not settled)
- 2340z: DACC add DOWN .02@.47, then core straddle completion (PAYOFF_NO_QUANTITY)
  UP .02@.54. Core cap = 0.96 − *blended* DOWN avg (.3456) = .61, so .54 passed.
  Marginal pair 1.01; window pair ≈ .971 > .96.
- 0000z: DOWN .03@.61/.63 completed by UP .03@.34/.47 (one pairing 1.10).
  Second gap: the core requote keeps resting legs and never re-checks a new
  leg + resting opposite leg against the ceiling.
- The existing `L5_BTC5M_PAIR_CAP_BASIS=INVENTORY` (unset live) covers only the core path.

## What the flag does
- unset → decision unchanged; `ON` → guard + decision; any other value → guard only.
- Guard (all paths): light-side BUYs held to whole-inventory pair cost ≤ cap
  (other live light buys counted filled); resting light buys above it cancelled
  by id; any new BUY + highest live opposite BUY ≤ cap.
- Decision (ON): HOLD default; REPRICE (post-only completion at light bid within
  cap when none is live); ACCEPT_LOSS (above cap only if fair−bid ≥ `L5_BTC5M_INVMGMT_MIN_EDGE`
  (0.02), floor improves, floor ≥ −budget; budget `L5_BTC5M_INVMGMT_COMPLETION_LOSS_USD`
  default 0); STOP heavy-side buys above fair (min(p, mid)) or when marked falling;
  QUEUE_KEEP of an equal-qty resting order within one tick. Trace in
  `evaluation.inventory_mgmt`.

## Bucket discrepancy — resolved
Summing every filled order (venue avgPx, own space) per window equals the **sum of
all `by_strategy` buckets** in all 13 live reports. The earlier mismatch came from
quoting the STRADDLE bucket alone; ACCUMULATE fills sit in a separate bucket. Whole-window
fill payoffs (UP/DOWN; unsettled): 2325z .0096/.0096, 2330z .0116/.0116, 2335z −.0448/.0352,
2340z .1906/−.0094, 2345z .0058/.0058, 2350z .0035/.0035, 2355z .0030/.0030,
0000z .0033/.0033, 0005z .1921/−.0079, 0010z −.0140/.0060.

## Replay of the guard (fill rule fixed in advance)
A fill above the guard limit is moved to the limit and counted only if a **later
recorded own-side ask ≤ limit**; otherwise it is removed. Step 2 is not simulated.
| corpus | label | baseline | guard | violations (touched) | windows changed |
|---|---|---|---|---|---|
| Friday 12-04, 24 windows | SETTLED (venue winner) | +0.0312 | **−0.0291** | 38 (22) | 15 |
| Live 12-10, 2325z–0010z | UNSETTLED, own index | −0.0393 | −0.0979 | 10 (5) | 5 |

The guard improves 11 of 15 Friday windows, but its dropped completions
leave residuals that lose (1555z −.0925, 1655z −.0442, 1515z floor −.0485), and those
outweigh the gains. **The guard on its own is net negative on the settled corpus.**
Pair-cost discipline without a completion fallback is not a profit rule. This is consistent
with the earlier rejection of "floor guard as profit rule".

## Adverse-fill study (threshold fixed before looking)
Own mid moves ≥2 ticks against the filled side within 10 s of a maker fill:
Friday 84/158 (53%: completions 44/75, adds 40/83); live 33/57 (58%: completions 19/26).
There is no control group, so this measures adverse selection on maker fills; it does not estimate the guard's effect.

## Taker counterfactual (fee θ·p·(1−p))
Cross the guarded residual at the last recorded own ask vs hold, scored at the winner:
Friday (n=21, settled): hold −0.0920, taker −0.1334 (θ .095) / −0.1346 (θ .11), so taker is worse.
Live (n=7, unsettled): hold −0.1135, taker −0.1070 / −0.1071. The difference is small and within noise.

## Conclusion
- The ceiling defect is real, and the flag fixes it mechanically (tests).
- Economically, on these corpora, enforcing it costs money unless the dropped
  completion is recovered, and neither late taker crossing nor the flag's
  ACCEPT_LOSS default (budget 0) recovers it.
- Do not arm. Next evidence step would be a shadow run of `ON` mode (REPRICE path) to measure whether
  repriced completions fill.

Reproduce: `python3 -I analyze.py <scratch dir with invm/, fri_*.csv> out.json`
(inputs are read-only Railway log pulls and the Friday corpus; not committed).
