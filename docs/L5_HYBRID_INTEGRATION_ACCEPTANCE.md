# L5 hybrid integration acceptance

Owner mandate: consolidate existing work into one inventory-aware execution strategy across sports and eligible crypto, with commodity adapters reused. Target $480/day confirmed settled net, not a forecast. No new service or duplicate controller.

## Integration inventory

| Component | Existing reference | Required acceptance |
|---|---|---|
| Shared payoff and action selection | dev/l5-btc5m-hybrid-shadow (bb7f6726b) | HOLD, maker/taker initiation and growth, replenish, completion, reduction, lock-grow evaluated on common causal scenarios; actual execution hooks default off |
| Fill calibration | dev/l5-fill-markout-calibration (08688e1bf) | Conditional acceptance, joint fills, partials, cancel latency, held-out uncertainty; offensive taker costs unknown until measured |
| Maker behavior | Hummingbot inventory skew/retention principles | Retain economically valid orders, replenish after fills, account for pending and cancel-pending exposure |
| Replay | HftBacktest queue principles; existing recorder | Full depth/trades, receive and exchange timestamps, gap detection, bounded storage, no blocking execution reads |
| Sports rewards | dev/l5-sports-reward-accounting (704c3d684) | RC4 coverage audit, program/day whole-plan marginal payable reward, competitor liquidity and resting duration; missing distinct from zero; no scalar reward times fill probability |
| Risk | dev/l5-unified-risk-budget | Atomic shared reservations, durable restart/expiry/UTC handling, independent watchdog; migration separately authorized |
| Lifecycle | dev/l5-btc5m-lifecycle-forfeit-fix (2ba39fc56), dev/l5-btc5m-ledger-persist (b42a4b641) | Fresh first-window book and actual reconciled account risk; durable contiguous readiness; exact cancel/reconcile on expiry |
| Fees | src/pmus_fees.py | Distinguish conservative risk bounds from actual rounded venue fees; no unconfirmed rebate credit |

## Release gates

1. Verify branch heads and integration conflicts; coordinate through #251. Record implemented/wired/tested/deployed separately.
2. Reuse current order paths. No forced pairing, blind averaging down, or unconditional offensive taker entries. Compare incremental net against HOLD on common scenarios including outstanding orders and downside.
3. Run actual execution-path tests for partial fills, replenishment, stale/missing inputs, cancel-pending, rejection, restart, halt and expiry. Run exact-SHA full regression against base; disclose failures.
4. Compare held-out net per eligible window (including skips), downside, capital use and inventory against current, HOLD and maker-only. Separate modeled and venue-confirmed results. Do not optimize win rate alone.
5. Prepare exact bounded campaign proposal with release SHA, scope, time, limits, fresh account reconciliation and watchdog. Explicit approval required for money-capable deployment, arming, taker authorization, risk migration or capital changes.
6. Reconcile actual fills, fees, settlements and paid rewards without double counting; iterate from measured economics.

## Status

This is an acceptance contract, not evidence that the integration is complete. Latest reported BTC campaign forfeited with zero orders. Sports reward focused tests reported 65 passing; full integration regression pending. Offensive taker economics and reward coverage remain unresolved. Existing safety limits remain binding. See issue #251 for coordination and exact release evidence.
