# Storage estimate — BTC5m calibration capture

Current recorder (get-service-metrics, 72h to 2026-12-10T14Z): volume 50 GB,
disk used 26.3–41.2 GB (now 37.4 GB). Net growth is at most ~5 GB/day before
the raw-tape sweeps (`PMUS_WS_RAW_MAX_BYTES`) cut it back. Headroom now is about 12.6 GB.

New rows (uncompressed, compact JSON):
| row | rate | ~bytes | /day |
|---|---|---|---|
| index | 1/s | 110 | 9.5 MB |
| model | 1/s while a window is live | 200 | 17 MB |
| clock | 1/30 s | 110 | 0.3 MB |
| strike + settle | 288 windows | 600 | 0.2 MB |
| depth (top-5, on change) | ≤2 live slugs × ≤5 changes/s (upper bound) | 450 | ≤390 MB |
| public trades | ~1–5k/day | 200 | ≤1 MB |
| **total** | | | **~30 MB/day floor, ≤420 MB/day upper bound** |

Guards: the capture has its own budget, `PMUS_BTC5M_CALIB_MAX_BYTES`
(default 2 GiB, about 5 days at the upper bound or about 60 days at the
floor). It also has a floor: no writes while the volume has less than
`PMUS_BTC5M_CALIB_MIN_FREE_BYTES` free (default 5 GiB). When either limit
is hit, it refuses to write and counts the refusal. It never deletes,
and it never touches `raw/`. The recorder's own sweep deletes only
`raw/pmus_ws_*`, so calib files are outside it. Retention proposal: copy
off and prune `calib/` by hand after each interim or final analysis
(keep ≤14 days on the volume). Automatic pruning is not added, so that
no new delete path exists. At its worst, the capture uses 2 GiB of the
12.6 GB headroom and stops before the volume has less than 5 GiB free.
The recorder's raw tape keeps its own budget and floor.
