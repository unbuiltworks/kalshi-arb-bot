# RN1 maker follow-ups: pre-registration (2026-12-05, written before the outcomes below were computed)

Research only. No orders, no deploys, no Railway access or configuration change.

Every figure these tests produce is **HYPOTHETICAL**: 1-share orders simulated against recorded public PMUS quotes and trade prints, valued at the venue's public `settlementPx`. Markouts are not P&L. Nothing is realized P&L.

## What the author already knew when writing this (disclosure)

- **The recorder tape, 18:00–19:50Z.** On 5 Dec, the 1-share FRONT/BACK touch-order simulation (`scripts/l5_sports_eval/queue_position_tape.py`) has been seen by family and queue class. Its momentum split (`rn1_tape_momentum.py`, all prices pooled) has been seen too: every bin negative; all sports fell − rose +0.57c (FRONT) and +1.17c (BACK) at 60 s; tennis ≈ 0.
- **Not yet computed by anyone:**
  - the price ≥ 0.80 cut;
  - the momentum gate evaluated per placement (fill-rate cost) against random gates;
  - anything on the 19:50–20:48Z extension of the tape (`reports/evidence/sports_reward_at_size_20261205/tape_*_1800_2048Z*`).
- **Soccer data availability.** This was checked before writing, by slug counts only, with no prices or outcomes:
  - the 5 Dec recorder tape holds **no soccer** (tennis, table tennis, TT props, BTC15m);
  - across every other PMUS book tape on disk, soccer appears only as 6 `atc-` markets (`atc-alsv`, `atc-atbl`) on the 29 Nov `tri_20261129T14/15` frames. Those frames have 3-level books with sizes but **no trade prints**.
- **Prior evidence on favourites:**
  - G1: taker favourites ≥ 0.80 on the 21 Nov–2 Dec tapes lost −5.9c unconditionally (−3.98c rule-gated);
  - RN1's maker favourites ≥ 0.80 earn +2.25c (soccer 0.80–0.92 +4.40c, both halves);
  - the BTC5m late-favourite maker lost −2.9 to −7.7c on our tape.

## Why a maker version could differ from G1's taker result (stated before testing)

1. **No spread or fee paid.** A maker earns the half-spread instead of paying it. G1 paid the ask plus 0.0695·p(1−p) (about 1.1c at 0.85) plus a 0.5c allowance, so roughly 1.5–3c of G1's loss is structural to taking.
2. **Different flow.** A maker bid on the favourite is filled by sellers of the favourite. RN1's same band is about +1c as a maker and −0.81c as a taker below 0.80. Its maker favourites are positive in both halves.
3. **The counter-hypothesis, which this test exists to check.** Maker fills are adversely selected: the favourite is sold to a resting bid precisely when it weakens. The BTC5m maker version was worse than random timing. G1's −5.9c came from upsets on clustered CFB/CBB slates. A maker holding to settlement carries the same upset risk.

## Test F (favourite maker): primary = soccer, secondary = all sports on the trade-print tape

### F-soccer (primary, as requested)

- **Data:** every PMUS soccer market (`atc-`/`asc-` slugs of soccer leagues) on any book tape listed above.
- **Placement:** at each book sample, at most one placement per market per side per 30 s, on a side whose best bid is ≥ 0.80 and ≤ 0.98. A 1-share bid at that best bid.
- **Fill model.** Book-only tapes have no prints, so two bounds are used:
  - **FRONT_OPT** (upper bound): a fill whenever the displayed size at our price falls, or the level leaves downwards, within 300 s;
  - **BACK_PESS** (lower bound): a fill only when the best ask reaches our price or lower within 300 s (trade-through).
- **Abandonment:** if the best bid moves 2 ticks above our price.
- **Outcome:** settled = public settlementPx (YES) or 1 − settlementPx (NO), minus the price. mo60 = mid 60 s after the fill minus the price.
- **Sample rule:** fewer than 30 fills in 10 markets under BACK_PESS gives **BLOCKED (insufficient sample)**. With 6 soccer markets in total, BLOCKED is the expected outcome and is reported as such.

### F-sports (secondary): the same question where the queue methodology applies

- **Data:** the 5 Dec recorder tape, 18:00–20:48Z (`tape_ws_status_touch_1800_2048Z`, `tape_trade_rows_1800_2048Z`). Settlement: union of `tape_markets_public_bbo.json` and `tape_markets_public_bbo_extra.json`.
- **Simulation:** `queue_position_tape.py`, **unchanged** (FRONT and BACK; 1 share at the touch; one placement per market per side per 30 s; fill by taker volume at our price beyond the queue, or a trade through it; abandoned after a 2-tick move or 300 s; EMPTIED/SURVIVED class).
- **Selection:** placements whose own price (the side's bid) is ≥ 0.80 and ≤ 0.98, in sports families (tennis, table tennis, TT props). BTC15m is excluded.
- **In-game status is not verifiable on this tape:** the rows carry no phase field. This is stated as a limitation.
- **Statistics:**
  - P(fill ≤ 300 s) per placement;
  - mo60 and settled c/share per fill: share-weighted mean, 90% bootstrap over markets (1,000 draws, seed 3);
  - halves split at the median placement time;
  - family cells.
- **Comparison, reported:** the same simulation's fills below 0.80 in the same markets.
- **Sample rule:** fewer than 30 fills in 10 markets in the queue class gives BLOCKED.

### Pass rule (each queue class separately)

PASS requires all three:
1. the settled 90% CI is above 0;
2. the settled point estimate is > 0 in both halves;
3. the mo60 point estimate is > 0 in both halves.

FAIL otherwise. A FRONT-only PASS is reported as "upper bound only, not actionable without queue data". Only a BACK PASS (F-sports), or a BACK_PESS PASS (F-soccer), is actionable evidence.

## Test M (momentum gate: no imbalance-increasing add after a rise)

- **Gate (fixed from the report's proposal 2):** refuse a placement when the bought side's mid rose by more than 0.5c (> +0.005) between placement − 300 s and placement, using the tape's own `mid_at`. If either mid is unknown, the placement is **kept**.
- **Data and simulation:** as F-sports, all prices, sports families only, FRONT and BACK.
- **Out-of-sample cut.** Placements with t0 ≥ 2026-12-05 19:44:00Z (the last placement time the 19:50Z tape allowed) are the fresh, out-of-sample set. The full window is also reported.
- **Statistics:**
  - fills per placement;
  - placements and fills removed (fill-rate cost);
  - mo60 and settled per fill;
  - **value per placement** (settled per fill × P(fill)), gated vs ungated;
  - by halves (median placement time), by family, and by family × price bin (< 0.40, 0.40–0.60, 0.60–0.80, ≥ 0.80).
- **Control:** 200 random gates (seed 17) that remove, within each market, the same number of placements as the rule removes there.
- **Pass:** all three must hold:
  1. the gated mo60 per fill exceeds the ungated in both halves;
  2. it exceeds the 90th percentile of the random gates;
  3. the gated settled per fill exceeds the ungated in both halves.
- **"Turns positive":** a family × price bin with ≥ 20 gated fills in ≥ 5 markets whose gated mo60 and settled are both > 0 in both halves.

## Not tested here

The intl → PMUS price lead, as a trade or as a filter, is a separate study (`reports/intl_pmus_lead_short_duration_20261205.md`). It is not duplicated here.
