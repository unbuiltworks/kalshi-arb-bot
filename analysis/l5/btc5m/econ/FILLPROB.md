# BTC5m maker fill-probability estimator (DEFAULT OFF, logging only)

## Files

| file | role |
|---|---|
| `src/l5_btc5m_fill_prob.py` | The estimator. |
| `tests/test_l5_btc5m_fill_prob.py` | Its tests. |
| `fillprob_calib_data.py` | Builds `fillprob_calib.csv`, which is sanitized: per-window sequence numbers, no order ids. |
| `fillprob_fit.py` | Fits the model and runs the checks. Output is in `fillprob_fit_out.txt`. |

## Model

The model is a constant-hazard (exponential-survival) Poisson GLM. Cancelled orders are censored at their resting life.

    lambda = exp(b0 + b1*passive_dist + b2*log1p(queue_ahead)/7 + b3*(spread_ticks-1)
                 + b4*time_left/300 + b5*touch_change_rate)
    P(fill <= H) = 1 - exp(-lambda * min(H, time_left))

- `passive_dist` is ticks behind the own-side touch, capped at 10 and divided by 10. It is 0 when the order is at or improving the touch.
- `touch_change_rate` is the number of own-side touch changes per second over the trailing 30 s (`TouchRate`).
- `classify()` labels an order **PASSIVE** when it sits behind the touch and **COMPETITIVE** when it is at or improving the touch.

## Calibration (our own orders, campaign b2130c63)

The sample is 54 maker orders: 27 filled and 27 cancelled. They were joined to their first resting step sample, which gives distance to touch and displayed size, and to the step book, which gives spread and touch-change rate. The fit uses ridge 1.0 on the slopes.

| coef | value |
|---|---|
| const | −1.05 |
| passive_dist | **−3.05** |
| log_queue | −0.03 |
| spread_x | −0.14 |
| time_left | −0.83 |
| touch_rate | +0.23 |

| class | orders | fills | exposure | hazard /s | P(fill ≤ 30 s) |
|---|---|---|---|---|---|
| COMPETITIVE (at/improving) | 34 | 18 | 60 s | 0.30 | ≈1.00 |
| PASSIVE (behind) | 20 | 9 | 482 s | 0.019 | 0.43 |

Leave-one-window-out check of P(fill ≤ 30 s), on 31 orders that have an uncensored 30 s label:

| predictor | Brier |
|---|---|
| fitted model | **0.037** |
| PASSIVE/COMPETITIVE class rate | 0.137 |
| constant rate | 0.168 |

Distance to the touch carries almost all of the signal. Queue size and spread add nothing measurable at this n.

## Caveats (read before using it)

- **n = 54 and 27 events.** The coefficients are a weak prior, not a validated model. In particular, `time_left` and `touch_rate` are not distinguishable from zero.
- **The label set is biased.** It drops 23 orders that were cancelled before 30 s without filling, and most of those were COMPETITIVE orders cancelled within seconds. The evaluation set is therefore enriched for fills. The Brier advantage is real in ranking terms, but the absolute COMPETITIVE probability (≈1.0) is overstated.
- **COMPETITIVE fills are fast and likely adverse.** 10 of 27 fills came less than 1 s after insert, which fits taker flow hitting a fresh quote. A high P(fill) is not the same as a good fill. Pair this estimator with post-fill markout before using it to choose a price.
- Queue position is approximated by *displayed size at the touch at the first sample*. Our real queue position is unknown: we join last, behind a median of about 270 shares.

## Wiring (no behaviour change)

`src/l5_btc5m_hybrid_exec.apply` reads `L5_BTC5M_FILL_PROB_LOG`. When it is `1`, `true` or `on`, each repriced maker BUY's trace entry (`hybrid_exec.orders[*]`) gains:

    fill_prob: {class, ticks_behind, p_fill, horizon_s}

When it is unset (the default), nothing changes. Orders are identical with the flag on and off, and a test asserts this. The estimator never raises: bad input gives `p_fill: null` and `class: UNKNOWN`. Time left is read from `book.time_left_s` or `book.t_in_window_s`. Touch rate is read from `book.touch_change_rate` when the caller supplies it, and otherwise falls back to the neutral 0.2/s. The executor does not supply it yet.

Selective execution can consume `class` and `p_fill` to separate passive from competitive maker orders. Using them to *choose* a price or rung would change behaviour. That needs settled evidence and owner approval for an exact SHA, and it is not done here.
