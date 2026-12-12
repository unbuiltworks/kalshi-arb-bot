# Recorder calib export: release and rollback plan

Status: **built and tested offline. NOT deployed.** Deploying needs the owner's
explicit approval for the exact SHA below.

- Code SHA to deploy: `3a492b4351122e61b6004e41bd019d8f5c32de7c`
  (branch `dev/l5-recorder-calib-export`, based on `0e7513b92`, which the
  recorder runs now). The commit that adds this file only adds documentation, so
  deploying the branch head is equivalent.
- Service: recorder `71b6ea99-ea6a-4b20-9602-fa873721ed35`
  (project `50fb7357-...`, environment `f3642d27-...`).

## What it adds

`GET /calib-export?kind=depth|trades&start=<ISO UTC>&end=<ISO UTC>[&market=<slug>]`
on the recorder's existing status port.

- Header `Authorization: Bearer <token>`. The token is compared in constant time
  (`hmac.compare_digest`) and is never logged.
- Optional `Accept-Encoding: gzip` turns on gzip compression on the fly.
- 200: `application/x-ndjson`, sent chunked. The body holds the recorder's own
  rows, byte for byte: `kind` is `depth` or `trade`, and `recv_t` falls in
  [start, end). A complete response ends with the terminating zero chunk. A
  response cut by the timeout has no terminating chunk, so curl reports a
  transfer error.
- 400: bad parameter, an unknown parameter, start or end not in UTC,
  end <= start, or a range longer than 12 h. 401: missing or wrong token.
  404: the export is disabled. 429: another export is already running.
- Files are chosen only through `calib_filename(hour)`, for the hours the range
  covers. Each file is realpath-checked to sit inside `<PMUS_WS_ROOT>/calib` and
  opened O_RDONLY. No archive, temp file or copy is made.
- Limits: reads of at most 2 MB/s, in 64 KiB chunks, sleeping between chunks.
  The export thread uses idle I/O priority (best effort), DONTNEED fadvise, and
  a 15 min deadline. While the export is on, the status server becomes threaded,
  so an export never blocks `/freshness` or `/status`.
- Audit: one `L5_RECORDER_EXPORT {...}` log line per request, carrying the
  range, market, status, files, bytes read and sent, rows, gzip, complete and
  duration. It never contains the token.
- **New variable `L5_RECORDER_EXPORT_TOKEN`.** The owner sets the value as a
  Railway secret. It is never shown, logged, pasted into chat or committed.
  Unset or empty: the endpoint returns a bare 404 and the server is the
  unchanged single-threaded server. Behaviour is identical to `0e7513b92`.

Recorder format, storage paths, rotation and retention are unchanged. The only
change in the calib module is that the filename rule moved into
`calib_filename()`, and it produces identical names.

## Preconditions (all required)

1. The owner approves this exact SHA in their own words.
2. The recorder volume has at least **5 GiB** free (the calib floor; it was
   about 7.9 GB). If it has less, do not deploy.
3. No other deploy or redeploy runs at the same time on the lane, the watchdog
   or any other service. Deploy the recorder alone.
4. `PMUS_BTC5M_CALIB_STATUS` currently shows `refused: 0`, and the newest
   calib hour file is growing.

## Deploy steps

1. Set `L5_RECORDER_EXPORT_TOKEN` on the recorder service as a secret (owner
   only). It can also stay unset for a no-op deploy first.
2. Deploy `3a492b43...` to the recorder service only.
3. Verify recording continues, over at least 10 minutes:
   - the recorder logs `PMUS_WS_STATUS {"status_http":"serving"...}`;
   - `PMUS_BTC5M_CALIB_STATUS` lines appear every 60 s, `refused` stays 0,
     `written` and `bytes` rise, and `free_bytes` stays at or above 5 GiB;
   - the current `calib/btc5m_YYYYMMDD_HH.jsonl` keeps growing;
   - `/freshness` still answers for the lane.
4. Run one export (below). Recheck step 3 while it runs and afterwards, and
   confirm exactly one `L5_RECORDER_EXPORT` line with `complete: true`.

## Export command (2026-12-10 23:00Z to 2026-12-11 07:00Z)

The token comes from a local environment variable. Never put it on the command
line itself, and never put it in shell history.

```sh
# export L5_RECORDER_EXPORT_TOKEN=... (set locally from the secret store; not echoed)
for kind in depth trades; do
  curl --fail --silent --show-error --compressed \
    -H @<(printf 'Authorization: Bearer %s\n' "$L5_RECORDER_EXPORT_TOKEN") \
    "http://<recorder-host>/calib-export?kind=${kind}&start=2026-12-10T23:00:00Z&end=2026-12-11T07:00:00Z" \
    -o "calib_${kind}_20261210T23_20261211T07.jsonl" || echo "INCOMPLETE ${kind}"
done
```

Run the two kinds one after the other: a second export at the same time gets a
429. At 2 MB/s, 8 h of data takes a few minutes. Treat a curl error as an
incomplete file and rerun the request. `<recorder-host>` is NOT a public URL:
the recorder has no public domain. It is the private hostname
`pmus-ws-evidence-recorder.railway.internal:<port>` (port =
`PMUS_WS_STATUS_PORT`, else `PORT`, else the code default), over plain
`http://`, reachable only from another service in the same project and
environment. This change adds no new domain. Superseded by the bucket upload
in `UPLOAD_RELEASE.md`; unset `L5_RECORDER_EXPORT_TOKEN`.

## Rollback

- Fastest: unset (or empty) `L5_RECORDER_EXPORT_TOKEN`. On the next start the
  endpoint is disabled and behaviour matches `0e7513b92`.
- Full: redeploy `0e7513b92b190d61b73630234e40d40989ead75f`.

Either way, verify with step 3 above.

## Data handling

- The recorder data is **private**. Exported files must not be committed to
  this repository or any other, or posted anywhere. Keep them outside git
  working trees, or in ignored paths.
- Recorder access is **NOT a prerequisite for live trading**, and does not
  approve any live, armed or money-capable step.

## Tests

- New: `tests/test_l5_recorder_calib_export.py`, 33 passed. It covers missing
  or wrong token, constant-time compare, traversal and encoded paths, symlink
  escape, parameter validation, oversized range, the 429 limit, rate pacing,
  timeout truncation, gzip, byte-identical rows, flag-off parity (bare 404 and
  the unchanged server class), Sink output unchanged, Dockerfile `COPY src/`,
  the data-dir snapshot unchanged during an export, and a simulated writer that
  keeps writing during an export with no stall over 0.25 s.
- Regression: the recorder and calib suites give 213 passed, 1 xfailed.
