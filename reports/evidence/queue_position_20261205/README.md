# Queue position as a fill-time edge input (5 Dec 2026)

Research only. No orders, no deploys. Railway access was read-only and logs only. Public data came from keyless GETs only.

Labels used throughout:
- **Markouts are not P&L.**
- **"Settled" is a per-contract value against the public final price.** It is not realized account P&L.
- **Rewards are MODELED.** They are not P&L until credited. The venue has paid us $0 since 26 Nov.

## Files

| Path | What it is |
|---|---|
| `scripts/l5_btc5m_eval/dynamic/queue_position_btc5m.py` | BTC5m. Uses our own fills with the step-book proxy. |
| `btc5m_queue_proxy.md`, `btc5m_queue_proxy.json` | Output of the BTC5m script. |
| `scripts/l5_sports_eval/queue_position_tape.py` | Hypothetical 1-share maker orders on the recorder tape, plus the reward comparison. |
| `tape_queue_position.md`, `tape_queue_position.json` | Output of the tape script. |
| `tape_ws_status_touch_1800_1940Z.jsonl.gz` | Touch price and displayed size, taken from PMUS_WS_STATUS in the recorder logs. 181 markets. |
| `tape_trade_rows_1800_1950Z.json.gz` | PMUS_TRADE_ROWS log messages, deduplicated. |
| `tape_markets_public_bbo.json` | Keyless `/v1/markets/{slug}/bbo`: state and settlementPx. 156 of 173 markets had expired. |

The tape result reproduces byte-for-byte from these evidence copies. The command is in the script header.

## 1. BTC5m, our own fills (step-level PROXY)

The recorder does not log BTC5m books. PMUS_BOOK_ROWS and LADDER cover BTC15m only. So each fill is classified from the step book (bid, ask, bid_shares, ask_shares, about every 7 s), using the steps at placement and at the fill.

Coverage:
- 1,110 of 1,129 fill rows were classified.
- 2,416 placements across 130 windows.
- CIs are 90%, bootstrapped by window.

| queue class | P(fill) per placed order | fill-time edge, mo60 c/share [90% CI] | settled c/share [90% CI] |
|---|---|---|---|
| TOUCH, queue ahead > 500× our size (767 fills, 69% of fills) | 0.436 | -0.58 [-1.80, +0.57] | -0.42 [-2.69, +1.94] |
| TOUCH, 50–500× | 0.427 | +2.04 [-2.26, +6.41] | +5.15 [-3.15, +14.03] |
| TOUCH, ≤ 50× | 0.404 | -9.13 [-15.31, -2.19] | -1.42 [-16.07, +14.61] |
| BEHIND the touch | 0.568 | -0.88 [-4.45, +2.56] | -3.57 [-11.01, +3.41] |
| IMPROVE (new level) | 0.960 | -3.36 [-9.62, +3.38] | -7.86 [-17.68, +3.62] |
| *fill-time:* level EMPTIED | — | -5.31 [-6.57, -4.07] | -3.34 [-6.00, -0.82] |
| *fill-time:* level SURVIVED | — | -0.43 [-3.23, +2.36] | -2.10 [-8.37, +4.41] |
| *fill-time:* book moved THROUGH our price | — | +5.40 [+3.64, +7.08] | +3.57 [-0.12, +7.33] |

Can a placement-time observable predict the good class? **NO.**
- AUC of "smaller queue ahead predicts the level did not empty" was 0.469 on 4 Dec and 0.488 on 5 Dec.
- The placement-class rankings flip between the two days. For example, BEHIND settled +5.31 on 4 Dec and -15.12 on 5 Dec.

The fill-time class does separate the markout strongly. But it is known only after the fill, and part of it is mechanical, so it is not an action input.

## 2. Sports: our own fills

**Rejected: there is no overlap.** Our live sports fills ran 14–30 Nov, and the sports lane has been locked since 2 Dec. The recorder tape starts at 18:00Z on 5 Dec. Section 3 therefore uses hypothetical orders on the tape instead.

## 3. Deliverable: (family, queue class) → P(fill), fill-time edge, settled value

Setup:
- A hypothetical order buys 1 share at the touch, on each side, at a status snapshot. That is one placement per market per side every 30 s, between 18:00 and 19:33Z, across 160 markets.
- There are two queue classes:
  - **FRONT**: queue ahead = 0. This is an upper bound.
  - **BACK**: we join behind the displayed size, and get no credit for cancels ahead of us. This is pessimistic.
- An order fills when taker volume at our price exceeds the queue ahead, or when a trade goes through our price.
- An order is abandoned if the touch moves 2 ticks away, or after 300 s.
- Edge is the mid 60 s after the fill minus our price.
- CIs are 90%, bootstrapped by market.

| family | queue class | P(fill ≤300 s) | edge60 c/share [90% CI] | settled c/share [90% CI] |
|---|---|---|---|---|
| tennis (ATP/WTA/ITF/UTR/doubles) | FRONT | 0.533 | -1.54 [-2.26, -0.98] | -2.66 [-4.90, -1.49] (7 settled markets) |
| tennis | BACK | 0.440 | -2.53 [-3.29, -1.92] | -2.24 [-5.15, -1.12] |
| table tennis moneyline | FRONT | 0.567 | -3.79 [-5.32, -2.38] | -1.30 [-5.49, +2.19] |
| table tennis moneyline | BACK | 0.506 | -4.99 [-6.70, -3.39] | -3.71 [-8.34, +0.37] |
| TT props (totals, set winners) | FRONT | 0.430 | -6.00 [-7.30, -4.83] | -8.40 [-12.74, -4.13] |
| TT props | BACK | 0.413 | -6.40 [-7.76, -5.13] | -9.22 [-13.50, -5.04] |
| BTC15m | FRONT | 0.832 | +0.12 [-0.62, +0.99] | n/a |
| BTC15m | BACK | 0.668 | -0.33 [-1.39, +0.89] | n/a |

Split by fill-time class:
- **When our level is EMPTIED**, every sports family is negative: tennis about -2.7 c, TT moneyline about -5.3 c, TT props about -6.7 c.
- **When it SURVIVES**, edge is about 0 to +2 c.
- **BACK fills are almost all EMPTIED** (96–97%). Joining behind a displayed queue fills mainly when the level gets swept.

Can a placement-time observable predict the good class? **NO**, tested on a time split at 18:47Z.
- **Observable:** queue ahead divided by (taker volume at that price in the prior 60 s + 1).
- **AUC for SURVIVED:** 0.583 in-sample (H1), 0.527 out-of-sample (H2).
- **Edge for the "queue being worked" half:** worse than the other half in both splits (H1 -4.78 vs -4.22; H2 -4.55 vs -3.26).
- **No queue class has a positive placement-time edge** in any sports family.

## 4. Rewards at our size versus measured adverse selection

**Assumptions:**
- Our size is 1 share. That is the median live sports fill size.
- The order rests at the touch.
- **Our reward share** = 1/(displayed touch + 1).
- **E_cal** = rate fitted to actual 14–18 Nov payments × late-Nov calibration ratio (ATP 0.008, others pooled 0.365). This is the only calibrated figure.
- **S** is an uncalibrated upper bound, shown for context.
- **AS** = -(sum of +60 s markouts) / resting share-hours.

All values are $ per resting share-hour.

| programme | median touch | mean share | S (upper bound) | E_cal | AS BACK [90% CI] | reward > AS? |
|---|---|---|---|---|---|---|
| atp_wta_moneyline_live | 1586 | 0.109 | 5.03 | 0.00033 | 0.281 [0.078, 1.023] | NO |
| itf_ml_live | 683 | 0.126 | 2.19 | 0.00263 | 0.507 [0.391, 0.857] | NO |
| utr_moneyline_live | 198 | 0.146 | 1.46 | 0.00267 | 0.488 [0.272, 0.812] | NO |
| doubles_moneyline_live (1 market) | 23 | 0.127 | 1.78 | 0.01547 | 0.096 | NO (1 market only) |
| table_tennis_moneyline_live | 2427 | 0.164 | 0.56 | 0.493 | 2.182 [1.535, 2.811] | NO |
| setka_totals_live (TT props) | 1 | 0.491 | 0.78 | — | 1.300 [0.995, 1.668] | NO, even at the upper bound |
| table_tennis_set_winners_live (TT props) | 1 | 0.488 | 0.39 | — | 0.628 [0.429, 0.893] | NO, even at the upper bound |

Two caveats apply:
- The live-phase programme is assumed for every tape row; the phase was not checked per row.
- The TT props touch is often about 1 share, so our share is high, but the pool is tiny ($8 and $4).

**Verdict:** for every reward-eligible tennis, table-tennis and props programme on the tape, the calibrated reward at our size is below the measured adverse selection at that size, by about 4× (TT moneyline) to about 850× (ATP/WTA). For TT props, even the uncalibrated upper bound is below it.

## Bottom line for the action evaluator

Use the table in section 3 as the fill-time edge prior for maker fills at the touch:
- tennis about -1.5 to -2.5 c/share;
- TT moneyline about -4 to -5 c/share;
- TT props about -6 c/share;
- BTC15m about 0;
- BTC5m at the dominant queue class (TOUCH > 500×) about -0.6 c, with a CI that includes 0.

Neither queue position nor the queue-to-volume ratio at placement predicts the good class out of sample. Queue position should **not** gate actions. Rewards do not offset the adverse selection.
