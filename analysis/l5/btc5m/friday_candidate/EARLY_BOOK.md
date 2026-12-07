# Early-window book readiness: measured timing and cause

Read-only: Railway logs of `l5-btc5m-live` and `pmus-ws-evidence-recorder`, and
the code at this branch. Times are as logged, not assumed. Nothing was changed on
any service.

## 1. Measurements

### Friday campaign (deployment e38cf464, 2026-12-04 15:05-17:00Z)

`L5_BTC5M_START` lines, 24 of 24 windows: preflight PASSED on the **first**
attempt, no `book_readable` failure. `t_in_window_s` of that attempt (stamped
when the attempt finished):

| Window | s | Window | s | Window | s | Window | s |
|---|---|---|---|---|---|---|---|
| 1505z | 3.33 | 1535z | 10.83 | 1605z | 15.47 | 1635z | 5.54 |
| 1510z | 20.84 | 1540z | 10.88 | 1610z | 16.10 | 1640z | 15.42 |
| 1515z | 37.58 | 1545z | 27.96 | 1615z | 7.42 | 1645z | 4.28 |
| 1520z | 8.16 | 1550z | 5.56 | 1620z | 9.53 | 1650z | 19.53 |
| 1525z | 29.45 | 1555z | 5.54 | 1625z | 6.65 | 1655z | 11.92 |
| 1530z | 20.11 | 1600z | 23.94 | 1630z | 14.00 | 1700z | 17.53 |

Median 11.4 s, maximum 37.6 s. Because each was a single attempt, the delay is
when that one attempt completed, not retries of a failing gate. The logs do not
say whether the attempt started late (the session for the previous window still
finishing) or ran long; that split is **not measured**.

### After Friday (2026-12-04 17:06Z to 2026-12-07 14:00Z)

13 START lines contain a `book_readable` failure, all on 2026-12-06, all on
deployments of the `dev/l5-btc5m-authbook-readiness` builds (not the current
production commit):

| Window | Failed attempts at (s) | Outcome |
|---|---|---|
| 1735z | 175.66 (single attempt) | FAILED |
| 1755z | 3.41, 9.56, 18.70 | PASSED at 33.92 |
| 1800z | 4 failures | PASSED at 58.07 |
| 1815z | 4 failures | PASSED at 58.03 |
| 1825z | 3.45, 9.60, 18.75, 33.89, 61.04, 88.18 | FAILED |
| 1830z | 4 failures | PASSED at 58.04 |
| 1835z | 6 failures | FAILED |
| 2205z | 3.20 | PASSED at 6.39 |
| 2210z | 6 failures | FAILED |
| 2215z | 3.40 | PASSED at 6.56 |
| 2220z | 6 failures | FAILED |
| 2230z | 6 failures | FAILED |
| 2235z | 3.39, 9.52, 18.67, 33.82 | PASSED at 58.00 |

A pass is only observed at an attempt time, so the book became readable somewhere
in the preceding gap (up to 24 s wide).

The current production deployment (e7399eb8, commit 09db3e8f4, created
2026-12-07 02:24Z) has logged **no** START line: it has not been armed, so there
is no measurement of this gate at the candidate's base commit.

### Recorder cross-check (2026-12-07 13:44-14:16Z, `PMUS_LADDER_ROWS`)

First authenticated two-sided `OK` book the recorder holds for each BTC5m market,
seconds after the window opened:

| Window | First OK book (s) | Bid / ask |
|---|---|---|
| 1345z | 3.71 | 0.51 / 0.53 |
| 1350z | 2.74 | 0.47 / 0.48 |
| 1355z | 13.85 | 0.57 / 0.59 |
| 1400z | 12.34 | 0.52 / 0.55 |
| 1405z | 1.69 | 0.43 / 0.45 |
| 1410z | 13.09 | 0.72 / 0.73 |
| 1415z | 4.01 | 0.48 / 0.49 |

7 of 7 windows: two-sided within 14 s; no row before the open. The recorder keeps
at most 40 rows per market per emit and has its own subscription cadence, so
these are upper bounds on when the venue's socket first served the book. One
sample of seven consecutive windows on one day; the 2026-12-06 failing windows
were not cross-checked against the recorder.

## 2. Code path

- Slug discovery is wall-clock arithmetic, not a venue call
  (`wanted_5m_slugs`, `src/l5_btc5m_runner.py`; `wanted_slugs`,
  `src/l5_pmus_auth_book.py:112`).
- Pre-subscription already exists: the next window is subscribed
  `LEAD_S = 120` s before it opens (`l5_pmus_auth_book.py:45`) and resubscribed
  every `RESUB_EVERY_S = 3` s until a book arrives (`:59`).
- The gate: `PmusTransport.preflight` step 8 (`src/l5_pmus_transport.py:1253-1305`)
  reads the REST book up to `BOOK_READ_ATTEMPTS = 3` times (`:574`) with a 1 s x
  attempt backoff (about 3 s in all). If all three raise, it asks
  `_ws_book_substitute` (`:1391`) whether the authenticated socket holds a
  two-sided book for this market that was subscribed before the open, is no older
  than `WS_BOOK_FALLBACK_MAX_AGE_S = 30` s (`:591`) and reads OPEN. If not,
  `book_readable` fails.
- The retry: `Session.start` (`src/l5_btc5m_runner.py`, `PREFLIGHT_BACKOFF_S =
  (3, 6, 12, 24)`, `PREFLIGHT_UNTIL_S = 90`). The observed attempt times
  3.4 / 9.5 / 18.7 / 33.8 / 61.0 / 88.2 s are exactly those waits plus about 3 s of
  REST retries inside each failed attempt.
- The stale-book gate at the decision point (`l5_preview_gate.require_fresh_book`)
  is separate and untouched.

## 3. Cause

- **Venue side:** the REST book route returns 404 early in a window. This is long
  documented in the code (`l5_pmus_transport.py:1257-1263`) and is why the socket
  substitute exists.
- **Our side, 2026-12-06:** the socket substitute did not stand in. Those
  deployments were the auth-book readiness development builds, whose own commit
  messages describe the socket delivering trade frames but no book frames. I could
  not retrieve the socket health lines for the failing windows, so the socket-side
  reason is **inferred from the commit history, not confirmed from logs**.
- **Our side, structural:** the outer backoff is coarse. After the fourth failure
  the waits are 24 s; a book that becomes readable at 34 s is not seen until
  58-61 s, and nothing is tried between 61 and 88 s.

On Friday's commit the existing path had a book early enough in 24 of 24 windows
(first attempt passed). On the candidate's base commit this has not been observed
live at all.

## 4. What was done

Not in the frozen candidate commit. A separate, later commit adds a default-off
flag `L5_BTC5M_PREFLIGHT_FAST_RETRY` (exact `YES`):

- waits 1, 1, 2, 2, 3, 3, ... s instead of 3, 6, 12, 24, same 90 s deadline, at
  most 34 attempts;
- fail closed: a PASSED preflight arms only if the authenticated socket holds a
  two-sided book for this market with positive size on both sides no older than
  3 s; otherwise the attempt counts as failed and the window is not entered;
- no pre-window order, no change to the stale-book gate, no change to
  pre-subscription (already 120 s ahead).

It does not make the venue serve a book sooner. Expected gain is the width of the
backoff gap (up to about 24 s) in windows where the first attempts fail; on
Friday, where every first attempt passed, it would have changed nothing.
More frequent preflights mean more authenticated read calls per window; the rate
limit impact is unmeasured.
