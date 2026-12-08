# BTC5m exp40: resting at-bid maker fills, pre-registration (2026-12-08)

A **targeted live measurement**, not a strategy and not a baseline campaign. Offline preparation only: nothing here is deployed, armed or approved. No order ids, balances, credentials or raw logs are committed.

## Question
Do resting, non-rejected maker buys that join the best bid have value at or above 0 per filled share after adverse selection? Context: `analysis/l5/btc5m/continuous_accum_20261208/README.md` (branch `dev/l5-btc5m-continuous-accum`). The calibrated fill rule (reject if priced above the step bid; otherwise fill on a print at the price) rests on 11 at-price observations. Every continuous-accumulation arm depends on this fill class.

## Candidate
- Code: `7c53618e` = `c4565cbc` (the live lane) + the reporting-only commit "log guard refusal detail and opening-leg favourite/underdog class". It is a fast-forward. It changes no decision, limit or gate. Its tests pass, and the full-suite result is in the approval package.
- **No behaviour change is proposed.** Openings already join our step's best bid (`straddle_join_ticks` = 0). Venue rejects happen when the offer falls to our price between the book read and the insert. A pricing rule cannot prevent that without re-reading the book, so it would be a new mechanism. Rejected orders are **excluded** from the sample and counted separately as a reject rate. `L5_BTC5M_OPEN_AFTER_REJECT_GUARD_S` does **not** reduce rejects: it only drops a re-open of the same side at a lower price after a reject. It stays at its live value, since changing it changes which orders exist.

## Sample definition
A **qualifying order** is a post-only BUY placed by the lane (opening `STRADDLE_LEG`, requote or extend) with:
- price at or below the best bid of the step that priced it;
- a venue acknowledgement, and no reject;
- a venue create time and a terminal time (fill, cancel or expiry);
- recorder tape (`PMUS_TRADE_ROWS`, `PMUS_WS_BOOK_LOG`) covering its whole lifetime;
- a settled market.

Completions resting at the 0.96 cap are a **secondary stratum**. They are reported separately and never pooled with at-bid joins.

Target: n = 40 primary orders. Expected yield: in the 16:30Z and 18:45Z campaigns, 62 orders were placed at the bid over 24 windows and about 10 were rejected. That is about 2.2 qualifying orders per window, so about 18 windows. Plan **two 12-window campaigns** (24 windows, about 2 h of trading). The arming generator is fixed at 12 windows, and `MAX_CAMPAIGN_WINDOWS` is 24. Stop the experiment early once n = 40 qualifying orders are reached at a campaign boundary. No new campaign is armed just to top up the sample.

## Metrics and estimators (fixed in advance)
1. **Fill probability** p_fill = filled / qualifying. Report a Wilson 95% CI. Also report p_fill given an at-price print without a trade-through (the n = 11 quantity), with its own CI. A partial fill counts as filled, and its filled fraction is reported.
2. **Reject rate** = rejected / (rejected + qualifying), by phase (opening or later).
3. **Markouts**, per filled share, as the mid of the same side at fill + 5 s and fill + 60 s, minus the fill price. The mid comes from the recorder book log, using the nearest snapshot at or after the target time within 2 s, otherwise missing. Report the mean, the median and a 95% CI from a window-clustered bootstrap (10,000 resamples).
4. **Value at settlement** per filled share = settlement payoff (1 or 0) − fill price − fees (0 for a maker fill unless the venue charges one). Use the same clustered bootstrap. **This is the primary endpoint.**
5. **Completion opportunity** after each primary fill: whether, before the window ends, the opposite side's best ask or a print reached a price giving a pair cost ≤ 0.96 (and ≤ 0.98, ≤ 1.00 for information). Report the share and the time to first opportunity. Report separately whether our lane actually completed (maker or taker).
6. **Settled economics**, split as in the validation standard: matched-pair P&L, residual P&L, fees, and rewards/rebates only if credited. Settlement-only labels.
7. **Execution quality**: decision-to-ack latency, lifetime distribution, and cancels.

Join keys: venue order id and create/last-transact times from the lane's session report; trade prints and the book from the recorder, by market slug and time. An order whose lifetime is not fully covered by the tape is excluded and counted as a coverage gap.

## Decision rule (primary endpoint, per filled share at settlement)
- **Supports** "at-bid fills have value ≥ 0": point estimate ≥ 0 **and** the 60 s markout mean ≥ 0.
- **Refutes**: the 95% CI upper bound < 0, or both the 60 s markout and the settlement value have an upper bound < 0.
- **Otherwise inconclusive**. This is the expected outcome.

Whatever the result, this does not promote any accumulation rule. A "supports" result only licenses the next bounded step: re-running the continuous-accumulation replay with the calibrated fill model.

## Power (honest)
About 70% of at-bid orders filled before (43/62), so expect about 28 fills from 40 orders. A binary settlement payoff has a per-share SD near 0.5, which gives an SE of about 0.09 per share (more with window clustering). The test detects only edges larger than about ±0.18 per share. Plausible edges are a few cents. **40 orders cannot establish or rule out profitability.** They can:
- narrow p_fill to about ±0.14;
- grow the at-price fill sample from 11 to about 30;
- detect gross adverse selection, such as fills that settle at a loss of 0.2 or more per share.

## Stop rules (existing limits; none is changed)
- Clip $0.05; window loss $0.20; side $0.30; unmatched $0.10; account and campaign $0.60. Current equity room is about $0.38, so in practice that binds first.
- `L5_BTC5M_CAMPAIGN_LOSS_HALT` at $0.60 per campaign. The persistent envelope's `max_daily_loss_usd` of $0.60 applies across both campaigns on the same UTC day.
- The watchdog, reconciliation, exact-order cancel, `NOT_AFTER` expiry and no-auto-relaunch all stay as they are.
- A manual stop and no second campaign if: the first campaign halts on loss; there is any reconciliation or ownership fault; or the recorder tape is missing for more than 2 windows. Tape is required for every metric; the 21:05Z campaign had none.

## Analyzer (`analyze.py`) and the 2026-12-08 validation run (added 2026-12-08, offline)

`analyze.py` joins three sources offline: the lane's `L5_BTC5M_STEP` and `SESSION_REPORT` logs (service `09271601…`), the recorder tape `PMUS_LADDER_ROWS` (4-rung book) and `PMUS_TRADE_ROWS` (service `71b6ea99…`), and settlement (`MIDWINDOW_SETTLEMENT`). For every order it computes the following, separately for OPENING and COMPLETION orders. COMPLETION means the opposite side was already held at the order's venue create time.
- The book at decision, placement and fill: bid, ask, spread, mid, 4 depth rungs, and L1/L4 imbalance.
- Book staleness: the tape age and the lane's `stream_age_s`. Distance from the best bid in ticks.
- Signed taker flow over the prior 5, 15 and 30 s.
- An **ESTIMATED** queue (size displayed at our price, minus prints at our price). This is never the actual queue.
- Mid markouts at +1, +5, +15, +30 and +60 s after placement and after fill.
- For opening fills, the minimum opposite-side pair cost and the first time it reached ≤ 0.96, 0.98 and 1.00, from both the ask and the prints.
- Settled economics: matched, residual and fees.
- Comparable non-fills: our own unfilled orders, with a COUNTERFACTUAL value if filled. Also COUNTERFACTUAL shadow at-bid placements on the other side at each opening, with an estimated would-fill.

Per-order rows carry order ids, so they go to scratch only. Committed: `results_20261208.json` (campaign-level aggregates).

**Pipeline validation.** Settlement arithmetic from venue-confirmed fills and the tape-inferred outcome matched the lane's own settlement P&L in **24/24** windows where the lane reported one. The other 12 windows had no lane value in the saved logs. The at-price-print fill rule reproduced: 46/46 orders with an at-price print and no trade-through filled.

**Data availability.** All three campaigns (16:30Z, 18:45Z, 21:05Z) have recorder tape for all 12 windows. The note that the 21:05Z campaign had none is wrong for the ladder and trade tape: it is present, 21:03–22:08Z. **Coverage defect:** the ladder emitter caps at 40 rows per market per 5 s emission and keeps the newest ones. 1862/2063 emissions hit the cap, so about 1 s in every 5 s of book states is missing. The trade tape hit its cap of 200 in 72/2002 emissions. Markouts use the nearest snapshot at or after the target within 2 s, so they are mostly unaffected. Queue estimates and "whole lifetime covered" are weakened. The coverage rule used is: no gap over 15 s. Raising `cap_per_market` is a recorder config change, it is not made here, and it needs its own decision.

**Aggregates, 36 windows, by role. Settlement arithmetic, not realized P&L.**

| | Opening | Completion |
|---|---|---|
| placed / venue-rejected | 67 / 16 (24%) | 39 / 1 |
| qualifying (acked, at/below bid, covered) / filled | 47 / 34, p_fill 0.72 [0.58, 0.83] | 37 / 29, 0.78 [0.63, 0.89] |
| median time to fill | 1.1 s | 4.0 s |
| fill markout +5 s / +60 s (mean, window-clustered 95% CI) | −0.014 [−0.030, 0.001] / −0.048 [−0.111, 0.019] | −0.007 / +0.072 |
| settlement value per filled share | −0.18 [−0.32, −0.03] | +0.19 [+0.02, +0.35] |
| non-fills: placement markout +5 s | +0.090 [+0.068, +0.115] | +0.151 |
| opening fills reaching pair ≤ 0.96 / ≤ 0.98 / ≤ 1.00 | 28/34, 31/34, 34/34; median 6.8 s to ≤ 0.96 | |

Campaign totals: matched +0.111, residual −0.130, fees 0 over 36 windows. Shadow other-side at-bid placements: 51, of which 28 would fill (estimate), value +0.04 [−0.09, +0.18].

Reading:
1. Openings show classic adverse selection. The orders that fill are the ones the market moves through (opening fill value −0.18 per share, CI below 0). The orders that don't fill are the ones the market moves away from (placement markout +0.09). Opening and completion per-leg values are **not separable**: the opening is the side that got hit first, so the completion is usually the winning side. Pair economics are the meaningful unit, and they are the matched/residual split above.
2. The lane's quote age is about 0.02 s at the median and never exceeded 1 s. Staleness at decision is not a live failure mode at this latency, and candidate rule R3 has no adverse stratum to evaluate.
3. n is small. Nothing here promotes a rule.

## Engineering decisions this output feeds (pre-registered candidate rules)

Every rule is **default-off**, needs its own owner approval to enable, and is evaluated **per available window** as well as per fill. The window-level statistic is the change in settled window P&L (matched + residual − fees) when the rule is applied counterfactually: orders the rule would have blocked are removed, along with all their downstream fills in that window. A rule is evaluated on windows not used to choose its threshold. The thresholds below are fixed now, before exp40 data arrives.

| Id | Candidate rule (default off) | Feature | Evaluation | Promote to "propose" only if |
|---|---|---|---|---|
| R1 | Don't join the bid against adverse flow: skip or delay an opening whose signed 15 s taker flow on our side is < 0 | `flow_at_placement.flow_15s` | fills: 60 s markout and settlement value, adverse vs other; **windows**: Δ settled window P&L with R1 applied, clustered bootstrap | the adverse stratum's 60 s markout CI upper bound < 0 **and** the window-level Δ P&L mean > 0 with the 95% CI lower bound > −0.005 per window, over ≥ 24 new windows. On 2026-12-08 the sign is the **opposite**: adverse-flow fills had mo60 +0.009 against −0.093 for the rest. R1 is not supported so far. |
| R2 | Don't join a thin bid against a heavy offer: skip an opening when L1 imbalance on our side < −0.5 | `at_placement.book.imbalance_l1` | same as R1 | same as R1. On 2026-12-08: mo60 −0.072 (adverse) vs −0.029, settlement value −0.14 vs −0.21. Inconclusive. |
| R3 | Cancel on stale: cancel a resting opening when the lane's book age > 1 s or the tape mid moves ≥ 2 ticks against us before a fill | `lane_quote_age_s`, placement markouts | same as R1, plus the cancel count | adverse fills carry quote age > 1 s in ≥ 20% of fills. On 2026-12-08: 0/34, so R3 stays parked unless latency changes. |
| R4 | Patient completion window: when an opening fills, hold the completion bid at pair ≤ 0.96 for at least the 75th-percentile time-to-≤ 0.96 before any taker completion | `completion_opportunity.first_le_0.96_s` | windows: Δ P&L vs the live taker-completion path, and the strand rate | ≤ 0.96 is reached in ≥ 80% of opening fills (2026-12-08: 28/34 = 82%) **and** Δ window P&L > 0. This is evidence for tuning completion patience only, inside existing limits. |
| R5 | Re-read before insert: refresh the book immediately before a post-only insert to cut the 24% opening reject rate | reject rate, `step_log_minus_create_s` | reject rate per window; it changes which orders exist, so it is a new mechanism (see Candidate) | only as a separate, owner-approved code change after exp40. Recorded here so the measurement exists. |

The decision rule for each: **adopt** (as a default-off flag, proposed to the owner with its evidence) only if both the per-fill and the per-window criteria hold. **Reject** if the per-window 95% CI upper bound is < 0. Otherwise the rule is **inconclusive** and nothing changes. No rule is enabled by this document.

Packages A and B (arming template, pre-arm checklist with the recorder check, stop rules and rollback) are in `CAMPAIGN_PACKAGES.md`.
