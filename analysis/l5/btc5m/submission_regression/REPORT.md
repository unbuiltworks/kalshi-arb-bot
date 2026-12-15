# BTC5m submission regression: attribution and bisect (OFFLINE)

Branch `dev/l5-btc5m-submission-regression`, from `2c69f765`. Offline only: no venue calls, no deploys.
Status: **INTERIM v1 (14:40Z)**. Later sections are added below as they are measured.

## 1. Headline causal finding

Between 14:00Z and 14:20Z on e652c6f5 (C99_1400 settings) no order was sent. Every opening that reached the
send path was withheld by the pre-send book check (`PRESEND_BOOK_STALE`, both-or-neither under
`OPEN_PAIR_PREVALIDATE`). The cause is **genuine market movement during a pre-existing internal delay of
about 2.5 s between the pricing decision and the pre-send read**. It is not stale decision data, it is not a
book inconsistency, and it is **not a code regression in latency**: the same delay existed on 455e6e7f this
morning, when windows were quiet and orders were sent.

Evidence:

1. **The decision book was fresh.** `depth_at_decision.stream_age_s` was 0.012 to 0.075 s, and
   `source=authenticated_ws` for the decision, the pre-send read and the post-step depth (runner
   `verified_auth_quote(self.book_depth())` at both sites; runner ~6756 and ~6830). The `book_updates`
   counter rises monotonically: 34, then 61 (1400z), 34 then 62 (1405z), 32 then 58 (1415z).
2. **The book really moved, and stayed moved.** The fresh values at pre-send agree with the post-step depth
   and with the trend of the next step. At 1405z the UP bid went 0.45 → 0.57 at pre-send, 0.57/0.58 at step
   end and 0.63/0.64 at the next step (t=12 s). At 1415z it went 0.53 → 0.61, then 0.63/0.64. At 1400z it
   went 0.46/0.47 → ask 0.44 → 0.43/0.44 and then oscillated (0.50, 0.45, 0.31 by t=25 s).
3. **No side swap and no double conversion.** In each refused set the DOWN `own_ask_now` equals 1 minus the
   UP `own_bid_now` (0.43 = 1 − 0.57; 0.39 = 1 − 0.61), and the DOWN `own_bid_now` equals 1 minus the UP ask
   (0.56 = 1 − 0.44). The maker-hybrid opening mids (UP 0.465 / DOWN 0.535) agree with the decision book.
   The market slug in the STEP and SUBMIT_EVIDENCE lines is the current window's. At t≈4 s the decision
   book is not the previous window's: the previous window had ended near 0.08 / 0.15, while the decision
   book was near 0.5.
4. **The delay is inside the send path.** STEP `utc − decision_utc` is 2.73 to 2.76 s at window start for
   every opening attempt, 1.30 to 1.65 s for mid-window opening attempts, and a median of 0.24 s for steps
   with nothing to send. Direct timing for 1415z: decision 14:15:04.279; the UP pre-send refusal
   (SUBMIT_EVIDENCE GUARD_REFUSED) at 14:15:06.784 (**+2.51 s**); the DOWN refusal at 14:15:06.862
   (+2.58 s).
5. **The same delay existed before (455e6e7f, 0215z this morning; exact decision→POST from
   SUBMIT_EVIDENCE `t_send_local`).** Window-start pair at t=4.04 s: both legs POSTed **2.50 s** after the
   decision and ACCEPTED, because the book was quiet (0.49/0.50 at decision, 0.48/0.50 after). Mid-window:
   the first leg 0.41 to 0.76 s, the second leg 1.82 to 2.32 s.
6. **What costs the time: signed account reads in `_place`, ahead of the pre-send check.** Each opening leg's
   `_place` calls `account_exposure()`, which makes two signed GETs (open_orders and positions), and in
   REPORTED foreign mode also `_buying_power()`, a third GET (`account()`). Only then is the leg deferred.
   Under `OPEN_PAIR_PREVALIDATE` both legs are fully pre-checked before either pre-send read, so about 6
   signed GETs go through the shared read limiter (PMUS_RPS 1.5/s, burst 4) between the decision and the
   first pre-send read. The window-boundary reads (fees, reconcile, settle) have already drained the bucket.
   This is the mechanism the existing `L5_BTC5M_STEP_ACCOUNT_SNAPSHOT` (deaa0712, default OFF, **never set
   in any campaign**) was written for. Sections 4 and 5 give the measured simulation.

## 2. Attribution per lost submission (today)

Table: `ATTRIBUTION_TABLE.md`. Summary:

| window | t (s) | intended set (UP / DOWN) | first refusing gate | detail (fresh book at pre-send) | would a re-price on the fresh book pass the open band? |
|---|---|---|---|---|---|
| 1400z | 4.2 | 0.44 / 0.51 | PRESEND (pair both-or-neither) | UP WOULD_CROSS (UP ask 0.47→0.44); DOWN TOUCH_MOVED +3 | yes (UP mid ≈0.435) |
| 1400z | 12.2 | 0.44 / 0.51 | PRESEND | UP TOUCH_MOVED +4 (0.46→0.50); DOWN WOULD_CROSS | yes (≈0.505) |
| 1400z | 18.7 | 0.48 / 0.47 | PRESEND | UP TOUCH_MOVED −2 (0.50→0.48, beyond tol 1 down, would join bid); DOWN SIBLING_STALE | yes (≈0.46) |
| 1400z | 25–58 | – | OUTSIDE_OPEN_BAND (UP 0.17–0.31) | – | – |
| 1400z | ≥64 | – | OPEN_PAST_OPEN_BY (60 s) | – | – |
| 1405z | 4.2 | 0.44 / 0.52 | PRESEND | UP TOUCH_MOVED +12 (0.45→0.57); DOWN WOULD_CROSS | yes, marginally (≈0.575) |
| 1405z | 12–34 | – | OUTSIDE_OPEN_BAND (UP 0.60–0.69) | – | – |
| 1405z | 40.0 | 0.58 / 0.38 | PRESEND | UP TOUCH_MOVED +5 (0.59→0.64); DOWN WOULD_CROSS | **no** (≈0.66 > 0.60) |
| 1405z | 47–58 | – | OUTSIDE_OPEN_BAND | – | – |
| 1410z | 4–59 | – | OUTSIDE_OPEN_BAND (UP 0.05–0.23) | – | – |
| 1415z | 4.1 | 0.52 / 0.44 | PRESEND | UP TOUCH_MOVED +8 (0.53→0.61); DOWN WOULD_CROSS | **no** (≈0.62–0.635 > 0.60) |

The other candidate causes were each checked against these steps:

- **Pair cap / 0.96 economics / `PAIR_ABOVE_CEILING_ALL_IN` (2e1456c6):** never reached today. The maker-hybrid
  fallback outcome is `NO_OPENING` or `FLAT` with `attempts=0, sent=0` in every step from 14:00 to 14:15Z,
  because no maker leg reached the venue. The owner's reading is confirmed.
- **Sizing, data age, account/inventory, reservation/claim:** no refusal of these kinds in any step. The
  claim and reservation were taken and then released by the pre-send abort.
- **Scheduling/retry:** the next attempt comes one step later (about 5.4 s on the plain loop; F2 recompute
  was OFF in C99_1400). By then the book was usually outside the band, or the window was past open_by.
- **Stale tolerance (`PRESEND_TOUCH_TOL_TICKS=1,2`):** only 1400z t=18.7 is within reach of the tolerance
  (2 ticks down). Every other move is 3 to 12 ticks, or a cross, which the tolerance never forgives.

## 3. Code and config bisect

The release chain is linear: 9cc8cdf2 → 0ef7bd3d → ef2727ad → 455e6e7f → 2e1456c6 → 0c14ada3 → e652c6f5 →
2c69f765.

Behaviour on a fast window-open book path is decided by configuration keys that came in with these releases:

| first campaign | code | key | effect on today's paths |
|---|---|---|---|
| go23 (12-14 19:00Z) | 0ef7bd3d (introduced adc4ef69) | `L5_BTC5M_PRESEND_BOOK_REFRESH=ON` | **First behavioural divergence.** Under 9cc8cdf2 settings (key absent) the legs would have been POSTed on the 2.5 s-old decision price. Each set would have had one leg crossing (a post-only reject at the venue, or a WOULD_CROSS) and one leg resting 3 to 12 ticks under the moved touch. These are *not* safe admissible orders. The refresh is a safety guard, not a bug. |
| go23 | 0ef7bd3d (2f76f2db) | `OPEN_PAIR_OR_SKIP=ON` | One failed leg withholds both (intended: no lone leg). |
| go24 (12-14 20:30Z) | be38d6e6 | `OPEN_PAIR_PREVALIDATE=ON`, `PRESEND_TOUCH_TOL_TICKS=1,2` | Both legs are now fully pre-checked (all signed account reads) **before** the first pre-send read. On a quiet book this is no slower than sequential sends, but it puts the whole ~2.5 s of account reads between the decision and the check. |
| P1 (12-15 02:10Z) | 455e6e7f | `MAKER_HYBRID=YES` (CYCLE), open band 0.40–0.60, open_by 60 s | Opening admission is now band- and time-limited. 1410z was entirely outside the band; 1405z spent 12–34 s outside it. |
| C96 (05:00Z) | 2e1456c6 | `MH_INIT_PAIR_PREVALIDATE=ON`, pair_ceiling 0.96 | Not reached today (no opening was ever sent). |

The latency itself is **not** a regression: 2.50 s decision→POST at window start on 455e6e7f, against 2.51 s
decision→pre-send today on e652c6f5. What changed between the morning and the afternoon is the market: book
speed at window open, 27 to 28 authenticated updates in 2.7 s, with 5 to 12 tick moves.

9cc8cdf2 cannot be run end-to-end on today's paths. Its opening engine (Win-Win seed, no maker hybrid) is a
different decision procedure, and there is no tick-level book tape for 14:00 to 14:20Z (see Missing data).
The statement above about 9cc8cdf2 rests on its lack of a pre-send refresh. It is not a replay of its fills.

## Missing data

- There is no continuous authenticated book tape for 14:00 to 14:20Z, only two snapshots per step (decision and
  step end). Whether a re-price taken ≤0.3 s after the failed check would itself have passed cannot be
  proven offline. Only "the post-step book was inside or outside the band" can be stated.
- There is no per-call latency breakdown in the live logs (the `_LAT` measure flag was off). The
  decomposition of the 2.5 s into individual reads comes from the code path plus a simulation, not from
  a live trace.
- There are no STEP logs from the 9cc8cdf2 / 0ef7bd3d campaigns in regress_in/ that would give
  decision→POST timing at their window opens.
