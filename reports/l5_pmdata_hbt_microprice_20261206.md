# PMData event data, hftbacktest benchmark, microprice/OFI (6 Dec 2026)

**Scope.** Read-only research for issue #251. No deployment, no Railway change, no order, no purchase.
Every P&L figure here is a REPLAY or synthetic-smoke figure. None of it is shadow, live, filled, settled or realized P&L.

**Status in one line.** The tooling is built and tested on fixtures. The PMData key is **not available**: every probe returned HTTP 401, so **0 of 80 downloads** were used. No PMUS event-level result exists yet. The real-data results below use our own STEP books and the canonical attempt table.

## 1. Data availability, coverage and quality

- **Catalog** (free, downloaded). It lists 9,377 BTC5m markets from 2026-10-22 to 2026-12-04, about 2,000 per week from Nov 9.
  - Free tier: data more than 3 weeks old. The manifest uses 22 days, so today it covers files up to 2026-11-14.
  - Complete BTC5m recording starts 2026-11-08 (the provider fixed gaps at 2026-11-07 15:22Z; earlier files return 410).
  - That leaves **7 free, complete days** today.
- **Manifest.** `reports/evidence/pmdata_20261206/manifest_btc5m_20261108_14.json` lists 40 market-days, outcome-blind and round-robin: 6/6/6/6/6/5/5 over Nov 8–14. That is at most 80 downloads (l2 + trades).
- **Our own windows.** Nov 21 becomes free around Dec 13 and Dec 3–5 around Dec 25–27. Only then can PMData be overlaid on our own orders.
- **Key status.**
  - 401 at the start of the session, before the first file was fetched.
  - 401 on the ledgered probe at 02:03Z.
  - 401 on the final re-check before finishing.
  - The ledger (`reports/evidence/pmdata_20261206/download_ledger.jsonl`) holds one 401 row. A 401 costs nothing.
- **Quality on real data: not measured.** `pmus_event_audit.py audit` and the adapter quality counters are ready but have not run on PMData.
  - On the synthetic tape with injected faults, every fault class is counted.
  - Counters: crossed, locked, one-sided, off-tick, negative receive lag, exchange-time reversal, non-OPEN states and their duration, trade side/intent conflicts, trades outside the touch, local/exchange reordering.

## 2. Code (`scripts/l5_btc5m_eval/event_data/`), 20 tests pass (`python3 -m pytest -q .`)

| File | What it does |
|---|---|
| `pmdata_fetch.py` | Budgeted downloader with a persistent ledger. Each line records slug, type, date, URL path, status, bytes, sha256, path and UTC. It never records the key or headers (a test asserts this). The hard cap (default 80) applies to the **ledger total** across runs. A file already downloaded and matching its sha256 is never re-fetched. 404 and 410 are logged and free. **401/403 stop the run at once** and print "key not available"; 429 also stops. Network errors retry. Trades are fetched only after the market-day's l2 returned 200. The key goes in the `api_key` header only if `PMDATA_API_KEY` is set; otherwise no header is sent and the proxy may inject one. Raw parquet goes to `data/pmdata/`, which is now gitignored. |
| `hbt_adapter.py` | Converts PMData L2 + trades into hftbacktest event arrays and normalized book frames. Also converts our recorder's tape rows (`{"kind":"ws","t":…,"msg":…}`) to the PMData schema, so both sources share one interface (implemented and tested). |
| `hbt_benchmark.py` | The policy runs through hftbacktest and through the CLS on the same tape. Also builds the tape queue-depletion table and compares it with our attempts. |
| `microprice_ofi.py` | Microprice, depth-weighted microprice and OFI, with out-of-sample tests (a)–(d). Runs on our STEP books or on an event tape. |
| `synth_tape.py` | Synthetic PMData-schema tape with optional injected faults. **Not market data.** |

**Adapter semantics.**
- **One book.** A PMUS market is one contract with one order book, priced in the long outcome. Long = Yes = **Up**: our executor sends UP as BUY/BUY_LONG and DOWN as SELL/BUY_SHORT.
- **DOWN view.** Price p becomes 1−p, bids and asks swap, and the aggressor flips.
- **Benchmark uses one asset.** The benchmark runs one hftbacktest asset, the UP book. A DOWN buy at p is a post-only long SELL at 1−p in the same queue.
- **Book rows.** Every L2 row is a full book and keeps its file order.
  - The first OPEN row, and the first after any non-OPEN interval, becomes depth clear + snapshot.
  - Later rows become **diffs against the last applied book**, which keeps queue estimates alive. `mode='snapshot'` is available for comparison.
- **Market state.** Only `MARKET_STATE_OPEN` rows are applied. Leaving OPEN clears both sides.
- **Bad rows.**
  - Crossed or locked rows are counted and not applied by default (`crossed='apply'` is optional).
  - Invalid rows are counted and never applied.
  - Off-tick prices are snapped to 0.01 and counted.
- **Quantities** stay fractional; lot size is 0.01.
- **Timestamps.** exch_ts = venue `timestamp`; local_ts = PMData receive time (AWS us-east-1).
  - Exchange time is clamped to be non-decreasing, and the clamps are counted.
  - A negative receive lag is clamped to 0 and counted.
  - Exchange and local order are reconciled with hftbacktest's `correct_event_order` and then validated.
- **Trade aggressor** = `taker_side`. Conflicts with the intents (BUY ↔ BUY_LONG/SELL_SHORT) are counted. When `taker_side` is missing, the intent decides.

## 3. hftbacktest benchmark vs the existing simulator

**Policies.**
- `simple`: built-in straddle acquisition. It quotes at the own touch, clip $0.05, max side $0.30, max unmatched $0.10, pair ceiling 0.99, requotes at 2 ticks, leg max age 240 s.
- `controller`: the **release `decide()` of 8f2cbe6f6** under the live configuration plus the completion-only taker, as in `fill_diag.py`. The same gate is emulated.

**Decision clock and models.**
- Decisions run at 3.5 + 5.5k s. There are no decisions at t ≥ 270 s, and everything is cancelled at the first STEP at t ≥ 280 s.
- Queue models: RA (RiskAverse), POW2 and POW3 (PowerProb), LOG (LogProb). Exchange model: partial fill.
- **Latency is taken from our own logs.** Cancel request → venue ack has median 0.174 s, p90 0.231 s and p99 0.313 s (n = 246; `whole_position/cancel_lat.py` on the navd_ab, lockgrow and r1 session reports).
  - Entry latency is not logged separately, so the brackets are FAST 0.05 s, OBS 0.174 s and SLOW 0.313 s, with 0.05 s response.
- **Fees.** Maker 0, no rebate, no reward. Taker 0.11·p(1−p)·q; the published API flat rate is 0.0695, so this is conservative.
- **Outputs.** Fills per window (open, in-position, taker), time-to-fill percentiles, markout at fill and at +5 s, +30 s and settlement, capital, net per dollar, and post-only rejects.
- **CLS on the same tape.** The CLS LOW/CAL/HIGH/PESSIMISTIC models run on STEP rows built from the same tape at the same decision times.

**Synthetic smoke only (6 windows; plumbing check, not evidence).** Controller policy:

| Model | Fills/window | In-position | Taker | Capital/window |
|---|---|---|---|---|
| HBT RA/OBS | 8.33 | 6.83 | 0.33 | 0.209 |
| HBT POW3/OBS | 8.67 | 7.17 | 0.33 | 0.212 |
| HBT RA/SLOW | 8.00 | 6.67 | 0.33 | 0.205 |
| CLS LOW | 8.43 | 7.00 | 0.38 | 0.196 |
| CLS CAL | 11.82 | 10.27 | 0.47 | 0.250 |
| CLS HIGH | 13.67 | 12.03 | 0.42 | 0.276 |
| CLS PESSIMISTIC | 7.63 | 6.28 | 0.28 | 0.177 |

On the synthetic tape, the CLS fills a cleared level at its limit. That gives more in-position fills than hftbacktest's trade-driven fills. Whether PMUS behaves this way is exactly what the PMData run must show.

**Full outputs.** `reports/evidence/pmdata_20261206/hbt_smoke_{simple,controller}{.json,_out.txt}`.

**Our real attempts.** Source: the canonical lifelines table, 1,777 resting maker attempts with rejects and takers excluded. This is the target the tape table must predict.
- **Measure.** Constant-hazard MLE = fills ÷ exposure-seconds. It is censoring-aware; the per-horizon rate is biased because a filled order's lifetime ends at its fill.
- **At the touch** (n = 1,461, 69% filled): 0.073 fills/s.
- **Queue ahead barely matters.** Hazard by displayed queue ahead, which is the own-touch size:

  | Queue ahead | Fills/s |
  |---|---|
  | < 10 | 0.090 |
  | 10–50 | 0.092 |
  | 50–200 | 0.071 |
  | 200–1000 | 0.069 |
  | > 1000 | 0.072 |

- **Behind the touch:** 1 tick 0.058/s (n = 13), 2 ticks 0.039/s (n = 22), 3 or more ticks 0.012/s (n = 281).
- **Hypothesis for PMData.** Orders queued behind 1,000+ contracts fill almost as fast as orders near the front. That suggests BTC5m maker fills come mainly from the **price moving through our level**, not from queue progress. That would be adverse selection, and it would favour the CLS "cleared → fill" mechanism over pure queue models.
- **How PMData tests it.** The tape's trade volume at the touch and its depletion rates, from `virtual_queue_table`, either explain the 0.07/s or do not. The comparison code is in `apply_calibration`; on the smoke run it used a synthetic table and has no meaning.

## 4. Microprice / OFI, out of sample (`reports/evidence/pmdata_20261206/microprice_ofi_steps.json`)

**Data.** Our STEP books: L1 only, about 5.5 s cadence, no trades.
- Train: 83 windows on 11-21, 12-03 and 12-04. Test: 72 windows on 12-05. Only test results are quoted.

| Test | Out-of-sample result |
|---|---|
| (a) future mid | **None.** Next STEP: MAE 0.04923 (microprice) vs 0.04904 (mid); R² −0.0004 for microprice alone, −0.18 for the fitted model with OFI. 30 s and 60 s: R² ≈ 0. |
| (b) settlement Brier | **None.** Microprice equals mid to the 4th decimal in every time bucket. The train-fitted logistic improves by at most 0.0013 (180–240 s). |
| (c) adverse selection, 500 test fills | Own-side tilt (micro − mid) at placement vs settlement markout (won − px): correlation 0.079. By train terciles: low −3.7c, mid −2.7c, high **+2.8c** per contract (n = 143/191/166). OFI tilt: correlation 0.049, −2.9c / −1.6c / +0.5c. |
| (d) acquisition decision, 745 test attempts | Base −2.43c/$. Pre-specified θ = 0 keeps 415 attempts at **+2.51c/$**, which is only the **88th percentile** of 2,000 same-count random selections (p95 +4.4c). The train-chosen θ gives −1.40c/$ (74th percentile). The OFI tilt with θ = 0 gives +0.18c/$ (74th percentile). |

**Verdict.** No predictive value for mid or settlement. There is a weak, directionally consistent adverse-selection signal in (c). There is **no significant incremental positive net evidence** in (d), and it is first order only (it ignores the path effect of a skipped fill).
- **No new strategy or controller change is proposed.**
- (c) is a pre-registered hypothesis for the PMData event-level run. Every book change (not 5.5 s STEPs) and depth-weighted microprice may be sharper.
- `microprice_ofi.py tape` runs (a)–(b) on a 1 s grid. `hbt_benchmark.py` runs (c)–(d) on the tape's own simulated maker fills.

## 5. Download budget

0 of 80 used. One probe got a 401, which is free. Nothing was purchased.

## 6. Next: commands once the key exists

Run from `scripts/l5_btc5m_eval/event_data`. `E` = `../../../reports/evidence/pmdata_20261206`. `ROOT` = a read-only checkout of 8f2cbe6f6 (`git worktree add <dir> 8f2cbe6f6`).

```
python3 -I pmdata_fetch.py --probe-slug cpc-btc-updown-5m-2026-11-08-2235z --probe-date 2026-11-08   # exit 0 = key OK
python3 -I pmdata_fetch.py --manifest $E/manifest_btc5m_20261108_14.json --cap 80
for p in ../../../data/pmdata/l2/*/*.parquet; do t=${p/\/l2\//\/trades\/}; [ -f "$t" ] && \
  python3 -I pmus_event_audit.py audit --l2 "$p" --trades "$t"; done > $E/audit_pmdata.txt
python3 -I hbt_benchmark.py pmdata --controller-root $ROOT --json $E/hbt_pmdata_controller.json > $E/hbt_pmdata_controller_out.txt
python3 -I hbt_benchmark.py pmdata --json $E/hbt_pmdata_simple.json > $E/hbt_pmdata_simple_out.txt
python3 -I microprice_ofi.py tape --test-from 2026-11-13 --json $E/microprice_ofi_pmdata.json
```

**After the run.**
- Commit only the derived JSON/TXT; the raw parquet stays in `data/pmdata/`.
- Read three numbers:
  1. hftbacktest fills/window vs CLS CAL on PMUS books;
  2. the tape touch hazard vs our 0.073/s;
  3. microprice (c) and (d) on the test date.
- When Nov 21 becomes free (around Dec 13), fetch our 11 live windows of that day. That gives the first overlay of our own orders on full books and trades.

**Known limits.**
- PMData settlement is inferred from the final book: mid ≥ 0.85 counts as Up, mid ≤ 0.15 as Down. Anything in between is AMBIGUOUS and excluded.
- A window ending at 00:00Z needs the next day's file, which the manifest does not fetch.
- Queue position for orders behind the touch is unknown in our STEP data, because only L1 sizes are logged.
