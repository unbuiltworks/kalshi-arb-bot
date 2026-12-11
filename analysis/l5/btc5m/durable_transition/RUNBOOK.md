# BTC5m durable campaign transition: runbook

Status: implemented, **default OFF**, not deployed. Code: `src/l5_btc5m_transition.py`,
hooks in `src/l5_btc5m_runner.py` (`campaign_transition`), watchdog schedule in
`src/l5_watchdog.py`. Tests: `tests/test_l5_btc5m_transition.py`.

## What it does

Today a transition from campaign X to campaign Y needs a session to set
variables, verify ARM/preflight and move the watchdog expiry within a gap of
about 4 minutes. This mechanism removes only that timing dependency. Y is
staged ahead of time, with the owner's approval for an exact SHA. At X's
boundary, the running lane decides once whether to adopt Y:

1. X's envelope expires while the lane is still ARMED for X's own documents.
   Alternatively, on the `CAMPAIGN_ENDED` path, the lane has just written
   MONITOR.
2. The lane checks that X ended cleanly:
   - no latch;
   - no ledger halt;
   - zero own open orders;
   - transport disarmed;
   - watchdog halt readable and clear;
   - lifecycle unwind clean, if the lifecycle is on.
3. The lane validates the staged entry as a fresh boot would:
   - the approval names the running `RAILWAY_GIT_COMMIT_SHA`, this
     `L5_DEPLOYMENT_ID`, X's approval nonce as predecessor and the package
     digest;
   - the approval is unexpired and carries the fixed acknowledgement;
   - the package contains only managed keys;
   - `package_failures` reports no hard-expiry inconsistency;
   - the envelope parses for this deployment;
   - the approval gate accepts the document;
   - the windows are enumerated and the first is at least 60 s ahead;
   - the package and approval nonce were never adopted before.
4. On success the lane writes MONITOR, appends an `ACCEPTED` record, replaces
   the managed campaign variables in its own environment and calls `os.execv`
   on itself.
5. The new process boots Y through the unchanged path: the ceremony
   (`enter_armed`, including CAMPAIGN_ALREADY_STARTED and the hard expiry),
   then per-window preflight and `authorize_arming`, reconciliation and
   reservation.

Any refusal appends a `REFUSED` record with its reason and leaves the existing
behaviour unchanged (resident-disarmed or exit). Nothing in this module writes
ARMED or changes a limit.

## Variables

Lane service:

| Variable | Value |
|---|---|
| `L5_BTC5M_TRANSITION` | `ON` enables. Anything else, or unset, disables the feature completely. |
| `L5_BTC5M_NEXT_CAMPAIGNS` | A JSON list (at most 4 entries) of `{"package": {...}, "approval": {...}}`. |
| `RAILWAY_GIT_COMMIT_SHA` | Set by Railway and read only. If it is missing, every transition is refused. |

`package` maps variable names to string values. Only the managed keys in
`TR.MANAGED_KEYS` are allowed; this is the set the arming package prints, plus
`L5_CAMPAIGN_APPROVAL`, `L5_BTC5M_CAMPAIGN` and `L5_BTC5M_ACCUMULATION`. The
package must contain:

- `L5_PERSISTENT_ENVELOPE`;
- `L5_CAMPAIGN_APPROVAL` and `L5_CAMPAIGN_APPROVAL_BTC5M`, with identical values;
- `L5_BTC5M_NOT_AFTER`;
- `L5_BTC5M_HARD_EXPIRY_UTC`.

On adoption, every managed key that Y does not set is removed. Credentials,
`PMUS_Q1_ARM`, URLs, ports and state paths are never touched.

`approval` must contain exactly these fields:
`approved` (true), `action` (`ADOPT_NEXT_CAMPAIGN_AT_BOUNDARY`), `release_sha`
(40 hex characters), `deployment`, `package_sha256` (`TR.package_sha256(package)`),
`after_campaign_nonce` (X's `L5_CAMPAIGN_APPROVAL` nonce), `nonce` (at least
8 characters), `issued_utc`, `expires_utc` (lifetime of 24 h or less), and
`acknowledgement` (the text of `TR.ACKNOWLEDGEMENT`).

Watchdog service:

| Variable | Value |
|---|---|
| `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` | Unchanged. It holds X's expiry. |
| `L5_WATCHDOG_BTC5M_NEXT_HARD_EXPIRY_SCHEDULE` | `[{"start_utc": <Y first window>, "hard_expiry_utc": <Y hard expiry>}, ...]` |

From `start_utc` onward, the entry's expiry replaces the current one. Between
X's expiry and Y's start, X's (already passed) expiry still applies. If the
schedule is set but unreadable, mis-ordered or overlapping, it is read as
already passed: every BTC5m order is cancelled. If it is unset, nothing changes.

## Staging (owner-approved, before X boots)

Environment variables reach the process only at boot. The queue must therefore
be set **together with X's own package, before X's deployment**. Changing it
later needs a redeploy, which kills a running X: X would then be refused
CAMPAIGN_ALREADY_STARTED. To chain X → Y → Z, put both the Y and Z entries in
the queue at X's deploy. Z names Y's approval nonce as its predecessor.

1. Generate Y's package offline:
   `python scripts/l5_btc5m_arming_package.py --t0 <Y_T0> --hard-expiry <Y_END> ...`.
   The script must report `validation.ok`. Pass `--deployment` with the same ID
   as X.
2. Build the entry with `src.l5_btc5m_transition.stage_entry(variables,
   release_sha=<exact SHA>, deployment=..., after_campaign_nonce=<X nonce>,
   nonce=..., issued_utc=..., expires_utc=...)`. This helper sets
   `L5_CAMPAIGN_APPROVAL` equal to `L5_CAMPAIGN_APPROVAL_BTC5M`.
3. The owner approves, in their own words, the exact SHA, the
   `package_sha256` and Y's windows and limits. This is the same approval a
   manual transition needs; the mechanism does not replace it.
4. Set `L5_BTC5M_TRANSITION=ON` and `L5_BTC5M_NEXT_CAMPAIGNS` on the lane, and
   the schedule on the watchdog, at the same time as X's package. The
   schedule's `hard_expiry_utc` must equal Y's `L5_BTC5M_HARD_EXPIRY_UTC` and
   its `start_utc` must equal Y's first `window_starts`.
5. Y's approval documents keep their own age limits (the approval gate's
   `MAX_CAMPAIGN_S`). A package issued too long before Y ends is refused at
   the boundary, exactly as a fresh boot would refuse it.

## Verifying after the boundary

- Lane log: one `L5_BTC5M_TRANSITION` line. It shows either
  `decision: ACCEPTED` with `package_sha256`, `first_window_utc` and
  `hard_expiry_utc`, or `decision: REFUSED` with a reason.
- After ACCEPTED, the re-executed process logs `L5_BTC5M_ARM` (ok) and
  `L5_BTC5M_EFFECTIVE_CONFIG` for Y. `L5_BTC5M_TRANSITION_ADOPTED` is set in
  its environment.
- Durable record: `<L5_PERSISTENT_STATE>.transitions.jsonl`, an append-only
  log that is fsynced on every write.
- The Railway variables still show X plus the queue. Before any later
  redeploy, replace X's variables with Y's. A redeploy into an expired X
  finds MONITOR and is refused `CAMPAIGN_NOT_ENDED_ARMED`. The package is
  also single-use (`PACKAGE_ALREADY_ADOPTED`).

## How it fails closed

- Every condition that cannot be read refuses: state, orders, the watchdog
  halt, the log, the SHA, any document or time.
- A refusal changes neither the environment nor the state. The lane follows
  its existing path and stays MONITOR or exits. It never trades X past
  expiry, and it never adopts anything on a later pass (at most one attempt
  per process).
- If `execv` fails after the environment was changed, the lane records
  `EXEC_FAILED` and exits. With the restart policy at NEVER, it does not
  relaunch.
- With the lifecycle on, the envelope-expiry trigger is refused, because that
  path runs no lifecycle unwind.
- A refused or missed adoption leaves Y untraded, never traded late.
  CAMPAIGN_ALREADY_STARTED still governs the re-executed boot.

## Not done

- Not deployed and not enabled anywhere. Enabling it needs the owner's
  approval for an exact SHA.
- There is no CLI wrapper for `stage_entry`. Use the function directly.
- The lane cannot read the watchdog's variables, so the operator must keep
  the lane package and the watchdog schedule equal (step 4 of Staging).
