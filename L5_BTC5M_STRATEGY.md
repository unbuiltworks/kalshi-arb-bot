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

## Freeze and simple-rules overlay (owner, 2026-12-24, issue #251)

Decision record. Supersedes nothing above while the selector is off; governs BTC5m research from this
date.

**Freeze.** The current BTC5m decision logic is frozen. No further tuning, repricers, filters or
controller changes on it.

| Frozen reference | Commit |
|---|---|
| Deployed release (disarmed; last campaign 2026-12-24 01:00–01:55Z, −$0.2004 ledger-settled) | `1e5b1a19c741f18727abcdf6950e44ef5410c0de` |
| Recovery + queue-protection research tip (signed, full regression clean, not promoted) | `531349182e483a8c02ba4d8d2ad6e0d23f6cd97a` |

**Overlay.** A simpler deterministic rule policy is built on a separate signed research branch based on
`531349182`, behind one mutually exclusive strategy selector, `L5_BTC5M_SIMPLE_RULES` (on only for the
exact value `ON`; research-only, refused by readiness, runtime arming, package validation and admission
until the owner promotes it). With the selector on the policy is the only thing that decides prices,
sizes and which resting orders are wanted; the legacy decision repricers and filters do not run
alongside it. Execution, ledger, exact-id cancel and reconciliation, fees, every risk gate, the cutoffs,
authorization and the opening taker recovery are reused unchanged. With the selector off the code path
is the frozen one.

**The three rules (owner's words).**

1. Buy both sides targeting break-even or better.
2. Complete profitable pairs as prices decline.
3. Accumulate bounded inventory when profitable completion is unavailable, and capitalize on reversals.

**Fixed behaviour.**

- Resting rule for every working maker order of the overlay (owner, issue #251 comments 8038927370 and
  8039012826, 2026-12-24): a new order is priced exactly one tick below the actual same-side bid, or it
  is not sent. No deeper order is ever sent. A resting order at the bid, above it, or one tick behind it
  is kept, however long it has rested. A resting order more than one tick behind, once it has rested
  three seconds from the venue's own time for the order, is cancelled; its replacement at one tick below
  the bid is sent only after the cancellation is confirmed and only if that price is allowed, otherwise
  the order stays withdrawn. A book that is stale or unknown sends nothing and cancels nothing. This
  replaces two rules of the first build: "an unfilled pair is priced again only when a bid has moved
  two ticks" and "after one leg fills the other keeps its place and its price". Queue place is kept
  only while the order is inside the bound and otherwise allowed. The bound is not continuous: market
  moves, the rest timer, the step cadence and cancel latency leave an order outside it for a time, and
  the step log records how far behind and why.
- Opening: both sides sent together, only when the two prices plus fees are at most 1.00. When a leg
  of an unfilled pair is cancelled for its distance, its sibling is kept if the replacement and the
  sibling still sum to at most 1.00; otherwise both are withdrawn. Missing-side recovery is the
  existing bounded taker step, unchanged, and it still acts after the overlay has withdrawn the second
  leg.
- Completion is per unmatched lot, at most 0.99 fee-inclusive. Lots pair cheapest-first. A matched
  contract is never priced against again (no double counting, no pair above 1.00 funded by matched
  profit). While one tick below the bid is above a lot's 0.99 price, that lot has no resting
  completion bid.
- Accumulation: one rung at a time on the fallen side, one tick below its bid and at least five ticks
  below the cheapest open lot, sized by the existing unmatched, exposure and loss limits, and never so
  large that the limits would no longer allow every open lot to be completed. Not while the opening
  recovery may still act.
- 50% positive floor retention: the existing strict rule, unchanged. No test on the sign of the floor,
  so accumulation continues after a small opening loss within the limits. No profit test or ceiling in
  the code.
- No predictive model, no second controller, no option beyond the selector. The constants (one tick,
  1.00, 0.99, one tick behind, three seconds, five ticks) are fixed in the module.

**Known consequences at the current limits (measured offline on scripted fills; not results).**

- Under the strict resting rule the second opening leg is usually outside the bound at the first step
  after the first fill and cannot be replaced under 0.99, so completion then depends on the price
  coming back or on the existing taker recovery. In scripted replays a lot had no resting completion
  bid in roughly four steps in ten.
- Reassessment happens once per step (live median about six seconds between steps), so a rest timer
  of two to five seconds only decides whether an order is examined at its first step or its second.
- With unmatched cost capped at 0.40, a 0.50-contract first lot near 0.60 leaves about 0.09 for a rung.
- After a thin first profit the 50% retention admits almost nothing more in that window, because every
  outstanding order is counted at its worst. A larger locked profit admits proportionally more.
- After a campaign loss larger than an opening's worst case, the campaign loss room refuses every
  opening; the overlay does not open smaller to fit.

Requirement mapping: S01 (opening), S02–S03 and S05 (completion from the first fill), S04 and S07
(accumulation and reversals), S06 (the rules apply again after every fill until the cutoffs), S08
(retention), S09 (payoff vector and any-subset limits before every order), S10 unchanged.

**Rollback.** If the overlay does not work, the system reverts to the frozen logic by leaving the
selector off (same code), or to the frozen release by redeploying `1e5b1a19c`. A rollback is done only
while disarmed and after reconciliation, and never discards inventory: open positions are carried to
settlement and reconciled as usual.

**Scope and authority.** Development and offline testing only. No deployment, staging, arming, live
orders, taker permission or limit change without the owner's separate explicit approval of an exact
release. Results from scripted fills or quote replay are not evidence of profit. The $5 average settled
per window remains a target, not a cap and not a result.
