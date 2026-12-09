# Behavioral restoration vs Window A / campaign 89 (29 Nov 2026)

Owner #251 (22:33Z, 22:37Z): execution regression vs earlier profitable
campaigns; DEVELOPMENT approved, no live change. Labels: production numbers
are venue-reported ORDER/FILL logs (not realized); replay numbers are
THEORETICAL (recorded two-venue tapes, modelled maker fills, rewards off).

## 1. Production S2 (91f83a73c, code 5b0290634), 29 Nov 17:45-22:44Z
Read-only Railway logs (no HB lines, no variables).
* 414 ORDER, 4 FILL (about 1% per order) vs campaign 89's 5.2% per order.
  All 4 fills live (nfl 2, nhl 2); **0 pregame fills** from 128 pregame orders.
* Opening bid distance behind the touch (median, ticks): nba live 4,
  nhl live 11, nfl live 6, nba pregame 3, nhl pregame 1.
* Side-level refusals in sampled RN1_QUOTE (pregame 328 sides): tf_no_fair
  168 (51%), intl_guard:intl_says_not_cheap 74, intl_guard:no_fresh_intl
  60, tf_negative_ev 26. Live (466 sides): price_band 156, tf_no_fair 113,
  tf_negative_ev 66 (median shortfall 2.25c, 32 within 2c), intl_says_not_cheap 33.
* Pregame tf_no_fair records all had an intl mid but it was stale (the
  intl pregame book updates rarely, so no settled band); LIVE_FAIR shows a
  Kalshi reading for 485 of 490 markets (Kalshi coverage is there).
* Counterfactual on those pregame states with an independent fair at the
  intl mid and S2's adaptive edge (base 1c, inv 1c/contract, qty 2): 0 of
  168 sides clear at the touch or 1 tick behind -- the 29 Nov pregame books
  were priced at fair; the missing fair is necessary but not sufficient.

## 2. Tape replay, one change at a time (common.py harness, touch fills)
| variant | IS 21 Nov fills / net | OOS 28 Nov fills / net / orders / peak commit / no-fair |
|---|---|---|
| A baseline c89 (edge 2c, ladder 1, 2 slots) | 0 / 0.00 | 1 / -1.59 / 302 / 4.28 / 1238 |
| B + ladder 2 | 0 / 0.00 | 2 / -3.16 / 596 / 7.67 / 1238 |
| C + 16 slots | 2 / +0.06 | 3 / -1.17 / 2067 / 19.89 / 8364 |
| D + adaptive edge | 0 / 0.00 | 0 / 0.00 / 275 / 3.26 / 2105 |
| E S2 (ae, ladder 2, 16) | 0 / 0.00 | 6 / +0.41 / 2206 / 27.06 / 12156 |
| F S2 + fresh fair proxy | 0 / 0.00 | 6 / +0.41 / 2313 / 27.09 / 3099 |
| G c89 edge, ladder 1, 16, fresh fair | 2 / +0.06 | 5 / -1.09 / 2079 / 20.56 / 2239 |
"through" fills give the same ordering. The tapes have too few fills to
separate edge/ladder/slot effects (cent-level nets); they do NOT support
reverting the adaptive edge, ladder or slots. The fresh-fair proxy removes
75% of no-fair refusals with no adverse change. The intl guard, price
band and exec regate are not modelled by the tape harness; production
attribution above is the evidence for those.

## 3. Ranking
1. Pregame has no fair (stale intl, no Kalshi path): 0 pregame fills;
   51% tf_no_fair + 18% no_fresh_intl. REGRESSION-CLASS (fixable).
2. Live bids sit 4-11 ticks behind the touch -> ~1% fill/order. Mostly
   pause depth on volatile in-play books and level-1 ladder bids; S2 quotes
   are executable but rarely touched. Not separable on tapes.
3. Price band 0.20-0.92 (live 156 sides): unchanged since baseline;
   slate composition (lopsided games), not regression.
4. intl_says_not_cheap (107 sides): genuine conflicts; kept.
5. Slate composition: 29 Nov pregame books at fair; replay shows no edge.

## 4. Correction (flag, default OFF)
`PMUS_RN1_TF_PREGAME_KALSHI_FAIR=1` (needs `PMUS_LIVE_FAIR=1`): see the
comment in src/pmus_sports_two_sided.py and
tests/test_pmus_tf_pregame_kalshi_fair.py. Pair with the existing
`PMUS_INTL_GUARD_SOURCE_AWARE=1` (no_fresh_intl). No sizing, lease,
reservation, watchdog or risk-control change.
