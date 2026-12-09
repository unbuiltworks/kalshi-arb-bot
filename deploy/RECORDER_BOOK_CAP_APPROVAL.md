# Recorder ladder/trade log caps: approval package

Service `pmus-ws-evidence-recorder` (`71b6ea99-ea6a-4b20-9602-fa873721ed35`),
production environment `f3642d27-26dc-4e21-9170-bc76290c076f`. Read-only
market-data service; no order path. Still needs the owner's own approval for
the exact SHA before deploy.

## 1. Exact SHA

- Code under approval (unchanged): `8e34412e74272ea5c6906240acea138b93078527`
  ("recorder: env-configurable ladder/trade log caps (default unchanged)").
  The branch head adds this file plus the offline check tool
  `tools/check_recorder_ladder_cap.py` and its test; `src/` is identical to
  `8e34412e`. The recorder Dockerfile copies named `src/` files only and
  the service watch patterns do not include `tools/` or `tests/`, so the
  image built from the head is the image of `8e34412e`.
- Parent: `071697c8f076676c5ce8d14d03052b7e870d94e3`.
- Currently deployed (read-only check, 2026-12-09): Railway deployment
  `f3ceecd3-38f3-4ae3-a105-738cee91e26c`, SUCCESS, commit `071697c8f076...`,
  branch `release/pmus-ws-recorder-subs-retention`. The candidate is exactly
  one commit on top of it.

## 2. Diff summary (`071697c8f..8e34412e`)

`src/pmus_ws_evidence_recorder.py` (+62/-5), `tests/test_pmus_ws_recorder_log_caps.py` (new, 87 lines). Nothing else.

- `PMUS_WS_LADDER_LOG_CAP`: snapshots per market per `PMUS_LADDER_ROWS`
  emission. Unset, non-integer or <= 0 -> 40 (the old constant). Bounded to
  [1, 400]. The emitted `cap_per_market` field reports the value in use.
- `PMUS_WS_TRADES_LOG`: same variable as before; its ceiling rises from 200
  to 500 (the per-market trade buffer is 500). Values <= 200 behave exactly
  as before.
- `PMUS_WS_TRADES_LOG_MARKETS_PER_DOC` (new): 0/unset -> one
  `PMUS_TRADE_ROWS` document per emission (old behaviour); n in [1, 64] ->
  self-contained documents of n markets each, so a larger trade cap cannot
  produce one oversized line that the log platform truncates. Lossless:
  the split documents carry every row of the single document.

Only log emission changes. Raw tape, series, md_capture, subscription,
discovery and the state volume are untouched.

## 3. Output byte-identical with the variables unset

A/B harness (`bytecheck/ab.py`, kept out of the repo): imports the recorder
module from each tree, clears the three variables, runs 30 emission rounds
over 6 markets with ladder histories of 0..300 states (around the 40 cap:
39/40/41/45/61/80/160/300) and trade buffers of 0..600, and hashes stdout.
The only normalisation is the emission wall-clock ISO timestamp at the
start of each line (`"t":"<now>"`), which differs between any two runs.

| Scenario | 071697c8 sha256 | 8e34412e sha256 | bytes | ladder docs | trade docs |
|---|---|---|---|---|---|
| all three unset | `9fa02ee5...e92b` | `9fa02ee5...e92b` | 566207 | 83 | 0 |
| `PMUS_WS_TRADES_LOG=200`, others unset | `f040443b...bfb` | `f040443b...bfb` | 3106740 | 83 | 30 |

Identical. Unit tests also pin the defaults (`test_ladder_cap_default_is_40`,
`test_ladder_cap_unreadable_reads_as_default`,
`test_trade_cap_value_200_unchanged_and_ceiling_500`,
`test_trades_single_document_by_default`).

## 4. Variables to set after deploy

Deploy first with nothing changed (output identical), then set:

```
PMUS_WS_LADDER_LOG_CAP=80
PMUS_WS_TRADES_LOG=500
PMUS_WS_TRADES_LOG_MARKETS_PER_DOC=2
```

Set `PMUS_WS_TRADES_LOG_MARKETS_PER_DOC` in the same change as, or before,
`PMUS_WS_TRADES_LOG=500`, never after.

**Precondition, owner to set/confirm on the dashboard (same change):**

```
PMUS_WS_LADDER_HISTORY=240
```

Required: **>= 80**. Recommended: **240**.

- What it does (`ladder_history()`, `_bounded_int`, src lines 363-490, 573):
  the number of authenticated book snapshots kept in memory per ladder
  market (`del s["ladder_history"][:-ladder_history()]`). Each
  `PMUS_LADDER_ROWS` emission takes the snapshots not yet emitted from this
  list and keeps the newest `cap_per_market`, so the cap can never emit more
  than the history holds. Below 80 the new cap is silently ineffective.
- Default **240** (unset, non-integer or < 1 all read as 240). Upper bound
  **1000** (larger values clamp to 1000). Lower bound 1.
- Why 240: the measured burst is max ~160 states per 5 s emission (p99 61),
  so 240 covers the worst observed emission with margin and is the value
  the code was sized for. The variable NAME is set on the service
  (describe-service, 2026-12-09); its value was not read, so the owner
  should type 240 explicitly rather than rely on what is there.
- Memory: only ladder markets (`PMUS_WS_LADDER_MARKETS` / rolling BTC
  windows, a handful) hold a history. The code's own sizing note is ~300 KB
  per market at 16 rungs x 240 snapshots, i.e. ~1.25 MB per market at the
  1000 bound. At 240 the impact is nil if the value is already 240, and at
  most a few MB for a handful of markets otherwise. Service memory over the
  last 7 days: 0.35-3.75 GB (avg 2.04) against a 32 GB limit.

## 5. Impact

- Ladder rows lost per emission (BTC 5m/15m, measured 2026-12-08: ~45 book
  states per market per 5 s emission, p99 61, max ~160; 92% of emissions at
  cap): **12.8% -> 0.18%** estimated at cap 80.
- **Logs: about +50 MB/day** (~+2 MB/h). Logs go to Railway's log store, not
  to the volume. Retention is plan-dependent: Railway docs
  (search-docs 2026-12-09, "Observability > Logs > Log retention":
  "Depending on your plan, logs are retained for a certain amount of time";
  "Upgrading plans will immediately restore logs that were previously
  outside of the retention period"). fetch-docs refused every logs page in
  this session, so the per-plan day counts could not be read from the docs;
  the published values as last known (Hobby 7 days, Pro 30 days,
  Enterprise 90 days) are NOT confirmed here, and the workspace plan was not
  read. Consequence: the post-deploy check must dump logs within the
  retention window; nothing else depends on it.
- **Volume: no change.** Log emission writes nothing to
  `/state/pmus-ws`. The diff does not touch any of these (defaults and
  bounds from the code at 8e34412e):

| Setting | Code default | Bounds / parsing | On the service |
|---|---|---|---|
| `PMUS_WS_RAW_MAX_BYTES` raw-tape budget | 12 GiB | plain `int()`, no clamp (an unparsable value raises) | NAME set; the live status row reports `budget_bytes` **21474836480 (20 GiB)** |
| `PMUS_WS_RAW_SWEEP_TO_PCT` | 100 | clamped [10, 100], unparsable -> 100 | not set |
| `PMUS_WS_RAW_MIN_FREE_BYTES` free-space floor | **0 = off** | max(0, int), unparsable -> 0 | **not set: no free-space floor is enforced** |
| `PMUS_WS_RAW_GZIP` | off; on only for exactly `"1"` | | NAME set; status shows gzip active (35 parts compressed) |
| `PMUS_WS_RAW_GZIP_AFTER_HOURS` | 3 h | float, unparsable -> 3 | not set |
| `PMUS_MD_MAX_TOTAL_BYTES` (md_capture, `PMUS_MD_CAPTURE` NAME set) | 8 GiB | | not set: 8 GiB applies |
| `PMUS_WS_SERIES_MAX_BYTES`, `PMUS_WS_SERIES_MIN_FREE_BYTES` | **not read by any code** (`git grep` over 8e34412e and 071697c8: no match outside this file) | n/a | NAMES set, inert |

  **Minimum free-space requirement: none is enforced** (floor off, series
  variables inert). The volume guards are the 20 GiB raw budget and the 8 GiB md_capture
  budget (28 GiB of the 48.9 GB volume, plus series/state outside both). This
  change does not alter that; it is recorded so the owner is not relying on
  a guard that does not exist.
- **Current volume (read-only, 2026-12-09):** 50 GB volume
  (`pmus-ws-evidence-recorder-volume`, 48.9 GB usable). DISK_USAGE_GB over
  7 days: current 32.6, avg 34.1, min 26.3, max 41.2. Status row
  2026-12-09T00:35Z: used 31.3 GB, free 17.5 GB; raw tape kept 10.9 GB in
  39 hourly parts (~39 h); gzip 60.6 GB -> 5.86 GB (ratio 0.097).
- **Projected raw-tape retention:** the tape grows ~2.3-2.5 GB/h raw,
  ~0.23 GB/h gzipped. With the 3 newest hours uncompressed (~7.3 GB), the
  20 GiB budget holds ~14.2 GB / 0.23 GB/h = **~60 h, about 2.5 days**.
  The tape is at 10.9 GB, so it will grow ~10 GB more before the sweep
  starts; volume free space then falls to roughly 7-8 GB if the non-tape
  ~20 GB stays flat. Unchanged by this deployment.

## 6. Post-deployment check (after >= 1 h at cap 80)

Read-only only. No variable is listed or read.

1. Deployment SUCCESS on the approved SHA; no restart loop
   (`list-deployments`).
2. **Before dump** (any hour before the variable change, inside log
   retention) and **after dump** (1 h after it): `get-logs`,
   project `50fb7357-...`, service `71b6ea99-...`, env `f3642d27-...`,
   `filter: "PMUS_LADDER_ROWS"`, `limit: 500`, repeated over consecutive
   `startDate`/`endDate` slices of 15-20 min until the hour is covered
   (~720 emissions/h). Save each result JSON as-is
   (`before_*.json`, `after_*.json`) in a scratch directory, never in the
   repository.
3. Run:
   `python3 tools/check_recorder_ladder_cap.py --before before_*.json --after after_*.json`
   Output: per side, emission pairs, `at_cap_fraction`,
   `rows_lost_fraction_est`, the `cap_per_market` values seen, demand
   quantiles and unparseable lines. Method identical to the 2026-12-08
   measurement (density x inter-emission gap; it reads ~1 row high per
   capped emission, the same bias as the baseline).
   **PASS** = after: >= 100 BTC5m emission pairs, at-cap fraction **< 1%**,
   no unparseable line, `cap_per_market_seen` = {80: ...}. Exit 0 pass,
   2 fail, 3 no data. Expected before: ~92% at cap, ~12.8% rows lost.
   Tested on synthetic logs: `tests/test_check_recorder_ladder_cap.py`.
4. Coverage of the live windows, from `dev/l5-btc5m-exp40` (`e0f8d6b1`):
   dump the last few minutes (filters `PMUS_LADDER_ROWS`, then
   `PMUS_WS_STATUS`) and run
   `python3 analysis/l5/btc5m/exp40/analyze.py --recorder <dumps> --check-recorder <current BTC 5m slug(s)>`;
   it must print `"verdict": "PASS"` (exit 0).
5. `PMUS_TRADE_ROWS` lines carry `"cap_per_market":500`, each with at most
   2 markets; no unparseable line.
6. `PMUS_WS_STATUS` raw_retention rows: `volume.free`, `kept_bytes` on the
   same trend as the hour before; no new deletion or error.
7. No new `PMUS_WS_VENUE_ERROR`, gap or reconnect pattern versus the hour
   before. Log volume near +2 MB/h.

## 7. Rollback

Remove the three variables (or set `PMUS_WS_LADDER_LOG_CAP` unset and
`PMUS_WS_TRADES_LOG` back to its previous value): the variable change restarts the
service and output returns to the old format. Full rollback:
Railway rollback to deployment `f3ceecd3-38f3-4ae3-a105-738cee91e26c`
(`071697c8`). No state migration.

## 8. Test results

- Focused (8e34412e): `tests/test_pmus_ws_recorder_log_caps.py` (new),
  `test_pmus_ws_recorder_persistent_subs.py` and the other
  `tests/test_pmus_ws*recorder*.py` files: **93 passed**.
- Full `tests/` suite on 8e34412e: 25 failed, 11623 passed, 27 skipped,
  1 xfailed, 14 errors.
- Full `tests/` suite on the deployed parent 071697c8, same machine and
  command (2026-12-09): 25 failed, 11613 passed, 27 skipped, 1 xfailed,
  14 errors. **The 39 failing/erroring ids are identical** (sorted id
  lists, `diff` empty). The 10 extra passes are the new log-cap tests.
  - The 2 graft tests (`test_l5_live_runner_graft.py`) fail on both.
  - The 5 `test_pmus_ws_recorder_persistent_subs.py` failures
    (`test_cap_is_never_exceeded_full_refresh_without_blind_discovery`,
    `test_forced_disconnect_writes_gap_and_backs_off`,
    `test_backoff_resets_after_a_successful_connect`,
    `test_flag_off_error_path_is_unchanged`,
    `test_refused_subscribe_is_logged_and_refreshed_at_once`) fail on
    071697c8 in the full suite too, and the file passes in isolation on
    both trees (46/46 on 071697c8). Conclusion: a pre-existing
    test-order dependence (state leaked by an earlier test file), present
    on the deployed SHA and not introduced by this change.
  - The other failures (gemini/lineage/auth/status-handoff etc.) concern
    other services and are identical on both trees.
- Branch head (2026-12-09): focused set plus the new
  `tests/test_check_recorder_ladder_cap.py` (5 synthetic-log tests):
  **98 passed**. `src/` unchanged from 8e34412e, so the full-suite result
  above stands; the only added test file imports nothing from `src/`.
