# BTC5m pre-fill cancel of a deteriorating resting quote (OFFLINE, read-only, 2026-12-14)

Offline only: no orders, deploys or Railway changes; no variable values read. Branch dev/l5-btc5m-prefill-cancel-study from 2d537d1e.
Labels: LIVE = venue-confirmed orders and lane logs (deployments 1641232f, ff79d03d; 2026-12-13 19:35-20:35Z and 23:35-00:35Z). MODELED = offline replay of public recorder tape. Nothing here is realized P&L.

Verdict: **not actionable**. Do not pursue a surgical change. Full write-up in the session findings file (prefill_cancel.md); tables in `tape_cancel_study.txt`, `tape_noqueue_bound.txt`.

Files:
- `fills_from_reports.py`: LIVE orders from L5_BTC5M_SESSION_REPORT exports (raw exports not committed).
- `live_steps.py`: LIVE step cadence and book age from L5_BTC5M_STEP exports.
- `live_fill_signal.py`: LIVE fills vs touch path; cancel-lands-first test; settled value per fill.
- `tape_cancel_study.py`: MODELED chronological train/test of rules R1 (touch toward quote >= k ticks) and R2 (opposite side away >= k ticks), with latency and back-of-queue re-entry.
- `tape_noqueue_bound.py`: MODELED bound with no queue loss.
