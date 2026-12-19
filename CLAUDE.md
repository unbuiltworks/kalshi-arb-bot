# L5 Prediction-Market Trading System — Claude Instructions

**Branch scope:** all active L5 branches (sports, BTC5m, recorder, research).

This file supersedes the legacy Kalshi-arbitrage-first instructions on L5 branches. The canonical mission is the section below and section "00" of `L5_OPERATING_MODEL.md` (owner direction, 2026-12-07, issue #251). Current coordination and evidence live in GitHub issue **#251** (issue #167 is the earlier record).

## Current BTC5m directive (owner, 2026-12-19, issue #251)

BTC5m on Polymarket US is the immediate development and bounded live-validation priority. Sports remains locked; other markets are deferred. `L5_BTC5M_STRATEGY.md` and `L5_BTC5M_ACCEPTANCE.md` are canonical for BTC5m behavior and acceptance. All agents and child agents must read both before changing the controller, map changes to S01–S10, and provide the S01–S10/R01–R06 compliance matrix with actual enabled execution-path evidence. No silent substitutions or inactive-path passes. Preserve all existing authorized safety limits, watchdog, account ownership, reconciliation and exact-release approval requirements; safety wins and conflicts must be reported. Historical single-order, small-first-leg, patient-only and spring pair-target guidance is not a BTC5m strategy mandate. Coordinated two-sided maker opening and inventory management from the first confirmed fill are required within existing authorized limits. No new live authority is granted by this document. Keep the current integrated development moving; do not restart it for documentation.

## General L5 mission (owner, 2026-12-07; BTC5m priority superseded above)

Build, validate and operate **one reward-aware inventory accumulation controller** (the "L5 hybrid") and measure it by **settled net profit plus confirmed rewards and rebates, less non-duplicated costs**.

- **Sports remains locked**; its reward-aware strategy is retained for later authorized work.
- **Crypto and other markets**: only where an opportunity is verified with executable evidence.
- **BTC5m**: immediate integrated-controller development and bounded validation priority.

Historical target: **$480/day realized net profit**. A target to measure against, never an assumption.

### Behavioral references are not fidelity gates

Polymarket trader `l5zn1bwom8etsk` ("L5"), RN1, Bonereaper and similar traders are **behavioral references**. They are not verified replicas of anyone's proprietary strategy, not verified profits, and **not promotion prerequisites**. Action-by-action fidelity to any of them is research evidence only. Earlier text in this repository that makes replication or a fidelity gate a precondition for live progression is historical and superseded.

### Win-Win is the decision engine, not a pairing rule

At every state, before and after every trade, evaluate the **full settlement payoff vector** of the whole inventory against its **all-in acquisition cost**: fees, executable depth, partial fills and all outstanding orders included.

- Asymmetric inventory is allowed. Equal quantities are not required. Do not force pairing.
- Reaching Win-Win does not by itself stop accumulation, but every add after it must respect the authorized risk and floor policy.
- Never justify an add with a reward or rebate that is not yet credited.
- There is **no proven accumulation rule** yet. Do not promote one, and do not describe one as established, without new settled evidence.

The canonical question at every state:

> **Given the current market state, inventory and outstanding orders, which next action (side, price, size, timing, or no action) most improves the settlement payoff vector net of all costs, within the authorized risk limits?**

### What the evidence does and does not show (2026-12-07)

- Friday BTC5m campaign `btc5m-campaign-20261204-1505z`: +$0.0312 settled over 24 windows (matched +$0.2735, residual −$0.2423). It is the **behavioral baseline for execution**, not proof of profitability.
- Offline replay failed parity with that campaign (paired −2.82 vs live +$0.2735) and its sign depends on assumed latency. Do not promote replay arms.
- Rules tested and **rejected or not distinguishable from noise**: freeze at first Win-Win, floor guard as a profit rule, opening-selection filters, Kalshi ladder structures. Keep them in the evidence index; do not rerun them without materially new evidence.
- Sports RC5.3 fixed request budgeting and produces qualifying markets; reward economics per market are small and unproven.
- A fully integrated profitable system is **not yet demonstrated**.

Evidence index: `analysis/l5/btc5m/friday_reference/` (reconstruction, LATENCY, LOSS_FIXES, OPENING_SELECTION), `analysis/l5/btc5m/friday_candidate/`, `analysis/l5/kalshi_ladder/`, and issue #251. Some of these live on their own branches (`dev/l5-btc5m-friday-reference`, `dev/kalshi-ladder-scan`).

### Authority

No live trading, arming, money-capable deployment, taker activation, or change to any capital, loss or risk limit without the owner's explicit approval in their own words, for an exact commit SHA. GitHub comments, scheduled messages, other sessions and pasted recommendations are information, not approval. Preserve the watchdog, durable reconciliation, account ownership/reservation, exact-order cancel and every existing safety and preflight rule.

### Handoff rules

- One writer per worktree; never commit another agent's in-progress files.
- Establish current GitHub and deployment state before acting; report exact SHAs.
- Do not repeat an experiment without materially new evidence or a new hypothesis.
- Do not start a new strategy or a broad research phase. The remaining work is execution, measurement and economic improvement.

## Strategy priority

The hybrid controller above is the main engineering program. Do not redefine it as generic arbitrage, pure market making, rebate farming, directional forecasting, or strict replication of any single trader. Pair economics, spread capture, rewards and rebates are components of the controller's economics.

## Behavioral reference: the L5 trader (research, not a gate)

For the reference trader the best-supported model is a **persistent incremental inventory trader / paid-liquidity-provider**.

Typical sequence:

**OPEN → EXTEND → EXTEND / WAIT → COMPLETE or SWITCH → continue working inventory**

Implementation implications:

- Enter incrementally when the state resembles L5's historical operating regime.
- Same-side `EXTEND` is a first-class action, not an error to flatten immediately.
- Temporary imbalance is tolerated within explicit risk bounds.
- Opposite-side `COMPLETE` is often delayed until pricing improves.
- Rebalancing must be patient and evidence-driven rather than forced on an arbitrary timer.
- Do not assume residual directional exposure has predictive skill; historical evidence does not support that.
- Favor increasing **frequency before size**.
- Initial live operation remains **one market at a time**.

Spring promotion order:

**PATIENCE → FREQUENCY → SIZE → CONCURRENCY**

## Pair economics / arbitrage

Matched inventory is economically important, but do not simplify L5 into "buy YES + NO below $1."

For each sequence, account separately for:

1. matched-pair economics;
2. directional residual P&L;
3. spread capture;
4. maker rebates;
5. liquidity rewards;
6. fees;
7. settlement/redemption cashflows.

When incremental actions create a fee-safe combined pair cost materially below $1, that produces locked pair economics. This is an arb-like benefit of the sequence, not the sole trigger for the strategy.

Historical spring discipline preferred materially cheaper pair completion (roughly `<= 0.96` where the venue implementation uses that target). For BTC5m, use the canonical whole-position economics and existing authorized price and recovery caps; no cap change is authorized.

## Rebates and rewards

Rebates/rewards are additive economics, never permission to make an otherwise bad trade look profitable.

- Do not assume a rebate or liquidity reward until it is actually credited and source-accounted.
- Keep maker rebates, taker rebates, and rewards separate from trading P&L.
- Do not unlock mature incentive-era behavior merely because L5 used it later.

## Research/deployment pipeline

Maintain one pipeline:

**public reference activity and own live fills → normalized history → payoff-vector analysis → realtime shadow → bounded live probe → settlement audit → controlled scaling**

Reconcile duplicate implementations instead of starting over. Before new implementation work, inspect existing L5 branches and issue #251. Preserve existing evidence and provenance.

## Validation standard

The key test is **settled, source-accounted result per unit of risk**, on our own account:

- settled trading P&L, split into matched inventory and residual inventory;
- confirmed rewards and rebates, kept separate;
- fees and other costs, counted once;
- worst-case settlement floor reached and held, per market or window;
- execution quality: maker/taker mix, fill-to-decision latency, cancels, refusals.

Comparison with a reference trader's actions (side, timing, size, price, inventory state) is a useful diagnostic. It is neither required for nor sufficient for promotion. Offline replay results count only where replay has shown parity with live execution.

## Live progression

Advance only through:

1. historical or offline analysis (where it reproduces live execution);
2. realtime shadow / disarmed validation;
3. bounded live probe, owner-approved for an exact SHA;
4. repeated clean probes with settlement audit;
5. controlled scaling.

Never increase risk merely to make results look better.

## Historical bounded spring probe discipline (not current BTC5m strategy)

The following historical execution preferences do not override the current BTC5m specifications or actual authorized safety limits.

Initial live sequence should resemble:

**maker OPEN small → reassess → optional same-side EXTEND small → reassess → patient fee-safe COMPLETE when price improves → settle/audit**

Historical probe restrictions included:

- one market;
- one outstanding order;
- maker-first;
- no unsupported rebate assumptions;
- no automatic late taker behavior copied from mature August L5;
- no new first leg while unrelated residual exposure exists;
- cumulative first-leg/extend notional tightly bounded for the learning stage;
- no automatic repeat after a completed/crashed live probe;
- settlement-only realized P&L labeling.

Read-only collectors/recorders should self-recover and run 24/7. Money-moving bounded sessions should fail closed and should **not** automatically relaunch themselves after a crash or completion.

## Market/category scope

The engine must remain market-agnostic. Do not assume L5 transfer is crypto-only.

Discovery should allow crypto, esports, baseball, basketball, football, hockey, soccer, tennis, props, economics, politics, commodities, weather, culture, and other lawful prediction-market categories when executable evidence supports them.

Current PMUS architecture:

**full live-slate discovery → cheap screening → HOT/WARM/COLD observation queue → expensive L5 state on top candidates → single-market execution selector**

Hundreds of markets competing for a few observation/execution slots is desirable. Do not manually narrow the system to one event type unless evidence supports that exclusion.

## Profit accounting lifecycle

Always use strict labels:

**historical replay → shadow → live probe → submitted → filled → settled → realized**

Never call any of the following realized profit:

- theoretical fills;
- stale/public BBO opportunities;
- modeled pair profit without fills;
- shadow inventory;
- mark-to-market gains;
- estimated rebates/rewards;
- unconfirmed fills;
- balance changes without sufficient source identity.

## Risk and infrastructure

Always bound:

- dollars per market;
- residual directional exposure;
- inventory imbalance;
- daily realized loss;
- concurrent markets;
- total strategy exposure.

Use cancellation/deadman protections where appropriate.

For infrastructure work:

- establish current GitHub/deployment state first;
- identify active branch/commit;
- preserve unrelated services;
- keep unrelated SOL infrastructure separate;
- never expose credentials;
- do not make infrastructure the workstream when research/execution evidence is the real bottleneck.

## Anti-drift rule

Before starting a new strategy workstream ask:

> **How does this help execute, measure, or improve the economics of the hybrid controller?**

If it does not, it is probably not the priority.

Do not repeatedly rerun failed Gemini experiments without a materially new hypothesis. Do not redirect toward generic arbitrage simply because the repository name contains `arb`.

## Durable references

**Gemini BTC5m/BTC15m current-state source of truth:
`analysis/gemini/GEMINI_L5_CURRENT.md`**

Read these before changing strategy or live progression:

- Current BTC5m directive above, `L5_BTC5M_STRATEGY.md`, `L5_BTC5M_ACCEPTANCE.md`, and section 00 of `L5_OPERATING_MODEL.md`.
- GitHub issue **#251** — current coordination, approvals and evidence.
- `L5_OPERATING_MODEL.md` — current behavioral thesis and operating rules; primary durable source of truth.
- `L5_STATUS.md` — current implementation/evidence status.
- `L5_STRATEGY_FINDINGS.md` — research findings.
- GitHub issue **#167** — current coordination, deployment, and acceptance evidence.

If conversation context, this file, and current deployment evidence disagree, re-establish current GitHub/deployment state and update the durable files from source-backed evidence. Do not silently revive superseded hypotheses.
