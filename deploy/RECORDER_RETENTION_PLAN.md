# Recorder volume retention plan + hourly/daily crypto coverage (approval-ready, NOT deployed)

Service `pmus-ws-evidence-recorder` (71b6ea99), volume `/state/pmus-ws`
(48.89 GB usable). Branch `dev/l5-recorder-retention-plan`, based on
`origin/dev/l5-recorder-freshness-endpoint` (8b9ce170). Status: **PROPOSAL**.
Nothing was deployed, no variable was listed, read or changed, nothing was
deleted. Every code change below is default-off: with none of the new
variables set the recorder behaves byte-for-byte as 8b9ce170.

## 1. What the volume holds (2026-12-09)

Measured only from the recorder's own hourly `PMUS_WS_STATUS raw_retention`
rows (read-only `get-logs`):

| time (Z) | used | free | raw tape kept | non-tape (used - raw) |
|---|---|---|---|---|
| 00:35 (from RECORDER_BOOK_CAP_APPROVAL.md) | 31.3 GB | 17.5 GB | 10.9 GB | 20.4 GB |
| 14:40 | 36.01 GB | 12.86 GB | 14.78 GB | 21.23 GB |
| 15:40 | 37.29 GB | 11.58 GB | 15.96 GB | 21.33 GB |
| 16:41 | 38.46 GB | 10.41 GB | 17.03 GB | 21.44 GB |
| 17:41 | 39.01 GB | 9.87 GB | 17.49 GB | 21.52 GB |

Non-tape growth: **~0.065 GB/h over 17 h, ~0.097 GB/h over the last 3 h**.
The logs give no per-directory breakdown (no status line reports one), so
the split below is from the code; sizes marked "unknown" need the read-only
command in section 1.2.

### 1.1 Categories (from code at 8b9ce170)

| path under `/state/pmus-ws` | writer | size / growth | cap or rotation | essential? | readers |
|---|---|---|---|---|---|
| `raw/pmus_ws_YYYYMMDD_HH.jsonl[.gz]` | `append_tape_row`, gzip worker | 17.49 GB, ~0.9 GB/h on disk until it caps (~22:00Z 12-09) | **capped**: `PMUS_WS_RAW_MAX_BYTES` 20 GiB, oldest hourly part first; gzip after 3 h; optional free-space floor `PMUS_WS_RAW_MIN_FREE_BYTES` (unset = off) | ESSENTIAL evidence (rolling window by design) | `hydrate_state` at boot (restart hydration of gate evidence, `PMUS_WS_HYDRATE_MAX_BYTES`), `pmus_spring_evidence_transfer`, `pmus_residual_completion_shadow`, offline export |
| `md/pmus_md_*.jsonl.gz` (`PMUS_MD_ROOT`, default `<root>/md`) | `md_capture.RotatingGzipSink` (on: `PMUS_MD_CAPTURE`; the live status shows 23.3 M records written, `deleted_parts: 0`) | **unknown, below 8 GiB**: no part has been deleted in this deployment, so the directory has not reached its cap; most likely the main non-tape grower | **capped**: `PMUS_MD_MAX_TOTAL_BYTES` default 8 GiB (8.59 GB), 64 MiB / 1 h parts, oldest first | evidence (calibration capture); regenerable only going forward | `md_capture.iter_records`, offline calibration |
| `l5_shadow/l5_shadow_decisions.jsonl` | `pmus_l5_multi_shadow.MultiShadow._append` (on unless `PMUS_L5_MULTI_SHADOW=0`) | unknown; append-only | **UNCAPPED**, never rotated; read whole into memory at every boot (`_restore`) | ESSENTIAL shadow evidence (decision ledger, dedup on restore) | `MultiShadow._restore`, shadow report |
| `l5_shadow/l5_shadow_report.json` | `write_report` (atomic replace) | small, constant | overwritten | regenerable | status HTTP / shadow summary |
| `l5_shadow_policy.jsonl` (`L5_SHADOW_POLICY_STORE`) | `l5_shadow_policy_eval._append` (only if `L5_SHADOW_POLICY_EVAL=YES`) | unknown; append-only | **UNCAPPED** | ESSENTIAL shadow-policy evidence + pending settlements | `/shadow-policy` endpoint, `reconcile_pending` settlement |
| `l5_live_authorizations.jsonl` | `l5_live_authorization` (DEFAULT_LEDGER) | tiny | uncapped by design | ESSENTIAL ledger (never rotate) | live-authorization checks |
| `status/pmus_ws_status.jsonl` | `write_status_doc` | < 1 MB | **capped** at 64 documents | ESSENTIAL handoff (spring probe admission guard, `PMUS_SPRING_EVIDENCE_STATUS_PATH`) | `pmus_spring_probe_boundary`, freshness endpoint |
| `heartbeat.json` | `heartbeat` (atomic) | < 1 KB | overwritten | ESSENTIAL (watchdog) | watchdog, boot |
| anything else (earlier builds, legacy directories) | none in current code | **unknown, likely >= 12 GB** (21.5 GB minus md <= 8.6 GB) | none | unknown until listed | none in current code |

**Sports discovery has no on-disk state.** `discover_universe()` refetches the
slate every `PMUS_WS_DISCOVERY_SECONDS` (300 s) and all per-market state is
in memory, rebuilt at boot from the raw tape (`hydrate_state`). Preserving
Sports discovery = preserving the discovery configuration (section 4) and
enough raw tape for hydration (`PMUS_WS_HYDRATE_MAX_BYTES`, read from the
newest parts only).

### 1.2 Exact read-only command for the breakdown (not run)

Either of:

1. After deploying this branch: set `PMUS_WS_DIR_SIZES=1`. The next hourly
   `raw_retention` row carries `"dir_sizes": {"raw": ..., "md": ..., "l5_shadow": ..., ...}`
   (apparent bytes per top-level entry; read-only `os.scandir` walk, no
   symlink following, bounded at 200 000 files). Read it with `get-logs`
   filter `dir_sizes`.
2. Today, a one-off read-only shell (Railway CLI, owner's terminal):
   `railway ssh --project 50fb7357-e2bc-4d04-a49e-71eb5d73b0d1 --environment f3642d27-26dc-4e21-9170-bc76290c076f --service 71b6ea99-ea6a-4b20-9602-fa873721ed35 -- sh -c 'du -x -k -d 2 /state/pmus-ws | sort -n | tail -40; ls -la /state/pmus-ws; df -k /state/pmus-ws'`
   (`du`, `ls`, `df` only; writes nothing).

The plan's decision point is this number: if the non-tape growth is `md/`
filling to its 8 GiB cap, the volume stabilises by itself; if it is an
uncapped ledger, it does not.

## 2. Retention plan

### 2.1 Env changes (existing knobs first)

| variable | value | effect | deletes? |
|---|---|---|---|
| `PMUS_WS_RAW_MIN_FREE_BYTES` (exists) | `5368709120` (5 GiB) | **free-space floor**: when volume free < 5 GiB, the raw sweep removes the oldest closed tape parts until it is not. Never touches md, ledgers, shadow, status. | raw tape parts only, oldest first, the same mechanism as the existing 20 GiB budget |
| `PMUS_WS_RAW_SWEEP_DRY_RUN` (new, `dev/l5-recorder-retention-verify`) | `1` for the FIRST deploy of the floor, removed after one hourly row shows a sane `would_delete` | the sweep reports `would_delete` / `would_free_bytes` and unlinks nothing (this also pauses the existing 20 GiB budget sweep while set, so keep the dry-run window to ~1-2 h and watch free space) | no |
| `PMUS_WS_FREE_ALARM_BYTES` (new, this branch) | `8589934592` (8 GiB) | **alarm**: `PMUS_WS_ALARM {"kind":"volume_low_free",...}` on the hourly retention row when free < 8 GiB, i.e. 3 GiB before the floor acts | no |
| `PMUS_WS_DIR_SIZES` (new, this branch) | `1` | per-directory sizes in the hourly row | no |
| `PMUS_MD_MAX_TOTAL_BYTES` (exists) | `8589934592` typed explicitly (= current default) | makes the md cap visible; no behaviour change | no change from today |
| `PMUS_WS_RAW_MAX_BYTES` | unchanged (20 GiB) | | |

Deliberately not changed: md cap lowered (would delete existing md parts),
any rotation of `l5_shadow_decisions.jsonl`, `l5_shadow_policy.jsonl` or the
authorization ledger (essential, and the shadow restore deduplicates over
the whole file, so truncating it changes restored state). If section 1.2
shows one of those ledgers is the grower, the follow-up is a separate,
default-off, archive-first rotation (gzip closed months in place, restore
reads the archive) with its own approval, not part of this plan.

### 2.2 Code changes (default-off, on this branch)

`src/pmus_ws_evidence_recorder.py`:
- `PMUS_WS_FREE_ALARM_BYTES` -> `free_alarm_bytes()`, `volume_free_alarm()`;
  printed from `sweep_cycle()` next to the hourly retention row. Unset/0/unparsable = off.
- `PMUS_WS_DIR_SIZES=1` -> `dir_sizes(root)` added to that row. Unset = row unchanged.
- `PMUS_WS_SERIES_NEAR_MONEY`, `near_money()`, `PMUS_WS_ADDON_SERIES` (section 4).

Tests: `tests/test_pmus_ws_recorder_retention_coverage.py` (12 tests).

### 2.3 Projected steady state (48.89 GB volume)

Raw is held at <= 20 GiB (21.47 GB) by its budget, and additionally squeezed
by the 5 GiB floor.

| scenario | now (17:41Z) | 1 week | 1 month |
|---|---|---|---|
| A: non-tape growth is md filling to its cap (expected; md not yet at cap) | 39.0 used / 9.9 free | non-tape <= 21.5 + (8.59 - md_now) but flat once md caps; raw 21.47; if that exceeds 43.9 GB the floor trims raw so free stays >= 5.37 GB | same as 1 week (all categories capped; ledgers grow MB/day) |
| B: the 0.1 GB/h is an uncapped ledger (worst case, +2.4 GB/day) | same | non-tape ~38 GB; floor trims raw to ~5.5 GB (~1 day of gzipped tape); free 5.37 GB; alarm firing | non-tape would exceed 43.5 GB around day 9-10: raw reaches 0 and the volume fills -> **ENOSPC**. Scenario B requires the ledger follow-up within ~1 week |
| retention of raw tape in A | ~56 h kept | ~40-60 h depending on md_now | same |

Without the floor (today's config), scenario A ends at 21.47 + 21.5 +
(8.59 - md_now) GB, which exceeds the volume if md is currently under
~2.5 GB: ENOSPC (as on 2026-09-08). The floor removes that outcome for A.

### 2.4 Alarm and checks after deploy (read-only)

- `get-logs` filter `raw_retention`: `min_free_bytes` = 5368709120 present,
  `volume.free` >= 5.37 GB, `dir_sizes` present.
- `get-logs` filter `volume_low_free`: none expected while free > 8 GiB.
- If the alarm fires: read `dir_sizes`; escalate to the owner with the
  growing category. No automatic deletion beyond the raw floor.

### 2.5 Rollback

- Env only: unset `PMUS_WS_RAW_MIN_FREE_BYTES`, `PMUS_WS_FREE_ALARM_BYTES`,
  `PMUS_WS_DIR_SIZES` (and `PMUS_MD_MAX_TOTAL_BYTES`, harmless either way).
  Raw parts already removed by the floor are not recoverable; that is the
  same class of loss as the existing 20 GiB budget sweep.
- Code: Railway rollback to the deployment that runs 8b9ce170 (the freshness
  build about to be deployed), or to `f3ceecd3-38f3-4ae3-a105-738cee91e26c`
  (071697c8). No state migration; no file format changed.

### 2.6 Deleting existing data: separate owner-approved step

Not part of this plan. If section 1.2 shows legacy directories not read by
current code:
1. Archive first: `tar -czf` the directory to off-volume storage (or a new
   bucket) and record its sha256 and byte count; verify the archive by
   listing it.
2. Owner approves, in their own words, the exact paths and the archive hash.
3. Delete only those paths, then confirm `volume.free` rose by the expected
   amount in the next retention row.

## 3. Test results

Recorder suite (all `tests/*recorder*`, `tests/*pmus_ws*`, `tests/*series*`
files, 18 files):
- base 8b9ce170: **268 passed, 2 failed**
- this branch: **280 passed, 2 failed** (+12 new tests)
- the same 2 fail on both (`test_pmus_ws_evidence_recorder_enriched.py::test_open_facts_are_emitted_for_the_guard`,
  `::test_probe_entry_action_uses_the_shared_planner`, `KeyError 'probe_entry_action'`);
  pre-existing on the base, not touched here.
- `near_money()` parity with `src/pmus_crypto_combo.near_money` (6609f3c2):
  0 mismatches over 5 000 random events (one-sided quotes, ties, n = 0..8).

## 4. Hourly/daily crypto coverage without disturbing existing markets

Draft: `analysis/l5/crypto_combo/RECORDER_COVERAGE_PLAN.md` on
`dev/l5-crypto-combo-scan` (6609f3c2).

### 4.1 The PMUS_WS_SERIES hazard, verified in code

`discover_universe()` (8b9ce170): explicit `PMUS_WS_MARKETS` returns early;
then a non-empty `PMUS_WS_SERIES` returns `_with_addon(series rows)` and the
full league / `/v1/events?live=true` slate is **never fetched**; only the
`PMUS_WS_ADDON_LEAGUES` / `PMUS_WS_SPORTS_LEAGUES` rows are appended. So
appending names to `PMUS_WS_SERIES` either changes nothing about sports (if
the deployment already runs series + add-on leagues) or silently removes the
full slate (if it runs league discovery). Pinned by
`test_series_env_still_replaces_league_discovery`.

### 4.2 Design: a separate, additive variable

- `PMUS_WS_ADDON_SERIES` (new): series whose live windows are **appended**
  after whatever discovery is configured (full slate, narrow leagues,
  `PMUS_WS_SERIES`, explicit markets), deduplicated, base rows first and
  unchanged. `PMUS_WS_SERIES` is not touched, so sports discovery is identical
  whatever its current value. Tests: `test_addon_series_unset_is_identity`,
  `test_addon_series_appends_to_full_slate_and_keeps_sports`,
  `test_addon_series_does_not_disable_league_discovery`.
- `PMUS_WS_SERIES_NEAR_MONEY` = `series:n[,...]`: in `series_slugs()`, keep
  the n markets per event whose mid (from the event payload's
  `bestBidQuote`/`bestAskQuote`, no extra GET) is closest to 0.5; payload
  order kept. Applies to both `PMUS_WS_SERIES` and `PMUS_WS_ADDON_SERIES`.
  Unlisted series are unfiltered (BTC 5m/15m unchanged). Tests:
  `test_near_money_*`, `test_series_unfiltered_without_the_knob`,
  `test_series_filtered_only_for_listed_series`.

### 4.3 Subscription-cap protection

Added rows enter `subscription_plan()` with existing markets. If the total
exceeds `PMUS_WS_MAX_MARKETS`, the plan ranks by activity and could rotate
quiet sports markets out. Live status 18:24Z: `wanted` 80-83. Before step 1
the operator reads `PMUS_WS_MAX_MARKETS` in the dashboard (I did not) and,
if it is below current wanted + 24 + margin, raises it by 24 in the same
change.

### 4.4 Storage budget for coverage (inside the retention plan)

| item | BTC step (24 markets) |
|---|---|
| raw tape | inside the fixed 20 GiB budget. Estimate pro rata to ~84 markets at ~2.4 GB/h raw: +~0.7 GB/h raw, +~0.07 GB/h gzipped. Retention shortens from ~56-60 h to ~45 h; no extra disk |
| md capture | inside the fixed 8 GiB cap (fills sooner, then flat) |
| ledgers / shadow | shadow rows only if these markets pass the shadow funnel; covered by the free-space alarm |
| Railway logs | 0 (do not add to `PMUS_WS_LADDER_MARKETS`) |
| discovery GETs | <= 12 per 300 s cycle |

Gates as in the draft (1 h trial; abort on > +0.3 GB/h compressed raw over
the pre-trial rate, any `PMUS_WS_ALARM`, or free < 8 GiB, now the alarm
threshold). Roll out only after section 2 is live and section 1.2 has
been read.

## 5. Exact changes for approval

Code: this branch's commit (SHA in the PR/issue comment), touching only
`src/pmus_ws_evidence_recorder.py`, the new test file and this document.

Env, step 1 (retention; after the code is deployed):
```
PMUS_WS_RAW_MIN_FREE_BYTES=5368709120
PMUS_WS_FREE_ALARM_BYTES=8589934592
PMUS_WS_DIR_SIZES=1
PMUS_MD_MAX_TOTAL_BYTES=8589934592
```
Env, step 2 (coverage; separate approval, after step 1 is clean for >= 1 h):
```
PMUS_WS_ADDON_SERIES=btc-strike-hourly,btc-range-hourly,btc-strike-daily,btc-range-daily
PMUS_WS_SERIES_NEAR_MONEY=btc-strike-hourly:6,btc-range-hourly:6,btc-strike-daily:6,btc-range-daily:6
PMUS_WS_MAX_MARKETS=<current + 24, only if needed per 4.3>
```
`PMUS_WS_SERIES` and `PMUS_WS_ADDON_LEAGUES` are **not** changed.
Rollback step 2: unset the two (three) variables. Rollback step 1: section 2.5.
