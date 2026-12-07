# Proposed live-validation envelope: BTC5m Friday candidate

**PROPOSAL ONLY. Nothing in this file has been set, armed, deployed or sent.**
Every action below needs the owner. No limit is raised relative to Friday; no
ceiling is increased.

## 1. Scope

- One bounded campaign: 2 hours, at most 24 consecutive 5-minute windows, one
  market at a time, one lane (`l5-btc5m-live`).
- Code: the frozen candidate SHA on `dev/l5-btc5m-friday-floor-candidate`, pinned
  exactly (no branch-tip deploy).
- Purpose: confirm that the candidate with both new flags OFF behaves as Friday did,
  then (separate campaign, separate approval) measure `L5_BTC5M_FLOOR_PROTECT=YES`.
  One change per campaign.
- Labels: results are "live probe -> filled -> settled -> realized" only after the
  settlement audit. No figure is realized before that.

## 2. Limits (existing values, none raised)

| Limit | Value | Source | Status |
|---|---|---|---|
| Clip per order | $0.05 | Friday configuration (`replay.py: FRIDAY_ENV`, from the Friday reference) | from prior report; confirm on boot line |
| Max per side per market | $0.30 | same | from prior report |
| Max unmatched (one-sided) | $0.10 | same | from prior report |
| Max window loss | $0.20 | same | from prior report |
| Per-order taker cap | $0.10 | `L5_BTC5M_TAKER_COMPLETION_MAX_USD`; code default 0, hard ceiling 1.00 (`execution.py:1877`) | code verified; Friday value from prior report |
| Completion pair cost | 0.90 | `COMPLETION_PAIR_COST_MAX`, `execution.py:361` | code verified |
| Max completed pair cost | 0.96 | Friday configuration | from prior report |
| Account max exposure | $10.00 | `L5_ACCOUNT_MAX_EXPOSURE_USD` Friday value | from prior report |
| Campaign max loss | $0.60 | Friday campaign document | **from prior reports only; not re-read from a boot log in this work** |
| Campaign loss code ceiling | $5.00, 36 h life | `CAMPAIGN_LOSS_MAX_USD`, `execution.py:903-905` | code verified |
| Daily account halt | $50 | lane log 2026-12-06T22:36:49Z (`daily_halt_usd`) | log, stale (see section 5) |
| Cumulative loss ceiling | $85 | same log line (`cumulative_loss_ceiling_usd`) | log, stale |
| Ceiling allowance code maximum | $0.60, 3 h life | `runner.py` `CEILING_ALLOWANCE_MAX_USD`, `CEILING_ALLOWANCE_MAX_LIFE_S` | code verified |

Worst case for the campaign is the campaign max loss ($0.60). Friday's realized
result over the same shape was +$0.0312 settled with a sum of losing windows of
-$0.2213.

## 3. Variables

Exactly the Friday set (listed in `CANDIDATE.md` section 2 and `replay.py:
FRIDAY_ENV`). Both new flags UNSET for the first campaign. Acceptance of the boot
line: `L5_BTC5M_OPTIN_STATE` must show `friday_identical: true`,
`taker_completion_max_usd: 0.10`, `floor_protect: false`,
`stranded_completion: false`, `shadow_only` false, `operator_halt_set` false, and
the pause state the owner intends.

## 4. Taker rule (explicit)

Takers are permitted only as completion of the lighter side, exactly as on Friday:
controller cross at average-basis all-in pair cost <= 0.90 with margin >= $0.01
per share; executor re-check on the dearest lot with all-in cost <= 0.99, fee
coefficient floor 0.11, notional <= $0.10 per order, known depth, book age <= 3 s.
No opening taker, no recovery taker, no late-favorite taker, no stranded-completion
taker (flag off). Orders are limit orders, good-till-cancel; makers are post-only.

### Freshness of the secured floor

The lane decides once per step: a fixed 5.0 s sleep (`STEP_S`,
`src/l5_btc5m_runner.py:60`), measured cadence p50 5.17 s, p99 9.88 s, and fills
reach the controller's inventory about 6-7 s after they happen (Friday
reference `LATENCY.md`, commit d19414a2). The candidate does not change this.
The secured floor is therefore only as fresh as the last step, and between two
steps every outstanding order can fill unseen.

Worst case between steps under the existing caps, flags off (Friday behaviour):
each outstanding order is at most one clip ($0.05 notional); the live order
bound is two per rung, one a side, plus any order whose cancel is unconfirmed;
so a lock created inside the interval can be lowered by roughly $0.05 per
outstanding order before the next step, always inside max side $0.30, max
unmatched $0.10 and window loss $0.20. Friday's eight reached-then-lost windows
combine this exposure with adds the $0.02 trajectory dip deliberately allowed;
the two were not separated here.

With `L5_BTC5M_FLOOR_PROTECT=YES` no order is admitted that could lower a lock
any fill combination could create, so the remaining between-step exposure is
orders already in flight when the guard first applies (at most their notional,
reported as `in_flight_risk`) and the limits listed in `CANDIDATE.md` 3a.

## 5. Blocker: the account cumulative loss ceiling, and the allowance proposal

Last lane computation found in the logs (2026-12-06T22:36:49Z, previous
deployment; **stale**, the current deployment e7399eb8 has not emitted a risk line
because it has not been armed):

    lifetime_realized = account ledger + btc5m basis + venue basis
                      = -79.4351 + (-3.04) + (-8.0656) = -90.5407
    cumulative ceiling = 85
    room = 85 - 90.5407 = -5.5407

The first term is derived (it is the logged total minus the two logged
additions); the total and the two additions are read directly from the log. With
negative room every window is refused with `ACCOUNT_CUMULATIVE_LOSS_CEILING`. The
lane cannot trade at all without either the owner resolving the ledger or a
campaign-scoped allowance.

Mechanism (`runner.py`, `ceiling_allowance`): `L5_BTC5M_CEILING_ALLOWANCE` is a
JSON document with `campaign_id`, `anchor_lifetime_usd`, `allowance_usd`,
`issued_utc`, `expires_utc`. It is honoured only when the `campaign_id` equals the
one in `L5_BTC5M_CAMPAIGN_LOSS_HALT`, `0 < allowance_usd <= 0.60`, the anchor is
not positive, `issued < expires` no more than 3 h apart, and
`issued <= now < expires`. Then the cumulative check becomes

    room = allowance_usd - (anchor_lifetime_usd - lifetime_realized_now)

It replaces only the cumulative check; the daily halt, the venue-equity controls
and every per-market limit still run. It cannot replenish: the anchor is frozen.

Why the last read was `NOT_YET_VALID`: both documents seen on 2026-12-06
(campaigns `c202612061815-6703e6` and `c202612062240-acd94b`, allowance 0.15) had
an `issued_utc` later than the moment the lane evaluated them (`now < issued`).
The second expired at 23:40Z without the lane logging a valid read.

Proposed document (values to be re-derived at issuance, not copied from here):

- `campaign_id`: the id of the new campaign loss document.
- `anchor_lifetime_usd`: the lane's `lifetime_realized_usd` at issuance. Last seen
  -90.5407; must be re-read fresh because any settlement since changes it.
- `allowance_usd`: 0.60, equal to the campaign max loss and to the code maximum.
  Arithmetic: room at issuance = 0.60 - (anchor - anchor) = 0.60; after a campaign
  loss of L the room is 0.60 - L; the campaign halt at 0.60 binds no later than
  the allowance.
- `issued_utc`: a time already in the past when the variable is set (this is what
  went wrong on 2026-12-06).
- `expires_utc`: issued + 2 h 30 min (inside the 3 h code limit, covers a 2 h
  campaign and its settlement lag).

This does not raise the $85 ceiling and leaves the historical figure untouched.
It does mean accepting up to $0.60 of further loss on an account already $5.54
past its ceiling; that is an owner decision.

## 6. Preflight checklist

1. Deployment pinned to the exact candidate SHA; boot line shows that SHA.
2. `L5_BTC5M_OPTIN_STATE`: `friday_identical: true`; both new flags false.
3. `L5_BTC5M_EFFECTIVE_CONFIG` matches the Friday values in section 2.
4. Account headroom: venue balance covers $10.00 account exposure; daily realized
   far from the $50 halt; fresh `lifetime_realized_usd` read and used as anchor.
5. `ceiling_allowance` on the boot line: `set: true, valid_now: true`.
6. Campaign loss document present, same `campaign_id`, max loss 0.60.
7. Watchdog and deadman running; operator halt variable known and tested.
8. Recorder `pmus-ws-evidence-recorder` connected and writing ladder rows.
9. No residual position or open order from earlier sessions (reconciled).
10. Money-moving session will not relaunch itself after completion or crash.

## 7. Abort conditions

- Campaign realized loss reaches $0.60, or any window loss exceeds $0.20.
- Any order outside the taker rule in section 4, or any taker above $0.10.
- A fill the lane did not record, or position/ledger disagreement at settlement.
- `book_readable` preflight failures in 3 consecutive windows, or a stale-book
  refusal pattern (see `EARLY_BOOK.md`).
- Post-only reject rate materially above Friday's (120 of 379 orders).
- Allowance reads anything but valid; any `*_UNREADABLE` or latch.
- Recorder disconnected for a full window.

## 8. Blockers and open items

1. Cumulative loss ceiling: lane is $5.5407 past $85 on the last (stale) read.
   Needs the owner's allowance document or ledger resolution. Primary blocker.
2. The lifetime figure includes an $8.0656 venue-basis addition and a $3.04 lane
   addition that the account ledger does not carry; the reconciliation behind them
   is unresolved and was not re-audited here.
3. Campaign max loss $0.60 and the per-market Friday limits are taken from prior
   reports and the Friday reference, not from a boot log read in this work.
4. The candidate has never run live. Flags-off parity is proven on a reconstructed
   replay of Friday (866 steps), not on live inputs.
5. Friday's own result (+$0.0312 over 24 windows) is inside noise; a second
   24-window campaign cannot establish expectancy either way.
6. Four never-paired first legs caused -$0.1627 on Friday; neither new flag
   addresses them.
