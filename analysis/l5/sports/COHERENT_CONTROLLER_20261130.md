# Coherent controller pass — 30 Nov 2026

Branch `dev/l5-coherent`, based on `7695b019c` (rotation fix). Everything new
is behind a flag and **off by default**; with every flag off, the engine is
order-for-order identical to `7695b019c` (7 harness configurations,
including 16 slots). Not deployed and not approved.

Labels used here: **realized** means venue-confirmed fills or settlement.
**Modelled** means the offline replay, which is theoretical. Nothing in the
replay section is realized.

## 1. Production facts (realized / observed, 30 Nov 00:50–04:27Z)

These come from release `da0efe140`, whose code is `ab3c592f3`. The data is
the service's deploy logs: 459 unique `RN1_QUOTE` evaluations and 794
side-evaluations that had an adaptive requirement.

- **0 fills.** There were 108 `rn1_open` orders, all venue-confirmed:
  - 64 at qty 2, pregame, on setkamecz-vanmir-dvoada;
  - 38 at qty 1, live, on nba-min-sac;
  - 6 fractional lots (0.68–0.92) on min-sac. `PMUS_RN1_WHOLE_QTY` in
    7695b019c fixes these.
- 7 orders were not sent: 6 `deferred_by_request_budget` and 1
  `failed_before_the_order`.
- **`PMUS_RN1_QTY=5` never reached an order.** Three things cap it first:
  - the phase quantity (`controller.pregame_qty` and `live_qty` = 2);
  - the volatility shrink;
  - the paused minimum size of 1. Every live order was paused.
- Why each side was not quoted:

  | Reason | Count |
  |---|---|
  | `tf_negative_ev` | 182 |
  | `intl_guard:no_fresh_intl` | 142 |
  | `tf_no_fair` | 105 |
  | `intl_guard:intl_says_not_cheap` | 91 |
  | `price_band` | 82 |
  | `tf_weakening` | 36 |

## 2. Decision map (where each restriction applies)

```
discovery (slate_targets, listing BBO)            band/scope/late/duration, guard token
 -> selection (select)                            TF_SELECT=only (independent fair), reward rank,
                                                  SC.armed_release, slot_rotate, LIVE_FIRST
                                                  distant cap (slot_gate), MAX_MARKETS/TRACKED
 -> fair (rn1_directional_prob / live_fair)       intl settled band | live:intl | live:kalshi
 -> admission (rn1_trading_first_why/rn1_tf_need) need = BASE + INV*unp + UNC_K*(mid-lo)
                                                  + VOL_K*fair_range + dog - reward(measured)
                                                  ref = mid (ADAPTIVE_EDGE); intl guard (fresh
                                                  intl / kalshi, mid - 1 tick)
 -> inventory allocation                          SC rest_room, reward-led soft reserve
 -> pricing                                       quote search (QS_TICKS), ladder 2, pause depth
                                                  (NO_DOUBLE_DISCOUNT caps it at the EV price)
 -> sizing                                        phase qty -> vol shrink -> pause min size ->
                                                  directional size_hint -> ADAPTIVE_SIZE (EV at
                                                  final qty, fits caps) -> campaign caps ->
                                                  ladder (FIT_ALL_LEVELS, directional, WHOLE_QTY)
 -> risk reservation (final_gate / place)         loss stop incl. resting worst case ($6.50),
                                                  per-market $12, residual/unpaired $10,
                                                  spend $60, daily $10, pair cap .97, clip
 -> submission                                    open pace 3/min, request budget, batch, lease
 -> retention (RETAIN, per-level)                 retain_why at the current fair/need
 -> fills -> replenishment                        refill cooldown, same-side EXTEND, completion
 -> settlement / rewards                          settlement-only P&L; reward accrual THEORETICAL
```

The hard limits are the loss stop, the caps, the pair cap, the clip, the
lease and the pace. They are min() constraints, not sums, and none of them
is touched here.

## 3. Overlapping penalties on the same exposure (measured)

| Overlap | Binds | Finding | Action |
|---|---|---|---|
| Adaptive inventory term (INV .01 × unpaired) | Refused 322 of 794 side-evaluations. 320 of the 322 cleared BASE vs mid. 132 would pass without INV. INV median 2c, p90 4c, max 7c | An economic risk premium (quadratic total). It is not a duplicate of the unpaired cap, which is a hard min() limit. | Kept. The marginal variant (`dev/l5-marginal-inv`) still has thin held-out evidence and is not merged. |
| UNC_K band + conservative fair (lo) | 151 of 322 refusals would pass without UNC. UNC median 0.5c, p90 2c | The **gate** charges the band once (ref = mid, need ⊇ mid−lo). **Adaptive sizing charged it twice**: `ev_at` used `min(lo, mid) − px − need`. This is proven double-counting: 23 of 794 gate-admitted evaluations had no EV-positive size only because of it (22 none→2, 1 2→3). | **Fixed**: `PMUS_RN1_AS_SINGLE_UNC`. |
| Live-fair band widening + UNC | Same term | The widening feeds lo, so it appears once in unc. There is no second charge. | None. |
| Intl guard + TF admission | The guard refused 121 evaluations: 82 `no_fresh_intl` where TF passed, 22 where TF also refused | The guard's price test (mid − 1 tick) is weaker than the TF test, which needs ≥ BASE = 1c above mid, so it is redundant rather than additive. Its **freshness** test (20 s) is a separate requirement. | Kept. A stale-fair protection is not a duplicate. |
| Vol pause depth + pause min size + vol shrink + VOL_K | Pause depth was set on 98 of 459 quotes (3–6 ticks). 87 `VOL_PAUSE` events, all on min-sac live. VOL_K: p90 0, binds 11 of 322. | Depth versus the EV test was already capped by NO_DOUBLE_DISCOUNT. VOL_K reads the independent fair's range; the pause reads venue jumps. These are different signals and VOL_K rarely binds. | None. Every live order sat at qty 1 because of the paused minimum size, which is a deliberate size-down. |
| Campaign stop (resting worst case) + unpaired cap + SC room | Did not bind overnight. With 0 fills, `pilot_meter_unavailable` appeared 9×, `resting_budget` 1× | These are min() limits. They do not double-count. | None. |

## 4. Changes (all default off)

| Flag | What and why |
|---|---|
| `PMUS_RN1_AS_SINGLE_UNC` | Adaptive-size EV uses the gate's own reference (mid − need), so the band is charged once. |
| `PMUS_RN1_SIZE_TRACE` | `size_trace` on every rn1_open/extend `ORDER` line, single and batch. It shows RN1 qty, phase qty, quote qty, pause/qty_side, the adaptive base/pick/why, the decision after the campaign caps, the ladder qty and the submitted qty. Logging only. In the harness, 71 of 71 orders carried it, with 0 level-0 decision≠submitted and 0 fractional lots. |
| `PMUS_RN1_ACTIVITY_SELECT` (`_S`=900) | Selection order is active, then unknown, then inactive. Activity means venue sharesTraded rose or the BBO moved, read from data already fetched (listing, /bbo, step BBO) with no new request. When slots are full, an active candidate makes **one** flat, inactive holder yield per pass, through the normal cancel path. Inventory or a resting completion is never preempted. |
| `PMUS_RN1_DISTANT_ELASTIC` | The distant cap becomes a priority rule. A distant market beyond the cap may take a **free** slot when no live/near candidate of this pass could take it. A live/near candidate that can be selected makes a flat **excess** distant market yield, with no positive reward estimate needed. Behaviour inside the cap is unchanged. |
| `PMUS_RN1_RL_FAIR_FIRST` | A reward-led candidate with no independent fair is rejected before it spends one of the cycle's fresh book reads. The fair rule itself is unchanged. |
| `PMUS_RN1_RL_ATTRIB_ALL_LANES` | A programme market held by trading-led qualifies against the programme's real `maxSpread`. Without the flag, a missing programme meant no spread check, so qualifying time was overstated. Its trading_led lane is reported per market, with lane presence reported separately and never summed. This is THEORETICAL qualifying time, not a credit. |

## 5. Reward-led: verdict

The 13 programme markets produced 0 qualifying candidates in every pass.
Each pass rejected 1–5 as `no_independent_fair` (TT intl books are
placeholders, so `rl_band` is None) and 1–2 as `pregame_estimate_skipped`
(boot `reward_led.pregame_factor = 0.0`).

**Under the current fair rules, reward-led cannot trade these markets, and
that is the correct outcome.** The fair requirement is not lowered.

Capacity is not wasted in slots. The soft reserve only acts while a
qualifying candidate exists (`reserved = n_rl < RESERVE` inside the ranked
loop), so trading-led already gets the slot. The waste was the fresh book
reads (fixed by RL_FAIR_FIRST) and the attribution (fixed by
ATTRIB_ALL_LANES).

## 6. Replenishment and asymmetric inventory

These paths are unchanged. A test drives each one with every new flag on:

- after a full fill and after a partial fill, the same side re-posts after
  the refill cooldown;
- the inventory stays asymmetric inside the caps;
- the unpaired limit holds.

Test file: `tests/test_pmus_coherent_20261130.py`.

## 7. Replay (MODELLED, theoretical, rewards not modelled)

Script: `analysis/l5/sports/throughput/coherent_replay.py`. Results:
`coherent_replay_result.json`.

The replay compares the live trading-first policy (3 slots, ladder 2, $60
campaign, pauses, pace 3/min) against the same policy plus activity slots
(sim `activity_s=900`). 28 Nov is held out.

| Set | Fill | PROD fills / settled $ / worst | COHERENT | Unlimited slots (upper bound) |
|---|---|---|---|---|
| IS 21 Nov | touch | 0 / 0.00 / 0.00 | 0 / 0.00 (6 yields) | 0 / 0.00 |
| OOS 28 Nov | touch | 1 / −1.59 / −1.59 | 1 / −1.59 (3 yields) | 3 / +0.26 |
| OOS 28 Nov | queue | 3 / −1.44 / −1.59 | 3 / −1.44 (2 yields) | 7 / +0.94 |

- Paired difference COHERENT − PROD: $0.00.
- Capital use: slot occupancy 2.94–2.98 of 3 in every set.
- Markouts are in the JSON. There are too few fills for them to mean much.

**Conclusion:** on these NBA/NHL/CBB/CFB tapes, the selection rule changes
which orders rest (+16% orders) but not fills or P&L. Even every market at
once adds at most $0.94 modelled over about 5.7 recorded hours.

The binding constraint is **edge at the touch** (`tf_negative_ev`), not
slots. Activity selection is protective: inactive books stop holding slots.
It is not a profit lever on this evidence. The tapes contain no table
tennis, so the TT activity effect is not replayable here.

## 8. Verification

- Runtime harness (`flags_on_runtime.py`), every new flag on together with
  ARMED_BAND_RELEASE, WHOLE_QTY, LIVE_FIRST, SCALE, RETAIN and QUOTE_SEARCH
  (5 ticks):

  | Run | Result | Worst case vs $6.50 stop | Breach ticks / openings after breach |
  |---|---|---|---|
  | AB_STRESS | PASS | −6.220 | 0 / 0 |
  | AB_STRESS_LOTS | PASS | −6.285 | 0 / 0 |
  | AB_STRESS_SAME | PASS | −4.610 | 0 / 0 |

  All three logged zero `_error` kinds and zero swallowed Attribute/Type/Name
  errors. Production-config runs (3 slots, and 16 slots) with the flags on
  also PASS.
- With the exact production AE settings (INV .01), AB_STRESS_SAME's 5-lot
  scenario check fails on **both** 7695b019c and this branch. The cause is
  the configuration, not this change: 5 lots are EV-negative at INV .01.
- Flag-off equivalence vs 7695b019c: flags0, flags1, prod, m16 (16 slots),
  stress, lots and same are all identical in ORDER/FILL/CANCEL/release
  sequence and log-kind counts.
- Unit tests: `tests/test_pmus_coherent_20261130.py`, 18 tests.
- Full pytest: 7666 passed, 26 failed. The 26 failures are exactly the
  known pre-existing set, with 0 new and 0 gone.
- Clean image built from `deploy/pmus_spring_l5/Dockerfile`, with a CA-bundle
  build variant that is not committed. The harness was run inside it, from a
  throwaway pytest layer with harness and tests mounted read-only and no
  network. AB_STRESS, AB_STRESS_LOTS and AB_STRESS_SAME all PASS, with the
  same worst cases as on the host.

## 9. Remaining blockers

1. **No edge near the touch** on live NBA books: these books sit at or above
   the conservative fair. No controller change here creates edge. Adding
   speculative size or tightening the price was rejected.
2. **Size configuration is incoherent.** `RN1_QTY=5` is overridden by
   phase qty 2 and the pause minimum of 1. Raising the phase qty is an
   owner decision; it is not changed here.
3. **TT intl fairs are placeholders.** This leaves no reward-led trading,
   and the TT trading-led fair (for example 0.555 with lo=hi and age None)
   should be audited for whether it is truly independent.
4. Request budget deferred 6 of 114 openings.
5. The marginal-inventory variant needs more held-out data before any merge.
