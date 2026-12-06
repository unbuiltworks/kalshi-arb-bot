# Recorder BTC5m capture deployment (owner-approved 2026-12-06 ~03:31Z)

- Release branch `release/pmus-ws-recorder-btc5m-a816dd471` pushed from verified bundle (sha256 1c6ba949…d12, `git bundle verify` OK), HEAD a816dd47152fe3a264529d0c5f1b4318a2958d99.
- `pmus-ws-evidence-recorder` (71b6ea99): set `PMUS_WS_ROLLOVER_EXTRA=cpc-btc-updown-5m-:300` (skipDeploys), source switched to the release branch pinned to a816dd471.
- Deployment `7ef06cbd-62f0-497d-a8be-bdd2390d6bde` SUCCESS 03:35:32Z on a816dd471. Rollback: deployment `c66395ee` (0c1b0e44e) or unset the variable.
- 03:36:30Z `PMUS_WS_STATUS.forced_window_subscribe` = [cpc-btc-updown-15m-…-0345z, cpc-btc-updown-5m-…-0335z, …-0340z]; BTC15m still forced.
- 03:40 boundary: 03:40:01.5Z forced set = [15m-0345z, 5m-0340z, 5m-0345z]; first trade + ladder rows for 5m-0340z at 03:40:05.2Z (< 10 s). `error` 0 on status lines; no Traceback.
- Disk 39.64 GB at 03:4xZ (2 h avg 38.86, min 38.09), below the 45 GB rollback threshold; raw tape stays under its 20 GiB budget via the hourly raw_retention sweep. Memory 0.46 GB, CPU 0.15.
- No trading service, volume or cost class changed. Read-only (subscribe/unsubscribe/heartbeat frames, public GET).
