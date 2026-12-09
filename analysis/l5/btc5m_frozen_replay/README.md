# BTC5m frozen-controller replay (2026-12-09, OFFLINE): parity NOT reached

Pre-registration: `PREREGISTRATION.md`, commit 4d4e60cb, pushed before any TAPE-mode result. Driver:
`frozen_replay.py`. Harness: `run.py`, `attrib.py`. Aggregates: `result.json`. Inputs (not committed): exp40 rows
(e0f8d6b1), recorder tape B (87f9c37a), lane STEP logs for 34/36 windows, and venue BRTI 1 s history plus
priceToBeat/settlement from the public gateway. No order, deploy, arming, limit or variable change was made.
No Railway variable was listed or read.

## What the driver is
It is the release's own decision path, run on a virtual clock. It loads a `git archive 7c53618e src` tree
(decision code identical to c4565cbc). It runs `decide()` (core plus Win-Win), `effective_params`, the
open-offset arm, the behaviour-probe waiver and completion taker, the 30 s open-after-reject guard, the
auth post-only guard, `completion_taker_fault`, and the executor's place gates. p_up comes from
`probability_up`. Only the venue and the market inputs are simulated.

Configuration check (INPUT mode, the lane's own logged book and p_up): it reproduces the opening on
**34/34 logged windows** (side, price, step). The three unattested trajectory settings were fixed this way
before the parity run.

## Parity (pre-registered; primary = TAPE book, BRTI p_up, logged step schedule, 0.45 s to venue)
| mode | openings (side, price, ±1 step) | side only | P&L replay vs live (live −$0.0183) | windows within $0.002 |
|---|---|---|---|---|
| **TAPE (primary)** | **16/36 FAIL** | 34/36 | +$0.0559 (diff **+0.0742 FAIL**) | **30/36 FAIL** |
| TEMPLATE (fully offline schedule) | 13/36 | 29/36 | −$0.0233 (diff −0.0050) | 28/36 |
| P_LANE (tape book, lane p_up) | 16/36 | 32/36 | diff +0.0724 | 31/36 |
| BOOK_LANE (lane book, BRTI p_up) | 32/36 | 36/36 | diff −0.0510 | 32/36 |
| INPUT (lane book and p_up; calibration) | 34/36 | 36/36 | diff −0.0507 | 32/36 |

Post-hoc sensitivity (not used for the verdict):
- Book read at step start instead of +0.398 s: 20/36 openings, diff +0.079.
- Venue latency 0.38 s and 0.57 s: diff +0.039 and +0.098.
- BOOK_LANE at 0.38 s and 0.57 s: 32/36 openings, diff −0.064 and −0.022.

The TEMPLATE total of −0.005 is a coincidence: only 13/36 of its openings match.

## Mismatch causes
- **Book read: 16 of the 20 failed openings.** Replacing the recorder ladder with the lane's logged
  authenticated-WS book fixes them (16 -> 32/36).
  - The lane's book equals the tape's top of book at only 54% of steps, at the best offset (step start).
  - At the 34 logged opening steps they agree in 13. The tape bid is off by 1 to 7 ticks in the rest.
  - Side is almost always right (34/36). The opening price is not, because the controller joins the bid
    and offsets 1 tick.
  - This is a recorder/feed gap: the ladder is receipt-timed, capped at 40 states per emission, and comes
    from a different connection than the lane's. The controller is not the problem.
- **FV input timing: 1 opening.** BRTI p_up with the poller bucket rule reproduces the lane exactly at
  1,034/1,693 steps, and within 0.01 at 1,424. A one-bucket difference flips one opening side. One more
  opening needs both the book and p_up.
- **Step schedule: 2 openings** (1630Z, 1635Z, which have no lane STEP log). The template schedule misses
  both. Fully offline, the template drops openings from 16 to 13.
- **Account-state reads:** none observed. The logged binding ceiling (0.36-0.40) is used, and swapping it
  never changed an opening.
- **Rejects and fills: P&L.** Even with the lane's exact inputs (INPUT), P&L is off by −$0.051. That comes from
  4 windows with one-leg swings of about $0.03.
  - Opening venue outcome, live -> replay: 17 FILLED->FILLED, 7 CANCELLED->CANCELLED, 4 REJECTED->REJECTED,
    **5 REJECTED->FILLED**, 1 FILLED->REJECTED.
  - The reject rule (ladder offer at create, or a buy-side crossing print within 0.5 s) catches 13/17 live
    rejects at order level. On the controller's own path it misses 5 opening rejects: the venue book that
    rejected them is not on the tape. One missed reject turns a −$0.024 live window into +$0.003, or the
    reverse.
- In the primary TAPE run, 6 windows fail P&L: 3 are input-driven (book, FV, schedule) and 3 are later
  fills or rejects.

## Decision (pre-registered): STOP, no strategy comparison
Controller-level parity is not reached on tape (openings 16/36, P&L +$0.074, 30/36 windows). The decision
code and configuration are faithful: given the lane's own inputs, they reproduce 34/34 logged openings. The
blocker is the replay inputs:
1. the book the lane priced on;
2. the venue's reject state.

The queue-aware maker, selective taker and same-side accumulation arms were not run, because each needs
replayed openings and fills at this resolution.

## Missing evidence (needed before the comparison can run)
1. **The lane's own pricing book in the tape.** Log the authenticated top of book at each step (it is
   already in STEP `depth_at_decision`), or record the recorder ladder from the same authenticated stream
   with venue timestamps and without the 40 cap. With it, BOOK_LANE already gives 32/36 openings.
2. **Venue-side reject evidence.** Venue book timestamps, or the venue's reject reason per order. 5/34
   opening rejects are invisible on the tape.
3. STEP logs for every window. 1630Z and 1635Z have none.
4. The trade-cap and ladder-cap corrections already proposed in 87f9c37a (500 / 80), still not deployed.
