# Recorder calib upload: release, retrieval and rollback plan

Status: **built and tested offline. NOT deployed.** Deploying it, creating the
bucket, and setting any variable each need the owner's explicit approval, in
their own words, for the exact SHA below.

- Code SHA to deploy: **`38ac7c9b692bfcf3162305d1853c8eab338760e5`** (branch `dev/l5-recorder-calib-upload`,
  based on `dev/l5-recorder-calib-export` = `3a492b43` + `42c579d9` docs). Any
  later commit on the branch that only touches this file is equivalent.
- Service: `pmus-ws-evidence-recorder` `71b6ea99-ea6a-4b20-9602-fa873721ed35`
  only (project `50fb7357-...`, environment `f3642d27-...`). Volume
  `pmus-ws-evidence-recorder-volume` at `/state/pmus-ws` (50 GB).
- Currently running: `dev/l5-btc5m-calib-recorder` @ `0e7513b92`.

The data is **private**. It is never committed to any repository, never posted,
and kept outside git working trees. Recorder access is **not** a live-trading
prerequisite and approves no live, armed or money-capable step.

## What the code does

`src/l5_recorder_calib_upload.py`, started from
`pmus_ws_evidence_recorder_enriched.main()`. **OFF unless
`L5_RECORDER_EXPORT_UPLOAD` is set**; unset, `install()` returns before any
thread, file or socket, and the recorder behaves as at `3a492b43`.

- Flag value: `{"start":"2026-12-10T23:00:00Z","end":"2026-12-11T07:00:00Z","kinds":["depth","trades"]}`
  or `2026-12-10T23:00:00Z/2026-12-11T07:00:00Z`. The range must lie inside the
  hard-coded `ALLOWED_WINDOW` (2026-12-10T23:00Z to 2026-12-11T07:00Z). Anything
  else is refused and logged; a new window needs a code change.
- Reuses the export module: `candidate_files()` (only `calib_filename(hour)`,
  realpath inside `<root>/calib`, regular files), `stream_rows()` (O_RDONLY +
  O_NOFOLLOW, 64 KiB reads paced to 2 MB/s, DONTNEED fadvise, read only up to
  the size at open), the same row filter (`kind`, `start <= recv_t < end`), and
  idle I/O priority. It takes none of the recorder's or the Sink's locks. It
  runs in one daemon thread, `l5-calib-upload`.
- One object per kind per hour file:
  `calib-upload/20261210T2300Z_20261211T0700Z/<kind>/btc5m_YYYYMMDD_HH.<kind>.jsonl`
  (9 hour files, including 22Z for rows near the boundary, x 2 kinds = 18).
- Per object: pass 1 hashes the filtered bytes and the source bytes (sha256)
  and counts rows. If the object already exists with that size and
  `x-amz-meta-sha256`, it is skipped. Otherwise pass 2 streams it again into a
  multipart upload. Parts of 8 MiB are held **in memory only**; each part
  carries its payload sha256 in the SigV4 signature, so the server checks it.
  Pass 2 must reproduce pass 1's hashes, or the upload is aborted (one retry,
  then fail closed). After completion, a HEAD checks the size and the sha256
  metadata.
- Then `MANIFEST.json` (each file's key, kind, bytes, sha256, rows, source file,
  source bytes and source sha256, plus totals), then `COMPLETE.json`. On any
  start, if `COMPLETE.json` exists, it logs `complete` and idles: **no repeat
  after restarts**. The marker lives in the bucket. **Nothing is written to the
  volume, and no local state is kept.**
- Refuses to start (and rechecks before every object) unless the volume has
  more than `min_free` (`PMUS_BTC5M_CALIB_MIN_FREE_BYTES`, 5 GiB) **plus 1 GiB**
  free. It waits 5 min between checks, up to 24 times, then fails closed. It
  also refuses if any hour in the range is still open.
- Network errors, 5xx and 429 are retried 5 times with backoff
  (2, 4, 8, 16, 32 s). After that it logs `failed` and stops. The recorder is
  never affected.
- Stdlib only: SigV4 is done by hand with hashlib and hmac, and checked against
  the AWS documented test vector. Credentials are never logged. Errors carry
  only the operation and the HTTP status or exception type.
- Audit lines: `L5_RECORDER_UPLOAD {"event": start|object|retry|retry_object|refused_low_free|refused|failed|complete, ...}`.

Also fixed in this branch: **`deploy/pmus_ws_recorder/Dockerfile` copies
modules one by one and did not copy `src/l5_recorder_calib_export.py`**, which
the status server imports unconditionally since `3a492b43`. Deploying
`3a492b43` as built would have failed that import when the status server
started. The Dockerfile now copies both new modules. The export test that
checked the root `Dockerfile` now also checks the recorder Dockerfile. The
service's watch patterns do not list the two new files. That only affects
auto-deploy triggers, so leave them as they are, and deploy by SHA.

## Variables (names only; values are never shown, logged or committed)

| Variable | Set by | Notes |
|---|---|---|
| `L5_RECORDER_EXPORT_UPLOAD` | owner | the range above; unset after completion |
| `L5_UPLOAD_S3_ENDPOINT` | owner | bucket endpoint (Railway: `https://t3.storageapi.dev`) |
| `L5_UPLOAD_S3_BUCKET` | owner | the dedicated bucket's name |
| `L5_UPLOAD_S3_ACCESS_KEY_ID` | owner | secret |
| `L5_UPLOAD_S3_SECRET_ACCESS_KEY` | owner | secret |
| `L5_UPLOAD_S3_REGION` | owner | `auto` for Railway (the default) |
| `L5_UPLOAD_S3_URL_STYLE` | optional | `virtual` (default; Railway uses virtual-hosted URLs) |
| `L5_RECORDER_EXPORT_TOKEN` | owner | **unset it** with this deploy: the HTTP export is no longer needed. Its code stays, disabled while the token is unset (bare 404, unchanged server). |

Set these on the recorder service only. Prefer literal values over variable
references, so no other service is given the bucket credentials.

## Volume health (read-only findings, 2026-12-12)

From the code and the recorder logs (deployment `43300f01`, running `0e7513b92`):

- The volume is 48.9 GB usable. At 04:00Z on 12-12, 42.6 GB was used and
  6.3 GB free. The low point was 3.3 GB free at 21:59Z on 12-11.
- **Raw WS tape** (`raw/pmus_ws_*.jsonl[.gz]`): `PMUS_WS_RAW_MAX_BYTES` is set
  to 20 GiB (21,474,836,480), and the tape held 17.5 to 21.0 GB, close to the
  budget. Gzip is on (`PMUS_WS_RAW_GZIP`): 36 parts compressed, 50.9 GB down to
  4.6 GB. The sweep deletes the oldest raw parts only when the tape is over
  budget. `PMUS_WS_RAW_MIN_FREE_BYTES` is **not set**, so the raw sweep never
  reacts to low volume free space. While a part is being gzipped, the plain
  part and the .gz both exist, which causes temporary dips.
- **md capture** (`md/md_*.jsonl.gz`, `PMUS_MD_CAPTURE`): its own budget,
  `PMUS_MD_MAX_TOTAL_BYTES` (default 8 GiB). Its sweep deletes only md parts.
- **calib** (`calib/btc5m_*.jsonl`): 0.61 GB at 04:39Z, under its 2 GiB
  budget. **The calib Sink never deletes anything.** When over budget or under
  `min_free` it refuses and counts (`refused` 753,809). Neither the raw sweep
  nor the md sweep touches `calib/`. Nothing in the code unlinks calib files,
  and no delete log mentions calib since this deployment started (12-10 16:00Z).
  There was also no restart: one deployment throughout, so the cumulative calib
  `bytes` counter is continuous.
- The rest, about 13 to 16 GB (state documents, ledgers, series and evidence
  files), has no sweep. Turn on `PMUS_WS_DIR_SIZES=1` for one hour to measure
  it exactly. It is read-only and adds per-directory sizes to the hourly
  retention row.
- **The window's files are present and within retention.** Calib `bytes` rose
  from 177.87 MB at 23:00:42Z to 347.36 MB at 07:01:05Z (+169.5 MB), and
  `written` from 522,498 to 1,171,917 (+649,419 rows). `refused` stayed 0
  throughout, so the window is complete. The first refusals came around midday
  on 12-11, after the window.
- The upload reads only `calib/`. That directory has no deleter, and the
  window's hours are long closed, so the upload never reads anything that is
  being deleted or written.

**Recommended fix** (separate owner decision, not part of this deploy): set
`PMUS_WS_RAW_MIN_FREE_BYTES` to about 7 GiB, so the raw sweep frees old raw
parts before calib reaches its 5 GiB floor. First run it with
`PMUS_WS_RAW_SWEEP_DRY_RUN=1`, which is already present, and read the
`would_delete` output. Alternatively, lower `PMUS_WS_RAW_MAX_BYTES` from 20 GiB
to 16 GiB. Gzip already keeps more hours within the budget. The other option is
to grow the volume from 50 GB to 100 GB. That is the least intrusive for
evidence, but Railway volume resizes need a redeploy and cost disk money.
Either way, calib keeps its non-deleting, refuse-below-floor policy.

## Cost estimate

- Data: the window's calib files total about 170 MB (all row kinds). The
  depth and trades objects are a subset, at most about 0.17 GB.
- Bucket storage: $0.015 per GB-month, so about $0.003 per month. With
  deletion within days, effectively $0.
- Bucket egress and S3 operations (downloads, presigned URLs): free.
- Service egress for the upload from the recorder: $0.05/GB x 0.17 GB, about
  $0.01.
- Volume reads: 2 kinds x 2 passes x about 0.17 GB, about 0.7 GB at 2 MB/s, so
  about 6 to 7 minutes of paced, idle-priority reads.
- **Total: under $0.05.**

## Preconditions (all required)

1. The owner approves this exact SHA, the bucket creation and the variables,
   in their own words.
2. Free space is above **6 GiB** (5 GiB calib floor + 1 GiB margin), and
   `refused` in `PMUS_BTC5M_CALIB_STATUS` is not rising over the last 10 min.
   If free space is below that, fix volume health first; the code would wait
   and then refuse anyway.
3. No other deploy or redeploy runs at the same time on the lane, the watchdog
   or any other service.
4. The recorder watchdog is healthy, `/freshness` answers, and the newest calib
   hour file is growing.

## Steps

1. **Bucket (owner-approved).** Create one dedicated private bucket, e.g.
   `l5-calib-upload`, in the same project and region (us-east4). Do not reuse
   it for anything else. Credentials for that bucket are the narrowest scope
   Railway offers.
2. **Variables.** On the recorder only, set the `L5_UPLOAD_S3_*` values from
   the bucket's Credentials tab, set `L5_RECORDER_EXPORT_UPLOAD` to the range
   above, and **unset `L5_RECORDER_EXPORT_TOKEN`**. Stage all of them so the
   deploy in step 3 is the only restart.
3. **Deploy `38ac7c9b692bfcf3162305d1853c8eab338760e5` to the recorder alone.**
4. **Monitor** for at least 15 min, and until complete:
   - `PMUS_WS_STATUS {"status_http":"serving"...}` after the start;
   - `PMUS_BTC5M_CALIB_STATUS` every 60 s: `written` and `bytes` rising,
     `refused` not rising faster than before, `free_bytes` steady (the upload
     writes nothing);
   - the current `calib/btc5m_YYYYMMDD_HH.jsonl` keeps growing, and the raw
     tape `raw_retention` rows are unchanged in form;
   - `L5_RECORDER_UPLOAD`: one `start` line, 18 `object` lines, then
     `complete` with `objects: 18`, `total_bytes`, `total_rows` and
     `manifest_sha256`. `retry` lines are acceptable. `failed` or `refused`
     means stop and read the `why`.
5. **Completion.** After `complete`, the thread idles and logs `complete` once
   an hour. Record the `manifest_sha256`.
6. **Unset the flag.** Unset `L5_RECORDER_EXPORT_UPLOAD` and the four
   `L5_UPLOAD_S3_*` credentials. That takes effect on the next deploy or
   restart. Restarting meanwhile is harmless: the marker makes it idle.
   Coordinate that restart with the lane; do not force it just for this.
7. **Retrieval (owner, private).** Either generate presigned GET URLs for the
   20 objects (short expiry, e.g. 1 h), or use the bucket credentials once from
   a private machine:
   `aws s3 cp --recursive s3://<bucket>/calib-upload/20261210T2300Z_20261211T0700Z/ ./calib_dl --endpoint-url https://t3.storageapi.dev`.
   Keep `./calib_dl` outside any git working tree.
8. **Verify:** `python3 -I scripts/verify_calib_download.py ./calib_dl`.
   Exit 0 means every file's bytes, sha256 and row count match the manifest,
   and every row is of the right kind and inside the range. Check that the
   sha256 of `MANIFEST.json` equals the logged `manifest_sha256`.
9. **Credential reset.** Reset the bucket credentials straight after retrieval
   (Railway Credentials tab, or `railway bucket credentials` reset). That
   invalidates anything the recorder or the retrieval machine held.
10. **Bucket deletion** (owner), once the download is verified and backed up
    privately.

## Rollback

- Fastest: unset `L5_RECORDER_EXPORT_UPLOAD`. On the next start the mode does
  nothing.
- Full: redeploy `0e7513b92b190d61b73630234e40d40989ead75f`
  (`dev/l5-btc5m-calib-recorder`). Verify with step 4's recording checks.

## Tests

- New: `tests/test_l5_recorder_calib_upload.py`. It uses a local fake S3
  server, which checks the credential scope and the per-request payload
  sha256. It covers:
  - flag-off is a no-op and the export stream stays byte-identical;
  - ranges outside the window, bad kinds, keys or timezones, and missing
    variables are refused;
  - the SigV4 AWS test vector;
  - integrity of every object and the manifest, plus the verifier script,
    including detecting a tampered file;
  - multipart with several parts;
  - restart idempotency, including a restart after a partial failure, which
    skips the objects already uploaded;
  - an existing object with the wrong checksum is re-uploaded;
  - a checksum mismatch is retried once, then refused, with the multipart
    upload aborted and no marker written;
  - a network failure is retried with backoff (2/4/8/16/32 s), then fails
    closed;
  - low free space, and an open hour, are refused;
  - credentials never appear in stdout or stderr;
  - the data-dir tree is unchanged byte for byte;
  - a simulated calib writer keeps writing during a paced upload, with no gap
    over 0.25 s;
  - the install thread completes and then idles;
  - the Dockerfile copies both modules.
- Regression: the recorder and calib suites give 321 passed at `3a492b43` and 350 passed here (321 + 29 new). The Dockerfile-checking suites (`test_l5_live_book_feed`, `test_l5_shadow_policy_eval`) give 151 passed on both.

## Note on EXPORT_RELEASE.md

The host placeholder there was wrong. The recorder has no public domain. Its
status port is reachable only on the private network at
`pmus-ws-evidence-recorder.railway.internal:<port>` (port = `PMUS_WS_STATUS_PORT`, else `PORT`, else the code default) over plain
HTTP, from another service in the same project and environment. With this plan
that endpoint is not needed, and the token is unset.
