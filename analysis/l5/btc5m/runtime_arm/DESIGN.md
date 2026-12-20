# BTC5m runtime arming: design (development only, default OFF)

Code: `src/l5_btc5m_runtime_arm.py`, glue in `src/l5_btc5m_runner.py`
(`serve_fills(..., runtime_arm=)`, `runtime_arm_tick`, `runtime_arm_service`,
boot standby). Tests: `tests/test_l5_btc5m_runtime_arm.py`.
Base release: 2e76f9333. Nothing here is deployed or approved.

## Goal
Remove the second redeploy (5-8 min) from arming. Today an operator changes
`L5_BTC5M_LIVE`, `PMUS_Q1_ARM`, `L5_SHADOW_ONLY` and `L5_SUBMIT_PAUSE`, and the
boot ceremony runs again. With this mechanism, a lane already running
disarmed, with the campaign-specific settings deployed, can be armed in
place. Every gate still runs at arm time.

## Switch
`L5_BTC5M_RUNTIME_ARM=ON` (exact value). Unset or any other value:
- no broker is built, `serve_fills(ex, port)` is called exactly as before,
  so there is no POST handler (POST returns 501);
- there is no standby, the boot ceremony is unchanged, and the loop runs
  the same `time.sleep(15.0)`.

## Flow with the switch ON
1. **Boot (standby).** If the staged settings are env-disarmed
   (`L5_BTC5M_LIVE` is not `ARMED_BY_OWNER`/`YES`), an envelope is set and a
   window is planned, the boot ceremony is skipped. It emits
   `L5_BTC5M_RUNTIME_ARM_STANDBY` and writes no ARMED. `demote_stale_armed`
   still demotes any stored ARMED. The lane then waits in MONITOR
   (`persistent_gate` → `STATE_NOT_ARMED`, as the existing note intends:
   "an operator may arm it without restarting anything"). The registry keeps
   serving. If the deployment was staged env-armed, the boot works exactly as
   today and the endpoint refuses `NOT_IN_RUNTIME_ARM_STANDBY`.
2. **Authenticate (HTTP thread, port `L5_BTC5M_FILLS_PORT`/8090).**
   `POST /runtime_arm {"token": ...}`. A token is
   `b64url(claims) "." hex(HMAC-SHA256(key, "L5_BTC5M_RUNTIME_ARM/v1\n" + canonical claims))`.
   The claims are exactly `v, campaign_nonce, release_sha, deployment,
   settings_digest, issued_at, not_after, jti`. The key is
   `L5_BTC5M_RUNTIME_ARM_KEY`: at least 32 bytes, hex or base64, never logged.
   The token is refused (403, logged as `L5_BTC5M_RUNTIME_ARM_REFUSED`, with
   no token or secret in the log) unless all of the following hold:
   - the MAC is valid (constant-time compare) and the claim set is exact;
   - `campaign_nonce` equals the nonce of `L5_CAMPAIGN_APPROVAL`, the
     document the ceremony reads;
   - `release_sha` is the full 40-hex SHA, equals `RAILWAY_GIT_COMMIT_SHA`,
     and matches the approval's `release_sha`;
   - `deployment` equals `L5_DEPLOYMENT_ID`;
   - `settings_digest` equals sha256 over every `L5_*`/`PMUS_*` setting of
     the running process. The four arming switches and secret-named
     variables are excluded, and values are hashed, never returned. Any
     settings change after minting therefore invalidates the token;
   - `issued_at` is no more than 30 s in the future, `now < not_after`, and
     `not_after - issued_at <= 900 s`;
   - `jti` (32-64 hex characters) is not in the durable used-ledger
     `<state dir>/btc5m_runtime_arm_used.jsonl`. The jti is appended with
     fsync before the request is queued. An unreadable or unwritable ledger
     is a refusal. The token is burned even if a later gate refuses, so a
     retry needs a new token.

   A token that fails authentication never touches the ledger. A process
   accepts at most one runtime arm (`RUNTIME_ARM_ALREADY_USED_THIS_BOOT`)
   and one pending request.
3. **Ceremony (main loop only).** `runtime_arm_service` takes the request
   and runs `run_ceremony`, using the runner's own gate functions:
   - the token is still unexpired, no boundary stop is in force, and the
     stored state is exactly MONITOR (a latch or ARMED is refused);
   - `prearm_watchdog_gate`. Its wait is bounded by the remaining token
     life. PASSTHROUGH (a halt is asserted) is a refusal;
   - `prearm_headroom_gate`, the same call as at boot: fresh RECONCILED
     snapshot, positive lifetime headroom, reserve allowlist,
     own-settled-lag context and the venue-authoritative check. If the
     operator disabled the gate with `L5_BTC5M_PREARM_HEADROOM_GATE=0`, it is
     reported `DISABLED` exactly as at boot;
   - the four-value overlay (`L5_BTC5M_LIVE=ARMED_BY_OWNER`,
     `PMUS_Q1_ARM=$PMUS_Q1_SESSION_ID`, `L5_SHADOW_ONLY=0`,
     `L5_SUBMIT_PAUSE=""`), then `PMODE.enter_armed` with the boot's
     arguments: approval, nonce, envelope validity and expiry, limits no
     looser than the envelope, hard expiry, `CAMPAIGN_ALREADY_STARTED`,
     latch refusal. An already-ARMED result is refused;
   - `l5_btc5m_readiness.evaluate(require_armed_state=True)` for the first
     planned window. Any blocker refuses. This includes `release_pin`, which
     is now enforced because LIVE is set, as well as `pmus_arm_token`,
     `campaign_approval`, `operator_halt` and the reserve allowlist.

   Any failure reverts the overlay to fail-safe values. If this ceremony
   wrote ARMED, it writes MONITOR. The same event names are emitted as at
   boot (`L5_BTC5M_PREARM_WATCHDOG`, `L5_BTC5M_PREARM_HEADROOM`,
   `L5_BTC5M_ARM`), each with `runtime: true`, then `L5_BTC5M_RUNTIME_ARMED`
   or `L5_BTC5M_RUNTIME_ARM_REFUSED`.
4. **Trading.** The next loop iteration passes `persistent_gate`. Every
   per-window and per-order gate (shared halt read, authorization, readiness,
   transport `arm()` via `arm_through_boundary`, account risk) is unchanged,
   because they read the same `os.environ` values a redeploy would have set.
   `L5_LIVE_HALT` is never written.

## Disarm and expiry
- `POST /runtime_disarm` needs no token, because it only removes
  capability. In the request thread, the overlay is set at once to
  `LIVE=""`, `SHADOW_ONLY=1`, `SUBMIT_PAUSE=RUNTIME_DISARMED`,
  `PMUS_Q1_ARM=""`, so new orders are refused immediately. Any pending arm
  is dropped. The durable `MONITOR` write is made at the next loop
  iteration by `runtime_arm_tick`, because the main loop remains the state
  file's only writer, and it is never written over a latch.
- Expiry, NOT_AFTER, hard expiry, watchdog HALTED and boundary stop paths
  are unchanged. Whenever the stored state is not ARMED, `runtime_arm_tick`
  reverts the overlay. Nothing re-arms: re-arming needs a new token, and in
  practice a new process, because of the one-arm-per-boot rule.

## Watchdog authority
Untouched. The watchdog's halt record is still read before every window,
and it latches HALTED with a full unwind. The registry it uses to claim and
cancel ids is the same document; POST is the only addition. Hard expiry
and emergency cancel are unchanged.

## Operator issuing (not built here)
The owner-side tool computes `settings_digest` from the staged settings
with the same function (`R.settings_digest(env_mapping)`), mints with
`R.mint(key, claims)` and a fresh `jti`, and keeps the TTL short (for
example 5 minutes). The key must be provisioned as a secret variable on the
lane. That provisioning, and any deployment, needs owner approval.

## Open risks
- The key lives in the lane's environment. Anyone who can read the
  service's variables can mint tokens. This is the same trust domain as the
  four arming variables today, but it is now usable without a deploy. A
  public-key signature (Ed25519) would remove signing capability from the
  lane, but needs a dependency check.
- Port 8090 is internal-network only. An unauthenticated disarm lets any
  internal peer disarm the lane. This is a denial-of-service risk, not a
  safety risk.
- The settings digest covers `L5_*`/`PMUS_*` names only. Anything outside
  those prefixes that changes behaviour is not bound.
- In-process env mutation is visible to every thread. This is intended,
  because the gates read `os.environ`, but it is not durable: a restart
  boots env-disarmed again and standby, which fails safe.
- The readiness check is evaluated before the first window opens. If a
  readiness row turns out to refuse pre-open in practice, the arm fails
  closed and needs a fresh token. This must be verified in a disarmed
  staging run before use.

## Race and failure matrix

Added after the owner's explicit race requirements. Every row ends **disarmed or halted, never armed with a halt or disarm present**. Tests are in `tests/test_l5_btc5m_runtime_arm.py` (prefix `test_s<N>_`).

Sequencing added in this revision (all flag-ON only; with `L5_BTC5M_RUNTIME_ARM` unset no broker exists and none of this runs):

- `Broker.gen`: a disarm generation counter bumped by every `/runtime_disarm`. `take()` stamps the request with the current value.
- `Broker.lock` is held by the ceremony across (a) the disarm check and the overlay set and (b) the final disarm and expiry check before ARMED is reported, so a disarm cannot interleave between check and act.
- A watchdog halt re-check (`shared_halt`, any non-clear or erroring read = refuse) runs immediately before the overlay and again after readiness.
- The service re-checks the disarm generation under the lock when it records `overlay_active`.
- `runtime_arm_standby_reset`: on entering standby, a stored `ARMED` (which can only be left over from a dead process, because the overlay lives in memory only) is written back to `MONITOR`. Latched `HALTED` and `STOPPED` states are never touched.

| # | Scenario | Outcome | Tests |
|---|---|---|---|
| 1 | Token replay, same process | `TOKEN_REPLAYED` (durable fsynced ledger) | `test_valid_token_accepted_then_replay_refused` |
| 1 | Replay after restart | `TOKEN_REPLAYED` by a new broker and ledger instance | `test_replay_survives_restart`, `test_s1_replay_refused_by_new_broker_after_restart` |
| 1 | Replay after a refused ceremony | the jti stays burned | `test_s1_replay_after_refused_ceremony_still_refused` |
| 2 | 12 threads POST the same, distinct or mixed valid tokens together | exactly one 202; the others get 403 `ALREADY_USED_THIS_BOOT` or `TOKEN_REPLAYED`; one `take()`; one ledger line, which parses | `test_s2_concurrent_arm_exactly_one_accepted[same,distinct,mixed]` |
| 2 | 16 threads consume one jti | one success | `test_s2_concurrent_ledger_consume_single_winner` |
| 2 | Arm while a ceremony is running | refused | `test_s2_arm_while_ceremony_running_refused` |
| 3 | Restart before the ceremony, mid-ceremony (ARMED on disk, no rollback) or after the overlay | new process: env disarmed, state reset to MONITOR, `persistent_gate` refuses, token `TOKEN_REPLAYED` | `test_s3_restart_comes_up_disarmed_token_burned[before_ceremony,mid_ceremony,after_overlay]` |
| 3 | Restart while HALTED or STOPPED | latch kept | `test_s3_restart_reset_never_downgrades_latch` |
| 4 | Expired at request (`now == not_after`) | `TOKEN_EXPIRED`, nothing burned | `test_s4_expired_at_request_refused_nothing_burned` |
| 4 | Expired before or during the gates | refused before the overlay | `test_expired_before_ceremony`, `test_s4_expires_before_ceremony`, `test_s4_expires_during_gates_before_overlay` |
| 4 | Expired during readiness or at commit | rolled back: overlay reverted, MONITOR written | `test_s4_expires_during_readiness_rolls_back`, `test_s4_expires_exactly_at_commit` |
| 5 | Halt between the gates and the overlay | `HALT_BEFORE_OVERLAY`, `enter_armed` never called | `test_s5_halt_between_gates_and_overlay` |
| 5 | Halt mid-ceremony | `HALT_DURING_CEREMONY`, rolled back | `test_s5_halt_mid_ceremony_rolls_back` |
| 5 | Halt read errors | refused | `test_s5_halt_check_error_refuses` |
| 5 | Halt right after arm | tick sees HALTED and reverts the overlay; latch kept | `test_s5_halt_right_after_arm_tick_reverts` |
| 5 | Wiring | service passes `shared_halt`, the disarm generation and the lock | `test_s5_service_wires_halt_recheck` |
| 6 | Disarm before the overlay | `DISARMED_DURING_CEREMONY`, no `enter_armed` | `test_s6_disarm_before_overlay_wins` |
| 6 | Disarm mid-ceremony | rolled back, MONITOR written | `test_s6_disarm_mid_ceremony_wins_and_rolls_back` |
| 6 | Disarm from another thread during the ceremony | disarmed | `test_s6_disarm_from_other_thread_blocks_on_lock` |
| 6 | Disarm with the request still queued | request cancelled; no re-arm this boot | `test_s6_disarm_pending_request_cancelled` |
| 6 | Disarm after commit, before `overlay_active` is set | env disarmed; tick writes MONITOR | `test_s6_disarm_after_commit_before_flag_set` |

Bugs found by this matrix and fixed: (a) a disarm arriving after `take()` did not stop the ceremony, which re-applied the overlay and could report ARMED; (b) a halt asserted after the pre-arm watchdog gate was not re-checked before the overlay or before ARMED; (c) a restart after a runtime arm left `ARMED` on disk while the new process was env-disarmed and in standby.

Residual: the halt re-check is a network read made outside the lock, so a halt asserted in the microseconds after the final check is caught by the existing runtime watchdog and latch path, not by the ceremony. If the standby reset write itself fails, the stored state stays ARMED while the env is disarmed (the event records `written:false`).
