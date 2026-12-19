# Calibration capture in the existing recorder: deployment proposal

STATUS: PROPOSAL ONLY. Nothing has been deployed, no variable has been changed and no service has been created.

## What runs it

The capture runs inside the existing service `pmus-ws-evidence-recorder` (image
`deploy/pmus_ws_recorder/Dockerfile`, entry point `src.pmus_ws_evidence_recorder_enriched`,
which calls `pmus_ws_evidence_recorder.run`). The image is unchanged apart from one line:
`COPY src/md_capture.py`. The recorder has no order path, so the capture sits outside every
trading hot loop. It still never blocks its own receive loop. `offer()` makes one
`put_nowait` call into a bounded queue. When the queue is full, the frame is dropped,
counted, and written to the tape later as a `gap` record with reason `queue_drop`. The
parsing, gzip and disk I/O all run on a daemon thread.

Other images that copy `pmus_ws_evidence_recorder.py` (l5_btc5m_live, l5_pmus_live,
l5_live_probe, l5_window_collector, pmus_ws_book_diag) do NOT copy `md_capture.py`. The
import is guarded, and capture is off unless `PMUS_MD_CAPTURE=1`, so those images keep
their current behaviour.

## Env vars (proposed values)

| var | proposed | default in code |
|---|---|---|
| `PMUS_MD_CAPTURE` | `1` | off |
| `PMUS_MD_ROOT` | unset, which resolves to `/state/pmus-ws/md` | `<PMUS_WS_ROOT>/md` |
| `PMUS_MD_DEPTH` | `50` levels per side (0 = all); `bt`/`at` flag truncation | 50 |
| `PMUS_MD_QUEUE_MAX` | `20000` frames | 20000 |
| `PMUS_MD_FILE_MAX_BYTES` | `67108864` (64 MiB gz per part) | 64 MiB |
| `PMUS_MD_ROTATE_S` | `3600` | 3600 |
| `PMUS_MD_MAX_TOTAL_BYTES` | `8589934592` (8 GiB) | 8 GiB |
| `PMUS_MD_SILENCE_S` | `120` (or `30` if the service only carries BTC5m/15m) | 120 |
| `PMUS_MD_RESNAP_S` | `300` | 300 |

## Storage

The capture uses the existing `/state` volume (50 GB). The raw tape already has a 12 GiB
budget (`sweep_raw_tapes`) and currently uses about 28 GB. The 8 GiB capture budget is
enforced on its own, oldest part first, and leaves about 14 GB of headroom. If a write
fails on a full disk, the sink closes the part, sweeps, retries once and then drops and
counts the record (`write_errors`, `dropped_writes`). It never raises an exception. The
counters appear on every `PMUS_WS_CONN disconnect` line under `md_capture`.

## Expected bytes per hour per market

The sample is 108 real full-depth books for BTC15m (`data/pmus_btc15m_tape`, an average of
24 levels per frame), written through the capture:

* 732 B per book record uncompressed and 37 B gzipped (about 19.6×). Consecutive polled
  books are very similar, so treat the compression ratio as optimistic.
* The authenticated WS rate for one BTC 5m/15m market was 9,371 frames in about 19.5 min,
  roughly 8 frames/s (`analysis/pmus/evidence/OBSERVE_ONLY_20260925T0115Z.md`).
* For one active BTC market, that is about 1.1 MB/h gzipped at the measured ratio and at
  most about 4 MB/h at a pessimistic 5× ratio. Uncompressed it would be about 21 MB/h.
* For sports, gold and silver markets at 0.5 to 2 frames/s, it is about 0.1 to 1 MB/h each.
* For 160 seats, the bound is about 0.2 to 0.6 GB/h in the pessimistic case. The 8 GiB
  budget holds roughly 14 to 40 h at that rate, or several days at the measured ratio.
  After the first day, the real figure is `ls -l /state/pmus-ws/md`.

## Rollout (when authorised)

1. Set `PMUS_MD_CAPTURE=1` on `pmus-ws-evidence-recorder` only.
2. After 1 h, confirm that `md_capture.dropped_queue_full == 0` and `write_errors == 0`, and
   read the parts back with `md_capture.iter_records` / `replay`.
3. Rollback: unset `PMUS_MD_CAPTURE`. The tape under `/state/pmus-ws/md` stays and is
   swept by its own budget only while capture is on.
