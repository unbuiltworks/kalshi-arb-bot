# Recorder BTC5m event-tape capture: disarmed package (6 Dec 2026)

> **NOT AUTHORIZED. Owner approval is required before deployment.** Read-only service; no trading path.

## Why
- Our BTC5m live windows have **no event-level book + trade tape**. `pmus-ws-evidence-recorder` forces only the BTC15m window (via `PMUS_WS_ROLLOVER_*`); the PMUS API has no public trade history; PMData's free tier serves only data older than 3 weeks.
- Every queue/fill benchmark (HftBacktest), microprice/OFI test and completion-gate validation on *our own* BTC5m orders needs that tape. Capturing it costs two recorder seats and no new service.

## Change
| Item | Value |
|---|---|
| RC commit | **`a816dd47152fe3a264529d0c5f1b4318a2958d99`** (local branch `l5-recorder-btc5m`, 1 commit on the deployed `0c1b0e44ead889e252b1f1ea53ea876b6f2d5f77`) |
| Diff | `src/pmus_ws_evidence_recorder.py` (new `PMUS_WS_ROLLOVER_EXTRA`, `rollover_extra()`, multi-series `next_window_boundary` / `rolling_window_slugs`); `tests/test_pmus_ws_rollover_extra.py` (7 new) |
| Behaviour | `PMUS_WS_ROLLOVER_EXTRA="cpc-btc-updown-5m-:300"` forces the live BTC5m window + the next one into the protected subscription set and resubscribes at each 5-minute boundary. Unset / empty / malformed → nothing added (byte-identical behaviour). Callers passing an explicit `period_s` are unchanged. At most 4 extra series. |
| Bundle | `reports/evidence/recorder_btc5m_20261206/l5-recorder-btc5m.bundle`, sha256 `1c6ba949b7233ded6fcda71b053a83e4cc0ace92d7055d413933e21c38324d12` (requires `0c1b0e44e`) |
| Patch | `reports/evidence/recorder_btc5m_20261206/l5-recorder-btc5m-a816dd471.patch`, sha256 `13ef180409815533e73a38d139dfed508c662d743182bff5b11b12d7305f923c` |

## Tests
- New: 7/7 pass. Recorder-related suites: 147 passed.
- Full suite RC: 19 failed / 11548 passed / 14 errors. Base `0c1b0e44e`: 19 failed / 11540 passed / 15 errors. Failure sets identical except one base-only error (`test_boundary_transition::test_activation_is_durable_and_one_shot`, flaky). +8 passes = 7 new tests + that test. Logs in the evidence directory.

## Resources
- Seats: +2 protected (live + next BTC5m window). With `PMUS_WS_MAX_MARKETS=64`, sports/esports lose at most 2 seats.
- Disk: the raw tape stays under its **20 GiB budget** (hourly `raw_retention` sweep), so the projected plateau (~40.8 GB of 50 GB) and the 45 GB rollback threshold are unchanged; only tape retention depth shortens slightly.
- Resubscription cadence: the recorder already rediscovers every 300 s; boundaries now fall on every 5-minute mark.
- No trading service, variable or volume changes. No cost class change.

## Deployment steps (WRITTEN ONLY, NOT RUN)
1. Push `release/pmus-ws-recorder-btc5m-a816dd471` from the bundle (rev must print `a816dd471…`).
2. On `pmus-ws-evidence-recorder` (71b6ea99): set `PMUS_WS_ROLLOVER_EXTRA=cpc-btc-updown-5m-:300`; switch the source to the release branch, pinned to `a816dd471…`; deploy once (redeploy the snapshot if watch patterns skip it).
3. Verify within 15 min: SUCCESS on `a816dd471`; `forced_window_subscribe` lists the current `cpc-btc-updown-5m-…` slug; book and trade frames arrive for it within 10 s of each 5-minute boundary; BTC15m still forced; `PMUS_WS_STATUS` 0 errors; disk unchanged trend.
4. Rollback: unset `PMUS_WS_ROLLOVER_EXTRA` (code is inert without it) or roll back to deployment `c66395ee`.
