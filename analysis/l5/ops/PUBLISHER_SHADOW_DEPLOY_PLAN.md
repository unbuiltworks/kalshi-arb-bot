# l5-pmus-live: shadow-only deployment plan for bd141f74b

**Status:** prepared, not deployed. Needs explicit owner approval (money-capable service).

## What changes
- **Release:** `release/l5-pmus-live-incremental-shadow-e6e449c96` @ `bd141f74b`. This is the deployed `9b5f4995a` plus:
  - `src/l5_activity_index.py`;
  - `src/l5_venue_cost_attestation.py` (incremental path);
  - one Dockerfile `COPY` line;
  - tests;
  - the DEPLOY_TRIGGER line.
- **Mode:** `L5_INCREMENTAL_ATTESTATION=shadow`.
  - The index is built and compared; only the existing full walk writes.
  - The store's save sequence is identical to base across 359 attestation tests (timestamps differ).
- **Live index mode stays refused** unless `L5_INCREMENTAL_ATTESTATION_SHADOW_CLEARED` is set. Do NOT set it.
- **Unchanged:** every account-risk rule (`readable=False` while any $1-bound row remains), loss limits, halt, registry and watchdog interfaces.

## Current service config (read 2 Dec)
- **Source:** `release/l5-pmus-live-sports-settle-37afdff9a` pinned at `9b5f4995a`.
- **Dockerfile:** `deploy/l5_pmus_live/Dockerfile`.
- **Restart policy:** ALWAYS.
- **Volume:** `/data`.
- `L5_INCREMENTAL_ATTESTATION` is not set, so the feature is off.
- **Index file:** `venue_activity_index.json` next to the inventory store on `/data`, unless `L5_ACTIVITY_INDEX_PATH` is set.

## Steps (after approval)
1. **set-variables** (skipDeploys true) on `l5-pmus-live`: `L5_INCREMENTAL_ATTESTATION=shadow`.
2. **connect-service-source:** repo `unbuiltworks/kalshi-arb-bot`, branch `release/l5-pmus-live-incremental-shadow-e6e449c96`, commitSha `bd141f74b…` (full SHA from `git rev-parse`).
3. **Expected effect during the restart:** the account-risk document is unavailable for about 1–2 min. pmus-spring-l5-probe fails closed (`ACCOUNT_RISK_*`); it is locked anyway. BTC5m reads the same document and also fails closed.
4. **Verify after boot:**
   - publisher heartbeat shows `incremental.mode = shadow`;
   - the bot's `ACCOUNT_RISK ok:true` with a fresh snapshot;
   - watchdog registries all OK;
   - no `L5_VENUE_COST_ATTESTATION` write differences.
5. **Observe:**
   - `L5_INCREMENTAL_ATTEST_SHADOW` lines on the next manual or bot settlement (agree, latencies);
   - `L5_INCREMENTAL_INDEX_EVENT` (latches / chain breaks).

## Rollback
1. Connect the source back to `release/l5-pmus-live-sports-settle-37afdff9a` @ `9b5f4995a`.
2. Remove `L5_INCREMENTAL_ATTESTATION`.
3. The index file can stay; base code ignores it.

## Exact approval wording needed
"I approve deploying l5-pmus-live release bd141f74b with L5_INCREMENTAL_ATTESTATION=shadow only (no SHADOW_CLEARED), rollback to 9b5f4995a on any account-risk regression."
