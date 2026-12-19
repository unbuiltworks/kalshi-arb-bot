# L5_BTC5M_STRATEGY.md

Canonical specification for BTC5m execution behavior (owner, 2026-12-19).
Release acceptance criteria: `L5_BTC5M_ACCEPTANCE.md`.

## 1. Mission

Build one continuously operating, profitable, inventory-aware BTC5m trading controller on Polymarket US, inspired by Bosona's observed acquisition behavior.

* Immediate priority: BTC5m.
* Sports remains locked.
* Long-term target: $480/day confirmed realized net profit.
* Development target: $5 or more average settled net profit per window, without imposing a profit ceiling.
* Profitability is a target, not an assumption or guarantee.

## 2. Mandatory execution behavior

### S01 — Two-sided opening

Attempt to establish inventory on both sides simultaneously.

Dynamically evaluate post-only maker orders at the best bid, one tick above when inside the spread, or one tick below.

Select prices and quantities based on acquisition economics, fill likelihood, liquidity and potential stranded exposure.

### S02 — First-fill inventory management

Activate whole-position inventory management immediately after the first confirmed fill.

A completed opening pair must never be a prerequisite for intelligent inventory management.

### S03 — Adaptive rebalancing

Continuously evaluate complementary purchases using current inventory, executable prices, fees, available depth and remaining risk capacity.

Prefer maker execution. Use taker recovery only within explicitly authorized permissions and limits.

### S04 — Falling-side accumulation

Accumulate economically attractive contracts as prices decline.

Calculate acquisition quantities from the entire position rather than fixed pair counts.

Do not blindly average down or chase losses.

### S05 — Complementary acquisition

Acquire complementary inventory when doing so improves portfolio economics or provides justified risk reduction.

An individual pair need not be profitable if the overall position benefits and existing risk rules permit the action.

### S06 — Continuous replenishment

Replenish eligible orders after fills.

Continue seeking profitable acquisition opportunities throughout the window, subject to economic admission, risk limits and existing cutoffs.

### S07 — Repeated reversals

Recalculate inventory, prices and quantities whenever market conditions change.

Support multiple reversals without requiring a new opening sequence.

Reversal limits must not prevent otherwise authorized risk-reducing actions.

### S08 — Surplus-funded expansion

Permit controlled use of accumulated profit to fund additional economically attractive purchases.

Maintain an anchored retained-profit floor.

Reserve surplus against all pending orders, including uncertain and cancel-pending orders.

Never assume future complementary fills.

### S09 — Whole-position economics

Evaluate both settlement outcomes after every confirmed fill and before every proposed order.

Include acquisition costs, fees, outstanding orders, partial fills and venue position netting.

Distinguish:

* Improvement in worst-case settlement payoff.
* Bounded risk reduction.
* Speculative surplus spending.

Risk-reducing decisions must not require an unproven directional forecast.

### S10 — Settlement and continuation

Reconcile every window against venue-confirmed orders, positions, fees and settlements.

Report actual net profitability, including skipped windows and losses.

Continue across eligible windows only within the approved campaign authorization.

## 3. Non-negotiable safeguards

Preserve all existing capital limits, loss limits, exposure limits, taker permissions, cutoffs, watchdog protections, exact-order cancellation, durable reconciliation and fail-closed authorization.

No automatic rearming.

No live deployment, arming, capital increase or weakened safety limits without separate explicit owner approval.

## 4. Engineering discipline

Maintain one integrated controller.

Do not substitute an opening-only, sizing-only, strict profit-protection or directional forecasting strategy for this specification.

Every proposed change must identify which strategy requirement it implements or improves.

Preserve previously successful behavior and exact rollback releases.

No unnecessary services, duplicate controllers or repeated research without new evidence.

## 5. Definition of completion

Implementation is complete only when all mandatory strategy behaviors are exercised through the actual execution path and verified against the acceptance specification.

Passing tests with the strategy disabled or inactive does not establish implementation completeness.

Live profitability must be established separately through venue-confirmed results.

## Compliance rules (owner, 2026-12-19)

- All agents and child agents read this file and `L5_BTC5M_ACCEPTANCE.md` before modifying the BTC5m controller.
- Every implementation maps its changes to requirement IDs (S01–S10).
- No mandatory behavior is silently omitted, disabled, replaced or reinterpreted.
- Where a requirement conflicts with an existing safety restriction, the safety restriction wins and the conflict is reported explicitly.
- Release readiness requires a complete compliance matrix: code locations, test results, and evidence that each behavior activates through the actual execution path.
- Implementation completeness is not demonstrated profitability.
- Issue #251 coordinates and records decisions; durable strategy changes are reflected here.
