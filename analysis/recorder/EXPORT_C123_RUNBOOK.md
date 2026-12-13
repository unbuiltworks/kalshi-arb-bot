# Export of campaigns 1-3: recorder runbook (branch dev/l5-recorder-export-c123)

Owner approval (2026-12-13, quoted in the session): the recorder export plan,
the code change and **one** recorder redeploy after Campaign 3 closes; reuse
the previous private bucket; preserve all recorder data; export all three
campaigns including the final completed hour. Do not interrupt Campaign 3,
restart trading services, delete recordings or increase storage capacity.

This runbook only lists steps. Run them in the main session after Campaign 3
has closed. Do not start them before then.

## 0. What the code does

The branch is based on **0e7513b92**, the commit live recorder deployment
bb20df83 runs (Railway deployment meta, checked read-only 2026-12-13). The
only behavioural change from 0e7513b92 is the guarded call
`calib_upload.install()` in `src/pmus_ws_evidence_recorder_enriched.py` (plus
a `COPY` line in the Dockerfile).

- **`L5_RECORDER_EXPORT_UPLOAD` unset or empty:** `install()` returns `None`.
  It starts no thread, opens no socket and reads no file, so the recorder
  behaves exactly as 0e7513b92. Calib capture, md_capture and the status
  server are unchanged. There is no export HTTP endpoint on this branch.
- **Variable set:** one daemon thread uploads the window once and then idles.
  - Sources are opened `O_RDONLY|O_NOFOLLOW` and read only up to their size at
    open, paced to 2 MB/s for the hash pass and 1 MB/s for the md filter pass,
    using idle I/O priority.
  - The thread never writes, moves or deletes anything on the volume.
  - A failure is logged as `L5_RECORDER_UPLOAD {"event":"failed"}` and the
    thread stops. Recording is not affected.
- **Objects**, under `recorder-export/<start>_<end>/`:
  - `calib/btc5m_YYYYMMDD_HH.jsonl`: every calib row, all kinds, with
    `start <= recv_t < end`, lines unmodified.
  - `md/md_<open>_<pid>_<n>.jsonl.gz`: every md_capture record with
    `start <= rw < end`, lines unmodified, gzip. This covers book records at
    full captured depth, trades (px, qty, side, id, xt, rw), gap, resnap and
    session records.
  - `<key>.stats.json` for each object, then `MANIFEST.json`, then
    `COMPLETE.json`.
  - The manifest lists, per object: key, bytes, sha256, records, source file,
    source sha256 and bytes, and per hour the record counts by kind,
    first/last receive and exchange times, and gap and resnap markers. It also
    has a merged `by_hour` table per source.
- **Idempotent.** On restart, an existing `COMPLETE.json` means nothing is
  redone. An object is skipped when its metadata shows the same window and
  the same source sha256 and its stats sidecar matches. A source that changes
  between the two passes is aborted and retried.
- **Window validation.** Any of these refuses the upload, and nothing is read:
  - start or end is not a whole UTC hour;
  - the span is more than 48 h;
  - start is after 2026-12-12T19:00Z or before 2026-12-10T00:00Z;
  - end is later than (now − 120 s) rounded down to the hour, meaning the hour
    is still open.

## 1. Bucket: reuse the existing private bucket

A read-only `describe-environment` of project 50fb7357, environment
production, lists exactly one bucket:

| name | id | region |
|---|---|---|
| `l5-calib-export-tmp` | `4af9b762-10e9-44b7-90c6-94f303a68655` | iad |

This is the bucket created for the earlier upload. Reuse it: do not create
another one. The new prefix `recorder-export/` does not collide with the old
`calib-upload/` prefix. No credentials were fetched while preparing this
runbook.

## 2. Variables (recorder service 71b6ea99 only; names only)

Before setting anything, check which of these names are already set on the
recorder. Deployment 739f7d38 (38ac7c9b) used the same names. A leftover old
window value is refused by the new code ("does_not_cover_required_start"),
but replace it anyway.

| name | value source |
|---|---|
| `L5_RECORDER_EXPORT_UPLOAD` | `<start>/<end>`, e.g. `2026-12-12T19:00:00Z/<end>` |
| `L5_UPLOAD_S3_ENDPOINT` | bucket Credentials tab (endpoint) |
| `L5_UPLOAD_S3_BUCKET` | bucket Credentials tab (the S3 bucket name, not the display name) |
| `L5_UPLOAD_S3_ACCESS_KEY_ID` | bucket Credentials tab |
| `L5_UPLOAD_S3_SECRET_ACCESS_KEY` | bucket Credentials tab |
| `L5_UPLOAD_S3_REGION` | optional, default `auto` |
| `L5_UPLOAD_S3_URL_STYLE` | optional, default `virtual` (Railway) |

Choosing `<end>`:
- Use the first whole hour after the last Campaign 3 window closes. For
  example, if the last window ends at 05:00Z, `end` is `2026-12-13T05:00:00Z`;
  if it ends at 05:05Z, `end` is `06:00:00Z`.
- Deploy only after `end + 2 min`. Otherwise the thread refuses with
  `range_not_closed` and a second restart would be needed.
- If the start of campaign 1 is not exactly 19:00Z, set `start` to the hour
  containing it, and never later than 19:00Z.

Set the variables with **skipDeploys = true**, then do exactly one deploy
(step 3), so that only one restart happens.

## 3. The single redeploy

The service tracks branch `dev/l5-btc5m-calib-recorder`. Deploy **this
branch's exact SHA** (see the commit hash reported in the handoff) to service
71b6ea99 / environment f3642d27, using a deployment pinned to that commit.
Do not change the tracked branch of any other service.

The restart leaves a recording gap of about 30 s. It falls after the export
window, so the export is complete regardless.

## 4. Health checks after the deploy (logs, read-only)

- **Deployment.** It reaches SUCCESS. `meta.commitHash` equals the branch SHA.
- **`PMUS_BTC5M_CALIB_STATUS`.**
  - `written` grows every minute and `refused` stays 0.
  - `bytes` grows by about 0.45 MB/min.
  - `free_bytes` stays above `min_free`.
- **`PMUS_WS_SUB ... md_capture`.**
  - `written` grows.
  - `write_errors`, `dropped_writes`, `dropped_queue_full` and
    `writer_errors` all stay 0.
  - `deleted_parts` stays 0.
- **`L5_RECORDER_UPLOAD`.**
  - It starts with `start` and the expected number of `files`.
  - One `object` line follows per source file, with `decode_error` null. The
    newest md part can show `gz_tail_truncated: true` in the manifest, which
    is expected for a part still being written.
  - It ends with `complete`, plus `objects`, `total_bytes` and
    `manifest_sha256`.
  - No `refused` or `failed` line appears.
- **Duration.** For about 0.3 GB of calib and about 0.5-1.5 GB of md, expect
  about 20-60 min.

## 5. Credentials off; second restart or not

1. Once `complete` is logged, unset `L5_RECORDER_EXPORT_UPLOAD` and all
   `L5_UPLOAD_S3_*` on the recorder with **skipDeploys = true**.
2. The running process keeps its environment, but its thread is already idle
   after `complete`. It retries nothing and makes no further requests.
3. **No second restart is needed.** The next natural deploy starts with the
   variable unset, so `install()` is a no-op, which is identical to
   0e7513b92. The code path stays in the image but is dormant.
4. Restart only if the owner wants the credentials out of the running
   process's memory sooner than the next natural deploy. That would be a
   second restart and needs a separate approval.
5. Reset the bucket credentials (Credentials tab) straight after retrieval
   (step 6). This also invalidates any copy of them in memory.

## 6. Retrieval and verification (local, private)

Download the prefix with the bucket credentials into an empty private
directory outside git:

```
aws s3 cp --recursive s3://<bucket>/recorder-export/<start>_<end>/ ./c123_dl \
    --endpoint-url <endpoint>
python3 -I scripts/verify_calib_download.py ./c123_dl \
    --campaign c1=<c1_start>/<c1_end> \
    --campaign c2=<c2_start>/<c2_end> \
    --campaign c3=<c3_start>/<c3_end>
```

The verifier checks:
- `COMPLETE.json` against the `MANIFEST.json` sha256;
- per object: bytes, sha256, record count and per-hour counts, every record
  inside the window, and no decode error;
- every hour has calib and md records;
- md receive-time holes longer than 180 s (`--gap-s`) must be covered by a
  recorded gap marker, otherwise they are reported as `unexplained gap`;
- each campaign lies inside the window, every hour of it has data, and no
  unexplained gap falls inside it.

It exits 0 only if all of these pass. The `*.stats.json` sidecars are not
needed for verification.

## 7. Fill analysis (offline, read-only)

```
git show 5f130548:src/l5_maker_fill_scaling.py > /tmp/<private>/l5_maker_fill_scaling.py   # or check out dev/l5-depth-collector @ 5f130548
python3 src/l5_maker_fill_scaling.py --root ./c123_dl/md \
    --market <slug> [--market <slug> ...] --every-s 15 --horizon-s 60
```

Run it from a checkout of dev/l5-depth-collector @ 5f130548, because it
imports `src.md_capture`. The md objects keep the original part names
(`md_*.jsonl.gz`), so `md_capture.replay` reads them directly. Take the
lane quotes from deployments 337ff00e and 1b63c04a. The output is labelled
HYPOTHETICAL, not fills, not P&L.

## 8. Additional cost (estimate)

Sources: Railway docs (fetched 2026-12-13) and recorder logs.

- **Prices.** Bucket storage is $0.015 per GB-month. Bucket egress and API
  calls are free. Service egress, which includes uploads from the recorder to
  the bucket, is $0.05/GB.
- **Calib size.** 916.8 MB at 12-12 19:08Z and 1122.8 MB at 12-13 02:23Z,
  about 28 MB/h. Over about 10-11 h that is about 0.3 GB.
- **md size.** md_capture writes about 450k records/h with 0 parts deleted.
  It has no byte counter, so the assumption is 50-150 MB/h compressed, about
  0.5-1.5 GB. The hard upper bound is the 8 GiB md budget.

| item | estimate |
|---|---|
| upload (service egress), 0.8-1.8 GB | $0.04-0.09 (upper bound 8.5 GB: $0.43) |
| storage, ~2 GB for one month | ~$0.03 per month (delete the prefix after backup to stop it) |
| retrieval download | $0 (bucket egress free) |
| compute: idle-priority thread for under 1 h at a fraction of a vCPU; parts held in memory (8 MiB) | under $0.05 |
| **total** | **about $0.10-0.20 one-off (upper bound under $0.60)** |

No volume growth: nothing is written to the volume.
