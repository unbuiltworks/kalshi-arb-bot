# BTC5m safety fixes (offline; base 49df6654)

Branch `dev/l5-btc5m-safety-fixes`. Nothing deployed; Railway untouched. Not live-approved.

## 1. Missing ledger now fails closed when the lane has history

Before this fix, `Btc5mExecutor._load` (src/l5_btc5m_execution.py) treated a missing
ledger file as a fresh, empty one. If the file disappeared, `settled_history()`
returned `{}`, so the consecutive-loss stop and the `campaign_loss_verdict` loss sum
started again from zero.

The fix adds a sidecar marker, `<ledger>.history` (`HISTORY_MARKER_SUFFIX`), written
best-effort and fsynced after every successful ledger save and every successful load.
A ledger that existed before the marker gets one at its first load under this code.
Nothing in the code ever removes the marker.

- If the ledger is missing and the marker exists, the executor fails with
  `_fail_ledger("LEDGER_UNREADABLE:MISSING_WITH_HISTORY")`. This uses the existing
  HALT_LEDGER semantics: nothing is submitted or cancelled, the ledger is never
  rewritten, `settled_history()` returns None, and the campaign gate returns
  `CAMPAIGN_HISTORY_UNREADABLE`.
- If both the ledger and the marker are missing, this is a true first boot and is
  allowed as before.
- Corrupt or unreadable ledgers fail closed, as they already did.

Tests (TestRestart in tests/test_l5_btc5m_execution.py):
- missing ledger with history is refused;
- a ledger from before the marker gets a marker at load;
- a true first boot is allowed;
- the existing tests for a corrupt ledger still pass.

## 2. Campaign arming after a superseded ARMED (2026-12-10, lost 23:00–23:20Z)

Root cause: the boot ceremony refused `ARMED_FOR_ANOTHER_CAMPAIGN`. Then
`demote_stale_armed` wrote MONITOR, but nothing re-ran the ceremony, so arming
needed a second restart. That restart came after the first window, so it was refused
`CAMPAIGN_ALREADY_STARTED`.

The fix adds `rearm_after_superseded(armed, stale, ceremony)` in
src/l5_btc5m_runner.py. It re-runs the unchanged `PMODE.enter_armed` once in the
same boot, with the same arguments and a fresh clock, only when both are true:
- the refusal was exactly `ARMED_FOR_ANOTHER_CAMPAIGN`;
- the demotion to MONITOR was actually written.

Every other check in `enter_armed` still applies: envelope, approval, limits, the
first window still being ahead, and latches. A HALTED or STOPPED state never reaches
this path, because demotion only reads ARMED, and `enter_armed` refuses a latch
anyway. The result is emitted as `L5_BTC5M_REARM_AFTER_SUPERSEDED`.

Not changed: `CAMPAIGN_ALREADY_STARTED`. It protects against authorizing windows in
the middle of a campaign whose state nobody has audited. Allowing a late arm at the
next window boundary would need an explicit field in the owner-signed campaign
document (for example `late_arm_allowed: true`) and changes to the runner's
window plan. That is left as a proposal for the owner. With fix 2 in place, the
12-10 incident would have armed on the first boot, before 23:00Z.

Tests (tests/test_l5_persistent_latch_reset.py):
- the new campaign arms in the same boot, with the new digest;
- no retry happens for any other refusal;
- no retry happens unless the demotion was written;
- a latch is never cleared;
- the retry still respects the window check.

## Railway operational note

Changing a service variable on Railway triggers a redeploy of the connected
**branch head**, not the pinned commit. On 2026-12-10 this replaced the pinned build.

Mitigation:
1. Set variables with `skipDeploys` (staged, no deploy).
2. Re-pin the exact approved SHA by reconnecting the service source to that commit,
   and deploy that.
3. Verify that the running deployment's commit SHA matches the approval before
   arming.

## Test comparison (each suite run against 49df6654 and against this branch)

| suite | base | branch |
|---|---|---|
| test_l5_btc5m_execution | 184 pass | 187 pass |
| test_l5_btc5m_exec_hygiene | 19 | 19 |
| test_l5_btc5m_runner | 80 | 80 |
| test_l5_btc5m_runner_scenarios | 80 | 80 |
| test_l5_persistent_arm | 38 | 38 |
| test_l5_persistent_latch_reset | 88 | 100 |
| test_l5_persistent_mode | 68 | 68 |
| test_l5_persistent_rollover | 24 | 24 |

No new failures.

## Residual risk

- The marker lives in the same directory as the ledger. If the whole directory or
  volume is lost, it looks like a first boot. The persistent state file sits on the
  same volume, so it gives no extra protection in that case either.
- Writing the marker is best-effort. If it fails, the behaviour is the same as before
  this fix.
- To deliberately reset the ledger, the operator must now remove the marker as well.
