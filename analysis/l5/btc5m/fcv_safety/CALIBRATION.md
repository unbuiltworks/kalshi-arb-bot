# BTC5m replay calibration: cancel fix, recorder alignment, residual uncertainty

OFFLINE. MODELLED. No orders, no deploys, no variable reads. Nothing here is a fill or realized P&L.
Date 2026-12-12. Inputs: the 61 positive-campaign windows of `RESULT.md` section 3
(larger24, acab24, fcvab24; 2026-12-10 23:25Z to 2026-12-11 07:45Z), sanitized STEP tapes,
venue outcomes (61/61 agree with own oracle).

## 1. Full-suite comparison (clean, one worktree with data/, basetemp deleted between runs)

| tree | failed | errors | passed |
|---|---|---|---|
| bd3bfbe97 | 29 | 14 | 26294 |
| dev/l5-btc5m-fcv-safety @ cfc9c68c7 | 29 | 14 | 26311 |

Failing ids are identical (diff empty): **0 new failures**. The 14 errors are all setup errors in
`tests/test_pmus_status_live_handoff.py` (`_LIVE_STATUS` attribute missing) on both trees. The 29
pre-existing failures are in 17 files (gemini runner/canary, pmus_auth, late_favorite call path,
image-closure, lane_a, r1 lineage, and others); none are in BTC5m accumulation or replay code.

## 2. Logged-cancel bug (component 1 of the bias decomposition): fixed

Root cause: `src/l5_btc5m_capacity_report.sanitize()` replaced `placed[3]` (and `fills[3]`) with an
`oid-` hash but left `STEP.cancelled` as raw venue ids. In the raw lane log the two are the SAME
venue id (verified on a raw slice: `placed[0][3]` at one step equals `cancelled[0]` on the next).
So in sanitized tapes `rest.pop(venue_id)` never matched and every cancelled order rested to
window end and filled phantomly.

Fix (branch `dev/l5-btc5m-accum-controller`):
- `order_token()` (idempotent on `oid-` tokens) exported from `capacity_report`; `sanitize()` now
  tokenizes `cancelled` identically (also stops raw venue ids reaching new fixtures).
- `replay_eval.py`, `attrib_eval.py`, `heldout_eval.py` key both placements and cancels through
  `order_token`, so raw logs, new fixtures and older fixtures (raw `cancelled`) all match.
- `tests/test_l5_btc5m_replay_cancel_ids.py` (fails before, passes after).

Not changed: pre-existing committed evidence files under `analysis/l5/btc5m/evidence/` still hold
raw venue ids in `cancelled`; flagged, not rewritten here.

## 3. Replay gap before and after (replay_eval `base`, same 61 windows)

| | conservative $ | $/window | neutral $ | $/window |
|---|---|---|---|---|
| replay before fix | -1.7101 | -0.0280 | -1.5554 | -0.0255 |
| replay after fix | -0.9016 | -0.0148 | -0.7951 | -0.0130 |
| live tape | +0.1772 | +0.0029 | +0.1772 | +0.0029 |
| **gap before** | **-1.8873** | **-0.0309** | -1.7326 | -0.0284 |
| **gap after** | **-1.0788** | **-0.0177** | -0.9723 | -0.0159 |

The exact-id fix recovers +0.8085, more than the -0.6230 that `RESULT.md` attributed with the
"oldest unfilled order" rule; the declared attribution rule therefore under-stated component 1
and over-stated the residual (RESULT.md quoted -0.0207/window after the fix; the exact figure is
-0.0177). **Replay still has no parity with live** and no blanket correction is applied.

## 4. Recorder alignment (finer than 5 s events)

Existing recorder (no new recorder built): service `pmus-ws-evidence-recorder`
(71b6ea99), deployed 2026-12-10 16:00Z from `dev/l5-btc5m-calib-recorder` @ 0e7513b92, with the
BTC5m calibration capture `src/pmus_btc5m_calib_capture.py` (writes `depth` top-5 on every change,
deeper churn throttled to 1/s, and PUBLIC `trade` rows with receive time, to
`<PMUS_WS_ROOT>/calib/btc5m_YYYYMMDD_HH.jsonl` on the service volume). Recorder logs
(`PMUS_BTC5M_CALIB_STATUS`) show it was writing throughout the campaign with `refused: 0`
(e.g. 03:25Z bytes 263 MB, 07:49Z bytes 369 MB, settled 132 -> 184). So sub-second depth and
trade events **exist** for all 61 windows.

They are **not reachable under the current read-only rules**: the recorder HTTP surface
(`/trades` = live trades only, `/freshness`, `/status`, `/l5_shadow`, `/shadow-policy`) has no
historical export of the calib files, the rows are not in logs, and volume access would need
exec/variables, which are out of scope. The alignment was therefore **not performed**; components
2-4 are unchanged in kind. Enabling it needs an owner-approved read-only export of the calib
jsonl for 2026-12-10 23 to 2026-12-11 07 (one-off copy, or an authenticated `/calib` read path).
Note: recorder free space fell from 9.28 GB to 7.89 GB over the campaign against a 5 GiB floor.

## 5. Remaining uncertainty (range, not a correction)

After the fix the residual gap is -1.0788 (conservative) / -0.9723 (neutral), i.e. replay is
pessimistic by 0.0159 to 0.0177 per window. From the RESULT.md decomposition (same windows):
- intra-step / sweep fills the 5 s STEP samples never see: about -0.80 (-0.013/window); the
  recorder trade rows are exactly what would resolve this;
- queue position (replay fills at touch/through, live never filled): 0 to -0.35
  (0 to -0.006/window), range because queue depth ahead of our order is unknown;
- fill rule (touch but never through): 0 to -0.11 (conservative vs neutral).

Every paired policy difference in RESULT.md section 5 is smaller than this ±0.016-0.018/window
band, so none of them is distinguishable with the replay as it stands.
