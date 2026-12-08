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
