# ATP / tennis-singles hybrid brain: smallest configuration with positive net? (3 Dec 2026)

Branch `analysis/l5-atp-hybrid-20261203`, from `dev/l5-edge-taker-visibility` @ `86601f8a8`. Analysis only.
No `src/` edit, no order, no Railway call, no deploy. Public gateway: 18 read-only settlement look-ups (≤ 1 req/s).

Labels:
* **SIMULATED**: tape replay of the existing Engine's rules, using its own functions. Nothing filled; nothing realized.
* **MODELLED reward**: the corrected scorer × calibration 0.43 (applied once) × the verified account × UTC-day $1 floor. Never realized.

Files are in `analysis/l5/sports/atp_hybrid_20261203/`:
* `sim.py`: replay;
* `result.json`: all configurations, with per-market rows for the key ones;
* `reward_payable.txt`: payable-reward table;
* `settle_extra.jsonl`: venue `settlementPx` for the 2 Dec and ITF markets.

To reproduce: `ATP_S=<scratch> python3 analysis/l5/sports/atp_hybrid_20261203/sim.py`.

## 0. Answer

1. **Only the existing edge TAKER has positive simulated trading net in tennis singles, and it is tiny.** With the taker only (D), or the hybrid with the vol pause off (E), the result is:
   * **+2.2c per contract [90% CI +1.5, +2.9]**;
   * **+$0.047 per market-hour [+0.018, +0.083]**;
   * 8 round trips in 15 markets / 11.7 market-hours (FIT, 29 Nov).

   It is net of both taker fees and settled. Adding the hybrid's maker part (E) does not help: +$0.043/h. Maker inventory blocks taker entries, because the taker enters only when flat.
2. **Every maker configuration is ≤ 0 or ~0:**
   * **A** (current favourite-simple): **−10.6c/ct [−24, −0.6]**, **−$0.15/h [−0.30, −0.01]** with the vol pause off. With it on: −$0.056/h [−0.11, +0.003] on only 2.8 contracts.
   * **B/C** (EDGE_ACCUM, owner threshold 0.5c): 8 fills in 1 market, **+$0.003/h**. Effectively nothing trades: the conservative edge rarely clears even 0.5c, and TREND plus the edge filter refuse the rest.
3. **Rewards at our size are not a positive contributor.**
   * In C, REWARD_LED **never** admitted a side: 4,275 × `p_clear_below_min` and 59 × `trading_loss_too_large`.
   * Conservative modelled reward on what the maker actually rested is **≤ $0.006 per market-hour**.
   * Even quoting 2 contracts on both touches for 12 ATP market-hours a day gives E[payable] ≈ **$1.2/day** (P(day ≥ $1) = 0.58). The inventory cost of that quoting at the measured tennis cost (−1.5 to −2.0c per filled contract, about 12 contracts/h) is about **$2–3/day**. That is negative, and it is not an existing configuration: `_ea_reward_led` uses the single-market p_clear.
   * **NHL:** no live NHL tape with both books exists. The only NHL tape is MIN-CHI, pregame, 40 min. Its MODELLED live reward at 2 contracts is an upper bound of **$0.03 per game**, with P(day ≥ $1) ≈ 0.001. **Payable ≈ $0.**
4. **Binding constraints.**
   * **Maker: adverse selection.** Spread capture is +3.1c/ct, but the settled result is −10.6c/ct. Reward share at a $1 residual cap is ~0.
   * **Taker: signal frequency × the $1 per-trade cap.** There are ~0.7 qualifying signals per market-hour. The round-trip rule rejects 212 edge-passing passes. The fair band, widened by Kalshi disagreement, rejects 1,567 passes.
   * The **20-attempt global latch** (`PMUS_EDGE_TAKER_MAX_TRADES=20`, persisted, owner reset) caps the taker at about **$1.5 total** before a reset.
5. **The vol pause (0.03) kills the taker in tennis.**
   * It is active in **59%** of in-play samples (8,273 of 14,010).
   * **All 11 taker signals fell inside a pause.** D with the pause on: 0 trades. D with `PMUS_EDGE_TAKER_IGNORE_VOL_PAUSE=1`: identical to pause off (+$0.047/h).
   * For the maker, the pause only shrinks volume: A loses less (−$0.056 vs −$0.153/h). B/C go to 0 fills.
6. **Smallest configuration with the best credible net:** the existing `deployed_env_atp` taker-only profile plus ONE flag (§4). Its expectation is **about +$0.05 per market-hour, i.e. cents to ~$0.5 per day**.

   The evidence behind it:
   * one 1.75 h tape on 29 Nov (in-sample for the tennis taker parameters);
   * no out-of-sample trade: the 2 Dec TEST has 3 selectable ITF markets, 0.6 h and 0 trades;
   * a 2-sample latency sensitivity drops it to +1.9c/ct with a CI spanning 0 ([−0.3, +4.3]).

   **Plainly: no configuration within the existing caps has a credibly positive net of material size.** The taker is positive per contract on thin in-sample evidence. Maker and reward-led configurations are negative or zero. Rewards are ≈ $0 payable at our size under the $1 floor.

## 1. What was replayed

**Data.**

| Set | Window | Markets (selectable, bid in 0.20–0.80) | Market-hours | Sampling | Settled |
|---|---|---|---|---|---|
| FIT | 29 Nov 14:00–15:45Z tri-venue frames (`rec_tennis/frames`): ATP Challenger ×10, ITF W ×5 in-play | 15 (23 in tape) | 11.7 | ~3 s; PMUS top 3, intl top + book ts, Kalshi top | 15/15 (venue) |
| TEST | 2 Dec 18:12–18:46Z capture (`eecap/out`): ITF only | 3 (4) | 0.62 | ~7 s; PMUS 5 levels | 3/3 (venue, fetched today) |
| NHL | none live. `rec/` holds only `nhl-min-chi` 29 Nov 15:05–15:45Z, **pregame** (start 19:00Z) | 0 | 0 | — | — |

No other tennis tape with both books exists in scratch; a scan of every file over 200 kB was made.

**Engine functions called:**
* `pmus_sports_live_fair.combine`: fair band; intl primary, Kalshi confirmer; fair age = time since the intl book timestamp;
* `Engine.best_bid_admit_simple`: with AS 0 and MIN_EDGE 0, the deployed values;
* `pmus_directional_alloc`: `favorite_side`, `trend_state`, `edge_cfg`, `edge_signal`, `edge_qty`, `edge_price`, `reduce_signal`, `exit_decision`;
* `pmus_rn1_replica.committed`: $1 residual and $12 caps;
* `pmus_sports_phase.pause_until`: vol pause;
* `pmus_fees.taker_fee_order`;
* `pmus_sports_rewards.ladder_quote_estimate`;
* `pmus_reward_campaign`: `cons_rate`, `day_dist`, `sigma_for`;
* `pmus_reward_adjusted.edge_joint_row`: REWARD_LED.

**Re-stated orchestration (reduced).**
* One engine pass every ≥ 5.5 s.
* `_et_pass` first:
  * one position, entry only when flat;
  * tennis 2c threshold;
  * round-trip rule (catch-up 0.6, slip 0.5c, min RT 0.5c);
  * size min(2, $1/ask, displayed);
  * exit when the edge is gone, at 30 s unless ≥ +1c, or at 300 s.
* Then the maker:
  * favourite or edge side;
  * a 3-level ladder at touch − 1 tick, or the `edge_price`, re-centred on move;
  * clip 0.2, or `edge_qty`;
  * pairing hedge ≤ 0.97 − average;
  * EDGE_REDUCE maker exit;
  * TREND block; AVGDOWN 0.01;
  * INTL_RECHECK cancels between passes;
  * REWARD_ADJ_ALLOC → level 0 only for a non-edge side (below the floor);
  * REWARD_ADJ_RANK changes market order only, so it is inert in a one-market replay.
* Pauses hold new exposure only.
* `PMUS_TWO_SIDED_WS` is unset in both env files, so the WS jump pause is off. A jump sensitivity is in `result.json`: no change for D.

**Fill model (no invention).** A maker bid fills only in these cases:
* (a) the opposite touch trades through its price;
* (b) its level and every level above it are cleared, with market `sharesTraded` exceeding the displayed size ahead of us;
* (c) at an unchanged touch, displayed size falls together with traded volume beyond our queue position.

A taker fills at the **next** sample's touch if it is within the limit and the displayed size. An unfilled exit is retried.

Threshold note: `edge_cfg` rejects threshold ≤ 0 and falls back to 2c. 0.5c (owner), 0.1c, 1c and 2c were run; 0.1c through 1c give identical B/C.

## 2. A–E comparison (FIT 29 Nov, 15 markets, 11.7 market-hours; TEST 2 Dec: 0 fills in every configuration)

Per-market bootstrap, 90% CIs. "Net" = settled trading P&L including taker fees. Reward = MODELLED conservative (×0.43), shown separately.

| Config | Vol pause | Fills/mh (maker + 2×RT) | Contracts | Spread capture | mk30 | Fees | Settled net | Net/mh [90%] | Net/ct [90%] | Cons. reward/mh | Worst unmatched |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A fav-simple | on (0.03) | 1.1 | 2.8 | +0.08 | −0.05 | 0 | −0.65 | −0.056 [−0.112, +0.003] | −0.233 [−0.48, +0.02] | 0.0004 | $0.34 |
| A fav-simple | off | 5.6 | 16.8 | +0.52 | −0.06 | 0 | **−1.78** | **−0.153 [−0.295, −0.012]** | **−0.106 [−0.243, −0.006]** | 0.0063 | $0.99 |
| B accum thr 0.5c (+TREND, AVGDOWN, RECHECK) | off | 0.7 | 2.4 | +0.05 | +0.08 | 0 | +0.04 | +0.003 [0.000, +0.008] | +0.015 (1 market) | 0.0021 | $0.31 |
| B, same | on | 0 | 0 | — | — | 0 | 0 | 0 | — | 0.0006 | 0 |
| C = B + REWARD_LED + ADJ rank/alloc | off | 0.7 | 2.4 | +0.05 | +0.08 | 0 | +0.04 | +0.003 [0.000, +0.008] | +0.015 | 0.0021 | $0.31 |
| C | on | 0 | 0 | — | — | 0 | 0 | 0 | — | 0.0006 | 0 |
| D edge taker only | on | 0 | 0 | — | — | 0 | 0 | 0 | — | — | 0 |
| **D edge taker only** | **off, or on + IGNORE_VOL_PAUSE** | 1.4 (8 RT) | 24.7 | — | — | 0.36 | **+0.55** | **+0.047 [+0.018, +0.083]** | **+0.022 [+0.015, +0.029]** | 0 | $1.00 |
| E = C + D (owner config: thr 0.5c, vol off) | off | 1.7 (8 maker + 6 RT) | 20.0 | +0.05 | +0.08 | 0.26 | +0.50 | +0.043 [+0.015, +0.078] | +0.025 [+0.017, +0.030] | 0.0023 | $1.00 |
| E | on | 0 | 0 | — | — | 0 | 0 | 0 | — | 0.0006 | 0 |
| E | on + IGNORE_VOL_PAUSE | 1.4 (8 RT) | 24.7 | — | — | 0.36 | +0.55 | +0.047 [+0.018, +0.083] | +0.022 [+0.015, +0.029] | 0.0006 | $1.00 |

**Sensitivities** (FIT is in-sample for these):

| Sensitivity | Result |
|---|---|
| D, 2-sample latency | +$0.030/h [−0.008, +0.073]; +1.9c/ct [−0.3, +4.3] |
| D, `PMUS_LIVE_FAIR_SOURCES=intl` (no Kalshi widening) | 15 RT; +$0.136/h [+0.056, +0.232]; +3.7c/ct. Removes a safety confirmer; a hypothesis for the next capture only |
| D, band cap 0.08 | unchanged |
| E with intl-only fair | −$0.001/h: the maker fills give the taker gain back |

**Taker gating** (D, vol off; counts are passes):

| Gate | Passes |
|---|---|
| Band too wide (Kalshi disagreement) | 1,567 |
| No fair | 379 |
| Edge ≥ 2c but round trip < 0.5c | 212 |
| Signals | 11 |
| Entries filled | 8 (3 IOC misses) |

## 3. Rewards: realistic PAYABLE at our size (MODELLED; `reward_payable.txt`)

**ATP live** (pool $184, target 19,000, DF 0.3, 3 h period).

The rows below use the scorer on the recorded books with both touches quoted continuously. Visible depth is padded to the target one tick behind, which is conservative. Calibration 0.43 is applied once. Payable is from `day_dist`, tennis log-sd.

| Size per side | Cons. $/h | 4 mh/day: P(day ≥ $1) / E[payable] | 12 mh/day: P / E[payable] |
|---|---|---|---|
| 0.2 | 0.037 | 0.01 / $0.001 | 0.10 / $0.04 |
| 1.0 | 0.109 | 0.09 / $0.04 | 0.40 / $0.52 |
| 2.0 | 0.173 | 0.19 / $0.13 | 0.58 / $1.21 |

* The cross-check against venue history agrees: ATP/WTA live paid $0.041 per resting contract-hour, and this model gives $0.043.
* What the replayed brains actually rested gives **$0.0004–0.006 per market-hour**.
* A $1 residual cap allows about 2 contracts at 0.5 on one side, and one fill consumes it.
* The inventory cost of continuous two-sided quoting is −1.5 to −2.0c per filled contract (EXTERNAL_EDGE §0.4, tennis touch). At the replay's maker fill rate (~2.9 per resting contract-hour × 4) that is about $0.2/h, which is more than the reward.

**NHL live** (pool $350, target 8,000, DF 0.3): upper bound with competition at the target size.

| Size per side | Payable |
|---|---|
| 0.2 | $0.003 per game |
| 2 | $0.03 per game |

P(day ≥ $1) is about 0.001 or less, so payable is about $0. No live NHL book tape exists, so NHL trading economics are **not measured**.

## 4. Recommendation (env only; no code change)

This is the smallest configuration with the best credible net. It is still only marginal:

```
# = deployed_env_atp profile (unchanged), plus one flag
PMUS_EDGE_TAKER=1
PMUS_TWO_SIDED_ALLOW_TAKER=1
PMUS_EDGE_TAKER_ONLY=1               # no maker: the maker is <= 0 in tennis and blocks taker entries
PMUS_EDGE_TAKER_IGNORE_VOL_PAUSE=1   # NEW: the 0.03 vol pause held every tennis signal
PMUS_TWO_SIDED_VOL_PAUSE_USD=0.03    # keep for any maker path
PMUS_EDGE_TAKER_MAX_TRADES=20, _RT_LOSS_STOP=0.50, _CUM_LOSS_STOP=3   # unchanged
```

These stay as they are: tennis threshold 2c, round-trip rule, $1 per trade, one market, all caps.

Do **not** enable EDGE_ACCUM, REWARD_LED or REWARD_ADJ for tennis on this evidence: they add nothing or are negative. If the owner insists on the hybrid (E, owner config), it is about equal to D (+$0.043/h) but strictly more complex.

**Expected:** about +2c per contract and about $0.05 per market-hour. That is under $1 per day, and the 20-attempt latch bounds it to about $1.5 total. The rows labelled filled → settled from the first ~20 live round trips are the out-of-sample test.

## 5. Evidence strength and gaps

* One FIT tape (29 Nov, 1.75 h, 15 selectable markets, of which 5 had taker trades). The TEST has 0 trades. No ATP main tour; Challenger/ITF only. No live NHL.
* The taker parameters (2c, catch-up 0.6) were themselves chosen on data that include this tape (EXTERNAL_EDGE FIT). The +2.2c is **not out-of-sample**.
* Sampling is ~3 s; the engine reacts to a WS intl feed. The latency-2 sensitivity loses the CI.
* The maker fill model is conservative: 2.9 filled contracts per resting contract-hour, against a historical 5–17. More fills would make A worse, not better (the settled result is negative per contract).
* No orders, no realized figures. Every number above is SIMULATED or MODELLED.
