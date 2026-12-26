# L5_BTC5M_ACCEPTANCE.md

Mandatory implementation, validation and release acceptance criteria for `L5_BTC5M_STRATEGY.md` (owner, 2026-12-19).

## 1. Purpose

This document defines mandatory implementation, validation and release acceptance criteria for L5_BTC5M_STRATEGY.md.

It applies to all BTC5m development agents, child agents, release candidates and campaign preparations.

The objective is one integrated, profitable, inventory-aware controller inspired by Bosona's observed acquisition behavior.

Implementation completeness, live readiness and demonstrated profitability are three separate milestones.

## 2. Mandatory strategy acceptance tests

### S01 — Competitive two-sided opening

* Demonstrate simultaneous two-sided opening intent and coordinated submission through the actual execution path.
* Exercise maker placement at the best bid, one tick above when strictly inside the spread, and one tick below.
* Select placement using acquisition economics, liquidity, fill likelihood and stranded exposure.
* Preserve post-only protection and existing price, size and exposure limits.
* Test asymmetric fills, submission delays, rejected orders and moving quotes.

### S02 — Immediate first-fill inventory management

* Demonstrate whole-position decision logic activating after the first confirmed fill.
* Do not require both opening legs to fill before evaluating inventory-aware actions.
* Recalculate settlement payoffs, outstanding exposure and available risk capacity.
* Exercise UP-first, DOWN-first, partial-fill and late-fill scenarios.
* Verify that the opening state cannot silently prevent an otherwise authorized risk-reducing action.

### S03 — Adaptive rebalancing

* Demonstrate complementary price and quantity adjustments as market conditions change.
* Compare patient maker execution with already-authorized taker recovery.
* Preserve existing per-contract and total taker recovery caps.
* Include fees, executable depth, quote freshness and cancellation uncertainty.
* Do not require a directional forecast for justified risk reduction.
* Do not assume a complementary order will fill.

### S04 — Falling-side accumulation

* Demonstrate economically justified accumulation during falling prices.
* Calculate acquisition quantities using the entire position.
* Exercise multiple price levels, partial fills and changing inventory.
* Reject additions when their economics or risk are unacceptable.
* Do not require fixed pair counts or blindly average down.

### S05 — Complementary acquisition

* Demonstrate complementary purchases sized from the actual inventory and settlement payoff gap.
* Exercise full and partial complements.
* Evaluate overall position economics rather than isolated pair profitability alone.
* Preserve all authorized price ceilings and risk limits.
* Distinguish economically justified risk reduction from speculative exposure.

### S06 — Continuous replenishment

* Demonstrate eligible orders replenishing after confirmed fills.
* Exercise multiple acquisition and completion cycles in one window.
* Verify that replenishment responds to changing prices and inventory.
* Do not stop solely because the first profitable pair has completed.
* Preserve all existing timing cutoffs and exposure limits.
* Prevent duplicate orders and duplicate reservations.

### S07 — Repeated reversal handling

* Exercise at least two consecutive market reversals in a single simulated window.
* Demonstrate correct recalculation of inventory, prices, quantities and surplus.
* Verify that reversal counters cannot bypass risk controls.
* Verify that reversal counters cannot block otherwise authorized risk-reducing complements.
* Do not require a fresh opening sequence after each reversal.

### S08 — Surplus-funded expansion

* Demonstrate economically justified expansion after achieving positive settlement payoffs.
* Maintain an anchored retained-profit floor.
* Prevent repeated percentage-based spending from silently eroding the protected floor.
* Reserve potential surplus consumption across all outstanding, uncertain and cancel-pending orders.
* Exercise multiple pending orders and every relevant subset of fills.
* Verify the retained floor and authorized risk limits when the expected complement never fills.
* Exclude uncredited rewards and rebates from available surplus.
* Reject speculative additions when their expected economics are unsupported.

### S09 — Whole-position economics

* Calculate settlement payoffs under both possible outcomes before each proposed order and after each confirmed fill.
* Include actual acquisition costs, fees, partial fills, pending orders and venue position netting.
* Distinguish synthetic matched inventory from actual venue holdings and cashflows.
* Classify decisions as worst-case payoff improvement, bounded risk reduction or speculative surplus spending.
* Never describe indicative future completion as locked profit.
* Verify that risk-reducing decisions do not depend on an unproven directional forecasting advantage.
* Fail closed when required economic or risk inputs are unavailable.

### S10 — Settlement and continuation

* Reconcile orders, fills, positions, fees and settlements against venue records.
* Include every campaign window, including skipped windows.
* Separate matched economics, residual losses, confirmed rewards, rebates and fees.
* Prevent double-counting of costs or credits.
* Distinguish pending settlement from confirmed realized profit.
* Verify continuation only within the authorized campaign period.
* Verify expiry, cancellation, disarm and absence of automatic rearming.

## 3. Mandatory regression scenarios

### R01 — Historical stranded openings

Reconstruct and exercise these four observed failures:

* 2026-12-18 21:30Z.
* 2026-12-18 21:45Z.
* 2026-12-19 13:30Z.
* 2026-12-19 13:35Z.

Use recorded orders, fills, timestamps, correctly oriented market prices, available depth and actual fee rules.

Identify the first feasible risk-reducing action, if one existed.

Demonstrate that the candidate evaluates authorized recovery and rebalancing opportunities without requiring a completed opening pair.

Do not claim a historical loss would have been avoided unless the available evidence supports that execution.

### R02 — Complement never fills

Exercise scenarios where the first leg or an accumulation order fills but the complementary order never fills.

Verify bounded exposure, retained-floor accounting, appropriate cancellation, expiry and reconciliation.

Do not assume eventual recovery.

### R03 — Execution uncertainty

Exercise:

* Partial fills.
* Fill during cancellation.
* Delayed cancellation acknowledgment.
* Uncertain order status.
* Stale quotes.
* Missing depth.
* Order rejection.
* Duplicate events.
* Process restart.
* Venue position netting.
* Fee rounding.
* Minimum executable order quantities.

Verify that outstanding exposure is never understated.

### R04 — Safety preservation

Verify all existing authorized capital, exposure, unmatched inventory, loss, price and taker limits.

Verify account ownership, reservations, fail-closed authorization, exact-order cancellation, watchdog shutdown and durable reconciliation.

No safety regression is acceptable.

A strategy requirement never overrides an existing safety restriction.

Any conflict must be explicitly reported.

### R05 — Previous successful behavior

Preserve the previous successful campaign releases, configurations and evidence.

Compare the candidate against the frozen R10b reference and release 131121f6fbd7bce69e1c066d6df803b38bfe6716.

Exercise previously successful opening, accumulation, complement and reversal scenarios.

Demonstrate exact switch-off behavioral parity with the declared parent baseline.

Report and explain every intentional switch-on difference.

Do not silently replace previously successful execution behavior.

### R06 — Full regression

Run targeted tests, the BTC5m suite and the full repository regression on the exact final candidate commit.

Report passing, failing, error, skipped and expected-failure counts.

Compare failures and errors by test name against the frozen baseline.

No new unexplained failures or errors are acceptable.

A successful targeted suite alone is insufficient for live readiness.

## 4. Actual execution-path requirement

Every mandatory strategy mechanism must be exercised with the intended strategy configuration enabled.

Tests that pass only because a mechanism is disabled, refuses every action or never receives its required inputs do not establish strategy completeness.

Pure helper-function tests are necessary but insufficient.

Use the actual controller entry point, order lifecycle and production-equivalent configuration.

Exercise both acceptance and refusal paths.

Report actual activation counts, order decisions, refusal reasons and relevant state transitions.

When production probability estimates are required, test their actual source, freshness and fallback behavior.

A midpoint substitute must be explicitly labeled and must not be presented as production-equivalent evidence.

## 5. Economic validation

Compare candidate and baseline on identical observed windows.

Include:

* Successful and unsuccessful openings.
* Skipped windows.
* Matched and residual economics.
* Fees and execution costs.
* Stranded exposure.
* Complementary orders that never fill.
* Forgone profitable maker opportunities.
* Peak exposure and worst-case loss.
* Capital utilization.
* Replenishment and reversal behavior.

Separate observed fills from hypothetical fills.

Report execution assumptions, uncertainty and limitations.

Previously observed windows are development evidence, not independent prospective validation.

Do not present modeled improvements, optimistic fills or confidence intervals including zero as proof of profitability.

No guaranteed profitability claim is permitted.

## 6. Mandatory strategy compliance matrix

Every integrated candidate must include a complete matrix covering S01–S10 and R01–R06.

For each requirement report:

* Requirement ID.
* Status: PASS, FAIL, NOT IMPLEMENTED or NOT EXERCISED.
* Exact code location.
* Test names.
* Actual execution-path evidence.
* Relevant configuration switches.
* Known limitations.
* Required corrective action, if applicable.

PASS requires evidence that the behavior works, not merely that supporting code exists.

An inactive feature cannot receive PASS.

All mandatory implementation and safety requirements must pass before an integrated release is described as live-ready.

Venue-confirmed profitability remains a separate requirement for economic validation and scaling.

## 7. Exact release acceptance package

Before requesting live authorization, provide:

* Exact signed candidate commit SHA.
* Development branch and configuration.
* Completed strategy compliance matrix.
* Targeted and full regression results.
* Effective configuration differences from the approved baseline.
* Frozen rollback release and configuration.
* Known economic limitations.
* Proposed campaign start and hard expiry.
* Existing capital, exposure, loss and taker limits.
* Fresh account headroom requirements.
* Watchdog and order registry checks.
* Disarm and reconciliation procedure.

If any mandatory condition fails, remain disarmed and report the specific blocker.

## 8. Authority and scope control

No live deployment, arming, taker expansion, capital increase, safety-limit weakening or watchdog halt reset without the required explicit owner authorization.

No automatic rearming.

Do not introduce new services, duplicate controllers or unrelated strategy workstreams to satisfy this document.

Implement the smallest coherent correction in the existing controller.

All agents and child agents must follow the canonical strategy specification and this acceptance document.

Changes to mandatory strategy behavior require explicit owner direction and a durable documentation update.

## 9. Definition of completion

**Implementation complete.** All mandatory strategy behaviors are implemented, exercised through the actual execution path and supported by the compliance matrix.

**Live-ready.** Implementation is complete, regression and safety requirements pass, and an exact bounded release package is prepared. Live-ready does not mean authorized to trade.

**Economically validated.** Prospective venue-confirmed results demonstrate favorable net economics after all costs, with losses, skipped windows and uncertainty included.

**Ready to scale.** Repeated economically successful campaigns support increased capital utilization without unacceptable degradation in execution, exposure or risk. Scaling requires separate owner approval.

The ultimate measure of success is confirmed settled realized net profitability, not test counts, pair counts, quoted volume or modeled returns.
