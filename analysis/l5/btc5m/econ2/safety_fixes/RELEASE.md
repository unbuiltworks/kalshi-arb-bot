# BTC5m safety-only release candidate

Status: offline release candidate. NOT deployed, NOT live-approved. Railway untouched.

- Branch: `dev/l5-btc5m-safety-release`
- Base (current live): `49df6654dee94bfd9d4f94b68af338863537730b`
- Code-identical SHA (safety fixes): `bad39f69470358a8ff53e05ee367712c6c24c905`
- Final SHA: the commit that adds this file (docs only; code identical to bad39f69).
  Approve the final pushed SHA of this branch.
- Excluded: inventory-management module (`dev/l5-btc5m-inventory-mgmt`, 71d56760) is not an ancestor and is not included.

## Files changed (49df6654..bad39f69)

| File | Change |
|---|---|
| src/l5_btc5m_execution.py | +34/-? missing-ledger fail-closed history marker |
| src/l5_btc5m_runner.py | +61 `rearm_after_superseded` same-boot re-arm |
| tests/test_l5_btc5m_execution.py | +35 tests |
| tests/test_l5_persistent_latch_reset.py | +80 tests |
| analysis/l5/btc5m/econ2/safety_fixes/README.md | safety README |

No strategy, sizing, pricing or limit parameters changed. Both changed src files are
already COPY'd by `deploy/l5_btc5m_live/Dockerfile`. Import smoke under Python 3.11
(`src.l5_5m_fleet`, `src.l5_btc5m_runner`, `src.l5_btc5m_execution`, `src.l5_persistent_mode`): OK.

## Tests (Python 3.13, one suite at a time)

| Suite | 49df6654 | release |
|---|---|---|
| test_l5_btc5m_execution | 184 passed | 187 passed |
| test_l5_btc5m_exec_hygiene | 19 passed | 19 passed |
| test_l5_btc5m_runner | 80 passed | 80 passed |
| test_l5_btc5m_runner_scenarios | 80 passed | 80 passed |
| test_l5_persistent_arm | 38 passed | 38 passed |
| test_l5_persistent_mode | 68 passed | 68 passed |
| test_l5_persistent_latch_reset | 88 passed | 100 passed |
| test_l5_persistent_rollover | 24 passed | 24 passed |
| test_l5_btc5m_consecutive_loss_stop | 17 passed | 17 passed |
| test_l5_btc5m_larger_package | 21 passed | 21 passed |
| test_l5_btc5m_dynamic_accum | 42 passed | 42 passed |
| test_l5_btc5m_controller | 93 passed | 93 passed |
| test_l5_btc5m_accumulation | 64 passed, 1 failed | 64 passed, 1 failed |
| test_l5_btc5m_dockerfile_import_closure | 1 passed | 1 passed |

The single failure (`test_arming_package_generator_validates_24_alternating_windows`)
is pre-existing on the base and unchanged. No new failures.

## Behaviour changes

1. Missing ledger with a `<ledger>.history` marker -> `LEDGER_UNREADABLE:MISSING_WITH_HISTORY`
   (HALT_LEDGER: no submit/cancel, campaign gate returns `CAMPAIGN_HISTORY_UNREADABLE`).
   First boot under this code writes the marker for an existing ledger.
2. After `ARMED_FOR_ANOTHER_CAMPAIGN` + written MONITOR demotion, `enter_armed` is re-run once
   in the same boot (`L5_BTC5M_REARM_AFTER_SUPERSEDED`). All other arming checks unchanged;
   `CAMPAIGN_ALREADY_STARTED` unchanged.

## Residual risks

- Marker is best-effort: if its write fails and the ledger is later lost, behaviour falls back
  to the old fresh-ledger path. Deleting both files deliberately still looks like a first boot.
- Volume must persist the marker next to the ledger (same directory, same volume).
- Late arm after the first window is still refused (needs an owner-signed field; not implemented).
- Pre-existing accumulation-generator test failure remains.

## Deployment procedure (owner approval for the exact final SHA required first)

1. Set any needed variables with `skipDeploys` so no deploy is triggered.
2. Re-pin the service to the exact approved SHA via source connect (no branch tracking).
3. Before any window: verify the running commit equals the approved SHA, and read
   `EFFECTIVE_CONFIG` and ARM logs (expect normal arm or `L5_BTC5M_REARM_AFTER_SUPERSEDED`;
   no `LEDGER_UNREADABLE` unless intended).
4. No automatic relaunch after completion or crash; any restart is a manual owner decision.
