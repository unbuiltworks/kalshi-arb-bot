# Runtime configuration attestation — approval note (2026-12-08)

**Code SHA:** `bf525c0d92cee3f99a53768093da7aa32d613089`, branch `dev/l5-btc5m-runtime-attest`.
Parent: `7c53618e6` (the guard-refusal logging head), plus a port of `746e03453` (EFFECTIVE_CONFIG taker fields, arming-package generator, campaign report).

Nothing is deployed or armed. This note asks for no approval of trading. It describes what an approval would cover.

## What it does
- **Log line.** The lane prints `L5_RUNTIME_ATTEST {...}`:
  - at boot, before the arming ceremony;
  - every `L5_RUNTIME_ATTEST_INTERVAL_S` seconds (default 300, bounded to 30–86400);
  - on SIGUSR1.
- **Strict allowlist** (`src/l5_runtime_attest.py`):
  - `VALUE_KEYS` are printed by value: `L5_SUBMIT_PAUSE`, `L5_SHADOW_ONLY`, `L5_BTC5M_CAMPAIGN`, the WINWIN_* keys, the taker keys and limits, `L5_BTC5M_RECOVERY_TAKER`, both NOT_AFTER keys, `L5_BTC5M_OPEN_AFTER_REJECT_GUARD_S`, `ENTRY_MODE`, `L5_5M_STRATEGY`, `L5_DEPLOYMENT_ID` and `RAILWAY_GIT_COMMIT_SHA`.
  - `HASH_KEYS` (envelope, approvals, probe campaign, loss halt) are printed as sha256 plus `nonce`/`campaign_id` only.
  - Any other variable is never read.
  - An over-long or non-printable value is hashed rather than printed.
  - The line ends with `map_sha256` over the canonical map.
- **Reporting only.** The hook is one guarded call at the top of `main()`. It uses a daemon thread and has no import from the trading stack. The module is added to the live image COPY list.
- **Verifier.** `tools/verify_runtime_attest.py --logs <get-logs text> --package <generator JSON> --sha <SHA> [--expect K=V|<unset>]` prints PASS/FAIL per key:
  - the map hash is recomputed;
  - the four documents are compared by sha256;
  - the NOT_AFTER keys and `L5_BTC5M_CAMPAIGN=ON` are compared by value.

## Composition with resident arming and the experiment SHA
- **Resident arming.** `dev/l5-btc5m-resident-arming` (`df7f0a83a`) is based on `c4565cbcf`, an ancestor of this branch's base.
  - A test merge into this SHA merges cleanly: the runner and the Dockerfile auto-merge.
  - The attestation, resident-arming, EFFECTIVE_CONFIG and arming-package tests pass on the merge (54 passed).
- **Recommendation: one combined release candidate.** Merge resident arming into this branch and make it the single SHA for the next arming.
  - The attestation exists to verify the config of the exact SHA being armed. A separate attestation SHA would leave the armed build unattested.
  - The experiment SHA (whatever behaviour change is chosen for the next campaign) should go into the same RC. The owner then approves one SHA and verifies that SHA with the attestation.
- **One follow-up for the RC.** If resident arming reads its campaign from a file rather than the environment, add that file's sha256 to `HASH_KEYS`. This is not done here.
