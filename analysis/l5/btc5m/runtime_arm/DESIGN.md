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
