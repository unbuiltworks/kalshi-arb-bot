# Why 1515z produced no recovery (deployed d42b1a577aa76121cfc588191d8996a5353b5cf6)

Sources: redacted lane log for cpc-btc-updown-5m-2026-12-17-1515z (not committed) and `git show d42b1a57:src/...`.
Line numbers are at d42b1a57. No order ids or balances here.

## Timeline (log, verified)
| utc | t_in_window | UP bid/ask | implied DOWN ask | fallback verdict | outcome |
|---|---|---|---|---|---|
| 15:16:39.5 | 97.7 | 0.46/0.47 | — | — | maker set placed (UP 5@0.43, DOWN 5@0.50) |
| 15:16:45.9 | 104.6 | 0.44/0.45 | 0.56 | WAIT_TRIGGER (cost_ok true) | WAITING_MAKER |
| 15:16:51.7 | 111.0 | 0.34/0.36 | 0.66 | NO_CROSS:LOSS_ABOVE_PER_CONTRACT (0.1147/ct) | WAITING_MAKER |
| 15:16:58.3 | 116.8 | 0.26/0.27 | 0.74 | NO_CROSS:LIGHT_ABOVE_CAP (cap px 0.72) | WAITING_MAKER |
| 15:17:04–15:17:22 | 123–141 | 0.25→0.08 | 0.75→0.92 | not evaluated | HANDED_OVER:PAST_DEADLINE |
| 15:17:27–15:18:15 | — | — | — | step not run | BLOCKED ACCOUNT_RISK:…:RESERVE_ALLOWLIST:ALERTS_PRESENT |
| 15:18:20 | 200.0 | book not read | — | — | HANDED_OVER:PAST_DEADLINE, BOOK_UNUSABLE |

## (1) Why the 15:16:45 evaluation with cost_ok true did not act — VERIFIED
- The lane runs the WinWin seed opening recovery: `ww_open_taker_cfg` (src/l5_btc5m_execution.py:2280-2322) sets
  `open_states=True, seed_open_recovery=True`, fb_wait_s/fb_move_ticks from env (log: 30 s / 20 ticks).
- Crossing requires `plan.ok AND trig` (execution.py:8838-8846: `WAIT_TRIGGER` = plan ok, trigger false →
  `WAITING_MAKER`). `MH.fallback_trigger` (src/l5_btc5m_maker_hybrid.py:834-851): by_move = light bid − our resting
  light price ≥ fb_move_ticks; by_wait = elapsed since heavy first fill ≥ fb_wait_s. At 15:16:45 elapsed −0.02 s,
  moved 0 → both false.
- The "rapid recovery" override that evaluates at once on the opening fill is explicitly skipped when
  `seed_open_recovery` is set (execution.py:8726-8732), so this lane had no immediate-recovery path.
- Partial recovery WAS evaluated: size_scaled and `TO.partial_recovery_on()` → `TO.plan_light_partial`
  (execution.py:8807-8830; src/l5_btc5m_taker_open.py:394-465). Inputs: light DOWN, gap 5, heavy_avg 0.43,
  room 3, spent 0, working light 0, cap px 0.72 (1.15 − 0.43), ask/limit 0.56, fee 0.14 (VENUE rounding),
  loss/ct 0.018 ≤ 0.08, cumulative 0.09 ≤ 0.40, pair_all_in 1.018 ≤ 1.15, risk_ok passed → ok, qty 5.
- Deadline makes the wait trigger unreachable: `_dl = min(_t0 + fallback_deadline_s, ladder_until_s)` with `_t0`
  the min `mh_placed_t` of opening rows, else 0 (execution.py:8660-8671). The log's `deadline_s` is "120", i.e.
  `_t0 = 0` (a placement stamp of 97.7 would have given 217.7): the seed opening rows carry no `mh_placed_t`
  (stamped only in the MH tagging path, execution.py:~9405-9435 — inferred from the value, not traced row by row).
  Fill at t = 104.6 + fb_wait 30 = 134.6 > 120, so **by_wait could never fire**; by_move needed DOWN bid ≥ 0.75 and
  reached 18 ticks at t = 116.8, the last step before the 120 s deadline.
- Net: recovery was priced as eligible once, and the trigger gate (designed for "wait for maker first") plus a
  deadline that, for this opening time, expired before the wait did, kept it from acting.

## (2) Why no recovery decision line — VERIFIED
No `CROSS` verdict ever occurred: WAITING_MAKER (trigger), then NO_CROSS (cost), then HANDED_OVER:PAST_DEADLINE
(execution.py:8671) where no plan is computed. The three `L5_BTC5M_MH_FALLBACK` lines are the evaluations; nothing
else is a decision. After hand-over, adaptive completion refused every candidate (COMPLETION_LOSS_BUDGET, budget
0.05) and the accumulation engine found no candidate (DACC_NO_CANDIDATE).

## (3) RESERVE_ALLOWLIST:ALERTS_PRESENT
- VERIFIED meaning: the account-risk publisher's snapshot was RESERVED (not RECONCILED) and its
  `reconciliation.alerts` list was non-empty (src/l5_arm_reserve_allowlist.py:666-674). A lone
  `POSITIONS_LAGGING:n` alert may be tolerated only with `L5_ALLOWLIST_POSITIONS_LAGGING_TRANSIENT=1` and own-market
  coverage (allowlist.py:419-470); the BLOCKED payload has no `positions_lagging` key, so that path returned None
  (flag off, or the alert was not a lone lag alert).
- NOT DETERMINABLE from the log: which alert. The BLOCKED risk payload carries only `reserve_allowlist
  {ok false, reason}`; the alert strings are not logged. Daily/portfolio room (2.5193), lifetime, campaign
  reconciliation and venue-authoritative checks were all ok.
- INFERRED (not verified): caused by our own 1515z state. The block starts 42 s after our UP 5 fill, the own-pending
  ledger at 15:17:27 shows 1515z filled 5 + one open DOWN 5 @0.50 (worst case 4.65), and the block clears at 15:18:20
  with 1515z classed OWN_PENDING_SETTLEMENT (2.15) once the order was gone — consistent with a publisher
  position/journal alert on our own fresh fill. Confirming needs the publisher snapshot's alert list for 15:17:27.
- VERIFIED by design: `gates()` failing turns the whole step into `L5_BTC5M_BLOCKED` with `end_of_window`
  (src/l5_btc5m_runner.py:6845-6851, 7180-7203); the pre-trade re-check refuses new exposure (runner.py:3074-3100).
  The resting DOWN was cancelled at 15:17:33 by that path. Recovery is new exposure, so it is blocked fail-closed.
  It did not matter here: the fallback had already handed over at t = 123 (15:17:04).

## (4) Economic eligibility under partial recovery ($0.08/ct, $0.40 cumulative, cap px 0.72) — VERIFIED from log
| utc | DOWN ask | result |
|---|---|---|
| 15:16:45 | 0.56 | **eligible**, q = 5, 0.018/ct, charge 0.09 |
| 15:16:51 | 0.66 | fails at every q: 0.43 + 0.66 − 1 = 0.09 > 0.08 before fee |
| 15:16:58 | 0.74 | above cap 0.72 |
| 15:17:04–15:17:22 | 0.75–0.92 | above cap (computed from UP bid; not evaluated live) |

Modelled counterfactual (not realized): crossing at 15:16:45 for 5 @0.56 + 0.14 fee → window ≈ −0.09 instead of
−2.15 (DOWN won). The queue's "recovery ineligible as pair cost far above 1" is true from 15:16:51 on but not at the
first evaluation.

## Implication for the corrections (no change made here)
For seed-opening recovery, the wait/move trigger plus a window-time deadline of 120 s means a fill after t ≈ 90 s can
only be recovered by move, and the only cheap moment was the first step. Any change (e.g. evaluating at once on
the fill, or deadline from placement) is a behavior change needing tests and owner approval.
