# BTC5m resident arming: approval package

Status: **NOT APPROVED, NOT DEPLOYED, NOT READY TO ARM.** Prepared offline on
2026-12-08 for the owner (#251, comment 7532138943). Nothing here authorizes
a deploy, arming, a variable change or a trade. Each step marked OWNER needs
the owner's explicit approval, in their own words, for the exact SHA.

## 1. Exact SHA

- Branch: `dev/l5-btc5m-resident-arming-7c53`.
- Base: experiment/lane SHA `7c53618e6aba7b560e24a861418cb5ebfb37294f`.
- Code under review: `2e818a1eee9b92e7301d59a7d17dd8a7f0a586e0` (the two
  resident-arming commits rebased onto `7c53618e`). The commit that adds
  this file changes documentation only; the deployable SHA is the branch
  head reported in #251, whose code is identical to `2e818a1e`.
- Why a rebase: the original branch `dev/l5-btc5m-resident-arming`
  (`df7f0a83`) was based on `c4565cbc`, the parent of `7c53618e`. It did not
  contain `7c53618e` (guard refusal detail and favourite/underdog logging);
  deploying it would have rolled that lane change back. The rebase applied
  with no conflicts.

## 2. What changes vs `7c53618e`

`git diff 7c53618e 2e818a1e --stat`:

| File | Change |
|---|---|
| `src/l5_btc5m_resident_arming.py` | new module (verifier, spent ledger, poller) |
| `src/l5_btc5m_runner.py` | import; `persistent_loop_wanted()`; `resident_arming_poller()`; two hooks |
| `deploy/l5_btc5m_live/Dockerfile` | one `COPY` line for the new module |
| `tests/test_l5_btc5m_resident_arming.py` | new tests |
| `tools/owner_sign_resident_campaign.py` | owner-side signing tool (not in the image) |
| `analysis/l5/btc5m/resident_arming/*.md` | design and this package |

### Disabled (default: `L5_BTC5M_RESIDENT_ARMING` unset or not `ON`)

Inert. Behaviour is identical to `7c53618e`:

- `persistent_loop_wanted()` returns exactly the old condition (an envelope
  is configured) unless BOTH `L5_BTC5M_RESIDENT_ARMING=ON` and
  `L5_BTC5M_RESIDENT_WHEN_DISARMED=YES`.
- The poller returns `False` without reading any file, so the resident
  loop's `continue` and `RESIDENT_REARMED` paths are never taken.
- `RESIDENT_PUBKEYS` is shipped **empty**, so even with the flag ON no
  document verifies (`NO_TRUSTED_KEY`).

Tests that prove it: `test_default_off`, `test_poller_is_inert_when_flag_off`,
`test_shipped_registry_is_empty`,
`test_boot_without_envelope_enters_resident_loop_only_when_both_on`.

### Enabled (flag ON, file path set, public key registered)

While the lane is resident and DISARMED (stored state MONITOR), it polls one
file on its volume. A valid owner-signed document may set exactly four
variables in the process (`L5_PERSISTENT_ENVELOPE`, `L5_CAMPAIGN_APPROVAL`,
`L5_BTC5M_NOT_AFTER`, `L5_BTC5M_CAMPAIGN_LOSS_HALT`) and then call the
existing `PMODE.enter_armed` ceremony. Every downstream gate is unchanged.
It cannot set or clear `L5_SUBMIT_PAUSE`, `L5_SHADOW_ONLY`, the halt URL,
per-market limits, budgets or compiled ceilings
(`test_extra_field_cannot_set_a_lock_or_limit`,
`test_accepts_signed_and_sets_only_whitelisted_env`).

## 3. Public key `owner-2026-11`: verification result

- **Not present in the repo.** `MANDATE_PUBKEYS` (`src/l5_mandate_signature.py`)
  and `RESIDENT_PUBKEYS` are both empty. The key_id appears only in comments,
  `tools/owner_setup.sh` (default `KEY_ID`) and the signing tools. No branch
  or history commit registers a 64-hex value under that id.
- So there is **no fingerprint to verify** and no provenance beyond the
  generation script: `tools/owner_setup.sh` creates a raw 32-byte Ed25519
  seed at `~/.l5/mandate_ed25519.key` on the owner's machine and prints only
  the public half.
- Nothing private is in the repo (only the code that generates a key
  locally).
- Format compatibility is verified by test
  (`test_owner_signing_tool_roundtrip`): same seed-file format, same
  `MS.canonical_bytes`, same Ed25519 verifier. Domain separation by schema
  `l5.btc5m.resident_campaign.v1`.

**Required OWNER step before anything can arm:** the owner runs
`bash tools/owner_setup.sh` (or reads the public key it prints), confirms it
is the existing owner-2026-11 key, and approves a one-line reviewed commit
adding `"owner-2026-11": "<64 hex>"` to `RESIDENT_PUBKEYS` only (not to
`MANDATE_PUBKEYS`, which would activate the BTC15m mandate gate). That
commit gets a new SHA, and that SHA is the one to approve for deploy. The
reviewer records the SHA-256 of the 32 public-key bytes as the fingerprint
in #251.

## 4. Deploy steps (all OWNER-approved, none performed)

1. Owner approves the key-registration commit SHA.
2. Set on the BTC5m lane service (one redeploy):
   - `L5_BTC5M_RESIDENT_ARMING=ON`
   - `L5_BTC5M_RESIDENT_CAMPAIGN_FILE=<VOLUME_DIR>/resident_campaign.json`
     (same volume as `L5_PERSISTENT_STATE`)
   - `L5_BTC5M_RESIDENT_WHEN_DISARMED=YES`
   - keep `L5_SUBMIT_PAUSE` / `L5_SHADOW_ONLY` as they are; resident arming
     refuses while either lock is engaged. Lifting them is a separate owner
     decision.
   - leave `L5_PERSISTENT_ENVELOPE` unset or expired: the lane boots into
     MONITOR (`ENVELOPE_ABSENT`, resident).
3. Deploy the approved SHA. Confirm the image contains
   `src/l5_btc5m_resident_arming.py` and logs show
   `L5_BTC5M_PERSISTENT_START` and a MONITOR state, with no arming event.

## 5. Signed-file delivery

Atomic rename on the volume (Railway SSH / scp, per Railway docs; not yet
exercised against the service):

    scp resident_campaign.json <service-instance-id>@ssh.railway.com:<VOLUME_DIR>/resident_campaign.json.tmp
    ssh <service-instance-id>@ssh.railway.com mv <VOLUME_DIR>/resident_campaign.json.tmp <VOLUME_DIR>/resident_campaign.json

`mv` in one directory is `rename(2)`. A partial or unparseable file is
reported `FILE_INCOMPLETE_OR_UNPARSEABLE`, not spent, and re-read
(`test_partial_file_is_retried_not_spent`). Pickup latency is one resident
poll (about 15 s), with no redeploy.

## 6. Owner signing command (owner's machine only)

    python3 tools/owner_sign_resident_campaign.py \
        --key ~/.l5/mandate_ed25519.key --key-id owner-2026-11 \
        --payload resident_payload.json --out resident_campaign.json

Payload fields (exact set, anything else refused): `schema`
(`l5.btc5m.resident_campaign.v1`), `nonce` (>= 16 chars, fresh), `deployment`
(= `L5_DEPLOYMENT_ID`), `issued_utc`, `first_window_utc`, `not_after_utc`,
`envelope`, `campaign_approval`, `campaign_loss_halt`. The tool writes
atomically and self-verifies with the executor's verifier; it never prints
the key.

## 7. Preflight (before delivering a document)

1. Deployed SHA equals the approved SHA; `L5_DEPLOYMENT_ID` matches the
   document.
2. Stored state is MONITOR (not HALTED/STOPPED/ARMED); no unrelated
   residual exposure; no resting orders owned by this lane.
3. Watchdog halt URL readable and clear.
4. Locks in the state the owner intends.
5. `issued_utc` within 60 min of now; `first_window_utc` still ahead;
   `not_after_utc - first_window_utc <= 60 min`; `not_after_utc` before the
   envelope's own end.
6. Envelope and loss halt within compiled ceilings (`enter_armed` re-checks).
7. Existing runner preflight, account ownership/reservation and
   venue-authoritative checks run unchanged at every window.

## 8. Stop and rollback

- **Fast stop:** set the watchdog halt URL. Read every window and every
  resident pass; it writes the durable HALTED latch and runs `ex.stop`
  (exact-owned-ID cancel), then exits
  (`test_watchdog_halt_latches_cancels_and_survives_restart`).
- **Time bound:** each document lasts at most 60 min; NOT_AFTER returns the
  lane to MONITOR. There is no extension.
- **Disable:** remove the file and/or set `L5_BTC5M_RESIDENT_ARMING` off
  (redeploy; slow, ~minutes). The env locks remain the redeploy-bound
  backstop.
- **Rollback:** redeploy `7c53618e` (no resident arming code). The spent
  ledger and state file are left on the volume; they are ignored by
  `7c53618e`.

## 9. Failure modes

| Case | Result | Test |
|---|---|---|
| Document older than 60 min, future-dated, span > 60 min, NOT_AFTER passed | refused | `test_sixty_minute_bounds`, `test_shape_refusals` |
| Bad signature, unknown key, tampered payload | refused | `test_bad_signature_and_unknown_key_refused`, `test_tampered_payload_refused` |
| Replay (same nonce or same envelope+approval digest), even across processes | refused (`REPLAY`) | `test_nonce_single_use_even_across_processes` |
| `enter_armed` refuses | env restored, nonce stays spent | `test_failed_arm_spends_nonce_and_restores_env`, `test_real_ceremony_refuses_a_bad_envelope` |
| Lock engaged | refused, nonce not spent | `test_locks_override_and_do_not_spend` |
| Watchdog halt | refused; if armed: HALTED latch, exact cancel, exit | `test_watchdog_halt_refuses`, `test_watchdog_halt_latches_cancels_and_survives_restart` |
| Latched state (HALTED/STOPPED) | refused, never cleared by this module | `test_latched_state_refuses` |
| Reboot/crash while resident-ARMED | injected vars gone; `demote_stale_armed` writes MONITOR; nothing resumes; old nonce is spent | `test_restart_demotes_a_resident_armed_that_env_does_not_carry` |
| Unreadable spent ledger | refused | module check 9 |

## 10. Outside its authority

- It cannot lift or set `L5_SUBMIT_PAUSE`, `L5_SHADOW_ONLY`, the halt URL,
  or any limit, budget, ceiling or loss cap beyond the existing compiled
  maxima.
- It cannot clear a latch or extend a campaign.
- It does not activate takers, add a listener, pull from the network, or
  touch other lanes, sports or the BTC15m mandate registry.
- It is not approval: registering the key, deploying, setting variables,
  lifting locks and each campaign document remain separate owner decisions
  for an exact SHA.

## 11. Test evidence (2026-12-09, offline, rebased branch, code = `2e818a1e`)

- Focused: `tests/test_l5_btc5m_resident_arming.py` plus BTC5m execution,
  runner, persistent and opening tests: 488 passed, 0 failed.
- Full suite: 26 failed, 25478 passed, 34 skipped, 1 xfailed, 14 errors
  (22 min 35 s).
- Compared with the baseline failure set (`df7f0a83` run): no new failure.
  - The 26 failures are all in the baseline set.
  - One baseline failure passed this run
    (`test_l5_wallet_ingestion_durability::test_default_prune_deletes_no_history_when_space_is_adequate`,
    which depends on free disk space).
  - The 14 errors are all in `tests/test_pmus_status_live_handoff.py`. They
    are known and pre-existing: `src.pmus_ws_evidence_recorder` has no
    `_LIVE_STATUS` on this lane. They reproduce in isolation, and this branch
    changes no PMUS file.
- Key check: `RESIDENT_PUBKEYS` and `MANDATE_PUBKEYS` are empty at this
  SHA. No private key material is tracked; the `BEGIN PRIVATE KEY` strings
  are only test fixtures and redaction checks.

## 12. Readiness

The code is ready for owner review. It is **not ready to arm**, because no
trusted public key is registered. It stays inert until all of these happen:

1. the key-registration commit (section 3);
2. owner approval of that commit's SHA;
3. the deploy and variable steps in section 4.
