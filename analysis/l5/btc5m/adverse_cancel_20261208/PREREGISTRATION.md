# Pre-registration: cancel / step back a resting maker OPENING bid on adverse tape (BTC5m, 12-08)

Written before any trigger was evaluated on the tapes (2026-12-08, base 7c53618e). OFFLINE only.
Completion logic is FROZEN: rules apply to OPENING and same-side EXTEND resting orders only.

## Data and split
- Our 36 live campaign windows on 12-08 (C1630, C1845, C2105; 12 windows each), lane SESSION_REPORT/STEP logs, recorder ladder (4 rungs) and trade tape, venue BRTI 1 s index and settlement.
- TRAIN = C1630 + C1845 (24 windows). TEST = C2105 (12 windows), opened once, after the rule set below is frozen.
- Secondary (larger n, modelled): hypothetical at-bid OPENING bids every 5 s (t = 10..235 s) on both sides, on every 12-08 tape window. Train = windows before 21:00Z, test = 21:00Z onward.

## Latency model
- Cancel latency L_c measured from our lane logs: `cancel_sent_at` to the venue's terminal `lastTransactTime` on CANCELED orders.
- Observation latency 0.04 s (measured print receipt p50) + 0.02 s compute. Base total = 0.06 s + L_c drawn from the measured distribution.
- Sensitivity: total 0.05 / 0.2 / 0.5 / 1.0 s. Plus a STEP-CADENCE mode: a trigger is acted on only at the lane's next logged step.
- A fill whose venue time precedes the cancel landing COUNTS (lost race).

## Triggers (own-side view; evaluated on tape events after venue createTime, before order end)
- T1a/T1b PRINTS: own-side taker-sell prints at prices >= our price, summed over the last 1 s, >= 50 / 200 shares.
- T2a/T2b BID_DEPLETION: displayed size at our price <= 50% / 25% of its size at placement (or the level disappears).
- T3a/T3b INDEX: BRTI 60 s average (as of now - 1.7 s) moved against our side since placement by >= $5 / $10.
- T4a/T4b FLOW (opposite-side ask lifts = taker sells of our side): signed own-side flow over the last 2 s <= -200 / -500 shares.
- T5a/T5b MID_DROP: own-side mid <= placement mid - 0.01 / - 0.02.
## Actions
- CANCEL: exact-order cancel; no re-entry by the rule (the lane's own next decision is not modelled).
- STEP_BACK: cancel and re-place one tick lower when the cancel lands. The new order fills on the first own-side sell print at or below its price (calibrated rule, 7/7 live), with a queue-aware sensitivity (prints at price must exceed displayed size ahead; a through-print fills). It lives until the original order's end or 5 s, whichever is later.

## Accounting
- Settlement arithmetic on fills (no fees: maker 0 bp). Pairs matched FIFO; an avoided opening fill removes the completion fill it triggered; a step-back refill keeps that completion at the actual completion price.
- Metrics: markout of retained vs avoided opening fills (book mid at fill + 5 s / 60 s); stranded loss avoided; matched-pair profit sacrificed; net per AVAILABLE window; opening fills per window.
- Two tolerance views: (A) at most 1 matched pair lost on TEST; (B) dollars: stranded loss avoided >= matched-pair profit sacrificed.

## Decision rule (frozen)
A rule is ROBUST only if all hold:
1. net per available window improves on TRAIN and on TEST, at base latency and at 0.5 s;
2. it beats a placebo that removes the same number of opening fills at random (2,000 draws; pooled one-sided p < 0.10);
3. mean 5 s markout of the fills it avoids is negative and that of the fills it keeps is higher than baseline;
4. it passes (A) or (B), reported separately.
Otherwise analysis only; no implementation. Ten trigger variants x two actions are tested; multiplicity is stated with the results.
