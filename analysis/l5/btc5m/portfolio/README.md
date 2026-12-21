# Portfolio add selector with a simulated repair allowance (2026-12-21, corrected)

OFFLINE. Controller sources unchanged from 757ab0d33. MODELED: through-only fills on recorded top-of-book,
not fill evidence, not realized profit. The allowance values 0 / 0.01 / 0.02 / 0.04 are the owner's
predeclared sensitivity inputs (#251 7922790038), not approved limits. 239 windows are exploratory; no row
was tuned.

Supersedes `README_firstrun_SUPERSEDED.md` and the `*_SUPERSEDED` outputs. Two defects in the first wrapper:
1. a negative floor was passed as the peak, so `select()` returned `()` before evaluating any bid;
2. the filter wrapped only the engine: cheap-ladder rungs, placed after the engine on the same decision,
   bypassed it, and an engine proposal at a rung's price was passed as an already-approved resting order.
   The stop arm leaked the same way for one decision. `portfolio_239_firstrun_tagged_SUPERSEDED.json` is the
   first configuration re-run with every fill tagged by source (478 of 478 results identical to the first run).

Corrected wrapper (`tests/research_portfolio_replay.py`): protected profit = max(0, previous peak, floor);
the filter sits on the final proposal after the ladder step; a resting order passes only if the selector
admitted it or it was resting when both sides were first held. Post-pair fills without an admission in the
stop and selector arms: 0 in every run below.

Allowance ledger (`research/portfolio_ledger.py`, 6 control tests): one cumulative allowance per window; a
repair may START only from equal holdings with a negative floor and no protected profit; charge = worst floor
drop of the clip over any fill subset; outstanding and cancel-pending remainder reserved once; fills become
spend; only a confirmed unfilled remainder is released; nothing replenishes on a rebound or a restart.
Gap-reducing buys that do not lower the floor stay eligible at zero allowance.

## All 239 windows, settled sum (per window)

| arm | default | at bid |
|---|---|---|
| unchanged controller | -12.16 (-0.0509) | -9.78 (-0.0409) |
| stop after initial purchases | **-8.88 (-0.0372)** | **-6.44 (-0.0269)** |
| selector, allowance 0 | -9.04 (-0.0378) | -6.93 (-0.0290) |
| selector, allowance 0.01 | -9.04 (-0.0378) | -6.93 (-0.0290) |
| selector, allowance 0.02 | -9.10 (-0.0381) | -6.97 (-0.0292) |
| selector, allowance 0.04 | -10.14 (-0.0424) | -7.84 (-0.0328) |

One-sided windows (42 default, 33 at bid) are identical in every arm: -9.06 and -8.01.
Worst window is the same in every arm: -0.3236 default, -0.3950 at bid (both stranded openings).

## Repair of an initially losing pair

Windows whose first two-sided position has a negative floor: 114 default, 117 at bid.

| allowance | repair submissions | windows with a charged fill | both outcomes turned positive | failed repairs | settled vs allowance 0 | worst added downside |
|---|---|---|---|---|---|---|
| default 0 | 0 | 0 | 0 of 114 | - | - | - |
| default 0.01 | 7 | 0 | 0 of 114 | 0 | 0 | 0 |
| default 0.02 | 20 | 3 | 0 of 114 | 3 | -0.060 | -0.020 |
| default 0.04 | 195 | 88 | **3 of 114** | 85 | **-1.098** | -0.0396 |
| at bid 0 | 0 | 0 | 0 of 117 | - | - | - |
| at bid 0.01 | 12 | 0 | 0 of 117 | 0 | 0 | 0 |
| at bid 0.02 | 26 | 5 | 0 of 117 | 5 | -0.039 | -0.020 |
| at bid 0.04 | 213 | 90 | **6 of 117** | 84 | **-0.914** | -0.0400 |

Completed cycles (back to equal holdings after a charged fill): 0 at 0.01 and 0.02; 2 default and 5 at bid
at 0.04. Allowance spent at 0.04: 2.55 default, 2.61 at bid.

Minimum spend an edge-positive first clip needs, per losing-pair window (zero-allowance arm): median 0.021;
at most 0.01 in 6 / 11 windows; at most 0.02 in 18 / 23; at most 0.04 in all 114 / 117. That is why 0.01
admits almost nothing and 0.04 activates in every such window.

Upstream, at balanced-negative decisions (zero-allowance arm): no fresh proposal reached the selector on
1,692 / 1,904 of 4,746 / 4,988 decisions; no gate was loosened.

## Campaign F and control paths (`portfolio_F_and_controls.json`)

Six recorded Campaign F windows: the allowance is used in one (15:25 at bid, 0.04 arm: 0.0336 spent, result
-0.025 -> -0.0586). 15:15 and 15:20 are stranded and identical in every arm. Synthetic one-way and
late-reversal paths never reach two-sided inventory: no activation, identical in every arm. Partial reversal:
balanced and losing, no fresh proposal upstream, no activation.

## Campaign 8 and Campaign F historical fills (`hist_c8.json`, `hist_f.json`)

Unchanged by the corrections (no wrapper involved; the one retention case, 15:10, had a positive peak).
Campaign 8: 37 later fills, +0.1284 settled, 36 pass risk and retention; valuation unavailable (no 14 Dec
book in the research environment).

## Reading

In this model no allowance improves on stopping, and larger allowances lose more: at 0.04 a repair turns both
outcomes positive in 3 to 5 percent of losing pairs and leaves the rest worse off. The model's fills are not
validated against live fills, and Campaign 8's actual later fills were positive.

## Missing opposite leg after a charged repair fill (at bid, $0.04; #251 7923740064)

Modeled replay, not fill evidence and not realized profit. Same replay as above re-run with `L5_PF_TRACE=1`
(239/239 windows identical to the stored results); analysis in `opposite_leg.py`, output
`opposite_leg_atbid_0.04.json`. No gate, limit or source file changed.

- 90 windows had a charged repair fill. 4 ended with equal holdings (5 had a completed cycle at some point);
  6 ended positive on both outcomes.
- The controller proposed a gap-reducing bid on the light side on every decision with unequal holdings
  (no decision without one). Furthest stage per window: selector refused every one 75; admitted but rested
  unfilled 5; admitted and fully filled 10; executor veto 0; partial 0.
- Refusals of gap-reducing bids: 2,846 decisions; 2,824 on the standalone test `qty*(value-price) > fee`,
  19 re-price of a resting order, 3 whole-position retention or risk.
- First refused gap-reducing bid, all 90 windows: reason standalone test; the bid would have RAISED the floor
  (+0.012 to +0.040, median +0.025) while its standalone value was negative (-0.0005 to -0.0125). The value
  the wrapper supplies is the side's mid less the 0.02 haircut and adverse ticks, so a bid at the bid is
  0.01 to 0.025 above it by construction. Time remaining 99 to 258 s (median 208 s). If filled, that first
  bid would have returned the floor to its pre-cycle level in 39 of 90 windows and above zero in none.
- HYPOTHETICAL, no order sent (hindsight existence checks, not a decision rule):
  - refused bids at the controller's own prices whose fill would restore the pre-cycle floor: 72 windows,
    recorded ask reached the bid before the next decision in 68; both outcomes positive: 42 windows, 40 reached.
  - buying the whole gap at a recorded ask before 270 s (taker fee by formula, rounded up to the cent):
    restores the pre-cycle floor in 57 windows, both outcomes positive in 33.
  - neither a refused quote nor a recorded ask could restore the pre-cycle floor in 17 windows.
- Not checked: fill-model parity with live; per-contract and per-window taker caps and minimum order size in
  the hypothetical crossing (only the two-sided limits and the time cutoff were applied).

## Whole-position admission of the gap-reducing bid: alternatives A and B (#251 7926959739)

Modeled replay at bid, 239 windows, fixed simulated $0.04 allowance. Not fill evidence, not realized profit.
Baseline = selector@0.04 as at 972ce8a22 (re-run here: identical to the stored results, as is stop).
`research/portfolio_gap.py` (rule), `tests/test_portfolio_gap_offline.py` (8 controls), `gap_alt.py`,
`gap_alt_atbid_0.04.json`. The owner's selector file is unchanged; no src, gate or limit change.

When the selector holds and holdings are unequal, ONE maker bid on the light side may be admitted:
A if its fill strictly raises the fee-inclusive worst payoff; B if in addition both payoffs are strictly
positive after the fill. Highest post-fill floor first, then EV. Quantity capped at the gap net of buys
outstanding on the light side. Risk check, readiness (ownership, cancel confirmation), value and fill
probability checks and the 50% profit reserve still apply. Decisions use decision-time state only; in all
239 windows each alternative's decisions equal the baseline's up to its own first admission.

| 239 windows | baseline | stop | A | B |
|---|---|---|---|---|
| settled sum | -7.8435 | -6.4374 | -7.6527 | -7.6531 |
| vs baseline | - | +1.4061 | +0.1908 | +0.1904 |
| vs stop | -1.4061 | - | -1.2153 | -1.2157 |
| both payoffs positive (windows) | 92 | 86 | 87 | 119 |
| two-sided ending unequal | 133 | 5 | 38 | 92 |
| residual unmatched qty / $ at avg cost | 13.16 / 5.01 | 0.54 / 0.26 | 3.13 / 1.04 | 9.46 / 3.51 |
| worst window | -0.3950 | -0.3950 | -0.3950 | -0.3950 |

- By group (baseline / stop / A / B): 90 charged-fill windows -3.3106 / -2.3966 / -2.9096 / -2.9100;
  116 other two-sided +3.4745 / +3.9666 / +3.2643 / +3.2643; 33 one-sided -8.0074 in every arm.
- Charged-fill windows ending equal: 4 / 90 / 87 / 33; both payoffs positive: 6 / 0 / 1 / 33.
- A: 354 admissions in 145 windows; 156 filled in full (127 windows), 198 rested unfilled, 0 partial,
  0 not sent; 352 had negative standalone EV; 2 capped. Windows changed 128: 84 better (+1.6631),
  36 worse (-1.4723, lost upside).
- B: 153 admissions in 97 windows; 101 filled in full (72 windows), 52 unfilled; 7 capped.
  Windows changed 73: 33 better (+1.0255), 32 worse (-0.8351).
- Where the baseline ended unequal (133): light side won 116, alternatives +1.3636 (A) / +0.8017 (B);
  heavy side won 17, -0.9725 (A) / -0.5490 (B).
- Baseline's 10 full-fill windows, 6 ending unequal: in 5 the admitted opposite order was larger than
  the gap (e.g. gap 0.05, order 0.10) and flipped the heavy side; in 1 (08:45Z) holdings were equalised
  and a later add under protected profit made them unequal again.
- Not checked: fill-model parity with live; partial fills never occur in this fill model (unit control only).

## Where B loses to stop in windows that stop settles positive (#251 7927254596)

From the existing traces of 33d283959 (no new replay). Retrospective groups, never decision inputs.
`winning_attr.py`, `winning_attr_B_vs_stop.json`. Modeled, not fill evidence.

- 42 windows, B minus stop -0.7023 (3 better, 39 worse) = completed extra pairs +0.0836, terminal unmatched
  cost -0.7859, unmatched payoff 0, fees 0 (maker).
- 39 windows end with an unmatched leg; the unmatched side won in 0 of 39.
- Origin of the 115 extra fills: 71 selector adds from equal holdings (the older selector logic, under
  protected profit), 14 selector adds that reduced a gap, 30 fallback-B fills. Every re-opening was a
  selector add, none a fallback.
- Unfilled admissions: 55 selector adds, 26 fallback bids.
- In the 39 unmatched windows a light-side bid was resting on 943 of 1,041 unequal decisions and did not
  fill (median 204 s from the first unequal decision to the end). Fallback could not fire on 34 decisions
  (reserve or risk) and 3 (not ready).
- Baseline arm, same 42 windows: a light-side complement was refused on the standalone test in 38 windows
  (257 decisions).
- Completed extra pairs (23 windows): pair cost 0.80 to 1.03, median 0.98, 3 above 1.
- First fallback fill (21 windows): median floor gain locked 0.021. HINDSIGHT: a lower recorded ask came
  later, before 270 s, in 9 (sum 0.2543 after taker fee); not a decision rule.
- Campaign 8, authenticated fills: 05:50 nine post-pair fills, 0.48 matched at pair cost 0.8435
  (+0.0751), 0.12 unmatched (-0.0319); 06:00 one add and its complement, pair cost 0.90 (+0.0500).
- `portfolio_gap.py`: a capped bid now keeps the full fee bound (no proration). Modeled maker fee is zero,
  so replay results are unchanged.

## Complement trace per cycle, B arm (#251 7927762939)

Existing traces of 33d283959, no new replay. `complement_trace.py`, `complement_trace_B.json`. Modeled.
A cycle = unequal holdings from the first unequal decision until equal again or the window ends.

42 windows stop settles positive and B changes: 77 cycles, 42 closed (median 6.3 s), 35 unfinished.
- Decision states while unequal: complement resting at an unchanged upstream quote 974; entry admitted 87;
  replacement requested and dropped by the wrapper 8; refused on reserve or risk 9; not ready 3.
- Wrapper drop of a re-price (lines 128-144): 8 decisions; re-entry after 5.0 s median, 8.9 s max; 1 never
  re-entered. Not the main cause here.
- Of the 974 resting decisions, 954 were behind the light side's best bid. 34 of the 35 unfinished cycles
  end with the complement resting behind the best bid; the other was refused on reserve or risk.
- The upstream complement price was never above the price that keeps the pre-cycle floor (0 of 1,048
  proposals); at cycle start it equals that price (median difference 0 ticks) and is 1 tick behind the bid.
- Unfinished cycles: the best bid was at or below the floor-keeping price at some decision in 13 of 35; a
  recorded ask within it after taker fee before 270 s in 0 of 35.
- All 239 windows: 215 cycles, 123 closed, 92 unfinished; 55 unfinished end refused (not both positive),
  34 resting behind the bid. Wrapper drops 38, re-entry median 5 s, max 95 s, 10 never re-entered.

Fill-rule property: in 208 of 208 cycles with a known opening price, at the first unequal decision
(opening add price + light-side best bid) >= 1.00 (exactly 1.00 in 87, above in 121). The replay fills a
resting bid only when the recorded ask comes down to it, so at the moment an add fills the complement's bid
is already at or above the floor-keeping price. Campaign 8 05:50 authenticated fills completed adds at pair
costs 0.88 to 0.94 (0.90, 0.88, 0.94) within 11 to 16 s. Whether real fills arrive without the top of book moving through
cannot be judged without the 14 Dec book.

Recorder coverage for Campaign 8 (logs only): calibration status lines continuous 14 Dec 05:30-07:15Z
(14-15 per 15 min), refused 0, written 1,290,771 at 05:49Z and 1,323,987 at 06:09Z. That the files are
still on the volume is not verified.

## Completion pricing path and cycle reconciliation (#251 7928084897)

`completion_path.py`, `completion_path_B.json`. The replay now records the controller's own
`completion_payoff` trace per decision (trace only; rerun of stop and B identical, 0 of 478 arm-windows differ).

42 windows, 1,081 unequal decisions, `locked_high_water` present on all of them:
- payoff rule priced the light bid on 1,043: KEEP_HYSTERESIS 954, PLACE 75, REST_ABOVE_CAP 9, KEEP_DWELL 5;
- base path on 38: NOT_ABOVE_EXISTING_RULE 35, REPRICE_TARGET_MOVED 3;
- price equals the payoff cap on 1,035 decisions, below it 32, above it 14;
- hysteresis keeps are at the cap (953 of 954) and behind the bid (937): the cap binds, not the hysteresis.
Other windows, 2,659 unequal decisions: no locked profit on 2,344; base path at the bid on 1,676 (then refused
by B as not both positive); CAP_BELOW_TICK 502.

Reconciliation, same 42 ids: incremental B-only fills give 35 equal returns and 39 terminal gaps; whole
holdings observed at decisions give 42 closed and 35 unfinished. 37 windows agree. The 5 that differ are the
5 where the stop arm itself ends unequal: in 4, B's extra fills close the stop arm's gap (an incremental
"terminal gap" that is a completed pair in holdings; 6 closed cycles), and 12-13 04:20Z closes that gap and
then reopens (1 closed, 1 unfinished). 35 + 7 = 42 closed; 39 - 4 = 35 unfinished.

14 Dec data: the export bucket holds no 14 Dec object (152 keys scanned). Order alignment not started.

## Campaign 8 orders against the recorded book (#251 7928985664; owner-approved export)

`c8_fill_align.py`, `c8_fill_align_summary.json`. Export `recorder-export/20261214T0500Z_20261214T0800Z`:
309,759 calib records, three hourly files, sha256 equal to the manifest and to the source files. Raw recorder
data is private and not committed. All 24 windows have depth and trades.

145 placements: 84 filled, 41 canceled, 20 rejected. 120 rested (5 crossed at placement).
- Filled, resting (76): the recorded top of book reached our price by the logged fill time in 60 (THROUGH);
  in 16 only a public print at or below our price did (TOUCH); neither in 0.
- Replay fill rule on those 76: fills by the actual time 60, later in the window 12, never 4.
- Canceled, resting (44): the rule would have filled 12 inside the upper-bound live interval; 32 not.
  Cancel times are not in the fixture, so those 12 are an upper bound.
- The lane logged a fill a median 3.8 s after the book reached the price (fixture fill times are lane-observed).
- Rejected (20): the book reached the price within 1 s of placement in 18 (post-only would have crossed).

05:50 and 06:00: every add and every complement was placed behind its side's best bid (adds 4, 2, 3 ticks;
complements 6, 3, 2 ticks at 05:50) and filled when the market traded back through it. At complement
placement the add price plus the light side's best bid was 0.96, 0.91, 0.96 (below 1.00).
Resting orders with a filled final state (79, three of them without a matched fill row) were a median 4 ticks
behind the bid at placement; 11 were at or ahead of it.

14 Dec was not more volatile than the replay days: mean 15 s mid move 0.061 vs 0.072 on 12-13 Dec.

Not shown: that placing behind the bid is profitable (7 of 7 unmatched adds lost in this campaign); queue
position; partial fills; the lane-to-recorder clock offset (1 s tolerance applied).

## Corrections to the Campaign 8 alignment, like-for-like timing, behind-bid arms (#251 7929773341)

**Correction (supersedes the table above).** 5011da902 treated "no matched fill row" as not filled, which put
three filled orders among the canceled controls, and its better-price fallback could take a later unrelated
fill. `c8_fill_align.py` now groups by final state, matches fills at the exact order price, bounds the fallback
by the next same-side placement and flags it. Tests: `tests/test_c8_fill_align_offline.py` (4).
- 145 placements: 83 filled with a fill time, 1 filled with no fill row (timing unknown), 41 canceled with zero
  fill, 20 rejected. Matching: 83 exact, 0 better-price, 3 flagged ambiguous (same side and price repeated).
- Resting, filled, timed (78): THROUGH 61, TOUCH 17, NEITHER 0 with 1 s tolerance; 58 / 18 / 2 with zero
  tolerance and no pre-placement observation.
- Canceled controls (41): up to the next same-side placement THROUGH 10, TOUCH 8, NEITHER 23 (zero tolerance
  9 / 9 / 23). That bound is not proven (no cancel times, overlap not excluded). To window end, the only proven
  upper bound: THROUGH 17, TOUCH 7, NEITHER 17.
- Distance behind the bid is not stable before placement: it differs between 2 s before and placement in 74 of
  78 fills (median 5 ticks at -2 s, 4 at -1 s, 4 at placement). The fixture has no decision-time quote, so
  intent versus drift cannot be separated.

**Same moments, both datasets** (`cycle_timing.py`, `cycle_timing_summary.json`). Sum = add price + light
side's best bid.
- Campaign 8, 19 cycles: below 1.00 in 9 at first book reach, 9 at logged fill, 9 at complement placement
  (median 1.00 at each). Logged fill is a median 4.2 s after first book reach (max 5.0 s); the complement is
  placed at the logged fill in 17 of 19. Book age at placement: median 0.06 s.
- Replay B, 208 cycles: at the first decision 208 of 208 are at or above 1.00 (mechanical at the fill instant).
  At complement send (162 cycles): below 1.00 in 44, at or above in 118; the send is at the first decision in
  118.
- The earlier 0.96 / 0.91 / 0.96 versus 208 of 208 compared different moments and is withdrawn. Like for like
  at complement placement: 9 of 19 below 1.00 live, 44 of 162 modeled. First book reach is not a venue fill time.

**Behind-bid arms** (`behind_bid.py`, `behind_bid_239.json`; wrapper arms `+adds`, `+comps`, `+both`). Cap =
lower of the controller's quote and side best bid minus 3 ticks, from the decision-time book; a resting quote
within the controller's own one-tick hysteresis of the cap stays; prices below one tick are skipped. Controls
(stop, B) reproduce exactly. Modeled, at bid, 239 windows, simulated $0.04.

| arm | settled sum | vs stop | vs B | both positive | unequal two-sided | unmatched cost | worst |
|---|---|---|---|---|---|---|---|
| stop | -6.4374 | 0 | +1.2157 | 86 | 5 | 0.26 | -0.3950 |
| B | -7.6531 | -1.2157 | 0 | 119 | 92 | 3.51 | -0.3950 |
| B + adds behind | -8.0548 | -1.6174 | -0.4017 | 120 | 90 | 4.34 | -0.3950 |
| B + complements behind | -7.2437 | -0.8063 | +0.4094 | 88 | 57 | 1.72 | -0.3950 |
| B + both behind | -7.5207 | -1.0833 | +0.1324 | 88 | 45 | 2.15 | -0.3950 |

No arm beats stopping after the opening. The unmatched side lost in 89 of 90, 54 of 57 and 45 of 45 windows.

## Timing corrections and the fixed 4 s post-add delay (#251 7930286834)

**Timing, corrected** (`cycle_timing.py`). Book reach and first print are now separate events.
- Campaign 8, 19 cycles: a recorded book reach in 16, print only in 3, neither in 0. Fill price equals the
  limit in 19 of 19; no partial fills in the fixture (84 of 84 filled orders at full quantity).
- Sum below 1.00: at book reach 6 of 16; at first print 17 of 19; at logged fill 9 of 19; at complement
  placement 9 of 19.
- Book reach to logged fill, the 16 with both: stayed below 2, improved to below 4, deteriorated 4, stayed at or
  above 6. Below 1.00 is 6 of 16 before and 6 of 16 after: no aggregate improvement over the interval.
- The 4.2 s median from book reach to logged fill is not a notification latency. The fixture has no exchange
  fill timestamps, and its lane timestamps are never closer than 5.35 s apart (38 of 137 gaps are about 6 s):
  they are loop times of a lane that acted about every 5.5 s.
- Replay complement matching is bounded to the same unequal run; counts are unchanged (162 of 208 cycles send a
  complement, 44 below 1.00). The 168.9 s maximum is a late send inside one long cycle.

**Fixed 4 s post-add delay** (`research/post_add_delay.py`, 5 tests; arm `altB@0.04+delay4`; `delay4.py`,
`delay4_239.json`). After a fill leaves holdings unequal, fresh quotes wait for the first decision at least 4 s
later. Fills and exposure are booked immediately; resting orders, cancels, cutoffs and risk checks are untouched.
One value, no sweep. Controls reproduce exactly. Modeled, at bid, 239 windows, simulated $0.04.

| arm | settled sum | vs stop | vs B | both positive | unequal two-sided | unmatched side lost | worst |
|---|---|---|---|---|---|---|---|
| stop | -6.4374 | 0 | +1.2157 | 86 | 5 | 0 of 5 | -0.3950 |
| B | -7.6531 | -1.2157 | 0 | 119 | 92 | 90 of 92 | -0.3950 |
| B + 4 s delay | -7.4713 | -1.0339 | +0.1818 | 119 | 94 | 92 of 94 | -0.3950 |

- Versus B: 24 windows better (+0.2405), 9 worse (-0.0587), 206 same; top 5 gains are 63% of the gain.
- Versus stop: 51 better (+1.1972), 94 worse (-2.2311).
- Waits served 217, none unserved; realised wait 5.0 to 9.9 s, median 7.6 s, because decisions sit on a 5 s grid.
  334 fresh quotes withheld. Two windows that B completed end unequal with the delay; none the other way.
- Fees are identical in all three arms (2.92): post-pair fills are maker fills.
The delay does not make accumulation beat stopping.
