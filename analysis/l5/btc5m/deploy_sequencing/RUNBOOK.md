# L5 BTC5m deploy sequencing runbook

**Why this exists.** On 2026-12-11 at 18:09Z the BTC5m lane (`src/l5_btc5m_runner.py`, release `a6c3a24e`) and the halt watchdog (`scripts/l5_halt_watchdog.py`) were redeployed at the same moment. The lane booted and armed. It then read the watchdog's shared halt record while the watchdog was restarting, got `HALT:halt_state_unavailable`, and durably latched (`src/l5_persistent_mode.py`). A campaign was lost. The latch was the correct safety response and has not been weakened.

**Code guard (branch `dev/l5-btc5m-deploy-sequencing`).** Before the arming ceremony, the lane now requires the watchdog halt record to be readable, clear and fresh. It retries for up to `L5_BTC5M_PREARM_WATCHDOG_WAIT_S` seconds (default 120, capped at 600).
- If the record never becomes readable, clear and fresh, the lane logs `L5_BTC5M_PREARM_WATCHDOG` with verdict `REFUSE` and `L5_BTC5M_NOT_ARMED` with reason `PREARM_WATCHDOG_NOT_READY:*`. It exits **without writing any state**. That is a refusal, not a latch, so the next manual deploy can arm.
- An asserted halt is not waited out. It takes the existing path and latches as before.
- Once the lane is armed, an unreadable halt latches exactly as before.
- Nothing relaunches the lane automatically.

The guard is a backstop. The order below is still mandatory.

No step here authorizes trading. Arming needs the owner's explicit approval, in their own words, for the exact commit SHA (CLAUDE.md, "Authority").

## Mandatory order

1. **Set variables first, without deploying.** Stage every variable change on the watchdog and on the lane with *skipDeploys*, so that no variable change triggers a restart by itself. Never let both services restart from one variable save.
2. **Redeploy the watchdog only.** Do not touch the lane.
3. **Verify the watchdog** in its logs. You need at least one `L5_WATCHDOG_SWEEP` whose timestamp is after the watchdog redeploy, with:
   - `halt` null (no halt asserted);
   - `btc5m_hard_expiry` present, with the expected expiry for the campaign being armed.

   If the sweep is missing, `halt` is non-null, or the expiry is unexpected, **stop**. Do not redeploy the lane.
4. **Only then redeploy the lane.**
5. **Verify the lane** in its logs:
   - `L5_BTC5M_STORED_STATE` shows not latched;
   - `L5_BTC5M_PREARM_WATCHDOG` shows verdict `ARM_OK`;
   - `L5_BTC5M_ARM` shows ok;
   - `L5_BTC5M_PERSISTENT_START` appears.

   If the result is `REFUSE`, go back to step 3. If the result is `NOT_ARMED` for any other reason, investigate it; do not retry blindly.

Never redeploy the watchdog while the lane is armed unless you accept that the lane may latch. An unreadable halt after arming latches by design.

## Clearing a lane latch (HALTED / STOPPED)

A restart, an envelope or an approval never clears a latch. Only an owner reset document clears it, and only to MONITOR. Clearing it takes two restarts.

1. **Read why the latch was set.** Take `L5_BTC5M_STORED_STATE` from the lane log, including `why` and `latch_sha256`. Resolve the cause first.
2. **Confirm the watchdog is healthy**, as in step 3 above. A reset is refused unless the watchdog halt is readable and clear.
3. **Restart 1: clear to MONITOR.** Set `L5_PERSISTENT_LATCH_RESET` to an owner reset document. It is JSON with exactly these fields:
   - `approved`;
   - `action` = `CLEAR_LATCH_TO_MONITOR`;
   - `latch_sha256`, the value from step 1;
   - `latch_state` (`HALTED` or `STOPPED`);
   - `reason`;
   - `issued_utc` and `expires_utc`, at most 1 h apart;
   - a fresh `nonce`;
   - `acknowledgement`, the exact text of `RESET_ACKNOWLEDGEMENT` in `src/l5_persistent_mode.py`.

   Also make sure the lane cannot submit: **unset `L5_BTC5M_LIVE`** and **set `L5_SHADOW_ONLY=1`**. Stage these with skipDeploys, then redeploy the lane. Verify that `L5_BTC5M_LATCH_RESET` shows cleared and that `L5_BTC5M_STORED_STATE` shows `MONITOR`. Every refusal leaves the latch exactly as it was; the reason is in the log.
4. **Restart 2: arm.** Remove `L5_PERSISTENT_LATCH_RESET`. A nonce is single-use, so reusing the document is refused. Restore `L5_BTC5M_LIVE`, remove `L5_SHADOW_ONLY`, and confirm the campaign approval and envelope. Arm only with the owner's approval for the exact SHA. Then follow the mandatory order above: verify the watchdog sweep, redeploy the lane, and verify ARM and START.
