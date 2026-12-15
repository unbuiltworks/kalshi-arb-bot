# BTC5m opening reliability: autopsy of the one-legged openings

**Everything below is SIMULATED (offline replay on 91 recorded windows, 2026-12-10 23:25Z to 2026-12-11 06:55Z). It is
not venue evidence, the replay has not shown parity with live execution, and nothing here is realized P&L.**
Base commit `639902a0`. No code in `src/` was changed. No live parameter, band, cap or limit was changed.

## Answer in short

1. **The 14/71 one-legged rate is mostly real under the replay's assumptions, not a recovery-modeling artifact.**
   The replay runs the production opening state machine and the production recovery step
   (`Btc5mExecutor._mh_fallback_step`, `src/l5_btc5m_execution.py`, through `tests/l5_btc5m_e2e_acceptance_harness.run`
   with `L5_BTC5M_MH_OPEN_STATES=ON`), at the live 5 s step (`STEP_S = 5.0`, `src/l5_btc5m_runner.py`). Under the live
   rules none of the 14 would have completed: the recovery was evaluated at every step and refused every time.
2. **One part is a replay artifact:** the fill model lets a leg fill only after it is first seen at the *next* 5 s
   step, so no fill is possible in the first ~5 s after placement. With a 1 s placement latency instead, one-legged
   falls from 14 to 11 (THROUGH) and 13 to 10 (QUEUE). So about 3 of 14 are artifact; 10-11 of 71 (14-15%) remain.
3. **Single cause, 14 of 14: an adverse fill.** One leg is traded through 1.0-7.9 s after placement (median 1.7 s)
   while the market runs away; by the step the fill is seen the other side's ask has moved 3-30 ticks (median 13).
   The recovery refuses `NO_CROSS:LIGHT_ABOVE_CAP` at every step (22-23 steps per window) until
   `HANDED_OVER:PAST_DEADLINE`. **The binding term is the 0.98 all-in recovery cap.** The cheapest all-in completion
   available at any second after the fill was 1.04-1.21; it was never at or under 0.98 in any of the 14.
4. **No candidate inside the fixed terms improves completion.** The four parameter candidates that keep the terms
   (longer deadline, more retries, tighter first rung, both) give results identical to baseline in every window.
   Opening one tick nearer the touch is worse. A maker re-price of the unfilled leg up to the cap would have filled
   in 0 of 14 (2 of 11 with 1 s latency), so it was not built.
5. **Recommendation: no change to the opening for C104.** There is no smallest correction to ship that raises
   two-sided completion without either widening the 0.98 cap or opening fewer windows. The decision that would
   change the result is the recovery cap, and its cost is quantified in section 4 for the owner; it is not changed here.

## 1. Does the replay run the live recovery?

| item | live | replay | same? |
|---|---|---|---|
| opening state machine, recovery step | `_mh_open_state`, `_mh_fallback_step` | the same methods, production executor | yes |
| recovery terms | all-in pair <= 0.98, loss <= 0.10, 1 retry, deadline placed_t + 120 s | harness params + `OPEN_STATES=ON` defaults (`MH._open_v2`, `fallback_cfg_for`) | yes |
| step cadence | 5 s | 5 s | yes |
| light leg after the first fill | the opening's own light leg is kept at its original price while the fallback manages it (`_mh_propose`: `keep`), so completion rungs get no quantity; it is never re-priced upward | same code | yes |
| maker fills | venue | recorded public tape: THROUGH (trade strictly through the price, or the book crosses it) or QUEUE; **a leg is live only from the next step after placement** | **no: ~5 s fill blackout** |
| taker fills | venue, at the book | fill on submit at the limit | optimistic, but no opening taker fired |
| post-only reject (C103 19:10Z) | venue rejected the DOWN post-only and the recovery crossed at 0.39 | not modeled: a post-only bid always rests | no |

The C103 19:10Z recovery worked because the rejected leg was already marketable, so the pair was cheap. The 14 replay
cases are the opposite situation: the filled leg is the one the market moved through, and the other side became dear.
Live C103 completed 5 of 5 openings; at a true completion rate of 80-85% that happens about 33-44% of the time, so
the live sample neither confirms nor contradicts the replay rate.

## 2. Autopsy: the 14 (THROUGH; QUEUE has the same windows except 0020z)

Times in seconds from window start. `through` = first tape trade strictly through the filled leg after placement + 1 s.
`ask move` = ticks the unfilled side's ask rose between placement and the step that saw the fill. `cap px` =
floor(0.98 - filled price), the dearest the unfilled side may cost. `best all-in` = cheapest filled price + other
side's ask + taker fee (0.11 coefficient, rounded up per order) at any second from the fill to t = 285.
All windows are 2026-12-11.

| window | open t | UP / DOWN bid | filled leg | through | fill seen | other ask at open -> at fill | ask move | cap px | all-in at fill | best all-in (t) | recovery verdicts | settled | net |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0020z | 20 | 0.43 / 0.52 | UP 0.43 | 21.7 | 35 | 0.55 -> 0.60 | 5 | 0.55 | 1.07 | 1.07 (35) | 22 ABOVE_CAP, then PAST_DEADLINE | DOWN | -0.215 |
| 0050z | 5 | 0.49 / 0.46 | DOWN 0.46 | 12.3 | 15 | 0.52 -> 0.62 | 10 | 0.52 | 1.12 | 1.12 (15) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.230 |
| 0130z | 5 | 0.38 / 0.56 | DOWN 0.56 | 8.5 | 15 | 0.42 -> 0.52 | 10 | 0.42 | 1.12 | 1.06 (16) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.280 |
| 0210z | 40 | 0.43 / 0.52 | DOWN 0.52 | 45.4 | 50 | 0.46 -> 0.50 | 4 | 0.46 | 1.06 | 1.04 (59) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.260 |
| 0230z | 5 | 0.52 / 0.43 | UP 0.52 | 6.5 | 15 | 0.46 -> 0.66 | 20 | 0.46 | 1.22 | 1.18 (27) | 22 ABOVE_CAP, 1 book one-sided, then PAST_DEADLINE | DOWN | -0.260 |
| 0240z | 35 | 0.53 / 0.42 | UP 0.53 | 37.3 | 45 | 0.45 -> 0.50 | 5 | 0.45 | 1.07 | 1.06 (51) | 23 ABOVE_CAP, then PAST_DEADLINE | DOWN | -0.265 |
| 0310z | 10 | 0.40 / 0.55 | UP 0.40 | 16.7 | 20 | 0.58 -> 0.72 | 14 | 0.58 | 1.16 | 1.15 (21) | 23 ABOVE_CAP, then PAST_DEADLINE | DOWN | -0.200 |
| 0325z | 5 | 0.47 / 0.48 | DOWN 0.48 | 6.3 | 15 | 0.50 -> 0.62 | 12 | 0.50 | 1.14 | 1.08 (19) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.240 |
| 0405z | 5 | 0.54 / 0.41 | DOWN 0.41 | 6.2 | 15 | 0.57 -> 0.72 | 15 | 0.57 | 1.17 | 1.11 (27) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.205 |
| 0500z | 10 | 0.45 / 0.49 | DOWN 0.49 | 17.9 | 20 | 0.49 -> 0.67 | 18 | 0.49 | 1.20 | 1.20 (20) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.245 |
| 0520z | 5 | 0.57 / 0.38 | UP 0.57 | 6.1 | 15 | 0.41 -> 0.71 | 30 | 0.41 | 1.32 | 1.08 (61) | 23 ABOVE_CAP, then PAST_DEADLINE | DOWN | -0.285 |
| 0545z | 5 | 0.39 / 0.56 | DOWN 0.56 | 6.0 | 15 | 0.42 -> 0.57 | 15 | 0.42 | 1.17 | 1.17 (15) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.280 |
| 0550z | 5 | 0.41 / 0.54 | DOWN 0.54 | 6.7 | 15 | 0.44 -> 0.47 | 3 | 0.44 | 1.05 | 1.05 (15) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.270 |
| 0630z | 35 | 0.44 / 0.51 | DOWN 0.51 | 36.0 | 45 | 0.47 -> 0.66 | 19 | 0.47 | 1.21 | 1.21 (45) | 23 ABOVE_CAP, then PAST_DEADLINE | UP | -0.255 |

In every row: both legs were placed in the same step (the simultaneous all-or-nothing opening path); two orders
were sent in the whole window and no taker; the unfilled leg stayed at its opening price to the end; the filled side
lost at settlement. Sum -3.49 (mean -0.249), which is the whole residual loss of the opening-only arm.

With 1 s placement latency, 0050z, 0210z and 0500z complete two-sided as maker pairs (the second leg trades through
inside the first 5 s) and 11 remain; the per-window rows for that model are in `postfill_results.json`.

### Cause counts

| cause | THROUGH (14) | QUEUE (13) | with 1 s latency (11 / 10) |
|---|---|---|---|
| adverse fill, recovery refused by the 0.98 cap at every step, then deadline | 14 | 13 | 11 / 10 |
| of which removed by 1 s latency instead of the 5 s fill blackout (replay artifact) | 3 | 3 | - |
| max-loss 0.10 the first refusal | 0 | 0 | 0 |
| retries exhausted | 0 | 0 | 0 |
| deadline reached while a completion within 0.98 was still possible | 0 | 0 | 0 |
| open_by, unmatched / per-side / exposure / window-loss limit | 0 | 0 | 0 |
| taker within 0.98 all-in available at any second after the fill | 0 | 0 | 0 |
| a maker bid at the cap price would have been traded through | 0 | 0 | 2 / 1 |

Ten of the 14 opened at t <= 10 s, but so did 56 of the 71 openings; the one-legged rate is 10/56 early against 4/15
later, so timing of the opening does not separate them (not pre-registered; shown only to rule it out).

## 3. Candidates (pre-registered in `PREREG.md` before any per-window result)

Baseline `P0` = opening-only arm (`B_OPENING_ONLY` of `winwin_inventory/replay_ww.py`). Net is per 91 windows with a
window-bootstrap se; diff is paired against P0. H1 = first 45 windows, H2 = last 46.

| candidate | fill | opened | two-sided | one-legged | taker windows / fees | net (se) | diff vs P0 (se) | worst window | H1 one-leg / net | H2 one-leg / net |
|---|---|---|---|---|---|---|---|---|---|---|
| P0 baseline | THROUGH | 71 | 57 | 14 | 0 / 0 | -1.98 (0.89) | - | -0.285 | 6 / -0.795 | 8 / -1.185 |
| P0 baseline | QUEUE | 71 | 58 | 13 | 0 / 0 | -1.74 (0.87) | - | -0.285 | 5 / -0.555 | 8 / -1.185 |
| P1 `fallback_deadline_s` 240 | both | 71 | 57 / 58 | 14 / 13 | 0 / 0 | identical | 0.00 (0.00) | -0.285 | identical | identical |
| P2 `fallback_retries` 3 | both | 71 | 57 / 58 | 14 / 13 | 0 / 0 | identical | 0.00 (0.00) | -0.285 | identical | identical |
| P3 `rung_margins` first 0.02 | both | 71 | 57 / 58 | 14 / 13 | 0 / 0 | identical | 0.00 (0.00) | -0.285 | identical | identical |
| P4 P1 + P3 | both | 71 | 57 / 58 | 14 / 13 | 0 / 0 | identical | 0.00 (0.00) | -0.285 | identical | identical |
| P5 `open_ticks_below` 1 | THROUGH | 71 | 57 | 14 | 0 / 0 | -2.375 (0.88) | -0.395 (0.03) | -0.285 | 6 / -0.98 | 8 / -1.395 |
| P5 `open_ticks_below` 1 | QUEUE | 71 | 58 | 13 | 0 / 0 | -2.135 (0.86) | -0.395 (0.03) | -0.285 | 5 / -0.74 | 8 / -1.395 |
| P0 with 1 s latency (fill-model sensitivity, not a candidate) | THROUGH | 71 | 60 | 11 | 0 / 0 | -1.165 (0.82) | n/a | -0.285 | 4 / -0.255 | 7 / -0.91 |
| P0 with 1 s latency (fill-model sensitivity, not a candidate) | QUEUE | 71 | 61 | 10 | 0 / 0 | -0.925 (0.80) | n/a | -0.285 | 3 / -0.015 | 7 / -0.91 |

Why each does nothing:

- **P1, P2 (longer recovery, more retries):** the recovery never fired, so there is no retry to use, and the price
  never came back inside 0.98 before or after the deadline.
- **P3, P4 (completion rung at the 0.98 ceiling):** the opening's own light leg is kept and counts as covering the
  gap, so the rungs get no quantity. The rung price would not have been reached either (row "maker bid at the cap").
- **P5 (one tick nearer):** the pair is shaded back to the 0.96 ceiling, so the opening pays one cent more on a side
  for the same fills. Participation is unchanged; net is worse by 0.395.
- **P6 (sequential, dearer-first or less-liquid-first placement):** not run. Both legs are already placed in one
  step, and the cause is a price move after placement, not placement order. Placing one leg first would create the
  one-legged state deliberately.
- **P7 (maker chase of the unfilled leg up to the cap, code):** not built. The data needed to judge it is in the
  table above: 0 of 14 fills in the standard models, 2 of 11 and 1 of 10 with 1 s latency. The state machine does not
  chase today (the leg stays at its opening price); a chase bounded by 0.98 sits 2-29 ticks under a market that has
  already left.
- **Selling or unwinding the filled leg:** does not exist in this lane.

Limits: in every opening-only run the held inventory peaked at 0.50 shares unmatched, 0.29 USD on one side and
0.48 USD total, against 0.40 unmatched, 1.20 per side, 2.00 exposure and 0.50 window loss; worst window -0.285;
zero reservation violations. The executor's own risk check runs on every outstanding set at every step.

## 4. The binding term and what it costs (reported, not changed)

The recovery cap of 0.98 all-in is the exact reason for all 14. What the one-legged windows would have settled at if
the recovery had crossed at the displayed ask on the step it saw the fill (taker fills at the displayed ask are
optimistic in a market moving several cents a second):

| recovery all-in cap | of 14 completable at the fill step | completable at any later second | net of the 14 (THROUGH) | change vs today |
|---|---|---|---|---|
| 0.98 (approved, today) | 0 | 0 | -3.49 | - |
| 1.02 | 0 | 0 | -3.49 | 0 |
| 1.06 | 2 | 4 | -3.015 | +0.475 |
| 1.12 | 6 | 9 | -2.215 | +1.275 |
| 1.20 | 11 | 13 | -1.465 | +2.025 |
| no cap | 14 | 14 | -1.04 | +2.45 |

One window (0520z, all-in 1.32) would also breach the 0.10 max loss per order (0.16). Even with no cap the 14 lose
1.04 in total: completing an adverse fill converts a 0.25 directional loss into a 0.03-0.16 locked loss, it does not
make the opening profitable. This agrees with the earlier cap study in `open_admission_v2/REPORT.md`.

## 5. Recommendation

- **Ship no opening change in C104.** Exact setting: leave `L5_BTC5M_MH_OPEN_STATES=ON`, recovery cap 0.98, max loss
  0.10, `fallback_deadline_s` 120, `fallback_retries` 1, `open_ticks_below` 2, band 0.40-0.60 as they are.
- Nothing tested raises two-sided completion while keeping participation and the fixed terms. A change that only
  opened fewer windows was not looked for and is not proposed.
- If the owner wants fewer one-legged openings, the lever the data points to is the recovery cap (section 4), which
  needs the owner's own approval and is outside this task.
- Replay fix worth making before the next study (analysis only, no release impact): use the 1 s latency fill model
  in `replay_open.py` as the default, since the 5 s blackout overstates one-legged openings by about 3 in 14.

## 6. Unverified

- No live parity for this replay. The fill models are assumptions about a public tape; our own queue position,
  post-only rejects and real taker fill prices are not modeled.
- The 91 windows are one 7.5-hour stretch of one night with very fast early-window price moves (5-10 ticks a second
  in places). The one-legged rate in other regimes is unknown.
- C103's five live openings are too few to estimate a completion rate.
- The 1 s latency model is a sensitivity, not a measured latency.
- Whether a maker chase would behave differently live (queue priority at a moving touch) was not tested, only
  bounded by the tape.

## 7. What a bounded live validation should measure

Per opening, from our own order and fill records: placement time and both prices; time from placement to each leg's
first fill; the other side's ask at placement and at the step that saw the first fill; every recovery verdict with
its priced all-in and cap price; whether the opening ended two-sided, one-legged or unfilled; any post-only reject;
taker fee actually charged; settled result split into matched and residual. The two numbers that decide the question
are the live one-legged share of filled openings (replay says 14-20%) and the all-in completion price available at
the first step after the fill (replay says 1.05-1.32, never within 0.98).

## Files

- `PREREG.md` - candidates and acceptance rule, written before results.
- `replay_open.py` - the full-controller replay with per-step recovery trace and the 1 s latency fill variant.
- `aggregate.py`, `postfill.py` - tables; outputs in `replay_results.json`, `postfill_results.json`.

Tests run on this branch (no `src/` change): `tests/test_l5_btc5m_ww_inventory.py`, `..._parity.py`,
`..._walkthrough.py`, `test_l5_btc5m_cycle_leg_risk.py`, `test_l5_btc5m_open_admission_v2.py`,
`test_l5_btc5m_simul_open.py`, `test_l5_btc5m_taker_open.py`, `test_l5_btc5m_open_pair_or_skip.py`,
`test_l5_btc5m_mh_open_ref_bid.py`: 213 passed.
