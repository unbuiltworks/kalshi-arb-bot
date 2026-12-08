# BTC5m resident arming (default OFF)

Branch `dev/l5-btc5m-resident-arming`, based on `c4565cbc`. Offline only:
nothing here is deployed, armed or approved.

## Problem

Arming a BTC5m campaign today means setting Railway variables, which
triggers a redeploy: `L5_PERSISTENT_ENVELOPE`, `L5_CAMPAIGN_APPROVAL` (which
lists the windows), `L5_BTC5M_NOT_AFTER` and `L5_BTC5M_CAMPAIGN_LOSS_HALT`,
plus clearing the locks. Railway has started those redeploys 10+ minutes
late, and windows were missed. The lane already stays up while disarmed
(`L5_BTC5M_RESIDENT_WHEN_DISARMED`, `persistent_gate`, stored state
MONITOR/ARMED). The gap is that re-arming needs the startup ceremony
(`PMODE.enter_armed`), and that only runs at boot, on env variables.

## Survey (what exists)

- `l5_persistent_mode.parse_envelope` checks the envelope and clamps it to
  the compiled ceilings. `enter_armed` is the one MONITOR->ARMED writer. It
  checks the campaign against the envelope (approved, series, exposure,
  daily loss), that the first window is still ahead, and that the campaign
  ends before the envelope. It never walks past a latch, and it is
  idempotent only for the same `arm_digest`.
- `l5_btc5m_runner` main loop: every 15 s, `persistent_gate`. On a benign
  refusal it stays resident and writes MONITOR. After NOT_AFTER, it writes
  MONITOR and calls `resident_after_campaign`, which never trades.
- `l5_mandate_signature`: an Ed25519 verifier (`_verify_ed25519`,
  `canonical_bytes`). The public key is compiled in and the private key is
  held offline by the owner. Its registry is empty, so it is inert.
- `l5_emergency_halt_marker`: HMAC over an env secret (`L5_EMERGENCY_HALT_SECRET`).
- Locks: `L5_SUBMIT_PAUSE` and `L5_SHADOW_ONLY` (re-read by
  `authorize_arming` and the executor), the watchdog halt URL
  (`shared_halt`), and the durable HALTED/STOPPED latches.

## Design

New module `src/l5_btc5m_resident_arming.py`. It is hooked in at exactly
two places in the runner:

1. In the persistent loop's resident/disarmed branch, just before its 15 s
   sleep. If arming succeeds, the loop `continue`s, and `persistent_gate`
   then re-reads everything.
2. In `resident_after_campaign`, after that pass has checked the latch and
   the watchdog. It returns `RESIDENT_REARMED`, and the caller goes back
   into the persistent loop instead of exiting.

Both hooks are inert unless `L5_BTC5M_RESIDENT_ARMING=ON`.

**Source.** The source is one file on the lane's volume, named by
`L5_BTC5M_RESIDENT_CAMPAIGN_FILE` (read up to 256 KiB). The owner's tooling
writes it, for example with `railway ssh` or a volume copy. Nothing is
pulled from the network, and no listener is added.

**Document.**
`{"key_id", "sig", "payload": {schema, nonce, deployment, issued_utc,
first_window_utc, not_after_utc, envelope, campaign_approval,
campaign_loss_halt}}`. `sig` is an Ed25519 signature over
`MS.canonical_bytes(payload)`. The verifier is the existing one in
`l5_mandate_signature`. The keys are in a new, separate registry,
`RESIDENT_PUBKEYS`, which is empty as shipped. A separate registry is used
because adding a key to `MANDATE_PUBKEYS` would also turn on the BTC15m
mandate gate.

**Checks, in order** (all fail closed):

1. Flag ON and the file is present.
2. Bytes unchanged since the last decision: if so, do nothing.
3. Locks: `L5_SUBMIT_PAUSE` set, or `L5_SHADOW_ONLY` != "0", refuses. In
   that case the nonce is NOT spent and the file is re-checked once the
   lock is lifted.
4. Signature against a known `key_id`.
5. Exact field set: an unknown field is refused, so a document cannot set
   any other variable.
6. Schema, nonce of at least 16 characters, `deployment` ==
   `L5_DEPLOYMENT_ID`, issued no more than 6 h ago and not in the future,
   span of at most 12 h, NOT_AFTER still in the future.
7. Stored state is exactly MONITOR (a latch or ARMED refuses).
8. Watchdog halt is readable and clear.
9. Spent ledger `resident_campaign_spent.jsonl`, next to the state file: the
   nonce and the `arm_digest` (envelope + approval) must both be unseen. An
   unreadable ledger refuses.
10. Spend first: the record is appended and fsync'd before arming.
11. The four whitelisted variables are placed into `os.environ`, and
    `PMODE.enter_armed` runs. If it refuses, the previous values are
    restored and the nonce stays spent.

**What stays unchanged.** Every downstream gate reads the same variables
as before: envelope ceilings, campaign <= envelope, the campaign loss halt
and its compiled `CAMPAIGN_LOSS_MAX_USD`, `authorize_arming` (pause,
shadow lock, mandate), account risk and venue-authoritative checks, equity
room, budgets, preflight, watchdog every window, lifecycle. Limits set at
process start (per-market, budgets, code ceilings) are not in the
whitelist, so a document cannot raise them.

**Expiry.** This uses the existing paths: NOT_AFTER moves the lane to
MONITOR (`CAMPAIGN_ENDED`), and an expired envelope moves it to MONITOR
(resident). There is no extension mechanism. The spent ledger refuses the
same nonce or digest again, and `enter_armed` refuses a campaign whose
first window has passed.

**Emergency.** The env locks are only changed by a redeploy, which
restarts the process, and a lock refuses here and downstream. The
watchdog/halt URL is read every window and turns into a durable HALTED
latch; this module never clears a latch.

## Open questions for the owner

1. **Authentication choice.** I implemented an Ed25519 signature with the
   private key held offline. This is the same model as the existing
   `l5_mandate_signature`, and anyone who can write the volume or Railway
   variables cannot forge it. The alternative is an HMAC with a secret
   already on Railway (for example a new `L5_RESIDENT_ARMING_SECRET`), but
   anyone holding a Railway token can read that secret, so it adds little
   over setting the variables directly. Which do you want, and will you
   commit a public key (one-line change to `RESIDENT_PUBKEYS`)? Can it be
   the same key as `owner-2026-11`?
2. **Delivery.** Is writing a file to the volume (`railway ssh`) fast and
   available for you, or do you prefer a pull from a URL you control (for
   example the watchdog store)? A pull is safe because of the signature,
   but it adds a network dependency.
3. **Bounds.** Are a 6 h maximum document age and a 12 h maximum campaign
   span right?
4. **Watchdog-asserted revocation.** Should a revocation list (like
   `HttpRevocationStore`) also be checked? The halt latch already stops
   everything immediately.
5. **Startup requirement.** The resident loop only exists when the lane
   booted with an envelope configured (possibly expired). A lane that
   booted with no envelope runs the bounded path and is not covered.
