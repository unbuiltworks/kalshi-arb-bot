# Part 2 pre-registration: accumulation paradigms (Sports primary), written BEFORE any result

OFFLINE replay only. Nothing deployed, armed or changed in `src/`. Labels: every number is REPLAY/THEORETICAL.

## Data and split (chronological)
- Sports PMUS recorder tapes already in this branch (`analysis/l5/sports_wallets/cross_venue_*`), outcomes from
  `analysis/l5/sports/directional/market_meta_*.json`, loaded with `analysis/l5/sports/throughput/scale_common.load`.
- TRAIN = `IS_21nov` (65 markets). HOLDOUT = `OOS_28nov` (84 markets). The only fitted quantity (C's adverse-selection
  allowance `a`) is estimated on TRAIN and frozen before HOLDOUT is run.
- BTC5m (experimental): no new replay. The calibrated at-bid fill model and arms of `dev/l5-btc5m-continuous-accum`
  (ceaf729b) and LIVE_SIM of `dev/l5-btc5m-completion-opt` (4345c4b5) are mapped onto A-D and reported as is.

## Fill models (honest)
- STRICT: a resting maker bid at px, active 3 s after decision, dead 3 s after cancel, fills only if the opposite
  ask (YES ask, or 1 - YES bid for NO) is strictly below px; size capped by displayed size where recorded.
- OPTIMISTIC (bound only): same with ask <= px.
- Fees: PMUS maker 0 (no taker in any paradigm). Rewards/rebates: 0 credited (none verified for our account).
- Recording gap > 60 s cancels all resting orders.

## Paradigms (clip 5 contracts, one resting bid per side, price = current best bid of that side)
- A  open-and-complete: bid both sides; after the first fill cancel the other opening bid and rest a completion bid at
     min(bid, 0.96 - avg cost of open side); after one matched clip, stop. One cycle per market.
- B  continuous two-sided: bid both sides at all times, subject to side cost cap $10 and |qYES - qNO| <= 10.
- C  inventory-aware EV: as B's caps, but bid side s only if (mid - bid - a) > 0 OR the bid lowers the inventory's
     expected-loss given p=mid while not lowering the worst-case floor, i.e. it is on the light side and
     avg(heavy) + bid <= 0.99. `a` = mean 60 s markout of B's STRICT fills on TRAIN (sign flipped if adverse).
- D  C plus directional: additionally allow heavy-side adds when the 60 s mid move is in the heavy side's favour, only
     while the worst-case settlement floor after the add stays >= -$2.00 per market.
- STOP variants: B-STOP, C-STOP, D-STOP stop all new bids once the worst-case floor first becomes > 0.

## Reported metrics, per paradigm, per set, per fill model
net per available market (settled arithmetic), expected net at fill time (sum q*(mid_t - px)), final floor (mean,
share of markets with floor >= 0), matched vs residual P&L, capital-seconds (cost x seconds to end of tape),
markouts 30 s / 300 s per share, worst market, 5th percentile market.

## Decision rule (fixed now)
A paradigm is a candidate over A only if, on HOLDOUT, its net per available market exceeds A's under BOTH fill models
and its worst market is not worse than A's worst by more than $1. CONTINUE beats STOP only if the same holds for the
pair (X vs X-STOP). Otherwise: no candidate, no controller change.
