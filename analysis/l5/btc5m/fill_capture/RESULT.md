# BTC5m winner-side maker fill gap (2026-12-11), OFFLINE / real fills / inferred outcome / not settled-accounted
Base a6c3a24e. Script `fillcap.py` (loader copied from side_sel.py of e22f6909), output `out_fillcap.txt`. Tapes fcvtape2/3/4 (lane STEP lines), 21 windows, 137 placements, 79 fills, 44 cancels. Order ids used only for joining, never printed.

## Recorder audit (a6c3a24e, src/pmus_ws_evidence_recorder.py)
| capability | status | ref |
|---|---|---|
| trade prints | YES: subscribes SUB_TRADE=3 with SUB_MARKET_DATA=1; every frame appended raw to `/state/.../raw/pmus_ws_YYYYMMDD_HH.jsonl` | :164-165, :855-871, :2160 |
| structured trade rows (px, qty, venue tradeTime, bid/ask at trade, dir) | in-memory ring (500/market) + optional stdout `PMUS_WS_TRADES_LOG` | :340-366, :1092 |
| book updates | full-book frame per MARKET_DATA (not incremental), out-of-order guard on transactTime; bbo_history top-of-book only (2000/market) | :289-331 |
| depth beyond top | only in raw frames; no structured depth tape (md_capture on dev/l5-recorder-depth-trades 12738e20d adds it, default-off, not on a6c3a24e) | md_capture.py |
| sequence numbers | venue sends none; no gap detection beyond reconnect/starvation | md_capture.py:27-30, rec :630 |
| exchange vs receive ts | raw row has receive wall ISO `t` only; exchange transactTime/tradeTime left inside msg; no monotonic ts | :2160 |
| order acks / own fills | NOT in recorder (no private subscription, read-only guard :874). Live process: pmus_private_ws.py, l5_btc5m_order_stream.py; STEP `fills` = [side,qty,px,order id] with NO fill timestamp | |
| own-fill attribution to prints | none | |
Raw-tape budget 12 GiB (:85).

## Gap list (smallest first)
1. Own fill/ack timestamps: STEP records detection step only (cadence median 5.28 s). Needs exchange fill time + ack time from the live order stream; that is live-process logging, so NOT added here (out of scope: never in the execution loop).
2. Join of recorder raw prints (already captured) to own order lifetimes for BTC5m slugs; offline only, needs the /state raw tape for these windows (not accessed: no Railway reads).
3. Structured depth at our price level: md_capture (existing branch) covers it; no new capture written to avoid a duplicate implementation.
No new recorder code was added: the trade-print capture this needs already exists.

## Findings
- Fill rate by placement vs own best bid: JOIN winner 13/16 (81%), loser 13/24 (54%); BELOW winner 19/53 (36%), loser 33/42 (79%).
- Winner fills: 19/32 have NO 5 s grid evidence (best bid never reached our price), 21/32 detected in the first step (<~5.7 s). Losers: 32/47 show a visible trade-through. So winner fills are fast and sub-grid: transient sweeps / queue hits between samples, which a 5 s grid cannot see. Without prints we cannot tell sweep from queue.
- Not stale quotes: winner fills have place->fill mid drift -0.006 and +0.103 over the next 30 s; FV<px at fill on 8/32. Losers: drift -0.049, then -0.100 (classic adverse selection).
- Winner cancels: median age 33 s (p75 65 s) vs loser cancels 5.6 s: winning-side bids sit below a rising book and are cancelled late.
- Queue: join placements that filled had less displayed size ahead (median 289 vs 411 shares, winner); weak, n small.
- Conditional economics (per ct settle - px), chronological halves: JOIN +0.124 / +0.147; BELOW -0.086 / -0.171. Per-window bootstrap: JOIN +0.720 [-0.46,+2.28] (8/16 windows >0), BELOW -1.231 [-2.49,-0.29].
Candidate mechanism (NOT established): quote at the touch (join best bid) and reprice/cancel stale below-touch bids quickly instead of resting below the book. It is sign-consistent on both halves but the CI crosses 0, placements were not randomised (join may be selected in favourable states), and moving below-bids to the touch would also raise loser fills. Needs a randomised default-off A/B with print capture before any claim.
