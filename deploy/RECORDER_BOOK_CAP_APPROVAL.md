# Recorder ladder/trade log caps: approval package

Service `pmus-ws-evidence-recorder` (`71b6ea99-ea6a-4b20-9602-fa873721ed35`),
production environment `f3642d27-26dc-4e21-9170-bc76290c076f`. Read-only
market-data service; no order path. Still needs the owner's own approval for
the exact SHA before deploy.

## 1. Exact SHA

- Code under approval: `8e34412e74272ea5c6906240acea138b93078527`
  ("recorder: env-configurable ladder/trade log caps (default unchanged)").
  The branch head that adds this file adds documentation only; its `src/`
  and `tests/` are identical to `8e34412e`.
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

**Precondition, owner to confirm on the dashboard:** `PMUS_WS_LADDER_HISTORY`
must be at least 80. The cap can only emit what the in-memory ladder history
holds (default 240, bound 1000). The variable NAME is set on the service
(get-service-config, 2026-12-09); its value was not read.

## 5. Impact

- Ladder rows lost per emission (BTC 5m/15m, measured 2026-12-08: ~45 book
  states per market per 5 s emission, p99 61, max ~160): **12.8% -> 0.18%**.
- Logs: about **+50 MB/day**.
- Disk: **no impact**; log lines are not written to the volume.
- Retention, compression and disk guards unchanged: `PMUS_WS_RAW_MAX_BYTES`,
  `PMUS_WS_RAW_SWEEP_TO_PCT`, `PMUS_WS_RAW_MIN_FREE_BYTES`, `PMUS_WS_RAW_GZIP`,
  `PMUS_WS_SERIES_MAX_BYTES`, `PMUS_WS_SERIES_MIN_FREE_BYTES` and their code
  are not in the diff.

## 6. Verification after 1 h

1. Deployment SUCCESS on the approved SHA; no restart loop.
2. `PMUS_LADDER_ROWS` lines carry `"cap_per_market":80`; the share of
   (market, emission) pairs with `rows == 80` is under 1%.
3. `PMUS_TRADE_ROWS` lines carry `"cap_per_market":500`, each with at most
   2 markets; no truncated (unparseable) JSON line.
4. Status/retention rows: volume free bytes and raw tape size on the same
   trend as the hour before; no new sweep or min-free event.
5. No new `PMUS_WS_VENUE_ERROR`, gap or reconnect pattern versus the hour
   before.
6. From `dev/l5-btc5m-exp40` (`e0f8d6b1`):
   `python3 analysis/l5/btc5m/exp40/analyze.py --recorder <logs> --check-recorder <current BTC 5m slug(s)>`
   passes for the live windows.
7. Log volume increase near +2 MB/h (about +50 MB/day).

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
