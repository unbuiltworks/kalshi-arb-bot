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
   `L5_DEPLOYMENT_ID`, issued no more than 60 min ago and not in the future,
   span of at most 60 min (owner defaults, #251 2026-12-08), NOT_AFTER still in the future.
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

## Owner direction 2026-12-08 (#251 comment 7532138943) and what was done

**Defaults.** `MAX_DOC_AGE_S` is 60 min and `MAX_CAMPAIGN_S` is 60 min. No
trading limit was raised; a document can only set the four variables named
above.

**Key `owner-2026-11`: verified compatible, not registered.**
- Where it is defined: `tools/owner_setup.sh` (default `KEY_ID`) creates
  `~/.l5/mandate_ed25519.key` on the owner's machine. The key is a raw
  32-byte Ed25519 seed generated with `os.urandom`. Only the comment in
  `src/l5_mandate_signature.py` mentions it.
- Its public half is not in the repo: `MANDATE_PUBKEYS` is empty.
- Format: `tools/owner_sign_mandate.py` signs `MS.canonical_bytes(payload)`
  into `{payload, sig, key_id}` with `cryptography`'s Ed25519. That is
  exactly what `RA.verify` checks, so the format is compatible.
- Domain separation: resident documents carry `schema:
  l5.btc5m.resident_campaign.v1`, and the mandate verifier refuses any
  other schema, so one signature cannot be used as the other.
- Signing workflow: it is documented (`docs/OWNER_MANDATE_SIGNING.md`,
  `tools/owner_setup.sh`, `tools/owner_sign_mandate.py`). I added
  `tools/owner_sign_resident_campaign.py`, which uses the same key file,
  self-verifies with the executor's verifier, writes atomically, and never
  prints the key.
- **Not added** to `RESIDENT_PUBKEYS`. The public hex is not available in
  the repo, and I cannot verify that the owner holds the key. The owner
  registers it in a reviewed one-line commit, using the value the signing
  tool prints.

**Atomic delivery.** The executor reader tolerates partial files: bytes
that do not parse are reported (`FILE_INCOMPLETE_OR_UNPARSEABLE`), not
remembered, not spent, and re-read on the next poll. The owner writes a
temp file in the same directory, then renames it. Railway docs
(docs.railway.com/cli/ssh, "Copy files with scp and sftp";
volumes/reference "Caveats": "Volume files can be managed ... over sftp or
scp through a service the volume is attached to") support this. None of it
has been run against the service:

    scp resident_campaign.json <service-instance-id>@ssh.railway.com:<VOLUME_DIR>/resident_campaign.json.tmp
    ssh <service-instance-id>@ssh.railway.com mv <VOLUME_DIR>/resident_campaign.json.tmp <VOLUME_DIR>/resident_campaign.json

`mv` within one directory is a rename(2), so the reader sees either the old
file or the whole new one. Set `L5_BTC5M_RESIDENT_CAMPAIGN_FILE` to the
final path, on the same volume as `L5_PERSISTENT_STATE`.

**The watchdog halt durably invalidates an authorization.** The halt
check runs every window (persistent loop) and every pass
(`resident_after_campaign`), and runs before the re-arm hook. A halt:
- writes the durable HALTED latch;
- runs `ex.stop`, the exact-owned-ID unwind;
- exits the process.

After that:
- A restart finds HALTED, and resident arming refuses
  (`STATE_NOT_MONITOR:HALTED`).
- The armed document's nonce is already spent, so even after an owner
  latch reset it is a REPLAY.
- A crash while resident-ARMED restarts without the injected documents, and
  `demote_stale_armed` writes MONITOR, so nothing resumes.

Tests cover halt to latch and exact unwind, restart, replay and crash
demotion.

**Boot without a prior envelope.** `persistent_loop_wanted()`: with both
`L5_BTC5M_RESIDENT_ARMING=ON` and `L5_BTC5M_RESIDENT_WHEN_DISARMED=YES`, a
boot with no envelope enters the persistent loop. `persistent_gate`
refuses `ENVELOPE_ABSENT` (a benign, resident reason), the state is or
stays MONITOR, and the lane waits for a signed document. With either flag
off, behaviour is exactly as before.

**Locks and redeploys (latency risk for emergency stop).** Railway docs
say: "Adding, updating, or removing variables, results in a set of staged
changes that you must review and deploy, in order to apply them" (docs
"Using Variables"). `railway variable set --skip-deploys` and the API's
`skipDeploys: true` change the value without a deploy. A running process
reads its environment only at start, though, so a lock set that way takes
effect only at the next deploy.

So setting or clearing `L5_SUBMIT_PAUSE` / `L5_SHADOW_ONLY` takes effect
only through a redeploy. Today's observation was `set-variables
staged:false` leading to a redeploy that took up to ~11 min. **Re-locking
is therefore as slow as arming.** This design does not weaken the locks:
they still refuse resident arming and every downstream gate, and a document
cannot set them.

Fast stops that do not depend on a redeploy:
1. **The watchdog halt URL** (`L5_HALT_URL`). It is read every window and
   on every resident pass, and turns into the durable HALTED latch plus
   `ex.stop` (exact-owned-ID cancel).
2. **The watchdog's own exact-ID cancel** of resting orders it reads from
   this lane's registry.
3. **The time bound itself**: at most 60 min per document, with no
   extension.

The env locks remain the slower, redeploy-bound backstop. Open item: a
signed resident *stop* document on the same channel would be another fast
path, but it would only add to the watchdog, so I have not built it.

## Open questions for the owner (original list, still open where marked)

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
3. **Bounds.** Resolved: 60 min / 60 min.
4. **Watchdog-asserted revocation.** Should a revocation list (like
   `HttpRevocationStore`) also be checked? The halt latch already stops
   everything immediately.
5. **Startup requirement.** Resolved: see "Boot without a prior envelope". Original note: The resident loop only exists when the lane
   booted with an envelope configured (possibly expired). A lane that
   booted with no envelope runs the bounded path and is not covered.
