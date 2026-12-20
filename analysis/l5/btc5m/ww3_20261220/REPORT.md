# ww3 2026-12-20 (btc5m-ww3-20261220-0030z): reconstruction, order-read diagnosis, corrections

Offline engineering only. No deployment, no arming, no venue calls, no limit changed.
Parent: live lane release `de1997b12dc378e1cd0c0b629338007dc234cd7b`. Branch `dev/l5-btc5m-firstfill-fix`.
Code commit: `9cd097834` (see "Commits" at the end for the final SHA).

Input: Railway log exports of the six live windows 00:30–00:55Z (260 `L5_BTC5M_STEP`, 434 other rows).
They contain order ids and are **not committed**. `reconstruct.py` (this directory) regenerates the tables
from them. Every "feasible" row below is a **quote that was seen** in that step's authenticated book (the
same book the fallback evaluated), never a fill.

## 1. Campaign result (settlement arithmetic on venue-confirmed fills)

| window | fills UP / DOWN | all-in cost | own outcome | settlement P&L | notes |
|---|---|---|---|---|---|
| 0030 | 0.68 / 0.68 | 0.666 | UP (venue AGREE) | +0.0040 | one-leg opening recovered by fallback taker; read failure halt |
| 0035 | 0.50 / 0.50 | 0.49 | UP | +0.0100 | maker completion at 0.20 after 190 s one-legged |
| 0040 | 0.50 / 0.75 | 0.4825 | UP | +0.0175 | fallback taker at 0.09; read failure halt; extra DOWN 0.25 unpaired |
| 0045 | 0.81 / 0.81 | 0.8139 | DOWN | −0.0139 | fallback taker at 0.49 after 80 s; read failure halt |
| 0050 | 0.50 / 0 | 0.325 | DOWN | **−0.3250** | **stranded** UP leg |
| 0055 | 0.75 / 0.75 | 0.75 (+0.01 fee) | UP | −0.0100 | fallback taker at 0.81; read failure halt |
| **total** | | | | **−0.3174** | settlement arithmetic; only 0030 is venue-verified (SETTLE_RECON); **not realized** |

Fees are the venue's own per-order commission (0.01 on each of three taker fills). No rebate or reward is
counted. One stranded window cost 30x the sum of the other five windows' results.

## 2. First-fill reconstruction (task 1; R01/R02, S02/S03)

Live recovery terms (from the STEP/MH_FALLBACK rows): pair cap 1.15 (light ≤ 1.15 − heavy avg), all-in
ceiling 1.15, loss ≤ 0.08/ct (heavy avg + limit + exact taker fee − 1), cumulative opening loss ≤ 0.04,
fee coefficient 0.11 with venue rounding, slippage 0 ticks, trigger `fb_move_ticks` 20 / `fb_wait_s` 30,
one fallback attempt per opening (`HANDED_OVER:RETRIES_EXHAUSTED` after attempt 1), deadline 170 s. Light ask = UP ask when DOWN is heavy, 1 − UP bid when UP is heavy.

### 0050 — stranded (UP 0.5 @0.65 filled t 75.3 s; DOWN settled; −0.325)

| utc | t_s | UP bid/ask | light (DOWN) ask | loss/ct | gates | live verdict | live outcome |
|---|---|---|---|---|---|---|---|
| 00:51:17 | 75.7 | 0.59/0.60 | 0.41 | 0.0866 | LOSS/CT>0.08 | NO_CROSS:LOSS_ABOVE_PER_CONTRACT | WAITING_MAKER |
| 00:51:27 | 84.5 | 0.50/0.51 | 0.50 | 0.1775 | PAIR>1.15 | NO_CROSS:PAIR_ABOVE_CEILING_ALL_IN | WAITING_MAKER |
| 00:51:31 | 90.7 | 0.49/0.50 | 0.51 | 0.1875 | LIGHT_ABOVE_CAP | NO_CROSS:LIGHT_ABOVE_CAP | — |
| 00:51:38 | 97.5 | 0.51/0.52 | 0.49 | 0.1675 | PAIR>1.15 | NO_CROSS:PAIR_ABOVE_CEILING_ALL_IN | WAITING_MAKER |
| **00:51:44** | **103.5** | 0.69/0.70 | **0.31** | **−0.0165** | **FEASIBLE** (all-in 0.9835) | **WAIT_TRIGGER** (moved 0 < 20, elapsed 27.8 < 30) | WAITING_MAKER |
| 00:51:51 | 109.7 | 0.68/0.69 | 0.32 | −0.0061 | FEASIBLE | CROSS (by wait) | CANCEL_PENDING (resting DOWN maker withdrawn first) |
| 00:51:56 | 112.6 | 0.68/0.69 | 0.32 | −0.0061 | FEASIBLE | CROSS | taker DOWN 0.50 @0.32 sent 00:51:55.55, venue NEW, **0 filled**, remainder cancelled |
| 00:52:02 | 120.9 | 0.61/0.62 | 0.39 | 0.0662 | FEASIBLE | — | HANDED_OVER:RETRIES_EXHAUSTED (one attempt allowed) |
| 00:52:41–49 | 160.8–166.8 | 0.58–0.59 | 0.41–0.42 | 0.087–0.097 | LOSS/CT>0.08 | — | RETRIES_EXHAUSTED |
| 00:53:01 | 180.1 | 0.62/0.63 | 0.38 | 0.0559 | FEASIBLE | — | HANDED_OVER:PAST_DEADLINE (170.2 s) |
| later | 186–250 | falling to 0.01 | 0.50→0.99 | — | refused | — | maker DOWN bids 0.30/0.33 never filled |

Earliest feasible recovery under the existing 0.08/ct and 0.04 caps: **t 103.5 s, DOWN 0.31 (a locked gain,
−0.0165/ct)**. The existing trigger waited 2.2 s short of its 30 s timer. The cross decided at 109.7 s was
sent 2.6 s after its decision (cancel-first of the resting maker), at the decision book's 0.32 with 0 slippage
ticks; the step's later depth snapshot already showed UP bid 0.65 (DOWN 0.35): the book had moved 3 ticks,
and the order rested unfilled until cancelled. Two more feasible quotes followed (120.9 s, 0.066/ct;
180.1 s, 0.056/ct) but the live configuration allowed one attempt and a 170 s deadline.

Whether an earlier send would have filled is **not knowable from these logs**. A lock-in trigger (below)
would have opened at 103.5 s, one step (~6 s) earlier than the live cross; it still needs the same
cancel-first sequence.

### 0030 — late completion (DOWN 0.5 @0.27 filled t ≈ 36 s; completed t 63.6 s)

| utc | t_s | UP bid/ask | light (UP) ask | loss/ct | gates | live verdict | live outcome |
|---|---|---|---|---|---|---|---|
| 00:30:40 | 36.95 | 0.77/0.78 | 0.78 | 0.0689 | FEASIBLE | CROSS (moved 21) | resting UP maker withdrawn; **after-withdraw book 0.81** → 0.0969/ct → HANDED_OVER_AFTER_CANCEL:LOSS_ABOVE_PER_CONTRACT |
| 00:30:46 | 44.7 | 0.76/0.78 | 0.78 | 0.0689 | FEASIBLE | CROSS | CANCEL_PENDING (cancel request→confirm 6.07 s) |
| 00:30:53 | 51.6 | 0.77/0.78 | 0.78 | 0.0689 | FEASIBLE | CROSS | taker UP 0.50 @0.78 sent; venue FILLED @0.71 within 2 ms; post-ack read **ORDER_READ_FAILED:HTTPError** → UNCERTAIN → LEDGER_HALTED |
| 00:31:05 | 63.6 | 0.75/0.76 | — | — | — | — | next read books the 0.71 fill; halt lifts; accumulation resumes |

Earliest feasible: **t 36.95 s (the first-fill step)**; the existing trigger fired on that step. The 15 s delay
came from the after-withdraw re-price (0.81 at that instant) and a 6 s cancel confirmation, not from the
trigger. The halt cost one step (~12 s).

### 0045 — late completion (DOWN 0.5 @0.53 filled t 59.2 s; completed t 144–156 s)

| utc | t_s | UP bid/ask | light (UP) ask | loss/ct | gates | live verdict |
|---|---|---|---|---|---|---|
| 00:46:01–00:47:09 | 59–128 | 0.58–0.77 | 0.60–0.78 | 0.156–0.329 | LIGHT_ABOVE_CAP / PAIR>1.15 | NO_CROSS (11 steps) |
| 00:47:16 | 134.3 | 0.55/0.56 | 0.56 | 0.1171 | LOSS/CT>0.08 | NO_CROSS:LOSS_ABOVE_PER_CONTRACT |
| **00:47:23** | **141.3** | 0.48/0.49 | **0.49** | **0.0475** | **FEASIBLE** | CROSS → CANCEL_PENDING |
| 00:47:27 | 144.3 | 0.47/0.50 | 0.50 | 0.0575 | FEASIBLE | taker UP 0.50 @0.50 sent, venue FILLED @0.49; read failed → halt ~20 s |

Earliest feasible: **t 141.3 s**, the same step the existing trigger crossed. The heavy DOWN fill at 0.53
was adverse (UP jumped 0.42 → 0.67 as it filled); no feasible quote existed for 82 s. The light bid was
above the cap (`NO_CROSS:LIGHT_ABOVE_CAP`) because heavy avg 0.53 leaves 1.15 − 0.53 = 0.62 room.

### 0035, 0040, 0055 (feasible quotes the trigger waited on, then better completions)

| window | first fill | feasible WAIT_TRIGGER steps (loss/ct) | actual completion |
|---|---|---|---|
| 0035 | UP 0.5 @0.78, t 37.7 | 37.7–56.0 s (+0.030 … +0.061) | maker DOWN @0.20 at t 228 (pair 0.98, +0.01) |
| 0040 | UP 0.5 @0.84, t 62.8 | 62.8–87.8 s (+0.015 … +0.036) | taker DOWN @0.09 at t 96.7 (−0.061/ct) |
| 0055 | UP 0.5 @0.19, t 47.0 | 53.4–74.0 s (+0.026 … +0.072) | taker DOWN @0.81 at t 88 (+0.017/ct) |

In all three, crossing at the first feasible quote would have paid more than waiting did. This is why the
correction below only opens on a break-even-or-better lock, and does not cross on any feasible quote.

### The r9 first-fill taker hook (4c1074c, `ff_taker`, default 0)

It requires pair all-in ≤ 0.98 (and fee/ct ≤ 0.08, cumulative fees ≤ 0.04). On these six windows it would
have opened the trigger **only in 0040 at 93.9 and 96.7 s**, steps where the existing trigger had already
crossed. In 0050 it refuses PAIR_ABOVE_CEILING (0.9835 and 0.9939 > 0.98). **It would have added nothing.**
It stays off. Its "0.08/ct" is a fee cap, not the existing loss-per-contract cap, so it is not the same
authority as the live fallback.

### Opening delay (finding, no change)

In every window after the first, the opening was refused `CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM`
until the previous window's settlement was booked, so the opening pair was placed only at t 32.6 / 52.5 /
47.8 / 49.5 / 43.0 s (0035–0055). The gate is a safety restriction (R04) and is unchanged. It is reported
because it removes 30–50 s of every window.

## 3. The 0030 ORDER_READ_FAILED:HTTPError (task 2; R03/R04)

Code path: `_mh_fallback_step` → `_place` (submit, ack ~0.1 s) → `_taker_open_settle` → `_read` →
`transport.order(venue_id)` (`GET /v1/order/{id}`). On any exception `_read` marks the row UNCERTAIN and
halts the ledger (`HALT_ORDER`); `_taker_open_settle` then skips the remainder cancel for that leg; the halt
lifts at the next clean read (`_refresh_halt`).

Evidence (all five opening-fallback crossings of the campaign):

| window | venue result | venue fill time after create | immediate read | halt |
|---|---|---|---|---|
| 0030 | FILLED @0.71 | ~1.3 ms | **HTTPError** | ~12 s |
| 0040 | FILLED @0.09 | ~1.8 ms | **HTTPError** | ~11 s |
| 0045 | FILLED @0.49 | ~1.0 ms | **HTTPError** | ~20 s |
| 0050 | NEW, 0 filled, later cancelled | — | **read OK** | none |
| 0055 | FILLED @0.81 | ~1.6 ms | **HTTPError** | ~10 s |

Diagnosis: the single exact-id read made ~0.3–0.5 s after the ack fails whenever the order filled
instantly, and succeeds for an order that is still working; a read one step later always succeeded. The most
likely cause is a short venue-side lag before a just-filled order is readable by id. **Not verified:** the
logs record only the exception type, not the HTTP status (404 vs 5xx) or the response body.

Impact: fail-closed held every time (no duplicate order, no exposure understated: the UNCERTAIN leg kept its
reservation). The cost was one halted step per crossing (10–20 s with every action refused).

Correction (smallest, default OFF): `L5_BTC5M_ORDER_READ_RETRY=ON`. `_read` now goes through
`_order_read`, which retries only a read that **raised**, of the same venue id, after 0.25 / 0.5 / 1.0 s
(at most 1.75 s added to one step), and records each failed attempt on the ledger row (`read_retries`, with
the HTTP status when the exception carries one). An answered-but-incoherent row is never retried. When
every attempt fails, the row goes UNCERTAIN with the identical reason string. GET only: nothing is
submitted, re-sent or cancelled. A private order stream reconcile was not used: that stream is labelled
HINT ONLY in this lane and never books a fill.

## 4. Fallback trigger correction (task 3)

The only trigger miss is 0050 at t 103.5 s: a plan already passing every existing gate, at a locked gain,
waited on a timer. Correction (default OFF): `L5_BTC5M_FB_LOCKIN_TRIGGER=<loss/ct>` (valid −0.05…0.08;
unset, malformed or out of range = off). After the existing plan is priced, if it is ok and its
`loss_per_contract` ≤ the value, the trigger opens (`eval.by_lockin`, `eval.lockin_trigger` doc with refusal
reasons LOCKIN_OFF / PLAN_NOT_OK / LOSS_PER_CONTRACT_UNREADABLE / ABOVE_LOCKIN). It opens the trigger only.
Withdrawal by exact id, re-pricing after withdrawal, cumulative allowance (earlier attempts charged at their
limit), window risk, shared reservation, retries and deadline are all unchanged. A plan without a
per-contract figure (per-contract cap unset) never opens it.

Proposed value 0.00. At 0.00, 0050 (−0.0165) opens. The 0035/0040/0055 waits (+0.015 … +0.072) and the
2026-12-12 incident paths (01:15Z, 01:40Z, 00:50Z, whose late maker completion at pair 0.90 is kept) are
byte-identical. This is one observed case, not a validated rule.

Not changed, and needing owner decisions: the one-attempt retry setting (0050 had a feasible quote at 120.9 s after
the one miss), the 170 s deadline (feasible at 180.1 s), slippage 0 ticks on the cross (the 0050 miss was a
3-tick move in 2.6 s). These are parameter or limit choices, not code defects.

### Did accumulation, sizing, replenishment and reversal operate? (STEP fields)

| behavior | evidence | verdict |
|---|---|---|
| Whole-position accumulation (S04/S09) | `accumulation_eval.why`: ACCUMULATE_EXTEND 38, DACC_NO_CANDIDATE 121, DACC_SIZE_ZERO 30, DACC_ROOM_EXHAUSTED 13; `accumulation_arm` ACCUMULATION/ALL on in all steps; placement owner WINWIN | **operated** (0030: 9 add fills; 0040, 0045, 0055 adds) |
| Heavy-side / payoff sizing | `sizing.payoff_sizing` TRAJECTORY_ADD 93, WIN_WIN 18, HOLD:negative_edge 72 steps; adds of 0.06 / 0.25 / 0.31 (0.31 = gap-fill to 0.81/0.81 in 0045) | **operated** |
| Dynamic sizing (`L5_BTC5M_DYNAMIC_SIZING`) | `dynamic_sizing` **null in all 260 steps**; whole-position cheap-ladder sizing (`winwin_dyn.cheap_ladder.wholepos_sizing`) present in 25 steps, all refusing (CONDITIONAL_EXPOSURE_DOES_NOT_FIT / NO_MAKER_COMPLETION_WITHIN_CEILING) | **did not operate** (switch off or not emitting in the live config) |
| Complementary acquisition (S05) | 0030 alternating 0.06 complements (0.20/0.81, 0.32/0.69, 0.15/…); 0045 DOWN 0.31 @0.85 after UP 0.25 @0.08; 0055 UP 0.25 @0.88 after DOWN 0.25 @0.12 | **operated** |
| Replenishment (S06) | new orders placed after fills in 0030 (15 placed / 11 fills), 0045, 0055; `adaptive_completion` REPRICE/CANCEL_TO_REPRICE steps 108; PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR refusals 4 (0030) | **operated** |
| Repeated reversals (S07) | heavy side flipped once in 0040, 0045, 0055 and was rebalanced without a new opening; **no STEP field records reversals or a reversal count** | **partly verified** (only from fills) |
| Surplus-funded expansion (S08) | no surplus field in any STEP; `ff_taker` 0 | **not observable** (appears off) |
| 0040 inventory exposure | final UP 0.5 / DOWN 0.75: a 0.25 DOWN add at 0.07 stayed unpaired; it lost 0.0175 when UP settled | asymmetric inventory, within limits |

## 5. Tests (task 4; R06)

Targeted: `tests/test_l5_btc5m_ww3_fixes.py`, 17 passed.

- lock-in parsing (fail closed) and every refusal reason;
- production planner `TO.plan_light_partial` reproduces the live 0050 plans (0.0866 refused, −0.0165 ok at
  limit 0.31, −0.0061 ok, 0.0662 ok after retries ran out); the live trigger waits on the same book;
  lock-in opens; the r9 hook refuses PAIR_ABOVE_CEILING;
- 0035/0040/0055 waits stay closed at 0.00; a refused plan, or an exhausted cumulative allowance (pending
  exposure: earlier attempt charged at its limit), is never opened at any threshold;
- read retry through the executor: OFF unchanged (UNCERTAIN on one failure); ON recovers after 2 failures
  with no halt, the fill booked exactly once, no re-submit; retries exhausted still UNCERTAIN with the same
  reason and the halt lifts only on a clean read; an incoherent row is never retried; status tag;
- production runner + executor SIM (synthetic 00:50Z-shaped book): flag off/invalid identical; ON crosses on
  the break-even step after the exact-id withdrawal, limits unchanged; **the taker never fills**: one
  crossing, remainder cancelled at the venue, no second taker, inventory one-legged and bounded; 2026-12-12
  incidents byte-identical (R05).

Full regression on `9cd097834`: section 7.

## 6. Proposed next bounded live package (for owner approval; nothing here is approved)

- Release: the final commit of this branch (section 8), replacing lane `de1997b12`. Shared account service
  `c1b19c264` unchanged.
- Flags ON: `L5_BTC5M_ORDER_READ_RETRY=ON`; `L5_BTC5M_FB_LOCKIN_TRIGGER=0.00`.
- Flags unchanged/off: `ff_taker` 0; first-fill taker fallback extension, competitive opening and the
  negative accumulation variant stay off; dynamic sizing as today.
- Separate taker approval term needed: the lock-in trigger lets the **existing** opening taker fallback
  (same 0.08/ct loss, 0.04 cumulative, 1.15 ceiling, one attempt, 170 s deadline) fire earlier, at a
  break-even-or-better all-in price. It sends no other kind of taker order.
- All other limits unchanged: $104 cumulative ceiling, $0.70 campaign loss cap, $0.80 window, sizes,
  reservation, watchdog, durable authorization.
- Measure: lock-in activations and fills; post-ack read retries (`read_retries` with HTTP status) and halts;
  time-to-complete one-legged openings; settled P&L per window.
- Owner choices not included: a second fallback attempt, deadline, cross slippage ticks.

## 7. Full regression

`python -m pytest -q -n 4 tests -p no:cacheprovider -rfE --timeout=300` on `9cd097834` (one sequential run):
**30148 passed, 31 failed, 14 errors, 47 skipped, 2 xfailed** (799 s). The 45 FAILED/ERROR names are
**identical** to the frozen baseline list (`l5_durable/base_names.txt`, 45 names): no new failure or error,
none fixed. The new module's 17 tests pass inside that run.

## 8. Commits

- `9cd097834` code + tests + reconstruction script (the tested commit).
- the commit adding this report (documentation only; no code change after the regression run).
