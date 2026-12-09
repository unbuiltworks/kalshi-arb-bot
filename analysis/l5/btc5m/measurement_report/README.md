# BTC5m post-campaign measurement report

Tool: `scripts/l5_btc5m_measurement_report.py`. It is offline and read-only. It does not touch the network, credentials or `src/`.

```
python scripts/l5_btc5m_measurement_report.py --logs lane_dump1.json [more.json] --out OUTDIR \
    [--outcome <market>=UP|DOWN ...]
```

- **Input:** Railway get-logs dumps (`{"deploy":[{timestamp,message}]}`). Duplicate lines across overlapping dumps are dropped.
- **Output:** `measurement_report.json` and `measurement_report.md`. Order ids are replaced by a one-way hash.
- **Don't commit dumps or outputs here.** They contain account data.

## What it reports (per window, and in aggregate by arm)

1. **Acquisitions.** Classification uses the inventory before each fill:
   - FIRST: the position was flat.
   - COMPLETION: the fill is on the lighter side, so it reduces the unmatched quantity.
   - SUBSEQUENT: a same-side or heavier-side add.

   Each acquisition also carries its order reason: `ACCUMULATE_EXTEND` when `accumulation_eval` placed it, the `hybrid_exec.orders[].reason` when that field is logged, and otherwise an inferred `STRADDLE_LEG` or `STRADDLE_COMPLETION`.
2. **Sizing.** Three quantities per order:
   - intended: `accumulation_eval.qty`, `hedge.qty` or `entry.qty`, with the source named;
   - submitted: `placed`;
   - filled: STEP `fills`, falling back to the session-report `orders`.
3. **Rejections.** Counted by `why` (no-PLACE steps), `refused`, `refused_detail.reason`, `arming_refusal`, `hybrid_exec.why`, `accumulation_eval.why` and per-candidate accumulation refusals (for example `ACCUM_SEL_DEEP_UNDERDOG`, `ACCUM_SEL_UNDERDOG_WOULD_BE_HEAVY`, `ACCUM_WORST_CASE_FLOOR`), `behaviour_probe` and `halted_reason`. Each reason gets examples with t_in_window, bid/ask, p_up and `depth_at_decision`.
4. **Missed fills and queue.**
   - Unfilled orders, with time resting (placement step to cancel step).
   - Distance from our own-side touch at placement, in ticks, plus the hybrid rung when logged.
   - Cancel context (the step's action/why) and the requote count.
   - Adverse selection: the own-side mid move at +5/+30/+60 s from later STEP bid/ask.
5. **Inventory trajectory.** UP/DOWN quantity and cost after each fill, the payoff vector, the marginal worst case, and the marginal expected value at both p_up and the mid. These are MODELED figures.
6. **Settlement.** Matched-pair P&L and residual P&L.
   - The outcome comes from the session report `settlement.up_won`.
   - Without it, the outcome is inferred from the PERSISTENT_WINDOW `settlement_pnl` when only one payoff branch matches.
   - With no settlement record, the window is `UNSETTLED` and no P&L is stated.
   - An operator `--outcome` is labelled `OPERATOR_OUTCOME_UNSETTLED`.
   - Net is settlement arithmetic. It becomes realized only once the venue credits redemption.
7. **Where we lose / miss.** Loss sources are ranked by USD: residual, pair cost above 1, fees, net per fill class, and adverse selection. Missed opportunities are ranked by rejection count and by cancel context.

## Capture gaps (as of b12a9c56)

1. **`hybrid_exec` on STEP.** It is absent at b12a9c56. A coordinator commit adds `hybrid_exec` and `dynamic_sizing` to STEP. The tool already uses the `orders[]` reason, rung and queue_kept from that field when present, and flags windows without it (`STEP_NO_HYBRID_EXEC`).
2. **Order reason.** STEP `placed` tuples have no order reason, so the reason is inferred unless `hybrid_exec` or `accumulation_eval` names it.
3. **Session-report `orders`.** The rows have no reason, strategy or placed-at time.
4. **Cancel reasons.** STEP `cancelled` lists ids only, with no per-order cancel reason (age-out, requote or housekeeping).
5. **Refused orders.** `refused` gives bare reasons. The refused order's side, price and quantity appear only for guards that write `refused_detail`.
6. **Fill time.** Fill time is the STEP line that first reported the fill, so polling latency is included. The venue fill timestamp is only in the session-report `venue.lastTransactTime`.
7. **Outcome.** The outcome appears only in the session report's settlement. PERSISTENT_WINDOW settled rows carry pnl but no `up_won`.
8. **Queue position.** There is no queue position or size-ahead at placement.

## Proposed logging additions (not implemented; no runtime change made)

- STEP `placed`: add `reason`, `strategy`, `post_only` and `rung` per order (a dict instead of a tuple).
- STEP `cancelled`: add the controller cancel reason per id (age-out, requote, accum housekeeping or hybrid replace).
- STEP `fills`: add the venue fill timestamp.
- PERSISTENT_WINDOW `settlement.settled[]`: add `up_won`, `matched_qty` and `residual_qty`.
- `refused_detail` for every guard, carrying side, price and quantity.
- Optional: queue size ahead at our price, from the authenticated book, at placement.

## Tests

`tests/test_l5_btc5m_measurement_report.py` runs against the synthetic fixture `tests/fixtures_btc5m_measurement_report.json`, which uses fake order ids. 10 tests.
