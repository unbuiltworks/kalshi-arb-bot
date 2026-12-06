# PMData event data, hftbacktest benchmark, microprice/OFI (6 Dec 2026)

**Scope.** Read-only research for issue #251. No deployment, no Railway change, no order, no purchase.
Every P&L figure is a REPLAY on PMData books, which contain none of our orders. None of it is shadow, live, filled, settled or realized P&L.

**Status in one line.** The key works through the proxy. **80 downloads** fetched 40 BTC5m market-days, from Nov 8 to Nov 14, with an L2 file and a trades file for each.
- The tape is clean.
- **Our maker fills come from the price moving through our level, not from queue progress.** That mechanism is adversely selected.
- hftbacktest with the observed latency is close to our live fill count but more pessimistic on net than CLS CAL.
- Microprice and OFI show **no significant out-of-sample value**.

## 1. Data and budget

- **Ledger.** `reports/evidence/pmdata_20261206/download_ledger.jsonl` holds 80 status-200 rows (the coordinator's probe is one of them) and one earlier 401 row, which was free. Nothing was purchased.
- **Manifest.** `manifest_btc5m_20261108_14.json` picks the windows outcome-blind and round-robin: 6/6/6/6/6/5/5 per day.
  - Raw parquet is in `data/pmdata/`, about 8.3 MB, gitignored.
- **Why not extend toward 200.** The binding uncertainty is between windows, not within them.
  - The microprice selection CI is about ±10c/$ on 10 test windows. Making a 2c effect significant needs roughly 500 windows, which is far more than 200 downloads buy.
  - The fill-mechanism result is already unanimous across all 40 windows.
  - The remaining budget is kept for the overlays of our own windows (about 300 downloads), when Nov 21 becomes free (around Dec 13) and Dec 3–5 becomes free (around Dec 25–27).
- **For the completion-rule agent.** The consumer README is `reports/evidence/pmdata_20261206/README.md`. It covers the paths, the adapter API, `windows.csv` with inferred settlement and ambiguity flags, and the caveats. This report does not evaluate that rule.

## 2. Audit (`pmdata_summary.py` → `windows.csv`, `audit.jsonl`, `audit_summary_out.txt`)

| Item | Result |
|---|---|
| Rows per window | Median 4,126 L2 rows and 3,069 trades. 121,283 trades in total. |
| Coverage at open | The first OPEN book arrives at a median of 0.14 s. **Exception:** 2026-11-08-1800z, where the book starts at 47.6 s and 210 trades come before it. Exclude it, or start that window at 48 s. |
| Coverage at expiry | The last OPEN book is at 299.2–300.0 s, then CLOSED, then EXPIRED. The last trade is at a median of 295.6 s. |
| One-sided books | Median 53 s per window (range 11–135 s). The first one-sided row comes at a median of 244 s. |
| Settlement (inferred) | All 40 windows are unambiguous: 18 Up and 22 Down. The final book is one-sided at the extreme, and the last trade agrees. Labels are `INFERRED_FINAL_BOOK_*` or `AMBIGUOUS_*`. |
| Book quality | 0 crossed, locked, invalid or off-tick rows. 0 exchange-time clamps. 0 negative receive lags. |
| Trade quality | 0 side/intent conflicts. Intents are often UNDEFINED, so the aggressor comes from `taker_side`. |
| Timestamp alignment | 3.2% of trades (3,938) print outside the prevailing touch but agree with the next book row, which arrives within 250 ms. Book transactTime lags trades by about 10–80 ms. Another 1.4% (1,676) are outside both books. |
| Receive lag (OPEN rows) | Median across windows: p50 31 ms, p99 108 ms. The worst window has p99 284 ms. |
| Depth | Median touch size is 653 contracts. Our orders are 0.07 contracts, so we join at the back of the queue. |

## 3. Code (`scripts/l5_btc5m_eval/event_data/`), 23 tests pass

| File | Role |
|---|---|
| `pmdata_fetch.py` | Budgeted downloader. The ledger never stores the key or headers. The cap applies to the ledger total. 401/403 stop the run with "key not available". |
| `hbt_adapter.py` | Converts PMData data (or our recorder tape) into hftbacktest events and book and trade frames. Handles the UP view and the DOWN complement view. Counts quality problems. |
| `hbt_benchmark.py` | Runs the policies through hftbacktest and through the CLS on the same tape. Also: settlement inference, the virtual touch-order queue table, and Kaplan-Meier comparison with our attempts. |
| `microprice_ofi.py` | Microprice, depth-5 microprice and L1 OFI, with out-of-sample tests (a)–(d) on STEP books or the tape. Includes a window-cluster bootstrap. |
| `pmdata_summary.py` | Per-window audit, coverage and settlement → `windows.csv`. |
| `synth_tape.py` | Synthetic fault tape for tests. **Not market data.** |

**Semantics.**
- One book per market, priced in the long outcome; long = Up.
- A DOWN buy at p is a post-only long sell at 1−p in the same queue.
- L2 rows are full books, replayed in file order as diffs against the last applied book.
- Only OPEN rows are applied.

## 4. hftbacktest vs CLS on the same tape (`hbt_pmdata_{controller,simple}.json`)

**Setup.**
- Decisions run at 3.5 + 5.5k s, and everything is cancelled at 280 s.
- Latency comes from our cancel→ack logs: FAST 0.05 s, OBS 0.174 s (the median) and SLOW 0.313 s (the p99).
- Maker fee 0, with no rebate and no reward. Taker fee 0.11·p(1−p)·q.
- CLS models: LOW, CAL, HIGH, PESSIMISTIC, and HAZARD (`CLS_FILL_MODEL=…/btc5m_lifelines_20261206/fillmodel_train.json`).

**Controller (release `decide()` of 8f2cbe6f6) over 40 windows.** The live reference is our actual 7.90 fills/window and −1.07c/$ (settled, different windows).

| Model | Fills/window | Net/$ (replay) | Notes |
|---|---|---|---|
| hbt RA / FAST | 7.90 | −2.17c | window-bootstrap CI [−4.4, −0.2] |
| hbt RA / OBS | 7.67 | −1.48c | CI [−3.8, +0.5]; time-to-fill p50 about 1.1 s |
| hbt RA / SLOW | 7.85 | −2.02c | |
| hbt POW3 / OBS | 7.38 | −1.74c | POW2 sits between RA and POW3 |
| hbt LOG / OBS | 7.42 | −1.91c | |
| CLS LOW | 6.52 | −0.64c | |
| CLS CAL | 8.01 | −0.11c | |
| CLS HIGH | 9.12 | +1.06c | |
| CLS PESSIMISTIC | 5.91 | −2.82c | |
| CLS HAZARD | 7.02 | −0.59c | |

**Reading the controller results.**
- On PMUS books, every queue model lands within ±0.5 fills/window of live, so the fill count is not the problem.
- hftbacktest is **0.9–2.0c/$ more pessimistic than CLS CAL**, because its fills are trade-driven and therefore adversely selected (§5). CLS CAL and HIGH are optimistic on net. CLS HAZARD and LOW are the closest CLS models to the hbt band.
- **Simple straddle policy.** hbt gives 9.05–9.47 fills/window. Net ranges from +7.5c (RA FAST) to −1.2c (RA SLOW), and every CI is about ±20c/$. CLS CAL gives 9.43 fills/window and HAZARD 8.64. Nothing in the simple-policy results is decision-grade.

## 5. Queue depletion vs price-through: the hypothesis test

**Hypothesis (pre-registered in phase 1).** BTC5m maker fills come from the price moving through our level, not from queue progress.

**Tape side.** `virtual_queue_table` places a 0.07-contract virtual buy at the back of the touch, or 1–3 ticks behind it, every 1 s, with 0.174 s entry latency.
- An order fills when its queue ahead is consumed by trades ("consumed") or when a trade prints beyond its price ("through").
- 20,059 placements, 40 windows (`virtual_touch_by_window.csv`, `fill_mechanism_by_window_out.txt`).

| Queue ahead at placement | < 10 | 10–50 | 50–200 | 200–1000 | > 1000 |
|---|---|---|---|---|---|
| Tape F_30 (any mechanism) | 0.976 | — | — | — | 0.701 |
| Tape share of placements filled first by "through" | 0.64 | 0.63 | 0.68 | 0.74 | 0.65 |
| Tape share of placements filled first by "consumed" | 0.33 | ↓ | ↓ | ↓ | 0.05 |
| Tape constant hazard, fills/s | 0.305 | ↓ | ↓ | ↓ | 0.021 |
| **Our actual attempts, KM F_30** | 0.93 | 0.97 | 0.93 | 0.94 | 0.91 |

**Results.**
- **"Through" is the first fill mechanism in 82% of virtual fills.** Its share is above 0.5 in all 40 windows; the minimum is 0.63.
  - The through share is flat in queue size. The consumed share collapses as the queue grows.
- **Our actual touch attempts** (n = 1,461, from the lifelines attempts table, with rejects and takers excluded) fill at KM F_11 = 0.84 and F_30 = 0.93, **flat across queue buckets**.
  - The constant hazard is 0.073/s.
  - That flat profile matches the through mechanism, not queue consumption. Queue progress would predict a steep decline with queue size, as the tape's consumed fills show.
  - KM F_5.5 = 0.075 is an artifact: our fill times are reported at the STEP clock.
- **Adverse selection by mechanism** (h = 30 s):

  | Mechanism | Markout at +30 s | Settlement markout per contract |
  |---|---|---|
  | through | −1.22c | −1.53c |
  | consumed | +0.93c | +1.46c |

  Through fills have the worse settlement markout in 29 of 40 windows.
- **Behind the touch,** actual F_30 vs tape F_30:

  | Gap | Actual | Tape |
  |---|---|---|
  | 1 tick | 0.82 (n = 13) | 0.74 |
  | 2 ticks | 0.82 (n = 22) | 0.68 |
  | 3+ ticks | 0.45 (n = 281) | 0.62 |

**Verdict: supported.**
- Our maker fills are price-through fills, and they carry a negative markout of about 1.5c per contract.
- Queue position at the touch is almost irrelevant at our size. Any fill model that treats our maker fills as queue-driven neutral flow overstates our edge.
- Caveat: the PMData windows are not our windows. The direct overlay waits for the Nov 21 and Dec 3–5 data.

## 6. Microprice / OFI, out of sample only (`microprice_ofi_pmdata.json`, `microprice_ofi_steps.json`)

**PMData tape.** Strict date split: train Nov 8–12 (30 windows), test Nov 13–14 (10 windows). Only test results are quoted.

| Test | Out-of-sample result |
|---|---|
| (a) future mid, 1 s grid | Microprice is **worse** than mid. MAE at 1 s is 0.0132 vs 0.0121, and it is also worse at 5 s. R² of the fitted model is 0.007 / 0.005 / 0.000 at 1 / 5 / 30 s. |
| (b) settlement Brier | Microprice equals mid. No gain. |
| (c) virtual touch fills (4,145 test fills) vs settlement markout | Simple micro tilt: correlation −0.013, not monotone. Depth-5 micro: correlation 0.031, terciles −2.8c / −1.5c / +1.0c. OFI: correlation 0.007, terciles −2.1c / −1.4c / +0.4c. |
| (d) selection; baseline is all test touch buys at −2.15c/$ | micro θ = 0: −0.08c, p 0.53. OFI θ = 0: +2.16c, CI [−6.9, +9.7], p 0.28. micro_d5 θ = 0: +2.89c, CI [−9.6, +12.5], p 0.30. All CIs are window-cluster bootstraps. |

**Our STEP books.** Train ≤ Dec 4, test Dec 5.
- micro θ = 0: +4.9c vs all, CI [−6.6, +16.4], p 0.19.
- Train-chosen θ: +1.0c, CI [−1.0, +3.0], p 0.15.
- The phase-1 "88th percentile" figure used i.i.d. random selection and overstated significance; the cluster bootstrap replaces it.
- The microprice check on hbt fills is underpowered: only 33 test fills.

**Verdict.** No predictive value for mid or settlement. The depth-5 micro and OFI terciles in (c) point the same way, but the selection gains in (d) are not significant on either data set.
- **No new strategy or controller change is proposed.**
- It is not worth buying more data for this: section 1 gives the power arithmetic.

## 7. Implications for the L5 program (evidence, not authorization)

- **Fill models.** hftbacktest RA/OBS, CLS HAZARD and CLS LOW agree with each other. CLS CAL and HIGH are optimistic on net. Replays that feed any promotion decision should report the hbt RA/OBS band next to CLS.
- **Patience and the completion rule.** Passive maker fills at the touch are mostly adverse (through) fills. A patient completion leg is filled mainly when the price moves against the resting order. That should be priced into any completion-value rule. This report gives the measurement and does not evaluate that rule.
- **Our size is negligible against a 653-contract touch.** Queue-jumping, improving or joining the touch has little value. Price level and timing are what decide the outcome.

## 8. Reproduce (from `scripts/l5_btc5m_eval/event_data`; `E=../../../reports/evidence/pmdata_20261206`)

```
PMDATA_API_KEY=proxy-injected python3 -I pmdata_fetch.py --manifest $E/manifest_btc5m_20261108_14.json --cap 80
python3 -I pmdata_summary.py > $E/audit_summary_out.txt
python3 -I hbt_benchmark.py pmdata --controller-root <worktree of 8f2cbe6f6> --json $E/hbt_pmdata_controller.json
python3 -I hbt_benchmark.py pmdata --json $E/hbt_pmdata_simple.json
python3 -I microprice_ofi.py tape --test-from 2026-11-13 --json $E/microprice_ofi_pmdata.json
```

**Next.**
- When Nov 21 becomes free (around Dec 13), fetch our 11 live windows of that day: about 22 downloads.
- Then fetch Dec 3–5 (around Dec 25–27).
- Overlay our actual orders on full books and trades. This confirms the through mechanism per order and measures our true queue position.
