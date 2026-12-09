# Would the brain have decided better than Configuration D on 30 Nov? (SIMULATED)

Development only. Nothing here is a fill, a settlement or realized P&L of
the brain. Replay: `analysis/l5/sports/throughput/brain_counterfactual.py`
(tape `brain_counterfactual_20261130_tape.jsonl.gz`, 6,322 production log
lines 16:30-20:28Z; result `brain_counterfactual_20261130_result.json`).

## Verdict

**Not shown.** With every flag on, the complete brain would have sent
about half of D's orders (362 of 683) and its settled result on the
orders D actually filled would have been **-$4.90 against D's -$6.95**
(SIMULATED; range -$2.68 .. -$4.90 over the edge bounds below; -$5.84
with the per-level factor at 0). It lost less because it traded less, not
because it chose better:

- per settled dollar bought it did worse (-71% on $6.90 against D's -54%
  on $12.95): the largest loss (table tennis mylmat-mardom, -$3.08) is
  unchanged and it gave up both winners (+$1.10, +$0.14);
- the one clear improvement (ATP jesflo-patalv, -$1.82 instead of -$3.64)
  is the event the sweep-risk term was written after. That is in-sample by
  construction. Outside it the term avoided three losers (-$0.54, -$0.50,
  -$0.43) and two winners (+$1.10, +$0.14): net +$0.23 on five markets;
- the brain as it ran in production today (observe only, no sweep term)
  chose D's own orders at every decision: the replay of that
  configuration reproduces D to the cent (-$6.9524, 678 of 683 orders).

Ten markets with fills, seven settled. No conclusion about expectancy can
be drawn from this in either direction.

## Per market (complete brain, base case)

| Market | D filled | D settled | Brain would have had | Brain settled | Basis |
|---|---|---|---|---|---|
| WTA darkho-jespon | 2 YES @0.27 | -0.54 | nothing (level 2, edge under the sweep cost) | 0 | AMBIGUOUS: edge in [0.02, 0.03); at 0.03 it is sent, -0.54 |
| ATP willei-dieflo | 4 NO @0.73/0.72 | **+1.10** | nothing | 0 (winner forgone) | AMBIGUOUS: at 0.03 the first is sent, +0.54 |
| Serie A lec-ata | 2 NO @0.25 | -0.50 | nothing | 0 | certain (same plan at both bounds) |
| TT mylmat-mardom | 6.8 NO @0.45-0.46 | -3.08 | the same 6.8 NO | **-3.08 (same as D)** | 18:30 edge not in the tape: taken as D; the 18:54 refill is exact and kept |
| ATP jesflo-patalv | 8 YES @0.44-0.47, one second | -3.64 | 4 YES @0.46/0.45 (touch and the level-3 bid not sent) | -1.82 | exact |
| ATP fedcar-fedzeb | 2 YES @0.29 + 2 NO @0.64 | **+0.14** pair | nothing (edge 0.025 under the sweep cost 0.045) | 0 (pair forgone) | exact |
| TT mylmat-durrom | 0.92 YES @0.47 | -0.43 | nothing (edge 0.02) | 0 | exact |
| ATP alvmez-stehai | 2 NO @0.20 | open ($0.40) | nothing | - | certain |
| WTA manleo-teokos | 4 YES @0.25/0.24 | open ($0.98) | nothing | - | exact |
| La Liga esp-get | 4 YES @0.21/0.20 | open ($0.82) | 2 YES @0.20 | open ($0.40) | exact |
| **Settled total** | | **-6.95** | | **-4.90** | |

D's -6.95 is the -6.52 reported at 20:07Z plus mylmat-durrom (-0.43,
public result 20:40Z). Open markets are not marked.

| Variant | Settled (base) | at edge low / high | Orders | Mandatory cancels |
|---|---|---|---|---|
| D (actual) | -6.95 | | 683 | 571 |
| ACT only, as at aa66ec315 (= production's shadow) | -6.95 | -6.95 / -6.95 | 678 | 566 |
| ACT + ALLOC, as at aa66ec315 | -5.24 | -4.84 / -5.24 | 632 | 532 |
| complete (sweep term, level factor 0.25) | -4.90 | -2.68 / -4.90 | 362 | 306 |
| complete, level factor 0 | -5.84 | -3.62 / -5.84 | 385 | 326 |

ACT + ALLOC at aa66ec315 includes a lucky directional result (it would
have sent the YES leg of fedcar-fedzeb and not the NO leg: +1.42 instead of
the +0.14 pair). The -2.68 low bound assumes every unknown edge sat at the
admission minimum, which the later exact log contradicts for mylmat-mardom
(0.075): it is a bound, not an estimate.

## Method and its limits

- Decision points: the 309 `BEST_BID_QUOTE` lines with additions. The
  engine's own `l5_brain_act` (`choose_plan` / `act_evaluate`, sweep term,
  loss-capacity filter, complete / hold / add) is run on the admitted set,
  the quote's touch, the counterfactual book (the brain's own fills only),
  the jump record up to that moment and the adverse selection learned from
  the counterfactual fills' 120 s markouts on top of the earlier-era
  history at weight 0.2.
- Edges are EXACT for 89 decisions (production's own `L5_BRAIN_DECISION`
  log, 18:33Z on). Before that the tape carries no fair value; the edge is
  bounded by the admission inequality (admitted => >= 0.02; the shallowest
  admitted level is < 0.03 when the next shallower one was refused). 128
  decisions give the same plan at both bounds; 92 are ambiguous.
- A counterfactual order exists only if D sent it and the brain's plan
  contains it; it is cancelled when D's was and fills only if D's filled.
  No fill D did not get is assumed. Bids the brain declined are never
  re-added, so what it might have placed later is not credited either way.
- NOT reconstructed: allocation switches (the tape has no book or fair for
  markets that were not held; holders scored below zero at 215 of 309
  decisions, so a switch would often have been wanted, to an unknown
  market); the tactic hold before 18:33Z; discretionary cancels where the
  fair is unknown; reward (ledger uncalibrated: 0 in every score).
- Parameters are the defaults in the code. The sweep term's FORM was
  designed today after the 18:38Z event; its inputs are only data before
  each decision (jump sizes x tick, jumps per observed hour, the fill-rate
  prior). The level factor (0.25) was not fitted; 0 is shown.
- Learned adverse selection did not move all day (largest current-era
  bucket n = 3; the minimum is 8), so learning changed no decision.

## Measured request price (PMUS_L5_BRAIN_ALLOC_REQ_COST_USD)

Production 16:39-20:25Z: signed budget 1.0 rps, about 0.70 running
(~9,500 signed requests); 683 openings sent, 25 deferred by the budget
(3.5%), one 429 with one cooldown; 571 cancels (0.84 per order); 21 of 683
orders filled (3.1%). An opening is worth about 2 contracts x 3.1% x ~3c
of edge after adverse selection = $0.0018 at its forecast, so the openings
displaced cost about $0.05 over 9,500 requests: **$0.000005 per request**;
x4 for the cooldown tail gives the new default **$0.00002** (was an
assumed $0.0005). Consequence: a slot's mandatory churn (prior 60/h x 2
requests) costs $0.0024/h instead of $0.06/h, so churn alone no longer
moves a slot (`test_f_at_the_measured_price_churn_alone_...`). The ladder
counterfactual above does not use this price (it is in the allocation
score only). The risk price ($0.002 per unpaired dollar-hour) is a
preference, not a measurement: one day cannot price it and it is unchanged.
