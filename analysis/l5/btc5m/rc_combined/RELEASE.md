# BTC5m combined release candidate (`dev/l5-btc5m-rc-combined`)

Status: **offline release candidate. Nothing deployed, armed or set.**
Deployment, arming, any variable change and key registration each need the
owner's explicit approval in their own words for an exact SHA (#251).

## 1. Components and SHAs

| Component | Branch | SHA |
|---|---|---|
| Base: experiment logging | (base) | `7c53618e6aba7b560e24a861418cb5ebfb37294f` |
| Resident arming (code `2e818a1e` + `APPROVAL_PACKAGE.md`) | `origin/dev/l5-btc5m-resident-arming-7c53` | `571f12a5` |
| Runtime attestation (code `bf525c0d` + note `2a844a33`) | `origin/dev/l5-btc5m-runtime-attest` | `2a844a33` |
| RC additions (resident-file hash in attestation, empty-key test) | this branch | `f1a25f40` |

Both components are based on `7c53618e`; both merges were clean (`--no-ff`,
no conflicts). `git diff <component> HEAD` shows only the other component's
files plus the RC additions (`src/l5_runtime_attest.py`,
`tests/test_l5_runtime_attest.py`, `tests/test_l5_btc5m_resident_arming.py`,
this file). The deployable SHA is the branch head reported in #251; this
file is documentation only.

## 2. RC additions

- `src/l5_runtime_attest.py`: attests `L5_BTC5M_RESIDENT_ARMING` and
  `L5_BTC5M_RESIDENT_CAMPAIGN_FILE` (path, non-secret) by value, and adds
  `RESIDENT_CAMPAIGN_FILE_SHA256`: sha256 of the bytes of the file named by
  `L5_BTC5M_RESIDENT_CAMPAIGN_FILE` (first 256 KiB, the same bytes
  `ResidentArming.poll` reads, so it equals that module's `file_sha256`).
  `null` when the variable is unset or the file is absent/unreadable. The
  content is never printed. Tests:
  `test_resident_file_absent_reports_null`,
  `test_resident_file_hashed_not_printed`.
- `tests/test_l5_btc5m_resident_arming.py::test_rc_empty_registry_fails_closed_never_arms`:
  flag ON, locks lifted, file present, shipped empty `RESIDENT_PUBKEYS` ->
  report `armed: False`, reason `NO_TRUSTED_KEY`, `enter_armed` never
  called (lane stays MONITOR).
- Dockerfile (`deploy/l5_btc5m_live/Dockerfile`) already COPYs
  `src/l5_btc5m_resident_arming.py`, `src/l5_runtime_attest.py`,
  `src/l5_mandate_signature.py`, `src/l5_persistent_mode.py` and installs
  `cryptography>=42` (Ed25519 verifier). Image-completeness tests pass.

## 3. Behaviour with every new flag off (inert proof)

- `L5_BTC5M_RESIDENT_ARMING` unset/not `ON`: `RARM.enabled()` is False,
  `poll` returns None (no file read), `persistent_loop_wanted` is exactly
  the old rule (envelope configured), the runner behaves as `7c53618e`.
- `RESIDENT_PUBKEYS` is empty: even with the flag ON nothing verifies
  (`NO_TRUSTED_KEY`); resident arming fails closed.
- Runtime attestation is reporting only: reads allowlisted env names plus
  the resident file's hash, prints one line at boot / every 300 s / on
  SIGUSR1; any exception is swallowed and never stops the lane.
- `L5_SUBMIT_PAUSE` / `L5_SHADOW_ONLY` locks win over resident arming
  (`LOCK_SUBMIT_PAUSE` / `LOCK_SHADOW_ONLY`, not remembered, nonce not spent).

## 4. Key registration (separate commit, OWNER)

Not done here. The owner confirms the `owner-2026-11` public key
(`tools/owner_setup.sh` prints only the public half) and approves a
one-line commit on top of this branch adding
`"owner-2026-11": "<64 hex>"` to `RESIDENT_PUBKEYS` only (never
`MANDATE_PUBKEYS`, which activates the BTC15m mandate gate). That commit's
SHA is the one to approve for deploy; the reviewer records the sha256 of the
32 public-key bytes in #251.

## 5. Deploy steps (all OWNER-approved; none performed)

1. Owner approves the key-registration commit SHA.
2. On the BTC5m lane service (one redeploy): `L5_BTC5M_RESIDENT_ARMING=ON`,
   `L5_BTC5M_RESIDENT_CAMPAIGN_FILE=<VOLUME_DIR>/resident_campaign.json`
   (same volume as `L5_PERSISTENT_STATE`), `L5_BTC5M_RESIDENT_WHEN_DISARMED=YES`;
   locks unchanged; `L5_PERSISTENT_ENVELOPE` unset or expired.
3. Deploy the approved SHA. Read-only logs must show
   `L5_BTC5M_PERSISTENT_START`, MONITOR, no arming event, and an
   `L5_RUNTIME_ATTEST` line with `RAILWAY_GIT_COMMIT_SHA` = approved SHA and
   `RESIDENT_CAMPAIGN_FILE_SHA256: null`.

Full detail: `analysis/l5/btc5m/resident_arming/APPROVAL_PACKAGE.md`.

## 6. Arming flow: resident vs env-var

- **Env-var flow (unchanged):** owner sets `L5_PERSISTENT_ENVELOPE`,
  `L5_CAMPAIGN_APPROVAL_BTC5M`, `L5_BTC5M_NOT_AFTER`,
  `L5_BTC5M_CAMPAIGN_LOSS_HALT`, ... from
  `scripts/l5_btc5m_arming_package.py` and redeploys (minutes).
- **Resident flow:** lane already running in MONITOR. Owner signs a payload
  with `tools/owner_sign_resident_campaign.py` on their own machine and
  delivers it by atomic rename to the campaign file. Within one resident
  poll (~15 s) the lane verifies signature, schema, deployment, 60-min
  document age and 60-min campaign bound, nonce not spent, halt clear, locks
  lifted, then sets only the whitelisted variables (envelope, approval,
  NOT_AFTER, loss halt) in-process and runs the same `PMODE.enter_armed`
  ceremony. NOT_AFTER returns it to MONITOR; there is no extension.

## 7. Attestation verification

    python tools/verify_runtime_attest.py --logs <read-only get-logs text> \
        --package <arming package json> --sha <approved SHA>

Compares documents by sha256 only. For a resident campaign, also compare
`RESIDENT_CAMPAIGN_FILE_SHA256` with `sha256sum resident_campaign.json` on
the owner's machine. Offline check on this branch: a boot line generated by
running the module locally with dummy values (package from
`scripts/l5_btc5m_arming_package.py --t0 2030-01-07T15:05:00Z
--campaign-id dummy-rc-0001 --deployment dummy-deploy`, dummy resident file)
gave `OVERALL PASS (9 checks)` with `RAILWAY_GIT_COMMIT_SHA` equal to the
branch head, and the resident file hash equal to `sha256sum`.

## 8. Rollback

- Fast stop: watchdog halt URL (durable HALTED latch, exact-owned-ID cancel).
- Disable: remove the campaign file and/or unset `L5_BTC5M_RESIDENT_ARMING`
  (redeploy).
- Rollback: redeploy `7c53618e`. The spent ledger and state file on the
  volume are ignored by it.

## 9. Test results (2026-12-09, offline)

- Resident arming + runtime attest: 44 passed.
- Image deps / dockerignore / probe image completeness / live runner graft /
  execution / opening logging / runner / runner scenarios / effective config
  / arming package: 423 passed.
- Full suite: one serial run (`timeout 3000`) was cut off by that limit at
  about 77% on a shared machine. It was rerun as 4 parallel file shards
  covering every `tests/test_*.py`: **25505 passed, 26 failed, 14 errors,
  34 skipped, 1 xfailed**. Baseline (`7c53618e`): 25387 passed, 27 failed,
  14 errors. Against the baseline there are **no new failures**. The
  14 errors are the known `test_pmus_status_live_handoff.py` errors. The
  26 failures are the baseline's pre-existing ones. The disk-dependent
  `test_default_prune_deletes_no_history_when_space_is_adequate` passed
  this run. The `test_l5_live_runner_graft` image-module tests pass here.
