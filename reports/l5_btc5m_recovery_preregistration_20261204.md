# PRE-REGISTRATION: BTC5m dynamic loss-recovery hypothesis (frozen 2026-12-04)

**Status: FROZEN.** This document, the evaluator and every module it imports are fixed at the commit that adds this file. Nothing here may be tuned against outcomes. Any change to the trigger, the sizing, the fill rule or the decision rule is a **new** hypothesis. A new hypothesis needs a new pre-registration and fresh windows.

## Origin (in-sample; this data can never count as confirmation)

- Source: `reports/l5_btc5m_escape_hatch_20261204.md`, 46 reproducible windows of 2026-12-04 (campaigns 1505z and 1800z).
- Re-running the frozen evaluator on that data gives the baseline below. It is reported only to prove the evaluator reproduces the study.

| Arm | Triggered | Σ Δsettled | Expected at mid | P(sim ≥ obs) | Winners | Losers | Largest window share |
|---|---|---|---|---|---|---|---|
| H1 taker | 19 | +0.1220 | −0.0279 | 0.119 | −0.0112 | +0.1332 | 0.50 |
| H2 maker | 19 (13 filled) | +0.1006 | +0.0051 | 0.228 | +0.0019 | +0.0987 | 0.57 |

## Hypothesis

When a BTC5m position first deteriorates, one whole-position-improving purchase, sized dynamically and executed under live constraints, **raises realized net profit**. The controller otherwise continues unchanged.

The objective is **realized net profit**. Worst-case reduction alone does not confirm the hypothesis.

## Frozen definitions

**Evaluator:** `scripts/l5_btc5m_recovery_prereg_eval.py` at this commit. Its imports are the `l5_btc5m_escape_hatch`, `l5_btc5m_winners_losers`, `l5_btc5m_sizing_audit` and `l5_btc5m_opportunity_audit` modules at this commit. Evaluation must run from a detached worktree of this commit, so later edits to shared modules cannot change it.

**Window eligibility:** a live BTC5m window whose own fills reproduce its settled result. Settled values come from the campaign metrics `settled_net_usd` where available.

**Trigger:** the first decision step meeting all of:
- t ≥ first fill;
- t < 270 s;
- a usable book;
- inventory held;
- whole-position mark ≤ −0.01, where mark = mid·payoff_up + (1 − mid)·payoff_down, with fees in cost.

**H1 (primary), taker:**
- **Side and quantity:** the buy (side and quantity) that maximises the post-trade worst case, on a 0.01 grid. Only a buy that raises the worst case qualifies; otherwise nothing.
- **Limits:**
  - ≤ 0.75 × displayed depth;
  - ≤ $0.10 notional;
  - live caps: side $0.30, aggregate $0.55, worst ≥ −$0.20.
- **Fee:** 0.11·p·(1−p).
- **Execution:** taken once, as an add-on.

**H2 (secondary), maker:**
- Same side and quantity, resting at that side's own bid.
- Filled if that side's offer trades at or below the bid within 30 s of the trigger.

**Test**
- The sum of settled deltas is compared with outcomes simulated at the trigger-time mid: 20,000 draws, seed 3.
- P is the one-sided P(sim ≥ observed).

## Data and sample size

- **Eligible data:** only windows that start **after** this commit, from normal campaign STEP and SESSION_REPORT logs. There is no shadow service and no additional venue polling.
- **Minimum sample:** **53 triggered windows**, about 130 eligible windows at the observed rate. This is the sample that detects the in-sample effect at about 2σ.
- **Before the minimum:** results are descriptive only. There are no verdicts and no parameter changes.
- **Campaign configuration:** if the live campaign configuration changes (clip, caps, pair rule, fee, entry timing), results are reported separately per configuration.

## Decision rule (all conditions, evaluated per arm)

1. At least 53 triggered windows.
2. Σ Δsettled > 0.
3. P < 0.05.
4. No single window contributes more than 35% of the gain.
5. Σ Δsettled > 0 in both chronological halves of the triggered windows.

If an arm fails, it is rejected on that data, and no variant is fitted to the same data.

If H1 or H2 passes, enabling the recovery capability for a bounded live probe still requires **separate explicit authorization**. The live probe's own fills and settlements then become the realized measure.

## Relation to the opt-in controller capability

The controller capability (`straddle_recovery_mode`, default OFF, on a development branch) implements the same trigger and whole-position sizing. It adds the protections the live system needs:
- outstanding and uncertain orders;
- maker preference;
- one recovery episode per window;
- every existing limit.

Its existence does not change this hypothesis, and it is **not active** anywhere.
